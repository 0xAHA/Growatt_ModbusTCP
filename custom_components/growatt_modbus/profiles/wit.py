"""
WIT Series - Three-Phase Hybrid Inverters with Advanced Storage
Based on VPP (Virtual Power Plant) Modbus Protocol

IMPORTANT CONTROL MODEL DIFFERENCES:
- WIT uses VPP protocol with time-limited overrides (NOT persistent mode control like SPH/SPF)
- Register 30476 (priority_mode) is READ-ONLY - shows TOU default, cannot be changed via Modbus
- For temporary control, use VPP remote control registers (30407-30409)
- See docs/WIT_CONTROL_GUIDE.md for detailed control patterns and best practices
"""

from .vpp_v201 import VPP_V201_PV3_AND_TOTAL, VPP_V201_BATTERY2, VPP_V201_BATTERY3

# WIT 4000-15000TL3 (Three-phase hybrid with battery, 4-15kW residential)
WIT_4000_15000TL3 = {
    'name': 'WIT 4-15kW Hybrid',
    # The directional meter registers (8081-8084) are REAL on this family and are
    # the only usable source of grid direction: 428 W of import was read from
    # them on a reference unit at the same moment power_to_load (8079/8080) read
    # 0.0 despite being mapped. So the energy-balance estimate cannot run here --
    # its load term is always zero -- and a zero from the meter is a measurement
    # of a balanced site, not a gap to fill in. See _signed_grid_power().
    'grid_flow_from_meter_only': True,
    'description': 'Three-phase hybrid inverter with battery storage and UPS/EPS backup (4-15kW)',
    'notes': 'Uses 0-124, 125-249, 875-999, 8000-8124 and VPP (31000-31399) register ranges. Battery data mapped to 8000-8124 range; battery temperature seen at 31223 (VPP block). Features: UPS 10ms switching, time-of-use programming, VPP/demand management. CONTROL MODEL: VPP protocol with time-limited overrides - register 30476 is READ-ONLY. Use registers 30407-30409 for temporary control.',
    'use_mppt_energy_today': True,  # Reg 53/54 = system AC output incl. battery discharge; use per-MPPT DC sum instead
    'input_registers': {
        # ============================================================================
        # BASE RANGE 0-124: PV, AC, and System Status (same as SPH-TL3)
        # ============================================================================

        # System Status
        0: {'name': 'inverter_status', 'scale': 1, 'unit': '', 'desc': '0=Waiting, 1=Normal, 3=Fault, 5=Standby'},

        # PV Total Power (32-bit)
        1: {'name': 'pv_total_power_high', 'scale': 1, 'unit': '', 'pair': 2},
        2: {'name': 'pv_total_power_low', 'scale': 1, 'unit': '', 'pair': 1, 'combined_scale': 0.1, 'combined_unit': 'W', 'signed': True},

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

        # Output Power
        35: {'name': 'ac_power_high', 'alias': 'output_power_high', 'scale': 1, 'unit': '', 'pair': 36, 'signed': True},
        36: {'name': 'ac_power_low', 'alias': 'output_power_low', 'scale': 1, 'unit': '', 'pair': 35, 'combined_scale': 0.1, 'combined_unit': 'W', 'signed': True},

        # AC Grid Frequency
        37: {'name': 'ac_frequency', 'scale': 0.01, 'unit': 'Hz'},

        # Three-Phase AC Output - Phase R
        38: {'name': 'ac_voltage_r', 'alias': 'ac_voltage', 'scale': 0.1, 'unit': 'V', 'desc': 'Phase R voltage'},
        39: {'name': 'ac_current_r', 'alias': 'ac_current', 'scale': 0.1, 'unit': 'A', 'desc': 'Phase R current'},
        40: {'name': 'ac_power_r_high', 'scale': 1, 'unit': '', 'pair': 41, 'signed': True},
        41: {'name': 'ac_power_r_low', 'scale': 1, 'unit': '', 'pair': 40, 'combined_scale': 0.1, 'combined_unit': 'W', 'signed': True},

        # Three-Phase AC Output - Phase S
        42: {'name': 'ac_voltage_s', 'scale': 0.1, 'unit': 'V', 'desc': 'Phase S voltage'},
        43: {'name': 'ac_current_s', 'scale': 0.1, 'unit': 'A', 'desc': 'Phase S current'},
        44: {'name': 'ac_power_s_high', 'scale': 1, 'unit': '', 'pair': 45, 'signed': True},
        45: {'name': 'ac_power_s_low', 'scale': 1, 'unit': '', 'pair': 44, 'combined_scale': 0.1, 'combined_unit': 'W', 'signed': True},

        # Three-Phase AC Output - Phase T
        46: {'name': 'ac_voltage_t', 'scale': 0.1, 'unit': 'V', 'desc': 'Phase T voltage'},
        47: {'name': 'ac_current_t', 'scale': 0.1, 'unit': 'A', 'desc': 'Phase T current'},
        48: {'name': 'ac_power_t_high', 'scale': 1, 'unit': '', 'pair': 49, 'signed': True},
        49: {'name': 'ac_power_t_low', 'scale': 1, 'unit': '', 'pair': 48, 'combined_scale': 0.1, 'combined_unit': 'W', 'signed': True},

        # Line-to-Line Voltages
        50: {'name': 'line_voltage_rs', 'scale': 0.1, 'unit': 'V', 'desc': 'Line voltage R-S'},
        51: {'name': 'line_voltage_st', 'scale': 0.1, 'unit': 'V', 'desc': 'Line voltage S-T'},
        52: {'name': 'line_voltage_tr', 'scale': 0.1, 'unit': 'V', 'desc': 'Line voltage T-R'},

        # Energy - Total System Output (all sources: PV + Battery)
        # NOTE: These registers show total AC output energy, NOT PV-only
        # For PV-only energy, use pv1_energy_today + pv2_energy_today (registers 59-60, 63-64)
        53: {'name': 'energy_today_high', 'scale': 1, 'unit': '', 'pair': 54, 'desc': 'Total system AC output today HIGH (PV+Battery, NOT PV-only)'},
        54: {'name': 'energy_today_low', 'scale': 1, 'unit': '', 'pair': 53, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'Total system AC output today LOW'},
        55: {'name': 'energy_total_high', 'scale': 1, 'unit': '', 'pair': 56, 'desc': 'Total system AC output lifetime HIGH (PV+Battery, NOT PV-only)'},
        56: {'name': 'energy_total_low', 'scale': 1, 'unit': '', 'pair': 55, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'Total system AC output lifetime LOW'},

        # PV Energy - Per-MPPT (DC input from solar panels only)
        # Use these for accurate PV production tracking (Issue #146)
        59: {'name': 'pv1_energy_today_high', 'scale': 1, 'unit': '', 'pair': 60, 'desc': 'PV1 energy today HIGH (DC input)'},
        60: {'name': 'pv1_energy_today_low', 'scale': 1, 'unit': '', 'pair': 59, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'PV1 energy today LOW'},
        61: {'name': 'pv1_energy_total_high', 'scale': 1, 'unit': '', 'pair': 62, 'desc': 'PV1 DC energy total HIGH'},
        62: {'name': 'pv1_energy_total_low', 'scale': 1, 'unit': '', 'pair': 61, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'PV1 DC energy total LOW'},
        63: {'name': 'pv2_energy_today_high', 'scale': 1, 'unit': '', 'pair': 64, 'desc': 'PV2 energy today HIGH (DC input)'},
        64: {'name': 'pv2_energy_today_low', 'scale': 1, 'unit': '', 'pair': 63, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'PV2 energy today LOW'},
        65: {'name': 'pv2_energy_total_high', 'scale': 1, 'unit': '', 'pair': 66, 'desc': 'PV2 DC energy total HIGH'},
        66: {'name': 'pv2_energy_total_low', 'scale': 1, 'unit': '', 'pair': 65, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'PV2 DC energy total LOW'},

        # PV Total Energy (lifetime)
        91: {'name': 'pv_energy_total_high', 'scale': 1, 'unit': '', 'pair': 92, 'desc': 'Total PV energy lifetime HIGH (DC input from all MPPTs)'},
        92: {'name': 'pv_energy_total_low', 'scale': 1, 'unit': '', 'pair': 91, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'Total PV energy lifetime LOW'},

        # Temperatures
        93: {'name': 'inverter_temp', 'scale': 0.1, 'unit': '°C', 'signed': True},
        94: {'name': 'ipm_temp', 'scale': 0.1, 'unit': '°C', 'signed': True},
        95: {'name': 'boost_temp', 'scale': 0.1, 'unit': '°C', 'signed': True},

        # Status
        100: {'name': 'power_factor', 'scale': 1, 'unit': ''},
        # V1.39 RealOPPercent. On a WIT 15K-HU it tracked AC power / rated power at a
        # correlation of 0.9997 over 483 samples, and moved 59-68% under a fixed 68% VPP
        # setpoint - the actual output, not a copy of the setpoint (#522).
        101: {'name': 'real_output_power_percent', 'scale': 1, 'unit': '%', 'desc': 'Real output power percent (V1.39 RealOPPercent)'},
        104: {'name': 'derating_mode', 'scale': 1, 'unit': ''},
        105: {'name': 'fault_code', 'scale': 1, 'unit': ''},
        112: {'name': 'warning_code', 'scale': 1, 'unit': ''},

        # ============================================================================
        # EXTENDED RANGE 125-249: Grid Support and Advanced Features
        # ============================================================================

        # Inverter Type (ASCII string)
        125: {'name': 'inv_type_1', 'scale': 1, 'unit': '', 'desc': 'Inverter type character 1-2'},
        126: {'name': 'inv_type_2', 'scale': 1, 'unit': '', 'desc': 'Inverter type character 3-4'},
        127: {'name': 'inv_type_3', 'scale': 1, 'unit': '', 'desc': 'Inverter type character 5-6'},
        128: {'name': 'inv_type_4', 'scale': 1, 'unit': '', 'desc': 'Inverter type character 7-8'},

        # Reactive Power Control
        137: {'name': 'reactive_power_high', 'scale': 1, 'unit': '', 'pair': 138},
        138: {'name': 'reactive_power_low', 'scale': 1, 'unit': '', 'pair': 137, 'combined_scale': 0.1, 'combined_unit': 'var'},

        # Grid Support Features
        152: {'name': 'underfreq_load_start', 'scale': 0.01, 'unit': 'Hz', 'desc': 'Underfrequency load start point'},
        153: {'name': 'underfreq_load_end', 'scale': 0.01, 'unit': 'Hz', 'desc': 'Underfrequency load end point'},
        154: {'name': 'overfreq_load_start', 'scale': 0.01, 'unit': 'Hz', 'desc': 'Overfrequency load start point'},
        155: {'name': 'overfreq_load_end', 'scale': 0.01, 'unit': 'Hz', 'desc': 'Overfrequency load end point'},
        156: {'name': 'undervolt_load_start', 'scale': 0.1, 'unit': 'V', 'desc': 'Undervoltage load start point'},
        157: {'name': 'undervolt_load_end', 'scale': 0.1, 'unit': 'V', 'desc': 'Undervoltage load end point'},
        158: {'name': 'overvolt_load_start', 'scale': 0.1, 'unit': 'V', 'desc': 'Overvoltage load start point'},
        159: {'name': 'overvolt_load_end', 'scale': 0.1, 'unit': 'V', 'desc': 'Overvoltage load end point'},

        # Intelligent Control
        180: {'name': 'meter_link', 'scale': 1, 'unit': '', 'desc': '0=Missed, 1=Received'},
        181: {'name': 'optimizer_count', 'scale': 1, 'unit': '', 'desc': 'Number of optimizers connected (0-64)'},
        183: {'name': 'pv_string_scan', 'scale': 1, 'unit': '', 'desc': 'String scanning: 0=Not support, 8/16/32=Num strings'},
        184: {'name': 'bdc_parallel_num', 'scale': 1, 'unit': '', 'desc': 'Number of BDC units in parallel'},
        185: {'name': 'battery_pack_count', 'scale': 1, 'unit': '', 'desc': 'Total battery modules connected'},
        187: {'name': 'vpp_function_status', 'scale': 1, 'unit': '', 'desc': '0=Disabled, 1=Enabled'},
        188: {'name': 'datalog_server_status', 'scale': 1, 'unit': '', 'desc': '0=Connected, 1=Failed'},

        # 3000-range battery fallbacks (TL-XH/TL-X protocol, also responds on some WIT firmware)
        # Used as last-resort source when VPP register 31215 reports 0 and 8035 is unavailable.
        # Note: 3169 uses 0.01 V scale (differs from 8034's 0.1 V scale).
        3169: {'name': 'battery_voltage_3k', 'scale': 0.01, 'unit': 'V', 'desc': 'Vbat fallback (3k range, 0.01V scale)'},
        # 3170 carries the VPP sign on WIT (positive = charging), opposite to 8035 and to the
        # integration. A WIT 4-15kW (YEAA06060301) discharging at 4.2 kW read 8035 = +803,
        # 31215/31216 = -794 (VPP sign) and 3170 = -795; while charging, battery current
        # showed +159.9 A, which only 3170 could supply. Read with +0.1 it won the
        # largest-value choice on some polls and flipped battery current (#536). -0.1 puts it
        # on the same sign as the other two candidates, as 31216 already is.
        3170: {'name': 'battery_current_3k', 'scale': -0.1, 'unit': 'A', 'signed': True, 'desc': 'Ibat fallback (3k range, VPP sign: negated)'},
        3171: {'name': 'battery_soc_3k',     'scale': 1,    'unit': '%', 'desc': 'SOC fallback (3k range)'},

        # BMS "average" cell temperature (#517). On a WIT 15K-HU (DTC 5603) with two JK BMS
        # packs, CAN protocol Pylon LV, three readings at different temperatures matched the
        # midpoint of the BMS's own min and max cell temperatures within 0.1 C: 22.8 vs
        # 22.70, 21.4 vs 21.45, 23.2 vs 23.25. Battery temperature (31223) stayed frozen
        # throughout on that protocol. The maximum (3192), 3218 and 31224 sat at a stale
        # 17.1 C below the coldest cell, so only 3191 is mapped. Kept off the 29.9-50K map,
        # which spreads this block, until a unit of that family has been read.
        3191: {'name': 'bms_cell_temp_avg', 'scale': 0.1, 'unit': '°C', 'signed': True,
               'desc': 'BMS average cell temperature (midpoint of max and min cell)'},

        # Battery Range (8000-8124)
        8034: {'name': 'battery_voltage', 'scale': 0.1, 'unit': 'V'},
        8035: {'name': 'battery_current', 'scale': 0.1, 'unit': 'A', 'signed': True},

        # AC charge energy (from grid to battery) - 32-bit pairs
        8057: {'name': 'ac_charge_energy_today_high', 'scale': 1, 'unit': '', 'pair': 8058},
        8058: {'name': 'ac_charge_energy_today_low', 'scale': 1, 'unit': '', 'pair': 8057, 'combined_scale': 0.1, 'combined_unit': 'kWh'},
        8059: {'name': 'ac_charge_energy_total_high', 'scale': 1, 'unit': '', 'pair': 8060},
        8060: {'name': 'ac_charge_energy_total_low', 'scale': 1, 'unit': '', 'pair': 8059, 'combined_scale': 0.1, 'combined_unit': 'kWh'},

        8093: {'name': 'battery_soc', 'scale': 1, 'unit': '%'},
        8094: {'name': 'battery_soh', 'scale': 1, 'unit': '%'},
        8095: {'name': 'battery_voltage_bms', 'scale': 0.1, 'unit': 'V', 'desc': 'BMS reported voltage (auto-corrected for whole-volt BMS firmware)'},

        # Extra inverter output: an AC-coupled inverter on the GEN port (#503). 0 without one.
        # Signed INT32 at 0.1 W, negative while the external inverter produces: a WIT 15 HU
        # read [65535, 39483] and [65535, 37592] (-2605.3 / -2794.4 W), matching the external
        # inverter's own figure. The protocol sheet's "0.1kW" does not fit those readings.
        # Negated so the "Extra Power to Grid" sensor reads production as positive.
        8102: {'name': 'extra_power_to_grid_high', 'scale': 1, 'unit': '', 'pair': 8103},
        8103: {'name': 'extra_power_to_grid_low', 'scale': 1, 'unit': '', 'pair': 8102,
               'combined_scale': -0.1, 'combined_unit': 'W', 'signed': True},
        8104: {'name': 'extra_energy_today_high', 'scale': 1, 'unit': '', 'pair': 8105},
        8105: {'name': 'extra_energy_today_low', 'scale': 1, 'unit': '', 'pair': 8104, 'combined_scale': 0.1, 'combined_unit': 'kWh'},
        8106: {'name': 'extra_energy_total_high', 'scale': 1, 'unit': '', 'pair': 8107},
        8107: {'name': 'extra_energy_total_low', 'scale': 1, 'unit': '', 'pair': 8106, 'combined_scale': 0.1, 'combined_unit': 'kWh'},

        # ============================================================================
        # VPP SYSTEM STATUS (31000): Equipment Running Status
        # ============================================================================
        # V2.01 equipment_status — same register as MOD/SPH/MIN TL-XH VPP family.
        # 0=Standby, 1=Normal, 2=Fault, 5=On-grid, 6=On-grid (export limited),
        # 7=Off-grid/EPS, 8=Bypass. Used by grid_connection_status sensor (Issue #319).
        31000: {'name': 'equipment_status', 'scale': 1, 'unit': '', 'desc': 'Equipment running status (V2.01)'},

        # ============================================================================
        # VPP BATTERY RANGE (31200-31323): Battery Cluster Data
        # ============================================================================
        # Per VPP Protocol V2.02: Battery power and energy data

        # Battery Cluster 1 Power & Energy (31200-31213)
        # Per VPP Protocol V2.01/V2.02 Official Specification

        # 65: Charge/discharge power (INT32, signed: positive=charge, negative=discharge)
        # VPP spec: 0.1W scale (standard for most WIT inverters)
        # NOTE: Some rare WIT variants may use 1.0W scale - see v0.1.8 release notes for manual fix
        31200: {'name': 'battery_power_high', 'scale': 1, 'unit': '', 'pair': 31201},
        31201: {'name': 'battery_power_low', 'scale': 1, 'unit': '', 'pair': 31200, 'combined_scale': 0.1, 'combined_unit': 'W', 'signed': True},

        # 66: Daily charge of battery
        31202: {'name': 'charge_energy_today_high', 'scale': 1, 'unit': '', 'pair': 31203},
        31203: {'name': 'charge_energy_today_low', 'scale': 1, 'unit': '', 'pair': 31202, 'combined_scale': 0.1, 'combined_unit': 'kWh'},

        # 67: Cumulative charge of battery
        31204: {'name': 'charge_energy_total_high', 'scale': 1, 'unit': '', 'pair': 31205},
        31205: {'name': 'charge_energy_total_low', 'scale': 1, 'unit': '', 'pair': 31204, 'combined_scale': 0.1, 'combined_unit': 'kWh'},

        # 68: Daily discharge capacity of battery
        31206: {'name': 'discharge_energy_today_high', 'scale': 1, 'unit': '', 'pair': 31207},
        31207: {'name': 'discharge_energy_today_low', 'scale': 1, 'unit': '', 'pair': 31206, 'combined_scale': 0.1, 'combined_unit': 'kWh'},

        # 69: Cumulative discharge of battery
        31208: {'name': 'discharge_energy_total_high', 'scale': 1, 'unit': '', 'pair': 31209},
        31209: {'name': 'discharge_energy_total_low', 'scale': 1, 'unit': '', 'pair': 31208, 'combined_scale': 0.1, 'combined_unit': 'kWh'},

        # 70: Maximum allowable charging power of battery (this is a LIMIT, not actual power)
        # Read on a WIT 15K as 11426.4 W (#507), and on a second WIT as 7891.2 W (#226 scan).
        31210: {'name': 'battery_max_charge_power_high', 'scale': 1, 'unit': '', 'pair': 31211},
        31211: {'name': 'battery_max_charge_power_low', 'scale': 1, 'unit': '', 'pair': 31210, 'combined_scale': 0.1, 'combined_unit': 'W'},

        # 71: Maximum allowable discharge power of battery (this is a LIMIT, not actual power)
        31212: {'name': 'battery_max_discharge_power_high', 'scale': 1, 'unit': '', 'pair': 31213},
        31213: {'name': 'battery_max_discharge_power_low', 'scale': 1, 'unit': '', 'pair': 31212, 'combined_scale': 0.1, 'combined_unit': 'W'},

        # Battery Cluster 1 State (31214-31223)
        31214: {'name': 'battery_voltage_vpp', 'scale': 0.1, 'unit': 'V', 'maps_to': 'battery_voltage', 'signed': True},
        # INT32 spanning 31215-31216 (VPP spec), not a single register. Read alone, 31215 is
        # the high word: 0 while charging, 65535 (-0.1 A) while discharging - the "-0.1 A
        # under a 27-35 A discharge" of #247 and #430. Verified on a WIT 15K (#481): 31215 = 0
        # with 31216 = 466 and 664 (46.6 / 66.4 A charging) while 8035 read -37.0 / -64.9 A.
        # The VPP sign is positive = charging; the integration and 8035 use negative =
        # charging, so the combined scale is negated to keep the candidates in agreement.
        31215: {'name': 'battery_current_vpp_high', 'scale': 1, 'unit': '', 'pair': 31216},
        31216: {'name': 'battery_current_vpp_low', 'scale': 1, 'unit': '', 'pair': 31215,
                'combined_scale': -0.1, 'combined_unit': 'A', 'signed': True,
                'maps_to': 'battery_current',
                'desc': 'Battery current (VPP INT32, sign flipped to negative = charging)'},
        31217: {'name': 'battery_soc_vpp', 'scale': 1, 'unit': '%', 'maps_to': 'battery_soc'},
        31218: {'name': 'battery_soh_vpp', 'scale': 1, 'unit': '%', 'desc': 'Battery SOH from VPP cluster (V2.03)'},
        # Per VPP Protocol V2.03 - firmware variant differences observed:
        # Some WIT firmware: 31222=temp, 31223=alt_temp (e.g., linksu79's unit)
        # Other WIT firmware: 31222=max_power(?), 31223=temp (e.g., YEAa141299/ZDDa-0014)
        # We map 31223 as primary to support majority firmware, 31222 as alternative
        31222: {'name': 'battery_temp_vpp_alt', 'scale': 0.1, 'unit': '°C', 'signed': True, 'desc': 'Battery temp (some firmware variants)'},
        31223: {'name': 'battery_temp', 'scale': 0.1, 'unit': '°C', 'signed': True, 'maps_to': 'battery_temp', 'desc': 'Battery environmental temperature'},
        31224: {'name': 'battery_temp_max', 'scale': 0.1, 'unit': '°C', 'signed': True, 'desc': 'Maximum battery temperature'},
        # Battery pack description (#507). Two WIT 4-15K units read 1 cluster, 2-3 modules,
        # 51.2 V. 31228 (module rated capacity) is left out: it read 0 on both.
        31225: {'name': 'battery_cluster_sum', 'scale': 1, 'unit': '', 'desc': 'Number of battery clusters'},
        31226: {'name': 'battery_module_number', 'scale': 1, 'unit': '', 'desc': 'Battery modules per cluster'},
        31227: {'name': 'battery_module_rated_voltage', 'scale': 0.1, 'unit': 'V', 'desc': 'Module rated voltage'},

        # Power flow / consumption (8045-8086)
        8045: {'name': 'self_consumption_power_high', 'scale': 1, 'unit': '', 'pair': 8046},
        8046: {'name': 'self_consumption_power_low', 'scale': 1, 'unit': '', 'pair': 8045, 'combined_scale': 0.1, 'combined_unit': 'W'},

        8063: {'name': 'self_output_energy_today_high', 'scale': 1, 'unit': '', 'pair': 8064},
        8064: {'name': 'self_output_energy_today_low', 'scale': 1, 'unit': '', 'pair': 8063, 'combined_scale': 0.1, 'combined_unit': 'kWh'},
        8065: {'name': 'self_output_energy_total_high', 'scale': 1, 'unit': '', 'pair': 8066},
        8066: {'name': 'self_output_energy_total_low', 'scale': 1, 'unit': '', 'pair': 8065, 'combined_scale': 0.1, 'combined_unit': 'kWh'},

        8067: {'name': 'energy_to_user_today_high', 'scale': 1, 'unit': '', 'pair': 8068},
        8068: {'name': 'energy_to_user_today_low', 'scale': 1, 'unit': '', 'pair': 8067, 'combined_scale': 0.1, 'combined_unit': 'kWh'},
        8069: {'name': 'energy_to_user_total_high', 'scale': 1, 'unit': '', 'pair': 8070},
        8070: {'name': 'energy_to_user_total_low', 'scale': 1, 'unit': '', 'pair': 8069, 'combined_scale': 0.1, 'combined_unit': 'kWh'},

        8071: {'name': 'energy_to_grid_today_high', 'scale': 1, 'unit': '', 'pair': 8072},
        8072: {'name': 'energy_to_grid_today_low', 'scale': 1, 'unit': '', 'pair': 8071, 'combined_scale': 0.1, 'combined_unit': 'kWh'},
        8073: {'name': 'energy_to_grid_total_high', 'scale': 1, 'unit': '', 'pair': 8074},
        8074: {'name': 'energy_to_grid_total_low', 'scale': 1, 'unit': '', 'pair': 8073, 'combined_scale': 0.1, 'combined_unit': 'kWh'},

        # Load Energy (8075-8078)
        8075: {'name': 'load_energy_today_high', 'scale': 1, 'unit': '', 'pair': 8076},
        8076: {'name': 'load_energy_today_low', 'scale': 1, 'unit': '', 'pair': 8075, 'combined_scale': 0.1, 'combined_unit': 'kWh'},
        8077: {'name': 'load_energy_total_high', 'scale': 1, 'unit': '', 'pair': 8078},
        8078: {'name': 'load_energy_total_low', 'scale': 1, 'unit': '', 'pair': 8077, 'combined_scale': 0.1, 'combined_unit': 'kWh'},

        # Power Flow (8079-8084) - Per VPP spec terminology
        8079: {'name': 'power_to_load_high', 'scale': 1, 'unit': '', 'pair': 8080, 'desc': 'Total load power (Ptoload)'},
        8080: {'name': 'power_to_load_low', 'scale': 1, 'unit': '', 'pair': 8079, 'combined_scale': 0.1, 'combined_unit': 'W'},

        8081: {'name': 'power_to_user_high', 'scale': 1, 'unit': '', 'pair': 8082, 'desc': 'Total forward power (grid import)'},
        8082: {'name': 'power_to_user_low', 'scale': 1, 'unit': '', 'pair': 8081, 'combined_scale': 0.1, 'combined_unit': 'W'},

        8083: {'name': 'power_to_grid_high', 'scale': 1, 'unit': '', 'pair': 8084, 'desc': 'Total reverse power (grid export)'},
        8084: {'name': 'power_to_grid_low', 'scale': 1, 'unit': '', 'pair': 8083, 'combined_scale': 0.1, 'combined_unit': 'W'},

        8085: {'name': 'system_output_power_high', 'scale': 1, 'unit': '', 'pair': 8086},
        8086: {'name': 'system_output_power_low', 'scale': 1, 'unit': '', 'pair': 8085, 'combined_scale': 0.1, 'combined_unit': 'W'},

        # Battery cluster 2 (31300–31323) — commercial WIT installs can have dual stacks
        **VPP_V201_BATTERY2,
    },
    'holding_registers': {
        # ============================================================================
        # BASE RANGE 0-124: Basic Configuration
        # ============================================================================

        0: {'name': 'on_off', 'scale': 1, 'unit': '', 'access': 'RW', 'desc': '0=Off, 1=On'},
        3: {'name': 'max_output_power_rate', 'scale': 1, 'unit': '%', 'access': 'RW'},

        # Device identification
        30000: {'name': 'dtc_code', 'scale': 1, 'unit': '', 'access': 'RO', 'desc': 'Device Type Code: 5603 for WIT 4-15kW', 'default': 5603},
        30099: {'name': 'protocol_version', 'scale': 1, 'unit': '', 'access': 'RO', 'desc': 'VPP Protocol version (202 = V2.02)', 'default': 202},

        # ============================================================================
        # EXTENDED RANGE 125-249: Advanced Grid Control
        # ============================================================================

        # Reactive Power Control
        137: {'name': 'reactive_power_high', 'scale': 1, 'unit': '', 'access': 'RW', 'pair': 138},
        138: {'name': 'reactive_power_low', 'scale': 1, 'unit': '', 'access': 'RW', 'pair': 137, 'combined_scale': 0.1, 'combined_unit': 'var'},
        139: {'name': 'reactive_priority_enable', 'scale': 1, 'unit': '', 'access': 'RW', 'desc': '0=Disable, 1=Enable'},
        140: {'name': 'reactive_power_ratio', 'scale': 0.1, 'unit': '', 'access': 'RW'},
        141: {'name': 'svg_night_enable', 'scale': 1, 'unit': '', 'access': 'RW', 'desc': '0=Disable, 1=Enable'},

        # Frequency/Voltage Derating
        142: {'name': 'underfreq_upload_point', 'scale': 0.01, 'unit': 'Hz', 'access': 'RW'},
        143: {'name': 'overfreq_derate_recover', 'scale': 0.01, 'unit': 'Hz', 'access': 'RW'},
        144: {'name': 'overfreq_derate_delay', 'scale': 0.05, 'unit': 's', 'access': 'RW', 'desc': '50ms steps, 0-30000'},
        148: {'name': 'hvolt_derate_high', 'scale': 0.1, 'unit': 'V', 'access': 'RW'},
        149: {'name': 'hvolt_derate_low', 'scale': 0.1, 'unit': 'V', 'access': 'RW'},

        # Grid Support Settings
        152: {'name': 'underfreq_load_start_set', 'scale': 0.01, 'unit': 'Hz', 'access': 'RW'},
        153: {'name': 'underfreq_load_end_set', 'scale': 0.01, 'unit': 'Hz', 'access': 'RW'},
        154: {'name': 'overfreq_load_start_set', 'scale': 0.01, 'unit': 'Hz', 'access': 'RW'},
        155: {'name': 'overfreq_load_end_set', 'scale': 0.01, 'unit': 'Hz', 'access': 'RW'},
        156: {'name': 'undervolt_load_start_set', 'scale': 0.1, 'unit': 'V', 'access': 'RW'},
        157: {'name': 'undervolt_load_end_set', 'scale': 0.1, 'unit': 'V', 'access': 'RW'},
        158: {'name': 'overvolt_load_start_set', 'scale': 0.1, 'unit': 'V', 'access': 'RW'},
        159: {'name': 'overvolt_load_end_set', 'scale': 0.1, 'unit': 'V', 'access': 'RW'},

        # Intelligent Control
        180: {'name': 'meter_link_set', 'scale': 1, 'unit': '', 'access': 'RW', 'desc': '0=Missed, 1=Received'},
        181: {'name': 'optimizer_count_set', 'scale': 1, 'unit': '', 'access': 'RW', 'valid_range': (0, 64)},
        # VPP REMOTE CONTROL (WIT SPECIFIC)
        # 201 = Active power rate (%)
        # 202 = Work mode / remote command (0 standby, 1 charge, 2 discharge)
        # 203 = Export limit (W), 0 = zero export
        201: {'name': 'active_power_rate', 'scale': 1, 'unit': '%', 'access': 'W', 'valid_range': (0, 100),
              'desc': 'VPP remote active power command (percent) – requires work_mode'},
        202: {'name': 'work_mode', 'scale': 1, 'unit': '', 'access': 'W',
              'values': {0: 'Standby', 1: 'Charge', 2: 'Discharge'},
              'desc': 'VPP remote work mode / command'},
        203: {'name': 'export_limit_w', 'scale': 1, 'unit': 'W', 'access': 'W', 'valid_range': (0, 20000),
              'desc': 'Export limit in watts (0 = zero export)'},
        # Serial Number (209-223, 2 chars per register)
        209: {'name': 'serial_1_2', 'scale': 1, 'unit': '', 'access': 'R'},
        210: {'name': 'serial_3_4', 'scale': 1, 'unit': '', 'access': 'R'},
        211: {'name': 'serial_5_6', 'scale': 1, 'unit': '', 'access': 'R'},
        212: {'name': 'serial_7_8', 'scale': 1, 'unit': '', 'access': 'R'},
        213: {'name': 'serial_9_10', 'scale': 1, 'unit': '', 'access': 'R'},
        214: {'name': 'serial_11_12', 'scale': 1, 'unit': '', 'access': 'R'},
        215: {'name': 'serial_13_14', 'scale': 1, 'unit': '', 'access': 'R'},
        216: {'name': 'serial_15_16', 'scale': 1, 'unit': '', 'access': 'R'},
        217: {'name': 'serial_17_18', 'scale': 1, 'unit': '', 'access': 'R'},
        218: {'name': 'serial_19_20', 'scale': 1, 'unit': '', 'access': 'R'},

        # Energy Adjustment
        229: {'name': 'energy_adjust', 'scale': 0.1, 'unit': '%', 'access': 'RW', 'valid_range': (1, 1000)},

        # Debug Settings (230-249)
        # 230 island_disable is write-only (safety control); not exposed as sensor.
        # 235-238: Read-only diagnostic sensors (Issue #282). NOT writeable — see release notes.
        235: {'name': 'ntognd_detect',      'scale': 1, 'unit': '', 'access': 'R', 'desc': '0=Disable, 1=Enable — NToGND grounding protection detection'},
        236: {'name': 'nonstd_vac_enable',  'scale': 1, 'unit': '', 'access': 'R', 'desc': '0=Disable, 1=Grade1, 2=Grade2 — non-standard VAC enable'},
        237: {'name': 'enable_spec_set',    'scale': 1, 'unit': '', 'access': 'R', 'desc': '0=Disable, 1=Enable — appointed spec / grid-code setting'},
        238: {'name': 'fast_mppt_enable',   'scale': 1, 'unit': '', 'access': 'R', 'desc': '0=Disable, 1=Enable — fast MPPT algorithm'},

        # GEN port configuration (#503). Not in Growatt's WIT protocol: found in a ShineTools
        # disassembly and confirmed on a WIT 15K HU by switching each setting in ShineTools and
        # reading it back. Read-only on purpose. These are installation settings for what is
        # wired to the GEN port, and nothing documents what a wrong value would do.
        781: {'name': 'ac_couple_enable', 'scale': 1, 'unit': '', 'access': 'R', 'desc': '0=Off, 1=On (undocumented, #503)'},
        898: {'name': 'gen_port_device_type', 'scale': 1, 'unit': '', 'access': 'R', 'desc': '0=Generator, 1=PV Inverter, 2=Smart Load (undocumented, #503)'},

		# Grid Phase Sequence
        871: {'name': 'grid_phase_sequence', 'scale': 1, 'unit': '', 'access': 'RW', 'desc': '0=Positive, 1=Reverse'},
		
		# Parallel Enable
        874: {'name': 'parallel_enable', 'scale': 1, 'unit': '', 'access': 'RW', 'desc': '0=Disable, 1=Enable'},

        # ============================================================================
        # BUSINESS STORAGE RANGE 875-999: Advanced Battery/Storage Features
        # ============================================================================

        # Firmware Versions (ATS - Automatic Transfer Switch)
        875: {'name': 'ats_fw_build_5', 'scale': 1, 'unit': '', 'access': 'R', 'desc': 'ATS version (MB)'},
        876: {'name': 'ats_fw_build_4', 'scale': 1, 'unit': '', 'access': 'R', 'desc': 'ATS version (AA)'},
        877: {'name': 'ats_dsp1_fw_build', 'scale': 1, 'unit': '', 'access': 'R'},
        878: {'name': 'ats_dsp2_fw_build', 'scale': 1, 'unit': '', 'access': 'R'},

        # System Control
        879: {'name': 'product_set_enable', 'scale': 1, 'unit': '', 'access': 'RW', 'desc': '0=Disable, 1=Enable'},
        897: {'name': 'grid_reconnect_wait_time', 'scale': 1, 'unit': 's', 'access': 'RW', 'valid_range': (0, 65536), 'desc': 'Default 300s'},
        900: {'name': 'sts_enable', 'scale': 1, 'unit': '', 'access': 'RW', 'desc': '0=Disable, 1=Enable'},
        901: {'name': 'oil_engine_enable', 'scale': 1, 'unit': '', 'access': 'RW', 'desc': '0=Disable, 1=Enable'},

        # Operation Mode
        902: {'name': 'onoff_change_mode', 'scale': 1, 'unit': '', 'access': 'RW', 'desc': '0=-H, 1=-EP, 2=-UP',
              'values': {0: 'Hybrid (-H)', 1: 'Economy (-EP)', 2: 'UPS (-UP)'}},
        903: {'name': 'pcs_type', 'scale': 1, 'unit': '', 'access': 'RW',
              'values': {0: 'All-in-one storage', 1: 'Energy storage machine'}},

        # Battery Configuration
        904: {'name': 'battery_type', 'scale': 1, 'unit': '', 'access': 'RW',
              'values': {0: 'Direct attach', 1: 'DC-DC'}},
        905: {'name': 'ac_charge_power_rate', 'scale': 1, 'unit': '%', 'access': 'RW', 'valid_range': (0, 100)},
        906: {'name': 'battery_max_charge_voltage', 'scale': 0.1, 'unit': 'V', 'access': 'RW'},
        907: {'name': 'battery_eod_voltage', 'scale': 0.1, 'unit': 'V', 'access': 'RW', 'desc': 'End of discharge voltage'},
        910: {'name': 'battery_max_charge_current', 'scale': 0.1, 'unit': 'A', 'access': 'RW'},
        911: {'name': 'battery_max_discharge_current', 'scale': 0.1, 'unit': 'A', 'access': 'RW'},
        917: {'name': 'battery_capacity', 'scale': 1, 'unit': 'Ah', 'access': 'RW'},

        # Grid Connection Mode
        908: {'name': 'ongrid_phase_mode', 'scale': 1, 'unit': '', 'access': 'RW',
              'values': {0: '3P3W (3-phase 3-wire)', 1: '3P4W (3-phase 4-wire)'}},
        909: {'name': 'offgrid_phase_mode', 'scale': 1, 'unit': '', 'access': 'RW',
              'values': {0: '3P3W (3-phase 3-wire)', 1: '3P4W (3-phase 4-wire)'}},

        # Grid/Battery Switching
        912: {'name': 'ongrid_offgrid_mode', 'scale': 1, 'unit': '', 'access': 'RW',
              'values': {0: 'Auto', 1: 'Manual'}},
        913: {'name': 'ongrid_offgrid_set', 'scale': 1, 'unit': '', 'access': 'RW',
              'desc': 'Manual mode only', 'values': {0: 'On-grid', 1: 'Off-grid'}},
        914: {'name': 'offgrid_softstart_enable', 'scale': 1, 'unit': '', 'access': 'RW', 'desc': '0=Disable, 1=Enable'},
        915: {'name': 'offgrid_softstart_time', 'scale': 0.1, 'unit': 's', 'access': 'RW', 'valid_range': (2, 20)},

        # VPP/Power Dispatch
        918: {'name': 'vpp_enable', 'scale': 1, 'unit': '', 'access': 'RW', 'desc': '0=Disable, 1=Enable'},
        919: {'name': 'vpp_active_power_set', 'scale': 0.1, 'unit': 'kW', 'access': 'RW'},

        # Off-grid Settings
        936: {'name': 'offgrid_voltage', 'scale': 1, 'unit': '', 'access': 'RW',
              'values': {0: '220V', 1: '230V', 2: '240V', 3: '277V', 4: '127V'}},
        937: {'name': 'offgrid_frequency', 'scale': 1, 'unit': '', 'access': 'RW',
              'values': {0: '50Hz', 1: '60Hz'}},
        938: {'name': 'load_pv_inverter', 'scale': 1, 'unit': '', 'access': 'RW',
              'desc': 'PCS load port has inverter', 'values': {0: 'No', 1: 'Yes'}},
        939: {'name': 'dg_start_soc', 'scale': 1, 'unit': '%', 'access': 'RW', 'desc': 'SOC to start oil engine'},
        940: {'name': 'dg_stop_soc', 'scale': 1, 'unit': '%', 'access': 'RW', 'desc': 'SOC to stop oil engine'},

        # Demand Management
        944: {'name': 'demand_discharge_limit', 'scale': 1, 'unit': 'kW', 'access': 'RW'},
        945: {'name': 'demand_charge_limit', 'scale': 1, 'unit': 'kW', 'access': 'RW'},
        946: {'name': 'demand_manage_enable', 'scale': 1, 'unit': '', 'access': 'RW', 'desc': '0=Disable, 1=Enable'},
        947: {'name': 'power_unbalance_ctrl_enable', 'scale': 1, 'unit': '', 'access': 'RW', 'desc': '0=Disable, 1=Enable'},

        # Parallel Operation
        948: {'name': 'pcs_parallel_num', 'scale': 1, 'unit': '', 'access': 'RW'},
        973: {'name': 'parallel_enable', 'scale': 1, 'unit': '', 'access': 'RW', 'desc': '0=Disable, 1=Enable'},

        # AC Charge/Grid Control
        949: {'name': 'ac_charge_enable', 'scale': 1, 'unit': '', 'access': 'RW', 'desc': '0=Disable, 1=Enable'},
        950: {'name': 'offgrid_enable', 'scale': 1, 'unit': '', 'access': 'RW', 'desc': '0=Disable, 1=Enable'},

        # Battery SOC Limits
        951: {'name': 'battery_charge_stop_soc', 'scale': 1, 'unit': '%', 'access': 'RW', 'valid_range': (0, 100)},
        952: {'name': 'battery_discharge_stop_soc', 'scale': 1, 'unit': '%', 'access': 'RW', 'valid_range': (0, 100)},
        998: {'name': 'offgrid_discharge_stop_soc', 'scale': 1, 'unit': '%', 'access': 'RW', 'valid_range': (0, 100)},

        # Anti-backflow
        953: {'name': 'single_phase_antibackflow', 'scale': 1, 'unit': '', 'access': 'RW', 'desc': '0=Disable, 1=Enable'},

        # ============================================================================
        # TOU/OPERATING MODE CONTROL (30000+ range)
        # ============================================================================

        # VPP Remote Control Authority
        30100: {'name': 'control_authority', 'scale': 1, 'unit': '', 'access': 'RW',
                'desc': 'VPP master enable switch',
                'valid_range': (0, 1),
                'values': {
                    0: 'Disabled',
                    1: 'Enabled'
                }},

        # VPP Export Limitation Control
        # NOTE: Register 30208 (Export Limitation Protection Mode) is NOT used by:
        #   SPA 4000-10000TL3 BH-UP (DTC 3725), SPH 4000-10000TL3 BH-UP (DTC 3601),
        #   WIT 29.9-50K-XHU (DTC 5601), WIS 210K (DTC 5800)
        # Mode descriptions for reference (VPP 2.01/2.03 documentation):
        #   0: Default mode — meter disconnect limits output to Export Limitation Failure Power;
        #      output > Export Limitation Power → inverter reports error and goes off-grid
        #   1: Combine control mode — meter disconnect → error + off-grid within 5s;
        #      anti-backflow failure → off-grid after 15s
        #   2: Software control mode — meter disconnect reduces output to Failure Power in 15s;
        #      output > Export Limit → reduces to Failure Power in 15s
        #   3: Hardware control mode — meter disconnect → error + off-grid within 5s;
        #      output > Export Limit → off-grid within 5s
        # Register 30208 is not implemented here for WIT; if needed add to applicable DTC profiles only.
        30200: {'name': 'vpp_export_limit_enable', 'scale': 1, 'unit': '', 'access': 'RW',
                'desc': 'Export limitation master switch',
                'valid_range': (0, 1),
                'values': {0: 'Disabled', 1: 'Enabled'}},
        30201: {'name': 'vpp_export_limit_power_rate', 'scale': 1, 'unit': '%', 'access': 'RW',
                'signed': True, 'valid_range': (-100, 100),
                'desc': 'Export limit power rate (-100 to +100%, positive=export, negative=import, 0=zero export)'},

        # VPP Timed Charge/Discharge Override (temporary power control)
        30407: {'name': 'remote_power_control_enable', 'scale': 1, 'unit': '', 'access': 'RW',
                'desc': 'Enable timed charge/discharge power override',
                'valid_range': (0, 1),
                'values': {
                    0: 'Disabled',
                    1: 'Enabled'
                }},
        30408: {'name': 'remote_power_control_charging_time', 'scale': 1, 'unit': 'min', 'access': 'RW',
                'desc': 'Duration for remote power control (0-1440 minutes)',
                'valid_range': (0, 1440)},
        30409: {'name': 'remote_charge_and_discharge_power', 'scale': 1, 'unit': '%', 'access': 'RW',
                'desc': 'Remote charge/discharge power (-100% to +100%, negative=discharge, positive=charge)',
                'valid_range': (-100, 100),
                'signed': True},

        # ============================================================================
        # VPP EXTENDED CONTROL REGISTERS (V2.03): System Time, SOC Limits, TOU Schedule
        # Based on Growatt VPP Protocol V2.03
        # ============================================================================

        # Inverter System Time (for TOU schedule reference)
        30104: {'name': 'system_time_year', 'scale': 1, 'unit': '', 'access': 'RW', 'desc': 'Year (0-99, add 2000)'},
        30105: {'name': 'system_time_month', 'scale': 1, 'unit': '', 'access': 'RW', 'desc': 'Month (1-12)'},
        30106: {'name': 'system_time_day', 'scale': 1, 'unit': '', 'access': 'RW', 'desc': 'Day (1-31)'},
        30107: {'name': 'system_time_hour', 'scale': 1, 'unit': '', 'access': 'RW', 'desc': 'Hour (0-23)'},
        30108: {'name': 'system_time_minute', 'scale': 1, 'unit': '', 'access': 'RW', 'desc': 'Minute (0-59)'},
        30109: {'name': 'system_time_second', 'scale': 1, 'unit': '', 'access': 'RW', 'desc': 'Second (0-59)'},

        # SOC Limit Registers
        30404: {'name': 'vpp_charge_cutoff_soc', 'scale': 1, 'unit': '%', 'access': 'RW',
                'valid_range': (10, 100), 'desc': 'Stop charging when SOC reaches this %'},
        30405: {'name': 'vpp_discharge_cutoff_soc', 'scale': 1, 'unit': '%', 'access': 'RW',
                'valid_range': (10, 100), 'desc': 'Stop on-grid discharge when SOC drops to this %'},
        # NOTE: Register 30406 (Load Priority Discharge Cutoff SOC) is device-type specific.
        # Only applicable to Load-first mode (priority_mode=0) on:
        #   SPH 3000-6000TL BL (DTC 3502), SPA 3000-6000TL BL (DTC 3735),
        #   SPH (DTC 3750 variants), SPH 4000-10000TL3 BH-UP (DTC 3601)
        # This register is NOT applicable to WIT (DTC 5603) and is therefore
        # not implemented here. Add to sph/spa profiles if load-priority SOC cutoff control is needed.

        # AC Charging Enable (NOTE: May return "Illegal function" on some WIT firmware)
        30410: {'name': 'vpp_ac_charge_enable', 'scale': 1, 'unit': '', 'access': 'RW',
                'values': {0: 'Disabled', 1: 'PV priority', 2: 'AC priority'},
                'desc': 'AC charging enable - required for grid charging'},

        # TOU Schedule Configuration (VPP Protocol V2.03)
        30411: {'name': 'vpp_tou_num_periods', 'scale': 1, 'unit': '', 'access': 'RW',
                'valid_range': (0, 20), 'desc': 'Number of active TOU periods (0=self-consumption)'},

        # TOU Period Registers (30412-30471): Up to 20 periods, 3 registers each (start, end, power)
        # Period N: base + (N-1)*3 = start, base + (N-1)*3 + 1 = end, base + (N-1)*3 + 2 = power
        # Start/End in minutes since midnight (0-1439), Power in % (-100 to +100, signed)
        # CRITICAL: Periods CANNOT overlap! Use XX:59 end times with XX:00 start times.
        30412: {'name': 'vpp_tou_period1_start', 'scale': 1, 'unit': 'min', 'access': 'RW', 'desc': 'Period 1 start (minutes since midnight)'},
        30413: {'name': 'vpp_tou_period1_end', 'scale': 1, 'unit': 'min', 'access': 'RW', 'desc': 'Period 1 end (minutes since midnight)'},
        30414: {'name': 'vpp_tou_period1_power', 'scale': 1, 'unit': '%', 'access': 'RW', 'signed': True, 'desc': 'Period 1 power (+charge/-discharge)'},
        30415: {'name': 'vpp_tou_period2_start', 'scale': 1, 'unit': 'min', 'access': 'RW', 'desc': 'Period 2 start'},
        30416: {'name': 'vpp_tou_period2_end', 'scale': 1, 'unit': 'min', 'access': 'RW', 'desc': 'Period 2 end'},
        30417: {'name': 'vpp_tou_period2_power', 'scale': 1, 'unit': '%', 'access': 'RW', 'signed': True, 'desc': 'Period 2 power'},
        30418: {'name': 'vpp_tou_period3_start', 'scale': 1, 'unit': 'min', 'access': 'RW', 'desc': 'Period 3 start'},
        30419: {'name': 'vpp_tou_period3_end', 'scale': 1, 'unit': 'min', 'access': 'RW', 'desc': 'Period 3 end'},
        30420: {'name': 'vpp_tou_period3_power', 'scale': 1, 'unit': '%', 'access': 'RW', 'signed': True, 'desc': 'Period 3 power'},
        30421: {'name': 'vpp_tou_period4_start', 'scale': 1, 'unit': 'min', 'access': 'RW', 'desc': 'Period 4 start'},
        30422: {'name': 'vpp_tou_period4_end', 'scale': 1, 'unit': 'min', 'access': 'RW', 'desc': 'Period 4 end'},
        30423: {'name': 'vpp_tou_period4_power', 'scale': 1, 'unit': '%', 'access': 'RW', 'signed': True, 'desc': 'Period 4 power'},
        30424: {'name': 'vpp_tou_period5_start', 'scale': 1, 'unit': 'min', 'access': 'RW', 'desc': 'Period 5 start'},
        30425: {'name': 'vpp_tou_period5_end', 'scale': 1, 'unit': 'min', 'access': 'RW', 'desc': 'Period 5 end'},
        30426: {'name': 'vpp_tou_period5_power', 'scale': 1, 'unit': '%', 'access': 'RW', 'signed': True, 'desc': 'Period 5 power'},
        30427: {'name': 'vpp_tou_period6_start', 'scale': 1, 'unit': 'min', 'access': 'RW', 'desc': 'Period 6 start'},
        30428: {'name': 'vpp_tou_period6_end', 'scale': 1, 'unit': 'min', 'access': 'RW', 'desc': 'Period 6 end'},
        30429: {'name': 'vpp_tou_period6_power', 'scale': 1, 'unit': '%', 'access': 'RW', 'signed': True, 'desc': 'Period 6 power'},
        30430: {'name': 'vpp_tou_period7_start', 'scale': 1, 'unit': 'min', 'access': 'RW', 'desc': 'Period 7 start'},
        30431: {'name': 'vpp_tou_period7_end', 'scale': 1, 'unit': 'min', 'access': 'RW', 'desc': 'Period 7 end'},
        30432: {'name': 'vpp_tou_period7_power', 'scale': 1, 'unit': '%', 'access': 'RW', 'signed': True, 'desc': 'Period 7 power'},
        30433: {'name': 'vpp_tou_period8_start', 'scale': 1, 'unit': 'min', 'access': 'RW', 'desc': 'Period 8 start'},
        30434: {'name': 'vpp_tou_period8_end', 'scale': 1, 'unit': 'min', 'access': 'RW', 'desc': 'Period 8 end'},
        30435: {'name': 'vpp_tou_period8_power', 'scale': 1, 'unit': '%', 'access': 'RW', 'signed': True, 'desc': 'Period 8 power'},
        30436: {'name': 'vpp_tou_period9_start', 'scale': 1, 'unit': 'min', 'access': 'RW', 'desc': 'Period 9 start'},
        30437: {'name': 'vpp_tou_period9_end', 'scale': 1, 'unit': 'min', 'access': 'RW', 'desc': 'Period 9 end'},
        30438: {'name': 'vpp_tou_period9_power', 'scale': 1, 'unit': '%', 'access': 'RW', 'signed': True, 'desc': 'Period 9 power'},
        30439: {'name': 'vpp_tou_period10_start', 'scale': 1, 'unit': 'min', 'access': 'RW', 'desc': 'Period 10 start'},
        30440: {'name': 'vpp_tou_period10_end', 'scale': 1, 'unit': 'min', 'access': 'RW', 'desc': 'Period 10 end'},
        30441: {'name': 'vpp_tou_period10_power', 'scale': 1, 'unit': '%', 'access': 'RW', 'signed': True, 'desc': 'Period 10 power'},
        # Periods 11-20 follow same pattern: 30442-30471

        # Actual Control Value (Read-only feedback)
        30474: {'name': 'vpp_actual_control_value', 'scale': 1, 'unit': '%', 'access': 'RO',
                'signed': True, 'desc': 'Current charge/discharge power % being applied'},

        # Off-grid Discharge SOC Limit
        30475: {'name': 'vpp_offgrid_discharge_soc', 'scale': 1, 'unit': '%', 'access': 'RW',
                'valid_range': (10, 100), 'desc': 'Stop off-grid discharge when SOC drops to this %'},

        # Operating Mode Selection (READ-ONLY - shows default mode when no TOU period is active)
        # NOTE: WIT inverters do NOT support external mode control via Modbus.
        # This register shows the current TOU default mode but cannot be changed via Modbus.
        # For temporary overrides, use VPP remote control registers (30407-30409) instead.
        # See docs/WIT_CONTROL_GUIDE.md for details.
        30476: {'name': 'priority_mode', 'scale': 1, 'unit': '', 'access': 'R',
                'desc': 'System operating mode (READ-ONLY: TOU default / outside configured periods)',
                'valid_range': (0, 2),
                'values': {
                    0: 'Load First',
                    1: 'Battery First',
                    2: 'Grid First'
                }},

        # TOU Reset
        30477: {'name': 'vpp_tou_reset_enable', 'scale': 1, 'unit': '', 'access': 'RW',
                'values': {0: 'Normal', 1: 'Clear all periods'},
                'desc': 'Set to 1 to clear all TOU periods on next write'},

        # Time-of-Use Programming (6 time slots)
        954: {'name': 'time1_enable', 'scale': 1, 'unit': '', 'access': 'RW',
              'desc': 'Bit13-14: 0=Load first, 1=Battery first, 2=Grid first; Bit15: 0=Disable, 1=Enable'},
        955: {'name': 'time1_start', 'scale': 1, 'unit': '', 'access': 'RW', 'desc': 'Bit0-7: minutes, Bit8-12: hours'},
        956: {'name': 'time1_end', 'scale': 1, 'unit': '', 'access': 'RW', 'desc': 'Bit0-7: minutes, Bit8-12: hours'},
        957: {'name': 'time2_enable', 'scale': 1, 'unit': '', 'access': 'RW'},
        958: {'name': 'time2_start', 'scale': 1, 'unit': '', 'access': 'RW'},
        959: {'name': 'time2_end', 'scale': 1, 'unit': '', 'access': 'RW'},
        960: {'name': 'time3_enable', 'scale': 1, 'unit': '', 'access': 'RW'},
        961: {'name': 'time3_start', 'scale': 1, 'unit': '', 'access': 'RW'},
        962: {'name': 'time3_end', 'scale': 1, 'unit': '', 'access': 'RW'},
        963: {'name': 'time4_enable', 'scale': 1, 'unit': '', 'access': 'RW'},
        964: {'name': 'time4_start', 'scale': 1, 'unit': '', 'access': 'RW'},
        965: {'name': 'time4_end', 'scale': 1, 'unit': '', 'access': 'RW'},
        966: {'name': 'time5_enable', 'scale': 1, 'unit': '', 'access': 'RW'},
        967: {'name': 'time5_start', 'scale': 1, 'unit': '', 'access': 'RW'},
        968: {'name': 'time5_end', 'scale': 1, 'unit': '', 'access': 'RW'},
        969: {'name': 'time6_enable', 'scale': 1, 'unit': '', 'access': 'RW'},
        970: {'name': 'time6_start', 'scale': 1, 'unit': '', 'access': 'RW'},
        971: {'name': 'time6_end', 'scale': 1, 'unit': '', 'access': 'RW'},

        # BMS and Power Limits
        972: {'name': 'bms_enable', 'scale': 1, 'unit': '', 'access': 'RW', 'desc': '0=Disable, 1=Enable'},
        974: {'name': 'battery_charge_power_limit', 'scale': 0.1, 'unit': 'kW', 'access': 'RW'},
        975: {'name': 'battery_discharge_power_limit', 'scale': 0.1, 'unit': 'kW', 'access': 'RW'},
        976: {'name': 'ats_spec_power', 'scale': 0.01, 'unit': 'W', 'access': 'RW'},

        # System Configuration
        987: {'name': 'esp_const_nc_enable', 'scale': 1, 'unit': '', 'access': 'RW',
              'desc': 'Emergency stop config', 'values': {0: 'Valid low', 1: 'Valid high'}},

        # WIT/WIS Detection - CRITICAL for auto-detection!
        988: {'name': 'machine_type', 'scale': 1, 'unit': '', 'access': 'RW',
              'desc': 'Machine type identifier',
              'values': {0: 'WIT', 1: 'WIS'}},

        # WIS-specific Force Power Settings (990-995, only for WIS models)
        989: {'name': 'force_power_slow_change', 'scale': 1, 'unit': '', 'access': 'RW',
              'values': {0: 'Disable', 1: 'Enable'}},
        990: {'name': 'force_power_time1', 'scale': 1, 'unit': '%', 'access': 'RW', 'valid_range': (0, 100), 'desc': 'WIS only'},
        991: {'name': 'force_power_time2', 'scale': 1, 'unit': '%', 'access': 'RW', 'valid_range': (0, 100), 'desc': 'WIS only'},
        992: {'name': 'force_power_time3', 'scale': 1, 'unit': '%', 'access': 'RW', 'valid_range': (0, 100), 'desc': 'WIS only'},
        993: {'name': 'force_power_time4', 'scale': 1, 'unit': '%', 'access': 'RW', 'valid_range': (0, 100), 'desc': 'WIS only'},
        994: {'name': 'force_power_time5', 'scale': 1, 'unit': '%', 'access': 'RW', 'valid_range': (0, 100), 'desc': 'WIS only'},
        995: {'name': 'force_power_time6', 'scale': 1, 'unit': '%', 'access': 'RW', 'valid_range': (0, 100), 'desc': 'WIS only'},

        # Backup SOC
        996: {'name': 'backup_soc', 'scale': 1, 'unit': '%', 'access': 'RW', 'valid_range': (0, 100), 'desc': 'Default 50%'},
        997: {'name': 'backup_soc_enable', 'scale': 1, 'unit': '', 'access': 'RW',
              'desc': 'Backup SOC for demand management', 'values': {0: 'Disable', 1: 'Enable'}},
    }
}

# WIT 29900-50000TL3-XHU (Commercial, 4 MPPT, 3 battery channels, DTC 5601)
# Hardware confirmed from manual (Issue #338): 4 MPPT trackers (50A×4 / 40A×4 per nameplate),
# 3 battery channels at 55A each, 200-900V battery range, off-grid capable.
# Register addresses based on the universal Growatt sequential pattern (PV1@3-6, PV2@7-10,
# PV3@11-14). PV4 at 15-18 follows the same pattern — pending hardware register scan to confirm.
WIT_29900_50000TL3_XHU = {
    'name': 'WIT 29.9-50K-XHU',
    # The directional meter registers (8081-8084) are REAL on this family and are
    # the only usable source of grid direction: 428 W of import was read from
    # them on a reference unit at the same moment power_to_load (8079/8080) read
    # 0.0 despite being mapped. So the energy-balance estimate cannot run here --
    # its load term is always zero -- and a zero from the meter is a measurement
    # of a balanced site, not a gap to fill in. See _signed_grid_power().
    'grid_flow_from_meter_only': True,
    'description': 'Commercial three-phase hybrid inverter with battery, 4 MPPT, 3 battery channels (29.9-50kW)',
    'notes': 'DTC 5601. 5 variants: 29.9K/30K/36K/40K/50K-XHU. 4 MPPT × 2 strings max. 3 battery channels (55A×3). Off-grid capable. No Modbus register documentation available — PV4 addresses (15-18) are inferred from the universal sequential pattern and require confirmation via diagnostic register scan.',
    'use_mppt_energy_today': True,
    'input_registers': {
        **WIT_4000_15000TL3['input_registers'],

        # PV String 3 (registers 11-14, universal Growatt pattern — confirmed in mid, mod, sph, min)
        11: {'name': 'pv3_voltage', 'scale': 0.1, 'unit': 'V', 'desc': 'PV3 DC voltage'},
        12: {'name': 'pv3_current', 'scale': 0.1, 'unit': 'A', 'desc': 'PV3 DC current'},
        13: {'name': 'pv3_power_high', 'scale': 1, 'unit': '', 'pair': 14, 'desc': 'PV3 power HIGH word'},
        14: {'name': 'pv3_power_low', 'scale': 1, 'unit': '', 'pair': 13, 'combined_scale': 0.1, 'combined_unit': 'W'},

        # PV String 4 (registers 15-18, follows sequential pattern — pending register scan verification)
        15: {'name': 'pv4_voltage', 'scale': 0.1, 'unit': 'V', 'desc': 'PV4 DC voltage'},
        16: {'name': 'pv4_current', 'scale': 0.1, 'unit': 'A', 'desc': 'PV4 DC current'},
        17: {'name': 'pv4_power_high', 'scale': 1, 'unit': '', 'pair': 18, 'desc': 'PV4 power HIGH word'},
        18: {'name': 'pv4_power_low', 'scale': 1, 'unit': '', 'pair': 17, 'combined_scale': 0.1, 'combined_unit': 'W'},

        # PV3 energy today/total (67-70, following PV1@59-62 / PV2@63-66 pattern in WIT base profile)
        67: {'name': 'pv3_energy_today_high', 'scale': 1, 'unit': '', 'pair': 68},
        68: {'name': 'pv3_energy_today_low', 'scale': 1, 'unit': '', 'pair': 67, 'combined_scale': 0.1, 'combined_unit': 'kWh'},
        69: {'name': 'pv3_energy_total_high', 'scale': 1, 'unit': '', 'pair': 70},
        70: {'name': 'pv3_energy_total_low', 'scale': 1, 'unit': '', 'pair': 69, 'combined_scale': 0.1, 'combined_unit': 'kWh'},

        # PV4 energy today/total (71-74, following PV3 pattern above — pending verification)
        71: {'name': 'pv4_energy_today_high', 'scale': 1, 'unit': '', 'pair': 72},
        72: {'name': 'pv4_energy_today_low', 'scale': 1, 'unit': '', 'pair': 71, 'combined_scale': 0.1, 'combined_unit': 'kWh'},
        73: {'name': 'pv4_energy_total_high', 'scale': 1, 'unit': '', 'pair': 74},
        74: {'name': 'pv4_energy_total_low', 'scale': 1, 'unit': '', 'pair': 73, 'combined_scale': 0.1, 'combined_unit': 'kWh'},

        # VPP PV3 block (31018-31023): pv3_voltage/current/power via VPP range as fallback
        **VPP_V201_PV3_AND_TOTAL,

        # Battery clusters 2 and 3 (31300–31323, 31400–31423)
        # 3-channel battery: 55A×3. Gate: batteryN_voltage > 0 in reading code.
        **VPP_V201_BATTERY2,
        **VPP_V201_BATTERY3,
    },
    'holding_registers': {
        **WIT_4000_15000TL3['holding_registers'],
        # Override DTC code for this series (5601 vs base profile's 5603)
        30000: {'name': 'dtc_code', 'scale': 1, 'unit': '', 'access': 'RO', 'desc': 'Device Type Code: 5601 for WIT 29.9-50K-XHU', 'default': 5601},
    },
}

# Input 3191 was read on a WIT 15K-HU only (#517); this family has not been checked, and
# polling it here would add a block to every poll for a value no sensor of this profile
# shows.
del WIT_29900_50000TL3_XHU['input_registers'][3191]


# Export all WIT profiles
WIT_REGISTER_MAPS = {
    'WIT_4000_15000TL3': WIT_4000_15000TL3,
    'WIT_29900_50000TL3_XHU': WIT_29900_50000TL3_XHU,
}
