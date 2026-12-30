"""Device profiles for Growatt inverters."""
import logging
from typing import Dict, Set

_LOGGER = logging.getLogger(__name__)

# ============================================================================
# SENSOR GROUPS
# ============================================================================

BASIC_PV_SENSORS: Set[str] = {
    "pv1_voltage", "pv1_current", "pv1_power",
    "pv2_voltage", "pv2_current", "pv2_power",
    "pv_total_power",
}

PV3_SENSORS: Set[str] = {
    "pv3_voltage", "pv3_current", "pv3_power",
    "pv3_energy_today",  # disabled-by-default; condition-gated on actual non-zero data
    "pv3_energy_total",  # disabled-by-default; condition-gated on actual non-zero data
}

PV4_SENSORS: Set[str] = {
    "pv4_voltage", "pv4_current", "pv4_power",
    "pv4_energy_today",  # disabled-by-default; condition-gated on actual non-zero data
    "pv4_energy_total",  # disabled-by-default; condition-gated on actual non-zero data
}

BASIC_AC_SENSORS: Set[str] = {
    "ac_voltage", "ac_current", "ac_power", "ac_frequency",
}

GRID_SENSORS: Set[str] = {
    "grid_power", "grid_export_power", "grid_import_power",
}

POWER_FLOW_SENSORS: Set[str] = {
    "power_to_grid", "power_to_load", "power_to_user",
}

SPH_HU_CT_SENSORS: Set[str] = {
    "ct_grid_import_l1", "ct_grid_import_l2",
    "ct_grid_export_l1", "ct_grid_export_l2",
    "inverter_to_load_l1", "inverter_to_load_l2",
}

CONSUMPTION_SENSORS: Set[str] = {
    "self_consumption", "self_consumption_percentage", "house_consumption",
}

ENERGY_SENSORS: Set[str] = {
    "energy_today", "energy_total",
}

PV_DC_ENERGY_SENSORS: Set[str] = {
    "pv_energy_total",  # Epv — raw DC input from panels (separate from Eac energy_total)
    "pv1_energy_today", "pv2_energy_today",  # Per-string DC energy today (disabled-by-default)
}

# Per-MPPT lifetime energy totals — only MIN TL-X/TL-XH register maps have these (3057-3066)
PV_MPPT_TOTAL_SENSORS: Set[str] = {
    "pv1_energy_total", "pv2_energy_total",  # disabled-by-default; condition-gated on non-zero data
}

# Per-MPPT daily and lifetime energy for three inputs, input 59-70 (MID, #525)
PV_MPPT_ENERGY_3_SENSORS: Set[str] = {
    "pv1_energy_today", "pv2_energy_today", "pv3_energy_today",
    "pv1_energy_total", "pv2_energy_total", "pv3_energy_total",
}

ENERGY_BREAKDOWN_SENSORS: Set[str] = {
    "grid_energy_today", "grid_energy_total",
    "energy_to_grid_today", "energy_to_grid_total",
    "grid_import_energy_today", "grid_import_energy_total",
    "load_energy_today", "load_energy_total",
}

BATTERY_SENSORS: Set[str] = {
    "battery_voltage", "battery_current", "battery_soc",
    # BMS fuel gauge, in Ah (#403)
    "bms_gauge_rm", "bms_gauge_fcc",
    "battery_temp", "battery_power",
    "battery_charge_power", "battery_discharge_power",
    "battery_charge_today", "battery_discharge_today",
    "battery_charge_total", "battery_discharge_total",
    # Battery management diagnostic
    "priority_mode",
    # WIT: Battery SOH and BMS voltage
    "battery_soh", "battery_voltage_bms",
    # AC charge energy — SPH reads these from registers 112-115, SPF/SPE from their own
    # off-grid range.
    "ac_charge_energy_today", "ac_charge_energy_total",
    # NOT here: ac_discharge_energy_total. Protocol V1.39 has no AC-discharge counter at
    # all — there is an EACharge_Total but no EADischarge anywhere in the input table. Only
    # the off-grid protocol defines one (registers 66/67), so it belongs to SPF and SPE and
    # is listed in their own groups below.
    #
    # While it sat here, 21 grid-tied profiles created the sensor with nothing behind it.
    # It read 0.0 every poll, and _protect_energy_totals latched a single garbage frame
    # (3215 << 16) and restored it forever after — one reporter saw 21,069,824 kWh on a
    # 12 kWh battery, a value the integration could never clear on its own (#390).
}

_EXTRA_BATTERY_FIELDS = (
    'voltage', 'current', 'power', 'soc', 'soh', 'temp',
    'charge_energy_today', 'charge_energy_total',
    'discharge_energy_today', 'discharge_energy_total',
)

BATTERY2_SENSORS: Set[str] = {f"battery2_{f}" for f in _EXTRA_BATTERY_FIELDS}
# Pack 1's own energy counters (VPP 31202-31209) on multi-pack MOD/MID. Only the maps that
# define them as *_vpp_* registers get these (#451).
BATTERY1_ENERGY_SENSORS: Set[str] = {
    "battery1_charge_energy_today", "battery1_charge_energy_total",
    "battery1_discharge_energy_today", "battery1_discharge_energy_total",
}
BATTERY3_SENSORS: Set[str] = {f"battery3_{f}" for f in _EXTRA_BATTERY_FIELDS}
BATTERY4_SENSORS: Set[str] = {f"battery4_{f}" for f in _EXTRA_BATTERY_FIELDS}

# Subtracted from a profile's sensor set when the hardware has no battery temperature
# available over Modbus.
#
# Removing the register is not enough on its own. battery_temp's sensor condition is
# `hasattr(data, 'battery_temp')`, and battery_temp is a GrowattData field with a 0.0
# default — so the attribute always exists and the gate can never fail. The sensor gets
# created regardless of whether any register populated it, and reports 0.0 °C.
#
# That is worse than a missing sensor: a dashboard shows a battery sitting at zero
# degrees rather than an entity that no longer exists (#362). The sensor set is the only
# hard filter available, so exclusion has to happen here.
NO_BATTERY_TEMP: Set[str] = {"battery_temp"}

# Boost and IPM temperature do not exist on the off-grid protocol (#443).
#
# TEMPERATURE_SENSORS carries both, and the off-grid families inherit that group whole -
# but the off-grid register table has no Boost or IPM temperature at all. Its temperatures
# are InvTemp (25), DcDc (26), Buck1/Buck2 (32/33) and, further out, TxTemp, LLCTemp and
# EnvTemp. Nothing maps to these two names, so `_find_register_by_name` returns None, the
# field keeps its 0.0 default and both sensors report 0.0 C for ever.
#
# Confirmed on hardware rather than inferred from the default: @takisbg's SPF 6000 ES PLUS
# shows Boost 0.0 C and IPM 0.0 C in the same Diagnostic card where DC-DC reads 21.8 C and
# Inverter reads 37.1 C - so the two with registers work and the two without do not.
#
# Do NOT map these to holding 94/95 to "fix" them. `profiles/helpers.py` uses those
# addresses for ipm_temp and boost_temp on other families; on off-grid, holding 94 and 95
# are the low-voltage cut-off and uwAC2BatVolt, which would publish a battery threshold as
# a temperature.
NO_BOOST_OR_IPM_TEMP: Set[str] = {"boost_temp", "ipm_temp"}

# Dry contact relay state, input 3119 (V1.39, TL-X/TL-XH group). Offered only on the profiles
# whose map defines the register. It was in STATUS_SENSORS, which put it on every profile -
# and dry_contact_state is a dataclass field, so 24 profiles with no register showed a
# permanent "Off" that was never read (#470). SPH-TL3 and SPH V2.01 also mapped 3119 but do
# not implement that range: Illegal Function on #467, and zeros or one value repeated across
# 3071-3119 on three DTC 3501 scans (#470).
DRY_CONTACT_SENSORS: Set[str] = {"dry_contact_state"}

# SPA CT2 (input 2102/2103): AC output of a second, AC-coupled inverter beside the SPA (#510).
SPA_EXTRA_INVERTER_SENSORS: Set[str] = {"extra_inverter_power"}

# SPH-TL3 has no phase voltage to publish (#442, #447, #514).
#
# Input 38/42/46, which V1.39 calls phase voltage, carry line-to-line voltage on this
# firmware: ~396 V on a 230/400 V supply, and equal to the VPP line-voltage registers
# 31106-31108 at the same instant (#447). The per-phase powers were never readings either -
# only 40/41 is populated, so all three came from the V x I fallback, about sqrt(3) high.
# The line voltages are published as AC Voltage RS/ST/TR instead; the legacy map feeds them
# from 38/42/46, the V2.01 map from 31106-31108. Taking the keys out of the sensor set is
# what lets setup remove the entities already registered.
SPH_TL3_NO_PHASE_SENSORS: Set[str] = {
    "ac_voltage_r", "ac_voltage_s", "ac_voltage_t",
    "ac_power_r", "ac_power_s", "ac_power_t",
}

# Storage-range system fault words, input 1001-1008, published raw in hex (#518). On an
# SPH 10000TL3 in Error 428, Fault Code (input 105) stayed 0 and only these words changed.
# Disabled by default: the bit table is undocumented, so they are for reading out to support.
SPH_TL3_FAULT_WORD_SENSORS: Set[str] = {
    "storage_fault_word_0", "storage_fault_word_1", "storage_fault_word_2",
    "storage_fault_word_3", "storage_fault_word_4", "storage_fault_word_5",
    "storage_fault_word_6", "storage_fault_word_7",
}

# dcdc_temp is NOT in TEMPERATURE_SENSORS, and must not be put back there.
#
# It was, briefly, and the consequences were the exact bug the change above exists to
# prevent. The #362 fix identified register 3176 on MOD/MID as the DC-DC stage and added
# "dcdc_temp" to the shared TEMPERATURE_SENSORS group — which almost every profile
# includes. Only three register maps define the register at all, so every other model
# gained a "DC-DC Temperature" entity reporting 0.0 °C: a phantom created while fixing a
# phantom, verified on the two profiles that have the register and on none of the
# twenty-six that don't.
#
# Opt in per profile instead. A sensor group shared by everything is the wrong home for
# a sensor only a few models can populate, because adding to it is silent and the failure
# is invisible — nothing errors, an entity simply reports freezing forever.
# dcdc_temp_b (input 3177, BDC TempB) rides with it: the only profiles that opt in share
# the MOD/MID TL3-XH map, which defines both registers (#517).
DCDC_TEMP_SENSOR: Set[str] = {"dcdc_temp", "dcdc_temp_b"}

# The part of the BMS block checked on SPH 3000-6000 with 48 V packs (#486). A subset of
# BMS_SENSORS: the rest did not decode to anything sane on that hardware.
SPH_LV_BMS_SENSORS: Set[str] = {
    "bms_cycle_count", "bms_soh", "bms_constant_volt",
    "bms_max_cell_volt", "bms_min_cell_volt", "bms_module_num",
}

BMS_SENSORS: Set[str] = {
    "bms_status", "bms_error", "bms_warn_info",
    "bms_max_current", "bms_cycle_count", "bms_soh",
    "bms_constant_volt", "bms_max_cell_volt", "bms_min_cell_volt",
    "bms_module_num", "bms_battery_count",
    "bms_max_soc", "bms_min_soc",
}

# The part of the BMS block the SPH-TL3 and SPA maps define (1083/1085/1095/1096).
#
# Every BMS sensor is created only when its register is mapped, so offering the full
# BMS_SENSORS changed nothing while the map stood still - until a key was withdrawn. The
# SPH-TL3 cell voltages were mapped in v2.0.1-b2 and withdrawn in b3 (#403); the entities
# they created stayed in the registry as Unavailable, because the key was still in the
# sensor set and setup's cleanup only removes keys a profile does not offer (#514).
# tests/test_sph_tl3_phase_and_bms_sets.py holds every profile's BMS keys to its map.
BMS_STATUS_HEALTH_SENSORS: Set[str] = {
    "bms_status", "bms_error", "bms_cycle_count", "bms_soh",
}

TEMPERATURE_SENSORS: Set[str] = {
    "inverter_temp", "ipm_temp", "boost_temp",
    # dcdc_temp deliberately absent — see DCDC_TEMP_SENSOR below. It was added here with
    # the note "only appears where a profile actually defines the register, so this is a
    # no-op elsewhere", which is the belief this whole file warns against: membership of
    # the sensor set is what creates the entity, and the register only decides whether it
    # has a value. It was not a no-op; it put 0.0 °C on twenty-six profiles.
}

STATUS_SENSORS: Set[str] = {
    "status", "grid_connection_status", "last_update", "derating_mode", "fault_code", "warning_code",
    # WIT debug/safety registers (read-only, disabled by default)
    "ntognd_detect", "nonstd_vac_enable", "enable_spec_set", "fast_mppt_enable",
    # Insulation/leakage diagnostics (ISO/DCI/GFCI — reg 3087-3091, disabled by default)
    #
    # `pv_iso` is worth a look if anyone reports it, and is recorded here rather than as an
    # issue because it needs hardware to settle. It is in this shared group and therefore on
    # 28 profiles, and most of those do not map input 200 — so on those it can only publish
    # 0.0. A DCI or GFCI of zero is a correct reading on a healthy inverter, which is why
    # those two are not suspicious; an insulation resistance of **exactly zero** is not, and
    # would mean a dead short across the array.
    #
    # So the likely position is that `pv_iso` belongs with `DCDC_TEMP_SENSOR` below — opted
    # into per profile rather than shared — but confirming that needs a scan from a profile
    # that does map it, against one that does not. Both are disabled by default, which is
    # why nobody has hit it.
    #
    # Do not remove it on the strength of this note alone: an earlier sweep that flagged
    # sensors like these as unpopulatable was wrong about 7 in 8 of them, because it counted
    # runtime-excluded sensors and legitimate zeroes as faults.
    "pv_iso", "dci_r", "gfci",
}

THREE_PHASE_SENSORS: Set[str] = {
    "ac_voltage_r", "ac_voltage_s", "ac_voltage_t",  # Phase voltages
    "ac_voltage_rs", "ac_voltage_st", "ac_voltage_tr",  # Line-to-line voltages
    "ac_current_r", "ac_current_s", "ac_current_t",  # Phase currents
    "ac_power_r", "ac_power_s", "ac_power_t",  # Phase powers
    "ac_frequency",
    # S/T-phase DC injection — only meaningful on 3-phase inverters (reg 3089/3090)
    "dci_s", "dci_t",
}

SYSTEM_OUTPUT_SENSORS: Set[str] = {
    "system_output_power",
}

# Aggregate AC output power on a three-phase profile.
#
# Deliberately NOT part of THREE_PHASE_SENSORS, and it cannot be: whether an aggregate is
# safe on a three-phase inverter depends on the register map, not on the phase count.
# `ac_power` resolves through `_find_register_by_name('ac_power_low')`, and across the nine
# three-phase maps that lands in three different places:
#
#   MOD_6000_15000TL3_X / _XH    reg 36, "output power total" - a distinct total. Safe.
#   WIT_*, TL3_S_*               a distinct total. Safe, and already exposed.
#   SPH_TL3_*                    aliases reg 41, which is ac_power_r_low - PHASE R.
#   MID_15000_25000TL3_X(_V201)  no total and no phase power registers at all.
#
# On an SPH-TL3 the sensor would publish one phase as the whole output: a wrong-but-plausible
# number, which is worse than no sensor. On the MID TL3-X maps there is nothing to read and
# nothing to sum. So this is applied per profile against its map, never by phase count.
#
# The MOD/MID-XH profiles were the gap. Their map has a perfectly good total at 35/36 and,
# where firmware does not serve it, the phase sum fills in (#427) - but `ac_power` was in
# BASIC_AC_SENSORS only, which THREE_PHASE_SENSORS replaces rather than extends, so the
# entity was never created on a three-phase profile. A reporter on a MID 25KTL3-XH had the
# entity from an older version, saw it sit unknown through two fixes aimed at the decode,
# and was right that neither had reached it.
AC_POWER_TOTAL_SENSOR: Set[str] = {
    "ac_power",
}

SPF_OFFGRID_SENSORS: Set[str] = {
    # Load monitoring
    "load_percentage",
    # AC apparent power (VA)
    "ac_apparent_power",
    # AC input from grid/generator
    "grid_voltage", "grid_frequency", "ac_input_power",
    # Generator sensors (SPF with generator input)
    "generator_power", "generator_voltage",
    "generator_discharge_today", "generator_discharge_total",
    # AC charge/discharge energy (from grid/generator). ac_discharge_energy_total is
    # here rather than in BATTERY_SENSORS because only the off-grid protocol defines it
    # (registers 66/67) — see the note there (#390).
    "ac_charge_energy_today", "ac_discharge_energy_today", "ac_discharge_energy_total",
    # Operational discharge energy
    "op_discharge_energy_today", "op_discharge_energy_total",
    # Fan speeds
    "mppt_fan_speed", "inverter_fan_speed",
    # Temperatures
    "dcdc_temp", "buck1_temp", "buck2_temp",
}

SPE_OFFGRID_SENSORS: Set[str] = {
    # SPF-compatible sensors confirmed working on SPE 8000-12000 ES.
    # Subset of SPF_OFFGRID_SENSORS — excluded sensors documented below.
    "load_percentage",           # reg 27
    "ac_apparent_power",         # regs 11/12
    "grid_voltage",              # reg 20
    "grid_frequency",            # reg 21
    "ac_discharge_energy_today", # regs 64/65 (= grid import today on SPE)
    "ac_discharge_energy_total", # regs 66/67 (= grid import total on SPE)
    "mppt_fan_speed",            # reg 81
    "inverter_fan_speed",        # reg 82
    "dcdc_temp",                 # reg 26
    "buck1_temp",                # reg 32
    "buck2_temp",                # reg 33
    # ac_input_power excluded    — regs 36/37 produce 429GW overflow on SPE
    # ac_charge_energy_today excluded — not supported on SPE
    # generator_* excluded       — SPE has no generator input
    # op_discharge_* excluded    — remapped to load_energy_* in SPE profile
}

WIT_EXTRA_SENSORS: Set[str] = {
    # Extra/parallel inverter output (multi-inverter systems)
    "extra_power_to_grid",
    "extra_energy_today", "extra_energy_total",
    # GEN port configuration, holding 781/898 (#503)
    "ac_couple_enable", "gen_port_device_type",
    # Input 101, actual output as % of rated (#522)
    "real_output_power_percent",
}

# Holding 30474, mapped by both WIT register maps and already polled; it had no entity
# (#481). V2.05 calls it the actual charge/discharge power, but the diagram only writes it
# inside the remote-control and time-segment branches, and on a MOD it kept the last
# command for hours after control ended (#373) - so it is labelled as the last setpoint.
WIT_VPP_STATE_SENSORS: Set[str] = {
    "vpp_last_setpoint",
}

BACKUP_BOX_SENSORS: Set[str] = {
    # Growatt SYN backup box, connected via RS485 to TL-X/TL-XH inverters.
    # Sensors gated on box_connect_flag==1 (reg 3320); box_connect_flag itself is always shown.
    "box_connect_flag",
    "box_bypass_status",
    "box_work_mode",
    "box_error_code",
    "box_warning_code",
    "box_temperature",
    "box_grid_voltage",
    "box_grid_power",
    "box_load_power",
    "box_relay_status",
}


# EPS / UPS output of the SPH-TL3 (input 1067-1079, V1.39 "UPS information"). Its own group
# so it reaches only profiles whose map defines those addresses: SPA-TL3 shares the SPH-TL3
# register map but has not been checked against them.
SPH_TL3_EPS_SENSORS: Set[str] = {
    "eps_active",
    "eps_frequency",
    "eps_voltage_r", "eps_voltage_s", "eps_voltage_t",
    "eps_current_r", "eps_current_s", "eps_current_t",
    "eps_power_r", "eps_power_s", "eps_power_t",
    "eps_power",
}

# MOD TL3-XH peak shaving / demand management, holding 3307-3312 (#372), and the
# read-only VPP remote power control state, holding 30100/30407-30409/30474 (#373).
#
# ADD THIS ONLY TO PROFILES WHOSE REGISTER MAP DEFINES THOSE ADDRESSES. It is deliberately
# a standalone group rather than an addition to an existing one: the registers appear in no
# public protocol document and are confirmed on exactly one firmware line (MOD 10KTL3-XH,
# DN1.0). Folding them into a shared group is how dcdc_temp reached twenty-six profiles
# that had no register for it and published 0.0 for months (v1.5.3).
#
# grid_charge_stopped_soc (3312) is absent here on purpose — it is writable and appears as
# a number entity, not a sensor.
MOD_PEAK_SHAVING_SENSORS: Set[str] = {
    "demand_import_limit",
    "demand_export_limit",
    "peak_shaving_reserve_soc",
    "ac_charge_max_power",
}

# Sensors the shared groups give the MIN TL-XH2 that it has no register for. It answers only
# the VPP ranges, so every one of these sat at its dataclass default - 0, "Load First",
# 0.0 kWh - looking like a reading (#461). Removing them from the set is the only filter
# that works (CLAUDE.md rule 6); __init__.py then clears the registered entities.
XH2_UNSOURCED_SENSORS: Set[str] = {
    "ac_charge_energy_today", "ac_charge_energy_total",
    "battery_voltage_bms", "bms_gauge_fcc", "bms_gauge_rm",
    "pv3_energy_today", "pv3_energy_total",
    "priority_mode",
    "derating_mode", "dry_contact_state", "enable_spec_set", "fast_mppt_enable",
    "fault_code", "warning_code", "gfci", "dci_r", "pv_iso",
    "nonstd_vac_enable", "ntognd_detect",
    # 31223, the documented battery environment temperature, reads 0 on both XH2 units
    # seen, and 31224 matched none of the temperatures ShinePhone shows (#461).
    "battery_temp",
}

# Battery pack description, VPP input 31225-31228. Validated on MIN TL-XH (#460); MOD/MID
# TL3-XH scans read 1 cluster, 1-4 modules, 51.2 V and 99.9-104.7 Ah (#228, #240, #245).
BATTERY_PACK_SENSORS: Set[str] = {
    "battery_working_status",   # 31001, same validation
    "battery_cluster_sum",
    "battery_module_number",
    "battery_module_rated_voltage",
    "battery_module_rated_capacity",
}

# The same description on WIT 4-15K (#507). Two units read sensible clusters, modules and
# voltage, but 0 for module rated capacity; WIT does not map 31001 (working status).
WIT_BATTERY_PACK_SENSORS: Set[str] = {
    "battery_cluster_sum",
    "battery_module_number",
    "battery_module_rated_voltage",
}

# Maximum allowable battery charge / discharge power, VPP input 31210-31213 (#507). Read with
# sensible values on WIT 4-15K (#507, #226), MOD/MID TL3-XH (#228, #240, #245) and an SPM
# 6000TL-HU (#537). Not offered on the WIT XHU, whose map inherits the registers but which
# nobody has read.
BATTERY_LIMIT_SENSORS: Set[str] = {
    "battery_max_charge_power",
    "battery_max_discharge_power",
}

# BMS average, maximum and minimum cell temperature, input 3191-3193 (#517). Read on a MOD
# 10KTL3-HU with an APX pack at several operating points. Offered on the profiles that use the
# MOD_6000_15000TL3_XH map (DTC 5401 lands on it); the MID 11-30KTL3-XH profile must keep
# the same sensor set as MOD (test_profile_recheck_equivalence), though no MID has read them.
BMS_CELL_TEMP_SENSORS: Set[str] = {"bms_cell_temp_avg", "bms_cell_temp_max", "bms_cell_temp_min"}

# The WIT 4-15K reads the average alone, input 3191 (#517): on a WIT 15K-HU it tracked the
# midpoint of the BMS min and max cell temperature at three readings, while 3192 held a
# stale value.
WIT_CELL_TEMP_SENSORS: Set[str] = {"bms_cell_temp_avg"}

# Full-charge capacity per cluster, VPP 31219-31220 / 31319-31320 (#482). The MOD TL3-XH
# map names cluster 1's bms_gauge_fcc, so the existing sensor serves it. Only that map
# defines these, so only its profiles take this group.
BATTERY_FCC_SENSORS: Set[str] = {
    "bms_gauge_fcc",
    "battery2_full_charge_capacity",
}

MOD_VPP_STATE_SENSORS: Set[str] = {
    "control_authority",
    "remote_power_control_enable",
    "remote_charge_and_discharge_power",
    "vpp_last_setpoint",
}


# ============================================================================
# COMPOSITE SENSOR GROUPS
# Convenience unions used by INVERTER_PROFILES below.
# No new sensor keys are defined here — these only combine existing groups.
# ============================================================================

# Single-phase grid-tied base (no battery): PV + AC output + grid + energy breakdown.
# Used by MIN string inverter profiles; serves as the no-battery 1-phase baseline.
GRID_TIED_1P_SENSORS: Set[str] = (
    BASIC_PV_SENSORS | BASIC_AC_SENSORS | GRID_SENSORS | POWER_FLOW_SENSORS
    | CONSUMPTION_SENSORS | ENERGY_SENSORS | PV_DC_ENERGY_SENSORS
    | PV_MPPT_TOTAL_SENSORS | ENERGY_BREAKDOWN_SENSORS
    | TEMPERATURE_SENSORS | STATUS_SENSORS
)

# Single-phase hybrid: grid-tied base + battery storage.
# Used by SPH and TL-XH hybrid profiles.
HYBRID_1P_SENSORS: Set[str] = GRID_TIED_1P_SENSORS | BATTERY_SENSORS

# Three-phase hybrid: same capability scope as HYBRID_1P_SENSORS with
# THREE_PHASE_SENSORS replacing BASIC_AC_SENSORS.
# Used by SPH-TL3 and MOD-XH hybrid profiles.
HYBRID_3P_SENSORS: Set[str] = (
    BASIC_PV_SENSORS | THREE_PHASE_SENSORS | GRID_SENSORS | POWER_FLOW_SENSORS
    | CONSUMPTION_SENSORS | ENERGY_SENSORS | PV_DC_ENERGY_SENSORS
    | PV_MPPT_TOTAL_SENSORS | ENERGY_BREAKDOWN_SENSORS | BATTERY_SENSORS
    | TEMPERATURE_SENSORS | STATUS_SENSORS
)


# ============================================================================
# INVERTER PROFILES
# ============================================================================

INVERTER_PROFILES = {
    
    # ========================================================================
    # MIC SERIES - Single Phase Micro Inverters
    # ========================================================================
    "mic_600_3300tl_x": {
        "name": "MIC 600-3300TL-X",
        "description": "Micro inverter (0.6-3.3kW)",
        "register_map": "MIC_600_3300TL_X",
        "phases": 1,
        "has_pv3": False,
        "has_battery": False,
        "max_power_kw": 3.3,
        # PV_DC_ENERGY_SENSORS intentionally excluded: MIC 600-3300 is a single-string
        # inverter with no per-MPPT energy registers (no regs for pv1/pv2_energy_today
        # or pv_energy_total). Only mic_2500_6000tl_x_min_range has regs 59-62.
        "sensors": (
            BASIC_PV_SENSORS |
            BASIC_AC_SENSORS |
            ENERGY_SENSORS |
            TEMPERATURE_SENSORS |
            STATUS_SENSORS
        ),
    },

    # MIC V2.01 VPP Protocol
    "mic_600_3300tl_x_v201": {
        "name": "MIC 600-3300TL-X",
        "description": "Micro inverter (0.6-3.3kW) with VPP Protocol V2.01",
        "register_map": "MIC_600_3300TL_X_V201",
        "phases": 1,
        "has_pv3": False,
        "has_battery": False,
        "max_power_kw": 3.3,
        "protocol_version": "v2.01",
        # PV_DC_ENERGY_SENSORS intentionally excluded — see mic_600_3300tl_x comment.
        "sensors": (
            BASIC_PV_SENSORS |
            BASIC_AC_SENSORS |
            ENERGY_SENSORS |
            TEMPERATURE_SENSORS |
            STATUS_SENSORS
        ),
    },

    # MIC 2500-5500MTL-S — Single-phase 2.5-5.5kW, dual PV string, legacy V3.05 protocol
    # DTC 210 at holding register 43. Inherits MIC 600-3300 register layout + PV2 at regs 7-10.
    "mic_2500_5500mtl_s": {
        "name": "MIC 2500-5500MTL-S",
        "description": "Single-phase grid-tied (2.5-5.5kW), 2 PV strings, legacy protocol",
        "register_map": "MIC_2500_5500MTL_S",
        "phases": 1,
        "has_pv3": False,
        "has_battery": False,
        "max_power_kw": 5.5,
        "sensors": (
            BASIC_PV_SENSORS |
            BASIC_AC_SENSORS |
            ENERGY_SENSORS |
            TEMPERATURE_SENSORS |
            STATUS_SENSORS
        ),
    },

    # MIC 1000-6000TL-X with MIN register layout (Hybrid profile)
    # Uses MIN addressing (0-124 + 3000-3124) but has MIC per-MPPT energy tracking
    # Includes MIC-1000TL-X models with firmware "PV 1000"
    "mic_2500_6000tl_x_min_range": {
        "name": "MIC 1000-6000TL-X (MIN range)",
        "description": "MIC inverter (1-6kW) using MIN register layout with per-MPPT tracking",
        "register_map": "MIC_2500_6000TL_X_MIN_RANGE",
        "phases": 1,
        "has_pv3": False,
        "has_battery": False,
        "max_power_kw": 6.0,
        "protocol_version": "hybrid",
        "sensors": (
            BASIC_PV_SENSORS |
            BASIC_AC_SENSORS |
            ENERGY_SENSORS |
            TEMPERATURE_SENSORS |
            STATUS_SENSORS
        ),
    },

    # ========================================================================
    # MIN SERIES - Single Phase String Inverters
    # ========================================================================
    
    "min_3000_6000_tl_x": {
        "name": "MIN Series 3000-6000TL-X",
        "description": "2 PV string single-phase inverter (3-6kW)",
        "register_map": "MIN_3000_6000TL_X",
        "phases": 1,
        "has_pv3": False,
        "has_battery": False,
        "max_power_kw": 6.0,
        "protocol_version": "v1.39",
        "sensors": GRID_TIED_1P_SENSORS | DRY_CONTACT_SENSORS,
    },

    "min_7000_10000_tl_x": {
        "name": "MIN Series 7000-10000TL-X",
        "description": "3 PV string single-phase inverter (7-10kW)",
        "register_map": "MIN_7000_10000TL_X",
        "phases": 1,
        "has_pv3": True,
        "has_battery": False,
        "max_power_kw": 10.0,
        "protocol_version": "v1.39",
        "sensors": GRID_TIED_1P_SENSORS | PV3_SENSORS | SYSTEM_OUTPUT_SENSORS | DRY_CONTACT_SENSORS,
    },

    # MIN Series VPP Protocol V2.01 (adds 30000 range for DTC)
    "min_3000_6000_tl_x_v201": {
        "name": "MIN Series 3-6kW",
        "description": "2 PV string inverter with VPP Protocol V2.01",
        "register_map": "MIN_3000_6000TL_X_V201",
        "phases": 1,
        "has_pv3": False,
        "has_battery": False,
        "max_power_kw": 6.0,
        "protocol_version": "v2.01",
        "sensors": GRID_TIED_1P_SENSORS | DRY_CONTACT_SENSORS,
    },

    "min_7000_10000_tl_x_v201": {
        "name": "MIN Series 7-10kW",
        "description": "3 PV string inverter with VPP Protocol V2.01",
        "register_map": "MIN_7000_10000TL_X_V201",
        "phases": 1,
        "has_pv3": True,
        "has_battery": False,
        "max_power_kw": 10.0,
        "protocol_version": "v2.01",
        "sensors": GRID_TIED_1P_SENSORS | PV3_SENSORS | SYSTEM_OUTPUT_SENSORS | DRY_CONTACT_SENSORS,
    },

    # ========================================================================
    # TL-XH SERIES - Single Phase Hybrid (with battery)
    # ========================================================================
    
    "tl_xh_3000_10000": {
        "name": "TL-XH 3000-10000",
        "description": "Hybrid single-phase inverter with battery (3-10kW)",
        "register_map": "TL_XH_3000_10000",
        "phases": 1,
        "has_pv3": True,
        "has_battery": True,
        "max_power_kw": 10.0,
        "sensors": HYBRID_1P_SENSORS | PV3_SENSORS | BACKUP_BOX_SENSORS,
    },

    "tl_xh_us_3000_10000": {
        "name": "TL-XH US 3000-10000",
        "description": "US hybrid single-phase inverter with battery (3-10kW)",
        "register_map": "TL_XH_US_3000_10000",
        "phases": 1,
        "has_pv3": True,
        "has_battery": True,
        "max_power_kw": 10.0,
        "sensors": HYBRID_1P_SENSORS | PV3_SENSORS | BACKUP_BOX_SENSORS,
    },

    # TL-XH V2.01 VPP Protocol
    "tl_xh_3000_10000_v201": {
        "name": "TL-XH 3000-10000",
        "description": "Hybrid single-phase inverter with battery (3-10kW) and VPP Protocol V2.01",
        "register_map": "TL_XH_3000_10000_V201",
        "phases": 1,
        "has_pv3": True,
        "has_battery": True,
        "max_power_kw": 10.0,
        "protocol_version": "v2.01",
        "sensors": HYBRID_1P_SENSORS | PV3_SENSORS | BACKUP_BOX_SENSORS,
    },

    "tl_xh_us_3000_10000_v201": {
        "name": "TL-XH US 3000-10000",
        "description": "US hybrid single-phase inverter with battery (3-10kW) and VPP Protocol V2.01",
        "register_map": "TL_XH_US_3000_10000_V201",
        "phases": 1,
        "has_pv3": True,
        "has_battery": True,
        "max_power_kw": 10.0,
        "protocol_version": "v2.01",
        "sensors": HYBRID_1P_SENSORS | PV3_SENSORS | BACKUP_BOX_SENSORS,
    },

    # MIN TL-XH Hybrid - Uses MIN 3000+ range with VPP battery
    # Second-generation TL-XH. Serves ONLY the VPP ranges — legacy 0-124, 1000-1124 and
    # the whole 3000+ block return Illegal Function, so the first-gen profile below reads
    # battery and PV from addresses that do not exist on this hardware (Issue #361).
    # Shares DTC 5100 with the first generation, so auto-detection cannot tell them apart:
    # this is a manual-selection profile.
    "min_tl_xh2_3000_10000_v201": {
        "name": "MIN TL-XH2 3000-10000",
        "description": "MIN series TL-XH2 hybrid with battery (3-10kW), VPP-only (30000+/31000+)",
        "register_map": "MIN_TL_XH2_3000_10000_V201",
        "phases": 1,
        "has_pv3": True,  # 3-6kW: 2 strings, 7-10kW: 3 strings
        "has_battery": True,
        "max_power_kw": 10.0,
        "protocol_version": "v2.01",
        "sensors": (
            BASIC_PV_SENSORS |
            PV3_SENSORS |
            BASIC_AC_SENSORS |
            GRID_SENSORS |          # active power (31100/31101) = net grid exchange on hybrids
            BATTERY_SENSORS |
            STATUS_SENSORS |
            # Inverter Temperature, from VPP 31114 (#361). Added with the register in the
            # same change: this profile deliberately omitted it while nothing could populate
            # it, which is the correct handling of a sensor with no source and the reason
            # this model never showed a phantom 0.0 degC.
            {"inverter_temp"}
        ) - XH2_UNSOURCED_SENSORS,
    },

    "min_tl_xh_3000_10000_v201": {
        "name": "MIN TL-XH 3000-10000",
        "description": "MIN series TL-XH hybrid with battery (3-10kW) using 3000+ and 31000+ ranges",
        "register_map": "MIN_TL_XH_3000_10000_V201",
        "phases": 1,
        "has_pv3": True,  # 3-6kW: 2 strings, 7-10kW: 3 strings
        "has_battery": True,
        "max_power_kw": 10.0,
        "protocol_version": "v2.01",
        "sensors": (
            BASIC_PV_SENSORS |
            PV3_SENSORS |
            BASIC_AC_SENSORS |
            GRID_SENSORS |
            POWER_FLOW_SENSORS |
            CONSUMPTION_SENSORS |
            ENERGY_SENSORS |
            PV_DC_ENERGY_SENSORS |
            ENERGY_BREAKDOWN_SENSORS |
            BATTERY_SENSORS |
            BATTERY_PACK_SENSORS |
            TEMPERATURE_SENSORS |
            STATUS_SENSORS |
            BACKUP_BOX_SENSORS
        ),
    },

    # ========================================================================
    # MID SERIES - Three Phase String Inverters
    # ========================================================================
    
    "mid_15000_25000tl3_x": {
        "name": "MID Series 15000-25000TL3-X",
        "description": "Three-phase commercial inverter (15-25kW)",
        "register_map": "MID_15000_25000TL3_X",
        "phases": 3,
        "has_pv3": True,   # PV3 at regs 11-14 confirmed in Issue #313 scan; added to base profile
        "has_battery": False,
        "max_power_kw": 25.0,
        "sensors": (
            BASIC_PV_SENSORS |
            PV3_SENSORS |
            THREE_PHASE_SENSORS |
            ENERGY_SENSORS |
            GRID_SENSORS |
            # Per-MPPT energy, input 59-70 (#525)
            PV_MPPT_ENERGY_3_SENSORS |
            TEMPERATURE_SENSORS |
            STATUS_SENSORS
        ),
    },

    # MID V2.01 VPP Protocol
    "mid_15000_25000tl3_x_v201": {
        "name": "MID Series 15-25kW",
        "description": "Three-phase commercial inverter (15-25kW) with VPP Protocol V2.01",
        "register_map": "MID_15000_25000TL3_X_V201",
        "phases": 3,
        "has_pv3": True,
        "has_battery": True,
        "max_power_kw": 25.0,
        "protocol_version": "v2.01",
        "sensors": (
            BASIC_PV_SENSORS |
            PV3_SENSORS |
            THREE_PHASE_SENSORS |
            ENERGY_SENSORS |
            GRID_SENSORS |
            # Per-MPPT energy, input 59-70 (#525)
            PV_MPPT_ENERGY_3_SENSORS |
            BATTERY_SENSORS |
            TEMPERATURE_SENSORS |
            STATUS_SENSORS
        ),
    },

    # ========================================================================
    # TL3-S SERIES - Three-Phase Grid-Tied String Inverters (Legacy Protocol)
    # ========================================================================

    # TL3-S 3000-15000 — DTC 2049 at holding register 43, legacy 0-179 register range.
    # AC output total at reg 12 (MIC-style standalone), per-phase V/I/P at regs 14-25 (#508).
    # Regs 35-39 (MID-style AC layout) are all zero for this model.
    "tl3_s_3000_15000": {
        "name": "TL3-S 3000-15000",
        "description": "Three-phase grid-tied string inverter (3-15kW), legacy protocol",
        "register_map": "TL3_S_3000_15000",
        "phases": 3,
        "has_pv3": False,
        "has_battery": False,
        "max_power_kw": 15.0,
        "sensors": (
            BASIC_PV_SENSORS |
            BASIC_AC_SENSORS |
            THREE_PHASE_SENSORS |
            ENERGY_SENSORS |
            PV_DC_ENERGY_SENSORS |    # V3.14 input 48-49/52-53 today, 56-57 PV total (#508)
            PV_MPPT_TOTAL_SENSORS |   # V3.14 input 50-51/54-55 (#508)
            TEMPERATURE_SENSORS |
            STATUS_SENSORS
        ),
    },

    # ========================================================================
    # SPH SERIES - Hybrid Storage (Single Phase with Battery)
    # ========================================================================

    "sph_3000_6000": {
        "name": "SPH Series 3000-6000",
        "description": "Single-phase hybrid inverter with battery storage (3-6kW)",
        "register_map": "SPH_3000_6000",
        "phases": 1,
        "has_pv3": False,
        "has_battery": True,
        "max_power_kw": 6.0,
        "sensors": HYBRID_1P_SENSORS | SPH_LV_BMS_SENSORS,
    },
    
    "sph_7000_10000": {
        "name": "SPH Series 7000-10000",
        "description": "Single-phase hybrid inverter with battery storage (7-10kW)",
        "register_map": "SPH_7000_10000",
        "phases": 1,
        "has_pv3": True,  # 7-10kW models have 3 PV strings (registers 11-14)
        "has_battery": True,
        "max_power_kw": 10.0,
        "sensors": HYBRID_1P_SENSORS | PV3_SENSORS,
    },

    "sph_8000_10000_hu": {
        "name": "SPH/SPM 8000-10000TL-HU",
        "description": "Single-phase hybrid inverter with battery and 3 MPPT inputs (8-10kW)",
        "register_map": "SPH_8000_10000_HU",
        "phases": 1,
        "has_pv3": True,
        "has_battery": True,
        "max_power_kw": 10.0,
        # battery_current is withheld: register 1088 carries a BMS charge-current limit on
        # this family, not live current (#420). Removing the register mapping alone would
        # not be enough - battery_current is a GrowattData field, so the sensor would be
        # created anyway and publish its 0.0 default as a measurement (CLAUDE.md rule 6).
        # The sensor set is the only hard filter.
        "sensors": (HYBRID_1P_SENSORS | PV3_SENSORS | BMS_SENSORS | SPH_HU_CT_SENSORS
                    | BATTERY_LIMIT_SENSORS) - {"battery_current"},
    },

    # SPH V2.01 VPP Protocol
    "sph_3000_6000_v201": {
        "name": "SPH Series 3-6kW",
        "description": "Single-phase hybrid inverter with battery (3-6kW) and VPP Protocol V2.01",
        "register_map": "SPH_3000_6000_V201",
        "phases": 1,
        "has_pv3": False,
        "has_battery": True,
        "max_power_kw": 6.0,
        "protocol_version": "v2.01",
        "sensors": HYBRID_1P_SENSORS | SPH_LV_BMS_SENSORS,
    },

    "sph_7000_10000_v201": {
        "name": "SPH Series 7-10kW",
        "description": "Single-phase hybrid inverter with battery (7-10kW) and VPP Protocol V2.01",
        "register_map": "SPH_7000_10000_V201",
        "phases": 1,
        "has_pv3": True,  # 7-10kW models have 3 PV strings (registers 11-14)
        "has_battery": True,
        "max_power_kw": 10.0,
        "protocol_version": "v2.01",
        "sensors": HYBRID_1P_SENSORS | PV3_SENSORS,
    },

    # ========================================================================
    # SPH TL3 SERIES - Hybrid Storage (Three Phase with Battery)
    # ========================================================================
    
    # dcdc_temp is subtracted from both: it reads register 3176 (Bdc1Temp1), which
    # exists on MOD/MID and nowhere in the SPH-TL3 map. It was in the sensor set anyway,
    # so every SPH-TL3 install has been publishing a DC-DC temperature of 0.0 °C. Found
    # while checking the same class of fault on SPA-TL3 (#360); the other two phantom
    # temperatures here were fixable by adding registers 94/95, this one is not.
    "sph_tl3_3000_10000": {
        "name": "SPH-TL3 Series 3000-10000",
        "description": "Hybrid 3-phase inverter with battery storage (3-10kW)",
        "register_map": "SPH_TL3_3000_10000",
        "phases": 3,
        "has_pv3": False,
        "has_battery": True,
        "max_power_kw": 10.0,
        # House Consumption from the AC side (AC output + import - export), not 1037/1038:
        # that register closes the DC balance to within 15 W on two units, so it overstates
        # the house by the conversion loss, ~10%. The AC side matched an independent wallbox
        # meter to 0.4% (@acsel91, #447). A device-profile key rather than a register-map one
        # because SPA-TL3 shares this map, and on AC-coupled storage the solar comes from a
        # separate inverter this cannot see.
        "house_load_from_ac_output": True,
        # AC Power: the map now has a genuine total (Pac, 35/36) rather than an alias of
        # phase R, confirmed on two SPH 10000 TL3 BH-UP units (#447).
        "sensors": (
            (HYBRID_3P_SENSORS | BMS_STATUS_HEALTH_SENSORS | AC_POWER_TOTAL_SENSOR
             | SPH_TL3_FAULT_WORD_SENSORS | SPH_TL3_EPS_SENSORS)
            - SPH_TL3_NO_PHASE_SENSORS
        ),
    },

    # SPH-TL3 V2.01 VPP Protocol
    "sph_tl3_3000_10000_v201": {
        "name": "SPH-TL3 Series 3-10kW",
        "description": "Hybrid 3-phase inverter with battery (3-10kW) and VPP Protocol V2.01",
        "register_map": "SPH_TL3_3000_10000_V201",
        "phases": 3,
        "has_pv3": False,
        "has_battery": True,
        "max_power_kw": 10.0,
        "protocol_version": "v2.01",
        "house_load_from_ac_output": True,  # see sph_tl3_3000_10000 (#447)
        "sensors": (
            (HYBRID_3P_SENSORS | BMS_STATUS_HEALTH_SENSORS | AC_POWER_TOTAL_SENSOR
             | SPH_TL3_FAULT_WORD_SENSORS | SPH_TL3_EPS_SENSORS)
            - SPH_TL3_NO_PHASE_SENSORS
        ),
    },

    # ========================================================================
    # SPA SERIES - AC-Coupled Battery Storage (No PV MPPT)
    # ========================================================================

    "spa_3000_6000_tl_bl": {
        "name": "SPA (AC Storage) 3-6kW",
        "description": "AC-coupled battery storage inverter, no solar DC inputs (SPA 3000TL BL)",
        "register_map": "SPA_3000_6000_TL_BL",
        "phases": 1,
        "has_pv3": False,
        "has_battery": True,
        "max_power_kw": 6.0,
        "sensors": (
            BASIC_AC_SENSORS |
            GRID_SENSORS |
            POWER_FLOW_SENSORS |
            ENERGY_BREAKDOWN_SENSORS |
            # Eac today/total, from registers 2053-2056 in the SPA extended range. An
            # AC-coupled inverter has no solar to meter, but it does meter what it puts
            # out while discharging. Absent from SPA-TL3, which cannot reach that range.
            ENERGY_SENSORS |
            BATTERY_SENSORS |
            # Inverter/IPM/boost temperature, registers 2093-2095. The profile carried
            # no temperature sensor of any kind before, which looked like hardware that
            # doesn't measure it rather than a gap in what we asked for.
            #
            # dcdc_temp is subtracted below: SPA has no register for it, and it is a
            # GrowattData field, so a hasattr() gate cannot suppress it — the sensor
            # would be created and publish 0.0 degrees forever. That is the v1.4.1
            # battery-temp bug exactly, and the sensor set is the only hard filter.
            TEMPERATURE_SENSORS |
            # Every BMS sensor is gated on hasattr(), so only the four registers this
            # profile actually defines (1083/1085/1095/1096) create entities (#360).
            BMS_STATUS_HEALTH_SENSORS |
            STATUS_SENSORS |
            SPA_EXTRA_INVERTER_SENSORS |
            # Input 2040/2041, read at three operating points in #510.
            {"ac_apparent_power"}
        ),
    },

    # SPA-TL3 shares the SPH-TL3 *register map* but not its sensor set.
    #
    # #360: an SPA-TL3 owner found the single-phase SPA profile left every entity
    # unavailable, because that profile reads only 1000-1124 and this hardware does not
    # serve that range. Switching to sph_tl3_3000_10000_v201 made the data flow, which
    # establishes the register layout on real hardware.
    #
    # It does not make the device an SPH. SPA is AC-coupled and has no MPPT inputs at
    # all, so the PV sensor groups that sph_tl3_3000_10000_v201 carries can only ever
    # read zero. Reusing the map while dropping those groups is the whole point of this
    # entry — the alternative considered was renaming the SPH-TL3 option to mention SPA,
    # which would have made phantom PV entities the documented behaviour.
    #
    # ENERGY_SENSORS was excluded on the assumption that energy_today/energy_total count
    # PV generation on the SPH map, which an AC-coupled unit has none of. A full scan of
    # the #360 device refuted that:
    #
    #   input 53/54 = 0/20     -> 2.0 kWh today
    #   input 55/56 = 0/23139  -> 2313.9 kWh total
    #
    # and the SPA extended block agrees exactly at 2053-2056, which is a second address
    # reporting the same quantity. These count what the inverter puts out, and a battery
    # discharging through it produces output like anything else. Restored.
    #
    # Worth recording how close this came to shipping wrong: the reporter checked the
    # same registers and said there were no real values there, because 53 and 55 are the
    # HIGH words and both read zero. The data was in 54 and 56. The scan CSV settled in
    # seconds what two rounds of asking could not.
    "spa_tl3_4000_10000_v201": {
        "name": "SPA-TL3 (AC Storage) 4-10kW",
        "description": "Three-phase AC-coupled battery storage, no solar DC inputs (VPP V2.01)",
        "register_map": "SPH_TL3_3000_10000_V201",  # shared — see note above
        "phases": 3,
        "has_pv3": False,
        "has_battery": True,
        "max_power_kw": 10.0,
        "protocol_version": "v2.01",
        "sensors": (
            THREE_PHASE_SENSORS |
            GRID_SENSORS |
            POWER_FLOW_SENSORS |
            CONSUMPTION_SENSORS |
            ENERGY_BREAKDOWN_SENSORS |
            ENERGY_SENSORS |
            BATTERY_SENSORS |
            BMS_STATUS_HEALTH_SENSORS |
            TEMPERATURE_SENSORS |
            STATUS_SENSORS
        ),
    },

    # ========================================================================
    # SPF SERIES - Off-Grid Storage (Battery with AC Input/Output)
    # ========================================================================

    "spf_3000_6000_es_plus": {
        "name": "SPF 3000-6000 ES PLUS",
        "description": "Off-grid inverter with battery storage and AC charging (3-6kW)",
        "register_map": "SPF_3000_6000_ES_PLUS",
        "phases": 1,
        "has_pv3": False,
        "has_battery": True,
        "max_power_kw": 6.0,
        # First reduction of the unpopulatable sensors on this profile (#443, #445).
        #
        # SPF has no BMS block and no grid-side energy meter, so several sensors inherited
        # from the shared groups have nothing to fill them and published 0.0 for ever. A
        # counter stuck at zero is not neutral: it goes into the Energy Dashboard and cannot
        # afterwards be told apart from a real one.
        #
        # `battery_temp` is the clearest: this profile's own docstring says "Battery
        # Temperature: NOT AVAILABLE (SPF hardware does not provide battery temp sensor)",
        # and NO_BATTERY_TEMP exists for exactly this - it simply was not applied here.
        #
        # `load_energy_today`/`_total` are the ones @takisbg reported reading 0 kWh while
        # the inverter was working normally.
        #
        # The rest of this profile's list is in tests/phantom_sensor_baseline.json and comes
        # out in reviewed batches - removing an entity takes it off dashboards and stops its
        # history, so it is not something to do in bulk on a static analysis.
        "sensors": (
            BASIC_PV_SENSORS |
            BASIC_AC_SENSORS |
            ENERGY_SENSORS |
            ENERGY_BREAKDOWN_SENSORS |
            BATTERY_SENSORS |
            TEMPERATURE_SENSORS |
            STATUS_SENSORS |
            SPF_OFFGRID_SENSORS
        ) - NO_BATTERY_TEMP - NO_BOOST_OR_IPM_TEMP - {"load_energy_today", "load_energy_total"},
    },

    "spe_8000_12000_es": {
        "name": "SPE 8000-12000 ES",
        "description": "Single-phase hybrid inverter with battery storage (8-12kW)",
        "register_map": "SPE_8000_12000_ES",
        "phases": 1,
        "has_pv3": False,
        "has_battery": True,
        "max_power_kw": 12.0,
        "sensors": (
            BASIC_PV_SENSORS |
            BASIC_AC_SENSORS |
            ENERGY_SENSORS |
            ENERGY_BREAKDOWN_SENSORS |   # includes load_energy_today/total (regs 85-88)
            BATTERY_SENSORS |            # includes ac_discharge_energy_total (reg 66/67 = grid import total)
            TEMPERATURE_SENSORS |
            STATUS_SENSORS |
            SPE_OFFGRID_SENSORS
        ) - NO_BOOST_OR_IPM_TEMP,
    },

    # ========================================================================
    # MOD SERIES - Modular Three Phase Hybrid
    # ========================================================================

    "mod_6000_15000tl3_x": {
        "name": "MOD 6000-15000TL3-X (Grid-Tied)",
        "description": "Modular three-phase grid-tied inverter without battery (6-15kW)",
        "register_map": "MOD_6000_15000TL3_X",
        "phases": 3,
        "has_pv3": True,
        "has_battery": False,
        "max_power_kw": 15.0,
        "sensors": (
            BASIC_PV_SENSORS |
            PV3_SENSORS |
            THREE_PHASE_SENSORS |
            AC_POWER_TOTAL_SENSOR |
            ENERGY_SENSORS |
            # PV_DC_ENERGY_SENSORS is not used whole: its pv_energy_total has no register
            # in this map (V1.39 defines input 91-92 Epv_total, but no MOD-X has reported
            # it), so that sensor would always read 0. The per-string daily counters it
            # carries are mapped at input 59-60 / 63-64 (#493), so they are listed here.
            {"pv1_energy_today", "pv2_energy_today"} |
            PV_MPPT_TOTAL_SENSORS |
            TEMPERATURE_SENSORS |
            STATUS_SENSORS
        ),
    },

    "mod_6000_15000tl3_xh": {
        "name": "MOD 6000-15000TL3-XH (Hybrid)",
        "description": "Modular three-phase hybrid inverter with battery (6-15kW)",
        "register_map": "MOD_6000_15000TL3_XH",
        "phases": 3,
        "has_pv3": True,
        "has_battery": True,
        "max_power_kw": 15.0,
        # BATTERY2_SENSORS: must stay identical to mod_6000_15000tl3_xh_v201's sensor set -
        # PROFILE_ALIASES maps that key back to this one on every load, on the strength of
        # the two being "functionally identical". b25 (#451) added BATTERY2_SENSORS to the
        # v201 key alone, so the two diverged silently: the alias kept collapsing owners
        # onto this key, the #405 equivalence guard started firing because the sensor sets
        # no longer matched, and its own suggested fix - switching to v201 - was aliased
        # straight back, so the notice could never be resolved (#453). See the note above
        # PROFILE_ALIASES: this is exactly the drift that rule exists to prevent, and
        # test_profile_aliases_stay_equivalent holds it from here.
        "sensors": ((HYBRID_3P_SENSORS | PV3_SENSORS | BACKUP_BOX_SENSORS | DCDC_TEMP_SENSOR
                     | MOD_PEAK_SHAVING_SENSORS | MOD_VPP_STATE_SENSORS
                     | AC_POWER_TOTAL_SENSOR | BATTERY2_SENSORS | BATTERY1_ENERGY_SENSORS
                     | BATTERY_PACK_SENSORS | BATTERY_FCC_SENSORS
                     | BATTERY_LIMIT_SENSORS | BMS_CELL_TEMP_SENSORS)
                    - NO_BATTERY_TEMP),
    },

    "mod_6000_15000tl3_xh_v201": {
        "name": "MOD 6000-15000TL3-XH",
        "description": "Modular three-phase hybrid with VPP Protocol V2.01 (6-15kW)",
        "register_map": "MOD_6000_15000TL3_XH",  # Same map, already includes V2.01 registers
        "protocol_version": "v2.01",
        "phases": 3,
        "has_pv3": True,
        "has_battery": True,
        "max_power_kw": 15.0,
        # BATTERY2_SENSORS: this register map already defines battery cluster 2 at
        # 31300-31399 (mirroring MOD's own cluster at 31200-31299), and the driver reads it
        # dynamically whenever batteryN_voltage answers > 0. A commercial MID/MOD install
        # with two physical battery packs (e.g. two APX units) had no way to see the second
        # one - reading it, then discarding it because nothing offered the entity (#451).
        "sensors": ((HYBRID_3P_SENSORS | PV3_SENSORS | BACKUP_BOX_SENSORS | DCDC_TEMP_SENSOR
                     | MOD_PEAK_SHAVING_SENSORS | MOD_VPP_STATE_SENSORS
                     | AC_POWER_TOTAL_SENSOR | BATTERY2_SENSORS | BATTERY1_ENERGY_SENSORS
                     | BATTERY_PACK_SENSORS | BATTERY_FCC_SENSORS
                     | BATTERY_LIMIT_SENSORS | BMS_CELL_TEMP_SENSORS)
                    - NO_BATTERY_TEMP),
    },

    # MID 11-30KTL3-XH / MID 8-15KTL3-XHL/JP — three-phase commercial hybrid
    # DTC 5400 covers MOD 3-10KTL3-XH, MID 11-30KTL3-XH, and MID 8-15KTL3-XHL/JP.
    # All share the same register layout, so this profile uses the MOD_6000_15000TL3_XH
    # register map unchanged. Auto-detection routes DTC 5400 to mod_6000_15000tl3_xh_v201
    # (preserving entity IDs for existing users); this profile exists as a correctly-named
    # manual-selection option for MID users who want the MID branding in HA.
    "mid_11000_30000tl3_xh_v201": {
        "name": "MID 11-30KTL3-XH",
        "description": "Three-phase commercial hybrid inverter (11-30kW) with VPP Protocol V2.01",
        "register_map": "MOD_6000_15000TL3_XH",
        "protocol_version": "v2.01",
        "phases": 3,
        "has_pv3": True,
        "has_battery": True,
        "max_power_kw": 30.0,
        # BATTERY2_SENSORS — see the identical comment on mod_6000_15000tl3_xh_v201, whose
        # register map this profile shares (#451).
        "sensors": ((HYBRID_3P_SENSORS | PV3_SENSORS | BACKUP_BOX_SENSORS | DCDC_TEMP_SENSOR
                     | MOD_PEAK_SHAVING_SENSORS | MOD_VPP_STATE_SENSORS
                     | AC_POWER_TOTAL_SENSOR | BATTERY2_SENSORS | BATTERY1_ENERGY_SENSORS
                     | BATTERY_PACK_SENSORS | BATTERY_FCC_SENSORS
                     | BATTERY_LIMIT_SENSORS | BMS_CELL_TEMP_SENSORS)
                    - NO_BATTERY_TEMP),
    },

    # ========================================================================
    # WIT SERIES - Three-Phase Hybrid with Advanced Storage
    # ========================================================================

    "wit_4000_15000tl3": {
        "name": "WIT 4-15kW Hybrid",
        "description": "Three-phase hybrid inverter with battery and UPS backup (4-15kW)",
        "register_map": "WIT_4000_15000TL3",
        "phases": 3,
        "has_pv3": False,  # Standard 2 PV strings
        "has_battery": True,
        "max_power_kw": 15.0,
        "protocol_version": "v2.02",  # VPP Protocol V2.02 (register 30099 = 202)
        "dtc_code": 5603,  # Device Type Code from register 30000
        "sensors": (
            BASIC_PV_SENSORS |
            BASIC_AC_SENSORS |
            THREE_PHASE_SENSORS |
            SYSTEM_OUTPUT_SENSORS |
            GRID_SENSORS |
            POWER_FLOW_SENSORS |
            CONSUMPTION_SENSORS |
            ENERGY_SENSORS |
            PV_DC_ENERGY_SENSORS |
            PV_MPPT_TOTAL_SENSORS |
            ENERGY_BREAKDOWN_SENSORS |
            BATTERY_SENSORS |
            BATTERY2_SENSORS |
            WIT_EXTRA_SENSORS |
            WIT_VPP_STATE_SENSORS |
            WIT_BATTERY_PACK_SENSORS |
            BATTERY_LIMIT_SENSORS |
            WIT_CELL_TEMP_SENSORS |
            TEMPERATURE_SENSORS |
            STATUS_SENSORS
        ),
    },
    "wit_29900_50000tl3_xhu": {
        "name": "WIT 29.9-50K-XHU",
        "description": "Commercial three-phase hybrid inverter, 4 MPPT, 3 battery channels (29.9-50kW)",
        "register_map": "WIT_29900_50000TL3_XHU",
        "phases": 3,
        "has_pv3": True,
        "has_pv4": True,
        "has_battery": True,
        "max_power_kw": 50.0,
        "protocol_version": "v2.03",  # VPP Protocol V2.03 (DTC 5601)
        "dtc_code": 5601,
        "sensors": (
            BASIC_PV_SENSORS |
            PV3_SENSORS |
            PV4_SENSORS |
            BASIC_AC_SENSORS |
            THREE_PHASE_SENSORS |
            SYSTEM_OUTPUT_SENSORS |
            GRID_SENSORS |
            POWER_FLOW_SENSORS |
            CONSUMPTION_SENSORS |
            ENERGY_SENSORS |
            PV_DC_ENERGY_SENSORS |
            PV_MPPT_TOTAL_SENSORS |
            ENERGY_BREAKDOWN_SENSORS |
            BATTERY_SENSORS |
            BATTERY2_SENSORS |
            BATTERY3_SENSORS |
            WIT_EXTRA_SENSORS |
            WIT_VPP_STATE_SENSORS |
            TEMPERATURE_SENSORS |
            STATUS_SENSORS
        ),
    },
}


# ============================================================================
# PROFILE KEY ALIASES
#
# Maps retired or duplicate profile keys to their canonical replacement.
# Checked at config-entry load time so existing users are silently migrated
# without breaking entity IDs or energy-dashboard history.
#
# Rules:
#   - Add an entry here when two keys are FUNCTIONALLY IDENTICAL (same
#     register_map, same sensors, same polling behaviour).
#   - Do NOT alias keys that differ in register_map or sensor set — those
#     need a versioned migration with user-visible release notes.
#   - The canonical (right-hand) key must exist in INVERTER_PROFILES.
# ============================================================================

PROFILE_ALIASES: Dict[str, str] = {
    # mod_6000_15000tl3_xh_v201 uses the same register map and sensor set as
    # the base profile.  Consolidate so only one key exists in the wild.
    "mod_6000_15000tl3_xh_v201": "mod_6000_15000tl3_xh",
}


# ============================================================================
# HELPER FUNCTIONS
# ============================================================================

# User-friendly profile names (hides protocol versions and technical details)
PROFILE_DISPLAY_NAMES = {
    # Single-Phase Grid-Tied
    "MIC (0.6-3.3kW)": {
        "base": "mic_600_3300tl_x",
        "v201": "mic_600_3300tl_x_v201",
        "description": "Micro inverter, 1 PV string",
    },
    "MIC (1-6kW MIN range)": {
        "base": "mic_2500_6000tl_x_min_range",
        "v201": "mic_2500_6000tl_x_min_range",  # Hybrid profile (same for both)
        "description": "MIC inverter with MIN register layout, 1-2 PV strings",
    },
    "MIC 2500-5500MTL-S": {
        "base": "mic_2500_5500mtl_s",
        "v201": "mic_2500_5500mtl_s",
        "description": "Single-phase 2.5-5.5kW, 2 PV strings, legacy protocol (DTC 210)",
    },
    "MIN (3-6kW)": {
        "base": "min_3000_6000_tl_x",
        "v201": "min_3000_6000_tl_x_v201",
        "description": "Grid-tied, 2 PV strings",
    },
    "MIN (7-10kW)": {
        "base": "min_7000_10000_tl_x",
        "v201": "min_7000_10000_tl_x_v201",
        "description": "Grid-tied, 3 PV strings",
    },

    # Single-Phase Hybrid
    "SPH (3-6kW)": {
        "base": "sph_3000_6000",
        "v201": "sph_3000_6000_v201",
        "description": "Hybrid with battery, 2 PV strings",
    },
    "SPH (7-10kW)": {
        "base": "sph_7000_10000",
        "v201": "sph_7000_10000_v201",
        "description": "Hybrid with battery, 3 PV strings",
    },
    "SPH/SPM HU (8-10kW)": {
        "base": "sph_8000_10000_hu",
        "v201": "sph_8000_10000_hu",  # HU only has one profile
        "description": "Hybrid with BMS monitoring, 3 PV strings",
    },
    "MIN TL-XH (3-10kW)": {
        "base": "min_tl_xh_3000_10000_v201",  # Only V2.01 available
        "v201": "min_tl_xh_3000_10000_v201",
        "description": "MIN hybrid with battery, DTC 5100",
    },

    # Three-Phase Grid-Tied
    "TL3-S (3-15kW)": {
        "base": "tl3_s_3000_15000",
        "v201": "tl3_s_3000_15000",
        "description": "Three-phase grid-tied string inverter, legacy protocol (DTC 2049)",
    },
    "MID (15-25kW)": {
        "base": "mid_15000_25000tl3_x",
        "v201": "mid_15000_25000tl3_x_v201",
        "description": "Three-phase grid-tied",
    },

    # Three-Phase Hybrid
    "MOD Grid-Tied (6-15kW)": {
        "base": "mod_6000_15000tl3_x",
        "v201": "mod_6000_15000tl3_x",  # Only one variant
        "description": "Three-phase grid-tied (no battery)",
    },
    "MOD Hybrid (6-15kW)": {
        "base": "mod_6000_15000tl3_xh",
        "v201": "mod_6000_15000tl3_xh_v201",
        "description": "Three-phase hybrid with battery",
    },
    "MID Hybrid (11-30kW)": {
        # MID 11-30KTL3-XH and MID 8-15KTL3-XHL/JP share DTC 5400 with MOD and
        # use identical registers. This manual-selection option provides correct
        # MID branding; auto-detection still maps DTC 5400 → mod_6000_15000tl3_xh_v201.
        "base": "mid_11000_30000tl3_xh_v201",
        "v201": "mid_11000_30000tl3_xh_v201",
        "description": "Three-phase hybrid with battery (MID 11-30kW)",
    },
    "SPH-TL3 (3-10kW)": {
        "base": "sph_tl3_3000_10000",
        "v201": "sph_tl3_3000_10000_v201",
        "description": "Three-phase hybrid with battery",
    },
    "WIT (4-15kW)": {
        "base": "wit_4000_15000tl3",
        "v201": "wit_4000_15000tl3",  # Only one variant
        "description": "Three-phase hybrid with advanced storage",
    },
    "WIT (29.9-50kW XHU)": {
        "base": "wit_29900_50000tl3_xhu",
        "v201": "wit_29900_50000tl3_xhu",
        "description": "Commercial three-phase hybrid, 4 MPPT, 3 battery channels",
    },

    # Off-Grid
    "SPF (3-6kW)": {
        "base": "spf_3000_6000_es_plus",
        "v201": "spf_3000_6000_es_plus",  # Only one variant
        "description": "Off-grid with battery",
    },
    "SPE (8-12kW)": {
        "base": "spe_8000_12000_es",
        "v201": "spe_8000_12000_es",  # Only one variant
        "description": "Hybrid with battery (8-12kW)",
    },

    # AC-Coupled Storage (no PV inputs)
    # Was missing from this dict until v1.1.6 — the profile existed in INVERTER_PROFILES
    # but had no display name, so it never appeared in the config-flow dropdown and could
    # not be selected by anyone (Issue #360).
    # Both entries say the phase count, because the only distinguishing fact an SPA owner
    # can check without a scan is how many phases their unit has. #360 spent weeks on an
    # SPA-TL3 owner picking the one option with "SPA" in it, which was the single-phase
    # profile, which reads a register range their hardware does not serve.
    #
    # These are display names, not profile keys: the options flow stores the resolved key
    # and derives the dropdown default from it via get_display_name_for_profile(), so
    # renaming here cannot strand an existing selection.
    "SPA (AC Storage, 1-Phase) 3-6kW": {
        "base": "spa_3000_6000_tl_bl",
        "v201": "spa_3000_6000_tl_bl",  # Only one variant
        "description": "AC-coupled battery storage, no solar DC inputs",
    },
    "SPA-TL3 (AC Storage, 3-Phase) 4-10kW": {
        "base": "spa_tl3_4000_10000_v201",
        "v201": "spa_tl3_4000_10000_v201",  # Only one variant
        "description": "Three-phase AC-coupled battery storage, no solar DC inputs",
    },

    # TL-XH (non-MIN variants)
    # Missing from this dict until v1.1.9 (Issue #361). Auto-detection assigns
    # tl_xh_3000_10000_v201 for DTC 5100, but with no display-name entry the options flow
    # could not render it: get_display_name_for_profile() fell through to the profile's
    # technical `name`, which is not a valid dropdown key, so vol.In() rejected the default
    # and the user was locked out of changing ANY option ("value must be one of [...]").
    "TL-XH (3-10kW)": {
        "base": "tl_xh_3000_10000",
        "v201": "tl_xh_3000_10000_v201",
        "description": "Single-phase hybrid with battery, legacy 0-124 + VPP ranges",
    },
    "TL-XH US (3-10kW)": {
        "base": "tl_xh_us_3000_10000",
        "v201": "tl_xh_us_3000_10000_v201",
        "description": "US single-phase hybrid with battery (split-phase)",
    },
    # Second-generation TL-XH — shares DTC 5100 with the first generation, so
    # auto-detection cannot distinguish them. Select this manually if your legacy and
    # 3000-range registers return Illegal Function (Issue #361).
    "MIN TL-XH2 (3-10kW)": {
        "base": "min_tl_xh2_3000_10000_v201",
        "v201": "min_tl_xh2_3000_10000_v201",  # VPP-only; no legacy variant exists
        "description": "Second-gen MIN TL-XH2 hybrid, VPP registers only",
    },
}

# Every INVERTER_PROFILES key MUST be reachable from PROFILE_DISPLAY_NAMES via 'base' or
# 'v201'. A profile that isn't cannot be rendered by the options flow — see the TL-XH note
# above. This has bitten twice (SPA in #360, TL-XH in #361), so assert it at import time
# rather than waiting for a user to hit it.
_ORPHANED_PROFILES = {
    pid for pid in INVERTER_PROFILES
    if not any(pid in (info["base"], info["v201"]) for info in PROFILE_DISPLAY_NAMES.values())
}
if _ORPHANED_PROFILES:  # pragma: no cover — guards a developer error, not runtime state
    import logging as _logging
    _logging.getLogger(__name__).warning(
        "Profiles with no PROFILE_DISPLAY_NAMES entry — these cannot be selected or "
        "reconfigured in the options flow: %s",
        ", ".join(sorted(_ORPHANED_PROFILES)),
    )


def resolve_profile_alias(series: str) -> str:
    """Return the canonical profile key for *series*, following PROFILE_ALIASES.

    If *series* is not in the alias map it is returned unchanged.  Callers
    that need the canonical key for config-entry storage should use this;
    ``get_profile`` calls it automatically so runtime lookups are transparent.
    """
    return PROFILE_ALIASES.get(series, series)


def profile_exists(series: str) -> bool:
    """Whether a profile key resolves to a real profile rather than the fallback.

    Callers that can surface a problem to the user should check this first: get_profile()
    cannot distinguish "you asked for MIN 7-10kW" from "you asked for something that does
    not exist", because both return the same profile.
    """
    return resolve_profile_alias(series) in INVERTER_PROFILES


def fill_register_map(detection: dict) -> None:
    """Fill a detection result's register map name from its profile key, if nothing set it.

    Lives here rather than in `diagnostic.py` because it is a lookup against the profile
    registry and nothing else — which also keeps it testable without Home Assistant.

    The DTC branch is the *primary* detection path, and it sets `profile_key` and returns
    without ever assigning `register_map`, so the field kept its "UNKNOWN" default. Every
    heuristic fallback — PV3 probing, range checks, model-name matching — assigns it
    explicitly. The field was therefore populated on the paths that matter least and blank
    on the one used most, in exactly the scans people are asked to attach when confirming a
    mapping (#379).

    Resolved from the *final* profile key rather than where it is first set: a DTC read from
    the V1.39 register is downgraded to a legacy profile afterwards, so deriving it earlier
    would report the pre-downgrade map.

    Only fills a missing value. The heuristic branches choose deliberately — PV3 probing
    picks between maps that share a profile key — and recomputing would undo that.
    """
    if detection.get("register_map") not in (None, "", "UNKNOWN"):
        return

    profile = INVERTER_PROFILES.get(detection.get("profile_key") or "")
    if profile and profile.get("register_map"):
        detection["register_map"] = profile["register_map"]


def get_profile(series: str):
    """Get inverter profile by series name, resolving any alias first.

    An unknown key falls back to min_7000_10000_tl_x. That keeps setup alive rather than
    raising, but it is a single-phase profile reading the 3000 range, so on anything else
    it produces an integration that loads cleanly and reports almost nothing — with no
    error to trace it to.
    #360 hit this: a user hand-edited a profile into the component directory, and updating
    the integration replaced those files. Their entry still named the vanished profile, so
    they silently became a MIN.

    The warning below is why this is not silent any more; __init__ also raises a repair
    issue, because a log line alone does not reach anyone.
    """
    resolved = resolve_profile_alias(series)
    profile = INVERTER_PROFILES.get(resolved)
    if profile is None:
        _LOGGER.warning(
            "Unknown inverter profile %r — falling back to 'min_7000_10000_tl_x'. "
            "Sensors for your model will be missing or empty. Reconfigure the "
            "integration and select your model. This usually means a hand-edited "
            "profile was removed by an update.",
            series,
        )
        return INVERTER_PROFILES["min_7000_10000_tl_x"]
    return profile


def get_available_profiles(legacy_only: bool = False, friendly_names: bool = True) -> Dict[str, str]:
    """Get dict of available profiles for UI selection.

    Args:
        legacy_only: If True, exclude V2.01 profiles (for manual selection after failed auto-detection)
        friendly_names: If True, return user-friendly names. If False, return technical profile IDs.

    Returns:
        Dict mapping display name to profile ID (if friendly_names=True)
        or profile ID to display name (if friendly_names=False)
    """
    if friendly_names:
        # One plain entry per family. The legacy/VPP V2.01 distinction is deliberately not
        # surfaced here (#385): it is an implementation detail of the protocol, and most
        # users neither know nor need to know which of the two register maps they run.
        #
        # It still has to be *correctable*, because a wrong stored flag used to be permanent
        # short of deleting the config entry - that is what cost two days on #377. The
        # options form carries a separate "Protocol variant" field for that, defaulting to
        # Auto, so the concept only reaches someone who has a reason to look for it.
        profiles = {}
        for display_name in sorted(PROFILE_DISPLAY_NAMES.keys()):
            profile_info = PROFILE_DISPLAY_NAMES[display_name]
            profiles[display_name] = (
                profile_info["base"] if legacy_only else profile_info["v201"]
            )

        return profiles
    else:
        # Return old format (technical profile IDs)
        profiles = {}
        for series, profile in INVERTER_PROFILES.items():
            # Filter out V2.01 profiles if legacy_only is True
            if legacy_only and '_v201' in series:
                continue
            profiles[series] = profile["name"]
        return profiles


def resolve_profile_selection(display_name: str, supports_v201: bool = True) -> str:
    """Resolve user-friendly profile selection to actual profile ID.

    Args:
        display_name: User-friendly profile name
        supports_v201: Whether inverter supports VPP V2.01 protocol

    Returns:
        Actual profile ID to use
    """
    if display_name in PROFILE_DISPLAY_NAMES:
        profile_info = PROFILE_DISPLAY_NAMES[display_name]
        if supports_v201:
            return profile_info["v201"]
        else:
            return profile_info["base"]

    # Fallback: if it's already a profile ID, return as-is
    if display_name in INVERTER_PROFILES:
        return display_name

    # Default fallback
    return "min_7000_10000_tl_x"


def get_display_name_for_profile(profile_id: str) -> str:
    """Get user-friendly display name for a profile ID.

    Args:
        profile_id: Technical profile ID

    Returns:
        User-friendly display name
    """
    # Search for this profile_id in the display names mapping
    for display_name, profile_info in PROFILE_DISPLAY_NAMES.items():
        if profile_id in (profile_info["base"], profile_info["v201"]):
            return display_name

    # Fallback: return the technical name from profile
    profile = INVERTER_PROFILES.get(profile_id)
    if profile:
        return profile["name"]

    return profile_id


def get_sensors_for_profile(series: str) -> Set[str]:
    """Get available sensors for a profile."""
    profile = get_profile(series)
    return profile.get("sensors", set())
