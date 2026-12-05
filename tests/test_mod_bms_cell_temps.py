"""BMS cell temperatures on MOD TL3-XH/HU, input 3191-3192 (#517).

A MOD 10KTL3-HU with an APX 2.0 pack, three readings at different operating points:

    3191 (avg)  203  191  226
    3192 (max)  227  201  237
    3193        181  181  213   <- below the average every time; not mapped yet

With the battery idle at minimum SOC the BMS sleeps and 3189-3195 all read 0. That must
publish unknown, not 0 °C.
"""
from __future__ import annotations

import importlib

import pytest

_gm = importlib.import_module("growatt_under_test.growatt_modbus")
_const = importlib.import_module("growatt_under_test.const")
_dp = importlib.import_module("growatt_under_test.device_profiles")

MAP = "MOD_6000_15000TL3_XH"
FIELDS = ("bms_cell_temp_avg", "bms_cell_temp_max")


def _poll(inputs: dict, dead: range | None = None):
    client = _gm.GrowattModbus(connection_type="serial", register_map=MAP)

    def read_input(start, count, log_errors=True):
        span = range(start, start + count)
        if dead is not None and any(a in dead for a in span):
            return None
        return [inputs.get(a, 0) for a in span]

    client.read_input_registers = read_input
    client.read_holding_registers = lambda start, count: [0] * count
    data = client.read_all_data()
    assert data is not None
    return data


@pytest.mark.parametrize("avg, mx", [(203, 227), (191, 201), (226, 237)])
def test_the_three_readings_decode(avg, mx):
    data = _poll({3000: 1, 3191: avg, 3192: mx, 3193: 181})
    assert data.bms_cell_temp_avg == pytest.approx(avg / 10)
    assert data.bms_cell_temp_max == pytest.approx(mx / 10)
    assert not set(FIELDS) & data.unread_fields


def test_a_sleeping_bms_is_unknown_not_zero_degrees():
    data = _poll({3000: 1})  # 3189-3195 all 0
    assert set(FIELDS) <= data.unread_fields


def test_a_pack_below_freezing_reads_negative():
    data = _poll({3000: 1, 3191: 0x10000 - 25, 3192: 12})  # -2.5 °C avg, 1.2 °C max
    assert data.bms_cell_temp_avg == pytest.approx(-2.5)
    assert data.bms_cell_temp_max == pytest.approx(1.2)


def test_one_zero_is_a_reading_not_sleep():
    """Only both at 0 means the BMS is asleep; an average of exactly 0.0 °C beside a
    warmer cell is a real value."""
    data = _poll({3000: 1, 3191: 0, 3192: 15})
    assert data.bms_cell_temp_avg == 0
    assert not set(FIELDS) & data.unread_fields


def test_a_block_that_did_not_read_is_unknown():
    data = _poll({3000: 1, 3191: 203, 3192: 227}, dead=range(3191, 3193))
    assert set(FIELDS) <= data.unread_fields


OFFERING = ("mod_6000_15000tl3_xh", "mod_6000_15000tl3_xh_v201", "mid_11000_30000tl3_xh_v201")


@pytest.mark.parametrize("profile", OFFERING)
def test_the_mod_xh_map_profiles_offer_them(profile):
    """DTC 5401 lands on the MOD pair; the MID profile must keep the same sensor set
    (test_profile_recheck_equivalence)."""
    assert set(FIELDS) <= _dp.INVERTER_PROFILES[profile]["sensors"]


def test_no_profile_on_another_map_offers_them():
    """Except the WIT 4-15K, which reads the average alone (test_wit_bms_cell_temp_avg)."""
    allowed = {"wit_4000_15000tl3": {"bms_cell_temp_avg"}}
    for key, profile in _dp.INVERTER_PROFILES.items():
        if key in OFFERING:
            continue
        offered = set(FIELDS) & profile.get("sensors", set())
        assert offered <= allowed.get(key, set()), key


def test_they_land_on_the_battery_device():
    for f in FIELDS:
        assert _const.get_device_type_for_sensor(f) == _const.DEVICE_TYPE_BATTERY


def test_dcdc_temp_still_reads_3176():
    """3177 matched 3191 once on this unit. One agreement proves nothing (rule 11), so
    dcdc_temp is not moved."""
    regs = _const.REGISTER_MAPS[MAP]["input_registers"]
    assert regs[3176]["name"] == "dcdc_temp"
    assert 3177 not in regs
