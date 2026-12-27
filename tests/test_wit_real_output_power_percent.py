"""WIT input 101, V1.39 RealOPPercent - actual output as % of rated power (#522).

A WIT 15K-HU (DTC 5603), 483 samples over about 40 hours: input 101 tracked AC power
divided by the 15 kW rating at a correlation of 0.9997, and moved between 59% and 68%
while the VPP setpoint stayed at 68%. So it is the actual output, not a copy of the
setpoint. Offered as a disabled-by-default diagnostic on both WIT maps.
"""
from __future__ import annotations

import importlib

import pytest

_gm = importlib.import_module("growatt_under_test.growatt_modbus")
_const = importlib.import_module("growatt_under_test.const")
_dp = importlib.import_module("growatt_under_test.device_profiles")

KEY = "real_output_power_percent"
WIT_MAPS = {
    "wit_4000_15000tl3": "WIT_4000_15000TL3",
    "wit_29900_50000tl3_xhu": "WIT_29900_50000TL3_XHU",
}


def _poll(inputs: dict, register_map: str = "WIT_4000_15000TL3"):
    client = _gm.GrowattModbus(connection_type="serial", register_map=register_map)
    client.read_input_registers = lambda start, count, log_errors=True: [
        inputs.get(a, 0) for a in range(start, start + count)
    ]
    client.read_holding_registers = lambda start, count: [0] * count
    data = client.read_all_data()
    assert data is not None
    return data


@pytest.mark.parametrize("register_map", sorted(WIT_MAPS.values()))
@pytest.mark.parametrize("raw", [59, 68, 0, 100])
def test_input_101_is_read_as_a_percentage(register_map, raw):
    data = _poll({101: raw, 104: 107}, register_map)
    assert data.real_output_power_percent == pytest.approx(raw)
    # Its neighbour is unaffected by the new read.
    assert data.derating_mode == 107


@pytest.mark.parametrize("profile, register_map", sorted(WIT_MAPS.items()))
def test_both_wit_profiles_map_and_offer_it(profile, register_map):
    regs = _const.REGISTER_MAPS[register_map]["input_registers"]
    assert regs[101]["name"] == KEY
    assert regs[101]["scale"] == 1
    assert KEY in _dp.INVERTER_PROFILES[profile]["sensors"]


def test_no_profile_without_the_register_offers_it():
    """Rule 6: the sensor set is the only real filter, so it must not reach a profile
    whose map lacks the register - that sensor would publish a plausible 0%."""
    for name, profile in _dp.INVERTER_PROFILES.items():
        if KEY not in profile["sensors"]:
            continue
        regs = _const.REGISTER_MAPS[profile["register_map"]]["input_registers"]
        names = {r.get("name") for r in regs.values()}
        assert KEY in names, name


def test_it_is_a_diagnostic_on_the_inverter_device():
    assert KEY in _const.SENSOR_DEVICE_MAP[_const.DEVICE_TYPE_INVERTER]
    assert KEY in _const.ENTITY_CATEGORY_MAP["diagnostic"]
