# TL-XH Series - Single-Phase Hybrid Inverters with Battery Storage
# Uses similar register layout to SPH series

from .vpp_v201 import (
    VPP_V201_STATUS, VPP_V201_PV2_INPUT, VPP_V201_PV3_AND_TOTAL,
    VPP_V201_ENERGY_1P,
    VPP_V201_BATTERY2, VPP_V201_HOLDING_1P,
)

# TL-XH 3000-10000 (Single-phase hybrid with battery, 3-10kW)
TL_XH_3000_10000 = {
    'name': 'TL-XH 3000-10000',
    'description': 'Single-phase hybrid inverter with battery (3-10kW)',
    'notes': 'Uses 0-124 register range. 3 PV strings, battery management, backup output.',
    'use_mppt_energy_today': True,  # Reg 53/54 = system AC output incl. battery discharge; use per-MPPT DC sum instead
    'input_registers': {
        # System Status
        0: {'name': 'inverter_status', 'scale': 1, 'unit': '', 'desc': '0=Waiting, 1=Normal, 3=Fault'},

        # PV Total Power (32-bit)
        1: {'name': 'pv_total_power_high', 'scale': 1, 'unit': '', 'pair': 2},
        2: {'name': 'pv_total_power_low', 'scale': 1, 'unit': '', 'pair': 1, 'combined_scale': 0.1, 'combined_unit': 'W'},

        # PV String 1
        3: {'name': 'pv1_voltage', 'scale': 0.1, 'unit': 'V'},
        4: {'name': 'pv1_current', 'scale': 0.1, 'unit': 'A'},
        5: {'name': 'pv1_power_high', 'scale': 1, 'unit': '', 'pair': 6},
        6: {'name': 'pv1_power_low', 'scale': 1, 'unit': '', 'pair': 5, 'combined_scale': 0.1, 'combined_unit': 'W'},

        # PV String 2
        7: {'name': 'pv2_voltage', 'scale': 0.1, 'unit': 'V'},
        8: {'name': 'pv2_current', 'scale': 0.1, 'unit': 'A'},
        9: {'name': 'pv2_power_high', 'scale': 1, 'unit': '', 'pair': 10},
        10: {'name': 'pv2_power_low', 'scale': 1, 'unit': '', 'pair': 9, 'combined_scale': 0.1, 'combined_unit': 'W'},

        # PV String 3
        11: {'name': 'pv3_voltage', 'scale': 0.1, 'unit': 'V'},
        12: {'name': 'pv3_current', 'scale': 0.1, 'unit': 'A'},
        13: {'name': 'pv3_power_high', 'scale': 1, 'unit': '', 'pair': 14},
        14: {'name': 'pv3_power_low', 'scale': 1, 'unit': '', 'pair': 13, 'combined_scale': 0.1, 'combined_unit': 'W'},

        # Battery
        17: {'name': 'battery_voltage', 'scale': 0.1, 'unit': 'V'},
        18: {'name': 'battery_current', 'scale': 0.1, 'unit': 'A', 'signed': True},
        19: {'name': 'battery_power', 'scale': 1, 'unit': 'W', 'signed': True},
        21: {'name': 'battery_soc', 'scale': 1, 'unit': '%'},
        22: {'name': 'battery_temp', 'scale': 0.1, 'unit': '°C', 'signed': True},

        # AC Output
        37: {'name': 'ac_frequency', 'scale': 0.01, 'unit': 'Hz'},
        38: {'name': 'ac_voltage', 'scale': 0.1, 'unit': 'V'},
        39: {'name': 'ac_current', 'scale': 0.1, 'unit': 'A'},
        40: {'name': 'ac_power_high', 'scale': 1, 'unit': '', 'pair': 41},
        41: {'name': 'ac_power_low', 'scale': 1, 'unit': '', 'pair': 40, 'combined_scale': 0.1, 'combined_unit': 'W'},

        # Power Flow
        45: {'name': 'power_to_grid_high', 'scale': 1, 'unit': '', 'pair': 46},
        46: {'name': 'power_to_grid_low', 'scale': 1, 'unit': '', 'pair': 45, 'combined_scale': 0.1, 'combined_unit': 'W', 'signed': True},
        47: {'name': 'power_to_load_high', 'scale': 1, 'unit': '', 'pair': 48},
        48: {'name': 'power_to_load_low', 'scale': 1, 'unit': '', 'pair': 47, 'combined_scale': 0.1, 'combined_unit': 'W'},

        # Energy
        53: {'name': 'energy_today_high', 'scale': 1, 'unit': '', 'pair': 54},
        54: {'name': 'energy_today_low', 'scale': 1, 'unit': '', 'pair': 53, 'combined_scale': 0.1, 'combined_unit': 'kWh'},
        55: {'name': 'energy_total_high', 'scale': 1, 'unit': '', 'pair': 56},
        56: {'name': 'energy_total_low', 'scale': 1, 'unit': '', 'pair': 55, 'combined_scale': 0.1, 'combined_unit': 'kWh'},
        57: {'name': 'time_total_high', 'scale': 1, 'unit': '', 'pair': 58},

        # PV energy total — raw DC-side generation, unaffected by battery cycling (#243)
        # Protocol V1.39 regs 91-92: Epv_total H/L (0.1 kWh)
        # Use this for HA energy dashboard; energy_total (reg 55/56) is a net calculated value
        91: {'name': 'pv_energy_total_high', 'scale': 1, 'unit': '', 'pair': 92, 'desc': 'PV energy total lifetime HIGH'},
        92: {'name': 'pv_energy_total_low', 'scale': 1, 'unit': '', 'pair': 91, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'PV energy total lifetime LOW'},
        58: {'name': 'time_total_low', 'scale': 1, 'unit': '', 'pair': 57, 'combined_scale': 0.5, 'combined_unit': 'h'},

        # Per-string DC energy (today and lifetime totals) — confirmed via scan #224
        59: {'name': 'pv1_energy_today_high', 'scale': 1, 'unit': '', 'pair': 60, 'desc': 'PV1 DC energy today HIGH'},
        60: {'name': 'pv1_energy_today_low', 'scale': 1, 'unit': '', 'pair': 59, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'PV1 DC energy today LOW'},
        61: {'name': 'pv1_energy_total_high', 'scale': 1, 'unit': '', 'pair': 62, 'desc': 'PV1 DC energy total HIGH'},
        62: {'name': 'pv1_energy_total_low', 'scale': 1, 'unit': '', 'pair': 61, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'PV1 DC energy total LOW'},
        63: {'name': 'pv2_energy_today_high', 'scale': 1, 'unit': '', 'pair': 64, 'desc': 'PV2 DC energy today HIGH'},
        64: {'name': 'pv2_energy_today_low', 'scale': 1, 'unit': '', 'pair': 63, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'PV2 DC energy today LOW'},
        65: {'name': 'pv2_energy_total_high', 'scale': 1, 'unit': '', 'pair': 66, 'desc': 'PV2 DC energy total HIGH'},
        66: {'name': 'pv2_energy_total_low', 'scale': 1, 'unit': '', 'pair': 65, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'PV2 DC energy total LOW'},

        # Energy Breakdown
        69: {'name': 'energy_to_grid_today_high', 'scale': 1, 'unit': '', 'pair': 70},
        70: {'name': 'energy_to_grid_today_low', 'scale': 1, 'unit': '', 'pair': 69, 'combined_scale': 0.1, 'combined_unit': 'kWh'},
        71: {'name': 'energy_to_grid_total_high', 'scale': 1, 'unit': '', 'pair': 72},
        72: {'name': 'energy_to_grid_total_low', 'scale': 1, 'unit': '', 'pair': 71, 'combined_scale': 0.1, 'combined_unit': 'kWh'},
        77: {'name': 'load_energy_today_high', 'scale': 1, 'unit': '', 'pair': 78},
        78: {'name': 'load_energy_today_low', 'scale': 1, 'unit': '', 'pair': 77, 'combined_scale': 0.1, 'combined_unit': 'kWh'},
        79: {'name': 'load_energy_total_high', 'scale': 1, 'unit': '', 'pair': 80},
        80: {'name': 'load_energy_total_low', 'scale': 1, 'unit': '', 'pair': 79, 'combined_scale': 0.1, 'combined_unit': 'kWh'},

        # Temperatures
        93: {'name': 'inverter_temp', 'scale': 0.1, 'unit': '°C', 'signed': True},
        94: {'name': 'ipm_temp', 'scale': 0.1, 'unit': '°C', 'signed': True},
        95: {'name': 'boost_temp', 'scale': 0.1, 'unit': '°C', 'signed': True},

        # Diagnostics
        104: {'name': 'derating_mode', 'scale': 1, 'unit': ''},
        105: {'name': 'fault_code', 'scale': 1, 'unit': ''},
        112: {'name': 'warning_code', 'scale': 1, 'unit': ''},

        # Backup Box (Growatt SYN backup box, RS485 at regs 3250-3374)
        # Gate: reg 3320 (box_connect_flag) = 1 means backup box is present and communicating.
        3281: {'name': 'box_bypass_status', 'scale': 1,   'unit': '',   'desc': '0=Off, 1=On'},
        3282: {'name': 'box_work_mode',     'scale': 1,   'unit': '',   'desc': '0=Offgrid, 1=Ongrid, 2=Generator'},
        3284: {'name': 'box_error_code',    'scale': 1,   'unit': '',   'desc': 'Error code (700-800 range)'},
        3285: {'name': 'box_warning_code',  'scale': 1,   'unit': '',   'desc': 'Warning code (700-800 range)'},
        3286: {'name': 'box_temperature',   'scale': 1,   'unit': '°C', 'signed': True, 'desc': 'NTC temperature, Int8, -40 to 100°C'},
        3287: {'name': 'box_grid_voltage',  'scale': 0.1, 'unit': 'V',  'desc': 'Grid voltage'},
        3289: {'name': 'box_grid_power_high', 'scale': 1, 'unit': '', 'pair': 3290, 'signed': True, 'desc': 'Grid power HIGH (Int32, positive=import)'},
        3290: {'name': 'box_grid_power_low',  'scale': 1, 'unit': '', 'pair': 3289, 'combined_scale': 0.1, 'combined_unit': 'W', 'signed': True, 'desc': 'Grid power LOW'},
        3297: {'name': 'box_load_power_high', 'scale': 1, 'unit': '', 'pair': 3298, 'desc': 'Load power HIGH (Uint32)'},
        3298: {'name': 'box_load_power_low',  'scale': 1, 'unit': '', 'pair': 3297, 'combined_scale': 0.1, 'combined_unit': 'W', 'desc': 'Load power LOW'},
        3320: {'name': 'box_connect_flag',  'scale': 1,   'unit': '',   'desc': '0=Abnormal/absent, 1=Normal/connected'},
        3342: {'name': 'box_relay_status',  'scale': 1,   'unit': '',   'desc': '0=Not supported/comm error, 1=Open, 2=Close'},
    },
    'holding_registers': {
        0: {'name': 'on_off', 'scale': 1, 'unit': '', 'access': 'RW', 'desc': '0=Off, 1=On'},
        3: {'name': 'active_power_rate', 'scale': 1, 'unit': '%', 'access': 'RW'},

        # Safety/compliance diagnostic registers (read-only, Issue #282)
        235: {'name': 'ntognd_detect',     'scale': 1, 'unit': '', 'access': 'R', 'desc': '0=Disable, 1=Enable — NToGND detection'},
        236: {'name': 'nonstd_vac_enable', 'scale': 1, 'unit': '', 'access': 'R', 'desc': '0=Disable, 1=Grade1, 2=Grade2 — non-standard VAC'},
        237: {'name': 'enable_spec_set',   'scale': 1, 'unit': '', 'access': 'R', 'desc': 'Regional spec bitmask (Bit0=Hungary)'},
        238: {'name': 'fast_mppt_enable',  'scale': 1, 'unit': '', 'access': 'R', 'desc': '0-2 — fast MPPT (Reserved)'},

        3000: {'name': 'export_limit_failed_power_rate', 'scale': 0.1, 'unit': '%', 'access': 'RW',
               'desc': 'Fallback output power rate applied when export limitation control fails'},
    }
}

# TL-XH US 3000-10000 (US version, same registers)
TL_XH_US_3000_10000 = {
    'name': 'TL-XH US 3000-10000',
    'description': 'US single-phase hybrid inverter with battery (3-10kW)',
    'notes': 'Uses 0-124 register range. Same as TL-XH but for US market.',
    'input_registers': TL_XH_3000_10000['input_registers'].copy(),
    'holding_registers': TL_XH_3000_10000['holding_registers'].copy(),
}

# TL-XH V2.01 Protocol (legacy + VPP 2.01 registers)
TL_XH_3000_10000_V201 = {
    'name': 'TL-XH 3000-10000 (V2.01)',
    'description': 'Single-phase hybrid inverter with battery (3-10kW) and VPP Protocol V2.01',
    'notes': 'Combines legacy (0-124 range) with V2.01 (30000+ range). Overlapping values served at both addresses.',
    # Same omission as SPH-TL3's V2.01 variant, found by the same audit: the base carries
    # this flag, the variant writes its own top-level keys, and it was not repeated. Not
    # reported on this hardware - the pv1/pv2 energy registers are inherited and present,
    # so the flag does what it does on the base (#441).
    'use_mppt_energy_today': True,
    'input_registers': {
        # === Legacy REGISTERS (0-124 range) ===
        **TL_XH_3000_10000['input_registers'],

        # === V2.01 REGISTERS (31000+ range) ===

        # Status — VPP_V201_STATUS (31000–31004)
        **VPP_V201_STATUS,

        # PV strings 1 and 2 — VPP_V201_PV2_INPUT (31010–31017)
        **VPP_V201_PV2_INPUT,

        # PV string 3 + total PV power — VPP_V201_PV3_AND_TOTAL (31018–31023)
        # TL-XH is a 3-string profile at VPP level.
        **VPP_V201_PV3_AND_TOTAL,

        # AC Output (31100–31119) — TL-XH specific: no reactive power (31104–31105);
        # meter_power maps to power_to_grid; load_power maps to power_to_load.
        # SPH omits maps_to on meter_power; MIN/TL-XH both map to power_to_grid.
        31100: {'name': 'ac_voltage_vpp',      'scale': 0.1,  'unit': 'V',  'maps_to': 'ac_voltage'},
        31101: {'name': 'ac_current_vpp',      'scale': 0.1,  'unit': 'A',  'maps_to': 'ac_current'},
        31102: {'name': 'ac_power_high_vpp',   'scale': 1,    'unit': '',   'pair': 31103, 'maps_to': 'ac_power'},
        31103: {'name': 'ac_power_low_vpp',    'scale': 1,    'unit': '',   'pair': 31102,
                'combined_scale': 0.1, 'combined_unit': 'VA'},
        31106: {'name': 'ac_frequency_vpp',    'scale': 0.01, 'unit': 'Hz', 'maps_to': 'ac_frequency'},
        31112: {'name': 'meter_power_high',    'scale': 1,    'unit': '',   'pair': 31113,
                'maps_to': 'power_to_grid'},
        31113: {'name': 'meter_power_low',     'scale': 1,    'unit': '',   'pair': 31112,
                'combined_scale': 0.1, 'combined_unit': 'W', 'signed': True},
        # Energy to user today (V2.01-V2.05). Was labelled load power; see vpp_v201.py.
        31118: {'name': 'energy_to_user_today_vpp_high', 'scale': 1, 'unit': '', 'pair': 31119},
        31119: {'name': 'energy_to_user_today_vpp_low',  'scale': 1, 'unit': '', 'pair': 31118,
                'combined_scale': 0.1, 'combined_unit': 'kWh'},

        # Energy to user total / to grid today — VPP_V201_ENERGY_1P (31120–31123)
        **VPP_V201_ENERGY_1P,

        # Battery Cluster 1 (31200–31222) — TL-XH specific power layout.
        # Unlike SPH (energy counters at 31202–31209), TL-XH uses charge/discharge power here.
        # Left inline to make the family difference explicit.
        31200: {'name': 'battery_power_high', 'scale': 1, 'unit': '', 'pair': 31201},
        31201: {'name': 'battery_power_low',  'scale': 1, 'unit': '', 'pair': 31200,
                'combined_scale': 0.1, 'combined_unit': 'W', 'signed': True},
        31202: {'name': 'charge_energy_today_high', 'scale': 1, 'unit': '', 'pair': 31203,
                'desc': 'Battery charge energy today HIGH'},
        31203: {'name': 'charge_energy_today_low',  'scale': 1, 'unit': '', 'pair': 31202,
                'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'Battery charge energy today'},
        31204: {'name': 'charge_power_high', 'scale': 1, 'unit': '', 'pair': 31205,
                'desc': 'Battery charge power HIGH'},
        31205: {'name': 'charge_power_low',  'scale': 1, 'unit': '', 'pair': 31204,
                'combined_scale': 0.1, 'combined_unit': 'W', 'signed': True,
                'desc': 'Battery charge power (signed: positive=charging, negative=discharging)'},
        31206: {'name': 'discharge_energy_today_high', 'scale': 1, 'unit': '', 'pair': 31207,
                'desc': 'Battery discharge energy today HIGH'},
        31207: {'name': 'discharge_energy_today_low',  'scale': 1, 'unit': '', 'pair': 31206,
                'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'Battery discharge energy today'},
        31208: {'name': 'discharge_power_high', 'scale': 1, 'unit': '', 'pair': 31209,
                'desc': 'Battery discharge power HIGH'},
        31209: {'name': 'discharge_power_low',  'scale': 1, 'unit': '', 'pair': 31208,
                'combined_scale': 0.1, 'combined_unit': 'W', 'signed': True,
                'desc': 'Battery discharge power (signed: positive=discharging, negative=charging)'},
        31214: {'name': 'battery_voltage_vpp', 'scale': 0.1, 'unit': 'V',  'maps_to': 'battery_voltage', 'signed': True},
        31215: {'name': 'battery_current_vpp', 'scale': 0.1, 'unit': 'A',  'maps_to': 'battery_current', 'signed': True},
        31217: {'name': 'battery_soc_vpp',     'scale': 1,   'unit': '%',  'maps_to': 'battery_soc'},
        31222: {'name': 'battery_temp_vpp',    'scale': 0.1, 'unit': '°C', 'maps_to': 'battery_temp', 'signed': True},

        # Battery Cluster 2 — VPP_V201_BATTERY2 (31300–31303, 31314–31322)
        **VPP_V201_BATTERY2,
    },
    'holding_registers': {
        # === Legacy REGISTERS ===
        **TL_XH_3000_10000['holding_registers'],

        # === V2.01 REGISTERS (30000+ range) ===
        30000: {'name': 'dtc_code', 'scale': 1, 'unit': '', 'access': 'RO',
                'desc': 'Device Type Code: 4000 for TL-XH', 'default': 5100},

        # Shared holding block — VPP_V201_HOLDING_1P (30099–30109, 30114, 30200–30201)
        **VPP_V201_HOLDING_1P,
    }
}

# TL-XH US V2.01 Protocol
TL_XH_US_3000_10000_V201 = {
    'name': 'TL-XH US 3000-10000 (V2.01)',
    'description': 'US single-phase hybrid inverter with battery (3-10kW) and VPP Protocol V2.01',
    'notes': 'Combines legacy (0-124 range) with V2.01 (30000+ range). US market version.',
    'input_registers': TL_XH_3000_10000_V201['input_registers'].copy(),
    'holding_registers': TL_XH_3000_10000_V201['holding_registers'].copy(),
}
# Update DTC code for US version
TL_XH_US_3000_10000_V201['holding_registers'][30000] = {
    'name': 'dtc_code', 'scale': 1, 'unit': '', 'access': 'RO',
    'desc': 'Device Type Code: 4001 for TL-XH US', 'default': 5100
}

# MIN TL-XH Hybrid - Uses MIN 3000+ range + VPP 31200+ battery range
# This is for MIN 6000 TL-XH models that use MIN series register layout with battery support
MIN_TL_XH_3000_10000_V201 = {
    'name': 'MIN TL-XH 3000-10000 (V2.01)',
    'description': 'MIN series TL-XH hybrid with battery (3-10kW) using 3000+ and 31000+ ranges',
    'notes': 'Uses MIN 3000+ range for base sensors and VPP 31200+ range for battery. 3-6kW models have 2 PV strings, 7-10kW models have 3 PV strings. Found in MIN 6000/10000 TL-XH models with DTC 5100.',
    # TOU entities used to start disabled until a Modbus write was confirmed (#400). Now
    # confirmed: on a MIN 6000TL-XH (ALBA180101 / ZABA-0022) priority, enable and times
    # written for all nine periods from Home Assistant were read back by the Growatt
    # portal (#491). So they are created enabled, like MOD's.
    # ShinePhone "Allow Grid Charge" followed holding 3049 in both states (Disabled=0,
    # Enabled=1), but a Modbus write has not yet been confirmed. Expose the control for
    # validation without enabling an untested write path for every MIN TL-XH install (#400).
    'allow_grid_charge_disabled_by_default': True,
    'input_registers': {
        # === MIN SERIES BASE RANGE (3000+) ===
        # System Status
        3000: {'name': 'inverter_status', 'scale': 1, 'unit': '', 'desc': '0=Waiting, 1=Normal, 3=Fault'},

        # PV Total Power (32-bit)
        3001: {'name': 'pv_total_power_high', 'scale': 1, 'unit': '', 'desc': 'Total PV power HIGH word', 'pair': 3002},
        3002: {'name': 'pv_total_power_low', 'scale': 1, 'unit': '', 'desc': 'Total PV power LOW word', 'pair': 3001, 'combined_scale': 0.1, 'combined_unit': 'W'},

        # PV String 1
        3003: {'name': 'pv1_voltage', 'scale': 0.1, 'unit': 'V', 'desc': 'PV1 DC voltage'},
        3004: {'name': 'pv1_current', 'scale': 0.1, 'unit': 'A', 'desc': 'PV1 DC current'},
        3005: {'name': 'pv1_power_high', 'scale': 1, 'unit': '', 'desc': 'PV1 power HIGH word', 'pair': 3006},
        3006: {'name': 'pv1_power_low', 'scale': 1, 'unit': '', 'desc': 'PV1 power LOW word', 'pair': 3005, 'combined_scale': 0.1, 'combined_unit': 'W'},

        # PV String 2
        3007: {'name': 'pv2_voltage', 'scale': 0.1, 'unit': 'V', 'desc': 'PV2 DC voltage'},
        3008: {'name': 'pv2_current', 'scale': 0.1, 'unit': 'A', 'desc': 'PV2 DC current'},
        3009: {'name': 'pv2_power_high', 'scale': 1, 'unit': '', 'desc': 'PV2 power HIGH word', 'pair': 3010},
        3010: {'name': 'pv2_power_low', 'scale': 1, 'unit': '', 'desc': 'PV2 power LOW word', 'pair': 3009, 'combined_scale': 0.1, 'combined_unit': 'W'},

        # PV String 3 (7-10kW models only)
        3011: {'name': 'pv3_voltage', 'scale': 0.1, 'unit': 'V', 'desc': 'PV3 DC voltage'},
        3012: {'name': 'pv3_current', 'scale': 0.1, 'unit': 'A', 'desc': 'PV3 DC current'},
        3013: {'name': 'pv3_power_high', 'scale': 1, 'unit': '', 'desc': 'PV3 power HIGH word', 'pair': 3014},
        3014: {'name': 'pv3_power_low', 'scale': 1, 'unit': '', 'desc': 'PV3 power LOW word', 'pair': 3013, 'combined_scale': 0.1, 'combined_unit': 'W'},

        # AC Output
        3025: {'name': 'ac_frequency', 'scale': 0.01, 'unit': 'Hz', 'desc': 'AC frequency'},
        3026: {'name': 'ac_voltage', 'scale': 0.1, 'unit': 'V', 'desc': 'AC voltage'},
        3027: {'name': 'ac_current', 'scale': 0.1, 'unit': 'A', 'desc': 'AC current'},
        3028: {'name': 'ac_power_high', 'scale': 1, 'unit': '', 'desc': 'AC power HIGH', 'pair': 3029},
        3029: {'name': 'ac_power_low', 'scale': 1, 'unit': '', 'desc': 'AC power LOW', 'pair': 3028, 'combined_scale': 0.1, 'combined_unit': 'VA'},

        # Power Flow (signed for import/export)
        3041: {'name': 'power_to_user_high', 'scale': 1, 'unit': '', 'desc': 'Forward power HIGH', 'pair': 3042},
        3042: {'name': 'power_to_user_low', 'scale': 1, 'unit': '', 'desc': 'Forward power LOW', 'pair': 3041, 'combined_scale': 0.1, 'combined_unit': 'W'},
        3043: {'name': 'power_to_grid_high', 'scale': 1, 'unit': '', 'desc': 'Grid power HIGH (signed)', 'pair': 3044},
        3044: {'name': 'power_to_grid_low', 'scale': 1, 'unit': '', 'desc': 'Grid power LOW (signed)', 'pair': 3043, 'combined_scale': 0.1, 'combined_unit': 'W', 'signed': True},
        3045: {'name': 'power_to_load_high', 'scale': 1, 'unit': '', 'desc': 'Load power HIGH', 'pair': 3046},
        3046: {'name': 'power_to_load_low', 'scale': 1, 'unit': '', 'desc': 'Load power LOW', 'pair': 3045, 'combined_scale': 0.1, 'combined_unit': 'W'},

        # Energy Today (32-bit)
        3049: {'name': 'energy_today_high', 'scale': 1, 'unit': '', 'desc': 'Today energy HIGH', 'pair': 3050},
        3050: {'name': 'energy_today_low', 'scale': 1, 'unit': '', 'desc': 'Today energy LOW', 'pair': 3049, 'combined_scale': 0.1, 'combined_unit': 'kWh'},

        # Energy Total (32-bit) — Eac: total AC output energy (includes battery discharge on hybrids)
        3051: {'name': 'energy_total_high', 'scale': 1, 'unit': '', 'desc': 'Total energy HIGH', 'pair': 3052},
        3052: {'name': 'energy_total_low', 'scale': 1, 'unit': '', 'desc': 'Total energy LOW', 'pair': 3051, 'combined_scale': 0.1, 'combined_unit': 'kWh'},

        # PV Energy Total (32-bit) — Epv: pure DC solar input energy (unaffected by battery discharge)
        # Primary source: 3053/3054 (matches MIN grid-tied 3000-range layout).
        # Some hardware variants return 0 here and report valid data at legacy regs 91/92 instead.
        # growatt_modbus.py falls back to pv_energy_total_legacy_low (reg 92) when this reads 0.
        3053: {'name': 'pv_energy_total_high', 'scale': 1, 'unit': '', 'pair': 3054, 'desc': 'Total PV DC energy HIGH (Epv_total — solar only, unaffected by battery discharge)'},
        3054: {'name': 'pv_energy_total_low', 'scale': 1, 'unit': '', 'pair': 3053, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'Total PV DC energy LOW'},

        # PV Energy Total legacy fallback (32-bit) — reg 91/92 (same layout as TL-XH 0-124 range)
        # Used by growatt_modbus.py when 3053/3054 returns 0 (firmware variant difference).
        91: {'name': 'pv_energy_total_legacy_high', 'scale': 1, 'unit': '', 'pair': 92, 'desc': 'PV energy total legacy HIGH (fallback when 3053/3054 = 0)'},
        92: {'name': 'pv_energy_total_legacy_low', 'scale': 1, 'unit': '', 'pair': 91, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'PV energy total legacy LOW (fallback when 3053/3054 = 0)'},

        # Energy Breakdown
        3067: {'name': 'energy_to_user_today_high', 'scale': 1, 'unit': '', 'pair': 3068},
        3068: {'name': 'energy_to_user_today_low', 'scale': 1, 'unit': '', 'pair': 3067, 'combined_scale': 0.1, 'combined_unit': 'kWh'},
        3069: {'name': 'energy_to_user_total_high', 'scale': 1, 'unit': '', 'pair': 3070},
        3070: {'name': 'energy_to_user_total_low', 'scale': 1, 'unit': '', 'pair': 3069, 'combined_scale': 0.1, 'combined_unit': 'kWh'},
        3071: {'name': 'energy_to_grid_today_high', 'scale': 1, 'unit': '', 'pair': 3072},
        3072: {'name': 'energy_to_grid_today_low', 'scale': 1, 'unit': '', 'pair': 3071, 'combined_scale': 0.1, 'combined_unit': 'kWh'},
        3073: {'name': 'energy_to_grid_total_high', 'scale': 1, 'unit': '', 'pair': 3074},
        3074: {'name': 'energy_to_grid_total_low', 'scale': 1, 'unit': '', 'pair': 3073, 'combined_scale': 0.1, 'combined_unit': 'kWh'},
        3075: {'name': 'load_energy_today_high', 'scale': 1, 'unit': '', 'pair': 3076},
        3076: {'name': 'load_energy_today_low', 'scale': 1, 'unit': '', 'pair': 3075, 'combined_scale': 0.1, 'combined_unit': 'kWh'},
        3077: {'name': 'load_energy_total_high', 'scale': 1, 'unit': '', 'pair': 3078},
        3078: {'name': 'load_energy_total_low', 'scale': 1, 'unit': '', 'pair': 3077, 'combined_scale': 0.1, 'combined_unit': 'kWh'},

        # Diagnostics
        3086: {'name': 'derating_mode', 'scale': 1, 'unit': '', 'desc': 'Derating status'},
        # Safety measurements: PV insulation resistance, DC injection and leakage current.
        # INPUT 200-205 (FC04). Holding 201/202/203 at the same addresses are PID working
        # mode, PID on/off and PID voltage - WRITE registers for a completely different
        # subsystem.
        #
        # These were read from input 3087-3091 until #404, and that mapping was NOT a
        # guess: V1.39 documents input 3087-3091 as ISO/DCI_R/DCI_S/DCI_T/GFCI with the
        # same scales. Whether a device honours it depends on the firmware.
        #
        # Four scans show that block echoing SERIAL-NUMBER text instead: 22616 is 0x5858,
        # ASCII "XX", three different quantities reading the same value, and the same values
        # coming back from the holding space, where V1.39 documents 3087-3092 as Serial
        # Number 1-6. So an insulation resistance of 2261.6 kOhm was being published from
        # serial-number characters.
        #
        # But a MOD 10KTL3-XH on DTC 5400 / DN1.0 / V2.02 returns LIVE measurements from
        # 3087-3091 - the same values as 200-205, DCI drifting together across paired reads.
        # An earlier version of this note claimed no device honoured the block; that was four
        # devices, not the family, and it was wrong.
        #
        # 200-205 is mapped because it works on both kinds of firmware. Note the two blocks
        # are NOT one offset by a constant: GFCI is the fifth word of the old block (3091)
        # and the sixth of the new (205), with 204 constant at 0 in between (#404).
        #
        # 200-205 move between scans the way a measurement does, and the mapping is
        # confirmed from outside this project: Growatt's own app shows `Gfci(mA)` and
        # `Iso(KOhm)` beside the values our scan reads from 205 and 200 (#404).
        200: {'name': 'pv_iso', 'scale': 1, 'unit': 'kΩ', 'desc': 'PVISO - PV insulation resistance'},
        201: {'name': 'dci_r', 'scale': 0.1, 'unit': 'mA', 'desc': 'R_DCI - DC injection, R phase'},
        205: {'name': 'gfci', 'scale': 1, 'unit': 'mA', 'desc': 'GFCI - residual/leakage current'},
        3092: {'name': 'bus_voltage', 'scale': 0.1, 'unit': 'V', 'desc': 'DC bus voltage'},

        # Temperatures
        3093: {'name': 'inverter_temp', 'scale': 0.1, 'unit': '°C', 'desc': 'Inverter temperature', 'signed': True},
        3094: {'name': 'ipm_temp', 'scale': 0.1, 'unit': '°C', 'desc': 'IPM temperature', 'signed': True},
        97: {'name': 'boost_temp', 'scale': 0.1, 'unit': '°C', 'desc': 'Boost temperature (at register 97, not 3095)', 'signed': True},

        # Fault Codes
        3105: {'name': 'fault_code', 'scale': 1, 'unit': '', 'desc': 'Main fault code'},
        3106: {'name': 'warning_code', 'scale': 1, 'unit': '', 'desc': 'Main warning code'},

        # (Register 3136 was also defined here as 'battery_bms_temp'. It is the low word
        # of the AC charge energy total pair 3135/3136, defined further down and confirmed
        # against a real reading — the same correction mod.py records at its register 3135.
        # Being a duplicate key in the same dict, the later definition always won, so
        # 'battery_bms_temp' never existed at runtime: no sensor, no dataclass field, no
        # way to notice. Removed. tests/test_profile_integrity.py now fails on duplicate
        # register keys so a shadowed mapping can't hide again.)

        # === BATTERY STATE REGISTERS (3169-3176) - PRIMARY for MIN TL-XH ===
        # MIN TL-XH uses 3000+ range for battery state (not VPP 31200+ range)
        # Similar to MOD series layout
        3169: {'name': 'battery_voltage', 'scale': 0.01, 'unit': 'V', 'desc': 'Battery voltage (primary source for MIN TL-XH)'},
        3170: {'name': 'battery_current', 'scale': 0.1, 'unit': 'A', 'signed': True, 'desc': 'Battery current (primary source for MIN TL-XH)'},
        3171: {'name': 'battery_soc', 'scale': 1, 'unit': '%', 'desc': 'Battery SOC (primary source for MIN TL-XH)'},
        # UNVERIFIED on TL-XH. On MOD/MID this same address is Bdc1Temp1 — the DC-DC
        # converter stage, not the battery — confirmed against ShineApp in #362, where it
        # read ~52 °C on cabinets that were cool to the touch. Same address, same protocol
        # generation, so this is very likely the same thing here.
        #
        # Deliberately left as battery_temp: no TL-XH owner has compared it against the
        # BMS reading, and changing it on another model's evidence is the overreach that
        # #362 nearly caused. To settle it, compare this against the battery temperature
        # in ShineApp at the same minute — an exact match to Bdc1Temp1 confirms the rename.
        3176: {'name': 'battery_temp', 'scale': 0.1, 'unit': '°C', 'signed': True, 'desc': 'Battery temperature (primary source for MIN TL-XH) — see note above, likely Bdc1Temp1'},

        # === BATTERY ENERGY REGISTERS (3125-3136) ===
        # Battery energy today/total in fallback 3000 range (same layout as MOD series)
        # These are fallback registers when VPP 31200+ is not available
        3125: {'name': 'discharge_energy_today_high', 'scale': 1, 'unit': '', 'pair': 3126, 'desc': 'Battery discharge energy today HIGH (fallback range)'},
        3126: {'name': 'discharge_energy_today_low', 'scale': 1, 'unit': '', 'pair': 3125, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'Battery discharge energy today (fallback range)'},
        3127: {'name': 'discharge_energy_total_high', 'scale': 1, 'unit': '', 'pair': 3128, 'desc': 'Battery discharge energy total HIGH (confirmed: 481.5 kWh)'},
        3128: {'name': 'discharge_energy_total_low', 'scale': 1, 'unit': '', 'pair': 3127, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'Battery discharge energy total'},
        3129: {'name': 'charge_energy_today_high', 'scale': 1, 'unit': '', 'pair': 3130, 'desc': 'Battery charge energy today HIGH (fallback range)'},
        3130: {'name': 'charge_energy_today_low', 'scale': 1, 'unit': '', 'pair': 3129, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'Battery charge energy today (fallback range)'},
        3131: {'name': 'charge_energy_total_high', 'scale': 1, 'unit': '', 'pair': 3132, 'desc': 'Battery charge energy total HIGH (confirmed: 528.9 kWh)'},
        3132: {'name': 'charge_energy_total_low', 'scale': 1, 'unit': '', 'pair': 3131, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'Battery charge energy total'},
        3133: {'name': 'ac_charge_energy_today_high', 'scale': 1, 'unit': '', 'pair': 3134, 'desc': 'AC (grid→battery) charge energy today HIGH'},
        3134: {'name': 'ac_charge_energy_today_low', 'scale': 1, 'unit': '', 'pair': 3133, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'AC (grid→battery) charge energy today'},
        3135: {'name': 'ac_charge_energy_total_high', 'scale': 1, 'unit': '', 'pair': 3136, 'desc': 'AC (grid→battery) charge energy total HIGH (confirmed: 37.4 kWh)'},
        3136: {'name': 'ac_charge_energy_total_low', 'scale': 1, 'unit': '', 'pair': 3135, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'AC (grid→battery) charge energy total'},

        # === BATTERY POWER REGISTERS (3178-3181) ===
        # Some TL-XH models provide unsigned battery power in addition to VPP 31200+ signed power
        # These are fallback registers when VPP 31200+ is not available
        3178: {'name': 'discharge_power_high', 'scale': 1, 'unit': '', 'pair': 3179, 'desc': 'Battery discharge power HIGH (unsigned)'},
        3179: {'name': 'discharge_power_low', 'scale': 1, 'unit': '', 'pair': 3178, 'combined_scale': 0.1, 'combined_unit': 'W', 'desc': 'Battery discharge power (unsigned, positive=discharge)'},
        3180: {'name': 'charge_power_high', 'scale': 1, 'unit': '', 'pair': 3181, 'desc': 'Battery charge power HIGH (unsigned)'},
        3181: {'name': 'charge_power_low', 'scale': 1, 'unit': '', 'pair': 3180, 'combined_scale': 0.1, 'combined_unit': 'W', 'desc': 'Battery charge power (unsigned, positive=charge)'},

        # === VPP V2.01 BATTERY RANGE (31000+) ===

        # Status — VPP_V201_STATUS (31000–31004)
        **VPP_V201_STATUS,

        # Battery Cluster 1 State
        # Per VPP Protocol V2.01: 31200-31201 is signed battery power (positive=charge, negative=discharge)
        31200: {'name': 'battery_power_high', 'scale': 1, 'unit': '', 'pair': 31201},
        31201: {'name': 'battery_power_low',  'scale': 1, 'unit': '', 'pair': 31200, 'combined_scale': 0.1, 'combined_unit': 'W', 'signed': True},
        # VPP V2.01 Battery Energy and Power registers (validated from real-world register scans)
        31202: {'name': 'charge_energy_today_high', 'scale': 1, 'unit': '', 'pair': 31203, 'desc': 'Battery charge energy today HIGH'},
        31203: {'name': 'charge_energy_today_low',  'scale': 1, 'unit': '', 'pair': 31202, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'Battery charge energy today'},
        31204: {'name': 'charge_power_high', 'scale': 1, 'unit': '', 'pair': 31205, 'desc': 'Battery charge power HIGH'},
        31205: {'name': 'charge_power_low',  'scale': 1, 'unit': '', 'pair': 31204, 'combined_scale': 0.1, 'combined_unit': 'W', 'signed': True, 'desc': 'Battery charge power (signed: positive=charging, negative=discharging)'},
        31206: {'name': 'discharge_energy_today_high', 'scale': 1, 'unit': '', 'pair': 31207, 'desc': 'Battery discharge energy today HIGH'},
        31207: {'name': 'discharge_energy_today_low',  'scale': 1, 'unit': '', 'pair': 31206, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'Battery discharge energy today'},
        31208: {'name': 'discharge_power_high', 'scale': 1, 'unit': '', 'pair': 31209, 'desc': 'Battery discharge power HIGH'},
        31209: {'name': 'discharge_power_low',  'scale': 1, 'unit': '', 'pair': 31208, 'combined_scale': 0.1, 'combined_unit': 'W', 'signed': True, 'desc': 'Battery discharge power (signed: positive=discharging, negative=charging)'},
        31214: {'name': 'battery_voltage_vpp', 'scale': 0.1, 'unit': 'V',  'signed': True, 'desc': 'Battery voltage (VPP range - not used on MIN TL-XH, use 3169 instead)'},
        31215: {'name': 'battery_current_vpp', 'scale': 0.1, 'unit': 'A',  'signed': True, 'desc': 'Battery current (VPP range - not used on MIN TL-XH, use 3170 instead)'},
        31217: {'name': 'battery_soc_vpp',     'scale': 1,   'unit': '%',  'desc': 'Battery SOC (VPP range - not used on MIN TL-XH, use 3171 instead)'},
        31222: {'name': 'battery_temp_vpp',    'scale': 0.1, 'unit': '°C', 'signed': True, 'desc': 'Battery temp (VPP range - not used on MIN TL-XH, use 3176 instead)'},

        # Battery power (calculated from charge/discharge)
        31220: {'name': 'battery_power', 'scale': 1, 'unit': 'W', 'desc': 'Battery power (positive=discharge, negative=charge)', 'signed': True},

        # Battery pack description (VPP V2.01). Read on a MIN 4200TL-XH with two APX modules
        # as 1 / 2 / 512 / 1000 - one cluster of two modules, 51.2 V and 100.0 Ah each at the
        # documented 0.1 scaling (#460). Describes the pack, not the brand: nothing in the
        # protocol names the battery maker.
        31225: {'name': 'battery_cluster_sum', 'scale': 1, 'unit': '', 'desc': 'Number of battery clusters'},
        31226: {'name': 'battery_module_number', 'scale': 1, 'unit': '', 'desc': 'Battery modules per cluster'},
        31227: {'name': 'battery_module_rated_voltage', 'scale': 0.1, 'unit': 'V', 'desc': 'Module rated voltage'},
        31228: {'name': 'battery_module_rated_capacity', 'scale': 0.1, 'unit': 'Ah', 'desc': 'Module rated capacity'},

        # Battery Cluster 2 — VPP_V201_BATTERY2 (31300–31303, 31314–31322)
        **VPP_V201_BATTERY2,

        # Backup Box (Growatt SYN backup box, RS485 at regs 3250-3374)
        # Gate: reg 3320 (box_connect_flag) = 1 means backup box is present and communicating.
        3281: {'name': 'box_bypass_status', 'scale': 1,   'unit': '',   'desc': '0=Off, 1=On'},
        3282: {'name': 'box_work_mode',     'scale': 1,   'unit': '',   'desc': '0=Offgrid, 1=Ongrid, 2=Generator'},
        3284: {'name': 'box_error_code',    'scale': 1,   'unit': '',   'desc': 'Error code (700-800 range)'},
        3285: {'name': 'box_warning_code',  'scale': 1,   'unit': '',   'desc': 'Warning code (700-800 range)'},
        3286: {'name': 'box_temperature',   'scale': 1,   'unit': '°C', 'signed': True, 'desc': 'NTC temperature, Int8, -40 to 100°C'},
        3287: {'name': 'box_grid_voltage',  'scale': 0.1, 'unit': 'V',  'desc': 'Grid voltage'},
        3289: {'name': 'box_grid_power_high', 'scale': 1, 'unit': '', 'pair': 3290, 'signed': True, 'desc': 'Grid power HIGH (Int32, positive=import)'},
        3290: {'name': 'box_grid_power_low',  'scale': 1, 'unit': '', 'pair': 3289, 'combined_scale': 0.1, 'combined_unit': 'W', 'signed': True, 'desc': 'Grid power LOW'},
        3297: {'name': 'box_load_power_high', 'scale': 1, 'unit': '', 'pair': 3298, 'desc': 'Load power HIGH (Uint32)'},
        3298: {'name': 'box_load_power_low',  'scale': 1, 'unit': '', 'pair': 3297, 'combined_scale': 0.1, 'combined_unit': 'W', 'desc': 'Load power LOW'},
        3320: {'name': 'box_connect_flag',  'scale': 1,   'unit': '',   'desc': '0=Abnormal/absent, 1=Normal/connected'},
        3342: {'name': 'box_relay_status',  'scale': 1,   'unit': '',   'desc': '0=Not supported/comm error, 1=Open, 2=Close'},
    },
    'holding_registers': {
        0: {'name': 'on_off', 'scale': 1, 'unit': '', 'access': 'RW', 'desc': '0=Off, 1=On'},
        3: {'name': 'active_power_rate', 'scale': 1, 'unit': '%', 'access': 'RW', 'desc': 'Max output power %'},
        30: {'name': 'modbus_address', 'scale': 1, 'unit': '', 'access': 'RW', 'desc': 'Modbus address 1-254'},

        # VPP V2.01 registers
        # protocol_version default=0: MIN TL-XH may report 0 (not 201) depending on firmware.
        # Left inline rather than using VPP_V201_HOLDING_1P to preserve this override.
        30000: {'name': 'dtc_code',          'scale': 1,   'unit': '', 'access': 'RO', 'desc': 'Device Type Code: 5100 for MIN TL-XH', 'default': 5100},
        30099: {'name': 'protocol_version',  'scale': 1,   'unit': '', 'access': 'RO', 'desc': 'VPP Protocol version (may be 0 or 201)', 'default': 0},
        30100: {'name': 'control_authority', 'scale': 1,   'unit': '', 'access': 'RW'},
        30101: {'name': 'remote_onoff',      'scale': 1,   'unit': '', 'access': 'RW', 'maps_to': 'on_off'},
        30114: {'name': 'active_power_rate_vpp', 'scale': 0.1, 'unit': '%', 'access': 'RW', 'maps_to': 'active_power_rate'},
        30200: {'name': 'export_limit_enable',     'scale': 1,   'unit': '', 'access': 'RW'},
        30201: {'name': 'export_limit_power_rate', 'scale': 0.1, 'unit': '%', 'access': 'RW'},

        # EMS controls — Priority mode and Battery First / Grid First power and SOC limits (V1.39, Issues #311)
        # Register 3018: hardware-confirmed on MIN 4200TL-XH (0=Load First, 2=Battery First, 3=Grid First)
        #
        # maps_to feeds profile_register_names() (#448) so diagnostics correctly lists
        # priority_mode as a name this profile actually backs. It does not by itself
        # populate the generic sensor - growatt_modbus.py translates the raw value into
        # data.priority_mode explicitly, because the two registers use different numeric
        # encodings for the same three states (#400).
        3018: {'name': 'tl_xh_priority_mode', 'maps_to': 'priority_mode',
               'scale': 1, 'unit': '', 'access': 'RW',
               'desc': 'Priority mode (0=Load First, 2=Battery First, 3=Grid First — hardware confirmed MIN TL-XH)'},
        # TOU periods 1-9 - V1.39 "Time 1-9 (xh)", 3038-3045 and 3050-3059. Same packing as
        # MOD TL3-XH: start = bit15 enable, bits13-14 priority (0 Load, 1 Battery, 2 Grid),
        # bits8-12 hour, bits0-7 minute; end = hour << 8 | minute.
        #
        # Decoding confirmed on a MIN 4200TL-XH (#400): period 1 set in ShinePhone as Battery
        # First 00:00-07:00 read 3038 = 40960 (0xA000) and 3039 = 1792 (0x0700), and moving
        # the end to 07:01 and 07:02 read back 1793 and 1794. Writes from Home Assistant
        # were confirmed through the Growatt portal on a MIN 6000TL-XH (#491).
        3038: {'name': 'mod_tou_1_start', 'scale': 1, 'unit': '', 'access': 'RW'},
        3039: {'name': 'mod_tou_1_end',   'scale': 1, 'unit': '', 'access': 'RW'},
        3040: {'name': 'mod_tou_2_start', 'scale': 1, 'unit': '', 'access': 'RW'},
        3041: {'name': 'mod_tou_2_end',   'scale': 1, 'unit': '', 'access': 'RW'},
        3042: {'name': 'mod_tou_3_start', 'scale': 1, 'unit': '', 'access': 'RW'},
        3043: {'name': 'mod_tou_3_end',   'scale': 1, 'unit': '', 'access': 'RW'},
        3044: {'name': 'mod_tou_4_start', 'scale': 1, 'unit': '', 'access': 'RW'},
        3045: {'name': 'mod_tou_4_end',   'scale': 1, 'unit': '', 'access': 'RW'},
        # ShinePhone Allow Grid Charge tracked direct holding reads on this MIN TL-XH:
        # Disabled returned 0 and Enabled returned 1. Writing still needs a round-trip (#400).
        3049: {'name': 'allow_grid_charge', 'scale': 1, 'unit': '', 'access': 'RW',
               'desc': 'Allow charging from the grid (read mapping confirmed on MIN TL-XH; write pending)'},
        3050: {'name': 'mod_tou_5_start', 'scale': 1, 'unit': '', 'access': 'RW'},
        3051: {'name': 'mod_tou_5_end',   'scale': 1, 'unit': '', 'access': 'RW'},
        3052: {'name': 'mod_tou_6_start', 'scale': 1, 'unit': '', 'access': 'RW'},
        3053: {'name': 'mod_tou_6_end',   'scale': 1, 'unit': '', 'access': 'RW'},
        3054: {'name': 'mod_tou_7_start', 'scale': 1, 'unit': '', 'access': 'RW'},
        3055: {'name': 'mod_tou_7_end',   'scale': 1, 'unit': '', 'access': 'RW'},
        3056: {'name': 'mod_tou_8_start', 'scale': 1, 'unit': '', 'access': 'RW'},
        3057: {'name': 'mod_tou_8_end',   'scale': 1, 'unit': '', 'access': 'RW'},
        3058: {'name': 'mod_tou_9_start', 'scale': 1, 'unit': '', 'access': 'RW'},
        3059: {'name': 'mod_tou_9_end',   'scale': 1, 'unit': '', 'access': 'RW'},
        # Live portal round-trip on a MIN 6000 TL-XH, communication processor firmware:
        # AL1.0/ALBA180101/ZABA-0022/S3EB08D00T00P0FU01M003C. The observed changed values
        # were 3036=99, 3037=11, 3047=99, 3048=96, 3067=16, 3049=1, 3311=13 (1.3 kW),
        # and 3312=85.
        # Portal labels this MIN TL-XH register "Off-grid Battery Discharge Stop SOC".
        # Live validation on MIN 6000 TL-XH read the value the portal showed (10, later 11); this is
        # distinct from 3067, the portal's on-grid discharge stop SOC.
        3036: {'name': 'grid_first_discharge_power_rate', 'scale': 1, 'unit': '%', 'access': 'RW',
               'valid_range': (0, 100),
               'desc': 'Discharge power rate when Grid First mode (portal setting, MIN TL-XH)'},
        3037: {'name': 'off_grid_discharge_stopped_soc', 'scale': 1, 'unit': '%', 'access': 'RW',
               'valid_range': (1, 100),
               'desc': 'Off-grid battery discharge stop SOC (portal mapping, live validated)'},
        3047: {'name': 'batt_first_charge_power_rate',    'scale': 1, 'unit': '%', 'access': 'RW',
               'valid_range': (1, 100), 'desc': 'Charge power rate when Battery First mode (1-100%)'},
        3048: {'name': 'batt_first_charge_stopped_soc',   'scale': 1, 'unit': '%', 'access': 'RW',
               'valid_range': (0, 100), 'desc': 'SOC to stop charging when Battery First mode is active (0-100%)'},
        30475: {'name': 'vpp_offgrid_discharge_soc', 'scale': 1, 'unit': '%', 'access': 'RW',
                'valid_range': (10, 100),
                'desc': 'Off-grid discharge stop SOC (VPP V2.01; hardware-confirmed after firmware update, #400)'},
        3067: {'name': 'grid_first_discharge_stopped_soc', 'scale': 1, 'unit': '%', 'access': 'RW',
               'valid_range': (1, 100), 'desc': 'SOC to stop discharging when Grid First mode is active (V1.39: US model / firmware ZACA-08+)'},

        # Growatt portal battery settings observed on a MIN 6000 TL-XH. H3311 is writable
        # and required by the local battery regulation; it is distinct from H3047, which is
        # the Battery First charge-rate limit.
        3311: {'name': 'ac_charge_max_power', 'scale': 0.1, 'unit': 'kW', 'access': 'RW',
               'valid_range': (0, 100),
               'desc': 'Maximum charge power from grid (portal setting; MIN TL-XH)'},
        3312: {'name': 'grid_charge_stopped_soc', 'scale': 1, 'unit': '%', 'access': 'RW',
               'valid_range': (0, 100),
               'desc': 'SOC to stop charging from the grid (portal setting; MIN TL-XH)'},

        # Safety/compliance diagnostic registers (read-only, Issue #282)
        235: {'name': 'ntognd_detect',     'scale': 1, 'unit': '', 'access': 'R', 'desc': '0=Disable, 1=Enable — NToGND detection'},
        236: {'name': 'nonstd_vac_enable', 'scale': 1, 'unit': '', 'access': 'R', 'desc': '0=Disable, 1=Grade1, 2=Grade2 — non-standard VAC'},
        237: {'name': 'enable_spec_set',   'scale': 1, 'unit': '', 'access': 'R', 'desc': 'Regional spec bitmask (Bit0=Hungary)'},
        238: {'name': 'fast_mppt_enable',  'scale': 1, 'unit': '', 'access': 'R', 'desc': '0-2 — fast MPPT (Reserved)'},
    }
}

# ============================================================================
# MIN TL-XH2 — second-generation, VPP-only (Issue #361)
# ============================================================================
#
# The TL-XH2 serves ONLY the VPP ranges. Every legacy range — base 0-124, storage
# 1000-1124 and the whole 3000+ block — returns Modbus "Illegal Function". The
# first-generation MIN_TL_XH_3000_10000_V201 profile above is therefore unusable on
# this hardware: its PV and battery sensors read from 3000-range addresses that do
# not exist, and it carries three legacy registers (91, 92, 97) that made the poll
# abort entirely before v1.1.8.
#
# Mapping verified against the Growatt portal by Richardmarkink on a MIN 4200TL-XH2
# (DTC 5100, protocol V2.01), rather than assumed from the V2.01 spec blocks:
#
#   31011 = 6.3 A   portal MPPT1 current 6.3 A
#   31013 = 6.9 A   portal MPPT2 current 6.7 A
#   31109 = 8.3 A   portal grid current L1 8.3 A
#   31214 = 404.3 V matched the app's battery voltage
#   31217 = 75 %    matched the app's battery SOC
#   31059           total PV power, confirmed on two scans an order of magnitude
#                   apart: 773.5 W vs 747 W computed, 2854.7 W vs 2843 W computed
#
# NOTE ON THE PV BLOCK: this does NOT match VPP_V201_PV2_INPUT, which defines
# 31012/31013 as PV1 power high/low. On TL-XH2 they are PV2 voltage and current.
# Unpacking that shared block here would report PV2 voltage as PV1 power — a
# plausible-looking value that would be silently wrong. Defined inline for that
# reason; do not "simplify" it back to **VPP_V201_PV2_INPUT.
#
# PV3 (31014/31015) reads zero on the 4200 because it is a two-string model. The
# 7-10 kW variants have three strings, so it is defined here rather than omitted —
# otherwise every larger unit would silently lose a string.
MIN_TL_XH2_3000_10000_V201 = {
    'name': 'MIN TL-XH2 3000-10000',
    'description': 'MIN series TL-XH2 hybrid with battery (3-10kW), VPP-only (30000+/31000+)',
    'notes': (
        'Second-generation TL-XH. Live data comes ONLY from the VPP ranges — legacy input '
        '0-124, 1000-1124 and 3000+ return Illegal Function. Legacy holding 3 (Active Power '
        'Rate) does answer and act (#524). VPP writes are refused on the SYN port and '
        'accepted on the port labelled RS485 (#524). PV block layout differs from '
        'VPP_V201_PV2_INPUT and is defined inline. Verified against the Growatt portal '
        'on a MIN 4200TL-XH2 (Issue #361).'
    ),
    # Battery power (31200-31201) is 0.1 W, confirmed twice: against voltage x current on a
    # 4200TL-XH2 (#361), and against the Growatt portal on another 4200TL-XH2 - -1473 W
    # here, 1466 W discharging there (#488). That second unit's battery current register
    # read -90.9 A at 397 V, so voltage x current is no basis for second-guessing the
    # scale on this model, and the runtime detector latched 1.0 and showed 10x (#488).
    'battery_power_scale_confirmed': True,
    # The clock lives only at 30104-30109 here - 45-51 is in the dead base range (#461).
    'clock_register': 30104,
    'input_registers': {
        # === Status (31000-31004) ===
        **VPP_V201_STATUS,

        # === PV strings — inline, NOT VPP_V201_PV2_INPUT (see note above) ===
        31010: {'name': 'pv1_voltage', 'scale': 0.1, 'unit': 'V', 'desc': 'PV1 DC voltage'},
        31011: {'name': 'pv1_current', 'scale': 0.1, 'unit': 'A', 'desc': 'PV1 DC current'},
        31012: {'name': 'pv2_voltage', 'scale': 0.1, 'unit': 'V', 'desc': 'PV2 DC voltage'},
        31013: {'name': 'pv2_current', 'scale': 0.1, 'unit': 'A', 'desc': 'PV2 DC current'},
        31014: {'name': 'pv3_voltage', 'scale': 0.1, 'unit': 'V',
                'desc': 'PV3 DC voltage (7-10kW models only; 0 on 2-string units)'},
        31015: {'name': 'pv3_current', 'scale': 0.1, 'unit': 'A',
                'desc': 'PV3 DC current (7-10kW models only; 0 on 2-string units)'},

        # === Total PV power (32-bit) ===
        # 31058 reads 0 while 31059 carries the value, consistent with a high/low pair.
        # Treated as 32-bit so output above 6.5 kW cannot overflow a single register.
        31058: {'name': 'pv_total_power_high', 'scale': 1, 'unit': '', 'pair': 31059,
                'desc': 'Total PV power HIGH word'},
        31059: {'name': 'pv_total_power_low', 'scale': 1, 'unit': '', 'pair': 31058,
                'combined_scale': 0.1, 'combined_unit': 'W',
                'desc': 'Total PV power LOW word (confirmed on two scans, Issue #361)'},

        # === AC output / grid ===
        # Active power — VPP 2.03 spec item 45. INT32 signed, 0.1 W.
        # Positive = export to grid, Negative = import from grid.
        #
        # UNCONFIRMED on the XH2 (#461): in every reading it matched the inverter's own
        # AC output (31109 x 31106), and 31112-31113 stayed 0 with a Chint meter fitted,
        # so it may be inverter output rather than grid exchange. The deciding reading -
        # battery idle, no PV, house load on - never came. Assumed below:
        #
        # On a HYBRID this is net grid exchange, not raw inverter output: the firmware
        # already subtracts battery and load. Same reasoning as the MID design note in
        # mid.py (confirmed there against the #242 scan) — the Meter Power caveat applies
        # only to grid-tied MID models with no battery, which this is not. So it maps to
        # power_to_grid rather than ac_power.
        #
        # Shipped as unsigned ac_power in v1.2.1: a negative reading surfaced as
        # 429,496,471 W, the two's-complement value read as unsigned (Issue #361).
        31100: {'name': 'power_to_grid_high', 'scale': 1, 'unit': '', 'pair': 31101,
                'desc': 'Active power HIGH (INT32 signed — net grid exchange on hybrid)'},
        31101: {'name': 'power_to_grid_low', 'scale': 1, 'unit': '', 'pair': 31100,
                'combined_scale': 0.1, 'combined_unit': 'W', 'signed': True,
                'desc': 'Active power LOW — positive=export, negative=import'},
        # Reactive power (INT32, 0.1 VAR) — deliberately NOT named ac_power.
        # mic.py and min.py currently label this pair ac_power_*_vpp with maps_to
        # ac_power, which is wrong: it is VAR, not W. Not replicated here.
        31102: {'name': 'ac_reactive_power_high', 'scale': 1, 'unit': '', 'pair': 31103,
                'desc': 'Reactive power HIGH (INT32 signed)'},
        31103: {'name': 'ac_reactive_power_low', 'scale': 1, 'unit': '', 'pair': 31102,
                'combined_scale': 0.1, 'combined_unit': 'VAR', 'signed': True,
                'desc': 'Reactive power LOW'},
        31105: {'name': 'ac_frequency', 'scale': 0.01, 'unit': 'Hz', 'desc': 'Grid frequency'},
        31106: {'name': 'ac_voltage',   'scale': 0.1,  'unit': 'V',  'desc': 'Grid voltage'},
        31109: {'name': 'ac_current',   'scale': 0.1,  'unit': 'A',  'desc': 'Grid current'},

        # Inverter temperature (#361). Every other profile reads this from the base range -
        # register 93, or 25/32/2093/3093 depending on family - but this one cannot: the
        # TL-XH2 answers Illegal Function across the whole base block, which is what opened
        # that issue. 31114 is the only source it has, so without this the profile had no
        # inverter temperature at all and correctly left the sensor out of its set.
        #
        # VPP V2.01/V2.03: "31114 Inverter temperature, RO, INT16, 0.1 degC, [-400,1250]".
        # Confirmed on hardware - a MIN 4200TL-XH2 read 339 while its app showed 33.9 degC.
        #
        # Signed because the protocol says INT16 and the documented range starts at -40 degC.
        31114: {'name': 'inverter_temp', 'scale': 0.1, 'unit': '°C', 'signed': True,
                'desc': 'Inverter temperature (VPP 31114). Only temperature source on this '
                        'profile - the base range is unimplemented on TL-XH2 hardware'},

        # === Battery (cluster 1) ===
        # Unsuffixed on purpose. The first-gen profile names these *_vpp to stop them
        # being used as fallbacks for its 3000-range battery registers. TL-XH2 has no
        # 3000 range, so these ARE the battery sensors — suffixing them here would
        # leave every battery entity empty.
        31200: {'name': 'battery_power_high', 'scale': 1, 'unit': '', 'pair': 31201},
        31201: {'name': 'battery_power_low',  'scale': 1, 'unit': '', 'pair': 31200,
                'combined_scale': 0.1, 'combined_unit': 'W', 'signed': True},
        # Energy counters. Per VPP 2.03 §2.2 rows 66-69, 31202/31204/31206/31208 are ALL
        # energy in 0.1 kWh — daily and cumulative, charge and discharge. v1.2.1 mapped
        # 31204 and 31208 as charge/discharge POWER in watts, inherited from the first-gen
        # MIN TL-XH profile. Confirmed wrong against a field scan: those registers read
        # 37.9 and 29.2, coherent as cumulative kWh on a system with 72.7 kWh lifetime
        # generation, nonsensical as 37.9 W / 29.2 W (Issue #361).
        31202: {'name': 'charge_energy_today_high', 'scale': 1, 'unit': '', 'pair': 31203},
        31203: {'name': 'charge_energy_today_low',  'scale': 1, 'unit': '', 'pair': 31202,
                'combined_scale': 0.1, 'combined_unit': 'kWh'},
        31204: {'name': 'charge_energy_total_high', 'scale': 1, 'unit': '', 'pair': 31205},
        31205: {'name': 'charge_energy_total_low',  'scale': 1, 'unit': '', 'pair': 31204,
                'combined_scale': 0.1, 'combined_unit': 'kWh',
                'desc': 'Cumulative battery charge (VPP 2.03 row 67)'},
        31206: {'name': 'discharge_energy_today_high', 'scale': 1, 'unit': '', 'pair': 31207},
        31207: {'name': 'discharge_energy_today_low',  'scale': 1, 'unit': '', 'pair': 31206,
                'combined_scale': 0.1, 'combined_unit': 'kWh'},
        31208: {'name': 'discharge_energy_total_high', 'scale': 1, 'unit': '', 'pair': 31209},
        31209: {'name': 'discharge_energy_total_low',  'scale': 1, 'unit': '', 'pair': 31208,
                'combined_scale': 0.1, 'combined_unit': 'kWh',
                'desc': 'Cumulative battery discharge (VPP 2.03 row 69)'},
        31214: {'name': 'battery_voltage', 'scale': 0.1, 'unit': 'V', 'signed': True,
                'desc': 'Battery voltage (INT16; verified against app, Issue #361)'},
        # INT32 spanning 31215-31216, NOT a single register. Read as INT16 the value sits
        # in the high word and decodes to ~0 — the same defect reported for WIT in #247,
        # where -27.4 A appeared as -0.1 A. Verified here: battery power 2012 W over
        # 403.7 V = 4.98 A, and 31216 reads 49 -> 4.9 A.
        31215: {'name': 'battery_current_high', 'scale': 1, 'unit': '', 'pair': 31216},
        31216: {'name': 'battery_current_low',  'scale': 1, 'unit': '', 'pair': 31215,
                'combined_scale': 0.1, 'combined_unit': 'A', 'signed': True,
                'desc': 'Battery current (INT32; positive=charging)'},
        31217: {'name': 'battery_soc', 'scale': 1, 'unit': '%',
                'desc': 'Battery SOC (verified against app, Issue #361)'},
        # VPP 31218, UINT8 %. Read 100 on a MIN 3000TL-XH2 with a new APX pack (#461).
        31218: {'name': 'battery_soh', 'scale': 1, 'unit': '%', 'desc': 'Battery state of health'},
        # Spec puts battery temperature at 31223, not 31222 — 31222 is the low word of the
        # reserved UINT32 at 31221 and reads 0. NOTE: 31223 also reads 0 on the MIN
        # 4200TL-XH2, while 31224 ("reserved for maximum battery temperature") reads 365
        # -> 36.5 °C. Awaiting a field comparison before preferring 31224 (Issue #361).
        31223: {'name': 'battery_temp', 'scale': 0.1, 'unit': '°C', 'signed': True,
                'desc': 'Battery temperature (VPP 2.03 row 78)'},
    },
    'holding_registers': {
        **VPP_V201_HOLDING_1P,

        # VPP writes depend on the port (#524). On a MIN 3000TL-XH2 wired to the "SYN" RJ45
        # port, writes to 30200 returned Illegal Function and 30154 refused FC 06 and FC 16.
        # Wired to the port labelled "RS485" (VPP communication), FC 06 to 30154 was
        # accepted and read back. The VPP Export Limit controls stay offered.
        #
        # 30154, static active power limitation, % of rated power, not stored. Through the
        # RS485 port it limited output only once Control Authority (30100) was 1; with
        # 30100 at 0 the written percentage was ignored (#524). Holding 3 below does not
        # answer on that port, so this is the output limit that works there.
        30154: {'name': 'static_active_power_limit', 'scale': 1, 'unit': '%', 'access': 'RW',
                'desc': 'Static active power limitation % (VPP 30154; needs 30100 = 1, #524)'},

        # V1.39 Active Power Rate: maximum output as a percent of rated power. On the same
        # MIN 3000TL-XH2, writing 10 and 20 limited AC output to that share of the 3 kW
        # rating, and the value was gone after an off/on cycle (#524). Holding 2 read 0,
        # which V1.39 says means 3-5 are not stored - the Max Output Power Rate control
        # reads it before each write (#501).
        3: {'name': 'active_power_rate', 'scale': 1, 'unit': '%', 'access': 'RW',
            'desc': 'Max output power % (V1.39 holding 3; confirmed on MIN 3000TL-XH2, #524)'},

        # Validated on a MIN 3000TL-XH2 with an APX 5.0M-B3 (#461), each by a real change,
        # a read-back and the inverter acting on it - with ShineWiFi connected and seen to
        # write nothing during the tests.
        #
        # 30405: 10 -> 20, still 20 twenty minutes later; back to 10, held.
        # 30404: 100 -> 95, still 95 more than an hour later. (A first report read as a
        # revert after six minutes; the reporter had set it back himself.)
        30404: {'name': 'vpp_charge_stop_soc', 'scale': 1, 'unit': '%', 'access': 'RW',
                'valid_range': (10, 100),
                'desc': 'Charge cut-off SOC (VPP 30404; validated on MIN TL-XH2, #461)'},
        30405: {'name': 'vpp_ongrid_discharge_soc', 'scale': 1, 'unit': '%', 'access': 'RW',
                'valid_range': (10, 100),
                'desc': 'On-grid discharge cut-off SOC (VPP 30405; validated on MIN TL-XH2, #461)'},

        # Remote power control. 30408 = 5, 30409 = 20, 30410 = 1, then 30100 = 1 and
        # 30407 = 1: the battery charged from the grid, visible on battery charge power and
        # grid import. 30407 = 0 and 30100 = 0 stopped it (#461). Mapping these is also what
        # lets the Set Battery Mode action run on this model.
        30407: {'name': 'remote_power_control_enable', 'scale': 1, 'unit': '', 'access': 'RW',
                'desc': 'Remote power control enable (0=off, 1=on). Not stored'},
        30408: {'name': 'remote_power_control_charging_time', 'scale': 1, 'unit': 'min',
                'access': 'RW', 'desc': 'Remote control duration (0=unlimited, 1-1440 min). Not stored'},
        30409: {'name': 'remote_charge_and_discharge_power', 'scale': 1, 'unit': '%',
                'access': 'RW', 'signed': True,
                'desc': 'Remote charge/discharge power (-100..100, positive=charge). Not stored'},
        30410: {'name': 'vpp_ac_charge_enable', 'scale': 1, 'unit': '', 'access': 'RW',
                'desc': 'AC charging enable (0=off, 1=PV first, 2=AC first)'},
    },
}

# Export all TL-XH profiles
TL_XH_REGISTER_MAPS = {
    'TL_XH_3000_10000': TL_XH_3000_10000,
    'TL_XH_US_3000_10000': TL_XH_US_3000_10000,
    'TL_XH_3000_10000_V201': TL_XH_3000_10000_V201,
    'TL_XH_US_3000_10000_V201': TL_XH_US_3000_10000_V201,
    'MIN_TL_XH_3000_10000_V201': MIN_TL_XH_3000_10000_V201,
    'MIN_TL_XH2_3000_10000_V201': MIN_TL_XH2_3000_10000_V201,
}
