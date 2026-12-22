"""SPH/SPM HU: the VPP holding block and its controls (#532).

An SPM 6000TL-HU (DTC 21309, VPP V2.04, firmware UL2.61) answered the whole holding range
30000-30499, including 30100, 30200-30201 and 30407-30410. The HU profile mapped none of
them, so no HU unit was offered the VPP controls. It now carries the same block as the
SPH V2.01 profiles.

The control filters below are the ones number.py and select.py apply to every generic
control; the HA platforms themselves need homeassistant to import.
"""
from __future__ import annotations

import importlib

import pytest

_const = importlib.import_module("growatt_under_test.const")
_ad = importlib.import_module("growatt_under_test.auto_detection")

HU = "SPH_8000_10000_HU"

VPP_CONTROLS = [
    "control_authority",
    "vpp_export_limit_enable",
    "vpp_export_limit_power_rate",
    "remote_power_control_enable",
    "remote_power_control_charging_time",
    "remote_charge_and_discharge_power",
    "vpp_ac_charge_enable",
]


def _offered(profile: str, control_name: str) -> bool:
    control = _const.WRITABLE_REGISTERS[control_name]
    holding = _const.REGISTER_MAPS[profile].get("holding_registers", {})
    register = control["register"]
    if register not in holding or _const.is_read_only_register(holding[register]):
        return False
    if control.get("only_profiles") and profile not in control["only_profiles"]:
        return False
    if control.get("not_profiles") and profile in control["not_profiles"]:
        return False
    return True


@pytest.mark.parametrize("control", VPP_CONTROLS)
def test_hu_offers_the_vpp_controls(control):
    assert _offered(HU, control)


@pytest.mark.parametrize("control", VPP_CONTROLS)
def test_hu_matches_the_sph_v201_profiles(control):
    """Same block, same controls: HU is not a special case."""
    assert _offered("SPH_7000_10000_V201", control) == _offered(HU, control)


def test_hu_keeps_its_own_controls():
    for control in ("max_output_power_rate", "system_enable", "dry_contact_enable"):
        assert _offered(HU, control)


def test_hu_still_has_no_1000_range_battery_controls():
    """HU does not answer holding 1044, 1070-1071, 1090-1092 or 1100-1108."""
    holding = _const.REGISTER_MAPS[HU]["holding_registers"]
    for register in (1044, 1070, 1071, 1090, 1091, 1092, 1100, 1108):
        assert register not in holding


def test_hu_clock_stays_on_holding_45():
    """Adding 30104-30109 must not move the clock: it names no clock_register."""
    assert "clock_register" not in _const.REGISTER_MAPS[HU]


def test_dtc_21309_is_confirmed_on_the_hu_profile():
    entry = _ad.DTC_REGISTRY[21309]
    assert entry.profile == "sph_8000_10000_hu"
    assert entry.provenance == _ad.CONFIRMED
    assert "#532" in entry.evidence
