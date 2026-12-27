"""Generator charge current range on the SPE 8000-12000 ES (#516).

Holding 83 has one WRITABLE_REGISTERS entry, written for the SPF with an 80 A ceiling. The
SPE map inherits the SPF holding registers, so the SPE got that ceiling too - while an
SPE 12000 ES offers 0-250 A on the inverter and its register already held 115 and 120.
Home Assistant validates an entity's state against its bounds, so those values could not
even be displayed correctly.

`number.py` imports Home Assistant, which this suite does not have, so the wiring is
checked in the source and the range logic through the const helper it calls.
"""
from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pytest

_const = importlib.import_module("growatt_under_test.const")
COMPONENT = Path(__file__).parent.parent / "custom_components" / "growatt_modbus"
GEN = _const.WRITABLE_REGISTERS["gen_charge_current"]


def test_spe_gets_250_amps():
    assert _const.control_config_for_profile(GEN, "SPE_8000_12000_ES")["valid_range"] == (0, 250)


@pytest.mark.parametrize("measured", [115, 120])
def test_the_values_the_spe_reported_are_inside_its_range(measured):
    lo, hi = _const.control_config_for_profile(GEN, "SPE_8000_12000_ES")["valid_range"]
    assert lo <= measured <= hi


@pytest.mark.parametrize("map_name", ["SPF_3000_6000_ES_PLUS", None])
def test_other_maps_keep_the_spf_ceiling(map_name):
    assert _const.control_config_for_profile(GEN, map_name)["valid_range"] == (0, 80)


def test_the_shared_entry_is_not_modified():
    _const.control_config_for_profile(GEN, "SPE_8000_12000_ES")
    assert GEN["valid_range"] == (0, 80)


def test_a_control_without_overrides_is_returned_as_is():
    cfg = _const.WRITABLE_REGISTERS["ac_charge_current"]
    assert _const.control_config_for_profile(cfg, "SPE_8000_12000_ES") is cfg


def test_override_names_a_real_register_map():
    """A typo in the map name would silently leave the 80 A cap in place."""
    for name, cfg in _const.WRITABLE_REGISTERS.items():
        for map_name in cfg.get("valid_range_by_profile", {}):
            assert map_name in _const.REGISTER_MAPS, f"{name}: unknown map {map_name}"


def test_spe_profile_documents_the_same_range():
    spe = _const.REGISTER_MAPS["SPE_8000_12000_ES"]["holding_registers"][83]
    assert spe["valid_range"] == (0, 250)


def test_number_setup_applies_the_per_profile_config():
    """The generic number loop must build entities from the resolved config, not the
    shared entry - otherwise the helper exists and nothing uses it."""
    source = (COMPONENT / "number.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    setup = next(n for n in ast.walk(tree)
                 if isinstance(n, ast.AsyncFunctionDef) and n.name == "async_setup_entry")
    calls = [
        n for n in ast.walk(setup)
        if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "GrowattGenericNumber"
    ]
    generic = [c for c in calls
               if "control_config_for_profile(control_config, register_map_name)"
               in (ast.get_source_segment(source, c) or "")]
    assert generic, "generic number entities are not built from control_config_for_profile"
