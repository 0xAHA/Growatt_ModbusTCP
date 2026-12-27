"""
SPF Series Profiles - Off-grid Solar Inverters with Battery Storage

The SPF series are off-grid inverters designed for standalone solar systems.
Unlike grid-tied models, they have AC input (for grid/generator backup charging)
but no grid export capability.

Key Features:
- Off-grid operation with battery storage
- AC input for charging from grid/generator
- Load output for powering devices
- Battery charge/discharge management
- Detailed energy tracking for all power flows

Device Identification (Holding Registers):
- Firmware Version: Registers 9-11 (ASCII, 6 chars)
- Control Firmware Version: Registers 12-14 (ASCII, 6 chars)
- Serial Number: Registers 23-27 (ASCII, 10 chars, numbered 5→1)

IMPORTANT - Battery Power Sign Convention:
SPF uses INVERTED sign convention compared to VPP 2.01 standard:
- SPF Hardware: Positive = Discharge, Negative = Charge
- VPP 2.01:     Positive = Charge,    Negative = Discharge
This profile uses negative scale (-0.1) on registers 77-78 to convert SPF's
inverted convention to the standard convention used by Home Assistant and other models.

Battery Sensor Limitations:
- Battery Temperature: NOT AVAILABLE (SPF hardware does not provide battery temp sensor)
- Battery Current: Only measured during AC charging (shows 0 during PV charging or discharging)
- Battery Charge Energy: Only tracks AC charging (from grid/gen), NOT PV charging to battery
"""

# SPF 3000-6000 ES PLUS (Off-grid inverter with battery)
SPF_3000_6000_ES_PLUS = {
    'name': 'SPF 3000-6000 ES PLUS',
    'description': 'Off-grid solar inverter with battery storage and AC charging (3-6kW)',
    'notes': 'Uses 0-97 register range. Off-grid system with AC input, battery, and load output. No grid export.',
    'offgrid_protocol': True,
    # The off-grid protocol has no grid-import counter. Grid energy is split by where it
    # goes: AC charge (56-59) into the battery, AC discharge (64-67) through to the loads.
    # ShinePhone's "Imported from Grid" is their sum - matched to 0.1 kWh on today and
    # total at two operating points, with both counters moving between them (#523).
    'grid_import_from_ac_energy': True,
    'input_registers': {
        # System Status
        0: {'name': 'inverter_status', 'scale': 1, 'unit': '', 'desc': '0=Standby, 1=No Use, 2=Discharge, 3=Fault, 4=Flash, 5=PV Charge, 6=AC Charge, 7=Combine Charge, 8=Combine Charge+Bypass, 9=PV Charge+Bypass, 10=AC Charge+Bypass, 11=Bypass, 12=PV Charge+Discharge'},

        # PV String 1
        1: {'name': 'pv1_voltage', 'scale': 0.1, 'unit': 'V', 'desc': 'PV string 1 voltage'},
        7: {'name': 'pv1_current', 'scale': 0.1, 'unit': 'A', 'desc': 'PV string 1 current'},
        3: {'name': 'pv1_power_high', 'scale': 1, 'unit': '', 'pair': 4, 'desc': 'PV1 charge power (HIGH word)'},
        4: {'name': 'pv1_power_low', 'scale': 1, 'unit': '', 'pair': 3, 'combined_scale': 0.1, 'combined_unit': 'W', 'desc': 'PV1 charge power (LOW word)'},

        # PV String 2
        2: {'name': 'pv2_voltage', 'scale': 0.1, 'unit': 'V', 'desc': 'PV string 2 voltage'},
        8: {'name': 'pv2_current', 'scale': 0.1, 'unit': 'A', 'desc': 'PV string 2 current'},
        5: {'name': 'pv2_power_high', 'scale': 1, 'unit': '', 'pair': 6, 'desc': 'PV2 charge power (HIGH word)'},
        6: {'name': 'pv2_power_low', 'scale': 1, 'unit': '', 'pair': 5, 'combined_scale': 0.1, 'combined_unit': 'W', 'desc': 'PV2 charge power (LOW word)'},

        # AC Output Power (active power to loads)
        9: {'name': 'load_power_high', 'scale': 1, 'unit': '', 'pair': 10, 'desc': 'AC output active power (HIGH word)'},
        10: {'name': 'load_power_low', 'scale': 1, 'unit': '', 'pair': 9, 'combined_scale': 0.1, 'combined_unit': 'W', 'desc': 'AC output active power (LOW word)'},

        # AC Output Apparent Power (to loads)
        11: {'name': 'ac_apparent_power_high', 'scale': 1, 'unit': '', 'pair': 12, 'desc': 'AC output apparent power (HIGH word)'},
        12: {'name': 'ac_apparent_power_low', 'scale': 1, 'unit': '', 'pair': 11, 'combined_scale': 0.1, 'combined_unit': 'VA', 'desc': 'AC output apparent power (LOW word)'},

        # AC Charge Power (from grid/generator to battery)
        13: {'name': 'ac_charge_power_high', 'scale': 1, 'unit': '', 'pair': 14, 'desc': 'AC charge power (HIGH word)'},
        14: {'name': 'ac_charge_power_low', 'scale': 1, 'unit': '', 'pair': 13, 'combined_scale': 0.1, 'combined_unit': 'W', 'desc': 'AC charge power (LOW word)'},

        # Battery
        17: {'name': 'battery_voltage', 'scale': 0.01, 'unit': 'V', 'desc': 'Battery voltage (note: 0.01 scale for precision)'},
        18: {'name': 'battery_soc', 'scale': 1, 'unit': '%', 'desc': 'Battery state of charge'},
        # SPF uses INVERTED sign convention vs VPP 2.01: positive=discharge, negative=charge
        # Using negative scale (-0.1) to flip sign so coordinator interprets correctly
        77: {'name': 'battery_power_high', 'scale': 1, 'unit': '', 'pair': 78, 'signed': True, 'desc': 'Battery power (HIGH word, signed)'},
        78: {'name': 'battery_power_low', 'scale': 1, 'unit': '', 'pair': 77, 'combined_scale': -0.1, 'combined_unit': 'W', 'signed': True, 'desc': 'Battery power (LOW word, SPF: +discharge/-charge, inverted to standard convention)'},

        # Grid Input (AC input from grid/generator)
        20: {'name': 'grid_voltage', 'scale': 0.1, 'unit': 'V', 'desc': 'AC input voltage (grid/generator)'},
        21: {'name': 'grid_frequency', 'scale': 0.01, 'unit': 'Hz', 'desc': 'AC input frequency'},
        36: {'name': 'ac_input_power_high', 'scale': 1, 'unit': '', 'pair': 37, 'desc': 'AC input power (HIGH word)'},
        37: {'name': 'ac_input_power_low', 'scale': 1, 'unit': '', 'pair': 36, 'combined_scale': 0.1, 'combined_unit': 'W', 'desc': 'AC input power (LOW word)'},

        # AC Output (to load)
        22: {'name': 'ac_voltage', 'scale': 0.1, 'unit': 'V', 'desc': 'AC output voltage'},
        23: {'name': 'ac_frequency', 'scale': 0.01, 'unit': 'Hz', 'desc': 'AC output frequency'},
        24: {'name': 'output_dc_voltage', 'scale': 0.1, 'unit': 'V', 'desc': 'Output DC voltage (battery voltage to inverter)'},

        # Temperatures
        25: {'name': 'inverter_temp', 'scale': 0.1, 'unit': '°C', 'desc': 'Inverter temperature', 'signed': True},
        26: {'name': 'dcdc_temp', 'scale': 0.1, 'unit': '°C', 'desc': 'DC-DC converter temperature', 'signed': True},

        # Load Percentage
        27: {'name': 'load_percentage', 'scale': 0.1, 'unit': '%', 'desc': 'Load percentage of rated capacity'},

        # Work Time Total (inverter operating hours)
        30: {'name': 'time_total_high', 'scale': 1, 'unit': '', 'pair': 31, 'desc': 'Total work time (HIGH word)'},
        31: {'name': 'time_total_low', 'scale': 1, 'unit': '', 'pair': 30, 'combined_scale': 0.5, 'combined_unit': 's', 'desc': 'Total work time (LOW word, in seconds)'},

        # Buck Converter Temperatures (MPPT temperatures)
        32: {'name': 'buck1_temp', 'scale': 0.1, 'unit': '°C', 'desc': 'Buck1 temperature (PV1 MPPT)', 'signed': True},
        33: {'name': 'buck2_temp', 'scale': 0.1, 'unit': '°C', 'desc': 'Buck2 temperature (PV2 MPPT)', 'signed': True},

        # AC Output Current
        34: {'name': 'ac_current', 'scale': 0.1, 'unit': 'A', 'desc': 'AC output current (to loads)'},
        35: {'name': 'inverter_current', 'scale': 0.1, 'unit': 'A', 'desc': 'Inverter output current'},

        # Fault & Warning Codes
        40: {'name': 'fault_bit', 'scale': 1, 'unit': '', 'desc': 'Fault bit field'},
        41: {'name': 'warning_bit', 'scale': 1, 'unit': '', 'desc': 'Warning bit field'},
        42: {'name': 'fault_code', 'scale': 1, 'unit': '', 'desc': 'Fault value/code'},
        43: {'name': 'warning_code', 'scale': 1, 'unit': '', 'desc': 'Warning value/code'},

        # === Energy Counters (all 32-bit pairs) ===

        # Solar Energy
        48: {'name': 'energy_today_high', 'scale': 1, 'unit': '', 'pair': 49, 'desc': 'Solar energy today (HIGH word)'},
        49: {'name': 'energy_today_low', 'scale': 1, 'unit': '', 'pair': 48, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'Solar energy today (LOW word)'},
        50: {'name': 'energy_total_high', 'scale': 1, 'unit': '', 'pair': 51, 'desc': 'Solar energy total (HIGH word)'},
        51: {'name': 'energy_total_low', 'scale': 1, 'unit': '', 'pair': 50, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'Solar energy total (LOW word)'},

        # Battery Charge Energy (from grid/generator via AC charging)
        # Note: SPF only measures AC charging energy (from grid/gen), not PV charging to battery
        # Named charge_energy_* (not ac_charge_energy_*) for battery_charge sensor compatibility
        56: {'name': 'charge_energy_today_high', 'scale': 1, 'unit': '', 'pair': 57, 'desc': 'Battery charge energy today (HIGH word) - AC charge only on SPF'},
        57: {'name': 'charge_energy_today_low', 'scale': 1, 'unit': '', 'pair': 56, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'Battery charge energy today (LOW word) - AC charge only on SPF'},
        58: {'name': 'charge_energy_total_high', 'scale': 1, 'unit': '', 'pair': 59, 'desc': 'Battery charge energy total (HIGH word) - AC charge only on SPF'},
        59: {'name': 'charge_energy_total_low', 'scale': 1, 'unit': '', 'pair': 58, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'Battery charge energy total (LOW word) - AC charge only on SPF'},

        # Battery Discharge Energy
        60: {'name': 'discharge_energy_today_high', 'scale': 1, 'unit': '', 'pair': 61, 'desc': 'Battery discharge energy today (HIGH word)'},
        61: {'name': 'discharge_energy_today_low', 'scale': 1, 'unit': '', 'pair': 60, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'Battery discharge energy today (LOW word)'},
        62: {'name': 'discharge_energy_total_high', 'scale': 1, 'unit': '', 'pair': 63, 'desc': 'Battery discharge energy total (HIGH word)'},
        63: {'name': 'discharge_energy_total_low', 'scale': 1, 'unit': '', 'pair': 62, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'Battery discharge energy total (LOW word)'},

        # AC Discharge Energy (from battery to load via inverter)
        64: {'name': 'ac_discharge_energy_today_high', 'scale': 1, 'unit': '', 'pair': 65, 'desc': 'AC discharge energy today (HIGH word)'},
        65: {'name': 'ac_discharge_energy_today_low', 'scale': 1, 'unit': '', 'pair': 64, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'AC discharge energy today (LOW word)'},
        66: {'name': 'ac_discharge_energy_total_high', 'scale': 1, 'unit': '', 'pair': 67, 'desc': 'AC discharge energy total (HIGH word)'},
        67: {'name': 'ac_discharge_energy_total_low', 'scale': 1, 'unit': '', 'pair': 66, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'AC discharge energy total (LOW word)'},

        # ACChrCurr, "AC charge battery current" in the off-grid protocol. Not battery
        # current: 0 while discharging, and on an SPE it did not follow AC charging (#530).
        68: {'name': 'ac_charge_battery_current', 'scale': 0.1, 'unit': 'A', 'desc': 'AC charge battery current (ACChrCurr)'},
        69: {'name': 'ac_discharge_power_high', 'scale': 1, 'unit': '', 'pair': 70, 'desc': 'AC discharge power (HIGH word)'},
        70: {'name': 'ac_discharge_power_low', 'scale': 1, 'unit': '', 'pair': 69, 'combined_scale': 0.1, 'combined_unit': 'W', 'desc': 'AC discharge power (LOW word)'},

        # Fan Speeds
        81: {'name': 'mppt_fan_speed', 'scale': 1, 'unit': '%', 'desc': 'MPPT fan speed percentage'},
        82: {'name': 'inverter_fan_speed', 'scale': 1, 'unit': '%', 'desc': 'Inverter fan speed percentage'},

        # Operational Discharge Energy (Equipment Operation Discharge)
        85: {'name': 'op_discharge_energy_today_high', 'scale': 1, 'unit': '', 'pair': 86, 'desc': 'Operational discharge energy today (HIGH word)'},
        86: {'name': 'op_discharge_energy_today_low', 'scale': 1, 'unit': '', 'pair': 85, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'Operational discharge energy today (LOW word)'},
        87: {'name': 'op_discharge_energy_total_high', 'scale': 1, 'unit': '', 'pair': 88, 'desc': 'Operational discharge energy total (HIGH word)'},
        88: {'name': 'op_discharge_energy_total_low', 'scale': 1, 'unit': '', 'pair': 87, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'Operational discharge energy total (LOW word)'},

        # Generator Energy (from grid/generator input) - Issue #145
        # For SPF 6000 ES Plus and similar models with generator input
        92: {'name': 'generator_discharge_today_high', 'scale': 1, 'unit': '', 'pair': 93, 'desc': 'Generator discharge energy today (HIGH word)'},
        93: {'name': 'generator_discharge_today_low', 'scale': 1, 'unit': '', 'pair': 92, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'Generator discharge energy today (LOW word)'},
        94: {'name': 'generator_discharge_total_high', 'scale': 1, 'unit': '', 'pair': 95, 'desc': 'Generator discharge energy total (HIGH word)'},
        95: {'name': 'generator_discharge_total_low', 'scale': 1, 'unit': '', 'pair': 94, 'combined_scale': 0.1, 'combined_unit': 'kWh', 'desc': 'Generator discharge energy total (LOW word)'},

        # Generator Power and Voltage (16-bit single registers)
        96: {'name': 'generator_power', 'scale': 1, 'unit': 'W', 'desc': 'Current generator power output'},
        97: {'name': 'generator_voltage', 'scale': 0.1, 'unit': 'V', 'desc': 'Current generator voltage'},

        # BMS_BatteryCurr, BMS average current, signed, + charging (#530). Read on its own
        # ('optional_read') so a unit without it cannot fail the poll. Negative scale turns
        # it into this integration's convention, + discharging. On an SPE 8000-12000 ES it
        # matched a JK BMS within 1-4 %: -7.2 vs -7.12 A, -0.9 vs -0.97 A, +38.3 vs +38.52 A.
        205: {'name': 'battery_current', 'scale': -0.1, 'unit': 'A', 'signed': True,
              'optional_read': True,
              'desc': 'Battery current from the BMS (BMS_BatteryCurr); + discharging after scaling'},
    },
    'holding_registers': {
        # System Control
        0: {'name': 'on_off', 'scale': 1, 'unit': '', 'access': 'RW', 'desc': '0=Off, 1=On'},
        # NOT the active power rate. The off-grid table gives 3-6 as UtiOutStart,
        # UtiOutEnd, UtiChargeStart and UtiChargeEnd - hours, 0-23, shown in ShinePhone as
        # the output and charging period times. Mapped as a power rate, the entity read 0 %
        # at full output, and writing "100 %" would have written hour 100 into the
        # inverter's output schedule (#444).
        #
        # Named rather than deleted so the next person sees what the register is. No control
        # is offered for it yet: the four are a schedule and belong together as time
        # entities, not as four bare numbers.
        3: {'name': 'uti_out_start', 'scale': 1, 'unit': 'h', 'access': 'RW',
            'desc': 'Utility output period start hour (LCD program 50), 0-23'},

        # BLU / LBU selection, added by firmware 100.08/101.07 (#437).
        #
        # The protocol table calls this register `uwLoadFirst` and documents three values -
        # 0 charge first, 1 load first, 2 feed first. Those are the same three orderings the
        # SPE profile exposes as BLU / LBU / LUB (Battery-Load-Utility, Load-Battery-Utility,
        # Load-Utility-Battery), so the naming differs but the register does not.
        #
        # Only the first two are offered here. The reporter's SPF 6000 ES Plus shows exactly
        # two on its screen and has no LUB, confirmed by writing each value and reading the
        # display back - so offering a third would let someone write a mode this hardware
        # does not have.
        116: {'name': 'spf_blu_lbu_mode', 'scale': 1, 'unit': '', 'access': 'RW',
              'desc': 'BLU/LBU energy priority (uwLoadFirst): 0=BLU (battery first), 1=LBU (load first)',
              'values': {0: 'BLU', 1: 'LBU'}},

        # Output Priority Configuration
        1: {'name': 'output_config', 'scale': 1, 'unit': '', 'access': 'RW',
            'desc': 'Output source priority',
            'values': {
                0: 'SBU (Battery First)',
                1: 'SOL (Solar First)',
                2: 'UTI (Utility First)',
                3: 'SUB (Solar & Utility First)'
            }},

        # Charge Priority Configuration
        2: {'name': 'charge_config', 'scale': 1, 'unit': '', 'access': 'RW',
            'desc': 'Charge source priority',
            'values': {
                0: 'CSO (Solar First)',
                1: 'SNU (Solar & Utility)',
                2: 'OSO (Solar Only)'
            }},

        # AC Input Mode
        8: {'name': 'ac_input_mode', 'scale': 1, 'unit': '', 'access': 'RW',
            'desc': 'AC input mode selection',
            'values': {
                0: 'APL (Appliance)',
                1: 'UPS',
                2: 'GEN (Generator)'
            }},

        # === DEVICE IDENTIFICATION ===

        # Firmware Version (ASCII, 2 chars per register = 6 chars total)
        9: {'name': 'firmware_version_high', 'scale': 1, 'unit': '', 'access': 'RO', 'desc': 'Firmware version HIGH (ASCII)'},
        10: {'name': 'firmware_version_medium', 'scale': 1, 'unit': '', 'access': 'RO', 'desc': 'Firmware version MEDIUM (ASCII)'},
        11: {'name': 'firmware_version_low', 'scale': 1, 'unit': '', 'access': 'RO', 'desc': 'Firmware version LOW (ASCII)'},

        # Control Firmware Version (ASCII, 2 chars per register = 6 chars total)
        12: {'name': 'control_firmware_version_high', 'scale': 1, 'unit': '', 'access': 'RO', 'desc': 'Control firmware version HIGH (ASCII)'},
        13: {'name': 'control_firmware_version_medium', 'scale': 1, 'unit': '', 'access': 'RO', 'desc': 'Control firmware version MEDIUM (ASCII)'},
        14: {'name': 'control_firmware_version_low', 'scale': 1, 'unit': '', 'access': 'RO', 'desc': 'Control firmware version LOW (ASCII)'},

        # Serial Number (ASCII, 2 chars per register = 10 chars total)
        # Note: Numbered 5 to 1 (register 23 = serial_5, register 27 = serial_1)
        23: {'name': 'serial_number_5', 'scale': 1, 'unit': '', 'access': 'RO', 'desc': 'Serial number chars 1-2 (ASCII)'},
        24: {'name': 'serial_number_4', 'scale': 1, 'unit': '', 'access': 'RO', 'desc': 'Serial number chars 3-4 (ASCII)'},
        25: {'name': 'serial_number_3', 'scale': 1, 'unit': '', 'access': 'RO', 'desc': 'Serial number chars 5-6 (ASCII)'},
        26: {'name': 'serial_number_2', 'scale': 1, 'unit': '', 'access': 'RO', 'desc': 'Serial number chars 7-8 (ASCII)'},
        27: {'name': 'serial_number_1', 'scale': 1, 'unit': '', 'access': 'RO', 'desc': 'Serial number chars 9-10 (ASCII)'},

        # Battery Low Voltage/SOC Switch to Utility (Battery to Grid)
        # BATTERY TYPE DEPENDENT (see register 39)
        # Non-Lithium (AGM/FLD/USE/USE2): 200-640 = 20.0V - 64.0V (scale 0.1V)
        # Lithium: 0-1000 = 0% - 100% (scale 0.1%)
        37: {'name': 'bat_low_to_uti', 'scale': 0.1, 'unit': 'V/%', 'access': 'RW',
             'valid_range': (0, 1000),
             'desc': 'Battery to Grid: SOC level to switch from battery to utility. Non-Lithium: 20.0-64.0V, Lithium: 0-100%',
             'battery_dependent': True},

        # Max Total Charge Current — LCD "Program 02" (#376)
        #
        # Total across both chargers: "Max. charging current = utility charging current +
        # solar charging current". Caps register 38 when set lower — the manual states that
        # if Program 02 is below Program 11, the inverter uses Program 02 for the utility
        # charger too.
        #
        # Range is from the SPF 6000ES Plus LCD manual: 10A~100A, step 1A, default 60A.
        # NOT the 0~400 in the off-grid protocol document, which covers the whole family.
        # The floor of 10 matters: this panel scrolls to 999 and silently discards an
        # out-of-range save, so values below 10 would look accepted and do nothing.
        #
        # Confirmed for the 6000 only. The reporter notes the SPF 3000ES is "much more
        # restricted regarding amperage", and that manual has not been seen. Shipping the
        # 6000 range is safe because out-of-range writes are cleanly rejected — the register
        # keeps its previous value, so write verification reverts the entity visibly rather
        # than leaving a setting that appears to have applied.
        #
        # Cannot be set at all when battery type (39) is Lithium; see WRITABLE_REGISTERS.
        34: {'name': 'max_charge_current', 'scale': 1, 'unit': 'A', 'access': 'RW',
             'valid_range': (10, 400),
             'desc': 'Max total charge current, solar + utility (LCD Program 02). '
                     '10-100A confirmed on SPF 6000ES Plus; unavailable on Lithium'},

        # Bulk and float charging voltage — LCD "Program 19" and "Program 20" (#384).
        #
        # 48.0-58.4V on both, confirmed by comparing the SPF 6000ES Plus and SPF 3000-5000 ES
        # manuals directly: Programs 19 and 20 are identical, so these do not vary across the
        # family the way max charge current does. Read 555 and 551 on a 6000ES Plus (55.5V
        # bulk, 55.1V float), inside that range.
        #
        # Settable only on a self-defined battery type — both programs say "If self-defined
        # is selected in program 5". Exposed disabled by default; see WRITABLE_REGISTERS.
        35: {'name': 'bulk_charge_voltage', 'scale': 0.1, 'unit': 'V', 'access': 'RW',
             'valid_range': (480, 584),
             'desc': 'Bulk / C.V. charging voltage (LCD Program 19). 48.0-58.4V, default '
                     '56.4V. Requires a self-defined battery type'},
        36: {'name': 'float_charge_voltage', 'scale': 0.1, 'unit': 'V', 'access': 'RW',
             'valid_range': (480, 584),
             'desc': 'Float charging voltage (LCD Program 20). 48.0-58.4V, default 54.0V. '
                     'Requires a self-defined battery type'},

        # AC Charge Current — LCD "Program 11", 0A~80A per the same manual, which confirms
        # the limit this profile already assumed.
        #
        # The 80 was challenged on #444 by an SPF 5000 ES owner whose ShinePhone offers
        # 0-100 A, and it survived the challenge because he tested the hardware rather than
        # quoting the screen. Written over Modbus the register takes 100 and reads 100 back.
        # He then forced the grid to charge and watched the battery current for three
        # minutes: 76.7 A, 77.9 A, 78.5 A — it never approached 100, and the combined
        # charge ceiling was not what held it (83 A total against a 100 A limit). His
        # manual, SPF 3500/5000 ES v4.0, gives Program 11 as 0-80 A on this model.
        #
        # So the register stores a value the hardware will not deliver, and the entity
        # follows the hardware. Do not widen this to match an app screen; widen it only if
        # a device is measured charging above 80 A from the grid.
        38: {'name': 'ac_charge_current', 'scale': 1, 'unit': 'A', 'access': 'RW',
             'valid_range': (0, 80),
             'desc': 'AC charging current limit (SPF 6000 hardware max: 80A, stored directly)'},

        # Battery Type
        39: {'name': 'battery_type', 'scale': 1, 'unit': '', 'access': 'RW',
             'desc': 'Battery type selection (can only be set in standby state)',
             'values': {
                 0: 'AGM',
                 1: 'Flooded (FLD)',
                 2: 'User Defined',
                 3: 'Lithium',
                 4: 'User Defined 2'
             }},

        # NOTE: Device Type Code (DTC) is at INPUT register 44, not holding registers
        # DTC is used during auto-detection only (034xx for SPF 3-6K ES PLUS series)
        # Holding register 43 may contain DTC as fallback on some firmware versions

        # Battery Undervoltage Cut-Off — the third of the three thresholds ShinePhone shows
        # together, and the one that decides how deep the battery discharges in an outage.
        #
        # The off-grid table calls it `wBatLowCutOff` / "Bat cutoff" and gives no scale or
        # range, so the scale comes from a device: an SPF 5000 ES on Lithium (register 39 =
        # 3) read 100 here while its app showed 10 %, alongside 37 = 350 for 35 % and
        # 95 = 850 for 85 % — all three at 0.1, all three matching the app exactly (#444).
        #
        # BATTERY TYPE DEPENDENT, on the same footing as 37 and 95 rather than on its own
        # evidence: only the Lithium half is confirmed. The reporter also found register 94
        # holding 420 against his manual's 42.0 V Low DC Cut-Off (Li Mode), which is what a
        # voltage twin of this setting looks like — so a non-Lithium system may well put
        # volts here as the other two do. If an AGM or Flooded owner reports this entity
        # showing a percentage where the panel shows volts, it is this assumption that is
        # wrong, not the scale.
        #
        # The value was already reaching the diagnostics under a name borrowed from another
        # profile (`load_first_battery_minimum_soc`), so this surfaces a reading that was
        # being taken anyway rather than adding a register to the poll.
        82: {'name': 'bat_low_cutoff', 'scale': 0.1, 'unit': 'V/%', 'access': 'RW',
             'valid_range': (0, 1000),
             'desc': 'Battery undervoltage cut-off point. Lithium: 0-100%, Non-Lithium: '
                     '20.0-64.0V (assumed, as for registers 37 and 95)',
             'battery_dependent': True},

        # Generator Charge Current
        #
        # Reads 65535 — 0xFFFF — on an SPF 5000 ES, which is the all-ones "not supported"
        # pattern rather than a 65 kA charge limit (#444). Withheld on that value; see
        # GEN_CHARGE_CURRENT_NOT_SUPPORTED in growatt_modbus.py.
        83: {'name': 'gen_charge_current', 'scale': 1, 'unit': 'A', 'access': 'RW',
             'valid_range': (0, 80),
             'desc': 'Generator charging current limit (SPF 6000 hardware max: 80A, stored directly)'},

        # AC to Battery Voltage/SOC Switch Point (Grid to Battery)
        # BATTERY TYPE DEPENDENT (see register 39)
        # Non-Lithium (AGM/FLD/USE/USE2): 200-640 = 20.0V - 64.0V (scale 0.1V)
        # Lithium: 0-1000 = 0% - 100% (scale 0.1%)
        95: {'name': 'ac_to_bat_volt', 'scale': 0.1, 'unit': 'V/%', 'access': 'RW',
             'valid_range': (0, 1000),
             'desc': 'Grid to Battery: SOC level to switch back from utility to battery mode. Non-Lithium: 20.0-64.0V, Lithium: 0-100%',
             'battery_dependent': True},
    }
}

# Export register maps for import by __init__.py
SPF_REGISTER_MAPS = {
    'SPF_3000_6000_ES_PLUS': SPF_3000_6000_ES_PLUS,
}
