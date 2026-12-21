"""SPF/SPE Battery Current reads the BMS current at input 205 (#530).

Input 68 is ACChrCurr, "AC charge battery current" in the off-grid protocol: 0 while
discharging, and on an SPE 8000-12000 ES it did not follow AC charging either. Input 205,
BMS_BatteryCurr, is signed with + meaning charging. Against a JK BMS on the same battery:

    discharging   raw 65464 (-72)  -> -7.2 A   JK -7.12 A
    near idle     raw 65527 (-9)   -> -0.9 A   JK -0.97 A
    AC charging   raw 383          -> +38.3 A  JK +38.52 A

This integration's battery current is + discharging, so the profile scale is -0.1.

205 is read on its own ('optional_read'): in the base range it would add a 125-205 block,
and a failed base block ends the poll on these profiles.
"""
from __future__ import annotations

import importlib

import pytest

_gm = importlib.import_module("growatt_under_test.growatt_modbus")

PROFILES = ["SPF_3000_6000_ES_PLUS", "SPE_8000_12000_ES"]


def _client(register_map: str, inputs: dict, refuse: tuple = ()):
    client = _gm.GrowattModbus(connection_type="tcp", host="10.0.0.1", port=502,
                               slave_id=1, register_map=register_map)
    client.requests = []

    def read_input_registers(start, count, log_errors=True):
        client.requests.append((start, count))
        if any(start <= a < start + count for a in refuse):
            return None
        return [inputs.get(a, 0) for a in range(start, start + count)]

    client.read_input_registers = read_input_registers
    client.read_holding_registers = lambda start, count, *a, **k: [0] * count
    return client


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("raw, amps", [
    (65464, 7.2),     # discharging: + in this integration's convention
    (65527, 0.9),     # near idle, discharging
    (383, -38.3),     # AC charging
])
def test_battery_current_follows_the_bms(profile, raw, amps):
    data = _client(profile, {205: raw, 68: 0}).read_all_data()
    assert data.battery_current == pytest.approx(amps)
    assert "battery_current" not in data.unread_fields


@pytest.mark.parametrize("profile", PROFILES)
def test_input_68_is_not_battery_current(profile):
    """68 reads AC charge current; with 205 refused there is no battery current at all."""
    data = _client(profile, {68: 400}, refuse=(205,)).read_all_data()
    assert data is not None
    assert "battery_current" in data.unread_fields


@pytest.mark.parametrize("profile", PROFILES)
def test_205_is_read_on_its_own(profile):
    client = _client(profile, {205: 383})
    client.read_all_data()
    assert (205, 1) in client.requests
    assert all(start + count <= 125 for start, count in client.requests if (start, count) != (205, 1))


@pytest.mark.parametrize("profile", PROFILES)
def test_a_refused_205_does_not_fail_the_poll_and_backs_off(profile):
    client = _client(profile, {0: 2, 17: 5290}, refuse=(205,))
    assert client.read_all_data() is not None
    client.requests.clear()
    assert client.read_all_data() is not None
    assert (205, 1) not in client.requests        # within the 300 s retry window


@pytest.mark.parametrize("profile", PROFILES)
def test_205_is_not_probed_when_nothing_else_answered(profile):
    client = _client(profile, {}, refuse=tuple(range(0, 206)))
    assert client.read_all_data() is None
    assert (205, 1) not in client.requests
