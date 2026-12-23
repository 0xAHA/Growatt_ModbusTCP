"""Number platform for Growatt Modbus Integration."""
import asyncio
import logging
from typing import Any

from homeassistant.components.number import NumberEntity, NumberMode, RestoreNumber
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.helpers.entity import EntityCategory

from .const import (
    DOMAIN,
    WRITABLE_REGISTERS,
    CONF_REGISTER_MAP,
    control_config_for_profile,
    control_is_blocked,
    get_device_type_for_control,
    is_read_only_register,
    VPP_CONTROL_AVAILABILITY_FLAG,
)
from .coordinator import GrowattModbusCoordinator
from .entity import GrowattEntity
from .growatt_modbus import ModbusWriteError, RATE_LIMITED_MESSAGE, read_back_note

_LOGGER = logging.getLogger(__name__)

# 1, not 0: these entities WRITE to the inverter. An RS485 bus cannot carry
# concurrent transactions — that constraint is why SharedModbusConnection holds a
# lock at all. Serialising at the platform level keeps HA from issuing overlapping
# service calls that would only queue on that lock anyway.
PARALLEL_UPDATES = 1


def _raw_value_from_display(value: float, scale: float) -> int:
    """Convert a displayed value to a raw register value without float truncation."""
    return int(round(value / scale))


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Growatt Modbus number entities."""
    coordinator = config_entry.runtime_data
    
    # Get the register map for this inverter
    register_map_name = config_entry.data.get(CONF_REGISTER_MAP)
    from .const import REGISTER_MAPS
    register_map = REGISTER_MAPS.get(register_map_name, {})
    holding_registers = register_map.get('holding_registers', {})

    entities = []

    # ---------------------------------------------------------------------
    # WIT-specific controls (VPP remote) - use dedicated entities with
    # work mode re-assertion logic
    # ---------------------------------------------------------------------
    is_wit = str(register_map_name).upper() in ("WIT_4000_15000TL3", "WIT_29900_50000TL3_XHU")

    if is_wit:
        # Only create controls if the registers exist in this map
        # NOTE: reg 203 (export_limit_w) is intentionally NOT exposed as a writable entity —
        # writes are rejected by WIT firmware (exception_code=0) even with all VPP enables set.
        # The register is still polled for reading; add a sensor if display-only is desired.
        if 201 in holding_registers:
            entities.append(GrowattWitActivePowerRateNumber(coordinator, config_entry))

        # VPP Remote Control number entities (30408, 30409, 30201)
        for control_name in ['remote_power_control_charging_time', 'remote_charge_and_discharge_power', 'vpp_export_limit_power_rate']:
            if control_name in WRITABLE_REGISTERS:
                control_config = WRITABLE_REGISTERS[control_name]
                register_num = control_config['register']
                if register_num in holding_registers:
                    entities.append(
                        GrowattGenericNumber(coordinator, config_entry, control_name, control_config)
                    )
                    _LOGGER.info("%s control enabled (register %d found)", control_name, register_num)

        # VPP Battery Control number entities (30xxx registers)
        entities.append(GrowattWitVppPowerPercentNumber(coordinator, config_entry))
        if 30404 in holding_registers:
            entities.append(GrowattWitVppChargeCutoffSocNumber(coordinator, config_entry))
        if 30405 in holding_registers:
            entities.append(GrowattWitVppDischargeCutoffSocNumber(coordinator, config_entry))
        if 30411 in holding_registers:
            entities.append(GrowattWitVppTouPeriodsNumber(coordinator, config_entry))

        # TOU period power entities (periods 1-10, power only — start/end are TimeEntity in time.py)
        for _period in range(1, 11):
            _base = 30412 + (_period - 1) * 3
            if _base in holding_registers:
                entities.append(GrowattWitVppTouPeriodNumber(coordinator, config_entry, _period, 'power'))

        # NOTE: work_mode is a Select entity (in select.py)
        if entities:
            entry_name = config_entry.data.get("name", config_entry.title)
            _LOGGER.info("Created %d WIT number entities for %s", len(entities), entry_name)
            async_add_entities(entities)
        return

    # ---------------------------------------------------------------------
    # Non-WIT: auto-generate number entities for all writable registers
    # without 'options'
    # ---------------------------------------------------------------------

    # Auto-generate number entities for all writable registers without 'options'
    for control_name, control_config in WRITABLE_REGISTERS.items():
        if 'options' in control_config:
            continue  # Skip select controls
        # Time period start/end use hex-packed encoding — handled as TimeEntity in time.py
        if 'time_period' in control_name and control_name.endswith(('_start', '_end')):
            continue

        register_num = control_config['register']
        if register_num not in holding_registers:
            continue  # Skip if register not in this profile

        # A profile marking the register read-only means "this model has the address but
        # will not accept a write" — so do not offer a control for it (#374).
        #
        # Until v1.6.1 `access` was documentation that nothing read. v1.6.0 added the VPP
        # registers to the MOD profile as 'RO' expecting that to be enough, and this loop
        # created five writable controls anyway — including the power setpoint measured
        # importing from the grid to reach its target. The flag now means what everyone
        # already assumed it meant.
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

        # VPP export limit requires live confirmation that the inverter responds to 30200-30201
        if control_name == 'vpp_export_limit_power_rate':
            if coordinator.data is None or not coordinator.data.vpp_export_limit_available:
                _LOGGER.debug("Skipping vpp_export_limit_power_rate: register 30201 not confirmed responsive")
                continue

        entities.append(
            GrowattGenericNumber(
                coordinator, config_entry, control_name,
                control_config_for_profile(control_config, register_map_name),
            )
        )
        _LOGGER.info("%s control enabled (register %d found)", control_name, register_num)

    if entities:
        _LOGGER.info("Created %d number entities for %s", len(entities), config_entry.data['name'])
        async_add_entities(entities)


class GrowattGenericNumber(GrowattEntity, NumberEntity):
    """Generic number entity for any numeric control."""

    # has_entity_name comes from GrowattEntity, as do unique_id and device_info.
    # BOX, not SLIDER. Home Assistant's number row fires its write on the DOM `change`
    # event: for a text box that is once, on blur or Enter; for a slider it is once per
    # step while dragging.
    #
    # So dragging a slider to set a battery threshold wrote every value it passed through.
    # A reporter aiming for 48.0 V left his inverter on 49.6 V, confirmed on the LCD
    # (#402). Every control on this platform is a persistent holding register, likely
    # EEPROM-backed (#392), so the intermediate values cost write cycles as well as
    # landing on the wrong one.
    #
    # A box is also simply better here: bat_low_to_uti spans a thousand steps, which
    # nobody can hit precisely by dragging on a phone.
    _attr_mode = NumberMode.BOX
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        coordinator: GrowattModbusCoordinator,
        config_entry: ConfigEntry,
        control_name: str,
        control_config: dict,
    ) -> None:
        """Initialize the number entity."""
        super().__init__(
            coordinator,
            config_entry,
            control_name,
            get_device_type_for_control(control_name),
        )

        self._control_name = control_name
        self._control_config = control_config

        # (written raw, register raw at the time) after a write the inverter applies but
        # does not store, so the register cannot show it (#501). Cleared when the register
        # moves, since that means something else has since changed the setting.
        self._unstored_write: tuple[int, int | None] | None = None

        # Controls that should exist but not be operable until someone chooses to enable
        # them. Used for the SPF bulk and float charging voltages (#384), where a wrong
        # in-range value damages a battery bank rather than producing a wrong reading —
        # unlike every other control here, where the worst case is a visible mistake.
        if control_config.get('disabled_by_default'):
            self._attr_entity_registry_enabled_default = False

        # Generate friendly name
        friendly_overrides = {
            'active_power_rate': 'VPP Active Power Rate',
            'export_limit_w': 'VPP Export Limit (W)',
            'export_limit_failed_power_rate': 'Export Limit Fallback Power Rate',
            'max_output_power_rate': 'Max Output Power Rate',
            'vpp_export_limit_power_rate': 'VPP Export Limit Power Rate',
            'load_first_battery_minimum_soc': 'Load First Battery Minimum SOC',
            'ac_charge_max_power': 'Max Charge Power From Grid',
            # Register 3067. Growatt calls it "Grid First", but #362 demonstrated it
            # also governs discharge in Load/self-consumption operation, so the mode
            # prefix misleads more than it describes. The entity_id of existing
            # installs is unaffected — that is fixed at creation from the unique_id.
            'grid_first_discharge_stopped_soc': 'Discharge Stopped SOC',
            # Register 3048, and the same correction for the same reason (#362): measured
            # to stop charging under Load Priority with all TOU periods disabled, so the
            # "(Battery First)" suffix told users it could be ignored outside that mode.
            'batt_first_charge_stopped_soc': 'Charge Stopped SOC',
            # Register 3312 (#372). "Grid" rather than "AC" deliberately: the cloud calls
            # it ub_ac_charging_stop_soc, but next to "Charge Stopped SOC" above, "AC" does
            # not tell a user which of the two applies to them.
            'grid_charge_stopped_soc': 'Grid Charge Stopped SOC',
        }
        # 'label' in WRITABLE_REGISTERS first: select.py and time.py already read names
        # from there, and a control's name should not depend on which platform happens to
        # create it. The overrides above stay for names that carry reasoning of their own.
        #
        # The title-cased fallback is last because it is the one that produced 'Ac Charge
        # Enable', 'Charge Stopped Soc' and 'Bat Low To Uti' (#407).
        friendly_name = (
            control_config.get('label')
            or friendly_overrides.get(control_name)
            or control_name.replace('_', ' ').title()
        )
        if (
            control_name == 'grid_first_discharge_stopped_soc'
            and config_entry.data.get(CONF_REGISTER_MAP) == 'MIN_TL_XH_3000_10000_V201'
        ):
            friendly_name = 'On-Grid Discharge Stop SOC'
        self._attr_name = friendly_name

        # Set icon
        self._attr_icon = self._get_icon(control_name)

        # Configure range and unit
        self._configure_range_and_unit()

    @property
    def available(self) -> bool:
        """Withhold the control when the inverter will not accept a write.

        Some settings are conditional on another register rather than on the profile. The
        SPF's max charge current cannot be set while battery type is Lithium — the BMS takes
        over charge control — and this hardware discards a rejected save silently rather
        than refusing it, so an offered-but-ignored slider would look like it worked (#376).

        Declarative as `('field', value)` rather than a callable: a lambda here would be
        hard to test and easy to make decorative, which is a mistake this project has
        already shipped once.

        The second reason is a block that was not read at all this poll. Registers
        30100 / 30200-30201 / 30407-30410 are optional best-effort reads; when one is
        missed, GrowattData still carries its dataclass default (0), which would be
        published as a real "Disabled"/0 setting. VPP_CONTROL_AVAILABILITY_FLAG maps the
        control to the flag that proves its block responded; controls not backed by such
        a block have no entry and are unaffected.

        The two conditions are ANDed rather than substituted for one another: they answer
        different questions ("will the write be accepted?" vs "do we know the current
        value?").
        """
        if not super().available:
            return False
        if control_is_blocked(self._control_config, self.coordinator.data):
            return False
        flag = VPP_CONTROL_AVAILABILITY_FLAG.get(self._control_name)
        if flag is None:
            return True
        data = self.coordinator.data
        return bool(data is not None and getattr(data, flag, False))

    def _get_icon(self, control_name: str) -> str:
        """Get icon based on control name."""
        icon_map = {
            'export_limit_power': 'mdi:speedometer',
            'export_limit_failed_power_rate': 'mdi:transmission-tower-export',
            'active_power_rate': 'mdi:speedometer',
            'max_charge_current': 'mdi:battery-charging-high',
            'bulk_charge_voltage': 'mdi:battery-charging-100',
            'float_charge_voltage': 'mdi:battery-charging-60',
            'ac_charge_current': 'mdi:current-ac',
            'gen_charge_current': 'mdi:current-ac',
            'bat_low_to_uti': 'mdi:battery-alert',
            'ac_to_bat_volt': 'mdi:battery-charging',
            'bat_low_cutoff': 'mdi:battery-off-outline',
            'vpp_export_limit_power_rate': 'mdi:transmission-tower-export',
            'static_active_power_limit': 'mdi:speedometer',
            'load_first_battery_minimum_soc': 'mdi:battery-sync',
        }
        return icon_map.get(control_name, 'mdi:tune')

    def _configure_range_and_unit(self):
        """Configure min/max/step/unit based on control config and battery type."""
        valid_range = self._control_config.get('valid_range', (0, 100))
        scale = self._control_config.get('scale', 1)
        unit = self._control_config.get('unit', '')

        # Check if battery-dependent
        if self._control_config.get('battery_dependent', False):
            # Seed the attributes so the entity is valid before the first read. The real
            # values come from the properties below, which follow battery_type at runtime —
            # these are only the starting point. See _battery_dependent_bounds() (#428).
            bounds = self._battery_dependent_bounds()
            self._attr_native_min_value = bounds[0]
            self._attr_native_max_value = bounds[1]
            self._attr_native_step = bounds[2]
            self._attr_native_unit_of_measurement = bounds[3]
        else:
            # Normal number control
            self._attr_native_min_value = float(valid_range[0]) * scale
            self._attr_native_max_value = float(valid_range[1]) * scale

            # Check for explicit step override first
            if 'step' in self._control_config:
                self._attr_native_step = float(self._control_config['step'])
            else:
                # Determine step based on scale
                if scale >= 1:
                    self._attr_native_step = 1.0
                elif scale == 0.1:
                    self._attr_native_step = 0.1
                else:
                    self._attr_native_step = scale

            self._attr_native_unit_of_measurement = unit

    @property
    def native_value(self) -> float | None:
        """Return the current value."""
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

        # Same reasoning one step finer: the read path marks an individual control unread
        # when its register answered with something that is not a value - an SPF 5000 ES
        # returns 0xFFFF for generator charge current because it has no such setting (#444).
        # The field keeps its 0 default, so without this the entity would publish 0 A, which
        # is a plausible-looking limit rather than an obviously absent one.
        if self._control_name in getattr(data, 'unread_fields', ()):
            return None

        raw_value = getattr(data, self._control_name, None)
        if raw_value is None:
            return None

        # A write the inverter applied without storing: the register still shows its
        # initial value, so show what was written until the register itself moves (#501).
        if self._unstored_write is not None:
            written, baseline = self._unstored_write
            if baseline is None:
                self._unstored_write = (written, int(raw_value))
                raw_value = written
            elif int(raw_value) == baseline:
                raw_value = written
            else:
                self._unstored_write = None

        # Most controls keep raw register values in GrowattData. H3311 is decoded by
        # _read_peak_shaving() before it reaches this generic entity, so it declares a
        # separate read scale while retaining its raw-register scale for writes.
        scale = self._control_config.get(
            'read_scale', self._control_config.get('scale', 1)
        )
        return round(float(raw_value) * scale, 2)

    # ------------------------------------------------------------------
    # Paired-register bounds (#387)
    #
    # Some registers constrain each other. On SPF, Bulk (Program 19, register 35) is the
    # constant-voltage stage and Float (Program 20, register 36) the maintenance stage, and
    # the firmware refuses a bulk voltage below float. Both sliders spanned the same
    # 48.0-58.4 V independently, so nothing stopped a user asking for the combination the
    # hardware will always reject.
    #
    # What that looked like from the outside was not "invalid setting". The write was
    # acknowledged, the inverter discarded it, the read-back check noticed, and the user got
    # "settings are being reverted" - a repair notice about the integration, for a request
    # the inverter was right to refuse.
    #
    # Only this pair is known to interact. Constraints are declared per control rather than
    # inferred, because inventing relationships between registers on the strength of one
    # documented case would be worse than leaving them independent.
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # Battery-type-dependent bounds (#428)
    #
    # On SPF, registers 37 and 95 are a voltage threshold on lead-acid and self-defined
    # battery types, and a percentage of state of charge on lithium. Two different units and
    # two different ranges behind one register.
    #
    # These used to be resolved once in __init__ and frozen as _attr_ values. That fails in
    # two ways. A reporter with 3x AXE 5.0 lithium had 75 (%) validated against the lead-acid
    # ceiling of 64 V and could not set any target above 64 % from Home Assistant at all. And
    # battery_type is itself a writable control here, so changing it left both entities on the
    # old unit and range until Home Assistant was restarted.
    #
    # Resolved live instead, so they follow the register they depend on.
    # ------------------------------------------------------------------

    _LITHIUM_BATTERY_TYPE = 3

    def _battery_dependent_bounds(self) -> tuple[float, float, float, str]:
        """(min, max, step, unit) for a control whose meaning follows the battery type."""
        data = self.coordinator.data
        battery_type = getattr(data, 'battery_type', None) if data is not None else None

        if battery_type == self._LITHIUM_BATTERY_TYPE:
            # Percentage of state of charge: raw 0-1000 at scale 0.1 is 0-100 %.
            return (0.0, 100.0, 1.0, "%")
        # Battery voltage: raw 200-640 at scale 0.1 is 20.0-64.0 V.
        return (20.0, 64.0, 0.1, "V")

    @property
    def _is_battery_dependent(self) -> bool:
        return bool(self._control_config.get('battery_dependent', False))

    @property
    def native_step(self) -> float:
        if self._is_battery_dependent:
            return self._battery_dependent_bounds()[2]
        return self._attr_native_step

    @property
    def native_unit_of_measurement(self) -> str:
        if self._is_battery_dependent:
            return self._battery_dependent_bounds()[3]
        return self._attr_native_unit_of_measurement

    def _paired_bound(self, other_control: str) -> float | None:
        """Live display value of another control, if it is usable as a bound.

        Returns None when the value is missing or outside this control's own static range -
        which is what an unread register looks like, since it keeps its 0.0 default. Without
        that guard a Float slider would take its maximum from a Bulk register that had not
        been read yet and collapse to 0.
        """
        data = self.coordinator.data
        if data is None:
            return None

        raw_value = getattr(data, other_control, None)
        if raw_value is None or other_control in getattr(data, 'unread_fields', ()):
            return None

        other = WRITABLE_REGISTERS.get(other_control)
        if not other:
            return None

        value = round(float(raw_value) * other.get('scale', 1), 2)
        # The range this control has right now. A battery-dependent pair is % on Lithium and
        # V otherwise, so its partner has to be judged against that, not the static range.
        if self._is_battery_dependent:
            lo, hi = self._battery_dependent_bounds()[:2]
        else:
            lo, hi = self._attr_native_min_value, self._attr_native_max_value
        if not (lo <= value <= hi):
            return None
        return value

    def _check_paired_constraint(self, value: float) -> None:
        """Raise if `value` would cross a paired control. No-op where none is declared."""
        floor_from = self._control_config.get('not_below')
        if floor_from:
            paired = self._paired_bound(floor_from)
            if paired is not None and value < paired:
                raise HomeAssistantError(
                    f"{self._attr_name or self._control_name} cannot be set below "
                    f"{paired} {self.native_unit_of_measurement}, the current "
                    f"{self._friendly(floor_from)}. The inverter "
                    f"refuses this combination, and the write would appear to succeed and "
                    f"then revert."
                )

        ceiling_from = self._control_config.get('not_above')
        if ceiling_from:
            paired = self._paired_bound(ceiling_from)
            if paired is not None and value > paired:
                raise HomeAssistantError(
                    f"{self._attr_name or self._control_name} cannot be set above "
                    f"{paired} {self.native_unit_of_measurement}, the current "
                    f"{self._friendly(ceiling_from)}. The inverter "
                    f"refuses this combination, and the write would appear to succeed and "
                    f"then revert."
                )

    @staticmethod
    def _friendly(control_name: str) -> str:
        """Readable name for the paired control, for an error a user has to act on."""
        return control_name.replace('_', ' ').title()

    @property
    def native_min_value(self) -> float:
        """Minimum, raised to the paired control's value where one is declared.

        The pair applies to battery-dependent controls too. They used to return their range
        before the pair was considered, which was harmless while only Bulk/Float had one -
        and would have made the SPF switchover pair (#471) decorative.
        """
        lo = (self._battery_dependent_bounds()[0] if self._is_battery_dependent
              else self._attr_native_min_value)
        floor_from = self._control_config.get('not_below')
        if floor_from:
            paired = self._paired_bound(floor_from)
            if paired is not None:
                return max(lo, paired)
        return lo

    @property
    def native_max_value(self) -> float:
        """Maximum, lowered to the paired control's value where one is declared."""
        hi = (self._battery_dependent_bounds()[1] if self._is_battery_dependent
              else self._attr_native_max_value)
        ceiling_from = self._control_config.get('not_above')
        if ceiling_from:
            paired = self._paired_bound(ceiling_from)
            if paired is not None:
                return min(hi, paired)
        return hi

    async def _write_is_stored(self) -> bool:
        """False only when the inverter says a write to this control will not be stored.

        Declared per control as `stored_if_holding_reads: (register, value)` (#501). Any
        other reading - 0, or 65535 where the switch is not implemented - means not stored.
        An unreadable switch falls back to the last reading this session, then to the
        normal path: nothing is known, and the normal path is the one every model ran on
        before.

        Not read at all while the inverter is still waking (#515). A MOD TL3-X answered
        its polls at dawn but timed out this read and the no-op check after it, 12 s
        each, and the caller gave up before the write was sent.
        """
        gate = self._control_config.get('stored_if_holding_reads')
        if not gate:
            return True
        gate_register, stored_value = gate
        client = self.coordinator.modbus_client
        readings = _gate_readings(client)
        if _inverter_waking(client):
            regs = None
            _LOGGER.debug("%s: inverter still waking - not reading holding %d before the "
                          "write", self._control_name, gate_register)
        else:
            regs = await self.hass.async_add_executor_job(
                client.read_holding_registers, gate_register, 1
            )
        if regs is not None and len(regs) >= 1:
            readings[gate_register] = int(regs[0])
        elif gate_register in readings:
            regs = [readings[gate_register]]
            _LOGGER.debug("%s: holding %d not read - using its last reading, %d",
                          self._control_name, gate_register, regs[0])
        else:
            _LOGGER.debug(
                "%s: holding %d unreadable - treating the write as stored",
                self._control_name, gate_register,
            )
            return True
        if int(regs[0]) == stored_value:
            return True
        _LOGGER.debug(
            "%s: holding %d reads %d - the inverter will not store this write",
            self._control_name, gate_register, int(regs[0]),
        )
        return False

    async def async_set_native_value(self, value: float) -> None:
        """Update the current value."""
        scale = self._control_config.get('scale', 1)

        # Convert display value to raw value
        raw_value = _raw_value_from_display(value, scale)

        # Validate range
        valid_range = self._control_config.get('valid_range', (0, 100))
        raw_value = max(valid_range[0], min(raw_value, valid_range[1]))

        # Paired-register constraint (#387). The dynamic bounds above stop this being
        # reachable from the UI slider, but number.set_value from a script or the REST API
        # bypasses them entirely - and that is the path an automation would take.
        #
        # Refused with a reason rather than clamped silently: someone asking for 52.0 V when
        # float sits at 54.0 V has a mistaken idea of what the inverter will do, and quietly
        # writing 54.0 V instead would hide that.
        self._check_paired_constraint(value)

        # Write to Modbus register with read-back verification
        register = self._control_config['register']

        # Skip a write that would change nothing (#384).
        #
        # These registers are held in EEPROM, which has a finite write endurance. Nothing in
        # the integration writes on its own - a write happens only when this method is
        # called - but an automation that re-applies the same value on a schedule would
        # burn a write cycle every time it ran, for no effect. A repairer working on this
        # inverter family reported four SPF6000ES units with failed EEPROMs in a year, and
        # while that is not attributable to anything here, there is no reason to spend
        # cycles on writes that cannot change the value.
        #
        # Compared against a FRESH read, not coordinator.data. The cache is up to a scan
        # interval old, so a register changed since the last poll - by the Growatt cloud,
        # by another controller on the bus, or by the firmware itself - still reads as the
        # value the user is now trying to set, and the write is silently skipped.
        #
        # The flow that hits it is the obvious one: set a value, see on the inverter's own
        # display that it did not take, set it again. That second attempt is exactly the
        # one a stale cache drops, and numeric entry (#402) makes it a more likely thing
        # to do than dragging a slider was.
        #
        # time.py already re-reads its sibling registers before an atomic write, for a
        # closely related reason - trusting the cache there made back-to-back writes
        # revert each other. This brings the single-register path in line with it.
        #
        # One extra read, on a user-initiated write only. Nothing here writes by itself.
        #
        # Not for a command register. The EEPROM argument does not apply to one the
        # protocol marks "not stored" (VPP 30408/30409), and there the write itself can be
        # the command: rewriting 30408 with the same duration is how an automation would
        # expect to restart the window, and skipping it would leave the old one running
        # (#481).
        #
        # Nor when the inverter says it will not store this write (#501). Then the register
        # keeps reading its initial value whatever rate is in force, so "already reads 100"
        # means nothing - on a throttled MOD it skipped the write of 100 that would have
        # lifted the throttle. The EEPROM argument goes with it: the write is not stored.
        #
        # Nor while the inverter is still waking (#515): the read times out and the write
        # goes ahead anyway, 12 s later.
        stored = await self._write_is_stored()
        if _inverter_waking(self.coordinator.modbus_client):
            pass
        elif stored and not self._control_config.get('not_stored'):
            current_raw = await self.hass.async_add_executor_job(
                self.coordinator.modbus_client.read_holding_registers, register, 1
            )
            if current_raw is not None and len(current_raw) >= 1:
                if int(current_raw[0]) == (raw_value & 0xFFFF):
                    _LOGGER.debug(
                        "%s already reads %s (raw %d) — skipping write to register %d",
                        self._control_name, value, raw_value, register,
                    )
                    return
            else:
                # Unreadable: the comparison is meaningless, so the write goes ahead. A
                # skipped write that should have happened is worse than a redundant one.
                _LOGGER.debug(
                    "%s: could not read register %d before writing - proceeding without the "
                    "no-op check", self._control_name, register,
                )
        try:
            if stored:
                write_ok, verified = await self.hass.async_add_executor_job(
                    self.coordinator.modbus_client.write_register_verified,
                    register,
                    raw_value,
                )
            else:
                # Not stored: the register keeps its initial value, so a read-back can only
                # disagree. On a MOD TL3-X a 5 % limit applied at once while holding 3 still
                # read 100, and the verify loop logged a reversion warning (#501).
                write_ok = await self.hass.async_add_executor_job(
                    self.coordinator.modbus_client.write_register,
                    register,
                    raw_value,
                )
                verified = False
        except ModbusWriteError:
            _LOGGER.error("Failed to write %s (register %d)", self._control_name, register)
            return

        if not write_ok:
            raise HomeAssistantError(RATE_LIMITED_MESSAGE.format(name=self._control_name))

        if write_ok and not stored:
            # Applied but not stored: the read-back cannot confirm it, and the deferred
            # override check would report the unchanged register as a reversion. Neither
            # is evidence of anything, so neither runs; the entity shows what was written.
            data = self.coordinator.data
            current = getattr(data, self._control_name, None) if data is not None else None
            self._unstored_write = (raw_value, int(current) if current is not None else None)
            _LOGGER.info(
                "Set %s to %.1f (raw=%d). The inverter reports this setting as not stored, "
                "so register %d keeps reading its initial value and cannot confirm the "
                "write.", self._control_name, value, raw_value, register,
            )
            self.async_write_ha_state()
            await self.coordinator.async_request_refresh()
        elif write_ok:
            self._unstored_write = None
            if verified:
                _LOGGER.info("Set %s to %.1f (raw=%d, %s)", self._control_name, value, raw_value,
                             read_back_note(self.coordinator.modbus_client))
            else:
                # Two quite different causes, and the message used to name only the
                # first. A MIN TL-XH accepts high SOC limits and silently discards low
                # ones - the write reports success and the register keeps its old value,
                # with no exception returned. Someone reading "cloud override" will go
                # looking at their ShineStick rather than at the firmware (#400).
                _LOGGER.warning(
                    "%s: the write was accepted but the register did not take the value. "
                    "Either the inverter firmware rejected it silently (some models "
                    "discard out-of-range SOC limits this way) or the Growatt cloud "
                    "overwrote it.",
                    self._control_name,
                )
            self.coordinator.track_write(register, raw_value, self._control_name)
            await self.coordinator.async_request_refresh()


# Legacy class for backwards compatibility (remove in future version)
class GrowattExportLimitPowerNumber(GrowattEntity, NumberEntity):
    """Number entity for export limit power percentage."""

    # Box rather than slider - see GrowattGenericNumber (#402).
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 0.0
    _attr_native_max_value = 100.0
    _attr_native_step = 0.1
    _attr_native_unit_of_measurement = "%"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        coordinator: GrowattModbusCoordinator,
        config_entry: ConfigEntry,
    ) -> None:
        """Initialize the number entity."""
        super().__init__(
            coordinator,
            config_entry,
            "export_limit_power",
            get_device_type_for_control('export_limit_power'),
        )

        self._attr_name = "Export Limit Power"
        self._attr_icon = "mdi:speedometer"


    @property
    def native_value(self) -> float | None:
        """Return the current value."""
        data = self.coordinator.data
        if data is None:
            return None
        
        # Read raw value (0-1000) and convert to percentage (0-100.0)
        raw_value = getattr(data, 'export_limit_power', None)
        if raw_value is None:
            return None
        
        # Apply scale: raw is 0-1000, display as 0-100.0%
        scale = WRITABLE_REGISTERS['export_limit_power']['scale']
        return round(float(raw_value) * scale, 1)

    async def async_set_native_value(self, value: float) -> None:
        """Update the current value."""
        # Convert percentage (0-100.0) to raw value (0-1000)
        scale = WRITABLE_REGISTERS['export_limit_power']['scale']
        raw_value = _raw_value_from_display(value, scale)
        
        # Validate range
        valid_range = WRITABLE_REGISTERS['export_limit_power']['valid_range']
        raw_value = max(valid_range[0], min(raw_value, valid_range[1]))
        
        # Write to Modbus register with read-back verification
        register = WRITABLE_REGISTERS['export_limit_power']['register']
        try:
            write_ok, verified = await self.hass.async_add_executor_job(
                self.coordinator.modbus_client.write_register_verified,
                register,
                raw_value,
            )
        except ModbusWriteError:
            _LOGGER.error("Failed to write export_limit_power (register %d)", register)
            return

        if not write_ok:
            raise HomeAssistantError(RATE_LIMITED_MESSAGE.format(name='export_limit_power'))

        if write_ok:
            if verified:
                _LOGGER.info("Set export_limit_power to %.1f%% (raw=%d, %s)", value, raw_value,
                             read_back_note(self.coordinator.modbus_client))
            else:
                _LOGGER.warning("export_limit_power: write succeeded but value reverted (possible cloud override)")
            self.coordinator.track_write(register, raw_value, 'export_limit_power')
            await self.coordinator.async_request_refresh()


class GrowattActivePowerRateNumber(GrowattEntity, NumberEntity):
    """Number entity for active power rate (max output power %)."""

    # Box rather than slider - see GrowattGenericNumber (#402).
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 0.0
    _attr_native_max_value = 100.0
    _attr_native_step = 1.0
    _attr_native_unit_of_measurement = "%"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        coordinator: GrowattModbusCoordinator,
        config_entry: ConfigEntry,
    ) -> None:
        """Initialize the number entity."""
        super().__init__(
            coordinator,
            config_entry,
            "active_power_rate",
            get_device_type_for_control('active_power_rate'),
        )

        self._attr_name = "Active Power Rate"
        self._attr_icon = "mdi:speedometer"


    @property
    def native_value(self) -> float | None:
        """Return the current value."""
        data = self.coordinator.data
        if data is None:
            return None

        # Read raw value (0-100) directly as percentage
        raw_value = getattr(data, 'active_power_rate', None)
        if raw_value is None:
            return None

        # Direct percentage value (scale = 1)
        return float(raw_value)

    async def async_set_native_value(self, value: float) -> None:
        """Update the current value."""
        # Direct integer value (0-100%)
        raw_value = int(value)

        # Validate range
        valid_range = WRITABLE_REGISTERS['active_power_rate']['valid_range']
        raw_value = max(valid_range[0], min(raw_value, valid_range[1]))

        # Write to Modbus register with read-back verification
        register = WRITABLE_REGISTERS['active_power_rate']['register']
        try:
            write_ok, verified = await self.hass.async_add_executor_job(
                self.coordinator.modbus_client.write_register_verified,
                register,
                raw_value,
            )
        except ModbusWriteError:
            _LOGGER.error("Failed to write active_power_rate (register %d)", register)
            return

        if not write_ok:
            raise HomeAssistantError(RATE_LIMITED_MESSAGE.format(name='active_power_rate'))

        if write_ok:
            if verified:
                _LOGGER.info("Set active_power_rate to %d%% (%s)", raw_value,
                             read_back_note(self.coordinator.modbus_client))
            else:
                _LOGGER.warning("active_power_rate: write succeeded but value reverted (possible cloud override)")
            self.coordinator.track_write(register, raw_value, 'active_power_rate')
            await self.coordinator.async_request_refresh()


class GrowattWitExportLimitWNumber(GrowattEntity, NumberEntity):
    """WIT VPP: Export limit in watts (holding register 203)."""

    # Box rather than slider - see GrowattGenericNumber (#402).
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 0.0
    _attr_native_max_value = 20000.0
    _attr_native_step = 1.0
    _attr_native_unit_of_measurement = "W"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        coordinator: GrowattModbusCoordinator,
        config_entry: ConfigEntry,
    ) -> None:
        super().__init__(
            coordinator,
            config_entry,
            "export_limit_w",
            get_device_type_for_control("export_limit_w"),
        )
        self._attr_name = "Export Limit (W)"
        self._attr_icon = "mdi:transmission-tower-export"


    @property
    def native_value(self) -> float | None:
        data = self.coordinator.data
        if data is None:
            return None
        raw_value = getattr(data, "export_limit_w", None)
        if raw_value is None:
            return None
        return float(raw_value)

    async def async_set_native_value(self, value: float) -> None:
        raw_value = int(max(0, min(int(value), 20000)))
        _LOGGER.debug("[WIT] Writing export_limit_w (203) = %d", raw_value)
        try:
            # WIT inverter rejects FC06 (Write Single Register) on reg 203 with Illegal Function.
            # Must use FC16 (Write Multiple Registers) instead.
            success = await self.hass.async_add_executor_job(
                self.coordinator.modbus_client.write_registers,
                203,
                [raw_value],
            )
        except Exception as err:  # noqa: BLE001
            _LOGGER.exception("[WIT] export_limit_w write failed: %s", err)
            return

        if success:
            _LOGGER.info("[WIT] Set export_limit_w to %dW", raw_value)
            await self.coordinator.async_request_refresh()
        else:
            _LOGGER.error("[WIT] Failed to write export_limit_w")


class GrowattWitActivePowerRateNumber(GrowattEntity, NumberEntity):
    """WIT VPP: Active power rate percent (holding register 201).

    WIT requires work_mode (202) to be written for charging/discharging.
    We re-assert work_mode before writing power rate when possible.
    """

    # Box rather than slider - see GrowattGenericNumber (#402).
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 0.0
    _attr_native_max_value = 100.0
    _attr_native_step = 1.0
    _attr_native_unit_of_measurement = "%"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        coordinator: GrowattModbusCoordinator,
        config_entry: ConfigEntry,
    ) -> None:
        super().__init__(
            coordinator,
            config_entry,
            "active_power_rate_vpp",
            get_device_type_for_control("active_power_rate"),
        )
        self._attr_name = "Active Power Rate (VPP %)"
        self._attr_icon = "mdi:speedometer"


    @property
    def native_value(self) -> float | None:
        data = self.coordinator.data
        if data is None:
            return None
        raw_value = getattr(data, "active_power_rate", None)
        if raw_value is None:
            return None
        return float(raw_value)

    async def async_set_native_value(self, value: float) -> None:
        raw_value = int(max(0, min(int(value), 100)))

        # Re-assert last known work_mode if we have it.
        last_mode = getattr(self.coordinator, "wit_last_work_mode", None)
        if last_mode is None:
            _LOGGER.warning(
                "[WIT] work_mode not set yet. Set Work Mode (Standby/Charge/Discharge) first; writing power_rate anyway."
            )
        else:
            _LOGGER.debug("[WIT] Re-asserting work_mode (202) = %s", last_mode)

        _LOGGER.debug("[WIT] Writing active_power_rate (201) = %d", raw_value)
        try:
            # If we have a non-standby mode, write it first.
            if isinstance(last_mode, int) and last_mode in (1, 2):
                ok_mode = await self.hass.async_add_executor_job(
                    self.coordinator.modbus_client.write_register,
                    202,
                    last_mode,
                )
                if not ok_mode:
                    _LOGGER.error("[WIT] Failed to write work_mode before power_rate")
                # ShineWiLan / WIT often benefits from a short delay between writes.
                await asyncio.sleep(0.4)

            success = await self.hass.async_add_executor_job(
                self.coordinator.modbus_client.write_register,
                201,
                raw_value,
            )
        except Exception as err:  # noqa: BLE001
            _LOGGER.exception("[WIT] active_power_rate write failed: %s", err)
            return

        if success:
            setattr(self.coordinator, "wit_last_power_rate", raw_value)
            _LOGGER.info("[WIT] Set active_power_rate to %d%%", raw_value)
            await self.coordinator.async_request_refresh()
        else:
            _LOGGER.error("[WIT] Failed to write active_power_rate")


# =============================================================================
# WIT VPP-specific Number Entities (30xxx registers)
# =============================================================================

def _inverter_waking(client) -> bool:
    """True while the coordinator reports the inverter is still waking up (#515).

    Set on the client from a failed poll until a poll gets through with no silent block.
    A read then is likely to wait out the full timeout, so the optional reads before a
    write are skipped. The write and its read-back are not.
    """
    return getattr(client, '_poll_recovering', False) is True


def _gate_readings(client) -> dict:
    """Last reading of each write-storage switch (holding 2 on MOD, #501), per client."""
    readings = getattr(client, '_gate_readings', None)
    if not isinstance(readings, dict):
        readings = {}
        try:
            client._gate_readings = readings
        except AttributeError:
            pass
    return readings


async def _inverter_already_holds(hass, client, register: int, raw_value: int, name: str) -> bool:
    """True when a FRESH read of holding `register` already equals `raw_value`.

    The no-op check for stored registers (#384): an automation re-applying the same value
    should not spend an EEPROM write cycle. Compared against a fresh read, not
    coordinator.data, so a value changed since the last poll is still written. An
    unreadable register returns False - a skipped write that should have happened is worse
    than a redundant one. Not for registers the protocol marks "not stored", where the
    write itself can be the command.
    """
    if _inverter_waking(client):
        # It would time out, and the write goes ahead either way (#515).
        return False
    current_raw = await hass.async_add_executor_job(client.read_holding_registers, register, 1)
    if current_raw is not None and len(current_raw) >= 1:
        if int(current_raw[0]) == (raw_value & 0xFFFF):
            _LOGGER.debug("%s already reads raw %d - skipping write to register %d",
                          name, raw_value, register)
            return True
        return False
    _LOGGER.debug("%s: could not read register %d before writing - proceeding without the "
                  "no-op check", name, register)
    return False


def _polled_soc(data, field: str) -> float | None:
    """A WIT VPP SOC limit as last polled, or None when it was not read.

    The cut-off numbers used to show a copy kept by the entity itself, which started at a
    fixed default (100 / 10) and only changed when written from Home Assistant. A limit set
    in ShinePhone, or before a restart, never reached it: a WIT showed 10 % while 30405
    held 30 % (#481).
    """
    if data is None or field in getattr(data, 'unread_fields', ()):
        return None
    value = getattr(data, field, None)
    return None if value is None else float(value)


class GrowattWitVppPowerPercentNumber(GrowattEntity, RestoreNumber):
    """WIT VPP: Power percentage for charge/discharge operations.

    This value is applied when Battery Mode is set to Charge or Discharge.
    It's stored locally and used by the Battery Mode select entity.

    Restored across restarts (#481). It is not an inverter register, so there is nothing
    to read it back from, and it used to return to 100 % on every restart. Someone who set
    it to their working setpoint then armed a session at full power after the next
    restart - a reporter measured 57-77 s at 100 % on each arming.
    """

    # Box rather than slider - see GrowattGenericNumber (#402).
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 1.0
    _attr_native_max_value = 100.0
    _attr_native_step = 1.0
    _attr_native_unit_of_measurement = "%"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:gauge"

    def __init__(
        self,
        coordinator: GrowattModbusCoordinator,
        config_entry: ConfigEntry,
    ) -> None:
        super().__init__(
            coordinator,
            config_entry,
            "vpp_power_percent",
            get_device_type_for_control("active_power_rate"),
        )
        self._attr_name = "VPP Power Rate"

    async def async_added_to_hass(self) -> None:
        """Put back the rate from before the restart, if there was one."""
        await super().async_added_to_hass()
        last = await self.async_get_last_number_data()
        restored = restore_vpp_power_percent(last.native_value if last else None)
        if restored is not None:
            setattr(self.coordinator, "wit_vpp_power_percent", restored)
            _LOGGER.debug("[WIT-VPP] Restored power rate %d%%", restored)

    @property
    def native_value(self) -> float | None:
        return float(getattr(self.coordinator, "wit_vpp_power_percent", 100))

    async def async_set_native_value(self, value: float) -> None:
        """Store the power percentage for use by Battery Mode entity."""
        power_percent = int(value)
        setattr(self.coordinator, "wit_vpp_power_percent", power_percent)
        _LOGGER.info("[WIT-VPP] Set power rate to %d%% (will apply on next mode change)", power_percent)
        # Written now so the state - and therefore what is restored - is current, not
        # whatever it was at the last poll.
        self.async_write_ha_state()


def restore_vpp_power_percent(value: Any) -> int | None:
    """A restored VPP Power Rate, or None when there is nothing usable to restore.

    Kept to the entity's own 1-100 range: a stored value outside it can only be corrupt,
    and falling back to the default is safer than arming with it.
    """
    try:
        percent = int(value)
    except (TypeError, ValueError):
        return None
    return percent if 1 <= percent <= 100 else None


class GrowattWitVppChargeCutoffSocNumber(GrowattEntity, NumberEntity):
    """WIT VPP: Charge cutoff SOC (30404) - stop charging when SOC reaches this %."""

    # Box rather than slider - see GrowattGenericNumber (#402).
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 10.0
    _attr_native_max_value = 100.0
    _attr_native_step = 1.0
    _attr_native_unit_of_measurement = "%"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:battery-charging-high"

    VPP_CHARGE_CUTOFF_SOC = 30404

    def __init__(
        self,
        coordinator: GrowattModbusCoordinator,
        config_entry: ConfigEntry,
    ) -> None:
        super().__init__(
            coordinator,
            config_entry,
            "vpp_charge_cutoff_soc",
            get_device_type_for_control("work_mode"),
        )
        self._attr_name = "Charge Cutoff SOC"


    @property
    def native_value(self) -> float | None:
        return _polled_soc(self.coordinator.data, "vpp_charge_stop_soc")

    async def async_set_native_value(self, value: float) -> None:
        raw_value = int(value)
        # Stored register: skip a write that changes nothing (#384, #509). An optimizer
        # raising and restoring this around idle periods should only spend a cycle when
        # the value actually moves.
        if await _inverter_already_holds(self.hass, self.coordinator.modbus_client,
                                         self.VPP_CHARGE_CUTOFF_SOC, raw_value,
                                         "WIT charge cutoff SOC"):
            return
        _LOGGER.info("[WIT-VPP] Setting charge cutoff SOC to %d%%", raw_value)

        try:
            success = await self.hass.async_add_executor_job(
                self.coordinator.modbus_client.write_register,
                self.VPP_CHARGE_CUTOFF_SOC,
                raw_value
            )

            if success:
                if self.coordinator.data is not None:
                    self.coordinator.data.vpp_charge_stop_soc = raw_value
                    self.coordinator.async_update_listeners()
                _LOGGER.info("[WIT-VPP] Successfully set charge cutoff SOC to %d%%", raw_value)
                await self.coordinator.async_request_refresh()
            else:
                _LOGGER.error("[WIT-VPP] Failed to set charge cutoff SOC")

        except Exception as err:  # noqa: BLE001
            _LOGGER.exception("[WIT-VPP] Failed to set charge cutoff SOC: %s", err)


class GrowattWitVppDischargeCutoffSocNumber(GrowattEntity, NumberEntity):
    """WIT VPP: On-grid discharge cutoff SOC (30405) - stop discharging when SOC drops to this %."""

    # Box rather than slider - see GrowattGenericNumber (#402).
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 10.0
    _attr_native_max_value = 100.0
    _attr_native_step = 1.0
    _attr_native_unit_of_measurement = "%"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:battery-alert-variant-outline"

    VPP_DISCHARGE_CUTOFF_SOC = 30405

    def __init__(
        self,
        coordinator: GrowattModbusCoordinator,
        config_entry: ConfigEntry,
    ) -> None:
        super().__init__(
            coordinator,
            config_entry,
            "vpp_discharge_cutoff_soc",
            get_device_type_for_control("work_mode"),
        )
        # 30405 is the on-grid floor; off-grid has its own (30475), so say which (#481).
        self._attr_name = "On-Grid Discharge Cutoff SOC"


    @property
    def native_value(self) -> float | None:
        return _polled_soc(self.coordinator.data, "vpp_ongrid_discharge_soc")

    async def async_set_native_value(self, value: float) -> None:
        raw_value = int(value)
        # Stored register: skip a write that changes nothing (#384, #509). An optimizer
        # raising and restoring this around idle periods should only spend a cycle when
        # the value actually moves.
        if await _inverter_already_holds(self.hass, self.coordinator.modbus_client,
                                         self.VPP_DISCHARGE_CUTOFF_SOC, raw_value,
                                         "WIT discharge cutoff SOC"):
            return
        _LOGGER.info("[WIT-VPP] Setting discharge cutoff SOC to %d%%", raw_value)

        try:
            success = await self.hass.async_add_executor_job(
                self.coordinator.modbus_client.write_register,
                self.VPP_DISCHARGE_CUTOFF_SOC,
                raw_value
            )

            if success:
                if self.coordinator.data is not None:
                    self.coordinator.data.vpp_ongrid_discharge_soc = raw_value
                    self.coordinator.async_update_listeners()
                _LOGGER.info("[WIT-VPP] Successfully set discharge cutoff SOC to %d%%", raw_value)
                await self.coordinator.async_request_refresh()
            else:
                _LOGGER.error("[WIT-VPP] Failed to set discharge cutoff SOC")

        except Exception as err:  # noqa: BLE001
            _LOGGER.exception("[WIT-VPP] Failed to set discharge cutoff SOC: %s", err)


class GrowattWitVppTouPeriodsNumber(GrowattEntity, NumberEntity):
    """WIT VPP: Number of active TOU periods (30411).

    Setting this to 0 disables TOU schedule and returns to self-consumption.
    Maximum 20 periods supported.
    """

    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 0.0
    _attr_native_max_value = 20.0
    _attr_native_step = 1.0
    _attr_native_unit_of_measurement = None
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:calendar-range"

    VPP_TOU_NUM_PERIODS = 30411

    def __init__(
        self,
        coordinator: GrowattModbusCoordinator,
        config_entry: ConfigEntry,
    ) -> None:
        super().__init__(
            coordinator,
            config_entry,
            "vpp_tou_periods",
            get_device_type_for_control("work_mode"),
        )
        self._attr_name = "TOU Active Periods"


    @property
    def native_value(self) -> float | None:
        return float(getattr(self.coordinator, "wit_vpp_tou_periods", 0))

    async def async_set_native_value(self, value: float) -> None:
        raw_value = int(value)
        _LOGGER.info("[WIT-VPP] Setting number of TOU periods to %d", raw_value)

        try:
            success = await self.hass.async_add_executor_job(
                self.coordinator.modbus_client.write_register,
                self.VPP_TOU_NUM_PERIODS,
                raw_value
            )

            if success:
                setattr(self.coordinator, "wit_vpp_tou_periods", raw_value)
                _LOGGER.info("[WIT-VPP] Successfully set TOU periods to %d", raw_value)
                await self.coordinator.async_request_refresh()
            else:
                _LOGGER.error("[WIT-VPP] Failed to set TOU periods")

        except Exception as err:  # noqa: BLE001
            _LOGGER.exception("[WIT-VPP] Failed to set TOU periods: %s", err)


class GrowattWitVppTouPeriodNumber(GrowattEntity, NumberEntity):
    """WIT VPP TOU period power entity.

    Handles the power level for a single TOU period (+100 = full charge, -100 = full discharge).
    Start/end times are TimeEntity instances in time.py.

    Register: base 30412 + (period-1)*3 + 2 (power offset).
    Writes use FC16 (write_registers) — WIT inverter rejects FC06 on VPP registers.
    """

    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_min_value = -100.0
    _attr_native_max_value = 100.0
    _attr_native_step = 1.0
    _attr_native_unit_of_measurement = '%'
    # Box rather than slider - see GrowattGenericNumber (#402).
    _attr_mode = NumberMode.BOX
    _attr_icon = 'mdi:battery-arrow-up-outline'

    def __init__(
        self,
        coordinator: GrowattModbusCoordinator,
        config_entry: ConfigEntry,
        period: int,
        slot: str = 'power',
    ) -> None:
        super().__init__(
            coordinator,
            config_entry,
            f"vpp_tou_p{period}_power",
            get_device_type_for_control("work_mode"),
        )
        self._period = period
        self._slot = 'power'
        self._register = 30412 + (period - 1) * 3 + 2  # power offset within the period triplet
        self._coordinator_attr = f"wit_vpp_tou_p{period}_power"

        self._attr_name = f"TOU Period {period} Power"

    @property
    def native_value(self) -> float | None:
        default = 0.0
        return float(getattr(self.coordinator, self._coordinator_attr, default))

    async def async_set_native_value(self, value: float) -> None:
        raw = int(value)
        # Two's complement for negative power values
        encoded = raw & 0xFFFF
        _LOGGER.info("[WIT-TOU] Period %d %s → %d (reg %d)", self._period, self._slot, raw, self._register)
        try:
            success = await self.hass.async_add_executor_job(
                self.coordinator.modbus_client.write_registers,
                self._register,
                [encoded],
            )
            if success:
                setattr(self.coordinator, self._coordinator_attr, raw)
                _LOGGER.info("[WIT-TOU] Period %d %s set to %d", self._period, self._slot, raw)
                await self.coordinator.async_request_refresh()
            else:
                _LOGGER.error("[WIT-TOU] Failed to write period %d %s", self._period, self._slot)
        except Exception as err:  # noqa: BLE001
            _LOGGER.exception("[WIT-TOU] Period %d %s write error: %s", self._period, self._slot, err)
