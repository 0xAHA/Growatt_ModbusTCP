"""BMS average cell temperature on the WIT 4-15K, input 3191 (#517).

A WIT 15K-HU (DTC 5603), two JK BMS packs, CAN protocol Pylon LV. Three readings, with the
midpoint of the BMS's own min and max cell temperatures:

    3191    228    214    232
    mid   22.70  21.45  23.25    (min 18.3/17.0/18.8, max 27.1/25.9/27.7)

Over the same readings 3192, 3218 and 31224 held 171 (17.1 C, below the coldest cell) and
31223 held 201. Only 3191 moves, so only 3191 is mapped.
"""
from __future__ import annotations

import importlib

import pytest

_gm = importlib.import_module("growatt_under_test.growatt_modbus")
_const = importlib.import_module("growatt_under_test.const")
_dp = importlib.import_module("growatt_under_test.device_profiles")

MAP = "WIT_4000_15000TL3"


def _poll(inputs: dict, dead: range | None = None, register_map: str = MAP):
    client = _gm.GrowattModbus(connection_type="serial", register_map=register_map)
    requested: list[range] = []

    def read_input(start, count, log_errors=True):
        span = range(start, start + count)
        requested.append(span)
        if dead is not None and any(a in dead for a in span):
            return None
        return [inputs.get(a, 0) for a in span]

    client.read_input_registers = read_input
    client.read_holding_registers = lambda start, count: [0] * count
    data = client.read_all_data()
    assert data is not None
    return data, requested


@pytest.mark.parametrize("raw, midpoint", [(228, 22.70), (214, 21.45), (232, 23.25)])
def test_the_three_readings_track_the_midpoint(raw, midpoint):
    data, _ = _poll({3191: raw, 3192: 171, 3218: 171, 31223: 201, 31224: 171})
    assert data.bms_cell_temp_avg == pytest.approx(raw / 10)
    assert abs(data.bms_cell_temp_avg - midpoint) <= 0.1 + 1e-9
    assert "bms_cell_temp_avg" not in data.unread_fields


def test_the_stale_maximum_is_not_mapped():
    regs = _const.REGISTER_MAPS[MAP]["input_registers"]
    assert 3192 not in regs
    assert "bms_cell_temp_max" not in _dp.INVERTER_PROFILES["wit_4000_15000tl3"]["sensors"]


def test_a_zero_average_alone_is_a_sleeping_bms():
    """With no maximum mapped there is nothing to tell a sleeping BMS from 0.0 C, and
    a sleeping BMS is what a 0 has meant on both families seen."""
    data, _ = _poll({3191: 0})
    assert "bms_cell_temp_avg" in data.unread_fields


def test_a_block_that_did_not_read_is_unknown():
    data, _ = _poll({3191: 228}, dead=range(3191, 3192))
    assert "bms_cell_temp_avg" in data.unread_fields


def test_negative_temperatures_decode():
    data, _ = _poll({3191: 0x10000 - 25})
    assert data.bms_cell_temp_avg == pytest.approx(-2.5)


def test_offered_on_the_4_15k_and_lands_on_the_battery_device():
    assert "bms_cell_temp_avg" in _dp.INVERTER_PROFILES["wit_4000_15000tl3"]["sensors"]
    assert _const.get_device_type_for_sensor("bms_cell_temp_avg") == _const.DEVICE_TYPE_BATTERY


def test_the_29_9_50k_family_neither_reads_nor_offers_it():
    """That map spreads the 4-15K inputs, but no unit of the family has read 3191."""
    assert 3191 not in _const.REGISTER_MAPS["WIT_29900_50000TL3_XHU"]["input_registers"]
    assert "bms_cell_temp_avg" not in _dp.INVERTER_PROFILES["wit_29900_50000tl3_xhu"]["sensors"]
    _, requested = _poll({}, register_map="WIT_29900_50000TL3_XHU")
    assert not any(3191 in span for span in requested)
