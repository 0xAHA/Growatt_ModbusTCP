# SPH-TL3 Series - Three-Phase Hybrid with Battery Storage
# Based on SPH-10000-TL3-BH-UP scan results
# Register scan date: 2025-10-28

from .vpp_v201 import (
    VPP_V201_STATUS, VPP_V201_PV2_INPUT, VPP_V201_PV2_TOTAL,
    VPP_V201_BATTERY2, VPP_V201_HOLDING_1P,
)
from .sph import STORAGE_AC_CHARGE_ENERGY

SPH_TL3_3000_10000 = {
    'name': 'SPH-TL3 Series 3-10kW',
    'description': 'Three-phase hybrid inverter with battery storage (3-10kW)',
    'notes': 'Uses 0-124, 1000-1124 register ranges. Three-phase with battery management.',
    'use_mppt_energy_today': True,  # Reg 53/54 = system AC output incl. battery discharge; use per-MPPT DC sum instead
    'input_registers': {
        # ============================================================================
        # BASE RANGE 0-124: PV, AC, and System Status
        # ============================================================================
        
        # System Status
        0: {'name': 'inverter_status', 'scale': 1, 'unit': '', 'desc': '0=Waiting, 1=Normal, 3=Fault, 5=Standby'},
        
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

        # PV String 3 (optional - present on models with 3 MPPT inputs)
        11: {'name': 'pv3_voltage', 'scale': 0.1, 'unit': 'V'},
        12: {'name': 'pv3_current', 'scale': 0.1, 'unit': 'A'},
        13: {'name': 'pv3_power_high', 'scale': 1, 'unit': '', 'pair': 14},
        14: {'name': 'pv3_power_low', 'scale': 1, 'unit': '', 'pair': 13, 'combined_scale': 0.1, 'combined_unit': 'W'},

        # AC Grid Frequency
        37: {'name': 'ac_frequency', 'scale': 0.01, 'unit': 'Hz'},

        # Three-Phase AC Output, registers 38-49.
        #
        # CONFIRMED ODD on three SPH 10000 TL3 BH-UP units (#442, #447, #514).
        #
        # #442 measured this block against the rest of one poll; #447, a different owner on
        # a different site, confirms the same three things in a register scan at a quite
        # different operating point:
        #
        #   1. The voltage is line-to-line, not phase. #442: 398-416 V. #447: 396-397 V while
        #      the portal's DTSU666 meter showed 230.1 / 229.3 / 229.5 V per phase. The ratio
        #      is sqrt(3). Registers 50/51/52, which V1.39 assigns to line-to-line, read 0.0
        #      on both, so their real source on this hardware is VPP 31106-31108 (below).
        #      Settled directly on #447: 38/42/46 read 404.4 / 408.0 / 391.3 V against
        #      31106/31107/31108 at 404.8 / 407.8 / 391.1 V, same instant.
        #   2. Only 40/41 is populated. 44/45 and 48/49 read a flat zero on both inverters,
        #      at idle and at 5.5 kW.
        #   3. So the three per-phase power ENTITIES are not readings at all: with S and T
        #      empty, the V x I fallback below synthesises all three - from a line-to-line
        #      voltage, which is why they come out about sqrt(3) high.
        #
        # CORRECTED 2026-09-17. This block previously said the power registers were "the
        # exact product of voltage and current, to the last digit" and therefore derived by
        # the firmware. They are not: that agreement was OUR fallback, and @acsel91
        # withdrew the observation once he had DEBUG on. The #447 figures quoted for it -
        # 3128.4 / 3159.2 / 3178.4 W summing to 9466 W - are the fallback's output, not the
        # inverter's. Anything reasoning from "the firmware computes these" is unfounded.
        #
        # DECIDED on #514, the third unit. 38/42/46 are named line_voltage_rs/st/tr here,
        # so on this (non-VPP) map they feed AC Voltage RS/ST/TR, which had no source at all.
        # The phase-voltage entities AC Voltage R/S/T and the V x I per-phase powers are
        # dropped from both SPH-TL3 sensor sets (SPH_TL3_NO_PHASE_SENSORS). No phase voltage
        # is estimated: dividing by sqrt(3) is exact only on a perfectly balanced supply.
        #
        # SPH_TL3_3000_10000_V201 puts the phase names back on 38/42/46. Its RS/ST/TR come
        # from the documented VPP line-voltage registers 31106-31108, and SPA-TL3 shares that
        # map with its R/S/T entities unchanged - nothing has been measured on an SPA-TL3.
        #
        # See also #442 on the `signed` flag - the same registers, and the reason it was
        # left alone there is this one.
        # AC Power is the documented real output power, Pac (35/36, W). It used to read 40/41
        # through an alias, which V1.39 documents as apparent power (VA) - and which on this
        # firmware is the three-phase VA total, not phase R. Real power sits under it by a
        # near-constant reactive part: ~1% at 3-7 kW, ~25% at 0.9 kW. 35/36 matched an
        # independent wallbox meter to 0.4% across a 6.7 kW step (@acsel91), and a second
        # SPH 10000 TL3 BH-UP read 35/36 = 5538.9 W against 40/41 = 5561.1 VA (#447).
        35: {'name': 'ac_power_high', 'scale': 1, 'unit': '', 'pair': 36},
        # Signed like the same pair on MOD/MID/WIT (#429): it goes negative when the inverter
        # draws through its AC side.
        36: {'name': 'ac_power_low', 'scale': 1, 'unit': '', 'pair': 35, 'combined_scale': 0.1, 'combined_unit': 'W', 'signed': True},
        38: {'name': 'line_voltage_rs', 'scale': 0.1, 'unit': 'V', 'alias': 'ac_voltage',
             'desc': 'V1.39 Vac1 (phase R); carries R-S line voltage on SPH-TL3 (#447, #514)'},
        39: {'name': 'ac_current_r', 'scale': 0.1, 'unit': 'A', 'desc': 'Phase R current', 'alias': 'ac_current'},
        40: {'name': 'ac_power_r_high', 'scale': 1, 'unit': '', 'pair': 41},
        41: {'name': 'ac_power_r_low', 'scale': 1, 'unit': '', 'pair': 40, 'combined_scale': 0.1, 'combined_unit': 'W'},

        # Three-Phase AC Output - Phase S
        42: {'name': 'line_voltage_st', 'scale': 0.1, 'unit': 'V',
             'desc': 'V1.39 Vac2 (phase S); carries S-T line voltage on SPH-TL3 (#447, #514)'},
        43: {'name': 'ac_current_s', 'scale': 0.1, 'unit': 'A', 'desc': 'Phase S current'},
        44: {'name': 'ac_power_s_high', 'scale': 1, 'unit': '', 'pair': 45},
        45: {'name': 'ac_power_s_low', 'scale': 1, 'unit': '', 'pair': 44, 'combined_scale': 0.1, 'combined_unit': 'W'},

        # Three-Phase AC Output - Phase T
        46: {'name': 'line_voltage_tr', 'scale': 0.1, 'unit': 'V',
             'desc': 'V1.39 Vac3 (phase T); carries T-R line voltage on SPH-TL3 (#447, #514)'},
        47: {'name': 'ac_current_t', 'scale': 0.1, 'unit': 'A', 'desc': 'Phase T current'},
        48: {'name': 'ac_power_t_high', 'scale': 1, 'unit': '', 'pair': 49},
        49: {'name': 'ac_power_t_low', 'scale': 1, 'unit': '', 'pair': 48, 'combined_scale': 0.1, 'combined_unit': 'W'},
        
        # Energy
        # NOTE: Registers 53-54 show total AC output energy (what went to grid/loads)
        # For true total PV production on hybrid inverters, use PV1+PV2 energy (59-60, 63-64)
        53: {'name': 'energy_today_high', 'scale': 1, 'unit': '', 'desc': 'Total AC output today HIGH (PV+Battery discharge, NOT PV-only)', 'pair': 54},
        54: {'name': 'energy_today_low', 'scale': 1, 'unit': '', 'desc': 'Total AC output today LOW', 'pair': 53, 'combined_scale': 0.1, 'combined_unit': 'kWh'},
        55: {'name': 'energy_total_high', 'scale': 1, 'unit': '', 'desc': 'Total AC output lifetime HIGH', 'pair': 56},
        56: {'name': 'energy_total_low', 'scale': 1, 'unit': '', 'desc': 'Total AC output lifetime LOW', 'pair': 55, 'combined_scale': 0.1, 'combined_unit': 'kWh'},

        # Per-MPPT PV Energy (true solar production, excludes DC battery charging)
        59: {'name': 'pv1_energy_today_high', 'scale': 1, 'unit': '', 'pair': 60, 'desc': 'PV1 DC energy today HIGH (true solar production from string 1)'},
        60: {'name': 'pv1_energy_today_low', 'scale': 1, 'unit': '', 'pair': 59, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'PV1 DC energy today LOW'},
        61: {'name': 'pv1_energy_total_high', 'scale': 1, 'unit': '', 'pair': 62, 'desc': 'PV1 DC energy total HIGH'},
        62: {'name': 'pv1_energy_total_low', 'scale': 1, 'unit': '', 'pair': 61, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'PV1 DC energy total LOW'},
        63: {'name': 'pv2_energy_today_high', 'scale': 1, 'unit': '', 'pair': 64, 'desc': 'PV2 DC energy today HIGH (true solar production from string 2)'},
        64: {'name': 'pv2_energy_today_low', 'scale': 1, 'unit': '', 'pair': 63, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'PV2 DC energy today LOW'},
        65: {'name': 'pv2_energy_total_high', 'scale': 1, 'unit': '', 'pair': 66, 'desc': 'PV2 DC energy total HIGH'},
        66: {'name': 'pv2_energy_total_low', 'scale': 1, 'unit': '', 'pair': 65, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'PV2 DC energy total LOW'},

        # PV String 3 Energy (for 3-MPPT models like SPH 10000TL3 — Issue #211)
        67: {'name': 'pv3_energy_today_high', 'scale': 1, 'unit': '', 'pair': 68, 'desc': 'PV3 DC energy today HIGH (Epv3_today H — V1.24 reg 67)'},
        68: {'name': 'pv3_energy_today_low', 'scale': 1, 'unit': '', 'pair': 67, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'PV3 DC energy today LOW'},

        # Total PV Energy (lifetime sum of all DC input from solar panels)
        91: {'name': 'pv_energy_total_high', 'scale': 1, 'unit': '', 'pair': 92, 'desc': 'Total PV energy lifetime HIGH (DC input from all MPPTs)'},
        92: {'name': 'pv_energy_total_low', 'scale': 1, 'unit': '', 'pair': 91, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'Total PV energy lifetime LOW'},

        # Temperatures
        #
        # 94 and 95 were missing while `ipm_temp` and `boost_temp` were both in this
        # profile's sensor set — so the entities existed and published 0.0 °C on every
        # SPH-TL3 and SPA-TL3 install. Not a hardware limit: a full scan of the #360
        # device read 94 = 200 (20.0 °C) and 95 = 333 (33.3 °C) alongside 93 = 378
        # (37.8 °C), all three plausible and independent.
        #
        # 31130-31132 were once mapped as VPP copies of these and read zero on that device;
        # no protocol defines temperatures there, and they are no longer mapped.
        93: {'name': 'inverter_temp', 'scale': 0.1, 'unit': '°C', 'signed': True},
        94: {'name': 'ipm_temp', 'scale': 0.1, 'unit': '°C', 'signed': True,
             'desc': 'IPM (power module) temperature (confirmed #360 scan)'},
        95: {'name': 'boost_temp', 'scale': 0.1, 'unit': '°C', 'signed': True,
             'desc': 'Boost converter temperature (confirmed #360 scan)'},

        # Status
        105: {'name': 'fault_code', 'scale': 1, 'unit': ''},

        # AC charge energy today/total. SPH-TL3 is a Storage Power model, so registers
        # 112-115 carry energy rather than the warn/fault codes a MAX-class inverter puts
        # there — see STORAGE_AC_CHARGE_ENERGY in sph.py for the protocol detail (#390).
        **STORAGE_AC_CHARGE_ENERGY,

        # ============================================================================
        # STORAGE RANGE 1000-1124: Battery and Power Flow
        # ============================================================================
        
        # System Work Mode
        1000: {'name': 'system_work_mode', 'scale': 1, 'unit': '', 'desc': 'Work mode'},

        # System fault words 0-7 (V1.39 input 1001-1008, "please refer to the fault
        # description of Hybrid"). That bit table is not in any document we have, so these
        # are published raw, in hex, for the user and Growatt support to read (#518).
        #
        # On an SPH 10000TL3 showing Error 428 ("boost converter short-circuited") for two
        # days, Fault Code (input 105) stayed 0 and only these changed: 1003 = 0x0080,
        # 1005 = 0x0020, 1006 = 0x1000, all 0 when normal. Which of the three bits is 428
        # is not known. 1008 read 0x0C00 in normal operation, so not every bit is a fault -
        # do not derive an "any fault" flag from these words.
        #
        # Named storage_fault_word_N, not system_fault_wordN: the V2.01 map also carries
        # VPP 31002/31003 under that name, and the name lookup takes the first match.
        1001: {'name': 'storage_fault_word_0', 'scale': 1, 'unit': '', 'desc': 'System fault word 0'},
        1002: {'name': 'storage_fault_word_1', 'scale': 1, 'unit': '', 'desc': 'System fault word 1'},
        1003: {'name': 'storage_fault_word_2', 'scale': 1, 'unit': '', 'desc': 'System fault word 2'},
        1004: {'name': 'storage_fault_word_3', 'scale': 1, 'unit': '', 'desc': 'System fault word 3'},
        1005: {'name': 'storage_fault_word_4', 'scale': 1, 'unit': '', 'desc': 'System fault word 4'},
        1006: {'name': 'storage_fault_word_5', 'scale': 1, 'unit': '', 'desc': 'System fault word 5'},
        1007: {'name': 'storage_fault_word_6', 'scale': 1, 'unit': '', 'desc': 'System fault word 6'},
        1008: {'name': 'storage_fault_word_7', 'scale': 1, 'unit': '', 'desc': 'System fault word 7'},

        # Battery Discharge/Charge Power
        1009: {'name': 'discharge_power_high', 'scale': 1, 'unit': '', 'pair': 1010},
        1010: {'name': 'discharge_power_low', 'scale': 1, 'unit': '', 'pair': 1009, 'combined_scale': 0.1, 'combined_unit': 'W'},
        1011: {'name': 'charge_power_high', 'scale': 1, 'unit': '', 'pair': 1012},
        1012: {'name': 'charge_power_low', 'scale': 1, 'unit': '', 'pair': 1011, 'combined_scale': 0.1, 'combined_unit': 'W'},
        
        # Battery State
        1013: {'name': 'battery_voltage', 'scale': 0.1, 'unit': 'V'},
        1014: {'name': 'battery_soc', 'scale': 1, 'unit': '%'},
        1040: {'name': 'battery_temp', 'scale': 0.1, 'unit': '°C', 'signed': True},
        # V1.39 input 1041 is SP DSP Status (CHG / DisCHG), not a battery type (#510).
        1041: {'name': 'sp_dsp_status', 'scale': 1, 'unit': ''},

        # EPS / UPS output - V1.39 "UPS information (offline)", input 1067-1079. Only on
        # the base map; the V2.01 map inherits it (SPA-TL3 shares this map too, but the
        # EPS sensors are only in the SPH-TL3 sensor sets).
        #
        # Read on an SPH 10000TL3 BH-UP grid-connected (PV On-Grid, backup loads on the EPS
        # port): 1068/1072/1076 = 2254/2255/2231 (225.4/225.5/223.1 V), 1069/1073/1077 =
        # 2/2/3 (0.2/0.2/0.3 A), 1070-1071/1074-1075/1078-1079 = 637/574/742 (63.7/57.4/
        # 74.2 VA). V/I/S agree per phase (225.5 V x 0.25 A ~ 57 VA), so phases S and T
        # carry current on this model although V1.39 marks Iac2/Iac3 "Not used".
        # 1067 (frequency) read 0 while on-grid, so 0 is published as unknown; whether it
        # fills in off-grid is not yet confirmed on hardware.
        #
        # Deliberately NOT mapped: 1080 loadpercent (documented 1 %, read 19 at ~195 VA on
        # a 10 kVA unit - looks like 0.1 %, one sample only) and 1081 PF (read 0, unclear
        # encoding "primary value + 1"). Map them once a second operating point confirms.
        #
        # Power is apparent power (0.1 VA per V1.39), not active power.
        1067: {'name': 'eps_frequency', 'scale': 0.01, 'unit': 'Hz', 'desc': 'EPS Fac - UPS output frequency'},
        1068: {'name': 'eps_voltage_r', 'scale': 0.1, 'unit': 'V', 'desc': 'EPS Vac1 - UPS phase R voltage'},
        1069: {'name': 'eps_current_r', 'scale': 0.1, 'unit': 'A', 'desc': 'EPS Iac1 - UPS phase R current'},
        1070: {'name': 'eps_power_r_high', 'scale': 1, 'unit': '', 'pair': 1071},
        1071: {'name': 'eps_power_r_low', 'scale': 1, 'unit': '', 'pair': 1070, 'combined_scale': 0.1, 'combined_unit': 'VA',
               'desc': 'EPS Pac1 - UPS phase R apparent power'},
        1072: {'name': 'eps_voltage_s', 'scale': 0.1, 'unit': 'V', 'desc': 'EPS Vac2 - UPS phase S voltage'},
        1073: {'name': 'eps_current_s', 'scale': 0.1, 'unit': 'A', 'desc': 'EPS Iac2 - UPS phase S current'},
        1074: {'name': 'eps_power_s_high', 'scale': 1, 'unit': '', 'pair': 1075},
        1075: {'name': 'eps_power_s_low', 'scale': 1, 'unit': '', 'pair': 1074, 'combined_scale': 0.1, 'combined_unit': 'VA',
               'desc': 'EPS Pac2 - UPS phase S apparent power'},
        1076: {'name': 'eps_voltage_t', 'scale': 0.1, 'unit': 'V', 'desc': 'EPS Vac3 - UPS phase T voltage'},
        1077: {'name': 'eps_current_t', 'scale': 0.1, 'unit': 'A', 'desc': 'EPS Iac3 - UPS phase T current'},
        1078: {'name': 'eps_power_t_high', 'scale': 1, 'unit': '', 'pair': 1079},
        1079: {'name': 'eps_power_t_low', 'scale': 1, 'unit': '', 'pair': 1078, 'combined_scale': 0.1, 'combined_unit': 'VA',
               'desc': 'EPS Pac3 - UPS phase T apparent power'},

        # BMS block (input registers) — V1.39 "BMS information 1082-1124". Already
        # implemented identically in sph.py; the Homey Growatt app reads these same
        # addresses on this hardware (#360).
        #
        # Note these are INPUT registers. The holding registers at 1083-1088 in this same
        # profile are Grid First time periods — different function code, different
        # meaning, same addresses. Do not consolidate them.
        #
        # Partial by design: SOC/voltage/current/temp also exist at 1086-1089 but are
        # already provided above at 1013/1014/1040, and adding duplicates would make
        # _find_register_by_name() resolution order-dependent.
        1083: {'name': 'bms_status', 'scale': 1, 'unit': '', 'desc': 'Status from BMS'},
        1085: {'name': 'bms_error', 'scale': 1, 'unit': '', 'desc': 'Error information from BMS'},

        # Gauge remaining / full-charge capacity. INPUT 1091-1092 - holding 1091/1092 in
        # this same file are AC Charge Stop SOC and AC Charge Enable, which is the overlap
        # this protocol is full of.
        #
        # 10 mAh per the ESS Protocol (0x001A/0x001B), so 0.01 Ah - and CONFIRMED against
        # hardware, not just documented.
        #
        # The reporter runs 4x Growatt ARK 2.5H-A2 in series: 2.56 kWh at 51.2 V is 50.0 Ah
        # per module, and series adds volts rather than amp-hours, so the pack is 50.0 Ah at
        # 204.8 V = 10.24 kWh, matching his stated nameplate exactly.
        #
        # His raw 5250 at 0.01 Ah is 52.50 Ah, or 105% of the 50.0 Ah nameplate - what a
        # gauge reports for a healthy pack against a conservatively rated module. The
        # watt-hour reading this was checked against would have been 5.25 kWh, 51% of his
        # pack, which is impossible at the 95% SOC the pair implies. Corroborated by his
        # discharge measurement: 5170 W at 219.9 V is 23.5 A against a register reading of
        # -25.10 A, and the module is rated 48 A (#403).
        1091: {'name': 'bms_gauge_rm', 'scale': 0.01, 'unit': 'Ah',
               'desc': 'BMS_GaugeRM - remaining capacity (ESS 0x001A, 10 mAh units)'},
        1092: {'name': 'bms_gauge_fcc', 'scale': 0.01, 'unit': 'Ah',
               'desc': 'BMS_GaugeFCC - full charge capacity (ESS 0x001B, 10 mAh units)'},

        # Cell voltage extremes are NOT mapped here, and that is a measured decision.
        #
        # V1.39 documents input 1108/1109 as uwMaxCellVolt / uwMinCellVolt at 0.001 V, and
        # they were mapped on that basis in v2.0.1-b2. The reporter who asked for them read
        # raw 2272 and 1888 on an SPH-TL3 with 4x ARK 2.5H-A2 at 47% SOC - 2.272 V and
        # 1.888 V per cell. A LiFePO4 cell at 47% sits near 3.25 V, and his own BMS app
        # showed cells within 0.003 V of each other, so those two numbers are not this
        # pack's cell voltages under any scale: no factor turns 2272 into 3250.
        #
        # 1094 (delta) reads 18260 on the same device, equally impossible for a figure the
        # ESS protocol puts in cell-voltage units.
        #
        # The BMS block IS aligned on this hardware - 1088 was confirmed against a clamp
        # meter at 0.01 A - so this is not an offset. These addresses simply do not carry
        # what the document says on this battery.
        #
        # Removed rather than left in place: a mapped register that returns an implausible
        # value publishes a wrong number, and a cell voltage of 1.9 V reads as a dying pack
        # (#403).
        #
        # Note 1114/1115 DO look right on the same device - 23.8 C and 22.0 C at 0.1 C -
        # so the block is not wholly unimplemented. They are not mapped yet either, for
        # want of a second device.

        1095: {'name': 'bms_cycle_count', 'scale': 1, 'unit': '', 'desc': 'Cycle count from BMS'},
        1096: {'name': 'bms_soh', 'scale': 1, 'unit': '%', 'desc': 'SOH (State of Health) from BMS'},
        
        # Power Flow
        # Per Growatt Modbus Protocol II V1.24:
        # 1021: PactouserTotal  = AC power to user total (grid import, positive = importing)
        # 1029: Pactogrid total = AC power to grid total (grid export, positive = exporting)
        # 1037: PLocalLoad total = INV power to local load total
        1015: {'name': 'power_to_user_r_high', 'scale': 1, 'unit': '', 'pair': 1016, 'desc': 'Power imported from grid HIGH (legacy register)'},
        1016: {'name': 'power_to_user_r_low', 'scale': 1, 'unit': '', 'pair': 1015, 'combined_scale': 0.1, 'combined_unit': 'W'},
        1017: {'name': 'power_to_user_s_high', 'scale': 1, 'unit': '', 'pair': 1018, 'desc': 'Grid import S phase HIGH (PactouserS)'},
        1018: {'name': 'power_to_user_s_low', 'scale': 1, 'unit': '', 'pair': 1017, 'combined_scale': 0.1, 'combined_unit': 'W'},
        1019: {'name': 'power_to_user_t_high', 'scale': 1, 'unit': '', 'pair': 1020, 'desc': 'Grid import T phase HIGH (PactouserT)'},
        1020: {'name': 'power_to_user_t_low', 'scale': 1, 'unit': '', 'pair': 1019, 'combined_scale': 0.1, 'combined_unit': 'W'},
        1021: {'name': 'power_to_user_high', 'scale': 1, 'unit': '', 'pair': 1022, 'desc': 'AC power to user total H (PactouserTotal = grid import)'},
        1022: {'name': 'power_to_user_low', 'scale': 1, 'unit': '', 'pair': 1021, 'combined_scale': 0.1, 'combined_unit': 'W'},
        1029: {'name': 'power_to_grid_high', 'scale': 1, 'unit': '', 'pair': 1030, 'desc': 'AC power to grid total H (Pactogrid total)'},
        1030: {'name': 'power_to_grid_low', 'scale': 1, 'unit': '', 'pair': 1029, 'combined_scale': 0.1, 'combined_unit': 'W', 'signed': True},
        1037: {'name': 'power_to_load_high', 'scale': 1, 'unit': '', 'pair': 1038, 'desc': 'INV power to local load total H (PLocalLoad total)'},
        1038: {'name': 'power_to_load_low', 'scale': 1, 'unit': '', 'pair': 1037, 'combined_scale': 0.1, 'combined_unit': 'W'},
        1039: {'name': 'self_consumption_percentage', 'scale': 1, 'unit': '%'},
        
        # Energy Breakdown
        1044: {'name': 'energy_to_user_today_high', 'scale': 1, 'unit': '', 'pair': 1045},
        1045: {'name': 'energy_to_user_today_low', 'scale': 1, 'unit': '', 'pair': 1044, 'combined_scale': 0.1, 'combined_unit': 'kWh'},
        1046: {'name': 'energy_to_user_total_high', 'scale': 1, 'unit': '', 'pair': 1047},
        1047: {'name': 'energy_to_user_total_low', 'scale': 1, 'unit': '', 'pair': 1046, 'combined_scale': 0.1, 'combined_unit': 'kWh'},
        1048: {'name': 'energy_to_grid_today_high', 'scale': 1, 'unit': '', 'pair': 1049},
        1049: {'name': 'energy_to_grid_today_low', 'scale': 1, 'unit': '', 'pair': 1048, 'combined_scale': 0.1, 'combined_unit': 'kWh'},

        # BMS current. Absent until now, so the Battery Current entity published its
        # default of 0.00 A permanently on every SPH-TL3 - the same shape as #395 and
        # #397. Inherited by the V2.01 variant below.
        #
        # Scale confirmed on hardware rather than copied: an SPH 10000 TL3 BH-UP with a
        # 219.9 V ARK pack read raw 63026 while discharging 5170 W. As a signed value
        # that is -2510, and at 0.01 it is -25.10 A, which against the pack voltage is
        # about 5.5 kW - agreeing with the reported discharge to within the voltage sag
        # under load. At 0.1 it would be 251 A and 55 kW (#403).
        #
        # Worth noting the scales are not uniform across this block on a high-voltage
        # pack: BMS voltage at 1087 reads 0.1 V there, while current is 0.01 A as it is
        # on the 48 V units. Checking beat assuming in both directions.
        #
        # Negative is discharging, matching the convention confirmed on SPH in #397.
        1088: {'name': 'battery_current', 'scale': 0.01, 'unit': 'A', 'signed': True, 'desc': 'Battery current from BMS (confirmed against 5170 W discharge, #403)'},
        1050: {'name': 'energy_to_grid_total_high', 'scale': 1, 'unit': '', 'pair': 1051},
        1051: {'name': 'energy_to_grid_total_low', 'scale': 1, 'unit': '', 'pair': 1050, 'combined_scale': 0.1, 'combined_unit': 'kWh'},
        1052: {'name': 'discharge_energy_today_high', 'scale': 1, 'unit': '', 'pair': 1053},
        1053: {'name': 'discharge_energy_today_low', 'scale': 1, 'unit': '', 'pair': 1052, 'combined_scale': 0.1, 'combined_unit': 'kWh'},
        1054: {'name': 'discharge_energy_total_high', 'scale': 1, 'unit': '', 'pair': 1055},
        1055: {'name': 'discharge_energy_total_low', 'scale': 1, 'unit': '', 'pair': 1054, 'combined_scale': 0.1, 'combined_unit': 'kWh'},
        1056: {'name': 'charge_energy_today_high', 'scale': 1, 'unit': '', 'pair': 1057},
        1057: {'name': 'charge_energy_today_low', 'scale': 1, 'unit': '', 'pair': 1056, 'combined_scale': 0.1, 'combined_unit': 'kWh'},
        1058: {'name': 'charge_energy_total_high', 'scale': 1, 'unit': '', 'pair': 1059},
        1059: {'name': 'charge_energy_total_low', 'scale': 1, 'unit': '', 'pair': 1058, 'combined_scale': 0.1, 'combined_unit': 'kWh'},
        1060: {'name': 'load_energy_today_high', 'scale': 1, 'unit': '', 'pair': 1061},
        1061: {'name': 'load_energy_today_low', 'scale': 1, 'unit': '', 'pair': 1060, 'combined_scale': 0.1, 'combined_unit': 'kWh'},
        1062: {'name': 'load_energy_total_high', 'scale': 1, 'unit': '', 'pair': 1063},
        1063: {'name': 'load_energy_total_low', 'scale': 1, 'unit': '', 'pair': 1062, 'combined_scale': 0.1, 'combined_unit': 'kWh'},

        # NOT 3119 (Dry Contact State). It is in the 3000 input range, which SPH-TL3 does
        # not implement: an SPH 8000TL3 BH-UP answers Illegal Function there on every poll
        # (#467) and a DTC 3601 scan shows the whole 3000-3124 range silent, 3119 included
        # (#210). Mapping it made every poll request 3000-3119 to fetch one register.
    },
    'holding_registers': {
        0: {'name': 'on_off', 'scale': 1, 'unit': '', 'access': 'RW', 'desc': '0=Off, 1=On'},
        1008: {'name': 'system_enable', 'scale': 1, 'unit': '', 'access': 'RW'},

        # Max Output Power Rate
        3: {'name': 'max_output_power_rate', 'scale': 1, 'unit': '%', 'access': 'RW',
            'valid_range': (0, 100),
            'desc': 'Maximum output power limitation (0-100%)'},

        # Export Limit Control
        122: {'name': 'export_limit_mode', 'scale': 1, 'unit': '', 'access': 'RW',
              'desc': 'Export limit mode: 0=Disabled, 1=RS485'},
        123: {'name': 'export_limit_power', 'scale': 0.1, 'unit': '%', 'access': 'RW',
              'desc': 'Export limit power percentage (0-100%)'},

        # Load First Battery Minimum SOC
        608: {'name': 'load_first_battery_minimum_soc', 'scale': 1, 'unit': '%', 'access': 'RW',
              'valid_range': (10, 100),
              'desc': 'Minimum battery SOC in Load First mode — inverter stops discharging below this level (10-100%)'},

        # Battery Management Control
        1044: {'name': 'priority_mode', 'scale': 1, 'unit': '', 'access': 'RO',
               'desc': 'Priority mode selection (read-only per V1.39 spec)',
               'values': {
                   0: 'Load First',
                   1: 'Battery First',
                   2: 'Grid First'
               }},

        # Discharge Control
        1070: {'name': 'discharge_power_rate', 'scale': 1, 'unit': '%', 'access': 'RW',
               'valid_range': (0, 100),
               'desc': 'Battery discharge power rate limit (0-100%)'},
        1071: {'name': 'discharge_stopped_soc', 'scale': 1, 'unit': '%', 'access': 'RW',
               'valid_range': (0, 100),
               'desc': 'SOC level to stop battery discharge (0-100%)'},

        # Charge Control
        1090: {'name': 'charge_power_rate', 'scale': 1, 'unit': '%', 'access': 'RW',
               'valid_range': (0, 100),
               'desc': 'Battery charge power rate limit (0-100%)'},
        1091: {'name': 'charge_stopped_soc', 'scale': 1, 'unit': '%', 'access': 'RW',
               'valid_range': (0, 100),
               'desc': 'SOC level to stop battery charge (0-100%)'},
        1092: {'name': 'ac_charge_enable', 'scale': 1, 'unit': '', 'access': 'RW',
               'desc': 'Enable charging from AC (grid/backup)',
               'values': {
                   0: 'Disabled',
                   1: 'Enabled'
               }},

        # Time Period 1 Control (for time-based charging/discharging)
        1100: {'name': 'time_period_1_start', 'scale': 1, 'unit': '', 'access': 'RW',
               'valid_range': (0, 2359),
               'desc': 'Period 1 start time (hex-packed: hours*256+minutes, e.g. 06:00 = 0x0600 = 1536)'},
        1101: {'name': 'time_period_1_end', 'scale': 1, 'unit': '', 'access': 'RW',
               'valid_range': (0, 2359),
               'desc': 'Period 1 end time (hex-packed: hours*256+minutes)'},
        1102: {'name': 'time_period_1_enable', 'scale': 1, 'unit': '', 'access': 'RW',
               'desc': 'Enable time period 1',
               'values': {0: 'Disabled', 1: 'Enabled'}},

        # Time Period 2 Control
        1103: {'name': 'time_period_2_start', 'scale': 1, 'unit': '', 'access': 'RW',
               'valid_range': (0, 2359),
               'desc': 'Period 2 start time (hex-packed: hours*256+minutes)'},
        1104: {'name': 'time_period_2_end', 'scale': 1, 'unit': '', 'access': 'RW',
               'valid_range': (0, 2359),
               'desc': 'Period 2 end time (hex-packed: hours*256+minutes)'},
        1105: {'name': 'time_period_2_enable', 'scale': 1, 'unit': '', 'access': 'RW',
               'desc': 'Enable time period 2',
               'values': {0: 'Disabled', 1: 'Enabled'}},

        # Time Period 3 Control
        1106: {'name': 'time_period_3_start', 'scale': 1, 'unit': '', 'access': 'RW',
               'valid_range': (0, 2359),
               'desc': 'Period 3 start time (hex-packed: hours*256+minutes)'},
        1107: {'name': 'time_period_3_end', 'scale': 1, 'unit': '', 'access': 'RW',
               'valid_range': (0, 2359),
               'desc': 'Period 3 end time (hex-packed: hours*256+minutes)'},
        1108: {'name': 'time_period_3_enable', 'scale': 1, 'unit': '', 'access': 'RW',
               'desc': 'Enable time period 3',
               'values': {0: 'Disabled', 1: 'Enabled'}},

        # -----------------------------------------------------------------------
        # Battery First mode scheduling windows — slots 4–6 (registers 1017–1025)
        # These control WHEN the inverter applies Battery First priority.
        # Slots 4-6 (see sph.py) start at 1018, not the 1017 that Protocol V1.39 and the SPH-HUB manual
        # print. Set in the app with marker times on an SPH3600 (firmware RAAa919486), each
        # start/end landed one register later, and enabling Battery First 4 / Grid First 4
        # changed only 1020 / 1029; 1017 stayed 0 (#484). The document's own table ends with
        # a stray second 'Bat First Start Time 4' at 1035, the mark of a table numbered one
        # off. Writing Battery First 5 and Grid First 6 from Home Assistant on b12 changed
        # exactly their three registers each, read back in the app (#484).
        # Note: these are HOLDING registers; input registers 1021/1022/1029/1030
        # (power_to_user_total / power_to_grid) are in a separate address space.
        # -----------------------------------------------------------------------
        1018: {'name': 'batt_first_time_period_4_start', 'scale': 1, 'unit': '', 'access': 'RW',
               'desc': 'Battery First slot 4 start (hex-packed: hours*256+minutes, e.g. 06:00 = 1536)'},
        1019: {'name': 'batt_first_time_period_4_end', 'scale': 1, 'unit': '', 'access': 'RW',
               'desc': 'Battery First slot 4 end (hex-packed: hours*256+minutes)'},
        1020: {'name': 'batt_first_time_period_4_enable', 'scale': 1, 'unit': '', 'access': 'RW',
               'values': {0: 'Disabled', 1: 'Enabled'},
               'desc': 'Enable Battery First slot 4'},
        1021: {'name': 'batt_first_time_period_5_start', 'scale': 1, 'unit': '', 'access': 'RW',
               'desc': 'Battery First slot 5 start (hex-packed: hours*256+minutes)'},
        1022: {'name': 'batt_first_time_period_5_end', 'scale': 1, 'unit': '', 'access': 'RW',
               'desc': 'Battery First slot 5 end (hex-packed: hours*256+minutes)'},
        1023: {'name': 'batt_first_time_period_5_enable', 'scale': 1, 'unit': '', 'access': 'RW',
               'values': {0: 'Disabled', 1: 'Enabled'},
               'desc': 'Enable Battery First slot 5'},
        1024: {'name': 'batt_first_time_period_6_start', 'scale': 1, 'unit': '', 'access': 'RW',
               'desc': 'Battery First slot 6 start (hex-packed: hours*256+minutes)'},
        1025: {'name': 'batt_first_time_period_6_end', 'scale': 1, 'unit': '', 'access': 'RW',
               'desc': 'Battery First slot 6 end (hex-packed: hours*256+minutes)'},
        1026: {'name': 'batt_first_time_period_6_enable', 'scale': 1, 'unit': '', 'access': 'RW',
               'values': {0: 'Disabled', 1: 'Enabled'},
               'desc': 'Enable Battery First slot 6'},

        # -----------------------------------------------------------------------
        # Grid First mode scheduling windows — slots 4–6 (registers 1027–1035, #484)
        # -----------------------------------------------------------------------
        1027: {'name': 'grid_first_time_period_4_start', 'scale': 1, 'unit': '', 'access': 'RW',
               'desc': 'Grid First slot 4 start (hex-packed: hours*256+minutes)'},
        1028: {'name': 'grid_first_time_period_4_end', 'scale': 1, 'unit': '', 'access': 'RW',
               'desc': 'Grid First slot 4 end (hex-packed: hours*256+minutes)'},
        1029: {'name': 'grid_first_time_period_4_enable', 'scale': 1, 'unit': '', 'access': 'RW',
               'values': {0: 'Disabled', 1: 'Enabled'},
               'desc': 'Enable Grid First slot 4'},
        1030: {'name': 'grid_first_time_period_5_start', 'scale': 1, 'unit': '', 'access': 'RW',
               'desc': 'Grid First slot 5 start (hex-packed: hours*256+minutes)'},
        1031: {'name': 'grid_first_time_period_5_end', 'scale': 1, 'unit': '', 'access': 'RW',
               'desc': 'Grid First slot 5 end (hex-packed: hours*256+minutes)'},
        1032: {'name': 'grid_first_time_period_5_enable', 'scale': 1, 'unit': '', 'access': 'RW',
               'values': {0: 'Disabled', 1: 'Enabled'},
               'desc': 'Enable Grid First slot 5'},
        1033: {'name': 'grid_first_time_period_6_start', 'scale': 1, 'unit': '', 'access': 'RW',
               'desc': 'Grid First slot 6 start (hex-packed: hours*256+minutes)'},
        1034: {'name': 'grid_first_time_period_6_end', 'scale': 1, 'unit': '', 'access': 'RW',
               'desc': 'Grid First slot 6 end (hex-packed: hours*256+minutes)'},
        1035: {'name': 'grid_first_time_period_6_enable', 'scale': 1, 'unit': '', 'access': 'RW',
               'values': {0: 'Disabled', 1: 'Enabled'},
               'desc': 'Enable Grid First slot 6'},

        # -----------------------------------------------------------------------
        # Grid First mode scheduling windows — slots 7–9 (registers 1080–1088)
        # -----------------------------------------------------------------------
        1080: {'name': 'grid_first_time_period_7_start', 'scale': 1, 'unit': '', 'access': 'RW',
               'desc': 'Grid First slot 7 start (hex-packed: hours*256+minutes)'},
        1081: {'name': 'grid_first_time_period_7_end', 'scale': 1, 'unit': '', 'access': 'RW',
               'desc': 'Grid First slot 7 end (hex-packed: hours*256+minutes)'},
        1082: {'name': 'grid_first_time_period_7_enable', 'scale': 1, 'unit': '', 'access': 'RW',
               'values': {0: 'Disabled', 1: 'Enabled'},
               'desc': 'Enable Grid First slot 7'},
        1083: {'name': 'grid_first_time_period_8_start', 'scale': 1, 'unit': '', 'access': 'RW',
               'desc': 'Grid First slot 8 start (hex-packed: hours*256+minutes)'},
        1084: {'name': 'grid_first_time_period_8_end', 'scale': 1, 'unit': '', 'access': 'RW',
               'desc': 'Grid First slot 8 end (hex-packed: hours*256+minutes)'},
        1085: {'name': 'grid_first_time_period_8_enable', 'scale': 1, 'unit': '', 'access': 'RW',
               'values': {0: 'Disabled', 1: 'Enabled'},
               'desc': 'Enable Grid First slot 8'},
        1086: {'name': 'grid_first_time_period_9_start', 'scale': 1, 'unit': '', 'access': 'RW',
               'desc': 'Grid First slot 9 start (hex-packed: hours*256+minutes)'},
        1087: {'name': 'grid_first_time_period_9_end', 'scale': 1, 'unit': '', 'access': 'RW',
               'desc': 'Grid First slot 9 end (hex-packed: hours*256+minutes)'},
        1088: {'name': 'grid_first_time_period_9_enable', 'scale': 1, 'unit': '', 'access': 'RW',
               'values': {0: 'Disabled', 1: 'Enabled'},
               'desc': 'Enable Grid First slot 9'},

        # Dry Contact Control (hardware: relay closure triggered by power threshold)
        # Registers 3016-3019 are V1.39 TL-X/TL-XH; present on BH/BH-UP variants.
        3016: {'name': 'dry_contact_enable', 'scale': 1, 'unit': '', 'access': 'RW',
               'desc': 'Dry contact function enable: 0=Disabled, 1=Enabled'},
        3017: {'name': 'dry_contact_on_rate', 'scale': 0.1, 'unit': '%', 'access': 'RW',
               'valid_range': (0, 1000),
               'desc': 'Power rate to close relay (raw ×0.1%, range 0.0–100.0%)'},
        3019: {'name': 'dry_contact_off_rate', 'scale': 0.1, 'unit': '%', 'access': 'RW',
               'valid_range': (0, 1000),
               'desc': 'Power rate to open relay (raw ×0.1%, range 0.0–100.0%)'},

        # Safety/compliance diagnostic registers (read-only, Issue #282)
        235: {'name': 'ntognd_detect',     'scale': 1, 'unit': '', 'access': 'R', 'desc': '0=Disable, 1=Enable — NToGND detection'},
        236: {'name': 'nonstd_vac_enable', 'scale': 1, 'unit': '', 'access': 'R', 'desc': '0=Disable, 1=Grade1, 2=Grade2 — non-standard VAC'},
        237: {'name': 'enable_spec_set',   'scale': 1, 'unit': '', 'access': 'R', 'desc': 'Regional spec bitmask (Bit0=Hungary)'},
        238: {'name': 'fast_mppt_enable',  'scale': 1, 'unit': '', 'access': 'R', 'desc': '0-2 — fast MPPT (Reserved)'},
    }
}

# SPH-TL3 V2.01 Protocol (legacy + VPP 2.01 registers)
SPH_TL3_3000_10000_V201 = {
    'name': 'SPH-TL3 Series 3-10kW (V2.01)',
    'description': 'Three-phase hybrid inverter with battery storage (3-10kW) and VPP Protocol V2.01',
    'notes': 'Combines legacy (0-124, 1000-1124 range) with V2.01 (30000+ range). Overlapping values served at both addresses.',
    # Reg 53/54 = system AC output incl. battery discharge; use the per-MPPT DC sum instead.
    #
    # Carried on the base variant since #307 and lost here, because a _V201 variant merges
    # `input_registers` from its base but writes its own top-level keys - so a flag added to
    # the base is silently dropped unless it is repeated. The per-MPPT registers themselves
    # came through the merge, so everything the flag needs was present and only the flag was
    # missing: solar energy today rose overnight in step with battery discharge, which is
    # #307 reappearing on the profile that `protocol_variant: auto` selects by default (#441).
    'use_mppt_energy_today': True,
    'input_registers': {
        # === Legacy REGISTERS (0-124, 1000-1124 ranges) ===
        **SPH_TL3_3000_10000['input_registers'],

        # 38/42/46 back under their V1.39 names (#514). The base map names them
        # line_voltage_* because it has no other source; here 31106-31108 are the source,
        # and name lookup takes the first match in dict order - 38 would win. SPA-TL3
        # shares this map and still shows AC Voltage R/S/T, which read from these.
        38: {'name': 'ac_voltage_r', 'scale': 0.1, 'unit': 'V', 'desc': 'Phase R voltage', 'alias': 'ac_voltage'},
        42: {'name': 'ac_voltage_s', 'scale': 0.1, 'unit': 'V', 'desc': 'Phase S voltage'},
        46: {'name': 'ac_voltage_t', 'scale': 0.1, 'unit': 'V', 'desc': 'Phase T voltage'},

        # === V2.01 REGISTERS (31000+ range) ===

        # Status — VPP_V201_STATUS (31000–31004)
        **VPP_V201_STATUS,

        # PV strings 1 and 2 — VPP_V201_PV2_INPUT (31010–31017)
        **VPP_V201_PV2_INPUT,

        # Total PV power — VPP_V201_PV2_TOTAL (31018–31019)
        # SPH-TL3 is a 2-string profile at VPP level.
        **VPP_V201_PV2_TOTAL,

        # Grid AC block, 31100-31111 - laid out per the VPP input table (#447).
        #
        # This used to map 31100/31101/31102 as phase R/S/T voltage and 31103 as frequency.
        # The VPP table gives 31100-31101 as Active power (INT32), 31102-31103 as Reactive
        # power (INT32), 31104 reserved, 31105 Grid frequency, and 31106-31108 as the three
        # line voltages. An SPH 10000 TL3 BH-UP scan agrees with the table and not with the
        # old map: 31100/31101 = 0/55417 (5541.7 W, the inverter's output at the time),
        # 31105 = 5001 (50.01 Hz), 31106-31108 = 3964/3971/3966.
        #
        # The old entries were never used - name lookup walks this dict in order, and the
        # legacy 37/38/42/46 merged in above match `ac_frequency` and `ac_voltage_r/s/t`
        # first - so removing them changes no published value. They are corrected rather than
        # left because the next reader, or the next profile copied from this one, would have
        # taken a power register for a voltage.
        #
        # No phase-voltage register exists in this block. Frequency keeps a documented
        # fallback at 31105 for the same reason the old one existed.
        31105: {'name': 'ac_frequency_vpp', 'scale': 0.01, 'unit': 'Hz', 'maps_to': 'ac_frequency',
                'desc': 'Grid frequency (VPP input table, 0.01 Hz)'},

        # Line voltages, 31106-31108 - the only source for AC Voltage RS/ST/TR on SPH-TL3.
        #
        # Named line_voltage_* because that is what the read path looks up to fill
        # ac_voltage_rs/st/tr, exactly as on MID. Before this, nothing on either SPH-TL3
        # profile carried those names, so the three sensors published their 0.0 default for
        # ever - reported on #447, where the portal's meter showed 230 V per phase while
        # Home Assistant showed 0. The V1.39 addresses for the same quantity, input 50-52,
        # are not a substitute: they read 0.0 on two SPH 10000 TL3 BH-UP units on live
        # grids (#442 checked with an ESPHome modbus_controller, #447 in a register scan).
        31106: {'name': 'line_voltage_rs', 'scale': 0.1, 'unit': 'V',
                'desc': 'AB line voltage (VPP input table); 396.4 V on #447'},
        31107: {'name': 'line_voltage_st', 'scale': 0.1, 'unit': 'V',
                'desc': 'BC line voltage (VPP input table); 397.1 V on #447'},
        31108: {'name': 'line_voltage_tr', 'scale': 0.1, 'unit': 'V',
                'desc': 'CA line voltage (VPP input table); 396.6 V on #447'},

        # Grid/Meter Power (maps to power_to_grid at 1029/1030)
        31112: {'name': 'meter_power_high', 'scale': 1, 'unit': '', 'pair': 31113, 'maps_to': 'power_to_grid'},
        31113: {'name': 'meter_power_low', 'scale': 1, 'unit': '', 'pair': 31112, 'combined_scale': 0.1, 'combined_unit': 'W', 'signed': True},

        # Energy Data (VPP range — per Growatt VPP V2.01 register table)
        # Row 60: Power to user daily  → energy consumed by load today (0.1 kWh)
        # Row 61: Total power to user  → lifetime energy consumed by load (0.1 kWh)
        # Row 62: Power to grid daily  → energy exported to grid today (0.1 kWh)
        # Row 63: Total power to grid  → lifetime energy exported to grid (0.1 kWh)
        # These duplicate the legacy 1044–1051 registers; legacy values are used by coordinator
        # (found first in dict iteration). VPP copies kept for reference/future fallback.
        31118: {'name': 'energy_to_user_today_vpp_high', 'scale': 1, 'unit': '', 'pair': 31119, 'desc': 'Power to user daily HIGH (VPP, 0.1 kWh)'},
        31119: {'name': 'energy_to_user_today_vpp_low', 'scale': 1, 'unit': '', 'pair': 31118, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'Power to user daily LOW'},
        31120: {'name': 'energy_to_user_total_vpp_high', 'scale': 1, 'unit': '', 'pair': 31121, 'desc': 'Total power to user HIGH (VPP, 0.1 kWh)'},
        31121: {'name': 'energy_to_user_total_vpp_low', 'scale': 1, 'unit': '', 'pair': 31120, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'Total power to user LOW'},
        31122: {'name': 'energy_to_grid_today_vpp_high', 'scale': 1, 'unit': '', 'pair': 31123, 'desc': 'Power to grid daily HIGH (VPP, 0.1 kWh)'},
        31123: {'name': 'energy_to_grid_today_vpp_low', 'scale': 1, 'unit': '', 'pair': 31122, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'Power to grid daily LOW'},
        31124: {'name': 'energy_to_grid_total_vpp_high', 'scale': 1, 'unit': '', 'pair': 31125, 'desc': 'Total power to grid HIGH (VPP, 0.1 kWh)'},
        31125: {'name': 'energy_to_grid_total_vpp_low', 'scale': 1, 'unit': '', 'pair': 31124, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'Total power to grid LOW'},

        # Battery Cluster 1 State (31200-31223)
        # Per VPP Protocol V2.01: 31200-31201 is signed battery power (positive=charge, negative=discharge)
        31200: {'name': 'battery_power_high', 'scale': 1, 'unit': '', 'pair': 31201},
        31201: {'name': 'battery_power_low', 'scale': 1, 'unit': '', 'pair': 31200, 'combined_scale': 0.1, 'combined_unit': 'W', 'signed': True},
        # Note: 31202-31203 might be charge energy per VPP spec, but keeping as charge power for now (needs validation)
        31202: {'name': 'battery_charge_power_high', 'scale': 1, 'unit': '', 'pair': 31203, 'maps_to': 'charge_power'},
        31203: {'name': 'battery_charge_power_low', 'scale': 1, 'unit': '', 'pair': 31202, 'combined_scale': 0.1, 'combined_unit': 'W'},
        31214: {'name': 'battery_voltage_vpp', 'scale': 0.1, 'unit': 'V', 'maps_to': 'battery_voltage', 'signed': True},
        31217: {'name': 'battery_soc_vpp', 'scale': 1, 'unit': '%', 'maps_to': 'battery_soc'},
        31218: {'name': 'battery_soh', 'scale': 1, 'unit': '%', 'desc': 'Battery state of health'},
        31222: {'name': 'battery_gauge_rm_low', 'scale': 1, 'unit': '',
                'desc': 'Low word of the reserved UINT32 at 31221 (battery remaining capacity, Ah) - NOT temperature (#440)'},
        31223: {'name': 'battery_temp_vpp', 'scale': 0.1, 'unit': '°C', 'maps_to': 'battery_temp', 'signed': True,
                'desc': 'Battery environmental temperature (VPP spec: INT16, 0.1C, range -400..1250)'},

        # Battery Cluster 2 — VPP_V201_BATTERY2 (31300–31303, 31314–31322)
        **VPP_V201_BATTERY2,
    },
    'holding_registers': {
        # === Legacy REGISTERS ===
        **SPH_TL3_3000_10000['holding_registers'],

        # === V2.01 REGISTERS (30000+ range) ===
        30000: {'name': 'dtc_code', 'scale': 1, 'unit': '', 'access': 'RO',
                'desc': 'Device Type Code: 2000 for SPH-TL3', 'default': 3601},

        # Shared holding block — VPP_V201_HOLDING_1P (30099–30109, 30114, 30200–30201)
        # Confirmed: all registers including 30114 respond Read OK on SPH-TL3 (scans 251_1, 251_2).
        **VPP_V201_HOLDING_1P,
    }
}

# Export all SPH profiles
SPH_TL3_REGISTER_MAPS = {
    'SPH_TL3_3000_10000': SPH_TL3_3000_10000,
    'SPH_TL3_3000_10000_V201': SPH_TL3_3000_10000_V201,
}