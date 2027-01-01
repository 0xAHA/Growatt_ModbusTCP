"""Data update coordinator for Growatt Modbus Integration."""
import asyncio
import logging
import time
from datetime import datetime, timedelta
from typing import Any, Dict

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT, CONF_NAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
import homeassistant.util.dt as dt_util

from .const import (
    battery_power_scale_from_store,
    tou_legacy_writes_locked,
    decode_bcu_version,
    device_registry_changes,
    registry_device_by_identifier,
    DEVICE_REGISTRY_FIELDS,
    battery_power_scale_into_payload,
    DOMAIN,
    CONF_SLAVE_ID,
    CONF_REGISTER_MAP,
    CONF_CONNECTION_TYPE,
    CONF_DEVICE_PATH,
    CONF_BAUDRATE,
    CONF_INVERT_BATTERY_POWER,
    CONF_INVERTER_SERIES,
    PROTOCOL_VARIANT_AUTO,
    CONF_DEVICE_STRUCTURE_VERSION,
    CURRENT_DEVICE_STRUCTURE_VERSION,
    get_sensor_type,
    SENSOR_OFFLINE_BEHAVIOR,
    DEVICE_TYPE_INVERTER,
    DEVICE_TYPE_SOLAR,
    DEVICE_TYPE_GRID,
    DEVICE_TYPE_LOAD,
    DEVICE_TYPE_BATTERY,
    DEVICE_TYPE_BACKUPBOX,
    DEVICE_TYPE_EPS,
    SHARED_LOCK_TIMEOUT,
    DEFAULT_INTER_SLAVE_DELAY_MS,
)

from .const import REGISTER_MAPS, decode_firmware_build, resolve_block_size

from .growatt_modbus import GrowattModbus, GrowattData, SharedModbusConnection, ModbusWriteError

_LOGGER = logging.getLogger(__name__)

# Direct (non-hub) poll: attempts per poll while the inverter is answering, and the
# pause between them, taken with the bus released (#501).
DIRECT_POLL_ATTEMPTS = 3
# Longest a waking inverter's polls are cut short at their first silent block, counted
# from its first answer (#515). One MOD TL3-X stayed half-awake for about nine minutes.
WAKE_RECOVERY_MAX_S = 15 * 60
DIRECT_POLL_RETRY_DELAY = 3  # seconds

# Floor for how long a tracked write stays pending verification (Issue #358).
# Must cover: one poll skipped for pre-dating the write, plus two consecutive mismatching
# polls to satisfy the debounce — three cycles at the default 60 s scan interval.
# The effective value scales with the configured interval; see _check_for_cloud_overrides.
_WRITE_CHECK_EXPIRY_S = 240

# How far a daily or lifetime counter may step backwards before we stop absorbing it.
# The observed case is a single count - 0.1 kWh - from the inverter rounding its own
# total down. This allows a few of those while leaving a genuine reset, which goes to
# zero or drops far, to be handled as the real event it is (#417).
_BACKWARD_STEP_TOLERANCE_KWH = 0.5

# A daily counter at or above this has a non-zero high word (65536 x 0.1 kWh). No single
# inverter's day reaches it - a 50 kW unit at full power for 24 h is 1,200 kWh - but the
# word-tear garbage the spike guard exists for lands there, so a first reading of this size
# is never confirmed, however often it repeats (#412 repeated one every poll).
_DAILY_FIRST_READING_CEILING_KWH = 6553.6

# A daily counter that drops to 0 from a non-zero value is believed on the Nth consecutive
# zero poll, not the first. Home Assistant reads any decrease in a total_increasing sensor
# as a meter reset, so a single torn 0 read published mid-day makes the Energy Dashboard
# count the whole day so far twice: a MID 25KTL3-XH's Battery Discharge Today dipped to 0
# for one poll at 7.1 kWh and the dashboard showed 22.2 kWh for a 15.2 kWh day (#464).
# A counter that really is 0 still reads 0 within a couple of polls (#410).
_DAILY_ZERO_CONFIRM_POLLS = 3

def test_connection(config: dict) -> dict:
    """Test the connection to the Growatt inverter (TCP or Serial)."""
    try:
        # Migrate old register map names
        register_map = config.get(CONF_REGISTER_MAP, 'MIN_7000_10000TL_X')

        # Ensure register map exists
        if register_map not in REGISTER_MAPS:
            register_map = 'MIN_7000_10000TL_X'

        # Get connection type (default to tcp for backward compatibility)
        connection_type = config.get(CONF_CONNECTION_TYPE, "tcp")

        # Create the modbus client based on connection type
        if connection_type == "tcp":
            client = GrowattModbus(
                connection_type="tcp",
                host=config[CONF_HOST],
                port=config[CONF_PORT],
                slave_id=config[CONF_SLAVE_ID],
                register_map=register_map,
                timeout=config.get("timeout", 10)
            )
        else:  # serial
            client = GrowattModbus(
                connection_type="serial",
                device=config[CONF_DEVICE_PATH],
                baudrate=config[CONF_BAUDRATE],
                slave_id=config[CONF_SLAVE_ID],
                register_map=register_map,
                timeout=config.get("timeout", 10)
            )

        # Test connection
        if not client.connect():
            return {"success": False, "error": "Could not connect to inverter"}

        # Closed in `finally`, not after the read.
        #
        # This client is built WITHOUT a shared hub, so it owns its own socket - the only
        # place in the integration that opens one outside the hub. The close used to sit
        # immediately after read_all_data(), so any exception in the read skipped it, the
        # `except` below swallowed the error, and the socket was left established with
        # nothing holding a reference to close it.
        #
        # A leaked socket is not free: a gateway has a hard client limit (an Elfin EW11
        # accepts five), and this runs on every connection test in the config and options
        # flows - the retry loop a user works through when a connection is not yet right,
        # which is exactly when the read is most likely to throw (#426).
        try:
            data = client.read_all_data()
        finally:
            client.disconnect()

        if data is not None:
            return {
                "success": True,
                "serial_number": data.serial_number,
                "firmware_version": data.firmware_version,
                "register_map": register_map
            }
        return {"success": False, "error": "Could not read data from inverter"}

    except Exception as err:
        _LOGGER.exception("Connection test failed")
        return {"success": False, "error": str(err)}


# Typed config entry. `entry.runtime_data` holds this integration's coordinator,
# replacing the shared hass.data[DOMAIN][entry_id] dict.
#
# The shared-connection registry stays in hass.data because it is genuinely
# cross-entry — several entries on the same host:port share one hub — and
# runtime_data is per-entry by definition. With the coordinators moved out,
# hass.data[DOMAIN] now holds only "_connections", so the two are no longer mixed.
type GrowattConfigEntry = ConfigEntry["GrowattModbusCoordinator"]


class GrowattModbusCoordinator(DataUpdateCoordinator[GrowattData]):
    """Growatt Modbus data update coordinator."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry,
                 hub: 'SharedModbusConnection | None' = None) -> None:
        """Initialize the coordinator."""
        self.entry = entry
        self.config = entry.data
        self.hass = hass
        self._hub = hub  # Shared connection hub (TCP multi-entry same host:port)

        self._slave_id = entry.data[CONF_SLAVE_ID]
        
        # Device identification (populated during first refresh)
        self._serial_number = None
        self._identification_complete = False
        # Set when identification learns something; applied to the device registry on the
        # event loop by _async_sync_device_registry (#485).
        self._device_info_pending = False
        self._firmware_version = None
        # Holding 82-87, "FW Build No." - the string the Growatt portal shows as Version.
        self._firmware_build = None
        # VPP 30074-30076, the battery control unit's software version (#486).
        self._battery_firmware = None
        self._inverter_type = None
        self._model_name = None
        self._protocol_version = None  # VPP Protocol version (from register 30099)
        # Raw 30099, persisted in the entry so the next setup knows it before the first poll
        # (identification can come after the platforms load) - #485.
        self._vpp_protocol_raw = entry.data.get("vpp_protocol_raw")

        # Handle register map key (might be dict or string due to old bug)
        raw_register_map = entry.data.get(CONF_REGISTER_MAP, 'MIN_7000_10000TL_X')
        
        if isinstance(raw_register_map, dict):
            # Config stored entire dict instead of key name - use fallback
            _LOGGER.warning("Config contains register map dict instead of name, using fallback")
            self._register_map_key = "MIN_7000_10000TL_X"  # Your inverter model as fallback
            
            # Update config entry to store string key instead of dict
            new_data = {**entry.data, CONF_REGISTER_MAP: self._register_map_key}
            hass.config_entries.async_update_entry(entry, data=new_data)
            _LOGGER.debug(f"Fixed config entry to store register map key: {self._register_map_key}")
        else:
            # Normal case - it's a string key, use it directly
            self._register_map_key = raw_register_map
        
        # Verify the key exists in REGISTER_MAPS
        if self._register_map_key not in REGISTER_MAPS:
            _LOGGER.error(f"Unknown register map '{self._register_map_key}', available: {list(REGISTER_MAPS.keys())}")
            # Try fallback
            self._register_map_key = "MIN_7000_10000TL_X"
            _LOGGER.warning(f"Using fallback register map: {self._register_map_key}")

        self.last_successful_update = None
        self.last_update_success_time = None  # For timezone-aware timestamp sensor
        
        # Offline state management
        self._last_successful_read = None
        self._previous_day_totals = {}
        self._current_date = datetime.now().date()
        self._inverter_online = False
        self._just_came_online_time = None  # Timestamp when inverter came online (for debouncing)
        # True once the inverter has responded at least once in this HA session.
        # Used to distinguish a cold-start recovery (preserve storage-loaded daily retention)
        # from a normal overnight recovery (clear retention to trigger stale-value debounce).
        self._ever_had_real_data = False

        # Adaptive polling for offline inverters
        self._consecutive_failures = 0
        self._failure_threshold = 5  # After 5 failures, slow down polling

        # Waking up after being unreachable (#515): from a failed poll until a poll gets
        # through with no silent block, or WAKE_RECOVERY_MAX_S after the inverter first
        # answered. See _fetch_data.
        self._waking = False
        self._waking_answered_at: float | None = None

        # An entry that has NEVER had a successful read is a different condition from one
        # that was working and stopped, and only the first points at configuration (#424).
        # A wrong unit ID looks exactly like a dead link - every block read times out and
        # the log says "transport error during block read" - so nothing in the symptoms
        # suggests the address as the thing to check. It cost one reporter two days.
        self._ever_polled_successfully = False
        self._unit_id_issue_raised = False
        scan_interval = entry.options.get("scan_interval", 60)  # Default 60 seconds
        self._normal_update_interval = timedelta(seconds=scan_interval)
        self._offline_update_interval = timedelta(seconds=entry.options.get("offline_scan_interval", 300))  # 5 min default

        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{entry.data[CONF_NAME]}",
            update_interval=self._normal_update_interval,
        )
        
        # Initialize the Growatt client
        self._client = None
        self._initialize_client()
        
        # Set up midnight callback for daily total resets
        self._setup_midnight_callback()

        # Energy total retention — prevents total_increasing spikes from dormant-inverter zeros
        self._retained_lifetime_totals: dict[str, float] = {}
        self._retained_daily_totals: dict[str, float] = {}
        # A large first reading with no retained baseline, waiting for the next poll to
        # agree with it before it is believed (#464).
        self._daily_first_candidates: dict[str, float] = {}
        # Consecutive zero polls per daily counter that was non-zero (#464).
        self._daily_zero_streak: dict[str, int] = {}
        _store_key = f"{DOMAIN}.{entry.entry_id}_energy_totals"
        self._energy_store: Store = Store(hass, version=1, key=_store_key)

        # Battery power scale, carried across sessions (#434).
        #
        # It lives in the energy store rather than a store of its own because that file is
        # already loaded at setup and written after polls - a second one would double the
        # disk traffic to persist a single float. The profile key is stored beside it: a
        # scale validated for one register map means nothing for another, so changing
        # profile discards it rather than applying it to different registers.
        self._persisted_battery_power_scale: float | None = None

        # The payload as it was last read from or written to storage. A save rebuilds the
        # dict from scratch, so without this a write in a session that has not restored yet
        # drops the stored scale for good (#434).
        self._stored_payload: dict | None = None

        # Midnight grace window: set by _handle_midnight_reset() and checked in
        # _protect_energy_totals() to suppress stale pre-reset values that the inverter
        # reports before it clears its own daily counters (~30–90 s after HA midnight).
        self._midnight_grace_expires: datetime | None = None

        # What each daily counter read just before midnight, for the counters that had a
        # non-zero total. A counter still reading exactly this has not been cleared by the
        # inverter yet, whatever the clock says — one SPF took 16 minutes (#410). Entries
        # are dropped as soon as the register moves, and the whole map is rebuilt at the
        # next midnight.
        self._pre_midnight_daily_totals: dict[str, float] = {}

        # Attributes already warned about for a rejected spike. The condition can persist
        # for every poll of a session — a register the model never populates, or a daily
        # counter the inverter is slow to clear — and a guard working as designed should
        # not file an error-log line a minute for hours (#412, same reasoning as #384).
        self._spike_warned: set[str] = set()

        # Attributes already warned about for a backwards step. The inverter can do
        # this on any poll, and one line per counter per session is enough (#417).
        self._backward_step_warned: set[str] = set()

        # Cloud override detection: tracks recently written register values
        # Format: {register_address: (expected_value, write_timestamp, control_name, mismatch_count)}
        # mismatch_count debounces the check — see _check_for_cloud_overrides (Issue #358).
        self._pending_write_checks: dict[int, tuple[int, float, str, int]] = {}
        self._cloud_override_notified: bool = False  # Only notify once per session

        # Gateway health: raised once per session when the RS485 adapter is answering a
        # meaningful share of requests with the wrong frame (#367).
        self._gateway_issue_raised: bool = False

        # WIT: saves register 122 (export_limit_mode) before disabling control authority (30100=0).
        # Disabling 30100 transiently resets reg 122 to 0; on older firmware it may not auto-restore.
        self._saved_export_limit_mode_wit: int = 0

        # Clock drift check: populated by _check_inverter_clock() (runs in executor) and
        # delivered as a persistent notification by _async_update_data() on the event loop.
        self._pending_clock_notification: dict | None = None

        # Inverter RTC, refreshed each poll for the Inverter Clock sensor. That sensor is
        # disabled by default and an extra holding-register read per poll is not free on a
        # gateway that needs small blocks, so nothing is read until something asks.
        self._inverter_clock: datetime | None = None
        self._clock_poll_wanted: bool = False

        # On/off register, for the Inverter Power switch on profiles where it reads back
        # the real state. Same opt-in as the clock: nothing is read until the switch -
        # disabled by default - is enabled and asks.
        self._onoff_register: int | None = None
        self._onoff_raw: int | None = None

        # Extended TOU schedule (holding 3332-3340) on V2.05 firmware, for the read-only
        # TOU Period Schedule sensors (#539). Same opt-in: read only once one asks.
        self._tou_schedule_wanted: bool = False
        self._tou_extended_raw: list[int] | None = None

        # Profile re-check (#405). Detection runs once, in the config flow, and is never
        # revisited - so one failed read of register 30000 at setup strands an inverter
        # on a lesser profile permanently, with nothing telling the owner. Checked once
        # per session against a live connection instead.
        self._profile_recheck_done: bool = False
        self._pending_profile_issue: dict | None = None
        # Set when the recheck finds the equivalence now holds, so a stale
        # profile_mismatch from a previous session can be cleared. Not gated on "did this
        # session raise it" - the issue is persistent across restarts and the flag that
        # would track that is not, so the clear has to be unconditional here and safe to
        # attempt against an issue that never existed (#454, reported by @as-wallpen: the
        # notice survived the b25 alias-equivalence fix because nothing ever cleared it).
        # Deleted from the async side only - the recheck itself runs in the executor,
        # where issue_registry calls are not safe.
        self._pending_profile_issue_clear = False

    @property
    def inverter_clock(self) -> datetime | None:
        """The inverter's real-time clock as of the last poll, naive local time.

        None until the Inverter Clock sensor enables polling, and None again whenever the
        registers cannot be read or do not form a valid date.
        """
        return self._inverter_clock

    def enable_clock_polling(self) -> None:
        """Start refreshing the inverter clock on each poll.

        Called by the Inverter Clock sensor when it is added. There is no matching
        disable: entity removal does not reliably reach us, and one extra read until the
        next reload is not worth the bookkeeping.
        """
        self._clock_poll_wanted = True

    @property
    def onoff_raw(self) -> int | None:
        """The on/off register as of the last poll; None until requested or when unreadable."""
        return self._onoff_raw

    def enable_onoff_polling(self, register: int) -> None:
        """Start reading the on/off register each poll. Called by the Inverter Power switch."""
        self._onoff_register = register

    def _refresh_onoff(self) -> None:
        """Read the on/off register into _onoff_raw. Runs in the executor, both fetch paths."""
        if self._onoff_register is None:
            return
        try:
            regs = self._client.read_holding_registers(self._onoff_register, 1)
            self._onoff_raw = int(regs[0]) if regs else None
        except Exception as err:
            _LOGGER.debug("Could not read on/off register this poll: %s", err)
            self._onoff_raw = None

    def enable_tou_schedule_polling(self) -> None:
        """Start reading holding 3332-3340 each poll. Called by the TOU schedule sensors."""
        self._tou_schedule_wanted = True

    @property
    def tou_extended_raw(self) -> list[int] | None:
        """Holding 3332-3340 as of the last poll; None until requested or when unreadable."""
        return self._tou_extended_raw

    @property
    def vpp_protocol_raw(self) -> int | None:
        """Holding 30099 as last read or persisted; None while not yet known."""
        raw = self._vpp_protocol_raw
        return raw if isinstance(raw, int) else None

    def _refresh_tou_schedule(self) -> None:
        """Read the extended TOU registers into _tou_extended_raw. Runs in the executor."""
        if not self._tou_schedule_wanted:
            return
        from .const import MOD_TOU_EXTENDED_BASE
        regs = self._read_holding(MOD_TOU_EXTENDED_BASE, 9)
        self._tou_extended_raw = [int(r) for r in regs] if regs and len(regs) >= 9 else None

    def _recheck_profile_against_dtc(self) -> None:
        """Re-read the device type code and check it agrees with the profile in use.

        Auto-detection runs once, during the config flow, and is never revisited. A single
        failed read of register 30000 at that moment - on a gateway that times out under
        load, say - assigns a lesser profile for good, and nothing tells the owner. One
        reporter spent weeks hunting a grid power register by hand when his own DTC already
        named a profile that mapped it (#405, #228).

        Runs once per session, in the executor, on a connection that is demonstrably
        working. Raises a repair issue; never switches anything. Changing someone's
        register map unasked would alter their entities, and a false positive would do real
        damage.
        """
        if self._profile_recheck_done:
            return

        # Say nothing when the owner has chosen the protocol variant by hand.
        #
        # Nearly every DTC in the registry points at a _v201 profile, so this check finds
        # two populations: people whose detection read failed and left them on a legacy
        # map - the case it exists for - and people who deliberately moved to legacy
        # because V2.01 misbehaved on their hardware. The Protocol variant selector was
        # added in #385 precisely so the second group could escape a wrong detection.
        #
        # Without this guard the notice would find exactly those people and tell them to go
        # back to the profile they had a bad time with, on every restart. A stated
        # preference is not a fault to be corrected (#405).
        variant = self.config_entry.options.get("protocol_variant", PROTOCOL_VARIANT_AUTO)
        if variant != PROTOCOL_VARIANT_AUTO:
            _LOGGER.debug(
                "Profile re-check skipped: protocol variant was set to '%s' by hand", variant,
            )
            self._profile_recheck_done = True
            return

        # NEVER read VPP registers on an off-grid profile.
        #
        # auto_detection.py carries the warning in capitals: reading 30000+ causes POWER
        # RESETS on SPF inverters. This check exists to be helpful and must not be able to
        # switch somebody's inverter off to do it. Off-grid profiles keep their own DTC at
        # input 44 / holding 43 and are simply not eligible here.
        if self._client.register_map.get('offgrid_protocol', False):
            self._profile_recheck_done = True
            return

        try:
            regs = self._client.read_holding_registers(30000, 1)
        except Exception as err:
            _LOGGER.debug("Profile re-check: could not read DTC: %s", err)
            return

        # A silent register means "no information", never "wrong profile". Left unmarked
        # so a later poll can try again - the whole point is that one failed read should
        # not decide anything permanently.
        if not regs or len(regs) < 1:
            return

        self._profile_recheck_done = True
        dtc = int(regs[0])

        from .auto_detection import detect_profile_from_dtc, DTC_REGISTRY
        suggested = detect_profile_from_dtc(dtc)
        if not suggested:
            _LOGGER.debug("Profile re-check: DTC %s is not in the registry", dtc)
            return

        configured = self.config_entry.data.get(CONF_INVERTER_SERIES, "")
        if suggested == configured:
            _LOGGER.debug("Profile re-check: DTC %s agrees with the profile in use", dtc)
            self._pending_profile_issue_clear = True
            return

        # A DTC shared by hardware generations that need different profiles. 5100 covers
        # MIN TL-XH and TL-XH2, and the XH2 answers only the VPP ranges - so the default
        # profile's 3000 block is silent there, and "move to the default" was advice that
        # would break a working install (#461).
        _entry = DTC_REGISTRY.get(dtc)
        if _entry and configured in _entry.alternatives:
            _LOGGER.debug(
                "Profile re-check: DTC %s covers several generations and '%s' is one of "
                "its recognised profiles - staying quiet", dtc, configured,
            )
            self._profile_recheck_done = True
            self._pending_profile_issue_clear = True
            return

        # Say nothing when the two profiles would behave identically.
        #
        # A DTC can cover several model families. 5400 is 'MOD 3-10KTL3-XH/BP; MID
        # 11-30KTL3-XH; MID 8-15KTL3-XHL/JP', and the registry has to resolve it to one
        # profile - so every MID owner in that group was told to move to the MOD profile.
        #
        # There is nothing to move to. mid_11000_30000tl3_xh_v201 and
        # mod_6000_15000tl3_xh_v201 declare the same register_map and the same 102
        # sensors; they differ only in name, description and max_power_kw. Following the
        # advice would have changed nothing except leaving the owner on a profile named
        # for hardware they do not have - which then misleads whoever reads their next
        # diagnostic report.
        #
        # Comparing behaviour rather than identity is the honest test: the notice exists
        # to say "your inverter supports registers this profile does not map", and that
        # claim is simply false when the maps and sensor sets match (#405, reported by
        # @as-wallpen).
        from .device_profiles import INVERTER_PROFILES

        _cfg = INVERTER_PROFILES.get(configured)
        _sug = INVERTER_PROFILES.get(suggested)
        if (
            _cfg and _sug
            and _cfg.get('register_map') == _sug.get('register_map')
            and set(_cfg.get('sensors') or ()) == set(_sug.get('sensors') or ())
        ):
            _LOGGER.debug(
                "Profile re-check: DTC %s indicates '%s', but it maps the same registers "
                "and the same sensors as '%s' - nothing to gain, staying quiet",
                dtc, suggested, configured,
            )
            self._profile_recheck_done = True
            self._pending_profile_issue_clear = True
            return

        entry = DTC_REGISTRY.get(dtc)
        _LOGGER.warning(
            "Profile mismatch: this inverter reports DTC %s (%s), which indicates profile "
            "'%s', but '%s' is configured. The configured profile may be missing registers "
            "your inverter supports. Nothing has been changed (#405).",
            dtc, entry.model if entry else "unknown", suggested, configured,
        )
        # State the difference rather than asserting a direction.
        #
        # The notice used to say the profile in use "maps fewer registers than the one your
        # hardware reports". Nothing checked that. The equivalence guard above only rules
        # out the two profiles being identical - where they differ, the suggested one may
        # map fewer sensors, or simply a different set, and the claim would be wrong in a
        # way the reader has no way to check (#405).
        #
        # Both profiles are already looked up for that guard, so the real counts cost
        # nothing and say something the owner can verify against their own device page.
        _n_cfg = len(set(_cfg.get('sensors') or ())) if _cfg else 0
        _n_sug = len(set(_sug.get('sensors') or ())) if _sug else 0

        self._pending_profile_issue = {
            "dtc": str(dtc),
            "model": entry.model if entry else "unknown",
            "suggested": suggested,
            "configured": configured or "unknown",
            "configured_count": str(_n_cfg) if _n_cfg else "an unknown number of",
            "suggested_count": str(_n_sug) if _n_sug else "an unknown number of",
        }

    def _refresh_inverter_clock(self) -> None:
        """Read the inverter RTC into _inverter_clock. Runs in the executor.

        Called from both fetch paths. There are two of them and they have diverged before
        - v1.3.5 fixed block-size parsing in the shared path only - so this lives in one
        method that both reach rather than being written out twice.
        """
        if not self._clock_poll_wanted:
            return
        try:
            self._inverter_clock = self._client.read_inverter_time()
        except Exception as err:
            _LOGGER.debug("Could not read inverter clock this poll: %s", err)
            self._inverter_clock = None

    @property
    def has_real_data(self) -> bool:
        """True once the inverter has responded with real data at least once this session.

        Platforms use this in deferred-entity listeners to know when coordinator.data
        contains live hardware values rather than the empty GrowattData() placeholder
        that is seeded by async_config_entry_first_refresh. (Issue #262)
        """
        return self._ever_had_real_data

    @property
    def modbus_client(self):
        """Expose the modbus client for write operations."""
        return self._client

    def track_write(self, register: int, expected_value: int, control_name: str) -> None:
        """Track a recently written register value for deferred cloud override detection.

        Called by entity write methods after a successful write. On the next poll cycle,
        _check_for_cloud_overrides() compares the tracked value against the fresh data.
        """
        import time as _time
        self._pending_write_checks[register] = (expected_value, _time.time(), control_name, 0)

    async def _check_for_cloud_overrides(self, data, poll_start: float | None = None) -> None:
        """Check if any recently written register values have been overridden by the cloud.

        Two guards prevent false positives (Issue #358):

        1. Snapshot staleness. `data` is assembled over several seconds by _fetch_data().
           A write that lands mid-poll is not reflected in that snapshot, so comparing
           against it reports the *pre-write* value as a "reversion". Any write newer than
           poll_start is therefore left pending and evaluated on the next poll, which
           genuinely post-dates it.

        2. Debounce. A real cloud/firmware revert persists; a timing artefact does not.
           An entry must mismatch on two consecutive polls before it is reported.

        Without these, a controller writing on a fixed cadence (e.g. Predbat every 5 min)
        eventually collides with an in-flight poll and produces a spurious warning whose
        reported age is ~0 s — and because the entry was popped on first mismatch, the
        write was never re-checked and never vindicated.
        """
        if not self._pending_write_checks:
            return

        import time as _time
        current_time = _time.time()
        to_remove = []
        to_update = {}
        overridden_controls = []

        for register, entry in self._pending_write_checks.items():
            expected_value, write_time, control_name, mismatch_count = entry
            age = current_time - write_time

            # Expire stale entries. Must allow for: one poll skipped as pre-dating the
            # write, then two consecutive mismatching polls to satisfy the debounce —
            # three cycles. Scaled to the configured interval so slow pollers still get
            # their reversions confirmed rather than silently expired; the old flat 120 s
            # could not confirm a genuine reversion even at the 60 s default.
            # Uses the *normal* interval, not self.update_interval, so the temporary
            # offline slow-poll interval doesn't inflate this.
            if age > max(_WRITE_CHECK_EXPIRY_S,
                         4 * self._normal_update_interval.total_seconds()):
                to_remove.append(register)
                continue

            # Guard 1: this snapshot's registers were read before the write landed.
            # Leave the entry pending; the next poll will evaluate it fairly.
            if poll_start is not None and write_time >= poll_start:
                _LOGGER.debug(
                    "Write check for '%s' deferred — write landed mid-poll "
                    "(write_time %.3f >= poll_start %.3f); will verify on next poll",
                    control_name, write_time, poll_start,
                )
                continue

            # Get current value from the freshly polled data
            current_value = getattr(data, control_name, None)
            if current_value is None:
                continue

            if int(current_value) == expected_value:
                # Write stuck — remove from tracking
                to_remove.append(register)
            elif mismatch_count == 0:
                # Guard 2: first mismatch. Could still be a timing artefact — keep the
                # entry and require the next poll to agree before reporting.
                _LOGGER.debug(
                    "Write check for '%s': expected %d but read %d (%.0fs after write) — "
                    "awaiting confirmation on next poll before reporting",
                    control_name, expected_value, int(current_value), age,
                )
                to_update[register] = (expected_value, write_time, control_name, 1)
            else:
                # Mismatched on two consecutive polls — treat as a genuine reversion.
                overridden_controls.append((control_name, expected_value, int(current_value), age))
                to_remove.append(register)

        # Clean up tracked entries
        for reg in to_remove:
            self._pending_write_checks.pop(reg, None)
        self._pending_write_checks.update(to_update)

        # Report overrides
        if overridden_controls:
            for control_name, expected, actual, age in overridden_controls:
                _LOGGER.warning(
                    "Write reversion detected: '%s' was set to %d but reverted to %d "
                    "after %.0f seconds. Possible causes: ShineWiFi/cloud dongle overriding "
                    "local writes; inverter firmware rejecting the value; or a prerequisite "
                    "setting not enabled (e.g. Allow Grid Charge for MOD TOU).",
                    control_name, expected, actual, age,
                )

            # Send persistent notification (once per session to avoid spam)
            if not self._cloud_override_notified:
                self._cloud_override_notified = True
                affected = ", ".join(
                    c[0].replace('_', ' ').title() for c in overridden_controls
                )
                # A repair issue rather than a persistent notification: it is translatable,
                # dismissible, survives a restart, and appears under Settings → Repairs
                # where users look for "something is wrong". A notification is a toast that
                # scrolls away, which is a poor fit for a condition that persists until the
                # user changes something on the inverter or the dongle.
                try:
                    ir.async_create_issue(
                        self.hass,
                        DOMAIN,
                        f"write_reversion_{self.config_entry.entry_id}",
                        is_fixable=False,
                        severity=ir.IssueSeverity.WARNING,
                        translation_key="write_reversion",
                        translation_placeholders={"controls": affected},
                        learn_more_url=(
                            "https://github.com/0xAHA/Growatt_ModbusTCP/blob/main/"
                            "docs/troubleshooting/raising-an-issue.md"
                        ),
                    )
                except Exception as err:
                    _LOGGER.debug("Could not create repair issue: %s", err)

    # A gateway is flagged once it has answered enough requests to judge, and is getting
    # a meaningful share of them wrong. Both thresholds matter: a handful of bad frames
    # during a reboot is normal, and 2 failures out of 3 reads says nothing.
    _GATEWAY_MIN_SAMPLE = 200
    _GATEWAY_BAD_FRACTION = 0.05

    @callback
    def _check_never_responded(self) -> None:
        """Suggest the Modbus unit ID when an entry has never once answered (#424).

        Deliberately narrow. This fires only when there has been no successful read since
        setup - not when a working entry goes offline, which is an inverter that is asleep,
        powered down or briefly unreachable, and where naming the unit ID would be actively
        misleading. Raised at most once per entry, and withdrawn on the first success.

        A wrong unit ID is indistinguishable from a broken link from the symptoms alone: on
        #414 a WIT configured for unit 2 answered only on unit 1, and every block read timed
        out and surfaced as a transport error. The EMS COM address had been set to 2 in
        ShineTools and the firmware ignored it. Two days to find, with a standalone Modbus
        client, and the fix was one field.

        Note this cannot distinguish a wrong unit ID from an unreachable host - both produce
        silence. It is worded as something to check rather than as a diagnosis.
        """
        if self._ever_polled_successfully or self._unit_id_issue_raised:
            return
        if self._consecutive_failures < self._failure_threshold:
            return

        self._unit_id_issue_raised = True
        slave_id = self.config_entry.data.get(CONF_SLAVE_ID, 1)

        if self.config_entry.data.get(CONF_CONNECTION_TYPE) == "serial":
            target = self.config_entry.data.get(CONF_DEVICE_PATH, "the serial port")
        else:
            target = (
                f"{self.config_entry.data.get(CONF_HOST, '?')}:"
                f"{self.config_entry.data.get(CONF_PORT, '?')}"
            )

        _LOGGER.warning(
            "No successful read since setup after %d attempts on %s at unit ID %s. If the "
            "address is wrong every read times out and looks like a dead link - check which "
            "unit ID the inverter actually answers on before assuming a connection fault.",
            self._consecutive_failures, target, slave_id,
        )
        try:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                f"unit_id_never_responded_{self.config_entry.entry_id}",
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key="unit_id_never_responded",
                translation_placeholders={
                    "target": str(target),
                    "slave_id": str(slave_id),
                    "attempts": str(self._consecutive_failures),
                },
                learn_more_url=(
                    "https://github.com/0xAHA/Growatt_ModbusTCP/blob/main/"
                    "docs/troubleshooting/raising-an-issue.md"
                ),
            )
        except Exception as err:
            _LOGGER.debug("Could not create unit ID repair issue: %s", err)

    @callback
    def _check_gateway_health(self) -> None:
        """Raise a repair issue if the RS485 gateway is replaying stale frames.

        Since v1.3.7 these frames are detected and discarded, so the data stays correct —
        but the reads are still lost, and the only evidence is a log line. One reporter's
        gateway was answering roughly one poll in three with a complete response to an
        *earlier* request, and found out by reading logs (#367). Nobody else would.
        """
        hub = self._hub
        if hub is None or self._gateway_issue_raised:
            return

        bad = getattr(hub, "malformed_reads", 0)
        good = getattr(hub, "good_reads", 0)
        total = bad + good
        if total < self._GATEWAY_MIN_SAMPLE or not bad:
            return
        if bad / total < self._GATEWAY_BAD_FRACTION:
            return

        self._gateway_issue_raised = True
        _LOGGER.warning(
            "RS485 gateway at %s:%s answered %d of %d requests with a frame that did not "
            "match the request (%.0f%%). Data is protected — these are discarded — but "
            "the reads are lost. See docs/troubleshooting/rs485-gateways.md",
            hub.host, hub.port, bad, total, 100 * bad / total,
        )
        try:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                f"gateway_malformed_frames_{self.config_entry.entry_id}",
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key="gateway_malformed_frames",
                translation_placeholders={
                    "gateway": f"{hub.host}:{hub.port}",
                    "percent": f"{100 * bad / total:.0f}",
                },
                learn_more_url=(
                    "https://github.com/0xAHA/Growatt_ModbusTCP/blob/main/"
                    "docs/troubleshooting/rs485-gateways.md"
                ),
            )
        except Exception as err:
            _LOGGER.debug("Could not create gateway repair issue: %s", err)

    def _get_register_map(self) -> str:
        """Get register map with migration support."""
        register_map = self.config.get(CONF_REGISTER_MAP, 'MIN_7000_10000TL_X')
        
        # BUGFIX: Handle case where config stored the dict instead of the string name
        if isinstance(register_map, dict):
            _LOGGER.warning("Config contains register map dict instead of name, attempting to identify...")
            # Try to find which register map this is by comparing
            for map_name, map_data in REGISTER_MAPS.items():
                if map_data == register_map or map_data.get('name') == register_map.get('name'):
                    _LOGGER.debug("Identified register map as: %s", map_name)
                    register_map = map_name
                    break
            else:
                # Could not identify, use default
                _LOGGER.error("Could not identify register map dict, falling back to MIN_7000_10000TL_X")
                register_map = 'MIN_7000_10000TL_X'
        
        # Ensure we have a string at this point
        if not isinstance(register_map, str):
            _LOGGER.error("register_map is not a string (%s), using default", type(register_map))
            register_map = 'MIN_7000_10000TL_X'
        
        # Validate register map exists
        if register_map not in REGISTER_MAPS:
            _LOGGER.warning(
                "Unknown register map '%s', falling back to MIN_7000_10000TL_X",
                register_map
            )
            register_map = 'MIN_7000_10000TL_X'
        
        return register_map

    def _initialize_client(self):
        """Initialize the Growatt Modbus client (TCP or Serial)."""
        try:
            register_map = self._get_register_map()

            # Get timeout from options (default 10 seconds)
            timeout = self.entry.options.get("timeout", 10)

            # Get invert battery power option (separate from grid power inversion)
            invert_battery_power = self.entry.options.get(CONF_INVERT_BATTERY_POWER, False)

            # Get connection type (default to tcp for backward compatibility)
            connection_type = self.config.get(CONF_CONNECTION_TYPE, "tcp")

            # Create client based on connection type
            if connection_type == "tcp":
                self._client = GrowattModbus(
                    connection_type="tcp",
                    host=self.config[CONF_HOST],
                    port=self.config[CONF_PORT],
                    slave_id=self.config[CONF_SLAVE_ID],
                    register_map=register_map,
                    timeout=timeout,
                    invert_battery_power=invert_battery_power,
                    shared_conn=self._hub,
                )
                if self._hub:
                    _LOGGER.debug(
                        "Initialized TCP Growatt client at %s:%s (shared connection mode, invert_battery_power=%s)",
                        self.config[CONF_HOST], self.config[CONF_PORT], invert_battery_power,
                    )
                else:
                    _LOGGER.debug("Initialized TCP Growatt client at %s:%s (invert_battery_power=%s)",
                                 self.config[CONF_HOST], self.config[CONF_PORT], invert_battery_power)
            else:  # serial
                self._client = GrowattModbus(
                    connection_type="serial",
                    device=self.config[CONF_DEVICE_PATH],
                    baudrate=self.config[CONF_BAUDRATE],
                    slave_id=self.config[CONF_SLAVE_ID],
                    register_map=register_map,
                    timeout=timeout,
                    invert_battery_power=invert_battery_power
                )
                _LOGGER.debug("Initialized Serial Growatt client at %s @ %s baud (invert_battery_power=%s)",
                             self.config[CONF_DEVICE_PATH], self.config[CONF_BAUDRATE], invert_battery_power)

            _LOGGER.debug("Using register map: %s", register_map)

            # Startup summary — INFO so it appears without debug logging enabled.
            # Answers the most common support question ("why is my sensor missing?")
            # without needing the diagnostic scanner.
            profile = REGISTER_MAPS.get(register_map, {})
            input_addrs = sorted(profile.get('input_registers', {}).keys())
            profile_name = profile.get('name', register_map)
            range_summary = self._summarise_register_ranges(input_addrs)

            if connection_type == "tcp":
                conn_summary = f"TCP {self.config[CONF_HOST]}:{self.config[CONF_PORT]}"
            else:
                conn_summary = f"Serial {self.config[CONF_DEVICE_PATH]}@{self.config[CONF_BAUDRATE]}"

            _LOGGER.info(
                "Growatt Modbus starting — profile: %s (%s) | connection: %s | "
                "scan interval: %ds | polling %d input registers across %s",
                profile_name,
                register_map,
                conn_summary,
                int(self._normal_update_interval.total_seconds()),
                len(input_addrs),
                range_summary,
            )

        except Exception as err:
            _LOGGER.error("Failed to initialize Growatt client: %s", err)
            self._client = None

    def _setup_midnight_callback(self):
        """Set up callback to run at midnight for daily total resets."""
        async_track_time_change(
            self.hass,
            self._handle_midnight_reset,
            hour=0,
            minute=0,
            second=0
        )
        _LOGGER.debug("Midnight callback registered for daily total resets")

    async def _handle_midnight_reset(self, now=None):
        """Handle midnight reset of daily totals."""
        _LOGGER.info("Midnight reset triggered - storing previous day totals")
        
        if self.data is None:
            _LOGGER.debug("No data available for midnight reset")
            return
        
        # Store today's daily totals as "yesterday" before they reset
        self._previous_day_totals = {
            'energy_today': getattr(self.data, 'energy_today', 0),
            'energy_to_grid_today': getattr(self.data, 'energy_to_grid_today', 0),
            'load_energy_today': getattr(self.data, 'load_energy_today', 0),
            'energy_to_user_today': getattr(self.data, 'energy_to_user_today', 0),
        }

        # Snapshot every daily counter, not just those four, so _protect_energy_totals can
        # tell "the inverter has not cleared this yet" from "this is today's reading". The
        # four above feed unrelated startup heuristics and are left alone (#410).
        from .const import DAILY_TOTAL_ATTRS
        self._pre_midnight_daily_totals = {
            attr: value
            for attr in DAILY_TOTAL_ATTRS
            if (value := (getattr(self.data, attr, 0) or 0)) > 0
        }
        _LOGGER.debug(
            "[ENERGY_GUARD] Holding %d daily counters until they clear: %s",
            len(self._pre_midnight_daily_totals), self._pre_midnight_daily_totals,
        )
        
        # Update current date
        self._current_date = datetime.now().date()

        # Reset cloud override notification flag so it can fire again tomorrow
        self._cloud_override_notified = False

        # Clear daily total retention so new day starts fresh
        self._retained_daily_totals = {}
        self._daily_first_candidates = {}
        self._daily_zero_streak = {}

        # A new day may hit the spike guard for new reasons, and one line per day is worth
        # having. Without this the first session-warning is the only one ever logged (#412).
        self._spike_warned = set()
        self._backward_step_warned = set()

        # Open a grace window so _protect_energy_totals() can suppress the stale
        # pre-reset values the inverter reports before it clears its own daily counters
        # (typically 30–90 s after HA midnight on this hardware; allow 3 minutes).
        self._midnight_grace_expires = datetime.now() + timedelta(minutes=10)
        _LOGGER.debug(
            "[ENERGY_GUARD] Midnight grace window open until %s — "
            "stale pre-reset daily totals will be suppressed",
            self._midnight_grace_expires.strftime("%H:%M:%S"),
        )

        # Persist cleared daily totals (lifetime totals carry over)
        await self._async_save_energy_totals()

        _LOGGER.debug("Previous day totals stored: %s", self._previous_day_totals)

        # If inverter is offline, zero out the daily totals now
        if not self._inverter_online and self.data is not None:
            _LOGGER.debug("Inverter offline at midnight - resetting daily totals to 0")
            # Create modified data with zeroed daily totals
            self.data.energy_today = 0
            self.data.energy_to_grid_today = 0
            self.data.load_energy_today = 0
            self.data.energy_to_user_today = 0
            self.data.charge_energy_today = 0
            self.data.discharge_energy_today = 0
            self.data.ac_charge_energy_today = 0
            self.data.ac_discharge_energy_today = 0
            self.data.op_discharge_energy_today = 0

            # Trigger update to notify sensors
            self.async_set_updated_data(self.data)

    @property
    def device_name(self) -> str:
        """Return the device name."""
        return self.config[CONF_NAME]

    def get_sensor_value(self, sensor_key: str, raw_value: Any) -> Any:
        """
        Get sensor value with smart offline behavior.
        
        Args:
            sensor_key: The sensor identifier
            raw_value: The raw value from the data
            
        Returns:
            The value to use, considering online/offline state
        """
        if self._inverter_online:
            # Inverter is online, use raw value
            return raw_value
        
        # Inverter is offline - apply offline behavior
        sensor_type = get_sensor_type(sensor_key)
        offline_behavior = SENSOR_OFFLINE_BEHAVIOR.get(sensor_type)
        
        if offline_behavior is None:
            # Sensor goes unavailable (power, diagnostic, energy totals)
            return None
        elif offline_behavior == 'retain':
            # Retain last value
            return raw_value
        elif offline_behavior == 'offline':
            # Status sensors show offline
            return 'offline'
        
        return raw_value

    @property
    def is_online(self) -> bool:
        """Return whether the inverter is currently online."""
        return self._inverter_online

    def _protect_energy_totals(self, data) -> bool:
        """Prevent total_increasing sensors from dropping to 0 on dormant inverters.

        Some inverters respond to Modbus at night but return 0 for all registers.
        A lifetime total dropping from e.g. 5000 kWh to 0 causes HA's
        total_increasing to record a phantom counter reset, spiking the
        energy dashboard.

        Retention is internal — when the inverter is truly offline,
        available=False on the sensor entity handles it instead.
        """
        from .const import LIFETIME_TOTAL_ATTRS, DAILY_TOTAL_ATTRS

        _updated = False

        # Is the inverter actually returning data, or answering with zeros?
        #
        # This distinction is the whole basis of the retention below, and it used to be
        # guessed from the wrong evidence. A *lifetime* total reading 0 is never real on a
        # unit that has ever produced, so retention makes sense there. A *daily* counter
        # reading 0 is not evidence of anything — it is what a day with no activity of that
        # kind looks like. Retention was extended to daily counters by analogy (v0.6.6b2,
        # "Daily totals: same logic"), and the analogy does not hold: on a quiet day the
        # guard re-published yesterday's figure indefinitely (#410).
        #
        # Lifetime totals settle it, from the same snapshot and at no extra cost. A dormant
        # inverter returns 0 for those too — that is the case retention exists for — so a
        # non-zero one proves the device is answering with real values, and a zero daily
        # counter alongside it is a measurement rather than a silence.
        #
        # Read before the lifetime loop below, which substitutes retained values into
        # `data` and would otherwise make a dormant inverter look awake.
        _device_reporting = any(
            (getattr(data, attr, 0) or 0) > 0 for attr in LIFETIME_TOTAL_ATTRS
        )

        # Lifetime totals: only block drops to exactly 0
        for attr in LIFETIME_TOTAL_ATTRS:
            value = getattr(data, attr, 0)
            retained = self._retained_lifetime_totals.get(attr)

            if value > 0:
                # A lifetime counter stepping backwards by a hair, exactly as the daily
                # ones do below. This guard was added to the daily loop alone in
                # v1.10.0-b4, which fixed half the reported case: load_energy_today is a
                # daily attribute and was held, while load_energy_total is a lifetime one
                # and went on tripping total_increasing on its own - from the same
                # underlying event, three milliseconds apart (#417).
                #
                # A lifetime counter has no legitimate reason to decrease at all, so this
                # is if anything less ambiguous here than on the daily side.
                if (
                    retained is not None
                    and value < retained
                    and (retained - value) <= _BACKWARD_STEP_TOLERANCE_KWH
                ):
                    if attr not in self._backward_step_warned:
                        self._backward_step_warned.add(attr)
                        _LOGGER.debug(
                            "[ENERGY_GUARD] %s stepped back %.3f kWh (%.3f -> %.3f); "
                            "holding the previous value so Home Assistant does not record "
                            "a meter reset. Further occurrences not logged.",
                            attr, retained - value, retained, value,
                        )
                    setattr(data, attr, retained)
                # Real value — update retention if changed
                elif self._retained_lifetime_totals.get(attr) != value:
                    self._retained_lifetime_totals[attr] = value
                    _updated = True
            elif retained is not None and retained > 0:
                # Value dropped to 0 but we had a real value — dormant inverter
                _LOGGER.debug(
                    "Retaining %s=%.2f (hardware reported 0, likely dormant)",
                    attr, retained
                )
                setattr(data, attr, retained)

        # Daily totals: same logic, but retention clears at midnight.
        # Spike guard: the inverter writes 32-bit register pairs (high word, then low
        # word) separately.  During the midnight daily-counter reset, the two words
        # can be read in an inconsistent state, producing a transient garbage value.
        # Any daily-counter jump larger than _SPIKE_THRESHOLD_KWH in a single poll
        # is rejected as a glitch.  WIT 15KTL3 and similar high-output systems can
        # legitimately read 50–80 kWh on the first post-reconnect poll if the gateway
        # was offline for part of the day; use a higher threshold for those profiles.
        # True word-tear glitches produce values in the thousands of kWh range and
        # are caught by any reasonable threshold.
        _is_high_output = 'wit' in (self._register_map_key or '').lower()
        _SPIKE_THRESHOLD_KWH = 80.0 if _is_high_output else 20.0

        # Expire the midnight grace window once the time has passed (self-cleaning).
        if self._midnight_grace_expires and datetime.now() >= self._midnight_grace_expires:
            self._midnight_grace_expires = None
            _LOGGER.debug("[ENERGY_GUARD] Midnight grace window expired — normal operation resumed")

        for attr in DAILY_TOTAL_ATTRS:
            value = getattr(data, attr, 0)
            retained = self._retained_daily_totals.get(attr)

            if value > 0:
                self._daily_zero_streak.pop(attr, None)
                # Spike guard — reject implausible jumps
                _spike = False
                _awaiting_confirmation = False
                if retained is None:
                    # First reading after midnight clear (or inverter just came online).
                    #
                    # Suppress while the register still reads exactly what it read before
                    # midnight. The old test was a 10-minute timer, on the assumption that
                    # an inverter clears its own counters 30-90 s after midnight. One SPF
                    # cleared at **16 minutes**, and in the six-minute gap yesterday's
                    # totals were adopted as today's: discharge_energy_today took on 11.8
                    # kWh, while energy_today escaped only because 28.9 happened to exceed
                    # the spike threshold. Which counter survived was decided by an
                    # unrelated constant (#410).
                    #
                    # A value test needs no per-device timing at all. Once the register
                    # moves off its pre-midnight figure it is discarded from the watch list
                    # for the day, so a counter that legitimately climbs back to yesterday's
                    # total is never suppressed twice.
                    _pre_midnight = self._pre_midnight_daily_totals.get(attr)
                    if _pre_midnight is not None:
                        if value == _pre_midnight:
                            _LOGGER.debug(
                                "[ENERGY_GUARD] %s still reads its pre-midnight %.3f kWh — "
                                "the inverter has not cleared this counter yet, reporting 0",
                                attr, value,
                            )
                            setattr(data, attr, 0)
                            continue  # Do not update retention
                        _LOGGER.debug(
                            "[ENERGY_GUARD] %s moved off its pre-midnight %.3f kWh to "
                            "%.3f kWh — new day confirmed for this counter",
                            attr, _pre_midnight, value,
                        )
                        self._pre_midnight_daily_totals.pop(attr, None)

                    if self._midnight_grace_expires:
                        # Grace window is active: the inverter has not yet reset its own
                        # daily counters (typically happens 30–90 s after HA midnight).
                        # Any non-zero value here is yesterday's stale data — force it to
                        # 0 in the output and leave retention unset so the first genuine
                        # new-day reading is accepted cleanly once the window expires.
                        _LOGGER.debug(
                            "[ENERGY_GUARD] Midnight grace: suppressing stale %s=%.3f kWh "
                            "(inverter has not yet reset its daily counters)",
                            attr, value,
                        )
                        setattr(data, attr, 0)
                        continue  # Do not update retention
                    # Grace expired. With no baseline, a large reading is either a glitch
                    # or a real mid-day total - and there is nothing to compare it against.
                    #
                    # This used to reject it outright, which is right for a glitch and
                    # wrong for everything else: retention is lost on every restart or
                    # reload, and whenever a counter reads a single 0, so on a 25 kW MID the
                    # next genuine reading (22 kWh at 14:00) was rejected, and so was every
                    # one after it, leaving Energy Today or a PV string unknown until
                    # midnight (#464).
                    #
                    # A glitch does not repeat; a real counter does, or grows a little. So
                    # the reading is withheld once and believed when the next poll agrees
                    # with it - unless it is beyond any day's possible total, which no
                    # amount of repetition makes real.
                    if value > _SPIKE_THRESHOLD_KWH:
                        _candidate = self._daily_first_candidates.get(attr)
                        if (
                            value < _DAILY_FIRST_READING_CEILING_KWH
                            and _candidate is not None
                            and _candidate - _BACKWARD_STEP_TOLERANCE_KWH
                            <= value
                            <= _candidate + _SPIKE_THRESHOLD_KWH
                        ):
                            _LOGGER.debug(
                                "[ENERGY_GUARD] %s: %.3f kWh confirmed by a second poll "
                                "(previous %.3f kWh) - accepting as today's total",
                                attr, value, _candidate,
                            )
                        else:
                            self._daily_first_candidates[attr] = value
                            _spike = True
                            _awaiting_confirmation = value < _DAILY_FIRST_READING_CEILING_KWH
                elif value - retained > _SPIKE_THRESHOLD_KWH:
                    # Value jumped far more than any real system can accumulate in one poll.
                    _spike = True

                if _spike and _awaiting_confirmation:
                    # Not a glitch yet, just unconfirmed - nothing to warn about. One poll
                    # of unknown, then the next decides.
                    _LOGGER.debug(
                        "[ENERGY_GUARD] %s: first reading %.3f kWh has no baseline - "
                        "withholding until the next poll confirms it",
                        attr, value,
                    )
                    _unread = getattr(data, 'unread_fields', None)
                    if _unread is not None:
                        _unread.add(attr)
                elif _spike:
                    # Warn once per attribute per session, then drop to debug. The
                    # condition is not always transient: a register the model never
                    # populates, or a daily counter this inverter clears late, repeats on
                    # every poll — one reporter's error log carried a line every 62 s
                    # indefinitely, which reads as a fault rather than a guard working
                    # (#412).
                    _log = (
                        _LOGGER.warning if attr not in self._spike_warned else _LOGGER.debug
                    )
                    self._spike_warned.add(attr)
                    _log(
                        "[ENERGY_GUARD] Daily total spike rejected for %s: %.3f kWh "
                        "(retained=%.3f kWh, delta=%.3f kWh, threshold=%.1f kWh) — "
                        "likely register glitch during startup or midnight reset",
                        attr, value,
                        retained if retained is not None else 0.0,
                        value - (retained if retained is not None else 0.0),
                        _SPIKE_THRESHOLD_KWH,
                    )

                    # Withhold the value as well as declining to retain it.
                    #
                    # This branch used to do neither: it left `data` untouched, so the
                    # rejected reading was published to the sensor and into long-term
                    # statistics exactly as read. "Rejected" meant only that it was kept
                    # out of _retained_daily_totals. That inverts the point of the guard,
                    # which exists to stop a total_increasing sensor recording an
                    # impossible jump — one reporter was publishing 135,777,726 kWh on
                    # every poll while this warning fired (#412).
                    #
                    # Prefer the last real value; with none, report nothing at all. A gap
                    # is honest about what happened, where a number the inverter never
                    # meaningfully produced is a claim we cannot support (#384).
                    if retained is not None and retained > 0:
                        setattr(data, attr, retained)
                    else:
                        _unread = getattr(data, 'unread_fields', None)
                        if _unread is not None:
                            _unread.add(attr)
                else:
                    # A counter that steps backwards by a hair is the inverter's own
                    # arithmetic, and Home Assistant reads any decrease on a
                    # total_increasing sensor as a meter reset.
                    #
                    # Confirmed at the register: load_energy_today read raw 92 against a
                    # retained 9.3 kWh - one count down, 0.1 kWh - with load_energy_total
                    # stepping identically in the same poll. Nothing wrong on the wire; the
                    # inverter recomputed a total and rounded down (#417).
                    #
                    # Held at the previous value rather than published. The counter is
                    # monotonic again within a poll or two, and the alternative is a
                    # phantom reset that distorts the energy dashboard - which is a
                    # permanent record, where a tenth of a kWh briefly held is not.
                    #
                    # Only a hair. A genuine reset drops to zero and is handled above; a
                    # large drop is left alone, because that is a real event we should not
                    # be inventing continuity across.
                    if (
                        retained is not None
                        and value < retained
                        and (retained - value) <= _BACKWARD_STEP_TOLERANCE_KWH
                    ):
                        if attr not in self._backward_step_warned:
                            self._backward_step_warned.add(attr)
                            _LOGGER.debug(
                                "[ENERGY_GUARD] %s stepped back %.3f kWh (%.3f -> %.3f); "
                                "holding the previous value so Home Assistant does not "
                                "record a meter reset. Further occurrences not logged.",
                                attr, retained - value, retained, value,
                            )
                        setattr(data, attr, retained)
                    elif self._retained_daily_totals.get(attr) != value:
                        _LOGGER.debug(
                            "[ENERGY_GUARD] Accepted %s: %.3f kWh (was retained=%.3f kWh, delta=%.3f kWh)",
                            attr, value,
                            retained if retained is not None else 0.0,
                            value - (retained if retained is not None else 0.0),
                        )
                        self._retained_daily_totals[attr] = value
                        self._daily_first_candidates.pop(attr, None)
                        _updated = True
            elif retained is not None and retained > 0:
                _zero_streak = self._daily_zero_streak.get(attr, 0) + 1
                if _device_reporting and _zero_streak < _DAILY_ZERO_CONFIRM_POLLS:
                    # A drop to 0 from a counter that read non-zero: hold the last value
                    # until the zero repeats. One torn read published here becomes a meter
                    # reset in Home Assistant and double-counts the day (#464).
                    self._daily_zero_streak[attr] = _zero_streak
                    _LOGGER.debug(
                        "[ENERGY_GUARD] %s read 0 after %.3f kWh (zero poll %d of %d) - "
                        "holding the previous value until the zero is confirmed",
                        attr, retained, _zero_streak, _DAILY_ZERO_CONFIRM_POLLS,
                    )
                    setattr(data, attr, retained)
                elif _device_reporting:
                    # A real zero from a working inverter: no activity of this kind today.
                    # Substituting here is what kept a reporter's AC Discharge Energy Today
                    # showing yesterday's 2.90 kWh for a whole day while the register read
                    # 0 on every poll (#410). Confirmed above over a few polls first (#464).
                    self._daily_zero_streak.pop(attr, None)
                    _LOGGER.debug(
                        "[ENERGY_GUARD] %s: hardware reported 0 and the inverter is "
                        "reporting (lifetime totals non-zero) — accepting the zero and "
                        "dropping retention of %.3f kWh",
                        attr, retained,
                    )
                    self._retained_daily_totals.pop(attr, None)
                    _updated = True
                else:
                    _LOGGER.debug(
                        "[ENERGY_GUARD] Retaining %s=%.3f kWh (hardware reported 0 and so "
                        "did every lifetime total — dormant or startup reset)",
                        attr, retained,
                    )
                    setattr(data, attr, retained)
            else:
                # value=0, no retention — log only for the key grid import sensor to avoid noise
                if attr == 'energy_to_user_today':
                    _LOGGER.debug(
                        "[ENERGY_GUARD] %s: hardware=0, no retention — sensor will read 0",
                        attr,
                    )

        return _updated

    async def _async_update_data(self) -> GrowattData:
        """Fetch data from the Growatt inverter."""
        if self._client is None:
            raise UpdateFailed("Growatt client not initialized")

        try:
            # Timestamp taken BEFORE the reads begin. _check_for_cloud_overrides() uses it
            # to tell "this snapshot pre-dates the write" apart from "the value genuinely
            # reverted" — see Issue #358.
            poll_start = time.time()

            # Run the blocking operations in executor
            data = await self.hass.async_add_executor_job(self._fetch_data)

            if data is None:
                # Inverter not responding (probably night time or powered off)
                was_online = self._inverter_online
                self._inverter_online = False
                self._consecutive_failures += 1

                # Log once on first transition (log-when-unavailable rule)
                if was_online:
                    _LOGGER.info(
                        "Inverter unavailable — entities will show unavailable until the inverter responds"
                    )

                # Adaptive polling: slow down after repeated failures
                if self._consecutive_failures == self._failure_threshold:
                    _LOGGER.info(
                        "Inverter offline for %d consecutive polls - reducing poll frequency to %s",
                        self._failure_threshold,
                        self._offline_update_interval
                    )
                    self.update_interval = self._offline_update_interval
                elif self._consecutive_failures > self._failure_threshold:
                    # Already in slow mode, just log occasionally
                    if self._consecutive_failures % 10 == 0:  # Log every 10th failure
                        _LOGGER.debug(
                            "Inverter still offline (%d consecutive failures) - continuing slow polling",
                            self._consecutive_failures
                        )

                self._check_never_responded()

                if self.data is None:
                    # First startup with inverter offline — create empty placeholder so the
                    # integration loads successfully. Regular polling will connect when the
                    # inverter comes back online. Sensors will show unavailable until then.
                    # (Issue #255: previously raised UpdateFailed → ConfigEntryNotReady which
                    # could require manual reload if HA exhausted its retry budget.)
                    _LOGGER.warning(
                        "Inverter unreachable at startup — integration loading with empty state. "
                        "Sensors will be unavailable until the inverter responds."
                    )
                    # GrowattData is imported at module level. A local import here made it
                    # local to the whole method, so the startup-failure path further down,
                    # which also builds a placeholder, raised UnboundLocalError (#479).
                    self.data = GrowattData()

                _LOGGER.debug("Inverter offline - applying smart offline behavior")

                # Check if we crossed midnight while offline
                current_date = datetime.now().date()
                if current_date > self._current_date:
                    _LOGGER.debug(
                        "[ENERGY_GUARD] Date changed while inverter offline (%s → %s) — "
                        "resetting daily totals and clearing retention",
                        self._current_date, current_date,
                    )
                    # Reset daily totals to 0
                    self.data.energy_today = 0
                    self.data.energy_to_grid_today = 0
                    self.data.load_energy_today = 0
                    self.data.energy_to_user_today = 0
                    self.data.charge_energy_today = 0
                    self.data.discharge_energy_today = 0
                    self.data.ac_charge_energy_today = 0
                    self.data.ac_discharge_energy_today = 0
                    self.data.op_discharge_energy_today = 0
                    self._current_date = current_date
                    # Clear daily retention for new day
                    self._retained_daily_totals = {}
                    self._daily_first_candidates = {}
                    self._daily_zero_streak = {}

                # Return existing data (sensors will apply offline behavior via get_sensor_value)
                return self.data

            # Inverter is responding!
            was_offline = not self._inverter_online
            self._inverter_online = True

            # Reset failure counter and restore normal polling if we were in slow mode
            if self._consecutive_failures >= self._failure_threshold:
                _LOGGER.info(
                    "Inverter back online after %d failures - restoring normal poll frequency to %s",
                    self._consecutive_failures,
                    self._normal_update_interval
                )
                self.update_interval = self._normal_update_interval
            self._consecutive_failures = 0

            # First success clears the never-responded state for good. Whatever the entry
            # is configured with demonstrably works, so the unit-ID suggestion would be
            # wrong from here on.
            if not self._ever_polled_successfully:
                self._ever_polled_successfully = True
                if self._unit_id_issue_raised:
                    self._unit_id_issue_raised = False
                    try:
                        ir.async_delete_issue(
                            self.hass,
                            DOMAIN,
                            f"unit_id_never_responded_{self.config_entry.entry_id}",
                        )
                    except Exception as err:
                        _LOGGER.debug("Could not clear unit ID repair issue: %s", err)

            # Update successful - record timestamp (timezone-aware)
            from datetime import timezone as tz
            self.last_successful_update = datetime.now()
            self.last_update_success_time = datetime.now(tz.utc)
            self._last_successful_read = datetime.now()

            # Check for date transition and stale daily total debouncing (Issue #225)
            current_date = datetime.now().date()
            current_time = datetime.now()

            if was_offline:
                # Inverter came back online after being offline.
                if current_date > self._current_date:
                    self._current_date = current_date

                if self._ever_had_real_data:
                    # Normal overnight/transient recovery: HA has been running continuously so
                    # _previous_day_totals holds the actual yesterday total. For morning wakeups,
                    # clear daily retention so the stale-value debounce can detect and reset values
                    # that the inverter hasn't cleared yet. _protect_energy_totals would otherwise
                    # preserve them and block the hardware's own midnight reset (Issue #225).
                    # For mid-day wakeups (brief offline events), retention is kept intact so
                    # ENERGY_GUARD continues protecting against transient 0-reads from the inverter
                    # restarting its counters mid-poll (Issue #284). _handle_midnight_reset() already
                    # clears retention at midnight, so the morning case is covered regardless.
                    hours_since_midnight = (current_time.hour * 60 + current_time.minute) / 60
                    is_morning_wakeup = hours_since_midnight < 10
                    _LOGGER.info(
                        "Inverter back online - %s",
                        "enabling daily total debouncing (morning wakeup)" if is_morning_wakeup
                        else "mid-day wakeup, retention preserved to protect against transient 0-reads"
                    )
                    if is_morning_wakeup:
                        if self._retained_daily_totals:
                            _LOGGER.debug(
                                "[ENERGY_GUARD] Clearing daily retention on morning wake-up (%d values). "
                                "energy_to_user_today was %.3f kWh, energy_today was %.3f kWh. "
                                "Hardware will now determine new values; spike guard remains active.",
                                len(self._retained_daily_totals),
                                self._retained_daily_totals.get('energy_to_user_today', 0.0),
                                self._retained_daily_totals.get('energy_today', 0.0),
                            )
                        self._retained_daily_totals = {}
                    else:
                        _LOGGER.debug(
                            "[ENERGY_GUARD] Mid-day wakeup (%.1fh since midnight) — "
                            "retention kept (%d values) to protect against transient 0-reads.",
                            hours_since_midnight,
                            len(self._retained_daily_totals),
                        )
                    self._just_came_online_time = current_time
                else:
                    # Cold-start recovery: integration just loaded (HA restart or config entry
                    # reload). _previous_day_totals is always empty here because it is never
                    # persisted — only populated at midnight during a live session. Stale
                    # detection cannot work without a real yesterday reference and produces only
                    # false-positives (e.g. small legitimate morning values < 0.1 kWh, or large
                    # mid-day values on big systems exceeding the 2 kWh/h rate heuristic).
                    # Storage-loaded retention in _retained_daily_totals already protects against
                    # inverter glitches returning 0, so stale detection is both redundant and
                    # harmful here.
                    _LOGGER.debug(
                        "Cold-start recovery — preserving storage-loaded daily retention (%d values), "
                        "skipping stale-value debounce (no yesterday totals available)",
                        len(self._retained_daily_totals)
                    )
                    # Do NOT set _just_came_online_time — leaves debounce window disabled.

                self._ever_had_real_data = True

            # Debounce stale daily totals for a window after wake-up
            # Many inverters report yesterday's values from volatile memory before resetting
            debounce_window = timedelta(minutes=15)  # 15-minute debounce window

            if self._just_came_online_time and (current_time - self._just_came_online_time) < debounce_window:
                # Within debounce window - check if daily totals look stale
                tolerance = 0.1  # 0.1 kWh tolerance for floating point comparison
                energy_today = getattr(data, 'energy_today', 0)
                yesterday_energy = self._previous_day_totals.get('energy_today', 0)

                # Stale data detection: value exactly matches yesterday's final reading.
                # The "suspiciously high for time of day" heuristic (hours * 2 kWh/h) was
                # removed — it produces false positives for high-output systems (e.g. WIT
                # 15KTL3 can legitimately read 50+ kWh on a mid-day reconnect) and the
                # spike guard in _protect_energy_totals handles genuinely bad values.
                is_stale = (abs(energy_today - yesterday_energy) < tolerance and energy_today > 0)

                _mins_since_wake = (current_time - self._just_came_online_time).total_seconds() / 60
                if is_stale:
                    _LOGGER.warning(
                        "[ENERGY_GUARD] Stale daily totals detected in debounce window "
                        "(%.1f min since wake-up): energy_today=%.3f kWh matches yesterday=%.3f kWh — "
                        "resetting all daily totals to 0",
                        _mins_since_wake,
                        energy_today, yesterday_energy,
                    )
                    # Reset stale daily totals to zero
                    data.energy_today = 0
                    data.energy_to_grid_today = 0
                    data.load_energy_today = 0
                    data.energy_to_user_today = 0
                    data.charge_energy_today = 0
                    data.discharge_energy_today = 0
                    data.grid_energy_today = 0
                    data.grid_import_energy_today = 0
                    # Clear retention so _protect_energy_totals doesn't undo this reset
                    self._retained_daily_totals = {}
                else:
                    _LOGGER.debug(
                        "[ENERGY_GUARD] Debounce window active (%.1f min since wake-up): "
                        "energy_today=%.3f kWh (yesterday=%.3f kWh) — "
                        "energy_to_user_today=%.3f kWh — values accepted as valid",
                        _mins_since_wake,
                        energy_today, yesterday_energy,
                        getattr(data, 'energy_to_user_today', 0.0),
                    )
            elif self._just_came_online_time:
                # Debounce window expired
                _LOGGER.debug("Debounce window expired - normal operation resumed")
                self._just_came_online_time = None

            # Check for cloud overrides on recently written registers
            await self._check_for_cloud_overrides(data, poll_start)

            # Gateway health — cheap counter comparison, raises at most once per session
            self._check_gateway_health()

            # Deliver pending clock-drift notification (populated by _check_inverter_clock
            # on the first successful poll; cleared immediately so it only fires once).
            # Profile mismatch found by the DTC re-check (#405). Raised as a repair issue
            # rather than acted on: this offers the correction, it does not impose it.
            if self._pending_profile_issue:
                info = self._pending_profile_issue
                self._pending_profile_issue = None
                try:
                    ir.async_create_issue(
                        self.hass,
                        DOMAIN,
                        f"profile_mismatch_{self.config_entry.entry_id}",
                        is_fixable=False,
                        severity=ir.IssueSeverity.WARNING,
                        translation_key="profile_mismatch",
                        translation_placeholders={
                            "dtc": info["dtc"],
                            "model": info["model"],
                            "suggested": info["suggested"],
                            "configured": info["configured"],
                            "configured_count": info["configured_count"],
                            "suggested_count": info["suggested_count"],
                        },
                        learn_more_url=(
                            "https://github.com/0xAHA/Growatt_ModbusTCP/blob/main/"
                            "docs/hardware/autodetection.md"
                        ),
                    )
                except Exception as err:
                    _LOGGER.debug("Could not create profile mismatch issue: %s", err)

            # Clear a stale profile_mismatch left over from a previous session. The recheck
            # sets this whenever the equivalence check now holds - which includes the case
            # that motivated it: an alias-table fix (#453) landing after the notice was
            # raised, with nothing to restore the two profiles' equivalence except an
            # update the user has now installed. Attempted unconditionally rather than
            # tracked against "did this session raise it" - that flag would reset on every
            # restart while the issue itself persists, which is the bug. Wrapped the same
            # way the create call above is, so a delete against an ID that was never raised
            # costs nothing worse than a debug line (#454, reported by @as-wallpen).
            if self._pending_profile_issue_clear:
                self._pending_profile_issue_clear = False
                try:
                    ir.async_delete_issue(
                        self.hass, DOMAIN, f"profile_mismatch_{self.config_entry.entry_id}",
                    )
                except Exception as err:
                    _LOGGER.debug("Could not clear profile mismatch issue: %s", err)

            if self._device_info_pending:
                self._device_info_pending = False
                self._async_sync_device_registry()

            if self._pending_clock_notification:
                notif = self._pending_clock_notification
                self._pending_clock_notification = None
                try:
                    await self.hass.services.async_call(
                        "persistent_notification", "create", notif
                    )
                except Exception as err:
                    _LOGGER.debug("Could not create clock drift notification: %s", err)

            # Protect energy totals from dormant-inverter zeros; persist immediately
            # so a HA restart between polls doesn't cause a backward step (Issue #285).
            # A newly validated battery power scale rides the same write (#434).
            scale_changed = self._note_validated_battery_power_scale()
            if self._protect_energy_totals(data) or scale_changed:
                await self._async_save_energy_totals()

            return data

        except Exception as err:
            was_online = self._inverter_online
            self._inverter_online = False
            self._consecutive_failures += 1

            # Log once on first transition (log-when-unavailable rule); subsequent failures at debug
            if was_online:
                _LOGGER.info(
                    "Inverter unavailable (error: %s) — entities will show unavailable until the inverter responds", err
                )
            else:
                _LOGGER.debug("Error fetching data from Growatt inverter: %s", err)

            # Adaptive polling: slow down after repeated failures
            if self._consecutive_failures == self._failure_threshold:
                _LOGGER.info(
                    "Inverter errors for %d consecutive polls - reducing poll frequency to %s",
                    self._failure_threshold,
                    self._offline_update_interval
                )
                self.update_interval = self._offline_update_interval

            # Keep last data if available
            if self.data is not None:
                _LOGGER.debug("Error fetching data, keeping last known data with offline behavior")
                return self.data
            # First startup with an exception — create placeholder instead of failing setup.
            # Without this, CancelledError (bootstrap timeout) or ConfigEntryNotReady would
            # prevent the integration loading until the inverter comes online. (Issue #255)
            _LOGGER.info(
                "Inverter unreachable at startup — integration loading with empty state. "
                "Sensors will be unavailable until the inverter responds."
            )
            self.data = GrowattData()
            return self.data

    def _apply_client_options(self) -> None:
        """Push per-poll config-entry options onto the client.

        Both fetch paths need this. It used to be duplicated inline in each, and the two
        copies drifted: v1.3.5 fixed the block-size parsing in the shared path only, so
        the direct path kept calling int() on the label the options flow now stores and
        raised ValueError on every poll — taking every entity unavailable for anyone not
        on a shared connection (Issue #367). One implementation, one place to fix.
        """
        opts = self.config_entry.options

        self._client._battery_voltage_range = opts.get("battery_voltage_range", "Auto-detect")

        # 0 = "Auto" — defer to the profile's own max_block_size (Issue #360).
        # resolve_block_size() accepts both the label the options flow stores and the
        # integers written by the broken v1.2.0-v1.3.4 selector.
        self._client._block_size_override = resolve_block_size(opts.get("max_block_size")) or None

        delay_s = opts.get("modbus_delay", 250) / 1000.0
        self._client._default_min_read_interval = delay_s
        if not self._client._backed_off:
            self._client.min_read_interval = delay_s

    def _fetch_data_shared(self) -> GrowattData | None:
        """Fetch data using the shared connection hub (holds hub lock for the full poll)."""
        hub = self._hub
        inter_slave_delay = self.config_entry.options.get(
            "inter_slave_delay", DEFAULT_INTER_SLAVE_DELAY_MS
        ) / 1000.0

        acquired = hub._lock.acquire(timeout=SHARED_LOCK_TIMEOUT)
        if not acquired:
            _LOGGER.warning(
                "Shared Modbus connection busy (lock timeout %ds) for %s:%s slave %s — skipping this poll",
                SHARED_LOCK_TIMEOUT,
                self.config.get(CONF_HOST),
                self.config.get(CONF_PORT),
                self.config.get(CONF_SLAVE_ID),
            )
            return None

        try:
            # Issue #364: reset the per-poll transport-error recovery budget before any
            # reads happen, so block-level reset+retry (read_input_registers /
            # read_holding_registers) gets a fresh allowance each poll instead of
            # accumulating across cycles or never resetting.
            hub.begin_poll()

            if not hub.ensure_connected():
                _LOGGER.warning(
                    "Shared Modbus connection could not connect to %s:%s",
                    self.config.get(CONF_HOST), self.config.get(CONF_PORT),
                )
                return None

            # Double-flush: the first flush clears bytes already in the TCP buffer.
            # A 30ms pause then lets any RS485 bytes still in transit through the
            # gateway arrive, so the second flush catches them too. Without the pause,
            # in-flight bytes arrive after the flush and cause TID mismatches on the
            # first read of this slave's poll.
            hub._flush_receive_buffer()
            time.sleep(0.030)
            hub._flush_receive_buffer()

            self._apply_client_options()

            data = self._client.read_all_data()
            if data is None:
                # The connection may be silently dead: pymodbus sync clients never
                # clear their socket on receive timeouts, so is_socket_open() stays
                # True and ensure_connected() would reuse the dead socket on every
                # poll until HA restarts. Force a real reconnect and retry once.
                hub.reset("poll returned no data")
                if hub.ensure_connected():
                    _LOGGER.info(
                        "Reconnected to %s:%s — retrying poll for slave %s",
                        self.config.get(CONF_HOST), self.config.get(CONF_PORT),
                        self.config.get(CONF_SLAVE_ID),
                    )
                    data = self._client.read_all_data()
                    if data is None:
                        # Still failing — drop the socket so the next scheduled poll
                        # starts from a clean connect instead of a stale session.
                        hub.reset("retry poll returned no data")

            if data is not None:
                if not self._identification_complete:
                    self._read_device_identification()
                self._refresh_inverter_clock()
                self._refresh_onoff()
                self._refresh_tou_schedule()
                self._recheck_profile_against_dtc()

            time.sleep(inter_slave_delay)
            return data

        except Exception as err:
            _LOGGER.warning("Error during shared data fetch for slave %s: %s",
                            self.config.get(CONF_SLAVE_ID), err)
            hub.reset("exception during poll")
            return None

        finally:
            # end_poll() is what closes a hub released mid-poll: release_ref() only
            # marks it and takes the lock best-effort, so if a poll was holding the bus
            # this is the moment the socket actually goes away. The lock is an RLock and
            # we still hold it, so calling it here closes under the lock rather than
            # racing whatever starts next. (For serial it also gives the port back
            # between polls, which is its original purpose.)
            try:
                hub.end_poll()
            finally:
                hub._lock.release()

    def _fetch_data(self) -> GrowattData | None:
        """Fetch data from the inverter (runs in executor)."""
        if self._hub is not None:
            return self._fetch_data_shared()

        # Hold the bus for the WHOLE poll, exactly as the shared path does.
        #
        # v1.8.10 gave the client a per-transaction lock, which stopped a read and a write
        # executing at the same instant but left the gap between blocks open - and this
        # path connects, reads many blocks, then disconnects. A write landing between two
        # blocks takes the bus legitimately, runs its own connect/disconnect cycle, and
        # closes the port out from under the poll. What comes back is the pair of errors
        # this was meant to remove:
        #
        #     [Errno 9]  Bad file descriptor              - poll reads a closed handle
        #     [Errno 11] Could not exclusively lock port  - write connects while poll holds it
        #
        # The unit that must be atomic is the poll, not the transaction. The lock is an
        # RLock and everything below runs in this one executor job, so the per-transaction
        # acquisitions inside re-enter rather than deadlock. Reported by @rinuskroon on
        # v1.8.10 (#398).
        #
        # Held per ATTEMPT, not across the retries (#501). Two entries on one RS485
        # adapter share this lock. When one inverter stops answering at dusk, a single
        # attempt can take several block timeouts, and three of them plus the pauses ran
        # past the other entry's 60 s lock timeout: an inverter still producing skipped
        # its polls and went unavailable. The pause between attempts is now taken with the
        # bus free, so the other entry polls in it.
        #
        # And only one attempt once the last poll failed. The retries exist for a
        # transient error on a working link; an inverter that has already failed a whole
        # poll is most likely asleep, and retrying it three times per cycle all night only
        # keeps the bus from everything else. It costs at most one poll interval of
        # recovery after a genuine glitch.
        attempts = 1 if self._consecutive_failures > 0 else DIRECT_POLL_ATTEMPTS
        # The same fact starts the waking-up state, in which the client ends an attempt
        # at its first silent block: an inverter just waking can answer its input range
        # and ignore every holding read for a minute or more (#515). It lasts past the
        # first answer - see _note_wake_progress.
        if self._consecutive_failures > 0:
            self._waking = True
            self._waking_answered_at = None
        self._client._poll_recovering = self._waking
        for attempt in range(attempts):
            if attempt:
                time.sleep(DIRECT_POLL_RETRY_DELAY)  # bus released - see above
            cut_short = False
            try:
                with self._client._bus("poll"):
                    # Scoped to the attempt, and ended before the bus is released, so a
                    # write's reads queued behind the poll are never treated as its own.
                    self._client.begin_poll_attempt()
                    try:
                        data = self._fetch_data_direct(attempt + 1, attempts)
                    finally:
                        cut_short = self._client.end_poll_attempt()
            except ModbusWriteError as err:
                _LOGGER.warning(
                    "Modbus bus busy for %s - skipping this poll: %s",
                    self.config.get(CONF_DEVICE_PATH) or self.config.get(CONF_HOST), err,
                )
                return None
            if data is not None:
                self._note_wake_progress(cut_short)
                return data
        return None

    def _note_wake_progress(self, cut_short: bool) -> None:
        """End the waking-up state once a poll gets through cleanly (#515).

        A MOD TL3-X answered its first poll after dawn and then stayed half-awake for
        about nine minutes: its next polls took 61, 31 and 84 s, chaining 12 s timeouts,
        and the 84 s one held the bus past the other entry's 60 s lock timeout. So the
        state is not over at the first answer, but at the first poll with no silent block.

        Capped at WAKE_RECOVERY_MAX_S from the first answer. A model whose map includes a
        range it never serves has a silent block in every poll, and would otherwise stop
        at it for good; with the cap it stops there only for those minutes after an
        outage.
        """
        if not self._waking:
            return
        now = time.monotonic()
        if self._waking_answered_at is None:
            self._waking_answered_at = now
        if not cut_short or now - self._waking_answered_at >= WAKE_RECOVERY_MAX_S:
            self._waking = False
            self._waking_answered_at = None
            # Read between polls too: a write skips its optional reads while waking.
            self._client._poll_recovering = False

    def _fetch_data_direct(self, attempt: int = 1, attempts: int = 1) -> GrowattData | None:
        """One poll attempt over a connection this client owns outright. Bus already held.

        Always leaves the connection closed on failure, so the next attempt - or the
        other entry on the same port - starts from a clean open.
        """
        try:
            # Ensure clean state before connecting - always disconnect first
            # This prevents file descriptor leaks from failed connection attempts
            try:
                self._client.disconnect()
            except Exception as err:
                _LOGGER.debug("Disconnect before connect raised exception (safe to ignore): %s", err)

            if not self._client.connect():
                _LOGGER.warning(
                    "Failed to connect to Growatt inverter (attempt %d/%d)", attempt, attempts
                )
                # CRITICAL: Always disconnect after failed connect to release serial port/socket
                try:
                    self._client.disconnect()
                except Exception as err:
                    _LOGGER.debug("Disconnect after failed connect raised exception: %s", err)
                return None

            self._apply_client_options()

            data = self._client.read_all_data()
            if data is not None:  # Success!
                # Lazily read device identification on the first successful connection.
                # Previously called during async_config_entry_first_refresh, but that
                # blocked the HA bootstrap executor and triggered a CancelledError on
                # slow/offline inverters. Called here while the connection is still open.
                #
                # Not while the inverter is still waking (#515). A MOD TL3-X half-way
                # through waking answered the firmware registers with "xx1.0" and
                # "xxxxxxxx0018"; read again once it was awake they were DL1.0 and
                # DLAA05510018. It is read on the first poll after waking ends.
                if not self._identification_complete and not self._waking:
                    self._read_device_identification()
                # Before the disconnect - this path closes the socket on its way out.
                self._refresh_inverter_clock()
                self._refresh_onoff()
                self._refresh_tou_schedule()
                self._recheck_profile_against_dtc()
                self._client.disconnect()
                return data

            _LOGGER.warning("Read returned None (attempt %d/%d)", attempt, attempts)

        except Exception as err:
            _LOGGER.warning(
                "Error during data fetch (attempt %d/%d): %s", attempt, attempts, err
            )

        # Failed: disconnect so nothing stale carries into the next attempt.
        try:
            self._client.disconnect()
        except Exception as err:
            _LOGGER.debug("Disconnect after failed attempt raised exception: %s", err)
        return None

    async def async_config_entry_first_refresh(self) -> None:
        """Load integration immediately without blocking on inverter connectivity.

        The default DataUpdateCoordinator implementation calls _async_update_data()
        which runs _fetch_data() in an executor — up to 3 TCP retries, each waiting
        for a connection timeout. During HA's bootstrap stage 2 this can exceed the
        global task timeout (CancelledError) and cancel integration setup entirely.

        Instead: restore persisted energy totals (fast, local storage only), set an
        empty GrowattData placeholder, and let the regular poll schedule handle the
        first real inverter read. All sensors show unavailable until then.

        Device identification (serial, firmware, model) is read lazily on the first
        successful poll inside _fetch_data when _serial_number is still empty.
        """
        # Restore persisted energy totals (local storage only — never blocks on network)
        await self._async_load_energy_totals()

        # Seed coordinator state so HA considers the entry loaded
        self.data = GrowattData()
        self.last_update_success = True

        # Schedule an immediate background poll so sensors populate right away
        # instead of waiting a full scan interval.  This runs after setup returns
        # so it cannot block HA's bootstrap stage-2 task timeout (Issue #262).
        self.hass.async_create_task(
            self.async_refresh(),
            name="growatt_modbus_initial_refresh",
        )
        _LOGGER.debug("Growatt Modbus: integration setup complete — immediate background poll scheduled.")
    
    async def _async_load_energy_totals(self) -> None:
        """Load persisted energy totals from HA storage."""
        try:
            stored = await self._energy_store.async_load()
            if stored is None:
                _LOGGER.debug("No persisted energy totals found (first run or storage cleared)")
                return
            # Lifetime totals: always restore (monotone increasing, never legitimately 0)
            for attr, value in stored.get("lifetime_totals", {}).items():
                if isinstance(value, (int, float)) and value > 0:
                    self._retained_lifetime_totals[attr] = float(value)
            # Daily totals: only restore if saved today
            today_str = datetime.now().date().isoformat()
            if stored.get("daily_totals_date") == today_str:
                for attr, value in stored.get("daily_totals", {}).items():
                    if isinstance(value, (int, float)) and value > 0:
                        self._retained_daily_totals[attr] = float(value)
            _LOGGER.debug(
                "Restored %d lifetime totals, %d daily totals from storage",
                len(self._retained_lifetime_totals), len(self._retained_daily_totals),
            )
            self._stored_payload = dict(stored)
            self._restore_battery_power_scale(stored)
        except Exception as err:
            _LOGGER.warning("Failed to load persisted energy totals (non-fatal): %s", err)

    def _restore_battery_power_scale(self, stored: dict) -> None:
        """Hand a previously validated battery power scale back to the client (#434).

        Runs at setup, which is also what runs after a reload - so whatever rebuilds the
        client on the reporter's gateway, the scale comes back with it instead of falling
        to the profile default and needing 500 W of load to be re-earned.
        """
        scale, reason = battery_power_scale_from_store(
            stored, self._profile_key_for_storage()
        )
        if scale is None:
            # At INFO, not debug. A reporter whose scale did not come back needs to know
            # which of these happened, and asking them to turn on debug and restart again
            # costs a day (#434).
            _LOGGER.info("Battery power scale not restored: %s", reason)
            return

        self._persisted_battery_power_scale = scale
        if self._client is not None:
            self._client.restore_battery_power_scale(scale)
        else:
            _LOGGER.info(
                "Battery power scale of %sW read from storage, but the client is not built "
                "yet - it will be re-detected instead", scale,
            )

    def _profile_key_for_storage(self) -> str:
        """Identifies the register map a stored scale was validated against."""
        client = self._client
        if client is None:
            return ""
        return str(client.register_map.get("name", ""))

    def _note_validated_battery_power_scale(self) -> bool:
        """Record a newly confirmed scale for persistence. True if it changed.

        Only a scale the detector fully validated this session is stored - never one that
        was itself restored, or a mis-detection would copy itself forward for ever (#406).
        """
        client = self._client
        if client is None:
            return False
        detected = getattr(client, "validated_battery_power_scale", None)
        if detected is None or detected == self._persisted_battery_power_scale:
            return False
        self._persisted_battery_power_scale = float(detected)
        _LOGGER.info(
            "Storing the validated battery power scale of %sW so it survives a reconnect "
            "or restart (#434)", detected,
        )
        return True

    async def _async_save_energy_totals(self) -> None:
        """Save energy retention dicts to HA storage."""
        try:
            payload = {
                "lifetime_totals": dict(self._retained_lifetime_totals),
                "daily_totals": dict(self._retained_daily_totals),
                "daily_totals_date": datetime.now().date().isoformat(),
            }
            # Never drop a scale this session has not restored - see the note in const.py.
            battery_power_scale_into_payload(
                payload,
                self._persisted_battery_power_scale,
                self._profile_key_for_storage(),
                previous=self._stored_payload,
            )
            await self._energy_store.async_save(payload)
            self._stored_payload = dict(payload)
        except Exception as err:
            _LOGGER.debug("Failed to save energy totals: %s", err)

    def _read_holding(self, address: int, count: int) -> list | None:
        """Read holding registers through the client, never past it (#426).

        These calls used to go to `self._client.client` - the raw pymodbus client inside the
        wrapper - which skips the branch that routes everything through the shared connection
        hub. pymodbus sync clients auto-connect on their first transaction, so each of those
        calls opened a SECOND socket to the gateway: one the hub never saw, never closed, and
        could not close, because the hub only owns its own client.

        That is the leak in #426. A clean start ended with two connections because setup
        opened one and the first device-identification read opened the other, and every reload
        added one more, since unload closes only the hub's. On a gateway with a five-client
        ceiling it exhausted the slots.

        Returns the registers, or None when the read failed or was not attempted - the same
        shape `GrowattModbus.read_holding_registers()` uses, rather than a pymodbus result
        object.
        """
        if not self._client:
            return None
        try:
            return self._client.read_holding_registers(address, count)
        except Exception as err:
            _LOGGER.debug("Holding read %d (+%d) failed: %s", address, count, err)
            return None

    def _read_device_identification(self):
        """Read device identification info (serial, firmware, inverter type)."""
        try:
            if not self._client:
                _LOGGER.warning("Cannot read device ID - client not initialized")
                return
            
            profile_key = self._register_map_key
            profile = REGISTER_MAPS.get(profile_key, {})
            
            # Determine which serial number registers to use
            # TL-X and TL-XH models use 3000-3015, others use 23-27
            is_tl_x_model = 'tl_x' in profile_key or 'tl_xh' in profile_key
            
            # Read serial number
            try:
                if is_tl_x_model:
                    # TL-X/TL-XH: registers 3000-3015 (30 characters)
                    registers = self._read_holding(3000, 15)
                else:
                    # Standard: registers 23-27 (10 characters)
                    registers = self._read_holding(23, 5)

                if registers:
                    self._serial_number = self._registers_to_ascii(registers)
                    _LOGGER.debug(f"Read serial number: {self._serial_number}")

                # Second place to look. `is_tl_x_model` tests a lower-case pattern against
                # the upper-case map key, so it never matches and everything reads 23-27 -
                # which works on the models that keep the serial there. A MID 25KTL3-XH
                # reads 23-27 as zeros and holds the serial at 3001-3005, so the device page
                # and diagnostics showed none (#485). Only consulted when 23-27 gave nothing,
                # so no model that reports a serial today changes.
                serial_found = bool(self._serial_number)
                if not serial_found:
                    fallback = self._read_holding(3000, 15)
                    candidate = self._registers_to_ascii(fallback) if fallback else ""
                    if candidate and candidate.isalnum():
                        self._serial_number = candidate
                        _LOGGER.debug("Read serial number from 3000-3014: %s", candidate)
            except Exception as e:
                _LOGGER.debug(f"Could not read serial number: {e}")
            
            # Read firmware version (registers 9-11)
            try:
                registers = self._read_holding(9, 3)
                if registers:
                    self._firmware_version = self._registers_to_ascii(registers)
                    _LOGGER.debug(f"Read firmware version: {self._firmware_version}")
            except Exception as e:
                _LOGGER.debug(f"Could not read firmware version: {e}")

            # Firmware build string (V1.39 holding 82-87, "FW Build No.").
            #
            # 9-11 is what V1.39 calls the firmware version, but it reads "AL1.0" on MIN
            # TL-XH units whose builds differ - ALBA130101 drops low SOC-limit writes and
            # ALBA180101 accepts them, and ALBA10010129 lacks VPP entirely where
            # ALBA18010122 has it. The build string is what tells them apart, and what the
            # Growatt portal shows as "Version" (@l4m4re, #458; #400, #449).
            #
            # Off-grid profiles are skipped: their holding 82+ are unrelated settings.
            if not profile.get("offgrid_protocol", False):
                try:
                    self._firmware_build = decode_firmware_build(self._read_holding(82, 6))
                    if self._firmware_build:
                        _LOGGER.debug("Read firmware build: %s", self._firmware_build)
                except Exception as e:
                    _LOGGER.debug(f"Could not read firmware build: {e}")

            # Read inverter type (registers 125-132)
            try:
                registers = self._read_holding(125, 8)
                if registers:
                    self._inverter_type = self._registers_to_ascii(registers)
                    _LOGGER.debug(f"Read inverter type: {self._inverter_type}")

                    # Parse model name from inverter type
                    self._model_name = self._parse_model_name(self._inverter_type, profile)
            except Exception as e:
                _LOGGER.debug(f"Could not read inverter type: {e}")
                # Fallback to profile name
                self._model_name = profile.get("name", "Unknown Model")

            # Read Protocol version (register 30099 for VPP, 73 for offgrid)
            # If readable, shows actual protocol version (e.g., 2.01, 2.02, etc.)
            if not profile.get("offgrid_protocol", False):
                try:
                    registers = self._read_holding(30099, 1)
                    if registers:
                        version_value = registers[0]
                        if version_value > 0:
                            self._vpp_protocol_raw = int(version_value)
                            # Format as version string (e.g., 201 -> "Protocol 2.01", 202 -> "Protocol 2.02")
                            major = version_value // 100
                            minor = version_value % 100
                            self._protocol_version = f"Protocol {major}.{minor:02d}"
                            _LOGGER.info(f"Detected protocol version: {self._protocol_version} (register 30099 = {version_value})")
                        else:
                            self._protocol_version = "Protocol Legacy"
                            _LOGGER.info("Protocol version register returned 0, using Protocol Legacy")
                    else:
                        # Register not available - likely legacy protocol
                        self._protocol_version = "Protocol Legacy"
                        _LOGGER.debug("Could not read register 30099, assuming Protocol Legacy")
                except Exception as e:
                    _LOGGER.debug(f"Could not read protocol version (30099): {e}")
                    self._protocol_version = "Protocol Legacy"
            else:
                # OffGrid profile selected
                try:
                    registers = self._read_holding(73, 1)
                    if registers:
                        version_value = registers[0]
                        if version_value > 0:
                            # Format as version string (e.g., 201 -> "Protocol 2.01", 202 -> "Protocol 2.02")
                            major = version_value // 100
                            minor = version_value % 100
                            self._protocol_version = f"Modbus {major}.{minor:02d}"
                            _LOGGER.info(f"Detected protocol version: {self._protocol_version} (register 73 = {version_value})")
                        else:
                            self._protocol_version = "OffGrid Modbus"
                            _LOGGER.info("Protocol version register returned 0, using OffGrid Modbus")
                    else:
                        # Register not available - likely legacy protocol
                        self._protocol_version = "OffGrid Modbus"
                        _LOGGER.debug("Could not read register 73, assuming OffGrid Modbus")
                except Exception as e:
                    _LOGGER.debug(f"Could not read protocol version (73): {e}")
                    self._protocol_version = "OffGrid Modbus"

            # Battery firmware (BCU version, VPP holding 30074-30076). Only where the profile
            # speaks VPP at all; an off-grid map must never touch the 30000 range.
            holding_map = profile.get("holding_registers", {})
            if (not profile.get("offgrid_protocol", False)
                    and any(addr >= 30000 for addr in holding_map)):
                try:
                    self._battery_firmware = decode_bcu_version(self._read_holding(30074, 3))
                except Exception as e:
                    _LOGGER.debug(f"Could not read battery firmware (30074-30076): {e}")

            # Identification is done once we have learned ANYTHING, not once we have the
            # serial (#438).
            #
            # The callers used to gate on `not self._serial_number`. On hardware whose
            # serial register answers with an empty string that condition is never
            # satisfied, so all six holding reads in this method repeated on every poll
            # for the life of the session - 56 polls, 56 identifications, 336 reads in one
            # reporter's hour-long capture, every one of them a chance for a transport
            # error on a gateway that was already dropping connections.
            #
            # Gating on "did we learn anything" keeps the behaviour that guard was for: an
            # inverter asleep at the first attempt answers none of these, learns nothing,
            # and is asked again on the next poll until it wakes. One that answers some of
            # them has told us what it is going to tell us, and asking again forever buys
            # a serial number that is never coming.
            #
            # Except when the poll was cut short (#515). Its skipped reads come back None
            # without being sent, and the protocol version then falls back to "Legacy" -
            # which counts as learning something. A MOD TL3-X waking at dawn was
            # "identified" as model, serial and firmware unknown on its first poll and
            # never asked again.
            cut_short = bool(getattr(self._client, '_attempt_silent', False))
            learned = any((
                self._serial_number,
                self._firmware_version,
                self._inverter_type,
                self._protocol_version,
            ))
            self._identification_complete = learned and not cut_short
            if self._identification_complete:
                self._device_info_pending = True
            if cut_short:
                _LOGGER.info(
                    "Inverter identification skipped - the inverter is still waking up; "
                    "it will be read on the next poll"
                )
                return

            # Consolidated identification summary — replaces scattered debug lines
            # with one INFO-level line visible in the default HA log.
            _LOGGER.info(
                "Inverter identified — model: %s | serial: %s | firmware: %s | %s",
                self._model_name or "unknown",
                self._serial_number or "unknown",
                self._firmware_version or "unknown",
                self._protocol_version or "unknown",
            )

            # Check inverter clock drift (stores notification if drift > threshold)
            self._check_inverter_clock(profile)

        except Exception as e:
            _LOGGER.error(f"Error reading device identification: {e}")

    def _check_inverter_clock(self, profile: dict) -> None:
        """Read inverter system time registers and compare to HA clock.

        If the drift exceeds _CLOCK_DRIFT_THRESHOLD_S, stores a dict in
        self._pending_clock_notification so that _async_update_data() can
        deliver a persistent HA notification on the event loop.

        Runs in the executor thread (called from _read_device_identification).
        Notification delivery MUST happen back on the event loop — do not call
        hass.services.async_call() directly from here.

        Register layout:
          VPP 2.01  — holding 30104–30109  [Year(2-digit), Month, Day, Hour, Min, Sec]
          V1.39/SPF — holding 45–50        [Year(2-digit), Month, Day, Hour, Min, Sec]
        """
        _CLOCK_DRIFT_THRESHOLD_S = 300  # 5 minutes

        is_vpp = (
            self._protocol_version is not None
            and self._protocol_version.startswith("Protocol ")
            and self._protocol_version != "Protocol Legacy"
        )

        try:
            if is_vpp:
                registers = self._read_holding(30104, 6)
            else:
                registers = self._read_holding(45, 6)

            if not registers or len(registers) < 6:
                _LOGGER.debug(
                    "Inverter clock registers not readable (protocol: %s)",
                    self._protocol_version,
                )
                return

            raw = registers  # [Year, Month, Day, Hour, Minute, Second]
            year = raw[0] + 2000 if raw[0] < 100 else raw[0]
            month, day, hour, minute, second = raw[1], raw[2], raw[3], raw[4], raw[5]

            try:
                inverter_dt = datetime(year, month, day, hour, minute, second)
            except ValueError:
                _LOGGER.debug("Inverter clock returned invalid values: %s", raw)
                return

            # Home Assistant's configured zone, not the host's. The RTC is wall-clock time
            # with no zone, and the clock sync writes it in HA's zone - so on a host running
            # in UTC (Docker without TZ, a dev container) the host clock reported a false
            # drift of the whole UTC offset, straight after a correct sync (@l4m4re, #458).
            ha_dt = dt_util.now().replace(tzinfo=None)
            drift_s = (inverter_dt - ha_dt).total_seconds()
            drift_abs = abs(drift_s)

            _LOGGER.info(
                "Inverter clock: %s | HA clock: %s | drift: %+.0f s",
                inverter_dt.strftime("%Y-%m-%d %H:%M:%S"),
                ha_dt.strftime("%Y-%m-%d %H:%M:%S"),
                drift_s,
            )

            # User-configurable, and 0 turns the notice off entirely (#439).
            #
            # Some plants cannot clear this at all. The Growatt portal's plant timezone
            # field offers fixed UTC offsets with no DST-aware zones, and the datalogger
            # pushes that offset to the inverter - so from late March to late October an
            # owner on UTC+2 is an hour out, structurally, with no portal setting that
            # fixes it. A sync is reverted by the dongle within about a minute, and a
            # scheduled one would fight it indefinitely and burn EEPROM writes for nothing.
            threshold_s = self.config_entry.options.get(
                "clock_drift_threshold_min", _CLOCK_DRIFT_THRESHOLD_S / 60) * 60
            if threshold_s <= 0:
                return

            if drift_abs > threshold_s:
                drift_min = drift_s / 60
                direction = "ahead of" if drift_s > 0 else "behind"

                # A whole-hour offset is a timezone, not drift.
                #
                # An RTC drifts gradually - seconds, then minutes - and does not arrive at
                # exactly 3600 s. Landing within a minute of a whole hour says the clock is
                # being *set* to a different zone, which is a different problem with a
                # different answer, and telling that owner to press Sync is advice that
                # cannot work: the datalogger overwrites it on its next push.
                hours_off = round(drift_abs / 3600)
                looks_like_timezone = hours_off >= 1 and abs(drift_abs - hours_off * 3600) <= 60

                if looks_like_timezone:
                    plural = "s" if hours_off != 1 else ""
                    message = (
                        f"The inverter's clock is **almost exactly {hours_off} hour{plural} "
                        f"{direction}** Home Assistant time.\n\n"
                        f"**Inverter time:** {inverter_dt.strftime('%Y-%m-%d %H:%M:%S')}\n"
                        f"**HA time:** {ha_dt.strftime('%Y-%m-%d %H:%M:%S')}\n\n"
                        f"**This is a timezone offset rather than clock drift.** A clock that "
                        f"is genuinely drifting does not land on a whole hour. The usual cause "
                        f"is the plant timezone in the Growatt portal, which offers fixed UTC "
                        f"offsets with no daylight-saving zones - so it is correct in winter "
                        f"and an hour out in summer. Your datalogger pushes that offset to the "
                        f"inverter.\n\n"
                        f"**Syncing will not hold** while the datalogger is attached: it "
                        f"overwrites the inverter's clock within a minute or two. Correct the "
                        f"plant timezone in the portal if it is simply wrong; if your zone "
                        f"observes daylight saving and the portal has no entry for it, there is "
                        f"nothing to correct and this notice can be turned off.\n\n"
                        f"**To stop this notice:** set **Clock Drift Warning** to 0 in the "
                        f"integration's options, or raise it above "
                        f"{hours_off * 60} minutes."
                    )
                else:
                    # Off-grid clock writes are confirmed working (#443) — same remedy for
                    # every profile now. is_clock_writable is kept as the check rather than
                    # inlining True, so a future model that genuinely cannot write its clock
                    # still gets an accurate notice instead of this one going stale again.
                    if getattr(self._client, "is_clock_writable", True):
                        remedy = (
                            "**To fix:** Enable the **Inverter Clock Sync** button on the "
                            "inverter device and press it, or call the "
                            "`growatt_modbus.sync_inverter_time` action. Failing that, set "
                            "the time via the ShinePhone app, the inverter LCD menu, or the "
                            "Growatt web portal."
                        )
                    else:
                        remedy = (
                            "**To fix:** set the time via the ShinePhone app or the "
                            "inverter's front panel. This model's clock can be read but not "
                            "set over Modbus."
                        )
                    message = (
                        f"The inverter's internal clock is **{abs(drift_min):.1f} minutes {direction}** "
                        f"Home Assistant time.\n\n"
                        f"**Inverter time:** {inverter_dt.strftime('%Y-%m-%d %H:%M:%S')}\n"
                        f"**HA time:** {ha_dt.strftime('%Y-%m-%d %H:%M:%S')}\n\n"
                        f"**Why this matters:** The inverter resets its daily energy counters "
                        f"at its own midnight, not HA midnight. A large clock offset causes daily "
                        f"energy sensors to reset at the wrong time, which can produce incorrect "
                        f"daily totals and confuse the energy dashboard.\n\n"
                        f"{remedy}"
                    )

                self._pending_clock_notification = {
                    "title": "Growatt: Inverter Clock Drift Detected",
                    "message": message,
                    "notification_id": "growatt_clock_drift",
                }

        except Exception as err:
            _LOGGER.debug("Could not check inverter clock: %s", err)

    @staticmethod
    def _summarise_register_ranges(addresses: list) -> str:
        """Compact string of polled register ranges, e.g. '0–124, 1000–1124, 31000–31199'.

        Addresses within 100 of each other are merged into one range.
        Used in the startup log so support questions can be answered without
        running the diagnostic scanner.
        """
        if not addresses:
            return "none"
        sorted_addrs = sorted(addresses)
        ranges = []
        start = prev = sorted_addrs[0]
        for addr in sorted_addrs[1:]:
            if addr - prev > 100:
                ranges.append(f"{start}–{prev}" if start != prev else str(start))
                start = addr
            prev = addr
        ranges.append(f"{start}–{prev}" if start != prev else str(start))
        return ", ".join(ranges)

    def _registers_to_ascii(self, registers):
        """Convert list of 16-bit registers to ASCII string."""
        ascii_bytes = []
        for reg in registers:
            high_byte = (reg >> 8) & 0xFF
            low_byte = reg & 0xFF
            ascii_bytes.extend([high_byte, low_byte])
        
        return bytes(ascii_bytes).decode('ascii', errors='ignore').strip('\x00').strip()

    def _parse_model_name(self, inverter_type: str, profile: dict) -> str:
        """
        Parse inverter type string to create proper model name.
        
        Examples:
        - "PV  10000" + MIN profile → "MIN-10000TL-X"
        - "PV  6000" + SPH profile → "SPH-6000"
        """
        if not inverter_type:
            return profile.get("name", "Unknown Model")
        
        # Extract capacity (power rating) from inverter type
        import re
        capacity_match = re.search(r'(\d+)', inverter_type)
        
        if not capacity_match:
            return profile.get("name", "Unknown Model")
        
        capacity = capacity_match.group(1)
        profile_name = profile.get("name", "")
        
        # Build model name based on series
        if "MIN" in profile_name:
            return f"MIN-{capacity}TL-X"
        elif "SPH-TL3" in profile_name:
            return f"SPH-TL3-{capacity}"
        elif "SPH" in profile_name:
            return f"SPH-{capacity}"
        elif "MID" in profile_name:
            return f"MID-{capacity}TL3-X"
        elif "MAX" in profile_name:
            return f"MAX-{capacity}TL3-X"
        elif "MOD" in profile_name:
            return f"MOD-{capacity}TL3-XH"
        elif "MAC" in profile_name:
            return f"MAC-{capacity}TL3-X"
        elif "TL-XH" in profile_name:
            if "US" in profile_name:
                return f"TL-XH-US-{capacity}"
            return f"TL-XH-{capacity}"
        elif "MIX" in profile_name:
            return f"MIX-{capacity}"
        elif "SPA" in profile_name:
            return f"SPA-{capacity}"
        elif "WIT" in profile_name:
            return f"WIT-TL3-{capacity}"
        else:
            return f"Growatt-{capacity}W"

    @property
    def device_info(self):
        """Return device information for Home Assistant (legacy compatibility).

        This property is maintained for backwards compatibility.
        New code should use get_device_info(device_type) instead.
        """
        return self.get_device_info(DEVICE_TYPE_INVERTER)

    def _via_parent_inverter(self, entry_id: str) -> dict:
        """How a child device points at the parent inverter, across HA versions.

        `DeviceInfo["via_device"]` took an identifier tuple. It is deprecated because
        identifiers are only unique *per config entry* and so no longer name one device;
        the replacement is `via_device_id`, an already-resolved device id, looked up with
        `async_get_device_id_by_identifier()` - a helper added alongside the deprecation in
        HA 2026.8. The old form warns now and raises from HA 2027.8.

        **We declare no minimum Home Assistant version**, in neither `hacs.json` nor
        `manifest.json`, so HACS offers our releases to any HA. Calling that helper
        unconditionally would raise `AttributeError` on anything older and leave every
        child device unbuilt - solar, grid, load and battery all gone. That is far worse
        than a deprecation line in the log, so the old form stays as the fallback until
        the floor moves (#416, reported by @Vict20).

        The parent is pre-created in `__init__.py` before the platforms are forwarded (the
        #224 race fix), which is exactly the precondition an id lookup needs.

        Returns the fragment to splat into a DeviceInfo dict.
        """
        identifier = (DOMAIN, f"{entry_id}_inverter")

        from homeassistant.helpers import device_registry as dr

        resolve = getattr(dr, "async_get_device_id_by_identifier", None)
        if resolve is None:
            return {"via_device": identifier}

        try:
            device_id = resolve(self.hass, identifier, config_entry_id=entry_id)
        except Exception as err:  # noqa: BLE001 - signature differences across versions
            _LOGGER.debug(
                "via_device_id lookup unavailable (%s); using the deprecated identifier "
                "form. Harmless until HA 2027.8.", err,
            )
            return {"via_device": identifier}

        if device_id is None:
            # Should not happen - the parent is pre-created before platforms load. Losing
            # the parent link keeps the device; raising here would lose the device.
            _LOGGER.debug(
                "Parent inverter device is not in the registry yet for %s; child device "
                "will be created without a parent link", entry_id,
            )
            return {}

        return {"via_device_id": device_id}

    @property
    def tou_legacy_locked(self) -> bool:
        """True when the legacy TOU controls cannot work on this firmware (#485)."""
        return tou_legacy_writes_locked(
            REGISTER_MAPS.get(self._register_map_key, {}), self._vpp_protocol_raw)

    @property
    def vpp_protocol_label(self) -> str:
        raw = self._vpp_protocol_raw
        return f"V{raw // 100}.{raw % 100:02d}" if isinstance(raw, int) else "unknown"

    @callback
    def _async_sync_device_registry(self) -> None:
        """Write what identification learned into the inverter's registry entry (#485)."""
        from homeassistant.helpers import device_registry as dr

        # Persist 30099 so the next setup can leave out controls this firmware rejects.
        if (isinstance(self._vpp_protocol_raw, int)
                and self.config_entry.data.get("vpp_protocol_raw") != self._vpp_protocol_raw):
            self.hass.config_entries.async_update_entry(
                self.config_entry,
                data={**self.config_entry.data, "vpp_protocol_raw": self._vpp_protocol_raw},
            )

        try:
            registry = dr.async_get(self.hass)
            # The Battery device carries the battery's own firmware (#486).
            for device_type in (DEVICE_TYPE_INVERTER, DEVICE_TYPE_BATTERY):
                info = self.get_device_info(device_type)
                (identifier,) = info["identifiers"]
                device = registry_device_by_identifier(
                    registry, identifier, self.entry.entry_id)
                if device is None:
                    continue
                current = {key: getattr(device, key, None) for key in DEVICE_REGISTRY_FIELDS}
                changes = device_registry_changes(current, info)
                if changes:
                    registry.async_update_device(device.id, **changes)
                    _LOGGER.debug("Device registry updated for %s with %s", device_type, sorted(changes))
        except Exception as err:  # noqa: BLE001 - cosmetic; must never fail a poll
            _LOGGER.debug("Could not update the device registry: %s", err)

    def get_device_info(self, device_type: str) -> dict:
        """Get device info for a specific device type.

        Args:
            device_type: One of DEVICE_TYPE_INVERTER, DEVICE_TYPE_SOLAR, etc.

        Returns:
            Device info dictionary for Home Assistant device registry
        """
        profile = REGISTER_MAPS[self._register_map_key]
        base_name = self.config[CONF_NAME]
        entry_id = self.entry.entry_id

        # Use parsed model name if available, otherwise fall back to profile name
        model = self._model_name if self._model_name else profile.get("name", "Unknown Model")

        # Main inverter device (parent)
        if device_type == DEVICE_TYPE_INVERTER:
            device_info = {
                "identifiers": {(DOMAIN, f"{entry_id}_inverter")},
                "name": base_name,
                "manufacturer": "Growatt",
                "model": model,
            }

            # Add serial number if available
            if self._serial_number:
                device_info["serial_number"] = self._serial_number

            # Add firmware version if available, with the build string where there is one
            if self._firmware_version and self._firmware_build:
                device_info["sw_version"] = f"{self._firmware_version} ({self._firmware_build})"
            elif self._firmware_version or self._firmware_build:
                device_info["sw_version"] = self._firmware_version or self._firmware_build

            # Add protocol version (VPP 2.01 or Legacy)
            if self._protocol_version:
                device_info["hw_version"] = self._protocol_version

            return device_info

        # All other devices reference the inverter as parent
        via_device = self._via_parent_inverter(entry_id)

        if device_type == DEVICE_TYPE_SOLAR:
            return {
                "identifiers": {(DOMAIN, f"{entry_id}_solar")},
                "name": f"{base_name} Solar",
                "manufacturer": "Growatt",
                "model": "Solar Production",
                **via_device,
            }

        elif device_type == DEVICE_TYPE_GRID:
            return {
                "identifiers": {(DOMAIN, f"{entry_id}_grid")},
                "name": f"{base_name} Grid",
                "manufacturer": "Growatt",
                "model": "Grid Connection",
                **via_device,
            }

        elif device_type == DEVICE_TYPE_LOAD:
            return {
                "identifiers": {(DOMAIN, f"{entry_id}_load")},
                "name": f"{base_name} Load",
                "manufacturer": "Growatt",
                "model": "Load Management",
                **via_device,
            }

        elif device_type == DEVICE_TYPE_BATTERY:
            return {
                "identifiers": {(DOMAIN, f"{entry_id}_battery")},
                "name": f"{base_name} Battery",
                "manufacturer": "Growatt",
                "model": "Battery Storage",
                **({"sw_version": self._battery_firmware} if self._battery_firmware else {}),
                **via_device,
            }

        elif device_type == DEVICE_TYPE_BACKUPBOX:
            return {
                "identifiers": {(DOMAIN, f"{entry_id}_backup_box")},
                "name": f"{base_name} Backup Box",
                "manufacturer": "Growatt",
                # V1.39 calls 3250-3342 the "Backup box"; VPP 30115 names it "SYN". It
                # said ARK, which is a Growatt battery line, so APX owners saw their
                # transfer switch labelled as someone else's battery (#460).
                "model": "Backup Box (SYN)",
                **via_device,
            }

        elif device_type == DEVICE_TYPE_EPS:
            return {
                "identifiers": {(DOMAIN, f"{entry_id}_eps")},
                "name": f"{base_name} EPS",
                "manufacturer": "Growatt",
                # V1.39 "UPS information (offline)", 1067-1079: the inverter's own
                # backup output, not the external SYN box above.
                "model": "EPS / UPS Output",
                **via_device,
            }

        # Default to inverter for unknown device types
        return self.get_device_info(DEVICE_TYPE_INVERTER)
