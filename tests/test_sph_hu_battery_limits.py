"""Battery Max Charge / Discharge Power on SPH/SPM TL-HU, VPP input 31210-31213 (#537).

An SPM 6000TL-HU (DTC 21309, firmware UL2.61) read these as the display's current limits
times battery voltage, at 53.0 V:

    Max Charge     11 A -> 40 A    583 W -> 2120 W
    Max Discharge 140 A -> 100 A  7420 W -> 5300 W

The HU map had no 31000-range input registers, so the existing sensors were never offered.
These tests poll through `read_all_data`, so they check the value that reaches the data the
sensors read, and that adding a VPP-range block does not move the HU off its 1000-range
battery registers.
"""
from __future__ import annotations

import importlib

import pytest

_gm = importlib.import_module("growatt_under_test.growatt_modbus")
_dp = importlib.import_module("growatt_under_test.device_profiles")
_profiles = importlib.import_module("growatt_under_test.profiles")

MAP = "SPH_8000_10000_HU"
LIMITS = {"battery_max_charge_power", "battery_max_discharge_power"}


def _words(watts: float) -> tuple[int, int]:
    raw = round(watts * 10)
    return raw >> 16, raw & 0xFFFF


def _poll(inputs: dict, failing: tuple = ()):
    client = _gm.GrowattModbus(connection_type="tcp", host="10.0.0.1", port=502,
                               slave_id=1, register_map=MAP)

    def read_input_registers(start, count, log_errors=True):
        if any(start <= a < start + count for a in failing):
            return None
        return [inputs.get(a, 0) for a in range(start, start + count)]

    client.read_input_registers = read_input_registers
    client.read_holding_registers = lambda start, count: [0] * count
    return client, client.read_all_data()


def _limits(charge_w: float, discharge_w: float) -> dict:
    ch, cl = _words(charge_w)
    dh, dl = _words(discharge_w)
    return {31210: ch, 31211: cl, 31212: dh, 31213: dl}


def test_hu_map_carries_31210_31213():
    inputs = _profiles.REGISTER_MAPS[MAP]["input_registers"]
    assert inputs[31211]["name"] == "battery_max_charge_power_low"
    assert inputs[31213]["name"] == "battery_max_discharge_power_low"
    assert inputs[31211]["combined_scale"] == 0.1
    assert inputs[31213]["combined_scale"] == 0.1


def test_hu_profile_offers_the_limit_sensors():
    sensors = _dp.INVERTER_PROFILES["sph_8000_10000_hu"]["sensors"]
    assert LIMITS <= sensors
    assert "battery_current" not in sensors  # still withheld (#420)


@pytest.mark.parametrize("charge, discharge", [
    (583.0, 7420.0),    # 11 A / 140 A at 53.0 V, before the change
    (2120.0, 5300.0),   # 40 A / 100 A at 53.0 V, after
])
def test_reporter_readings_reach_the_data(charge, discharge):
    _, data = _poll(_limits(charge, discharge))
    assert data.battery_max_charge_power == pytest.approx(charge)
    assert data.battery_max_discharge_power == pytest.approx(discharge)


def test_hu_battery_stays_on_the_1000_range():
    """Non-zero 31210-31213 must not make the HU pick the VPP battery range."""
    inputs = _limits(2120.0, 5300.0)
    inputs.update({1013: 530, 1014: 75})  # some non-zero 1000-range battery data
    client, _ = _poll(inputs)
    assert client._detect_battery_register_range() != "vpp"


def test_hu_without_the_vpp_block_still_polls():
    """An HU that refuses 31210-31213 keeps polling; the limits read as unknown, not 0."""
    _, data = _poll({}, failing=(31210,))
    assert data is not None
    assert LIMITS <= data.unread_fields
