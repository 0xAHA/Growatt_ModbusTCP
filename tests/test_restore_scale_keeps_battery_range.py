"""Restoring a stored battery power scale must not choose the battery register range (#536).

restore_battery_power_scale() runs at setup, before the first poll. Since #530 it asks
_battery_scale_detection_applies(), which looks up the documented battery power scale. That
lookup went through the range-aware register search, which ran range detection on an empty
register cache: nothing scored, 'fallback' was chosen, and the choice latched for the
session.

On the WIT every battery register that matters is in 31200-31224, so 'fallback' hid all of
them. Battery power fell back to V x I with the sign of an unstable current register, and
Battery Temperature read 0.0 while the charge and discharge counters stopped (#535, #536).
Going back to v2.0.9 fixed both reporters.

These tests use the real profile and the real lookup: the persistence tests stub
_documented_battery_power_scale(), which is how this got through.
"""
from __future__ import annotations

import importlib

import pytest

_gm = importlib.import_module("growatt_under_test.growatt_modbus")
PROFILE = "WIT_4000_15000TL3"


def _u32(value):
    value &= 0xFFFFFFFF
    return value >> 16, value & 0xFFFF


def _scan(current_8035_raw):
    """A WIT charging at 10430 W, as in the #536 reproduction."""
    power_high, power_low = _u32(104300)          # 0.1 W -> 10430.0 W, positive = charging
    cur_high, cur_low = _u32(261)                 # VPP: +26.1 A charging
    charge_high, charge_low = _u32(35148)         # 3514.8 kWh
    discharge_high, discharge_low = _u32(31021)   # 3102.1 kWh
    return {
        8034: 4000, 8035: current_8035_raw & 0xFFFF,
        31200: power_high, 31201: power_low,
        31204: charge_high, 31205: charge_low,
        31208: discharge_high, 31209: discharge_low,
        31214: 4000,                               # 400.0 V
        31215: cur_high, 31216: cur_low,
        31217: 60,                                 # SOC
        31223: 87,                                 # 8.7 degC
    }


def _client(scans):
    """A client whose input reads come from `scans`, one per poll (last one repeats)."""
    client = _gm.GrowattModbus(connection_type="tcp", host="10.0.0.1", port=502,
                               slave_id=1, register_map=PROFILE)
    state = {"poll": -1}

    def read_input(start, count, log_errors=True):
        scan = scans[min(state["poll"], len(scans) - 1)]
        return [scan.get(a, 0) for a in range(start, start + count)]

    client.read_input_registers = read_input
    client.read_holding_registers = lambda start, count: [0] * count
    return client, state


def _poll(client, state):
    state["poll"] += 1
    return client.read_all_data()


def test_restoring_a_scale_does_not_latch_a_range():
    client, _ = _client([_scan(-261)])
    client.restore_battery_power_scale(0.1)
    assert client._battery_range_detected is False


def test_range_detection_waits_for_something_to_score():
    client, _ = _client([_scan(-261)])
    assert client._detect_battery_register_range() == 'unknown'
    assert client._battery_range_detected is False


@pytest.mark.parametrize("stored", [None, 0.1])
def test_the_first_poll_after_a_restore_picks_the_vpp_range(stored):
    client, state = _client([_scan(-261)])
    if stored is not None:
        client.restore_battery_power_scale(stored)
    _poll(client, state)
    assert client._battery_register_range == 'vpp'


def test_battery_readings_survive_a_restored_scale():
    client, state = _client([_scan(-261)])
    client.restore_battery_power_scale(0.1)
    data = _poll(client, state)
    assert data.battery_temp == pytest.approx(8.7)
    assert data.charge_energy_total == pytest.approx(3514.8)
    assert data.discharge_energy_total == pytest.approx(3102.1)
    assert data.battery_soc == 60


def test_battery_power_keeps_its_sign_when_8035_flips():
    # #536: the current register's sign flipped poll to poll on the reporter's firmware.
    # With the VPP range in force, battery power comes from 31200/31201 and must not follow it.
    scans = [_scan(-261), _scan(261), _scan(-261), _scan(261)]
    client, state = _client(scans)
    client.restore_battery_power_scale(0.1)
    readings = []
    for _ in scans:
        data = _poll(client, state)
        readings.append((data.charge_power, data.discharge_power))
    assert readings == [(pytest.approx(10430.0), 0.0)] * len(scans)


def test_the_documented_scale_is_still_found_before_the_first_poll():
    client, _ = _client([_scan(-261)])
    assert client._documented_battery_power_scale() == pytest.approx(0.1)
    assert client._battery_range_detected is False
