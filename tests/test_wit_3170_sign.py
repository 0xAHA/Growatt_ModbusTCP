"""WIT input 3170 carries the VPP sign, so it is negated like 31216 (#536).

On a WIT 4-15kW (firmware YEAA06060301) three registers report battery current. 8035 uses
the integration's sign (positive = discharging); 31215/31216 and 3170 use the VPP sign
(positive = charging). 31216 was already read with -0.1; 3170 was read with +0.1, so it
always disagreed in sign. Battery current takes the candidate with the largest magnitude,
so whenever 3170 was the largest, battery current flipped.

Scan at 21:41:57, discharging at about 4.2 kW:

    8035         +803   -> +80.3 A
    31215/31216  -794   -> +79.4 A  (combined scale -0.1)
    3170         -795   -> was -79.5 A, the wrong sign

While a grid charge ramped down, battery current showed +159.9 A with 8035 = -124.5 A and
31215/31216 = -126.3 A: only 3170 could have supplied it.
"""
from __future__ import annotations

import importlib

import pytest

_gm = importlib.import_module("growatt_under_test.growatt_modbus")


def _u32(value):
    value &= 0xFFFFFFFF
    return value >> 16, value & 0xFFFF


def _client(scan, profile="WIT_4000_15000TL3"):
    client = _gm.GrowattModbus(connection_type="tcp", host="10.0.0.1", port=502,
                               slave_id=1, register_map=profile)
    client.read_input_registers = (
        lambda start, count, log_errors=True: [scan.get(a, 0) for a in range(start, start + count)])
    client.read_holding_registers = lambda start, count: [0] * count
    return client


def _scan(power_raw, i8035, ivpp, i3170):
    p_hi, p_lo = _u32(power_raw)
    c_hi, c_lo = _u32(ivpp)
    return {
        3169: 5314, 3170: i3170 & 0xFFFF, 3171: 90,
        8034: 530, 8035: i8035 & 0xFFFF,
        31200: p_hi, 31201: p_lo,
        31214: 531, 31215: c_hi, 31216: c_lo, 31217: 90,
    }


# The reporter's discharge scan, verbatim.
DISCHARGE = _scan(power_raw=-42161, i8035=803, ivpp=-794, i3170=-795)
# 3170 the largest of the three, as on the polls where the sign flipped.
DISCHARGE_3170_LARGEST = _scan(power_raw=-42161, i8035=790, ivpp=-788, i3170=-812)
# Charging, with 3170 the largest: the +159.9 A case.
CHARGE_3170_LARGEST = _scan(power_raw=67570, i8035=-1245, ivpp=1263, i3170=1599)


@pytest.mark.parametrize("profile", ["WIT_4000_15000TL3", "WIT_29900_50000TL3_XHU"])
def test_3170_is_read_with_the_vpp_sign(profile):
    client = _client(DISCHARGE, profile)
    addr = 3170
    info = client.register_map['input_registers'][addr]
    assert info['name'] == 'battery_current_3k'
    assert info['scale'] == -0.1


def test_the_reporters_discharge_scan_reads_as_a_discharge():
    data = _client(DISCHARGE).read_all_data()
    assert data.battery_current == pytest.approx(80.3)


def test_3170_largest_while_discharging_keeps_the_sign():
    data = _client(DISCHARGE_3170_LARGEST).read_all_data()
    assert data.battery_current == pytest.approx(81.2)


def test_3170_largest_while_charging_keeps_the_sign():
    data = _client(CHARGE_3170_LARGEST).read_all_data()
    assert data.battery_current == pytest.approx(-159.9)


def test_all_three_candidates_agree_in_sign():
    client = _client(DISCHARGE)
    client.read_all_data()
    values = [client._get_register_value(a) for a in (8035, 3170)]
    assert all(v > 0 for v in values)
    assert client._battery_current_candidates_agree is True
