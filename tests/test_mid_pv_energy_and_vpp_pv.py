"""MID per-MPPT energy (input 59-70) and the MID VPP PV block layout (#525).

Read on a MID 15KTL3-XL2 (DTC 5001, VPP 2.00): input 59-70 hold Epv1-3 today/total at
0.1 kWh, and the VPP PV block 31010-31015 is voltage/current only, one pair per input,
as protocol-vpp.md defines it. The shared VPP_V201_PV2_INPUT block put a 32-bit power at
31012/31013, which on this inverter is PV2 voltage/current.
"""
from __future__ import annotations

import importlib

import pytest

from .test_register_decoding import _client

_profiles = importlib.import_module("growatt_under_test.profiles")
_dp = importlib.import_module("growatt_under_test.device_profiles")

MID_MAPS = ("MID_15000_25000TL3_X", "MID_15000_25000TL3_X_V201")
MID_KEYS = ("mid_15000_25000tl3_x", "mid_15000_25000tl3_x_v201")
COUNTERS = (
    (59, 60, "pv1_energy_today"),
    (61, 62, "pv1_energy_total"),
    (63, 64, "pv2_energy_today"),
    (65, 66, "pv2_energy_total"),
    (67, 68, "pv3_energy_today"),
    (69, 70, "pv3_energy_total"),
)


@pytest.mark.parametrize("map_name", MID_MAPS)
@pytest.mark.parametrize("high_address,low_address,name", COUNTERS)
def test_mid_energy_counter_metadata(map_name, high_address, low_address, name):
    registers = _profiles.REGISTER_MAPS[map_name]["input_registers"]
    high, low = registers[high_address], registers[low_address]
    assert high["name"] == f"{name}_high"
    assert low["name"] == f"{name}_low"
    assert high["pair"] == low_address and low["pair"] == high_address
    assert low["combined_scale"] == 0.1
    assert low["combined_unit"] == "kWh"
    assert not high.get("signed") and not low.get("signed")


@pytest.mark.parametrize("map_name", MID_MAPS)
@pytest.mark.parametrize("high_address,low_address,name", COUNTERS)
def test_mid_energy_counter_decoding(map_name, high_address, low_address, name):
    registers = _profiles.REGISTER_MAPS[map_name]["input_registers"]
    client = _client(registers, {high_address: 1, low_address: 4464})
    assert client._find_register_by_name(f"{name}_low") == low_address
    assert client._get_register_value(low_address) == pytest.approx(7000.0)   # raw 70000 x 0.1 kWh


@pytest.mark.parametrize("key", MID_KEYS)
@pytest.mark.parametrize("high_address,low_address,name", COUNTERS)
def test_every_mapped_mid_counter_has_a_sensor(key, high_address, low_address, name):
    assert name in _dp.INVERTER_PROFILES[key]["sensors"]


V201 = _profiles.REGISTER_MAPS["MID_15000_25000TL3_X_V201"]["input_registers"]


@pytest.mark.parametrize("address,name,maps_to,unit", [
    (31010, "pv1_voltage_vpp", "pv1_voltage", "V"),
    (31011, "pv1_current_vpp", "pv1_current", "A"),
    (31012, "pv2_voltage_vpp", "pv2_voltage", "V"),
    (31013, "pv2_current_vpp", "pv2_current", "A"),
    (31014, "pv3_voltage_vpp", "pv3_voltage", "V"),
    (31015, "pv3_current_vpp", "pv3_current", "A"),
])
def test_mid_vpp_pv_block_is_voltage_and_current(address, name, maps_to, unit):
    reg = V201[address]
    assert reg["name"] == name
    assert reg.get("maps_to") == maps_to
    assert reg["unit"] == unit
    assert reg["scale"] == 0.1
    assert "pair" not in reg


def test_mid_vpp_pv_block_has_no_per_input_power():
    """31016-31025 read 0 on #525 and are PV4-PV8 in the protocol: nothing mapped."""
    for address in range(31016, 31026):
        assert address not in V201, address
    for reg in V201.values():
        assert reg.get("maps_to") not in {"pv1_power", "pv2_power", "pv3_power"}


def test_mid_vpp_pv_input_power_decodes_and_is_not_preferred():
    # 31058/31059 = 105154 -> 10515.4 W (read 1 on #525)
    client = _client(V201, {31058: 105154 >> 16, 31059: 105154 & 0xFFFF})
    assert client._get_register_value(31059) == pytest.approx(10515.4)
    assert client._find_register_by_name("pv_total_power_low") == 2


@pytest.mark.parametrize("name,native", [
    ("pv1_voltage", 3), ("pv1_current", 4),
    ("pv2_voltage", 7), ("pv2_current", 8),
    ("pv3_voltage", 11), ("pv3_current", 12),
])
def test_native_pv_registers_still_resolve_first(name, native):
    client = _client(V201, {})
    assert client._find_register_by_name(name) == native


def test_mid_vpp_pv_readings_from_525_decode_to_the_right_inputs():
    """Read 2 on #525: VPP and native agreed exactly on every input."""
    cache = {31010: 3803, 31011: 83, 31012: 3912, 31013: 115, 31014: 1773, 31015: 166}
    client = _client(V201, cache)
    assert client._get_register_value(31012) == pytest.approx(391.2)   # PV2 V
    assert client._get_register_value(31014) == pytest.approx(177.3)   # PV3 V
    assert client._get_register_value(31015) == pytest.approx(16.6)    # PV3 A
