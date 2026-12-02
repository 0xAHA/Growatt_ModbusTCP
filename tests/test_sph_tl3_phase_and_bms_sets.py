"""A profile offers a BMS sensor only when its map defines the register (#403, #514).

Every BMS attribute is set dynamically, and only when `_find_register_by_name()` finds a
register for it, so a BMS key in the sensor set with no register behind it creates nothing.
That made offering the whole of BMS_SENSORS look harmless. It is not, once a register is
withdrawn: the SPH-TL3 cell voltages were mapped in v2.0.1-b2 and removed in b3 (#403), and
the entities they had created stayed in the registry as Unavailable. Setup's cleanup removes
only the keys a profile does not offer, and these keys were still offered (#514).
"""
from __future__ import annotations

import importlib

import pytest

_dp = importlib.import_module("growatt_under_test.device_profiles")
_profiles = importlib.import_module("growatt_under_test.profiles")


def _input_names(map_name: str) -> set:
    """Every name `_find_register_by_name()` can resolve: name, alias and maps_to."""
    names = set()
    for reg in _profiles.REGISTER_MAPS[map_name]["input_registers"].values():
        names |= {reg.get("name"), reg.get("alias"), reg.get("maps_to")}
    return names


@pytest.mark.parametrize("profile_key", sorted(_dp.INVERTER_PROFILES))
def test_every_offered_bms_sensor_has_a_register(profile_key):
    profile = _dp.INVERTER_PROFILES[profile_key]
    offered = profile["sensors"] & _dp.BMS_SENSORS
    unmapped = sorted(offered - _input_names(profile["register_map"]))
    assert not unmapped, (
        f"{profile_key} offers {unmapped} but its map has no register for them. Nothing "
        "can populate them, and an entity left from an earlier mapping will never be "
        "cleaned up while the key stays in the sensor set."
    )


@pytest.mark.parametrize("profile_key", ["sph_tl3_3000_10000", "sph_tl3_3000_10000_v201"])
def test_sph_tl3_no_longer_offers_the_withdrawn_cell_voltages(profile_key):
    sensors = _dp.INVERTER_PROFILES[profile_key]["sensors"]
    assert not ({"bms_max_cell_volt", "bms_min_cell_volt"} & sensors)
    assert {"bms_status", "bms_error", "bms_cycle_count", "bms_soh"} <= sensors
