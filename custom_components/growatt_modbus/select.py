"""Select platform for Growatt Modbus Integration."""
import logging
import asyncio
from typing import Any

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.helpers.entity import EntityCategory
from homeassistant.exceptions import HomeAssistantError

from .tou_packing import (
    current_pair as tou_current_pair,
    publish as tou_publish,
    with_enable as tou_with_enable,
    with_priority as tou_with_priority,
)
from .const import (
    DOMAIN,
    WRITABLE_REGISTERS,
    CONF_REGISTER_MAP,
    get_device_type_for_control,
    hold_tou_periods,
    is_read_only_register,
    DEVICE_TYPE_BATTERY,
    MOD_TOU_PERIODS,
    VPP_CONTROL_AVAILABILITY_FLAG,
    TOU_LOCKED_MESSAGE,
    vpp_mode_from_registers,
)
from .coordinator import GrowattModbusCoordinator
from .entity import GrowattEntity
from .growatt_modbus import ModbusWriteError, RATE_LIMITED_MESSAGE, read_back_note

_LOGGER = logging.getLogger(__name__)

# Writable platform — serialise. See number.py for the reasoning.
PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Growatt Modbus select entities."""
    coordinator = config_entry.runtime_data
    
    # Get the register map for this inverter
    register_map_name = config_entry.data.get(CONF_REGISTER_MAP)
    from .const import REGISTER_MAPS
    register_map = REGISTER_MAPS.get(register_map_name, {})
    holding_registers = register_map.get('holding_registers', {})
    
    entities: list[SelectEntity] = []

    # ---------------------------------------------------------------------
    # WIT-specific control (VPP remote work_mode) - only when WIT register map
    # is selected. This avoids relying on global WRITABLE_REGISTERS collisions.
    # ---------------------------------------------------------------------
    is_wit = str(register_map_name).upper() in ("WIT_4000_15000TL3", "WIT_29900_50000TL3_XHU")
    if is_wit:
        if 202 in holding_registers:
            entities.append(GrowattWitWorkModeSelect(coordinator, config_entry))

        # VPP Battery Mode (uses 30100, 30407, 30409, 30410, 30411, 30412-30414)
        entities.append(GrowattWitVppBatteryModeSelect(coordinator, config_entry))

        # VPP TOU Default Mode (30476) - behavior outside scheduled periods
        if 30476 in holding_registers:
            entities.append(GrowattWitVppTouDefaultModeSelect(coordinator, config_entry))

        # VPP Remote Control selects (30100, 30200, 30407)
        for control_name in ['control_authority', 'remote_power_control_enable', 'vpp_export_limit_enable']:
            if control_name in WRITABLE_REGISTERS:
                control_config = WRITABLE_REGISTERS[control_name]
                register_num = control_config['register']
                if register_num in holding_registers:
                    entities.append(
                        GrowattGenericSelect(coordinator, config_entry, control_name, control_config)
                    )
                    _LOGGER.info("%s control enabled (register %d found)", control_name, register_num)

        if entities:
            entry_name = config_entry.data.get("name", config_entry.title)
            _LOGGER.info("Created %d WIT select entities for %s", len(entities), entry_name)
            async_add_entities(entities)
        return

    # ---------------------------------------------------------------------
    # Non-WIT: auto-generate selects from WRITABLE_REGISTERS
    # ---------------------------------------------------------------------

    # Auto-generate select entities for all writable registers with 'options'
    for control_name, control_config in WRITABLE_REGISTERS.items():
        if 'options' not in control_config:
            continue  # Skip number controls

        register_num = control_config['register']
        if register_num not in holding_registers:
            continue  # Skip if register not in this profile

        # A profile marking the register read-only means "this model has the address but
        # will not accept a write" — so do not offer a control for it (#374). See
        # is_read_only_register() for what v1.6.0 shipped by assuming this already worked.
        if is_read_only_register(holding_registers.get(register_num)):
            _LOGGER.debug(
                "Skipping %s: register %d is read-only on this profile",
                control_name, register_num,
            )
            continue

        # Profile-specific filter: only_profiles restricts to named maps; not_profiles excludes them
        _only = control_config.get('only_profiles')
        if _only and register_map_name not in _only:
            continue
        _not = control_config.get('not_profiles')
        if _not and register_map_name in _not:
            continue

        # allow_grid_charge is handled by GrowattAllowGridChargeSelect below
        if control_name == 'allow_grid_charge':
            continue

        # VPP export limit requires live confirmation that the inverter responds to 30200
        if control_name == 'vpp_export_limit_enable':
            if coordinator.data is None or not coordinator.data.vpp_export_limit_available:
                _LOGGER.debug("Skipping vpp_export_limit_enable: register 30200 not confirmed responsive")
                continue

        # control_authority requires live confirmation that the inverter responds to 30100
        if control_name == 'control_authority':
            if coordinator.data is None or not coordinator.data.vpp_control_authority_available:
                _LOGGER.debug("Skipping control_authority: register 30100 not confirmed responsive")
                continue

        entities.append(
            GrowattGenericSelect(coordinator, config_entry, control_name, control_config)
        )
        _LOGGER.info("%s control enabled (register %d found)", control_name, register_num)

    # MOD TL3-XH TOU priority and enable selects (9 periods × 2 = 18 entities)
    # Not offered at all on firmware that rejects legacy TOU writes, once that is known
    # (#485). Unknown at first setup: the entities then go unavailable once identified.
    if 3038 in holding_registers and coordinator.tou_legacy_locked:
        _LOGGER.info("MOD TOU controls not created: this firmware (VPP %s) does not accept "
                     "TOU changes over Modbus (#485)", coordinator.vpp_protocol_label)
    elif 3038 in holding_registers:
        # A profile whose TOU writes are unconfirmed creates these disabled (#400).
        tou_off = REGISTER_MAPS.get(register_map_name, {}).get('tou_disabled_by_default', False)
        for period_def in MOD_TOU_PERIODS:
            for cls in (GrowattModTouPriority, GrowattModTouEnable):
                entity = cls(coordinator, config_entry, period_def)
                if tou_off:
                    entity._attr_entity_registry_enabled_default = False
                entities.append(entity)
        _LOGGER.info("MOD TOU priority/enable controls enabled (%d select entities for %d periods)",
                     len(MOD_TOU_PERIODS) * 2, len(MOD_TOU_PERIODS))

    # Allow Grid Charge (register 3049). On MOD this gates TOU persistence; MIN TL-XH
    # exposes the same address only after its app setting matched a direct read (#400).
    if 3049 in holding_registers:
        entity = GrowattAllowGridChargeSelect(coordinator, config_entry)
        if REGISTER_MAPS.get(register_map_name, {}).get(
            'allow_grid_charge_disabled_by_default', False
        ):
            entity._attr_entity_registry_enabled_default = False
        entities.append(entity)
        _LOGGER.info("Allow Grid Charge control enabled (register 3049)")

    if entities:
        entry_name = config_entry.data.get("name", config_entry.title)
        _LOGGER.info("Created %d select entities for %s", len(entities), entry_name)
        async_add_entities(entities)

    # Deferred registration for VPP controls that require live hardware confirmation.
    # vpp_export_limit_enable and control_authority are only created once the inverter
    # has confirmed the relevant registers respond (vpp_export_limit_available /
    # vpp_control_authority_available flags set during first real poll). Because
    # async_config_entry_first_refresh seeds coordinator.data with an empty placeholder,
    # these flags are always False at setup time — so the controls are always skipped.
    # Register a coordinator listener that adds them once real data arrives. (Issue #262)
    deferred_vpp: list[tuple[str, dict]] = []
    for ctrl in ("vpp_export_limit_enable", "control_authority"):
        if ctrl not in WRITABLE_REGISTERS:
            continue
        cfg = WRITABLE_REGISTERS[ctrl]
        if cfg["register"] not in holding_registers:
            continue
        # Read-only on this profile, so there is nothing to defer — it is not "skipped
        # pending data", it is withheld deliberately (#374).
        #
        # This check has to be here as well as in the loop above, or the two paths
        # disagree: on the reported MOD install control_authority was skipped at setup
        # for want of live data, then added 8 seconds later by this path once the first
        # poll confirmed 30100 answers. Gating only the setup loop would have fixed four
        # of the five controls and left this one.
        if is_read_only_register(holding_registers.get(cfg["register"])):
            continue
        # Only defer if it was actually skipped above (flag was False at setup time)
        already_created = any(
            getattr(e, "_control_name", None) == ctrl for e in entities
        )
        if not already_created:
            deferred_vpp.append((ctrl, cfg))

    if deferred_vpp:
        _LOGGER.debug(
            "%d VPP select(s) deferred pending first real inverter data: %s",
            len(deferred_vpp),
            [ctrl for ctrl, _ in deferred_vpp],
        )

        listener_removed = False

        @callback
        def _remove_vpp_listener_once() -> None:
            nonlocal listener_removed
            if listener_removed:
                return
            listener_removed = True
            _remove_vpp_listener()

        @callback
        def _async_check_deferred_vpp() -> None:
            if not coordinator.has_real_data:
                return
            new_entities: list[SelectEntity] = []
            still_waiting: list[tuple[str, dict]] = []
            for ctrl_name, ctrl_cfg in deferred_vpp:
                available = (
                    coordinator.data.vpp_export_limit_available
                    if ctrl_name == "vpp_export_limit_enable"
                    else coordinator.data.vpp_control_authority_available
                )
                if available:
                    new_entities.append(
                        GrowattGenericSelect(coordinator, config_entry, ctrl_name, ctrl_cfg)
                    )
                    _LOGGER.debug("Deferred VPP control %s now available — adding entity", ctrl_name)
                else:
                    still_waiting.append((ctrl_name, ctrl_cfg))
            deferred_vpp.clear()
            deferred_vpp.extend(still_waiting)
            if new_entities:
                async_add_entities(new_entities)
            if not deferred_vpp:
                _remove_vpp_listener_once()

        _remove_vpp_listener = coordinator.async_add_listener(_async_check_deferred_vpp)
        config_entry.async_on_unload(_remove_vpp_listener_once)


class GrowattGenericSelect(GrowattEntity, SelectEntity):
    """Generic select entity for any control with options."""

    # has_entity_name comes from GrowattEntity, as do unique_id and device_info.
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        coordinator: GrowattModbusCoordinator,
        config_entry: ConfigEntry,
        control_name: str,
        control_config: dict,
    ) -> None:
        """Initialize the select entity."""
        super().__init__(
            coordinator,
            config_entry,
            control_name,
            get_device_type_for_control(control_name),
        )

        self._control_name = control_name
        self._control_config = control_config

        # Same mechanism number.py has carried since #384, absent here until #373 needed it.
        # Three of the five VPP controls are selects, so without this the pair would have
        # shipped half disabled - and control_authority, the one that matters most, is one
        # of them.
        if control_config.get('disabled_by_default'):
            self._attr_entity_registry_enabled_default = False

        # Generate friendly name (e.g., "output_config" -> "Output Config"), unless the
        # control carries an explicit label.
        #
        # The label exists because a few control names do not describe what the register
        # actually is. The SPH time-slot blocks are the clearest case (#386): the registers
        # at 1080-1088 are named ..._7/8/9 here but Protocol V1.39 calls them Grid First
        # 1/2/3, which is also what the Growatt app shows. A reporter had to work that out by
        # experiment. The names cannot be changed without changing entity IDs and breaking
        # everyone's automations, so the display name is corrected instead - the same remedy
        # used for two SPH controls in #362.
        friendly_name = control_config.get('label') or control_name.replace('_', ' ').title()
        self._attr_name = friendly_name

        # Set icon based on control type
        self._attr_icon = self._get_icon(control_name)

        # Set options from control_config
        self._attr_options = list(control_config['options'].values())

    def _get_icon(self, control_name: str) -> str:
        """Get icon based on control name."""
        icon_map = {
            'export_limit_mode': 'mdi:transmission-tower-export',
            'output_config': 'mdi:power-plug',
            'charge_config': 'mdi:battery-charging',
            'ac_input_mode': 'mdi:power-socket',
            'battery_type': 'mdi:battery',
        }
        return icon_map.get(control_name, 'mdi:tune')

    @property
    def available(self) -> bool:
        """Unavailable while the backing VPP block was not read this poll.

        Registers 30100 / 30200-30201 / 30407-30410 are optional best-effort reads. When
        a block is missed, GrowattData carries its dataclass default (0), which would
        otherwise be published as a real "Disabled"/0 setting. Reporting unavailable is
        the same choice the sensor platform makes for a reading that was not taken.
        Controls not backed by such a block have no entry in the map and are unaffected.
        """
        if not super().available:
            return False
        flag = VPP_CONTROL_AVAILABILITY_FLAG.get(self._control_name)
        if flag is None:
            return True
        data = self.coordinator.data
        return bool(data is not None and getattr(data, flag, False))

    @property
    def current_option(self) -> str | None:
        """Return the current selected option."""
        data = self.coordinator.data
        if data is None:
            return None

        # A block that was not read this poll carries dataclass defaults - report unknown
        # rather than a fabricated value (see available()). Kept in addition to the
        # availability gate because Home Assistant keeps the last state of an unavailable
        # entity, and a 0 written there once would linger as a plausible-looking value.
        flag = VPP_CONTROL_AVAILABILITY_FLAG.get(self._control_name)
        if flag is not None and not getattr(data, flag, False):
            return None

        # Read raw value from coordinator data
        raw_value = getattr(data, self._control_name, None)
        if raw_value is None:
            return None

        # Map numeric value to friendly name
        options_map = self._control_config['options']
        return options_map.get(int(raw_value))

    async def async_select_option(self, option: str) -> None:
        """Change the selected option."""
        # Reverse lookup: friendly name -> numeric value
        options_map = self._control_config['options']
        value = next((k for k, v in options_map.items() if v == option), None)

        if value is None:
            _LOGGER.error("Invalid option selected: %s", option)
            return

        # Look up register address from profile (supports multiple profiles with same control name)
        register_addr = self.coordinator.modbus_client._find_register_by_name(self._control_name)
        if not register_addr:
            # Fallback to hardcoded register if not in profile
            register_addr = self._control_config['register']
            _LOGGER.debug("Using fallback register %d for %s", register_addr, self._control_name)

        # WIT side-effect: disabling control_authority (30100=0) transiently resets register 122
        # (export_limit_mode) to 0. On older WIT firmware it may not auto-restore when re-enabled.
        # Save before disabling so we can restore after re-enabling.
        is_wit = 'WIT' in self.coordinator.modbus_client.register_map.get('name', '')
        if self._control_name == 'control_authority' and is_wit:
            if value == 0:
                saved = await self.hass.async_add_executor_job(
                    self.coordinator.modbus_client.read_holding_registers, 122, 1
                )
                self.coordinator._saved_export_limit_mode_wit = saved[0] if saved else 0
                _LOGGER.debug(
                    "WIT: saved export_limit_mode=%d before disabling control authority",
                    self.coordinator._saved_export_limit_mode_wit,
                )

        # Stored settings opt in to a read before the write, so an unchanged value is not
        # sent (#510) - the same check number.py has carried since #384. A failed read
        # proceeds with the write: skipping it would silently drop the user's request.
        if self._control_config.get('skip_unchanged'):
            current = await self.hass.async_add_executor_job(
                self.coordinator.modbus_client.read_holding_registers, register_addr, 1
            )
            if current and int(current[0]) == value:
                _LOGGER.info("%s already reads %s (value=%d) - not writing register %d",
                             self._control_name, option, value, register_addr)
                return
            if not current:
                _LOGGER.debug("%s: could not read register %d before writing - writing anyway",
                              self._control_name, register_addr)

        # Write to Modbus register with read-back verification
        try:
            write_ok, verified = await self.hass.async_add_executor_job(
                self.coordinator.modbus_client.write_register_verified,
                register_addr,
                value,
            )
        except ModbusWriteError:
            _LOGGER.error("Failed to write %s (register %d)", self._control_name, register_addr)
            return

        if not write_ok:
            raise HomeAssistantError(RATE_LIMITED_MESSAGE.format(name=self._control_name))

        if write_ok:
            if verified:
                _LOGGER.info("Set %s to %s (value=%d, %s)", self._control_name, option, value,
                             read_back_note(self.coordinator.modbus_client))
            else:
                _LOGGER.warning(
                    "%s: write succeeded but value reverted. Possible causes: "
                    "ShineWiFi/cloud dongle overriding local writes, inverter firmware "
                    "rejecting the value, or a prerequisite setting not enabled.",
                    self._control_name,
                )
            self.coordinator.track_write(register_addr, value, self._control_name)

            # WIT: restore export_limit_mode after re-enabling control authority
            if self._control_name == 'control_authority' and is_wit and value == 1:
                saved = self.coordinator._saved_export_limit_mode_wit
                if saved > 0:
                    await asyncio.sleep(0.3)
                    restored = await self.hass.async_add_executor_job(
                        self.coordinator.modbus_client.write_register, 122, saved
                    )
                    if restored:
                        _LOGGER.info(
                            "WIT: restored export_limit_mode=%d after re-enabling control authority",
                            saved,
                        )
                    else:
                        _LOGGER.warning(
                            "WIT: failed to restore export_limit_mode=%d after re-enabling control authority",
                            saved,
                        )

            await self.coordinator.async_request_refresh()



class GrowattWitWorkModeSelect(GrowattEntity, SelectEntity):
    """WIT VPP: Work mode / remote command (holding register 202)."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:battery-clock"
    _attr_options = ["Standby", "Charge", "Discharge"]

    def __init__(
        self,
        coordinator: GrowattModbusCoordinator,
        config_entry: ConfigEntry,
    ) -> None:
        super().__init__(
            coordinator,
            config_entry,
            "work_mode",
            get_device_type_for_control("work_mode"),
        )
        self._attr_name = "Work Mode"


    @property
    def current_option(self) -> str | None:
        # Prefer the last command we sent.
        last_mode = getattr(self.coordinator, "wit_last_work_mode", None)
        if isinstance(last_mode, int) and last_mode in (0, 1, 2):
            return {0: "Standby", 1: "Charge", 2: "Discharge"}[last_mode]

        # Fallback: try coordinator data if available.
        data = self.coordinator.data
        if data is None:
            return None
        raw_value = getattr(data, "work_mode", None)
        if raw_value is None:
            return None
        return {0: "Standby", 1: "Charge", 2: "Discharge"}.get(int(raw_value))

    async def async_select_option(self, option: str) -> None:
        value_map = {"Standby": 0, "Charge": 1, "Discharge": 2}
        value = value_map.get(option)
        if value is None:
            _LOGGER.error("[WIT] Invalid work_mode option: %s", option)
            return

        _LOGGER.debug("[WIT] Writing work_mode (202) = %d", value)
        try:
            success = await self.hass.async_add_executor_job(
                self.coordinator.modbus_client.write_register,
                202,
                value,
            )
        except Exception as err:  # noqa: BLE001
            _LOGGER.exception("[WIT] work_mode write failed: %s", err)
            return

        if success:
            setattr(self.coordinator, "wit_last_work_mode", int(value))
            _LOGGER.info("[WIT] Set work_mode to %s", option)

            # If we have a previously set power rate (>0), re-apply it after
            # setting work_mode. This matches field-tested manual sequences.
            last_power = getattr(self.coordinator, "wit_last_power_rate", None)
            if isinstance(last_power, int) and last_power > 0 and value in (1, 2):
                await asyncio.sleep(0.4)
                _LOGGER.debug("[WIT] Re-applying active_power_rate (201) = %d", last_power)
                try:
                    await self.hass.async_add_executor_job(
                        self.coordinator.modbus_client.write_register,
                        201,
                        last_power,
                    )
                except Exception as err:  # noqa: BLE001
                    _LOGGER.exception("[WIT] power re-apply failed: %s", err)

            await self.coordinator.async_request_refresh()
        else:
            _LOGGER.error("[WIT] Failed to write work_mode")


class GrowattWitVppBatteryModeSelect(GrowattEntity, SelectEntity):
    """WIT VPP: Battery mode via VPP protocol registers (30xxx).

    This uses the correct VPP protocol registers for WIT inverters:
    - 30100: VPP Control Authority (must be 1)
    - 30407: Remote Power Control Enable (0=off, 1=on)
    - 30409: Remote Power Percent (+100=charge, -100=discharge)
    - 30410: AC Charging Enable (required for grid charging)
    - 30411: Number of TOU periods
    - 30412-30414: TOU Period 1 (start, end, power)

    CRITICAL - HOLD Mode Implementation:
    - Simply setting 30407=0 returns to SELF-CONSUMPTION, NOT true HOLD!
    - In self-consumption, battery WILL discharge to supply house load
    - HOLD uses a TOU workaround instead: Set +1% charge via TOU period
    - On WIT this was reported as an idle state; see below for what MOD and MIN measure
    - WARNING: +1% = HOLD, but -1% = FULL DISCHARGE (asymmetric behavior!)

    The asymmetry above is a WIT observation and should not be assumed to generalise.
    On a MOD 6000-15000TL3-XH (DTC 5400) it did NOT reproduce on the DIRECT branch:
    over ~950 W of house load with no PV, +1% and -1% both collapsed discharge to
    ~190 W and handed the load to the grid, differing by 26 W across n=48 and n=52
    samples - inside the noise of a varying house load, with SoC flat in both. So on
    that firmware the sign made no difference and -1% did not produce a full discharge.

    That null is on the direct branch (30409 + 30408 + 30407 + 30100). The HOLD path
    below uses the ROSTER branch (30412-30414 + 30411), which is a different route
    through the same block - and 30407 selects between them (#349).

    Measured on the roster branch since (#400): the workaround is close to idle but not
    zero on either non-WIT family tested. A MOD 10KTL3-XH (DTC 5400) under this exact HOLD
    sequence, at night with no PV, settled at about +140 W (charging) for four minutes; the
    direct branch at 30409 = 0 with 30410 = 0 sat at about -140 W instead - the same offset
    on the opposite side. A MIN 4200TL-XH (DTC 5100) charged at roughly 270-310 W under
    roster +1% with AC charge on. HOLD writes 30410 = 1 on every entry, which is what puts
    it on the charging side. No metered WIT result has been posted to compare against.

    NOTE: Legacy registers 201/202 do NOT work on WIT inverters!
    """

    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:battery-clock"
    _attr_options = ["Hold", "Charge", "Discharge"]

    # VPP Register addresses
    VPP_CONTROL_AUTHORITY = 30100
    VPP_REMOTE_POWER_ENABLE = 30407
    VPP_REMOTE_POWER_PERCENT = 30409
    VPP_AC_CHARGE_ENABLE = 30410
    VPP_TOU_NUM_PERIODS = 30411
    VPP_TOU_PERIOD1_BASE = 30412

    def __init__(
        self,
        coordinator: GrowattModbusCoordinator,
        config_entry: ConfigEntry,
    ) -> None:
        super().__init__(
            coordinator,
            config_entry,
            "vpp_battery_mode",
            get_device_type_for_control("work_mode"),
        )
        self._attr_name = "Mode (VPP)"


    @property
    def current_option(self) -> str | None:
        # What the inverter's registers say first, then the last command sent from here.
        # Never a default: "Hold" invented after a restart read as "no charge running"
        # while 9 kW was flowing (#481).
        derived = vpp_mode_from_registers(self.coordinator.data)
        if derived is not None:
            return derived
        last_mode = getattr(self.coordinator, "wit_vpp_last_mode", None)
        if last_mode in ("Hold", "Charge", "Discharge"):
            return last_mode
        return None

    async def async_select_option(self, option: str) -> None:
        if option not in ("Hold", "Charge", "Discharge"):
            _LOGGER.error("[WIT-VPP] Invalid battery mode option: %s", option)
            return

        _LOGGER.info("[WIT-VPP] Setting battery mode to %s", option)

        try:
            applied = await self.hass.async_add_executor_job(self._apply_mode, option)
        except Exception as err:  # noqa: BLE001
            _LOGGER.exception("[WIT-VPP] Failed to set battery mode: %s", err)
            return

        if not applied:
            return

        # Store last mode for UI feedback (only reached if all writes succeeded)
        setattr(self.coordinator, "wit_vpp_last_mode", option)
        _LOGGER.info("[WIT-VPP] Successfully set battery mode to %s", option)
        await self.coordinator.async_request_refresh()

    def _apply_mode(self, option: str) -> bool:
        """Write the whole mode sequence, holding the bus for its duration.

        Runs in a single executor job on purpose (#331). Each write used to be its own
        job taking the shared lock separately, which meant a poll could land between them
        and any one acquisition could time out — leaving the inverter with control
        authority granted and no power setpoint, or a TOU period with no period count.
        A half-applied VPP command is worse than one that plainly failed.

        Both parts matter: `write_batch` holds the bus, and running on one thread is what
        lets the individual writes re-enter the lock rather than deadlock on it.
        """
        client = self.coordinator.modbus_client

        with client.write_batch(f"WIT VPP mode -> {option}"):
            # Step 1: Enable VPP control authority (persists across power cycles)
            _LOGGER.debug("[WIT-VPP] Enabling VPP control authority (30100=1)")
            client.write_register(self.VPP_CONTROL_AUTHORITY, 1)

            if option == "Hold":
                # HOLD: Use TOU +1% charge workaround to get close to idle
                # Simply disabling remote control (30407=0) returns to self-consumption
                # where battery WILL discharge! Close to idle, not zero - see docstring.
                # CRITICAL: +1% = HOLD, but -1% = FULL DISCHARGE (asymmetric!)
                _LOGGER.debug("[WIT-VPP] Setting HOLD mode via TOU +1%% workaround")

                # Enable AC charging (required for TOU charge to work)
                # FC 0x06 first, FC 0x10 if refused: 30410 accepts only Write Multiple
                # Registers on some WIT models (#353). A plain warning here meant grid
                # charging silently never engaged while every other write succeeded.
                if not client.write_single_register_any_fc(self.VPP_AC_CHARGE_ENABLE, 1):
                    _LOGGER.warning(
                        "[WIT-VPP] AC charge enable (30410) refused both FC 0x06 and "
                        "FC 0x10 - grid charging will not engage"
                    )

                # Select the roster branch before writing into it (#400).
                #
                # 30407 chooses between the two routes through this block: the direct
                # setpoint (30409 + 30408) and the roster (30412+ + 30411). Charge and
                # Discharge both set it to 1 for the direct branch and never clear it, and
                # Hold did not touch it - so **Charge -> Hold** left the selector on the
                # direct branch with 30409 still at +100 %, wrote the roster period into the
                # branch that was not selected, and held nothing. The entity reported Hold
                # either way, because current_option returns the last commanded mode rather
                # than device state.
                #
                # Found by @KevlarD-67 reading this against the 30407 behaviour measured in
                # #349, and since **confirmed on hardware** by him: on a MOD 10KTL3-XH at
                # night, `charge` at 20 % then `hold` left the battery charging at 1.52 kW
                # with 30407 = 1 and 30409 = 20 still standing, while the hold period sat in
                # the roster branch that was not selected. Grid import went 469 W -> 2166 W.
                # An open-ended grid charge that the entity reported as Hold.
                #
                # 30407 = 0 on its own returns the inverter to self-consumption, which is
                # why it is not a hold by itself and why the roster below still matters. The
                # brief window between this write and the period taking force is a few
                # seconds of ordinary self-consumption.
                # bypass_rate_limit, because Charge and Discharge write 30407 themselves
                # and stamp its 30 s cooldown. Without this, a Hold chosen within 30 s of
                # either had the clear silently refused and wrote its roster into the branch
                # that was not selected - the very sequence this clear exists to fix (#400).
                #
                # Aborting rather than warning: a hold that cannot deselect the direct branch
                # is not a hold, and continuing would leave the setpoint from the previous
                # mode in force - charging at 100 % after Charge - while the entity reported
                # Hold. Failing visibly is the lesser harm.
                if not client.write_register(self.VPP_REMOTE_POWER_ENABLE, 0,
                                             bypass_rate_limit=True):
                    raise HomeAssistantError(
                        "Could not clear remote power control (30407) before writing the "
                        "HOLD schedule, so the inverter is still following the previous "
                        "mode's power setpoint. Nothing further was written. Try Hold "
                        "again; if it keeps failing, check the connection to the inverter."
                    )

                # And clear the setpoint behind it (#400).
                #
                # 30409 drives nothing while 30407 is 0, which is why this was left standing
                # at first. @KevlarD-67's own #349 measurements are the argument against
                # that: Growatt's scheduler reopened 30407 four times in one evening on his
                # MOD. A stale +20 % would come back with it, as a grid charge nobody asked
                # for and nothing in Home Assistant commanded.
                #
                # Warned rather than aborted, unlike the clear above: once 30407 is 0 the
                # hold is already in force, and this is protection against something
                # reopening it later. Failing it must not throw away a working hold.
                if not client.write_register(self.VPP_REMOTE_POWER_PERCENT, 0,
                                             bypass_rate_limit=True):
                    _LOGGER.warning(
                        "[WIT-VPP] Could not clear the remote power setpoint (30409=0) "
                        "after selecting the HOLD roster. The hold is in force, but if "
                        "anything re-enables 30407 later the old setpoint returns with it"
                    )

                # The inverter runs this window against its own clock, which the clock sync
                # sets in Home Assistant's zone - so the window must be in that zone too, not
                # the host's. On a host in UTC it would otherwise land hours off (#458).
                import homeassistant.util.dt as dt_util
                now = dt_util.now()
                current_minutes = now.hour * 60 + now.minute

                # Create TOU period: (now - 5min) to (now + 2 hours) at +1% charge.
                #
                # Period words are minutes since midnight and DO NOT WRAP - 1440 is not
                # 00:00 tomorrow, it is out of range. This used to clamp the end to 1439,
                # which silently shortened any Hold selected after 21:59: at 23:50 the user
                # got nine minutes instead of two hours, the period expired at midnight, the
                # battery resumed discharging, and the entity went on reporting Hold because
                # current_option returns the last commanded mode rather than device state.
                #
                # Overnight is when a hold is most likely to be wanted, so the window where
                # the clamp bit hardest was the window it would be used in (#423).
                #
                # A window crossing midnight is therefore written as TWO periods - one to
                # 23:59 and one from 00:00 - and 30411 is set to the count. The roster holds
                # 20 periods at 3 registers each (30412-30471), so period 2 at 30415 is well
                # inside it.
                periods = hold_tou_periods(current_minutes)
                if len(periods) > 1:
                    _LOGGER.debug(
                        "[WIT-VPP] HOLD window crosses midnight - writing %d periods",
                        len(periods),
                    )

                # Write TOU periods using function 0x10 (write multiple registers)
                for index, (period_start, period_end) in enumerate(periods):
                    base = self.VPP_TOU_PERIOD1_BASE + (index * 3)
                    _LOGGER.debug(
                        "[WIT-VPP] Writing TOU period %d at %d: %02d:%02d-%02d:%02d @ +1%%",
                        index + 1, base,
                        period_start // 60, period_start % 60,
                        period_end // 60, period_end % 60,
                    )
                    success = client.write_registers(
                        base,
                        # +1% = HOLD (NOT -1% which = full discharge on WIT!)
                        [period_start, period_end, 1],
                    )
                    if not success:
                        _LOGGER.error(
                            "[WIT-VPP] Failed to write TOU period %d for HOLD mode",
                            index + 1,
                        )
                        return False

                # Enable exactly the periods just written. Setting the count is what brings
                # them into force, so a stale period 2 left over from an earlier midnight
                # crossing is ignored once this reads 1 again.
                success = client.write_register(self.VPP_TOU_NUM_PERIODS, len(periods))
                if not success:
                    _LOGGER.error("[WIT-VPP] Failed to enable TOU period for HOLD mode")
                    return False

            elif option == "Charge":
                # CHARGE: Enable AC charging, enable remote control, set +100%
                _LOGGER.debug("[WIT-VPP] Setting CHARGE mode")

                # Clear any HOLD TOU periods first
                success = client.write_register(self.VPP_TOU_NUM_PERIODS, 0)
                if not success:
                    _LOGGER.error("[WIT-VPP] Failed to clear TOU periods for CHARGE mode")
                    return False

                # Enable AC charging (PV priority)
                # FC 0x06 first, FC 0x10 if refused: 30410 accepts only Write Multiple
                # Registers on some WIT models (#353). A plain warning here meant grid
                # charging silently never engaged while every other write succeeded.
                if not client.write_single_register_any_fc(self.VPP_AC_CHARGE_ENABLE, 1):
                    _LOGGER.warning(
                        "[WIT-VPP] AC charge enable (30410) refused both FC 0x06 and "
                        "FC 0x10 - grid charging will not engage"
                    )

                # Setpoint BEFORE enabling remote control (#481). With 30407 written first
                # the inverter could act on whatever 30409 already held - a previous
                # session's value, or another controller's - until the setpoint landed.
                # The guide's own write order puts the setpoint first too.
                power_percent = getattr(self.coordinator, "wit_vpp_power_percent", 100)
                success = client.write_register(self.VPP_REMOTE_POWER_PERCENT, power_percent)
                if not success:
                    _LOGGER.error("[WIT-VPP] Failed to set charge power percentage")
                    return False

                # Enable remote power control
                success = client.write_register(self.VPP_REMOTE_POWER_ENABLE, 1)
                if not success:
                    _LOGGER.error("[WIT-VPP] Failed to enable remote power control for CHARGE mode")
                    return False

            elif option == "Discharge":
                # DISCHARGE: Enable remote control, set -100%
                _LOGGER.debug("[WIT-VPP] Setting DISCHARGE mode")

                # Clear any HOLD TOU periods first
                success = client.write_register(self.VPP_TOU_NUM_PERIODS, 0)
                if not success:
                    _LOGGER.error("[WIT-VPP] Failed to clear TOU periods for DISCHARGE mode")
                    return False

                # Setpoint BEFORE enabling remote control - see CHARGE above (#481).
                # -100% = 65436 unsigned.
                power_percent = getattr(self.coordinator, "wit_vpp_power_percent", 100)
                power_value = 65536 - power_percent  # Convert to unsigned 16-bit
                success = client.write_register(self.VPP_REMOTE_POWER_PERCENT, power_value)
                if not success:
                    _LOGGER.error("[WIT-VPP] Failed to set discharge power percentage")
                    return False

                # Enable remote power control
                success = client.write_register(self.VPP_REMOTE_POWER_ENABLE, 1)
                if not success:
                    _LOGGER.error("[WIT-VPP] Failed to enable remote power control for DISCHARGE mode")
                    return False

        return True


class GrowattWitVppTouDefaultModeSelect(GrowattEntity, SelectEntity):
    """WIT VPP: TOU default mode (behavior outside scheduled periods)."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:calendar-clock"
    _attr_options = ["Load First (Hold)", "Battery First", "Grid First"]

    VPP_TOU_DEFAULT_MODE = 30476

    def __init__(
        self,
        coordinator: GrowattModbusCoordinator,
        config_entry: ConfigEntry,
    ) -> None:
        super().__init__(
            coordinator,
            config_entry,
            "vpp_tou_default_mode",
            get_device_type_for_control("work_mode"),
        )
        self._attr_name = "TOU Default Mode"


    @property
    def current_option(self) -> str | None:
        last_mode = getattr(self.coordinator, "wit_vpp_tou_default_mode", 0)
        mode_map = {0: "Load First (Hold)", 1: "Battery First", 2: "Grid First"}
        return mode_map.get(last_mode, "Load First (Hold)")

    async def async_select_option(self, option: str) -> None:
        mode_map = {"Load First (Hold)": 0, "Battery First": 1, "Grid First": 2}
        value = mode_map.get(option)

        if value is None:
            _LOGGER.error("[WIT-VPP] Invalid TOU default mode: %s", option)
            return

        _LOGGER.info("[WIT-VPP] Setting TOU default mode to %s (value=%d)", option, value)

        try:
            success = await self.hass.async_add_executor_job(
                self.coordinator.modbus_client.write_register,
                self.VPP_TOU_DEFAULT_MODE,
                value
            )

            if success:
                setattr(self.coordinator, "wit_vpp_tou_default_mode", value)
                _LOGGER.info("[WIT-VPP] Successfully set TOU default mode to %s", option)
                await self.coordinator.async_request_refresh()
            else:
                _LOGGER.error("[WIT-VPP] Failed to set TOU default mode")

        except Exception as err:  # noqa: BLE001
            _LOGGER.exception("[WIT-VPP] Failed to set TOU default mode: %s", err)


class GrowattModTouPriority(GrowattEntity, SelectEntity):
    """Priority select for one MOD TL3-XH TOU period.

    Extracts bits 13-14 from the period's start register.
    Write uses read-modify-write to preserve time (bits 0-12) and enable (bit 15).
    """

    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:priority-high"
    _attr_options = ["Load Priority", "Battery Priority", "Grid Priority"]

    _PRIORITY_MAP = {0: "Load Priority", 1: "Battery Priority", 2: "Grid Priority"}
    _PRIORITY_REVERSE = {"Load Priority": 0, "Battery Priority": 1, "Grid Priority": 2}

    def __init__(self, coordinator, config_entry, period_def: dict) -> None:
        """Initialize priority select."""
        super().__init__(
            coordinator,
            config_entry,
            f"mod_tou_{period_def['period']}_priority",
            DEVICE_TYPE_BATTERY,
        )
        self._period = period_def["period"]
        self._start_reg = period_def["start_reg"]
        self._end_reg = period_def["end_reg"]
        self._start_field = period_def["start_field"]
        self._end_field = period_def["end_field"]

        self._attr_name = f"TOU Period {self._period} Priority"


    @property
    def available(self) -> bool:
        # Not on firmware that rejects legacy TOU writes (#485): the control would read
        # the new modes wrongly and every change would revert.
        return super().available and not self.coordinator.tou_legacy_locked

    @property
    def current_option(self) -> str | None:
        """Return current priority option."""
        data = self.coordinator.data
        if data is None:
            return None
        raw = getattr(data, self._start_field, 0)
        priority = (int(raw) >> 13) & 0x3
        return self._PRIORITY_MAP.get(priority)

    async def async_select_option(self, option: str) -> None:
        """Write new priority atomically — always write start+end together as a single FC16 transaction."""
        if self.coordinator.tou_legacy_locked:
            raise HomeAssistantError(
                TOU_LOCKED_MESSAGE.format(version=self.coordinator.vpp_protocol_label))
        priority = self._PRIORITY_REVERSE.get(option)
        if priority is None:
            return
        # Read the pair fresh: the last poll may predate a write made seconds ago to this
        # same start word (time, priority and enable share it), and rebuilding from that
        # copy would undo it (#475).
        fresh = await self.hass.async_add_executor_job(
            self.coordinator.modbus_client.read_holding_registers, self._start_reg, 2
        )
        current_raw, current_end, is_fresh = tou_current_pair(
            fresh, self.coordinator.data, self._start_field, self._end_field
        )
        new_raw = tou_with_priority(current_raw, priority)
        # Nothing to change: no write (#491). Only on a fresh read - a stale cached copy
        # matching proves nothing about what the inverter holds now.
        if is_fresh and new_raw == current_raw:
            _LOGGER.debug("MOD TOU period %d already reads 0x%04X - skipping write",
                          self._period, current_raw)
            return
        try:
            success = await self.hass.async_add_executor_job(
                self.coordinator.modbus_client.write_registers,
                self._start_reg,
                [new_raw, current_end],
            )
        except ModbusWriteError:
            _LOGGER.error("Failed to write MOD TOU period %d priority (register %d, atomic FC16)", self._period, self._start_reg)
            return
        if success:
            _LOGGER.info("Set MOD TOU period %d priority to %s (start=0x%04X, end=0x%04X, atomic FC16)", self._period, option, new_raw, current_end)
            self.coordinator.track_write(self._start_reg, new_raw, self._start_field)
            self.coordinator.track_write(self._end_reg, current_end, self._end_field)
            # Show it on every entity of this period now, not after the next poll (#475).
            tou_publish(self.coordinator.data, self._start_field, self._end_field,
                        new_raw, current_end)
            self.coordinator.async_update_listeners()
            await self.coordinator.async_request_refresh()


class GrowattModTouEnable(GrowattEntity, SelectEntity):
    """Enable/disable select for one MOD TL3-XH TOU period.

    Extracts bit 15 from the period's start register.
    Write uses read-modify-write to preserve time (bits 0-12) and priority (bits 13-14).
    """

    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:toggle-switch-outline"
    _attr_options = ["Disabled", "Enabled"]

    def __init__(self, coordinator, config_entry, period_def: dict) -> None:
        """Initialize enable select."""
        super().__init__(
            coordinator,
            config_entry,
            f"mod_tou_{period_def['period']}_enable",
            DEVICE_TYPE_BATTERY,
        )
        self._period = period_def["period"]
        self._start_reg = period_def["start_reg"]
        self._end_reg = period_def["end_reg"]
        self._start_field = period_def["start_field"]
        self._end_field = period_def["end_field"]

        self._attr_name = f"TOU Period {self._period} Enable"


    @property
    def available(self) -> bool:
        # Not on firmware that rejects legacy TOU writes (#485): the control would read
        # the new modes wrongly and every change would revert.
        return super().available and not self.coordinator.tou_legacy_locked

    @property
    def current_option(self) -> str | None:
        """Return current enable state."""
        data = self.coordinator.data
        if data is None:
            return None
        raw = getattr(data, self._start_field, 0)
        enabled = (int(raw) >> 15) & 0x1
        return "Enabled" if enabled else "Disabled"

    async def async_select_option(self, option: str) -> None:
        """Write new enable state atomically — always write start+end together as a single FC16 transaction."""
        if self.coordinator.tou_legacy_locked:
            raise HomeAssistantError(
                TOU_LOCKED_MESSAGE.format(version=self.coordinator.vpp_protocol_label))
        enable = 1 if option == "Enabled" else 0
        # Read the pair fresh: the last poll may predate a write made seconds ago to this
        # same start word (time, priority and enable share it), and rebuilding from that
        # copy would undo it (#475).
        fresh = await self.hass.async_add_executor_job(
            self.coordinator.modbus_client.read_holding_registers, self._start_reg, 2
        )
        current_raw, current_end, is_fresh = tou_current_pair(
            fresh, self.coordinator.data, self._start_field, self._end_field
        )
        new_raw = tou_with_enable(current_raw, bool(enable))
        # Nothing to change: no write (#491). Only on a fresh read - a stale cached copy
        # matching proves nothing about what the inverter holds now.
        if is_fresh and new_raw == current_raw:
            _LOGGER.debug("MOD TOU period %d already reads 0x%04X - skipping write",
                          self._period, current_raw)
            return
        try:
            success = await self.hass.async_add_executor_job(
                self.coordinator.modbus_client.write_registers,
                self._start_reg,
                [new_raw, current_end],
            )
        except ModbusWriteError:
            _LOGGER.error("Failed to write MOD TOU period %d enable (register %d, atomic FC16)", self._period, self._start_reg)
            return
        if success:
            _LOGGER.info("Set MOD TOU period %d enable to %s (start=0x%04X, end=0x%04X, atomic FC16)", self._period, option, new_raw, current_end)
            self.coordinator.track_write(self._start_reg, new_raw, self._start_field)
            self.coordinator.track_write(self._end_reg, current_end, self._end_field)
            # Show it on every entity of this period now, not after the next poll (#475).
            tou_publish(self.coordinator.data, self._start_field, self._end_field,
                        new_raw, current_end)
            self.coordinator.async_update_listeners()
            await self.coordinator.async_request_refresh()


class GrowattAllowGridChargeSelect(GrowattEntity, SelectEntity):
    """Select entity for 'Allow Grid Charge' (register 3049).

    On MOD GEN4 this must be Enabled before TOU slots persist. On MIN TL-XH it
    corresponds to ShinePhone's grid-charge permission. Plain 0/1 register.
    """

    _REGISTER = 3049
    _DATA_FIELD = "allow_grid_charge"

    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:transmission-tower-export"
    _attr_options = ["Disabled", "Enabled"]

    def __init__(self, coordinator, config_entry) -> None:
        """Initialize the Allow Grid Charge select."""
        super().__init__(
            coordinator,
            config_entry,
            "allow_grid_charge",
            DEVICE_TYPE_BATTERY,
        )
        self._attr_name = "Allow Grid Charge"


    @property
    def current_option(self) -> str | None:
        """Return current state."""
        data = self.coordinator.data
        if data is None:
            return None
        raw = getattr(data, self._DATA_FIELD, 0)
        return "Enabled" if int(raw) else "Disabled"

    async def async_select_option(self, option: str) -> None:
        """Write new state to register 3049."""
        value = 1 if option == "Enabled" else 0
        try:
            write_ok, verified = await self.hass.async_add_executor_job(
                self.coordinator.modbus_client.write_register_verified, self._REGISTER, value,
            )
        except ModbusWriteError:
            _LOGGER.error("Failed to write allow_grid_charge (register %d)", self._REGISTER)
            return
        if not write_ok:
            raise HomeAssistantError(RATE_LIMITED_MESSAGE.format(name='allow_grid_charge'))
        if write_ok:
            if verified:
                _LOGGER.info("Set allow_grid_charge to %s (value=%d, %s)", option, value,
                             read_back_note(self.coordinator.modbus_client))
            else:
                _LOGGER.warning(
                    "allow_grid_charge: write succeeded but value reverted. "
                    "Possible causes: ShineWiFi/cloud dongle overriding local writes, "
                    "or inverter firmware rejecting the value."
                )
            self.coordinator.track_write(self._REGISTER, value, self._DATA_FIELD)
            await self.coordinator.async_request_refresh()
