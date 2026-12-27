"""SPF/SPE battery power keeps its documented -0.1 W scale (#530).

SPF and SPE report battery discharge as positive; the profiles' `combined_scale` of -0.1
flips it to the integration's convention. The runtime V x I scale detector only knows 0.1
and 1.0, and an override replaces `combined_scale` outright. A stored 1.0 on an SPE
8000-12000 ES therefore read a 350 W discharge as 3.2 kW (x10, sign lost, then "corrected"
by the SPF status rule). Neither the detector nor a stored scale may touch a profile whose
documented scale carries the sign.
"""
from __future__ import annotations

import importlib

import pytest

_gm = importlib.import_module("growatt_under_test.growatt_modbus")

PROFILES = ("SPE_8000_12000_ES", "SPF_3000_6000_ES_PLUS")


def _u32(value):
    value &= 0xFFFFFFFF
    return value >> 16, value & 0xFFFF


def _scan(status, raw_power, voltage_raw, current_raw, soc=50):
    high, low = _u32(raw_power)
    return {0: status, 17: voltage_raw, 18: soc, 68: current_raw, 77: high, 78: low}


# The reporter's 20 Dec reading: discharging, JK BMS -7.0 A at 52.9 V (~354 W).
# Register 68 read 0.8 A, as it does all day on that firmware.
DISCHARGE = _scan(status=2, raw_power=3540, voltage_raw=5290, current_raw=8)

# AC charging at 40 A, as configured on the reporter's unit: V x I ~2.1 kW, enough for
# the detector to run. SPF hardware reports charging as negative.
AC_CHARGE = _scan(status=6, raw_power=-21460, voltage_raw=5366, current_raw=400)


def _client(profile, scan):
    client = _gm.GrowattModbus(connection_type="tcp", host="10.0.0.1", port=502,
                               slave_id=1, register_map=profile)
    client.read_input_registers = (
        lambda start, count, log_errors=True: [scan.get(a, 0) for a in range(start, start + count)])
    client.read_holding_registers = lambda start, count: [0] * count
    return client


def _settled(client, polls=4):
    for _ in range(polls):
        data = client.read_all_data()
    return data


@pytest.mark.parametrize("profile", PROFILES)
def test_a_discharge_reads_as_a_discharge(profile):
    data = _settled(_client(profile, DISCHARGE))
    assert (data.discharge_power, data.charge_power) == (pytest.approx(354.0), 0.0)


@pytest.mark.parametrize("profile", PROFILES)
def test_a_stored_1_0_scale_is_ignored(profile):
    """The reporter's case: 1.0 persisted in the energy store, restored on every start."""
    client = _client(profile, DISCHARGE)
    client.restore_battery_power_scale(1.0)
    data = _settled(client)
    assert client._battery_power_scale_override is None
    assert (data.discharge_power, data.charge_power) == (pytest.approx(354.0), 0.0)


@pytest.mark.parametrize("profile", PROFILES)
def test_charging_under_load_is_published_and_nothing_latches(profile):
    """With V x I above the detector's gate, a detected +0.1 used to be compared with the
    documented -0.1, marked as disputed, and the reading withheld."""
    client = _client(profile, AC_CHARGE)
    data = _settled(client, polls=5)
    assert client.validated_battery_power_scale is None
    assert client._battery_power_scale_override is None
    assert "charge_power" not in data.unread_fields
    assert (data.charge_power, data.discharge_power) == (pytest.approx(2146.0), 0.0)


def test_wit_still_restores_its_detected_scale():
    """The detector exists for WIT firmware that disagrees with the spec (#75, #406)."""
    client = _client("WIT_4000_15000TL3", {})
    client.restore_battery_power_scale(1.0)
    assert client._battery_power_scale_override == 1.0
