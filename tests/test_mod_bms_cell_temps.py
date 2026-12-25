"""BMS cell temperatures on MOD TL3-XH/HU, input 3191-3193 (#517).

A MOD 10KTL3-HU with an APX 2.0 pack, three readings at different operating points:

    3191 (avg)  203  191  226
    3192 (max)  227  201  237
    3193 (min)  181  181  213   <- below the average every time

3193 is mapped as the minimum: no app shows a minimum to compare with, but at five readings
the average sat at (3192 + 3193) / 2 within 0.15 C, and the average is the max/min midpoint.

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
FIELDS = ("bms_cell_temp_avg", "bms_cell_temp_max", "bms_cell_temp_min")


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
    assert data.bms_cell_temp_min == pytest.approx(18.1)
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
    data = _poll({3000: 1, 3191: 203, 3192: 227, 3193: 181}, dead=range(3191, 3194))
    assert set(FIELDS) <= data.unread_fields


OFFERING = ("mod_6000_15000tl3_xh", "mod_6000_15000tl3_xh_v201", "mid_11000_30000tl3_xh_v201")


@pytest.mark.parametrize("profile", OFFERING)
def test_the_mod_xh_map_profiles_offer_them(profile):
    """DTC 5401 lands on the MOD pair; the MID profile must keep the same sensor set
    (test_profile_recheck_equivalence)."""
    assert set(FIELDS) <= _dp.INVERTER_PROFILES[profile]["sensors"]


def test_no_profile_on_another_map_offers_them():
    """Except the WIT 4-15K, which reads the average alone (test_wit_bms_cell_temp_avg)."""
    allowed = {"wit_4000_15000tl3": {"bms_cell_temp_avg"}}  # never the min: 3193 read 0 there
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
    dcdc_temp was not moved - 3177 became a sensor of its own instead (below)."""
    regs = _const.REGISTER_MAPS[MAP]["input_registers"]
    assert regs[3176]["name"] == "dcdc_temp"


# 3177 = BDC TempB. ShineTools "Temperature A / B" = 0.0 / 20.9 °C, then 3176 = 0 and
# 3177 = 210 minutes later, while 3191 read 237 - so 3177 is not the cell average.
def test_3177_reads_as_dcdc_temperature_b_independent_of_the_cell_average():
    data = _poll({3000: 1, 3176: 0, 3177: 210, 3191: 237, 3192: 251, 3193: 220})
    assert data.dcdc_temp_b == pytest.approx(21.0)
    assert data.bms_cell_temp_avg == pytest.approx(23.7)
    assert data.dcdc_temp == 0
    assert "dcdc_temp_b" not in data.unread_fields


def test_3177_below_freezing_reads_negative():
    data = _poll({3000: 1, 3177: 0x10000 - 42})
    assert data.dcdc_temp_b == pytest.approx(-4.2)


def test_3177_that_did_not_read_is_unknown():
    data = _poll({3000: 1, 3177: 210}, dead=range(3177, 3178))
    assert "dcdc_temp_b" in data.unread_fields


# 3177 reads 0 while the battery sleeps at minimum SOC (inverter "Waiting"), alongside
# 3189-3195 (#517, v2.0.9-b4). A nightly 0 °C on a graph looks like a real reading.
def test_3177_is_unknown_while_the_bms_sleeps():
    data = _poll({3000: 1})  # 3177 and 3189-3195 all 0
    assert "dcdc_temp_b" in data.unread_fields


def test_3177_at_zero_with_the_bms_awake_is_a_reading():
    """Only the 0 that coincides with a sleeping BMS is withheld."""
    data = _poll({3000: 1, 3177: 0, 3191: 203, 3192: 227})
    assert data.dcdc_temp_b == 0
    assert "dcdc_temp_b" not in data.unread_fields


def test_3177_nonzero_while_the_bms_sleeps_is_a_reading():
    data = _poll({3000: 1, 3177: 173})
    assert data.dcdc_temp_b == pytest.approx(17.3)
    assert "dcdc_temp_b" not in data.unread_fields


@pytest.mark.parametrize("profile", OFFERING)
def test_the_mod_xh_map_profiles_offer_dcdc_temperature_b(profile):
    assert "dcdc_temp_b" in _dp.INVERTER_PROFILES[profile]["sensors"]


def test_no_profile_without_3177_offers_dcdc_temperature_b():
    """The dcdc_temp phantom (#362 follow-up) reached 26 profiles through a shared group."""
    for key, profile in _dp.INVERTER_PROFILES.items():
        if "dcdc_temp_b" not in profile.get("sensors", set()):
            continue
        rmap = _const.REGISTER_MAPS[profile["register_map"]]
        names = {r["name"] for r in rmap.get("input_registers", {}).values()}
        assert "dcdc_temp_b" in names, key


def test_dcdc_temperature_b_lands_on_the_inverter_device():
    assert _const.get_device_type_for_sensor("dcdc_temp_b") == _const.DEVICE_TYPE_INVERTER


# The five #517 readings, 3-8 Dec: 3191 is the midpoint of 3192 and 3193.
@pytest.mark.parametrize("avg, mx, mn", [
    (203, 227, 181), (191, 201, 181), (226, 237, 213), (237, 251, 220), (212, 224, 197),
])
def test_the_minimum_decodes_below_the_average(avg, mx, mn):
    data = _poll({3000: 1, 3191: avg, 3192: mx, 3193: mn})
    assert data.bms_cell_temp_min == pytest.approx(mn / 10)
    assert data.bms_cell_temp_min < data.bms_cell_temp_avg < data.bms_cell_temp_max
    assert abs((data.bms_cell_temp_max + data.bms_cell_temp_min) / 2 - data.bms_cell_temp_avg) <= 0.15 + 1e-9


def test_a_cold_minimum_reads_negative():
    data = _poll({3000: 1, 3191: 10, 3192: 45, 3193: 0x10000 - 25})
    assert data.bms_cell_temp_min == pytest.approx(-2.5)


def test_a_minimum_of_zero_with_the_bms_awake_is_a_reading():
    """An unheated garage: the coldest cell at exactly 0.0 C is real, not sleep."""
    data = _poll({3000: 1, 3191: 20, 3192: 40, 3193: 0})
    assert data.bms_cell_temp_min == 0
    assert "bms_cell_temp_min" not in data.unread_fields


def test_the_minimum_is_unknown_while_the_bms_sleeps():
    data = _poll({3000: 1})
    assert "bms_cell_temp_min" in data.unread_fields
