#!/usr/bin/env python3
"""
Growatt Inverter Register Definitions and Integration Constants
Modbus register mappings for Growatt inverters
Based on official Growatt Protocol V1.39 (2024.04.16)

REQUIREMENTS:
- Python 3.7+

Usage:
    from const import REGISTER_MAPS, STATUS_CODES
    registers = REGISTER_MAPS['MIN_7000_10000TL_X']
"""

# Import register maps from profile package
# If running as standalone module, profiles must be importable
try:
    from .profiles import (
        REGISTER_MAPS,
        get_profile,
        get_available_profiles,
        get_profile_keys,
        list_profiles,
    )
except ImportError:
    # Fallback for standalone testing
    from profiles import (
        REGISTER_MAPS,
        get_profile,
        get_available_profiles,
        get_profile_keys,
        list_profiles,
    )

# ============================================================================
# HOME ASSISTANT INTEGRATION CONSTANTS
# ============================================================================

DOMAIN = "growatt_modbus"

# Configuration Constants
CONF_SLAVE_ID = "slave_id"
CONF_CONNECTION_TYPE = "connection_type"
CONF_DEVICE_PATH = "device_path"
CONF_BAUDRATE = "baudrate"
CONF_REGISTER_MAP = "register_map"
CONF_INVERTER_SERIES = "inverter_series"
CONF_INVERT_GRID_POWER = "invert_grid_power"  # For reversed CT clamps (AC side)
# Setup-time only: offered after a failed connection test so an unreachable or
# not-yet-supported inverter can still be added (#389). Never stored on the entry.
CONF_ADD_ANYWAY = "add_anyway"
CONF_INVERT_BATTERY_POWER = "invert_battery_power"  # For inverters with opposite battery power sign
CONF_DEVICE_STRUCTURE_VERSION = "device_structure_version"

# Default Values
DEFAULT_PORT = 502
DEFAULT_SLAVE_ID = 1
DEFAULT_BAUDRATE = 9600

# Device Structure Version
# Version 1: Single device (legacy)
# Version 2: Multi-device (inverter, solar, grid, load, battery)
#            Controls are within their respective devices (inverter or battery)
CURRENT_DEVICE_STRUCTURE_VERSION = 2

# ============================================================================
# SHARED CONNECTION MODE
# When two TCP entries share the same host:port, a single ModbusTcpClient is
# reused with a threading.Lock to serialize reads and prevent RS485 cross-talk.
# ============================================================================
SHARED_LOCK_TIMEOUT = 60       # seconds to wait for shared bus lock before giving up
DEFAULT_INTER_SLAVE_DELAY_MS = 50  # ms pause after each slave poll to let RS485 bus settle

# ============================================================================
# PROTOCOL VARIANT OVERRIDE (#385)
# ============================================================================
# Ten inverter families exist as two register maps - a V1.39 legacy one and a VPP V2.01 one.
# Which is used comes from `vpp_protocol_confirmed`, set by auto-detection at setup, and the
# profile dropdown deliberately shows one plain name for both: the distinction is an
# implementation detail of the protocol and most users never need it.
#
# It still has to be correctable. When the stored flag disagrees with the hardware there was
# no way back - re-selecting the same family name re-resolved through the same flag, so the
# only escape was deleting the config entry and losing entity IDs, automations and history.
# That is what made #377 take two days: a fix landed in the profile the reporter was not on,
# his own detection output said "no VPP support", and he could not act on it.
#
# AUTO keeps whatever detection concluded, so nothing changes for anyone who does not go
# looking. The two explicit values override it.
PROTOCOL_VARIANT_AUTO = "auto"
PROTOCOL_VARIANT_LEGACY = "legacy"
PROTOCOL_VARIANT_V201 = "v201"

# ============================================================================
# PEAK SHAVING — UNSET LIMITS (#380)
# ============================================================================
# The demand-management power limits (3307, 3308, 3311) sit at a ceiling rather than at
# zero when peak shaving has never been configured. Measured on a MID 25KTL3-XH: 30000 on
# both demand limits and 65535 on the AC charge limit, which decode at x0.1 to 3000 kW and
# 6553.5 kW on a 25 kW inverter.
#
# A *configured* MOD 10KTL3-XH on the same register map reads 75 (7.5 kW) on all three, so
# these sentinels do not collide with a legitimate setting. The read succeeds either way —
# nothing errors and nothing logs — so without this the sensors publish a stable, typed,
# entirely wrong number.
#
# The ceiling is a backstop for unset encodings we have not seen. It mirrors the 1000 kWh
# sanity limit already applied to PV energy sums: no single-inverter demand limit in this
# range is a real setting.
PEAK_SHAVING_UNSET_RAW = (30000, 65535)
PEAK_SHAVING_MAX_PLAUSIBLE_KW = 1000.0

# Deliberately NOT given the same treatment: peak_shaving_reserve_soc (3310) and
# grid_charge_stopped_soc (3312). An SOC has no absurd ceiling to give it away — 50 % reads
# identically whether it was configured or left at the factory default, on both the MOD and
# the MID. Unset is undetectable by value there, so guessing would be worse than leaving it.

# ============================================================================
# SENSOR TYPE CLASSIFICATIONS FOR OFFLINE BEHAVIOR
# ============================================================================

SENSOR_TYPES = {
    # Power sensors - should go to 0 when offline
    'power': [
        'pv1_power', 'pv2_power', 'pv3_power', 'pv_total_power',
        'ac_power', 'grid_power', 'grid_export_power', 'grid_import_power',
        'power_to_grid', 'power_to_load', 'power_to_user',
        'ct_grid_import_l1', 'ct_grid_import_l2',
        'ct_grid_export_l1', 'ct_grid_export_l2',
        'inverter_to_load_l1', 'inverter_to_load_l2',
        'self_consumption', 'house_consumption',
        # Battery power sensors
        'battery_power', 'battery_charge_power', 'battery_discharge_power',
        # Three-phase power sensors
        'ac_power_r', 'ac_power_s', 'ac_power_t',
        # SPF Off-Grid power sensors
        'ac_input_power', 'ac_apparent_power', 'load_power',
    ],

    # Daily total sensors - retain until midnight, then reset
    'daily_total': [
        'energy_today', 'energy_to_grid_today', 'grid_import_energy_today',
        'load_energy_today', 'energy_to_user_today', 'grid_energy_today',
        # Battery daily sensors
        'battery_charge_today', 'battery_discharge_today',
        # SPF Off-Grid daily battery sensors
        'ac_charge_energy_today', 'ac_discharge_energy_today',
        'op_discharge_energy_today',
        # SPF generator daily energy
        'generator_discharge_today',
    ],

    # Lifetime total sensors - always retain last value
    'lifetime_total': [
        'energy_total', 'pv_energy_total', 'energy_to_grid_total', 'grid_import_energy_total',
        'load_energy_total', 'energy_to_user_total', 'grid_energy_total',
        # Battery lifetime sensors
        'battery_charge_total', 'battery_discharge_total',
        # SPF Off-Grid lifetime battery sensors
        'op_discharge_energy_total',
        # SPF/WIT AC charge/discharge lifetime totals
        'ac_charge_energy_total', 'ac_discharge_energy_total',
        # SPF generator lifetime energy
        'generator_discharge_total',
    ],

    # Diagnostic sensors - go unavailable when offline
    'diagnostic': [
        'pv1_voltage', 'pv1_current', 'pv2_voltage', 'pv2_current',
        'pv3_voltage', 'pv3_current',
        'ac_voltage', 'ac_current',
        'ac_frequency', 'inverter_temp', 'ipm_temp', 'boost_temp',
        'self_consumption_percentage',
        # Battery diagnostic sensors
        'battery_voltage', 'battery_current', 'battery_soc', 'battery_temp',
        # Three-phase diagnostic sensors
        'ac_voltage_r', 'ac_voltage_s', 'ac_voltage_t',
        'ac_current_r', 'ac_current_s', 'ac_current_t',
    ],

    # Status sensors - show "offline" when not responding
    'status': ['status', 'grid_connection_status', 'derating_mode', 'fault_code', 'warning_code',
               'priority_mode', 'battery_derating_mode'],
}

# WRITABLE REGISTERS - Control Entities
WRITABLE_REGISTERS = {
    # PV startup (connect) voltage — reg 17, x0.1 V. Scoped to the MIC MIN-range
    # profile: reg 17 was field-confirmed writable on a MIC 2000TL-X (DTC 5200,
    # firmware "PV 200"), reading 500 (=50.0 V) at factory default and accepting an
    # FC06 write. Raising it delays grid-connect until the string can sustain voltage,
    # which stops dawn/dusk on/off hunting on a single high-voltage panel. Its meaning
    # is not verified on other families, so it is not exposed generally.
    # The protocol gives no range. 50.0–550.0 V is the MPPT window across the models on
    # this profile, per Growatt datasheets: MIC 600-2000TL-X start at 50 V (MPPT 50-500 V),
    # MIC 2500-3300TL-X at 80 V (65-550 V), MIN-class units at 100 V (max DC 550 V). Every
    # factory value seen (500, 800, 1000 raw) sits inside it, so the control never shows
    # as unavailable because an installer's setting is out of range.
    'pv_start_voltage': {
        'register': 17,
        'scale': 0.1,                     # raw 500 -> 50.0 V
        'valid_range': (500, 5500),       # 50.0–550.0 V (raw, clamped on write)
        'unit': 'V',
        'label': 'PV Startup Voltage',
        'only_profiles': ['MIC_2500_6000TL_X_MIN_RANGE'],
        'desc': 'PV startup/connect voltage. Raise to stop dawn/dusk on/off hunting; keep below panel Voc.',
    },

    # Grid-Tied Inverter Controls
    'export_limit_mode': {
        'register': 122,
        'scale': 1,
        'valid_range': (0, 3),
        'options': {
            0: 'Disabled',
            1: 'RS485 External Meter',
            2: 'RS232 External Meter',
            3: 'CT Clamp Limit'
        }
    },
    'export_limit_power': {
        'register': 123,
        'not_profiles': ['SPE_8000_12000_ES'],  # SPE reg 123 = export_min_soc (different semantic)
        'scale': 0.1,  # Store as 0-1000, display as 0-100.0%
        'valid_range': (0, 1000),  # 0 = 0%, 1000 = 100%
        'unit': '%'
    },
    'max_output_power_rate': {
        'register': 3,
        'scale': 1,  # Direct percentage: 0-100
        'valid_range': (0, 100),  # 0% to 100%
        'unit': '%',
        'desc': 'Maximum output power limitation',
        # Register 3 is NOT a power rate on the off-grid protocol (#444).
        #
        # V1.39 holding 3 is the active power rate and this control is right for every
        # grid-tied family. The off-grid table says something else entirely:
        #
        #     3 | UtiOutStart    | Uti Time             | W | bit0~bit7
        #     4 | UtiOutEnd      | Uti Output End Time  | W | bit0~bit7
        #     5 | UtiChargeStart | Uti Time             | W | bit0~bit7
        #     6 | UtiChargeEnd   | Uti Charge End Time  | W | bit0~bit7
        #
        # Hours, 0-23, which ShinePhone shows as the output and charging period times. On an
        # SPF the entity read 0 % while the inverter was at full output - and being writable,
        # anyone "setting the limit to 100" would have written **hour 100** into the
        # inverter's output schedule. Reported by @eugeniodb against the app and the SPF
        # 3500/5000 ES manual v4.0; his raw dump reads 0/0/0/0, the factory default rather
        # than a failed read.
        'not_profiles': ['SPF_3000_6000_ES_PLUS', 'SPE_8000_12000_ES'],
        # Whether a write here is stored depends on holding 2 (#501). V1.39:
        #
        #     2 | PF CMD | Set holding register 3,4,5,99 CMD will be set or not(1/0),
        #                  if not, these settings are the initial value.
        #
        # When it is not 1 the inverter applies the rate but register 3 keeps reading its
        # initial value, so the read-back says nothing about what is in force. Two MOD
        # TL3-X read holding 2 as 65535 (not implemented) and register 3 as 100 throughout,
        # while a lower written rate visibly throttled output. See GrowattGenericNumber.
        'stored_if_holding_reads': (2, 1),
    },

    # =========================================================================
    # WIT VPP / Remote power controls (field tested)
    # Holding registers: 201 (percent), 202 (enable)
    # =========================================================================
    # =========================================================================
    # WIT VPP / Remote power controls (field tested)
    # Holding registers:
    #   201 = Active Power Rate (%)
    #   202 = Work Mode / Remote Command (0 standby, 1 charge, 2 discharge)
    #   203 = Export Limit (W), 0 = zero export
    #   30100 = VPP Control Authority (master enable)
    #   30407 = Remote Power Control Enable (timed override)
    #   30408 = Remote Power Control Charging Time (minutes)
    #   30409 = Remote Charge/Discharge Power (%)
    # =========================================================================
    'active_power_rate': {
        'register': 201,
        'scale': 1,
        'valid_range': (0, 100),
        'unit': '%',
        'desc': 'VPP remote active power command (percent) – requires work_mode'
    },
    'work_mode': {
        'register': 202,
        'scale': 1,
        'valid_range': (0, 2),
        'options': {
            0: 'Standby',
            1: 'Charge',
            2: 'Discharge'
        },
        'desc': 'VPP remote work mode / command'
    },
    'export_limit_w': {
        'register': 203,
        'scale': 1,
        'valid_range': (0, 20000),
        'unit': 'W',
        'desc': 'Export limit in watts (0 = zero export)'
    },
    'control_authority': {
        # Off by default: a standing control_authority silently removes the TOU
        # schedule from circuit, and the loss shows up as cheap-rate charging that
        # never happened rather than as any error (#373).
        'disabled_by_default': True,
        'register': 30100,
        'scale': 1,
        'valid_range': (0, 1),
        'options': {
            0: 'Disabled',
            1: 'Enabled'
        },
        'desc': 'VPP master enable switch. WARNING: enabling this without also enabling remote_power_control (30407) suspends local battery logic and causes the inverter to draw load from the grid (VPP standby state).'
    },
    'vpp_export_limit_enable': {
        'register': 30200,
        'label': 'VPP Export Limit Enable',
        'scale': 1,
        'valid_range': (0, 1),
        'options': {
            0: 'Disabled',
            1: 'Enabled'
        },
        'desc': 'VPP Export limitation enable'
    },
    'vpp_export_limit_power_rate': {
        'register': 30201,
        'scale': 1,
        'valid_range': (0, 100),
        'unit': '%',
        'signed': True,
        'desc': 'Export limit power rate (0–100%; 0=zero export, 100=full export). Negative values trigger WIT warning 401 fault state.'
    },
    'static_active_power_limit': {
        # VPP 30154, % of rated power, not stored. On a MIN 3000TL-XH2 wired to the RS485
        # port it limited output only after Control Authority (30100) was set to 1; with
        # 30100 at 0 the percentage was ignored (#524). Off by default for the same reason
        # as control_authority: the authority it depends on takes the TOU schedule out of
        # circuit (#373).
        'label': 'Static Active Power Limit',
        'disabled_by_default': True,
        'register': 30154,
        'scale': 1,
        'valid_range': (0, 100),
        'unit': '%',
        'only_profiles': ['MIN_TL_XH2_3000_10000_V201'],
        'desc': 'Output limit as a percent of rated power. Takes effect only while Control Authority (30100) is Enabled. Not stored.'
    },
    'remote_power_control_enable': {
        # Off by default: a standing control_authority silently removes the TOU
        # schedule from circuit, and the loss shows up as cheap-rate charging that
        # never happened rather than as any error (#373).
        'disabled_by_default': True,
        'register': 30407,
        'scale': 1,
        'valid_range': (0, 1),
        'options': {
            0: 'Disabled',
            1: 'Enabled'
        },
        'desc': 'Enable timed charge/discharge power override'
    },
    'remote_power_control_charging_time': {
        # Off by default: a standing control_authority silently removes the TOU
        # schedule from circuit, and the loss shows up as cheap-rate charging that
        # never happened rather than as any error (#373).
        'disabled_by_default': True,
        'register': 30408,
        # "Not stored" in VPP V2.05: always written, never skipped as a no-op (#481).
        'not_stored': True,
        'scale': 1,
        'valid_range': (0, 1440),
        'unit': 'min',
        'desc': 'Duration for remote power control (0-1440 minutes)'
    },
    'remote_charge_and_discharge_power': {
        # Off by default: a standing control_authority silently removes the TOU
        # schedule from circuit, and the loss shows up as cheap-rate charging that
        # never happened rather than as any error (#373).
        'disabled_by_default': True,
        'register': 30409,
        'not_stored': True,
        'scale': 1,
        'valid_range': (-100, 100),
        'unit': '%',
        'desc': 'Remote charge/discharge power (-100% to +100%, negative=discharge, positive=charge)',
        'signed': True
    },
    'vpp_ac_charge_enable': {
        # Off by default: a standing control_authority silently removes the TOU
        # schedule from circuit, and the loss shows up as cheap-rate charging that
        # never happened rather than as any error (#373).
        'disabled_by_default': True,
        'register': 30410,
        'label': 'VPP AC Charge Enable',
        'scale': 1,
        'valid_range': (0, 2),
        'options': {
            0: 'Disabled',
            1: 'PV priority',
            2: 'AC priority',
        },
        'desc': 'AC charging enable (0=off, 1=PV charging first, 2=AC charging first)'
    },


    # SPF Off-Grid Inverter Controls
    'output_config': {
        'register': 1,
        'scale': 1,
        'valid_range': (0, 3),
        'options': {
            0: 'SBU (Battery First)',
            1: 'SOL (Solar First)',
            2: 'UTI (Utility First)',
            3: 'SUB (Solar & Utility First)'
        }
    },
    'charge_config': {
        'register': 2,
        'scale': 1,
        'valid_range': (0, 2),
        'options': {
            0: 'CSO (Solar First)',
            1: 'SNU (Solar & Utility)',
            2: 'OSO (Solar Only)'
        }
    },
    'ac_input_mode': {
        'register': 8,
        'label': 'AC Input Mode',
        'scale': 1,
        'valid_range': (0, 2),
        'options': {
            0: 'APL (Appliance)',
            1: 'UPS',
            2: 'GEN (Generator)'
        }
    },
    'battery_type': {
        'register': 39,
        'scale': 1,
        'valid_range': (0, 4),
        'options': {
            0: 'AGM',
            1: 'Flooded (FLD)',
            2: 'User Defined',
            3: 'Lithium',
            4: 'User Defined 2'
        }
    },
    # Max total charge current — LCD "Program 02" (#376).
    #
    # Caps ac_charge_current (38) when set lower: the manual states that if Program 02 is
    # below Program 11, the inverter applies Program 02 to the utility charger as well.
    #
    # 10-100A is from the SPF 6000ES Plus LCD manual, not the 0~400 in the family-wide
    # protocol document. The floor of 10 is real — this panel scrolls to 999 and silently
    # discards an out-of-range save, so a slider offering 0-9 would look accepted and do
    # nothing.
    #
    # unavailable_when: the manual says "(If LI is selected in Program 5, this program
    # can't be set up)". Program 05 is battery type, register 39, where 3 = Lithium. A
    # write on a Lithium system would be discarded the same silent way, so the control is
    # withheld rather than offered and ignored. Checked against live data each update,
    # unlike the profile-membership gating used elsewhere.
    'max_charge_current': {
        'register': 34,
        'scale': 1,
        # Floor from the SPF 6000ES Plus manual, ceiling from the protocol (#376, #444).
        #
        # The floor of 10 is load-bearing and stays: that panel accepts an out-of-range save
        # in its UI and then silently discards it, so offering 0-9 would look like it worked.
        #
        # The ceiling of 100 was from the same manual and is one model's limit, not the
        # family's. The off-grid table gives "34 | MaxChargeCurr | 0~400, step 1A, default
        # 70", and an SPF 5000 ES answers 120 - which Home Assistant then refused to display,
        # because it validates an entity's *state* against these bounds and not just what a
        # user may set. A working register looked like a failed read.
        'valid_range': (10, 400),
        'unit': 'A',
        'unavailable_when': ('battery_type', 3),
        'desc': 'Max total charge current, solar + utility (LCD Program 02). Floor 10A from '
                'the SPF 6000ES Plus manual, ceiling 400A from the off-grid protocol; not '
                'settable when battery type is Lithium'
    },
    # Bulk and float charging voltage — LCD "Program 19" and "Program 20" (#384).
    #
    # valid_range is in raw units: 480-584 at scale 0.1 gives 48.0-58.4 V. Taken from the
    # manual, and unusually well evidenced — the reporter photographed the SPF 6000ES Plus
    # and SPF 3000-5000 ES manuals side by side and Programs 19/20 are identical in both, so
    # unlike max_charge_current these do not vary across the family. (The protocol
    # spreadsheet disagrees at 500~640 and 500~560; the two manuals agree with each other
    # and are model-specific, so they govern.)
    #
    # disabled_by_default: these are the only controls here where a wrong value damages
    # hardware rather than producing a wrong reading. The range is the inverter's own limit,
    # so an out-of-range write is rejected and reverts — but an in-range value that is wrong
    # for a particular battery chemistry will be accepted. Created disabled so operating
    # them is a deliberate act rather than a slider that appears next to scan interval.
    #
    # available_when: both programs read "If self-defined is selected in program 5, this
    # program can be set up". Program 5 is battery type (register 39), where 2 = User
    # Defined and 4 = User Defined 2.
    # Bulk and Float constrain each other: the firmware refuses a bulk voltage below the
    # float voltage, and the refusal is silent - the write is acknowledged and the value
    # reverts, which surfaced as a "settings are being reverted" repair notice about the
    # integration rather than as an invalid request (#387).
    #
    # Declared per control rather than inferred. This is the only pair known to interact,
    # and nothing suggests the other SPF controls do.
    'bulk_charge_voltage': {
        'register': 35,
        'scale': 0.1,
        'valid_range': (480, 584),
        'not_below': 'float_charge_voltage',
        'unit': 'V',
        'available_when': ('battery_type', (2, 4)),
        'disabled_by_default': True,
        'desc': 'Bulk / C.V. charging voltage (LCD Program 19). 48.0-58.4V, default 56.4V. '
                'Settable only on a self-defined battery type'
    },
    'float_charge_voltage': {
        'register': 36,
        'scale': 0.1,
        'valid_range': (480, 584),
        'not_above': 'bulk_charge_voltage',
        'unit': 'V',
        'available_when': ('battery_type', (2, 4)),
        'disabled_by_default': True,
        'desc': 'Float charging voltage (LCD Program 20). 48.0-58.4V, default 54.0V. '
                'Settable only on a self-defined battery type'
    },
    'ac_charge_current': {
        'register': 38,
        'label': 'AC Charge Current',
        'scale': 1,
        'valid_range': (0, 80),
        'unit': 'A',
        'desc': 'AC charging current limit (0-80A, stored directly)'
    },
    'gen_charge_current': {
        'register': 83,
        'scale': 1,
        'valid_range': (0, 80),
        # The SPE 8000-12000 ES inherits this register from the SPF map, but 80 A is an
        # SPF limit. An SPE 12000 ES offers 0-250 A for it on the inverter, and its register
        # already held 115 and 120 - values the 80 A cap then refused to display (#516).
        'valid_range_by_profile': {'SPE_8000_12000_ES': (0, 250)},
        'unit': 'A',
        'desc': 'Generator charging current limit (0-80A on SPF, 0-250A on SPE 8000-12000 ES, '
                'stored directly)'
    },
    # Battery-type-dependent registers (special handling required)
    'bat_low_to_uti': {
        'register': 37,
        # Not "... Voltage": number.py switches this entity's unit between "%" and "V" on
        # battery type, so a name claiming either is wrong for half the owners.
        'label': 'Battery to Utility Switchover',
        'scale': 0.1,
        'valid_range': (0, 1000),  # Full range: Lithium 0-100%, Non-Lithium 20.0-64.0V
        # Cannot exceed Utility to Battery Switchover (95). An SPF 6000 ES Plus (firmware
        # 100.06) acknowledged 21-25 % here and reverted to 20 % while 95 stood at 20 %, and
        # accepted the same values once 95 was raised first (#471). Same silent refusal as
        # Bulk/Float (#387). Confirmed in SOC mode; the ordering is the same in volts.
        'not_above': 'ac_to_bat_volt',
        'unit': 'V/%',  # Unit depends on battery_type
        'desc': 'Battery to Grid: SOC level to switch from battery to utility',
        'battery_dependent': True
    },
    'ac_to_bat_volt': {
        'register': 95,
        'label': 'Utility to Battery Switchover',  # see bat_low_to_uti above
        'scale': 0.1,
        'valid_range': (0, 1000),  # Full range: Lithium 0-100%, Non-Lithium 20.0-64.0V
        'not_below': 'bat_low_to_uti',  # see bat_low_to_uti (#471)
        'unit': 'V/%',  # Unit depends on battery_type
        'desc': 'Grid to Battery: SOC level to switch back from utility to battery mode',
        'battery_dependent': True
    },
    'bat_low_cutoff': {
        'register': 82,
        'label': 'Battery Cut-Off',  # no "Voltage"/"SOC" — see bat_low_to_uti above
        'scale': 0.1,
        'valid_range': (0, 1000),  # Full range: Lithium 0-100%, Non-Lithium 20.0-64.0V
        'unit': 'V/%',  # Unit depends on battery_type
        'desc': 'Battery undervoltage cut-off point: how deep the battery discharges '
                'before the inverter stops drawing from it',
        'battery_dependent': True
    },

    # SPE 8000-12000 ES Grid-Tie Export Controls (confirmed working via nicauswu field data, Issue #322)
    # These registers are SPE-only (only_profiles guard prevents cross-profile contamination).
    'spe_grid_export_enable': {
        'register': 115,
        'label': 'SPE Grid Export Enable',
        'only_profiles': ['SPE_8000_12000_ES'],
        'scale': 1,
        'valid_range': (0, 1),
        'options': {0: 'Disabled', 1: 'Enabled'},
        'desc': 'Grid export enable/disable',
    },
    'spe_battery_export_enable': {
        'register': 118,
        'label': 'SPE Battery Export Enable',
        'only_profiles': ['SPE_8000_12000_ES'],
        'scale': 1,
        'valid_range': (0, 1),
        'options': {0: 'Disabled', 1: 'Enabled'},
        'desc': 'Battery-to-grid export enable/disable',
    },
    'spe_export_limit_power': {
        'register': 119,
        'label': 'SPE Export Limit Power',
        'only_profiles': ['SPE_8000_12000_ES'],
        'scale': 0.1,
        'valid_range': (0, 120),
        'unit': 'kW',
        'desc': 'Grid export power limit (0-12kW, stored as 0-120 × 0.1 kW)',
    },
    # SPF 6000 ES Plus and siblings, firmware 100.08/101.07 and later (#437).
    #
    # Same register as spe_output_priority below and the same underlying setting - the
    # protocol calls it uwLoadFirst - but only two of the three orderings exist on SPF, so
    # this is a separate entry rather than widening that one's `only_profiles`. Offering a
    # LUB option here would let someone write a mode the hardware does not implement.
    #
    # Named for what the inverter's own screen shows rather than for what the register
    # does, deliberately: SPF already has `output_config` (SBU/SOL/UTI/SUB) called "Output
    # Priority", and a second control with a similar name would be read as the same thing.
    'spf_blu_lbu_mode': {
        'register': 116,
        'label': 'BLU/LBU Mode',
        'only_profiles': ['SPF_3000_6000_ES_PLUS'],
        'scale': 1,
        'valid_range': (0, 1),
        'options': {0: 'BLU', 1: 'LBU'},
        'desc': 'Energy priority (uwLoadFirst): BLU=Battery first, LBU=Load first. '
                'Added by firmware 100.08/101.07; older firmware does not have it.',
    },

    'spe_output_priority': {
        'register': 116,
        'label': 'SPE Output Priority',
        'only_profiles': ['SPE_8000_12000_ES'],
        'scale': 1,
        'valid_range': (0, 2),
        'options': {0: 'BLU', 1: 'LBU', 2: 'LUB'},
        'desc': 'PV Energy Priority in SUB Mode (uwLoadFirst): BLU=Battery-Load-Utility, LBU=Load-Battery-Utility, LUB=Load-Utility-Battery',
    },
    'spe_feed_range': {
        'register': 117,
        'label': 'SPE Feed Range',
        'only_profiles': ['SPE_8000_12000_ES'],
        'scale': 1,
        'options': {0: 'Asia', 1: 'Europe', 2: 'South America', 3: 'South Africa', 7: 'South Africa (Alt)'},
        'desc': 'Grid compliance region (uwFeedRange) — firmware-determined, writes may be rejected',
    },
    'spe_battery_export_max_current': {
        'register': 120,
        'label': 'SPE Battery Export Max Current',
        'only_profiles': ['SPE_8000_12000_ES'],
        'scale': 1,
        'valid_range': (0, 280),
        'unit': 'A',
        'desc': 'Max battery current for grid export (uwBatFeedCurr): 0-280 A (hardware cap on SPE 12000ES)',
    },
    'spe_bat_feed_vloss': {
        'register': 121,
        'label': 'SPE Battery Feed Cutoff Voltage',
        'only_profiles': ['SPE_8000_12000_ES'],
        'scale': 0.1,
        'valid_range': (420, 540),
        'unit': 'V',
        'desc': 'Battery voltage loss point to stop export (uwBatFeedVLoss): raw 420-540 = 42-54V',
    },
    'spe_bat_feed_vback': {
        'register': 122,
        'label': 'SPE Battery Feed Resume Voltage',
        'only_profiles': ['SPE_8000_12000_ES'],
        'scale': 0.1,
        'valid_range': (440, 560),
        'unit': 'V',
        'desc': 'Battery voltage back point to resume export (uwBatFeedVBack): raw 440-560 = 44-56V',
    },
    # SPE reg 123 = export min SOC. Separate from SPH reg 123 = export_limit_power (%).
    # The not_profiles guard on export_limit_power prevents cross-contamination.
    # Protocol V0.26 valid range is 5-90, not 0-100.
    'spe_export_min_soc': {
        'register': 123,
        'label': 'SPE Export Min SOC',
        'only_profiles': ['SPE_8000_12000_ES'],
        'scale': 1,
        'valid_range': (5, 90),
        'unit': '%',
        'desc': 'Min battery SOC to allow export (uwBatFeedSocLoss): 5-90% per Protocol V0.26',
    },
    # Protocol V0.26 valid range is 15-100.
    'spe_export_back_soc': {
        'register': 124,
        'label': 'SPE Export Back SOC',
        'only_profiles': ['SPE_8000_12000_ES'],
        'scale': 1,
        'valid_range': (15, 100),
        'unit': '%',
        'desc': 'SOC back point to resume export (uwBatFeedSocBack): 15-100% per Protocol V0.26',
    },

    'discharge_power_rate': {
        'register': 1070,
        'scale': 1,
        'valid_range': (0, 100),
        'unit': '%',
        'desc': 'Battery discharge power rate limit (0-100%)'
    },
    'discharge_stopped_soc': {
        'register': 1071,
        'label': 'Discharge Stopped SOC',
        'scale': 1,
        'valid_range': (0, 100),
        'unit': '%',
        'desc': 'SOC level to stop battery discharge'
    },
    # Not in official Growatt Modbus protocol documentation.
    # Source: https://www.photovoltaikforum.com/thread/192228-growatt-sph-modbus-rtu-rj45-pinout-und-register-beschreibung/?postID=3017838#post3017838
    # Also used by the homeassistant-solax-modbus plugin_growatt.py (register 608, GEN3/SPH).
    'load_first_battery_minimum_soc': {
        'register': 608,
        'scale': 1,
        'valid_range': (10, 100),
        'unit': '%',
        'desc': 'Minimum battery SOC in Load First mode — inverter stops discharging below this level'
    },
    'charge_power_rate': {
        'register': 1090,
        'label': 'AC Charge Power Rate',
        'scale': 1,
        'valid_range': (0, 100),
        'unit': '%',
        'desc': 'Battery charge power rate limit (0-100%)'
    },
    'charge_stopped_soc': {
        'register': 1091,
        'label': 'AC Charge Stop SOC',
        'scale': 1,
        'valid_range': (0, 100),
        'unit': '%',
        'desc': 'SOC level to stop battery charge'
    },
    'ac_charge_enable': {
        'register': 1092,
        'skip_unchanged': True,
        'label': 'AC Charge Enable',
        'scale': 1,
        'valid_range': (0, 1),
        'options': {
            0: 'Disabled',
            1: 'Enabled'
        },
        'desc': 'Enable charging from AC (grid/backup)'
    },
    'system_enable': {
        'register': 1008,
        'scale': 1,
        'valid_range': (0, 1),
        'options': {
            0: 'Disabled',
            1: 'Enabled'
        },
        'desc': 'System enable control (SPH HU models)'
    },

    # Battery First time slots 1-3, registers 1100-1108 (#386).
    #
    # Protocol V1.39 calls these "Bat First Start/Stop Time 1..3" and the Growatt app shows
    # them under Battery First, so that is what the labels say. They were previously
    # displayed as "AC Charge Time Period N", which is true in effect - Battery First is the
    # charge schedule - but gave no clue which of the app's groups they correspond to.
    #
    # The control names keep their existing form. Renaming them would change entity IDs and
    # break automations, which is too high a price for a labelling error; only the display
    # name is corrected. Same remedy as #362.
    # AC Charge Time Period Controls (hex-packed: hours*256 + minutes, e.g. 06:00 = 0x0600 = 1536)
    # These are SPH AC-charge scheduling slots (registers 1100-1108), distinct from
    # the Battery First / Grid First extended slots at 1017-1088.
    'time_period_1_start': {
        'register': 1100,
        'scale': 1,
        'valid_range': (0, 5947),
        'unit': '',
        'label': 'Battery First Period 1 Start',
        'desc': 'AC charge period 1 start time (hex-packed: hours*256+minutes, e.g. 06:00 = 0x0600 = 1536)'
    },
    'time_period_1_end': {
        'register': 1101,
        'scale': 1,
        'valid_range': (0, 5947),
        'unit': '',
        'label': 'Battery First Period 1 End',
        'desc': 'AC charge period 1 end time (hex-packed: hours*256+minutes, e.g. 22:00 = 0x1600 = 5632)'
    },
    'time_period_1_enable': {
        'register': 1102,
        'skip_unchanged': True,
        'scale': 1,
        'valid_range': (0, 1),
        'options': {
            0: 'Disabled',
            1: 'Enabled'
        },
        'label': 'Battery First Period 1 Enable',
        'desc': 'Enable AC charge time period 1'
    },
    'time_period_2_start': {
        'register': 1103,
        'scale': 1,
        'valid_range': (0, 5947),
        'unit': '',
        'label': 'Battery First Period 2 Start',
        'desc': 'AC charge period 2 start time (hex-packed: hours*256+minutes)'
    },
    'time_period_2_end': {
        'register': 1104,
        'scale': 1,
        'valid_range': (0, 5947),
        'unit': '',
        'label': 'Battery First Period 2 End',
        'desc': 'AC charge period 2 end time (hex-packed: hours*256+minutes)'
    },
    'time_period_2_enable': {
        'register': 1105,
        'skip_unchanged': True,
        'scale': 1,
        'valid_range': (0, 1),
        'options': {
            0: 'Disabled',
            1: 'Enabled'
        },
        'label': 'Battery First Period 2 Enable',
        'desc': 'Enable AC charge time period 2'
    },
    'time_period_3_start': {
        'register': 1106,
        'scale': 1,
        'valid_range': (0, 5947),
        'unit': '',
        'label': 'Battery First Period 3 Start',
        'desc': 'AC charge period 3 start time (hex-packed: hours*256+minutes)'
    },
    'time_period_3_end': {
        'register': 1107,
        'scale': 1,
        'valid_range': (0, 5947),
        'unit': '',
        'label': 'Battery First Period 3 End',
        'desc': 'AC charge period 3 end time (hex-packed: hours*256+minutes)'
    },
    'time_period_3_enable': {
        'register': 1108,
        'skip_unchanged': True,
        'scale': 1,
        'valid_range': (0, 1),
        'options': {
            0: 'Disabled',
            1: 'Enabled'
        },
        'label': 'Battery First Period 3 Enable', 'desc': 'Enable time period 3'
    },

    # SPH GEN3 Battery First extended time slots 4-6 (registers 1018-1026; one later than
    # Protocol V1.39 prints - set and read back on an SPH3600, #484)
    'batt_first_time_period_4_start': {'register': 1018, 'scale': 1, 'valid_range': (0, 5947), 'unit': '', 'desc': 'Battery First period 4 start (hex-packed: hours*256+minutes)'},
    'batt_first_time_period_4_end':   {'register': 1019, 'scale': 1, 'valid_range': (0, 5947), 'unit': '', 'desc': 'Battery First period 4 end (hex-packed: hours*256+minutes)'},
    'batt_first_time_period_4_enable': {'register': 1020, 'scale': 1, 'valid_range': (0, 1), 'options': {0: 'Disabled', 1: 'Enabled'}, 'skip_unchanged': True, 'desc': 'Enable Battery First period 4'},
    'batt_first_time_period_5_start': {'register': 1021, 'scale': 1, 'valid_range': (0, 5947), 'unit': '', 'desc': 'Battery First period 5 start (hex-packed: hours*256+minutes)'},
    'batt_first_time_period_5_end':   {'register': 1022, 'scale': 1, 'valid_range': (0, 5947), 'unit': '', 'desc': 'Battery First period 5 end (hex-packed: hours*256+minutes)'},
    'batt_first_time_period_5_enable': {'register': 1023, 'scale': 1, 'valid_range': (0, 1), 'options': {0: 'Disabled', 1: 'Enabled'}, 'skip_unchanged': True, 'desc': 'Enable Battery First period 5'},
    'batt_first_time_period_6_start': {'register': 1024, 'scale': 1, 'valid_range': (0, 5947), 'unit': '', 'desc': 'Battery First period 6 start (hex-packed: hours*256+minutes)'},
    'batt_first_time_period_6_end':   {'register': 1025, 'scale': 1, 'valid_range': (0, 5947), 'unit': '', 'desc': 'Battery First period 6 end (hex-packed: hours*256+minutes)'},
    'batt_first_time_period_6_enable': {'register': 1026, 'scale': 1, 'valid_range': (0, 1), 'options': {0: 'Disabled', 1: 'Enabled'}, 'skip_unchanged': True, 'desc': 'Enable Battery First period 6'},

    # SPH GEN3 Grid First extended time slots 4-6 (registers 1027-1035, #484)
    'grid_first_time_period_4_start': {'register': 1027, 'scale': 1, 'valid_range': (0, 5947), 'unit': '', 'desc': 'Grid First period 4 start (hex-packed: hours*256+minutes)'},
    'grid_first_time_period_4_end':   {'register': 1028, 'scale': 1, 'valid_range': (0, 5947), 'unit': '', 'desc': 'Grid First period 4 end (hex-packed: hours*256+minutes)'},
    'grid_first_time_period_4_enable': {'register': 1029, 'scale': 1, 'valid_range': (0, 1), 'options': {0: 'Disabled', 1: 'Enabled'}, 'skip_unchanged': True, 'desc': 'Enable Grid First period 4'},
    'grid_first_time_period_5_start': {'register': 1030, 'scale': 1, 'valid_range': (0, 5947), 'unit': '', 'desc': 'Grid First period 5 start (hex-packed: hours*256+minutes)'},
    'grid_first_time_period_5_end':   {'register': 1031, 'scale': 1, 'valid_range': (0, 5947), 'unit': '', 'desc': 'Grid First period 5 end (hex-packed: hours*256+minutes)'},
    'grid_first_time_period_5_enable': {'register': 1032, 'scale': 1, 'valid_range': (0, 1), 'options': {0: 'Disabled', 1: 'Enabled'}, 'skip_unchanged': True, 'desc': 'Enable Grid First period 5'},
    'grid_first_time_period_6_start': {'register': 1033, 'scale': 1, 'valid_range': (0, 5947), 'unit': '', 'desc': 'Grid First period 6 start (hex-packed: hours*256+minutes)'},
    'grid_first_time_period_6_end':   {'register': 1034, 'scale': 1, 'valid_range': (0, 5947), 'unit': '', 'desc': 'Grid First period 6 end (hex-packed: hours*256+minutes)'},
    'grid_first_time_period_6_enable': {'register': 1035, 'scale': 1, 'valid_range': (0, 1), 'options': {0: 'Disabled', 1: 'Enabled'}, 'skip_unchanged': True, 'desc': 'Enable Grid First period 6'},

    # SPH GEN3 Grid First extended time slots 7-9 (registers 1080-1088)
    'grid_first_time_period_7_start': {'register': 1080, 'scale': 1, 'valid_range': (0, 5947), 'unit': '', 'label': 'Grid First Period 1 Start', 'desc': 'Grid First period 1 start (hex-packed: hours*256+minutes)'},
    'grid_first_time_period_7_end':   {'register': 1081, 'scale': 1, 'valid_range': (0, 5947), 'unit': '', 'label': 'Grid First Period 1 End', 'desc': 'Grid First period 1 end (hex-packed: hours*256+minutes)'},
    'grid_first_time_period_7_enable': {'register': 1082, 'scale': 1, 'valid_range': (0, 1), 'options': {0: 'Disabled', 1: 'Enabled'}, 'skip_unchanged': True, 'label': 'Grid First Period 1 Enable', 'desc': 'Enable Grid First period 7'},
    'grid_first_time_period_8_start': {'register': 1083, 'scale': 1, 'valid_range': (0, 5947), 'unit': '', 'label': 'Grid First Period 2 Start', 'desc': 'Grid First period 2 start (hex-packed: hours*256+minutes)'},
    'grid_first_time_period_8_end':   {'register': 1084, 'scale': 1, 'valid_range': (0, 5947), 'unit': '', 'label': 'Grid First Period 2 End', 'desc': 'Grid First period 2 end (hex-packed: hours*256+minutes)'},
    'grid_first_time_period_8_enable': {'register': 1085, 'scale': 1, 'valid_range': (0, 1), 'options': {0: 'Disabled', 1: 'Enabled'}, 'skip_unchanged': True, 'label': 'Grid First Period 2 Enable', 'desc': 'Enable Grid First period 8'},
    'grid_first_time_period_9_start': {'register': 1086, 'scale': 1, 'valid_range': (0, 5947), 'unit': '', 'label': 'Grid First Period 3 Start', 'desc': 'Grid First period 3 start (hex-packed: hours*256+minutes)'},
    'grid_first_time_period_9_end':   {'register': 1087, 'scale': 1, 'valid_range': (0, 5947), 'unit': '', 'label': 'Grid First Period 3 End', 'desc': 'Grid First period 3 end (hex-packed: hours*256+minutes)'},
    'grid_first_time_period_9_enable': {'register': 1088, 'scale': 1, 'valid_range': (0, 1), 'options': {0: 'Disabled', 1: 'Enabled'}, 'skip_unchanged': True, 'label': 'Grid First Period 3 Enable', 'desc': 'Enable Grid First period 9'},

    # MIN TL-X / TL-XH / MIC: fallback output power cap when export limitation control fails
    'export_limit_failed_power_rate': {
        'register': 3000,
        'scale': 0.1,
        'valid_range': (0, 1000),
        'unit': '%',
        'desc': 'Fallback output power rate applied when export limitation control fails (0–100%)'
    },

    # SPH / MIN TL-X / TL-XH: dry contact relay controls (V1.39 §3016-3019)
    'dry_contact_enable': {
        'register': 3016,
        'scale': 1,
        'options': {0: 'Disabled', 1: 'Enabled'},
        'desc': 'Dry contact function enable'
    },
    'dry_contact_on_rate': {
        'register': 3017,
        'scale': 0.1,
        'valid_range': (0, 1000),
        'unit': '%',
        'desc': 'Power rate to close relay (0.0–100.0%)'
    },
    'dry_contact_off_rate': {
        'register': 3019,
        'scale': 0.1,
        'valid_range': (0, 1000),
        'unit': '%',
        'desc': 'Power rate to open relay (0.0–100.0%)'
    },

    # MOD/MIN TL-XH power rate limits for priority modes
    # Scan #228 confirmed: 3036=100 (GridFirstDischargePowerRate), 3047=80 (BatFirstPowerRate)
    #
    # Floor 0, not the 1 that Protocol V1.39 prints for 3036 ("1-255"): the Growatt app sets
    # 0 here, and an owner with a second battery uses it to stop this one discharging while
    # the other charges (#487). The SPH equivalent, 1070, is documented 0-100. If a firmware
    # refuses 0, the verified write reports that the value did not take.
    'grid_first_discharge_power_rate': {
        'register': 3036,
        'scale': 1,
        'valid_range': (0, 100),
        'unit': '%',
        'desc': 'Discharge power rate when Grid First mode (0-100%)'
    },
    'tl_xh_priority_mode': {
        'register': 3018,
        'scale': 1,
        'options': {
            0: 'Load First',
            2: 'Battery First',
            3: 'Grid First',
        },
        'desc': 'Priority mode — hardware-confirmed on MIN TL-XH (Issue #311)'
    },
    # SPA holding 1044 (#510). V1.39 lists it as R; on a SPA3000TL-BL it read back 0 / 1 / 0
    # as Load First / Battery First / Load First were set in Shine. On 2026-11-28 the same
    # unit accepted FC06 writes of 1 and 0, each read back independently. An earlier write of
    # 1 did not persist (cause unknown), and the inverter's behaviour under a written mode has
    # not been observed, so the select stays disabled by default. Offered on SPA only - every
    # other profile keeps 1044 read-only. Battery First and Grid First only act inside an
    # enabled time window of that mode.
    #
    # Read before write: an unchanged value is not sent, since 1044 is a stored setting and
    # Growatt support's guidance is 5-10 writes a day (#504).
    'priority_mode': {
        'register': 1044,
        'scale': 1,
        'options': {
            0: 'Load First',
            1: 'Battery First',
            2: 'Grid First',
        },
        'only_profiles': ['SPA_3000_6000_TL_BL'],
        'skip_unchanged': True,
        'desc': 'Priority mode (holding 1044) - write read back and Battery First charging '
                'observed on SPA (#510)',
    },
    'off_grid_discharge_stopped_soc': {
        'register': 3037,
        'scale': 1,
        'valid_range': (1, 100),
        'unit': '%',
        'label': 'Off-grid Battery Discharge Stop SOC',
        'desc': 'SOC to stop discharging in off-grid operation (portal setting; MIN TL-XH)'
    },
    'batt_first_charge_power_rate': {
        'register': 3047,
        'scale': 1,
        'valid_range': (1, 100),
        'unit': '%',
        'desc': 'Charge power rate when Battery First mode (1-100%)'
    },
    # Same story as 3067 below, reported by the same user (#362) after the discharge
    # finding made them check the symmetry: measured on DN1.0 with all nine TOU periods
    # disabled and every priority on Load Priority, charging stopped at exactly this
    # value with 10.8 kW of PV available and battery capacity spare. Raising it resumed
    # charging within two minutes.
    #
    # This one fails more quietly than the discharge threshold. A discharge floor that
    # fires unexpectedly looks like the battery refusing to supply the house. A charge
    # ceiling that fires just sends surplus to the grid — every number stays plausible
    # and nothing looks wrong unless you ask why SOC stopped climbing on a sunny day.
    'batt_first_charge_stopped_soc': {
        'register': 3048,
        'scale': 1,
        'valid_range': (0, 100),
        'unit': '%',
        'desc': 'SOC to stop charging. Applies to Load/self-consumption operation as well '
                'as Battery First mode (#362) (V1.39)'
    },
    # Named after the Growatt documentation, but the name understates it: #362 showed
    # by direct before/after measurement that this also governs on-grid discharge in
    # self-consumption operation, with all TOU periods disabled and every priority set
    # to Load Priority. Treat it as the discharge floor generally.
    'grid_first_discharge_stopped_soc': {
        'register': 3067,
        'scale': 1,
        'valid_range': (1, 100),
        'unit': '%',
        'desc': 'SOC to stop discharging. Applies to Load/self-consumption operation as well '
                'as Grid First mode (#362). Note your firmware may enforce a higher minimum '
                'than 1% and silently ignore lower values (V1.39: US model / firmware ZACA-08+)'
    },
    'vpp_offgrid_discharge_soc': {
        'register': 30475,
        # '(VPP)' sets it apart from 3037, the portal's off-grid stop SOC on the same
        # profile. Whether the two are one setting or two is not yet measured (#489).
        'label': 'Off-Grid Discharge Stop SOC (VPP)',
        'scale': 1,
        'valid_range': (10, 100),
        'unit': '%',
        'only_profiles': ['MIN_TL_XH_3000_10000_V201'],
        'desc': 'SOC at which off-grid battery discharge stops. Defined by VPP V2.01 '
                'and read/write confirmed on MIN TL-XH after a Growatt firmware update (#400).'
    },
    'vpp_charge_stop_soc': {
        'register': 30404,
        'label': 'Charge Stop SOC',
        'scale': 1,
        'valid_range': (10, 100),
        'unit': '%',
        'only_profiles': ['MIN_TL_XH2_3000_10000_V201'],
        'desc': 'SOC at which battery charging stops. Defined by VPP V2.01 and read/write '
                'validated on MIN TL-XH2 (#461).'
    },
    'vpp_ongrid_discharge_soc': {
        'register': 30405,
        'label': 'On-Grid Discharge Stop SOC',
        'scale': 1,
        'valid_range': (10, 100),
        'unit': '%',
        'only_profiles': ['MIN_TL_XH2_3000_10000_V201'],
        'desc': 'SOC at which on-grid battery discharge stops. Defined by VPP V2.01 and '
                'read/write validated on MIN TL-XH2 (#461).'
    },
    # Grid-charge stop SOC, MOD TL3-XH (#372). Separate from 3048 above: that one is the
    # general charge stop, this one caps charging from the grid specifically. On the
    # reporting system it sat at 55 while the general stop was 100 and silently limited
    # grid charging for two days.
    #
    # Writable because Modbus is the only route to it — it appears in neither the
    # ShinePhone app, the portal settings page, "Advanced Setting", nor tlx_enabled_settings.
    # Confirmed in reverse: written over Modbus, then observed arriving in the Growatt
    # cloud about 12 minutes later.
    #
    # Only offered where the profile maps 3312, currently MOD-XH and MIN TL-XH. The
    # register appears in no public protocol document.
    'grid_charge_stopped_soc': {
        'register': 3312,
        'scale': 1,
        'valid_range': (0, 100),
        'unit': '%',
        'desc': 'SOC to stop charging from the grid (ub_ac_charging_stop_soc). Separate from '
                'Charge Stopped SOC (3048), which applies to charging from any source (#372)'
    },
    # Grid-charge power ceiling. The portal write was captured on MIN TL-XH as raw 13 for
    # 1.3 kW, and HA writes of 0.1 / 0.3 / 0 kW changed the grid charge power (#496). The
    # same register is read-only on the MOD profile, so the control is offered only by
    # profiles that explicitly mark it writable.
    #
    # Capped at raw 100 (10 kW), the largest MIN TL-XH rating. The firmware's own maximum
    # is not documented; raw 0-1000 would offer 100 kW on a 6 kW inverter.
    'ac_charge_max_power': {
        'register': 3311,
        'scale': 0.1,
        # _read_peak_shaving() stores this field in kW already; keep the raw-register
        # scale above for writes and range calculation, but do not apply it on read.
        'read_scale': 1,
        'valid_range': (0, 100),
        'unit': 'kW',
        'label': 'Max Charge Power From Grid',
        'desc': 'Maximum charging power from the grid (portal setting; MIN TL-XH)',
    },

    # Grid-charge permission. On MOD GEN4 it is also the prerequisite gate that must be
    # Enabled for TOU writes to persist; on MIN TL-XH it matches ShinePhone's Allow Grid
    # Charge setting, confirmed by consecutive Disabled=0 and Enabled=1 reads (#400).
    'allow_grid_charge': {
        'register': 3049,
        'scale': 1,
        'valid_range': (0, 1),
        'options': {
            0: 'Disabled',
            1: 'Enabled'
        },
        'desc': 'Allow charging from the grid; also required for TOU persistence on MOD GEN4',
    },
}

# Sensor offline behavior mapping
SENSOR_OFFLINE_BEHAVIOR = {
    'power': None,              # Power sensors go unavailable — inverter may be unreachable even when TCP adapter is connected (Issue #259)
    'daily_total': None,        # Unavailable when offline — avoids retaining 0.0 initial state; HA resets total_increasing baseline after unavailable
    'lifetime_total': None,     # Unavailable when offline — same reasoning; avoids total_increasing warnings from 32-bit register jitter
    'diagnostic': None,         # Diagnostic sensors go unavailable
    'status': 'offline',        # Status shows "offline"
}


def get_sensor_type(sensor_key: str) -> str:
    """Get the sensor type for a given sensor key."""
    for sensor_type, sensors in SENSOR_TYPES.items():
        if sensor_key in sensors:
            return sensor_type
    return 'diagnostic'  # Default to diagnostic if not found


# GrowattData attrs for lifetime totals — must never drop to 0 during runtime
# These are field names on the GrowattData dataclass, not sensor keys.
LIFETIME_TOTAL_ATTRS = [
    'energy_total', 'energy_to_grid_total', 'load_energy_total',
    'energy_to_user_total',
    'charge_energy_total', 'discharge_energy_total',
    'op_discharge_energy_total',
    'ac_charge_energy_total', 'ac_discharge_energy_total',
    'generator_discharge_total',
    'extra_energy_total', 'pv_energy_total',
]

# GrowattData attrs for daily totals — retain within day, clear at midnight
DAILY_TOTAL_ATTRS = [
    'energy_today', 'pv1_energy_today', 'pv2_energy_today', 'pv3_energy_today',
    'energy_to_grid_today', 'load_energy_today',
    'energy_to_user_today',
    'charge_energy_today', 'discharge_energy_today',
    'ac_charge_energy_today', 'ac_discharge_energy_today',
    'op_discharge_energy_today',
    'generator_discharge_today',
    'extra_energy_today',
]


# Optional VPP holding blocks (30100, 30200-30201, 30407-30410) are read best-effort: a
# Modbus error, or the backoff window that follows repeated errors, makes a whole block
# miss a poll. GrowattData is rebuilt per poll, so a missed block leaves the dataclass
# defaults, which look exactly like a real "Disabled"/0 reading. Control entities backed
# by one of these blocks must therefore report unavailable when its flag is False rather
# than publishing the default - the control-side counterpart of withholding a sensor
# reading that was not read.
#
# control name -> GrowattData flag that is set only when the block actually responded
def vpp_mode_from_registers(data) -> "str | None":
    """'Charge' or 'Discharge' when the polled VPP registers show remote control running.

    Mode (VPP) used to show only the last mode chosen through it, held in memory and
    defaulting to "Hold". A reload or restart therefore reset it to Hold mid-session while
    the inverter went on charging or discharging at 9 kW, and an automation that asked the
    entity "is a charge running?" was told no (#481). With control authority (30100) and
    remote control (30407) both on, the sign of 30409 is the mode - V2.05 appendix 3.3.3.
    None means the registers do not say, and the caller falls back to the last command.
    """
    if data is None:
        return None
    if not (getattr(data, 'vpp_control_authority_available', False)
            and getattr(data, 'vpp_remote_power_available', False)):
        return None
    if getattr(data, 'control_authority', 0) != 1 or getattr(data, 'remote_power_control_enable', 0) != 1:
        return None
    setpoint = getattr(data, 'remote_charge_and_discharge_power', 0) or 0
    if setpoint > 0:
        return 'Charge'
    if setpoint < 0:
        return 'Discharge'
    return None


# States of the VPP Control State sensor, in the order they are documented.
VPP_CONTROL_STATES = [
    'charge',
    'discharge',
    'armed_idle',
    'authority_only',
    'remote_without_authority',
    'released',
]


def vpp_control_state_from_registers(data) -> "str | None":
    """What the polled VPP registers say about remote control, as one state (#481).

    Mode (VPP) is a command surface and can only show modes that can be chosen, so with no
    session running it has nothing true to show and reads `unknown`. This is the readout
    to watch instead, and it never guesses: every state is a combination of registers
    already read each poll - 30100 (control authority), 30407 (remote power control) and
    the sign of 30409 (setpoint). Nothing extra is polled.

    - charge / discharge: authority and remote control on, setpoint positive / negative.
    - armed_idle: both on with a setpoint of 0. Armed but not commanding anything, which
      is what a half-applied arming sequence leaves behind.
    - authority_only: authority on, remote control off. The schedule branch (30411+),
      which is how Hold runs, or VPP standby. The schedule is not polled, so this state
      does not say which.
    - remote_without_authority: remote control on, authority off. The transient inside
      the WIT stop sequence, and the combination that put a MID into a wrong mode when
      left standing (#480).
    - released: both off. Not under remote control.

    None (unavailable) when either block missed this poll, or a register holds a value
    other than 0 or 1.
    """
    if data is None:
        return None
    if not (getattr(data, 'vpp_control_authority_available', False)
            and getattr(data, 'vpp_remote_power_available', False)):
        return None
    authority = getattr(data, 'control_authority', None)
    remote = getattr(data, 'remote_power_control_enable', None)
    if authority not in (0, 1) or remote not in (0, 1):
        return None
    if authority == 1 and remote == 1:
        setpoint = getattr(data, 'remote_charge_and_discharge_power', 0) or 0
        if setpoint > 0:
            return 'charge'
        if setpoint < 0:
            return 'discharge'
        return 'armed_idle'
    if authority == 1:
        return 'authority_only'
    if remote == 1:
        return 'remote_without_authority'
    return 'released'


VPP_CONTROL_AVAILABILITY_FLAG = {
    'control_authority': 'vpp_control_authority_available',               # 30100
    'vpp_export_limit_enable': 'vpp_export_limit_available',              # 30200
    'vpp_export_limit_power_rate': 'vpp_export_limit_available',          # 30201
    'static_active_power_limit': 'vpp_static_power_limit_available',      # 30154
    'remote_power_control_enable': 'vpp_remote_power_available',          # 30407
    'remote_power_control_charging_time': 'vpp_remote_power_available',   # 30408
    'remote_charge_and_discharge_power': 'vpp_remote_power_available',    # 30409
    # 30410 is read by the same read_holding_registers(30407, 4) call and covered by the
    # same flag, so leaving it out ungated it on both platforms: on the very failure this
    # was written for - a WIT that lost 30407-30410 for 30 hours - three controls would
    # have correctly reported unavailable while this one carried on publishing its
    # dataclass default of 0, displayed as "Disabled". Of the four it is the worst one to
    # fabricate: it reads as "grid charging is off" when nobody said so.
    'vpp_ac_charge_enable': 'vpp_remote_power_available',                 # 30410
}


# ============================================================================
# DEVICE STRUCTURE - Multi-Device Organization
# ============================================================================

# Device Types
DEVICE_TYPE_INVERTER = "inverter"
DEVICE_TYPE_SOLAR = "solar"
DEVICE_TYPE_GRID = "grid"
DEVICE_TYPE_LOAD = "load"
DEVICE_TYPE_BATTERY = "battery"
DEVICE_TYPE_BACKUPBOX = "backup_box"
DEVICE_TYPE_EPS = "eps"

# Sensor to Device Mapping
# Each sensor is assigned to a logical device for better organization
SENSOR_DEVICE_MAP = {
    # Inverter device - system health and status
    DEVICE_TYPE_INVERTER: {
        'status', 'last_update', 'fault_code', 'warning_code', 'derating_mode',
        'real_output_power_percent',  # WIT input 101 (#522)
        # Storage-range system fault words, input 1001-1008 (SPH-TL3, #518)
        'storage_fault_word_0', 'storage_fault_word_1', 'storage_fault_word_2',
        'storage_fault_word_3', 'storage_fault_word_4', 'storage_fault_word_5',
        'storage_fault_word_6', 'storage_fault_word_7',
        # Inverter RTC. Not register-driven like the rest - see sensor.py - but it still
        # needs a device assignment, and it belongs with the sync button on the inverter.
        'inverter_clock',
        # VPP Control State, derived from 30100/30407/30409 - see sensor.py (#481).
        'vpp_control_state',
        'inverter_temp', 'ipm_temp', 'boost_temp', 'dcdc_temp', 'dcdc_temp_b',
        'battery_derating_mode',  # Battery-related status on inverter
        # SPF Off-Grid fan speeds
        'inverter_fan_speed',
        # Dry contact relay state (read-only, SPH/MIN TL-X/TL-XH)
        'dry_contact_state',
        # WIT debug/safety registers (read-only, disabled by default)
        'ntognd_detect', 'nonstd_vac_enable', 'enable_spec_set', 'fast_mppt_enable',
        # WIT GEN port configuration (holding 781/898, read-only, #503)
        'ac_couple_enable', 'gen_port_device_type',
        # Insulation/leakage diagnostics (ISO/DCI/GFCI — reg 3087-3091, disabled by default)
        'pv_iso', 'dci_r', 'dci_s', 'dci_t', 'gfci',
    },

    # Solar device - PV production and AC output
    DEVICE_TYPE_SOLAR: {
        # SPA CT2: output of a second, AC-coupled inverter (#510)
        'extra_inverter_power',
        # PV inputs
        'pv1_voltage', 'pv1_current', 'pv1_power',
        'pv2_voltage', 'pv2_current', 'pv2_power',
        'pv3_voltage', 'pv3_current', 'pv3_power',
        'pv4_voltage', 'pv4_current', 'pv4_power',
        'pv4_energy_today', 'pv4_energy_total',
        'pv_total_power',
        # AC output (single phase) - current and power
        'ac_current', 'ac_power', 'ac_apparent_power', 'ac_frequency',
        'inverter_current',  # SPF: separate inverter current measurement
        # AC output (three phase)
        'ac_voltage_r', 'ac_voltage_s', 'ac_voltage_t',
        'ac_voltage_rs', 'ac_voltage_st', 'ac_voltage_tr',
        'ac_current_r', 'ac_current_s', 'ac_current_t',
        'ac_power_r', 'ac_power_s', 'ac_power_t',
        'system_output_power',
        # Solar production energy (total and per-string daily)
        'energy_today', 'energy_total', 'pv_energy_total',
        'pv1_energy_today', 'pv2_energy_today', 'pv3_energy_today',
        'pv1_energy_total', 'pv2_energy_total', 'pv3_energy_total',
        # WIT: Extra/parallel inverter energy production
        'extra_energy_today', 'extra_energy_total',
        # Self-consumption percentage (related to solar utilization)
        'self_consumption_percentage',
        # SPF Off-Grid MPPT fan and buck temperatures
        'mppt_fan_speed', 'buck1_temp', 'buck2_temp',
    },

    # Grid device - grid connection and import/export
    DEVICE_TYPE_GRID: {
        'grid_power', 'grid_export_power', 'grid_import_power',
        'grid_connection_status',
        'grid_energy_today', 'grid_energy_total',
        'grid_import_energy_today', 'grid_import_energy_total',
        'energy_to_grid_today', 'energy_to_grid_total',
        'power_to_grid',
        # SPH-HU split-phase CT legs
        'ct_grid_import_l1', 'ct_grid_import_l2',
        'ct_grid_export_l1', 'ct_grid_export_l2',
        # SPF Off-Grid: AC input from grid/generator
        'grid_voltage', 'grid_frequency', 'ac_input_power',
        # SPF Off-Grid: Generator sensors
        'generator_power', 'generator_voltage',
        'generator_discharge_today', 'generator_discharge_total',
        # WIT: Extra/parallel inverter power to grid
        'extra_power_to_grid',
        # MOD TL3-XH demand management (#372) — limits on the grid connection point
        'demand_import_limit', 'demand_export_limit',
        # MOD TL3-XH VPP remote power control state (#373) — grid-facing control
        'control_authority', 'remote_power_control_enable',
        'remote_charge_and_discharge_power', 'vpp_last_setpoint',
    },

    # Load device - consumption
    DEVICE_TYPE_LOAD: {
        'house_consumption', 'power_to_load', 'power_to_user',
        'inverter_to_load_l1', 'inverter_to_load_l2',
        'load_energy_today', 'load_energy_total',
        'energy_to_user_today', 'energy_to_user_total',
        'self_consumption',
        # SPF Off-Grid: AC output to loads and DC bus voltage
        'ac_voltage', 'output_dc_voltage', 'load_percentage',
    },

    # Battery device - storage
    DEVICE_TYPE_BATTERY: {
        'battery_voltage', 'battery_current', 'battery_soc',
        'battery_temp', 'battery_power',
        'battery_charge_power', 'battery_discharge_power',
        'battery_charge_today', 'battery_discharge_today',
        'battery_charge_total', 'battery_discharge_total',
        'priority_mode',  # Battery priority mode
        # MOD TL3-XH peak shaving (#372) — battery-side reserve and grid-charge ceiling
        'peak_shaving_reserve_soc', 'ac_charge_max_power',
        # WIT: Battery SOH and BMS voltage
        'battery_soh', 'battery_voltage_bms',
        # Battery working status (VPP 31001) and pack description (31225-31228), #460
        'battery_working_status',
        'battery_cluster_sum', 'battery_module_number',
        'battery_module_rated_voltage', 'battery_module_rated_capacity',
        # Maximum allowable charge / discharge power (VPP 31210-31213), #507
        'battery_max_charge_power', 'battery_max_discharge_power',
        # BMS cell temperatures, MOD TL3-XH/HU input 3191-3192 (#517)
        'bms_cell_temp_avg', 'bms_cell_temp_max', 'bms_cell_temp_min',
        # Full-charge capacity per cluster (VPP 31219 / 31319), #482
        'battery2_full_charge_capacity',
        # SPF Off-Grid AC charge/discharge energy
        'ac_charge_energy_today', 'ac_charge_energy_total',
        'ac_discharge_energy_today', 'ac_discharge_energy_total',
        # SPF Off-Grid operational discharge energy
        'op_discharge_energy_today', 'op_discharge_energy_total',
        # BMS sensors (SPH HU and other models with battery management)
        'bms_status', 'bms_error', 'bms_warn_info', 'bms_max_current',
        'bms_cycle_count', 'bms_soh', 'bms_constant_volt',
        'bms_max_cell_volt', 'bms_min_cell_volt',
        'bms_module_num', 'bms_battery_count',
        'bms_max_soc', 'bms_min_soc',
        'bms_gauge_rm', 'bms_gauge_fcc', 'bms_fw_version', 'bms_delta_volt',
        # Battery 1's own energy counters, multi-pack MOD/MID (#451)
        'battery1_charge_energy_today', 'battery1_charge_energy_total',
        'battery1_discharge_energy_today', 'battery1_discharge_energy_total',
        # Multi-battery channels (VPP V2.01/V2.03, 31300/31400/31500)
        *(f"battery{n}_{f}" for n in (2, 3, 4) for f in (
            'voltage', 'current', 'power', 'soc', 'soh', 'temp',
            'charge_energy_today', 'charge_energy_total',
            'discharge_energy_today', 'discharge_energy_total',
        )),
    },

    # Backup Box device — Growatt SYN backup box (TL-X/TL-XH only, regs 3281-3342)
    DEVICE_TYPE_BACKUPBOX: {
        'box_connect_flag',
        'box_bypass_status',
        'box_work_mode',
        'box_error_code',
        'box_warning_code',
        'box_temperature',
        'box_grid_voltage',
        'box_grid_power',
        'box_load_power',
        'box_relay_status',
    },

    # EPS device - EPS / UPS (backup) output of SPH-TL3, input regs 1067-1079
    DEVICE_TYPE_EPS: {
        'eps_active',
        'eps_frequency',
        'eps_voltage_r',
        'eps_voltage_s',
        'eps_voltage_t',
        'eps_current_r',
        'eps_current_s',
        'eps_current_t',
        'eps_power_r',
        'eps_power_s',
        'eps_power_t',
        'eps_power',
    },
}


def get_device_type_for_sensor(sensor_key: str) -> str:
    """Get the device type that a sensor belongs to.

    Args:
        sensor_key: The sensor key (e.g., 'pv1_power', 'battery_soc')

    Returns:
        Device type string (e.g., DEVICE_TYPE_SOLAR, DEVICE_TYPE_BATTERY)
    """
    for device_type, sensors in SENSOR_DEVICE_MAP.items():
        if sensor_key in sensors:
            return device_type
    # Default to inverter for unknown sensors
    return DEVICE_TYPE_INVERTER


# ============================================================================
# CONTROL ENTITY DEVICE MAPPING
# ============================================================================

def control_config_for_profile(control_config: dict, register_map_name) -> dict:
    """The control's config as it applies to one register map.

    A WRITABLE_REGISTERS entry is shared by every map that has the register, so a limit
    written for one family reaches every other map that inherits the address. An entry
    can carry `valid_range_by_profile` to give a named map its own range (#516). The
    shared entry is never modified; a copy is returned when an override applies.
    """
    override = control_config.get('valid_range_by_profile', {}).get(register_map_name)
    if override is None:
        return control_config
    return {**control_config, 'valid_range': override}


def control_is_blocked(control_config: dict, data) -> bool:
    """Is this control's register currently unsettable because of another register?

    Some settings are conditional on live device state rather than on the profile. The SPF
    max charge current cannot be set while battery type is Lithium — the BMS takes over
    charge control — and that hardware discards a rejected save silently rather than
    refusing it, so a control that was offered anyway would look like it worked (#376).

    Declared as `'unavailable_when': ('field', value)` rather than as a callable. A lambda
    would be harder to test and easy to leave decorative, which is a mistake this project
    has shipped before: 31 `condition` lambdas in sensor.py are no-ops because they gate on
    dataclass fields that always exist.

    Returns False when there is no condition, or when there is no data yet — an entity that
    vanished during startup would be worse than one that briefly accepts a write.
    """
    if data is None:
        return False

    condition = control_config.get('unavailable_when')
    if condition:
        field, blocking_value = condition
        return getattr(data, field, None) == blocking_value

    # The complement: settable only while another register holds one of a set of values.
    # SPF bulk and float charging voltage are settable only on a self-defined battery type
    # (#384), which is the inverse of max_charge_current being blocked only on Lithium.
    allowed = control_config.get('available_when')
    if allowed:
        field, permitted = allowed
        return getattr(data, field, None) not in permitted

    return False


def get_device_type_for_control(control_name: str) -> str:
    """Get the device type that a control entity belongs to.

    Args:
        control_name: The control register name (e.g., 'battery_charge_stop_soc', 'vpp_enable')

    Returns:
        Device type string (e.g., DEVICE_TYPE_BATTERY, DEVICE_TYPE_GRID)
    """
    # Battery controls → Battery device
    if any(keyword in control_name for keyword in [
        'battery', 'bms', 'soc', 'charge_power', 'discharge_power',
        'ac_charge_power_rate', 'eod_voltage',
        # SPF off-grid battery controls
        'charge_config', 'charge_current', 'bat_low', 'ac_to_bat',
        # SPF bulk / float charging voltage (LCD Programs 19/20). Were on the Inverter
        # device, so an owner looking beside Max Charge Current never found them (#468).
        'charge_voltage',
        # SPH hybrid battery controls
        'priority_mode', 'time_period', 'ac_charge_enable',
        # MOD GEN4 battery charging gate
        'allow_grid_charge',
        # SPH GEN3 extended time slots (batt_first_* already caught by 'battery' but explicit here)
        'batt_first', 'grid_first',
    ]):
        return DEVICE_TYPE_BATTERY

    # Grid controls → Grid device
    if any(keyword in control_name for keyword in [
        'grid', 'ongrid', 'offgrid', 'vpp', 'export', 'import',
        'phase_mode', 'phase_sequence', 'antibackflow',
        # SPF off-grid AC input controls
        'ac_input_mode',
        # WIT VPP remote control
        'control_authority', 'remote_power_control', 'remote_charge_and_discharge'
    ]):
        return DEVICE_TYPE_GRID

    # Load/demand controls → Load device
    if any(keyword in control_name for keyword in [
        'demand', 'load_pv'
    ]):
        return DEVICE_TYPE_LOAD

    # PV/solar controls → Solar device
    if any(keyword in control_name for keyword in [
        'pv_', 'optimizer', 'pid'
    ]):
        return DEVICE_TYPE_SOLAR

    return DEVICE_TYPE_INVERTER


# MOD TL3-XH TOU period register definitions (FC04 holding registers 3038-3059)
# Slots 1-4: 3038-3045; gap at 3046-3049 (EMS/grid-charge); slots 5-9: 3050-3059
# Used by time.py (time pickers) and select.py (priority/enable selects)
MOD_TOU_PERIODS = [
    {"period": 1, "start_reg": 3038, "end_reg": 3039, "start_field": "mod_tou_1_start", "end_field": "mod_tou_1_end"},
    {"period": 2, "start_reg": 3040, "end_reg": 3041, "start_field": "mod_tou_2_start", "end_field": "mod_tou_2_end"},
    {"period": 3, "start_reg": 3042, "end_reg": 3043, "start_field": "mod_tou_3_start", "end_field": "mod_tou_3_end"},
    {"period": 4, "start_reg": 3044, "end_reg": 3045, "start_field": "mod_tou_4_start", "end_field": "mod_tou_4_end"},
    {"period": 5, "start_reg": 3050, "end_reg": 3051, "start_field": "mod_tou_5_start", "end_field": "mod_tou_5_end"},
    {"period": 6, "start_reg": 3052, "end_reg": 3053, "start_field": "mod_tou_6_start", "end_field": "mod_tou_6_end"},
    {"period": 7, "start_reg": 3054, "end_reg": 3055, "start_field": "mod_tou_7_start", "end_field": "mod_tou_7_end"},
    {"period": 8, "start_reg": 3056, "end_reg": 3057, "start_field": "mod_tou_8_start", "end_field": "mod_tou_8_end"},
    {"period": 9, "start_reg": 3058, "end_reg": 3059, "start_field": "mod_tou_9_start", "end_field": "mod_tou_9_end"},
]


# ============================================================================
# ENTITY CATEGORIES
# ============================================================================

ENTITY_CATEGORY_MAP = {
    'diagnostic': {
        'pv1_voltage', 'pv1_current',
        'pv2_voltage', 'pv2_current',
        'pv3_voltage', 'pv3_current',
        'ac_voltage', 'ac_current', 'ac_frequency',
        'ac_voltage_r', 'ac_voltage_s', 'ac_voltage_t',
        'ac_voltage_rs', 'ac_voltage_st', 'ac_voltage_tr',
        'ac_current_r', 'ac_current_s', 'ac_current_t',
        'battery_voltage', 'battery_current', 'battery_temp',
        'inverter_temp', 'ipm_temp', 'boost_temp', 'dcdc_temp', 'dcdc_temp_b',
        'buck1_temp', 'buck2_temp',
        'fault_code', 'warning_code', 'derating_mode', 'battery_derating_mode',
        'real_output_power_percent',
        'mppt_fan_speed', 'inverter_fan_speed',
        'ntognd_detect', 'nonstd_vac_enable', 'enable_spec_set', 'fast_mppt_enable',
        'ac_couple_enable', 'gen_port_device_type',
    },
    'config': set(),
}


def get_entity_category(sensor_key: str) -> str | None:
    """Get the entity category for a sensor."""
    for category, sensors in ENTITY_CATEGORY_MAP.items():
        if sensor_key in sensors:
            return category
    return None


# ============================================================================
# STATUS CODE MAPPINGS
# ============================================================================

# Register 0 / 3000 (`inverter_status`) — used by ALL families except SPF/SPE.
# Despite the historical name, this is not a "grid-tied only" table: SPH, SPH-TL3, MOD-XH,
# WIT and MIN TL-XH all report this register with these same semantics (Issue #348).
# Value 5 (Standby) is documented by WIT and SPH-TL3; harmless for families that never
# emit it.
STATUS_CODES = {
    0: {'name': 'Waiting', 'desc': 'Waiting for sufficient PV power or grid conditions'},
    1: {'name': 'Normal',  'desc': 'Operating normally'},
    3: {'name': 'Fault',   'desc': 'Fault condition detected'},
    5: {'name': 'Standby', 'desc': 'Standby (WIT / SPH-TL3)'},
}

# Hybrid inverters (SPH, SPM, MOD, WIT, TL-XH, SPA, SPE): V1.39 / VPP Protocol V2.01
# Source: VPP Protocol V2.01 register 31000; legacy storage register 1000 (uwSysWorkMode)
HYBRID_STATUS_CODES = {
    0: {'name': 'Waiting',         'desc': 'Waiting for operating conditions'},
    1: {'name': 'Self-Test',       'desc': 'Running self-test at startup'},
    2: {'name': 'Reserved',        'desc': 'Reserved operating state'},
    3: {'name': 'Fault',           'desc': 'Fault condition detected'},
    4: {'name': 'Updating',        'desc': 'Firmware update in progress'},
    5: {'name': 'PV On-Grid',      'desc': 'PV active, battery offline, connected to grid'},
    6: {'name': 'Bat On-Grid',     'desc': 'Battery active, connected to grid'},
    7: {'name': 'PV+Bat Off-Grid', 'desc': 'PV and battery active, off-grid mode'},
    8: {'name': 'Bat Off-Grid',    'desc': 'Battery active, off-grid mode (PV inactive)'},
    9: {'name': 'Bypass',          'desc': 'AC bypass mode'},
}

# SPF / SPE off-grid inverters: distinct status set, different meanings for shared codes
SPF_STATUS_CODES = {
    0:  {'name': 'Standby',              'desc': 'Off-grid inverter in standby'},
    1:  {'name': 'No Use',               'desc': 'Unused state'},
    2:  {'name': 'Discharge',            'desc': 'Battery discharging to load'},
    3:  {'name': 'Fault',                'desc': 'Fault condition detected'},
    4:  {'name': 'Flash',                'desc': 'Firmware update mode'},
    5:  {'name': 'PV Charge',            'desc': 'Charging battery from PV'},
    6:  {'name': 'AC Charge',            'desc': 'Charging battery from AC input'},
    7:  {'name': 'Combine Charge',       'desc': 'Charging from both PV and AC'},
    8:  {'name': 'Combine+Bypass',       'desc': 'PV+AC charging with AC bypass to load'},
    9:  {'name': 'PV Charge+Bypass',     'desc': 'PV charging with AC bypass to load'},
    10: {'name': 'AC Charge+Bypass',     'desc': 'AC charging with bypass to load'},
    11: {'name': 'Bypass',               'desc': 'AC input bypassed directly to load'},
    12: {'name': 'PV Charge+Discharge',  'desc': 'PV charging battery while discharging to load'},
    # 13-28 are named in Off-Grid Protocol V0.26 but have no field report yet, so they are
    # left out rather than guessed at. 29 and 30 are beyond that document: an SPE 8000 ES
    # reports them whenever the battery carries the load with the utility connected, and
    # Growatt's own portal labels them as below.
    29: {'name': 'Battery+Grid Load',    'desc': 'Battery and grid supporting loads'},
    30: {'name': 'PV+Battery+Grid Load', 'desc': 'PV, battery and grid supporting loads'},
}

# Which off-grid status codes settle whether the utility is carrying the system (#443).
#
# Anything with AC in it - charging from the AC input in any combination, or bypassing it
# straight to the load - proves the utility is present and in use. Discharge, PV Charge and
# PV Charge+Discharge prove it is not. Standby, No Use, Fault and Flash say nothing either
# way and defer to the measured AC input voltage.
#
# 29 and 30 (battery, or PV and battery, supporting the load together with the grid) have
# the utility connected and contributing, so they count as active.
SPF_STATUS_AC_INPUT_ACTIVE = frozenset({6, 7, 8, 9, 10, 11, 29, 30})
SPF_STATUS_AC_INPUT_IDLE = frozenset({2, 5, 12})

# AC input volts above which the supply is considered present. Well clear of a floating
# input and far below any nominal supply this hardware is sold against.
SPF_GRID_PRESENT_VOLTS = 50.0


# ---------------------------------------------------------------------------
# Persisting the detected battery power scale (#434)
#
# The scale rides the per-entry energy-totals store. Two rules the coordinator got wrong
# the first time, both of which are one-way failures:
#
#   * A save must never drop a scale it is not carrying. The payload is rebuilt from
#     scratch on every write, so a save in a session that has not restored yet erased the
#     stored value permanently - and the next restart then had nothing to restore.
#   * A skip must say why. "Nothing stored" and "stored for a different profile" need
#     different answers from a reporter, and both used to be silent.
#
# Pure, and here rather than in coordinator.py, so the round trip can be tested without
# Home Assistant - coordinator.py imports it, tests/ cannot.
# ---------------------------------------------------------------------------

BATTERY_SCALE_STORE_KEY = "battery_power_scale"
BATTERY_SCALE_PROFILE_KEY = "battery_power_scale_profile"

# The only two values the detector can validate. Anything else in the file is not ours.
BATTERY_SCALE_VALID = (0.1, 1.0)


def profile_register_names(register_map) -> list:
    """Every field name the selected profile can actually fill, sorted.

    Diagnostics dumps the whole GrowattData dataclass, and a field the profile does not map
    keeps its declared default - which reads exactly like a measurement. A WIT owner
    reasonably built a hypothesis on `tl_xh_priority_mode: 3` in his dump; that register
    (3018) is a MIN TL-XH address his profile has never mapped, and 3 is the default in the
    dataclass (#448).

    `unread_fields` cannot cover this: it records registers that were *attempted and
    failed*, and a block the profile does not define is skipped before any attempt.

    So rather than guess which fields are stale - many are legitimately derived, and
    misclassifying those would mislead in a new way - the dump carries this list and lets
    the reader check whether a field has any backing register at all.
    """
    if not isinstance(register_map, dict):
        return []
    names = set()
    for space in ("input_registers", "holding_registers"):
        for reg in (register_map.get(space) or {}).values():
            if not isinstance(reg, dict):
                continue
            for key in ("name", "alias", "maps_to"):
                value = reg.get(key)
                if value:
                    names.add(str(value))
    return sorted(names)


def runtime_data_attributes(data) -> dict:
    """Values set on a GrowattData instance that are not dataclass fields.

    The read path assigns some values with setattr() only when they exist: Battery 2/3/4
    (batteryN_*, gated on the pack's voltage), the BMS block and a few others. asdict()
    sees only declared fields, so a diagnostics dump from a two-pack system said nothing
    at all about pack 2 - awake or asleep (#500).

    Unlike a dataclass field, an attribute listed here was actually set by a read; its
    absence means the read did not set it (for a pack, that it reported 0 V).
    """
    from dataclasses import fields, is_dataclass

    if data is None or not is_dataclass(data):
        return {}
    declared = {f.name for f in fields(data)}
    return {
        name: value
        for name, value in sorted(vars(data).items())
        if name not in declared and not name.startswith("_")
    }


def tou_legacy_writes_locked(register_map: dict, vpp_protocol_raw) -> bool:
    """True when this inverter's legacy TOU slots (3038-3059) cannot be written.

    Growatt firmware that reports VPP V2.05 (holding 30099 = 205) moved TOU to a schedule
    with weekday calendars and Idle / Idle Charge modes. Writes to 3038-3059 are accepted
    and put back within seconds, and the new modes read back as the classic ones - seen on
    a MOD 12KTL3-HU (#480) and two MID TL3-XH on DN1.0 / DNBA0851 (#485). The controls
    would appear to work and do nothing, so on such firmware they are not offered.

    Applies only to register maps that declare it (`tou_locked_from_vpp`), and only once
    the version is known: an unread 30099 leaves the controls as they were.
    """
    threshold = (register_map or {}).get("tou_locked_from_vpp")
    if not threshold or not isinstance(vpp_protocol_raw, int):
        return False
    return vpp_protocol_raw >= threshold


TOU_LOCKED_MESSAGE = (
    "This inverter's firmware (VPP protocol {version}) does not accept time-of-use changes "
    "over Modbus: they revert within seconds. Set the schedule in the Growatt app or web "
    "portal instead."
)


# Extended TOU schedule on firmware reporting VPP V2.05: holding 3332-3340, one register
# per slot, slot 1 first (#539). Not in any Growatt document we have. The layout was read
# from a scan taken while the web-UI schedule was recorded (#485): four slots with
# different modes and weekdays all decoded to what the web UI showed. Bits 7-10 are the
# mode, bits 0-6 the weekdays with Monday as bit 0, and no weekday bits means daily.
# Writes are untested, so the integration only reads it.
MOD_TOU_EXTENDED_BASE = 3332
MOD_TOU_EXTENDED_MODES = {
    0: "Load First",
    1: "Battery First",
    2: "Grid First",
    4: "Idle Charge",
    6: "Idle",
}
MOD_TOU_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def decode_mod_tou_schedule(start_raw, end_raw, extended_raw) -> "dict | None":
    """One TOU slot on V2.05 firmware, from its legacy pair and its extended register.

    The legacy start register (3038, 3040, ...) still carries the enable bit and the
    times; its priority bits show the new modes as Load First, so the mode comes from the
    extended register instead (#485, #539). None when the extended register was not read.
    """
    if extended_raw is None or start_raw is None or end_raw is None:
        return None
    start_raw, end_raw, extended_raw = int(start_raw), int(end_raw), int(extended_raw)
    mode = (extended_raw >> 7) & 0x0F
    mask = extended_raw & 0x7F
    days = [day for bit, day in enumerate(MOD_TOU_WEEKDAYS) if mask >> bit & 1]
    return {
        "mode": MOD_TOU_EXTENDED_MODES.get(mode, f"Unknown ({mode})"),
        "enabled": bool(start_raw >> 15 & 1),
        "start": f"{(start_raw >> 8) & 0x1F:02d}:{start_raw & 0xFF:02d}",
        "end": f"{(end_raw >> 8) & 0x1F:02d}:{end_raw & 0xFF:02d}",
        "days": ", ".join(days) if days else "Daily",
        "raw": f"0x{extended_raw:04X}",
    }


def decode_bcu_version(registers) -> "str | None":
    """Battery control unit software version from VPP holding 30074-30076, e.g. "QAAb-3010".

    Two ASCII registers then a number, the format the Growatt portal shows for the battery
    firmware (#486). None when the registers are absent, blank or not text - an unfitted
    battery answers with zeros, and that must not become a firmware string.
    """
    if not registers or len(registers) < 3:
        return None
    name = "".join(chr((r >> 8) & 0xFF) + chr(r & 0xFF) for r in registers[:2]).strip("\x00 ")
    number = registers[2]
    if not name or not (name.isascii() and name.isalnum()) or number in (0, 0xFFFF):
        return None
    return f"{name}-{number}"


DEVICE_REGISTRY_FIELDS = ("model", "serial_number", "sw_version", "hw_version")


def device_registry_changes(current: dict, info: dict) -> dict:
    """Fields of the inverter's device-info that the registry entry does not yet hold.

    Identification runs on the first successful poll, which can come after the device and
    its entities were registered - an inverter asleep at startup, for one. Nothing then
    told the registry, so the device page showed no firmware or serial for the whole
    session while the diagnostics had both (#485). Only fields we actually know are sent;
    a blank never overwrites a value.
    """
    return {key: info[key] for key in DEVICE_REGISTRY_FIELDS
            if info.get(key) and current.get(key) != info[key]}


def registry_device_by_identifier(registry, identifier: tuple, config_entry_id: str):
    """Our device in the registry, looked up without the deprecated call (#513).

    `DeviceRegistry.async_get_device(identifiers=...)` warns from HA 2026.8 and stops
    working in 2027.8: identifiers are now unique only per config entry. Its replacement,
    `async_get_device_by_identifier(identifier, config_entry_id)`, arrived in 2026.8.

    We declare no minimum HA version, so the method is chosen by `getattr` and the old
    call stays as the fallback for cores before 2026.8. Selecting on presence, not on a
    trial call, keeps the deprecated path untouched on any core that has the new one.
    """
    lookup = getattr(registry, "async_get_device_by_identifier", None)
    if lookup is not None:
        return lookup(identifier, config_entry_id)
    return registry.async_get_device(identifiers={identifier})  # HA < 2026.8


def battery_power_scale_from_store(stored, profile_key: str):
    """(scale, reason) for a stored battery power scale.

    `scale` is None whenever it must not be applied; `reason` is always a short phrase
    suitable for a log line, including on success.
    """
    if not isinstance(stored, dict):
        return None, "no stored data for this entry"

    scale = stored.get(BATTERY_SCALE_STORE_KEY)
    if scale is None:
        return None, "no scale has been stored yet"

    # bool is a subclass of int, and True would otherwise sail through as 1.0.
    if isinstance(scale, bool) or not isinstance(scale, (int, float)):
        return None, f"stored value {scale!r} is not a number"
    if float(scale) not in BATTERY_SCALE_VALID:
        return None, f"stored value {scale!r} is not a scale this integration writes"

    saved_profile = stored.get(BATTERY_SCALE_PROFILE_KEY)
    if saved_profile != profile_key:
        return None, (
            f"it was validated for profile {saved_profile!r} and this entry now uses "
            f"{profile_key!r}"
        )
    return float(scale), "restored from storage"


def battery_power_scale_into_payload(payload: dict, scale, profile_key: str,
                                     previous=None) -> dict:
    """Put the scale keys into a payload about to be written.

    With no scale in hand, carry forward whatever the file already held. Rebuilding the
    payload without these keys is what erased a validated scale between sessions.
    """
    if scale is not None:
        payload[BATTERY_SCALE_STORE_KEY] = float(scale)
        payload[BATTERY_SCALE_PROFILE_KEY] = profile_key
        return payload

    if isinstance(previous, dict) and previous.get(BATTERY_SCALE_STORE_KEY) is not None:
        payload[BATTERY_SCALE_STORE_KEY] = previous[BATTERY_SCALE_STORE_KEY]
        payload[BATTERY_SCALE_PROFILE_KEY] = previous.get(BATTERY_SCALE_PROFILE_KEY)
    return payload


# Hybrid status table (HYBRID_STATUS_CODES): the same codes as VPP 31000 working state.
# 5 PV On-Grid and 6 Bat On-Grid are on-grid; 7 PV+Bat Off-Grid and 8 Bat Off-Grid are off.
# Waiting, Self-Test, Fault, Updating and Bypass do not settle it either way.
HYBRID_STATUS_ON_GRID = frozenset({5, 6})
HYBRID_STATUS_OFF_GRID = frozenset({7, 8})


def hybrid_grid_connection_status(status: int) -> str:
    """Grid Connection Status from a hybrid working-state code.

    Used for VPP register 31000 and for the hybrid profiles' own status register alike - the
    two share one table. The fallback for hybrids without 31000 used to apply the grid-tied
    reading ("0 = Waiting, 1 = Normal" -> On-grid), so an SPH reported Unknown through the
    whole of PV On-Grid and Bat On-Grid and On-grid only while Waiting (#474).
    """
    if status in HYBRID_STATUS_ON_GRID:
        return "On-grid"
    if status in HYBRID_STATUS_OFF_GRID:
        return "Off-grid"
    return "Unknown"


def offgrid_grid_connection_status(
    status: int,
    grid_voltage: float,
    grid_voltage_unread: bool = False,
) -> str:
    """Grid Connection Status for an SPF/SPE, from register 0 and the AC input voltage.

    Register 0 carries `inverter_status` on every family and means different things in
    each. The grid-tied reading is "0 = Waiting, 1 = Normal", both implying a grid
    connection - but off-grid 0 is Standby and 1 is No Use, so applying it there returned
    "On-grid" for the two states that mean the opposite, and "Unknown" for every state an
    SPF actually runs in. A reporter's sensor had never shown anything but Unknown.

    Lives here rather than in sensor.py so it can be tested against SPF_STATUS_CODES
    directly instead of through a Home Assistant entity.
    """
    if status in SPF_STATUS_AC_INPUT_ACTIVE:
        return "On-grid"
    if status in SPF_STATUS_AC_INPUT_IDLE:
        return "Off-grid"
    # Nothing in the status code settles it. Fall back to the measurement - but a register
    # that was not read is not evidence of a mains failure.
    if grid_voltage_unread:
        return "Unknown"
    return "On-grid" if grid_voltage > SPF_GRID_PRESENT_VOLTS else "Off-grid"

# Registers per Modbus request, as offered in the options flow.
#
# The keys are what the form stores; the values are what the read path uses, with 0
# meaning "defer to the profile's own max_block_size".
#
# Deliberately keyed by STRING. v1.2.0 declared this selector as vol.In({int: str}),
# but Home Assistant's frontend submits select values as strings — so "25" never
# matched the integer 25, validation failed, and the option could not be saved at all.
# The symptom was a dropdown with nothing selected and a form that refused to submit
# (#360, #367). Every other selector in this options flow uses a plain list of strings,
# which is why they work.
BLOCK_SIZE_OPTIONS: dict[str, int] = {
    "Auto (recommended)": 0,
    "50 registers": 50,
    "25 registers": 25,
    "10 registers": 10,
    # 5 exists because a real gateway sat in the gap between 5 and 10 (#360). On that
    # hardware a 10-register read failed and a 5-register read succeeded, and the only
    # working option left was 1 — which costs 216 reads per poll on that profile, about
    # 54 seconds against a 60 second interval. Almost no headroom, to work around a
    # limit that 5 clears comfortably at 67 reads.
    #
    # The jump from 10 straight to 1 assumed a gateway that struggles with 10 needs
    # one-at-a-time. It doesn't necessarily, and the assumption cost that user a poll
    # cycle nearly as long as the interval itself.
    "5 registers": 5,
    "1 register (slowest, most compatible)": 1,
}


# What sits between Home Assistant and the inverter, and the timings that suit it.
#
# Every setting here is already adjustable by hand. The problem this solves is that a new
# user has no way to know which of them matters until something breaks: the defaults are
# tuned for a dedicated RS485 gateway, and on a Growatt WiFi dongle they produce a specific
# and confusing failure - transaction IDs that come back exactly one behind, cascading into
# resets and unavailable entities a minute or two after setup (#433).
#
# That cascade is not corruption. pymodbus assigns a transaction ID before its retry loop
# and reuses it on each resend, so a device slower than the timeout answers both the
# original request and its retry. One answer satisfies the retry, the second waits in the
# buffer, and every read after that receives the previous read's answer. Reads then keep
# timing out, which causes more retries, which leaves more stale answers. Nothing recovers
# it but restarting the dongle - and it recurs.
#
# So the fix is upstream of the mismatches: keep each read short enough to be answered in
# time, and leave gaps between them. Asking one question at setup does that for the people
# who would otherwise spend an evening on it.
#
# These are STARTING POINTS from field reports, not measured optima, and every value stays
# editable afterwards. The evidence behind each is in docs/troubleshooting/rs485-gateways.md.
CONF_GATEWAY_TYPE = "gateway_type"

GATEWAY_TYPE_STANDARD = "Dedicated RS485 gateway or not sure (default timings)"
GATEWAY_TYPE_GROWATT_DONGLE = "Growatt ShineWiFi-X / ShineLan or PUSR-class bridge (slower)"
GATEWAY_TYPE_SHINEWILAN_X2 = "Growatt ShineWiLan-X2 dongle"

GATEWAY_PROFILES: dict[str, dict[str, object]] = {
    # Waveshare, EW11, USR-W630 and similar. The values the integration has always shipped;
    # these are the adapters they were tuned against and the ones that report clean.
    GATEWAY_TYPE_STANDARD: {
        "scan_interval": 60,
        "timeout": 10,
        "modbus_delay": 250,
        "max_block_size": "Auto (recommended)",
    },
    # The dongles and bridges that replay stale frames (#360, #367, #433). A 125-register
    # read is the one least likely to be answered in time, so it is broken into fives of
    # 25; the delay gives the device time to finish before the next question; the longer
    # timeout stops a slow-but-alive answer being abandoned and then duplicated. These also
    # serve Growatt's cloud through the same RS485 master, so the integration is never the
    # only thing asking.
    GATEWAY_TYPE_GROWATT_DONGLE: {
        "scan_interval": 120,
        "timeout": 15,
        "modbus_delay": 500,
        "max_block_size": "25 registers",
    },
    # Growatt's own -X2 serves local Modbus TCP alongside its cloud link, which is genuinely
    # useful, but that server is built for light polling. A WIT owner saw repeated drops
    # under ordinary polling (#308), and WIT is the most register-hungry profile here. Block
    # size is left on Auto because nothing has shown it needs lowering - only the rate has.
    GATEWAY_TYPE_SHINEWILAN_X2: {
        "scan_interval": 120,
        "timeout": 10,
        "modbus_delay": 250,
        "max_block_size": "Auto (recommended)",
    },
}


def gateway_tuning(gateway_type: str | None) -> dict[str, object]:
    """The tuning for a gateway choice, or the standard timings for anything unrecognised.

    Unrecognised rather than empty is deliberate: a stored value from a future version, or
    a hand-edited entry, should get working defaults rather than nothing at all.
    """
    if not gateway_type:
        return dict(GATEWAY_PROFILES[GATEWAY_TYPE_STANDARD])
    return dict(GATEWAY_PROFILES.get(gateway_type, GATEWAY_PROFILES[GATEWAY_TYPE_STANDARD]))


def is_read_only_register(register_def) -> bool:
    """True when a profile marks this register read-only.

    `access` was documentation that nothing read until v1.6.1. v1.6.0 added the VPP
    registers to the MOD profile as 'RO' on the assumption the flag would stop controls
    being created for them, and the generic loops in number.py and select.py created five
    writable controls anyway — including the power setpoint that was measured importing
    from the grid to reach its target (#374).

    Absent or unrecognised means writable, so nothing that works today changes: a profile
    has to say 'RO'/'R' explicitly to withhold a control. Of 517 control/profile pairs,
    six are affected — the five above and SPE register 117, which documents itself as
    "firmware-determined, writes may be rejected" and is the same defect in miniature.
    """
    if not isinstance(register_def, dict):
        return False
    return str(register_def.get("access", "")).strip().upper() in ("RO", "R")


def resolve_block_size(value) -> int:
    """Resolve a stored max_block_size option to an integer.

    Accepts the current string form, and the integers written by v1.2.0-v1.3.4 in the
    rare case one was persisted before the validation failure, so existing entries do
    not need migrating.
    """
    if isinstance(value, str):
        return BLOCK_SIZE_OPTIONS.get(value, 0)
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


# Maps register map keys to the status code family they use.
# Keys absent from this dict use the default STATUS_CODES (grid-tied).
PROFILE_STATUS_MAP: dict[str, str] = {
    # SPH single-phase and three-phase — hybrid codes (Issue #363).
    # These were removed in v1.1.3 on the strength of their register `desc` strings
    # ("0=Waiting, 1=Normal, 3=Fault") without any field confirmation, and restored in
    # v1.1.7 when darimar reported an SPH-4600 V2.01 rendering "Unknown (6)". The standard
    # table has no entry for 6 at all, so the hardware is plainly emitting hybrid-range
    # values and the profile `desc` strings are simply wrong for this family.
    'SPH_3000_6000':       'hybrid',
    'SPH_7000_10000':      'hybrid',
    'SPH_8000_10000_HU':   'hybrid',
    'SPH_3000_6000_V201':  'hybrid',
    'SPH_7000_10000_V201': 'hybrid',
    'SPH_TL3_3000_10000':       'hybrid',
    'SPH_TL3_3000_10000_V201':  'hybrid',
    # SPA — defines no `inverter_status` register at all, so the lookup in read_all_data()
    # falls through to min_addr, which for SPA is register 1000 (`system_work_mode` /
    # uwSysWorkMode) — the actual hybrid status register. Accidental, but correct.
    # Do not "tidy" this without re-checking that fallback.
    'SPA_3000_6000_TL_BL': 'hybrid',
    # MIN TL-XH2 — no register 0 at all (the base range answers Illegal Function), so
    # data.status falls through to min_addr, which here is 31000: the VPP working state,
    # documented with exactly the hybrid table (protocol-vpp.md, row 31000). Unlike the
    # first-generation TL-XH above, this is not a reg-0 reading. A MIN 3000TL-XH2 with a
    # battery on-grid read 6, which the standard table has no entry for (#461).
    'MIN_TL_XH2_3000_10000_V201': 'hybrid',
    # Off-grid — SPF codes.  SPE inherits SPF's input_registers wholesale (see spe.py:47),
    # including `inverter_status` at reg 0 with SPF semantics, so it must use the SPF table.
    'SPF_3000_6000_ES_PLUS': 'spf',
    'SPE_8000_12000_ES':     'spf',
    # Absent (and field-confirmed as standard): MOD_6000_15000TL3_X / _XH,
    # WIT_4000_15000TL3, and the five TL_XH / MIN_TL_XH profiles — see the note below.
}

# How to decide a profile's entry here (Issues #348, #363)
# --------------------------------------------------------
# The `status` sensor renders `data.status`, which read_all_data() populates from the
# register named `inverter_status` — address 0 on most families, 3000 on
# MIN_TL_XH_3000_10000_V201. The hybrid table nominally describes two OTHER registers:
#   - reg 31000 `equipment_status`  → data.equipment_status (see VPP_V201_STATUS)
#   - reg 1000  `system_work_mode`  → not read into data.status on any profile except SPA
#
# On MOD, WIT and TL-XH that distinction holds: their reg 0 really does carry the standard
# 0/1/3 semantics, and mapping them to 'hybrid' rendered a normal inverter (value 1) as
# "Self-Test". Those four are field-confirmed against ShinePhone:
#   GreenThumb91  MOD5000TL3-X    (fixed v1.0.4)
#   uspino2       MIN 6000TL-XH   (fixed v1.1.2)
#   Fyntiker      WIT 8k-HU       (fixed v1.1.3)
#   Husplace      MOD 6000TL3-HU  (fixed v1.1.3)
#
# On SPH it does NOT hold. v1.1.3 also removed SPH and SPH-TL3 on the strength of their
# `desc` strings alone, with no field confirmation. darimar then reported an SPH-4600 V2.01
# rendering "Unknown (6)" — and STATUS_CODES has no entry for 6 at all, so that hardware is
# emitting hybrid-range values from reg 0 and the `desc` string is simply wrong (#363).
# Restored to 'hybrid' in v1.1.7.
#
# THE LESSON: a profile's `desc` string is documentation, not evidence. Several are
# inherited boilerplate that no one has checked against hardware. Do not move a family
# between status tables on the strength of a `desc` — get a user to report the raw register
# value alongside what ShinePhone shows, for at least two different operating states.
#
# `grid_connection_status` in sensor.py shows the robust alternative: it gates on
# `equipment_status_valid`, so it only applies VPP semantics when reg 31000 was genuinely
# read, rather than inferring from the profile at all.


DERATING_CODES = {
    0: "No derating",
    1: "Bus voltage high derating",
    2: "Aging fixed power derating",
    3: "Grid voltage high derating",
    4: "Over-frequency reduce derating",
    5: "Single DC source mode derating",
    6: "Inverter module over-temperature derating",
    7: "User activated setting to limit output derating",
    8: "Load speed process derating",
    9: "Over back by time derating",
    10: "Internal environment over-temperature derating",
    11: "External environment over-temperature derating",
    12: "Wire impedance derating",
    13: "Parallel inverter export limit derating",
    14: "Single inverter export limit derating",
    15: "Load first mode derating",
    16: "CT installation issue derating",
    17: "Zero current mode derating",
    18: "Boost module over-temperature derating",
    19: "Zero power mode derating",
    20: "Under-frequency increase derating",
    21: "Bus bar current limit derating",
}


def get_derating_name(derating_code: int) -> str:
    """Get human-readable derating mode name."""
    return DERATING_CODES.get(derating_code, f"Unknown ({derating_code})")


def get_status_name(status_code: int) -> dict:
    """Get human-readable status name and description."""
    return STATUS_CODES.get(
        status_code,
        {'name': f'Unknown ({status_code})', 'desc': 'Unknown status code'}
    )


# ============================================================================
# HELPER FUNCTIONS
# ============================================================================

def combine_registers(high: int, low: int) -> int:
    """Combine two 16-bit registers into 32-bit value."""
    return (high << 16) | low


def decode_firmware_build(registers) -> str | None:
    """V1.39 holding 82-87, "FW Build No.", as the string the Growatt portal shows.

    Each register is one component: 82/83 the model letters, then the DSP1, DSP2/M0,
    CPLD/AFCI and M3 builds. A unit without one of the trailing processors reports 0 for
    it - an SPH-TL3 reads 87 = 0 and its other five spell YBAA030308 (#446) - so trailing
    all-zero registers are dropped rather than failing the whole decode.

    Otherwise None unless every byte is printable ASCII: on other protocol families those
    addresses hold settings (a TL3-S reads 100, 0, 0, 0, 0, 0 there), and a decode with a
    NUL in the middle would present a meaningless fragment as a version. At least the
    model letters and the DSP1 build (82-84) must be present.
    """
    if not registers or len(registers) != 6:
        return None
    words = [int(r) for r in registers]
    while words and words[-1] == 0:
        words.pop()
    if len(words) < 3:
        return None
    raw = b"".join(w.to_bytes(2, "big") for w in words)
    if not all(0x20 <= b <= 0x7E for b in raw):
        return None
    return raw.decode("ascii").strip() or None


def scale_value(raw_value: float, scale: float) -> float:
    """Apply scaling factor to raw register value."""
    return raw_value * scale


def get_register_info(register_map_name: str, register_type: str, address: int) -> dict | None:
    """Get information about a specific register."""
    if register_map_name not in REGISTER_MAPS:
        return None

    register_map = REGISTER_MAPS[register_map_name]
    registers = register_map.get(f'{register_type}_registers', {})

    return registers.get(address, None)


# ============================================================================
# TESTING / STANDALONE EXECUTION
# ============================================================================

if __name__ == "__main__":
    print("Growatt Register Maps (Protocol V1.39)")
    print("=" * 60)
    print()
    list_profiles()

    print("\n" + "=" * 60)
    print("\nExample: Reading MIN-7000-10000TL-X PV1 Power")
    print("-" * 60)

    # Example: Combining 32-bit power register
    profile = get_profile('MIN_7000_10000TL_X')
    if profile:
        pv1_high_addr = 3005
        pv1_low_addr = 3006

        pv1_high_info = profile['input_registers'].get(pv1_high_addr)
        pv1_low_info = profile['input_registers'].get(pv1_low_addr)

        print(f"Register {pv1_high_addr}: {pv1_high_info['name']}")
        print(f"Register {pv1_low_addr}: {pv1_low_info['name']}")
        print(f"Pair: {pv1_low_info.get('pair')} (should be {pv1_high_addr})")
        print(f"Combined scale: {pv1_low_info.get('combined_scale')}")
        print(f"Combined unit: {pv1_low_info.get('combined_unit')}")

        # Example values
        example_high = 0
        example_low = 12450
        combined = combine_registers(example_high, example_low)
        scaled = scale_value(combined, 0.1)

        print(f"\nExample reading:")
        print(f"  HIGH word: {example_high}")
        print(f"  LOW word: {example_low}")
        print(f"  Combined: {combined}")
        print(f"  Scaled: {scaled}W")

# Shared by BOTH callers that drive the VPP HOLD workaround: the Mode (VPP) select in
# select.py and the growatt_modbus.set_battery_mode service in diagnostic.py. It lives
# here because it was fixed in one of them first and the service kept the bug (#423) -
# a second copy of this arithmetic is exactly how that happens again.
def hold_tou_periods(current_minutes: int, duration_minutes: int = 120) -> list[tuple[int, int]]:
    """TOU periods covering a HOLD window that may cross midnight.

    Period words are minutes since midnight and DO NOT WRAP: 1440 is out of range, not
    00:00 tomorrow. Clamping the end to 1439 - which is what this used to do inline -
    silently shortened any Hold selected after 21:59. At 23:50 the user got nine minutes
    instead of two hours; the period expired at midnight, the battery resumed discharging,
    and the entity went on reporting Hold because `current_option` returns the last
    commanded mode rather than device state.

    Overnight is when a hold is most likely to be wanted, so the window where the clamp bit
    hardest was the window it would be used in (#423).

    A window crossing midnight is returned as two periods. The roster holds 20 periods at 3
    registers each (30412-30471), so a second one is well inside it.

    Returns a list of (start_minute, end_minute) pairs, in write order.
    """
    start_min = max(0, current_minutes - 5)
    raw_end = current_minutes + duration_minutes

    if raw_end <= 1439:
        return [(start_min, raw_end)]

    periods = [(start_min, 1439)]
    wrap_end = raw_end - 1440
    # Exactly 1440 means the window ends at midnight, so there is no second period to
    # write - a 0-0 period would be degenerate.
    if wrap_end > 0:
        periods.append((0, wrap_end))
    return periods
