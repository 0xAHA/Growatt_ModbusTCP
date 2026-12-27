"""SPH-TL3 storage-range system fault words, input 1001-1008 (#518).

An SPH 10000TL3 showed Error 428 ("boost converter short-circuited") for two days. Status
read Fault, but Fault Code (input 105) and Warning Code stayed 0 throughout. Only the
system fault words changed: 1003 = 0x0080, 1005 = 0x0020, 1006 = 0x1000, all 0 when
normal; 1008 read 0x0C00 in normal operation.

V1.39 refers these words to a Hybrid fault table that none of our documents contain, so
they are published raw, in hex, for the user and Growatt support to read.
"""
from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pytest

_gm = importlib.import_module("growatt_under_test.growatt_modbus")
_const = importlib.import_module("growatt_under_test.const")
_dp = importlib.import_module("growatt_under_test.device_profiles")

COMPONENT = Path(__file__).parent.parent / "custom_components" / "growatt_modbus"
MAPS = ["SPH_TL3_3000_10000", "SPH_TL3_3000_10000_V201"]
FIELDS = [f"storage_fault_word_{n}" for n in range(8)]

# The reporter's reading during Error 428.
ERROR_428 = {0: 3, 1000: 3, 1003: 0x0080, 1005: 0x0020, 1006: 0x1000}
NORMAL = {0: 1, 1000: 5, 1008: 0x0C00}


def _poll(map_name: str, inputs: dict, dead: range | None = None):
    client = _gm.GrowattModbus(connection_type="serial", register_map=map_name)

    def read_input(start, count, log_errors=True):
        span = range(start, start + count)
        if dead is not None and any(a in dead for a in span):
            return None
        return [inputs.get(a, 0) for a in span]

    client.read_input_registers = read_input
    client.read_holding_registers = lambda start, count: [0] * count
    data = client.read_all_data()
    assert data is not None
    return data


@pytest.mark.parametrize("map_name", MAPS)
def test_the_error_428_reading_reaches_the_fields(map_name):
    data = _poll(map_name, ERROR_428)
    assert [getattr(data, f) for f in FIELDS] == [0, 0, 0x0080, 0, 0x0020, 0x1000, 0, 0]
    assert not set(FIELDS) & data.unread_fields


@pytest.mark.parametrize("map_name", MAPS)
def test_the_normal_reading_keeps_word_7(map_name):
    data = _poll(map_name, NORMAL)
    assert data.storage_fault_word_7 == 0x0C00


@pytest.mark.parametrize("map_name", MAPS)
def test_a_block_that_did_not_read_is_unknown_not_no_fault(map_name):
    """0x0000 would claim "no fault". A missed read must not say that."""
    data = _poll(map_name, ERROR_428, dead=range(1001, 1009))
    assert set(FIELDS) <= data.unread_fields


@pytest.mark.parametrize("map_name", MAPS)
def test_the_names_do_not_collide_with_the_vpp_fault_words(map_name):
    """The V2.01 map carries 31002/31003 as system_fault_word1/2; the lookup takes the
    first match, so the storage words need names of their own."""
    regs = _const.REGISTER_MAPS[map_name]["input_registers"]
    for n, field in enumerate(FIELDS):
        hits = [a for a, r in regs.items() if r.get("name") == field]
        assert hits == [1001 + n], (field, hits)


@pytest.mark.parametrize("profile", ["sph_tl3_3000_10000", "sph_tl3_3000_10000_v201"])
def test_both_sph_tl3_profiles_offer_them(profile):
    assert set(FIELDS) <= _dp.INVERTER_PROFILES[profile]["sensors"]


def test_no_other_profile_offers_them():
    for key, profile in _dp.INVERTER_PROFILES.items():
        if key.startswith("sph_tl3_"):
            continue
        assert not set(FIELDS) & profile.get("sensors", set()), key


def test_sensor_definitions_are_hex_diagnostic_and_disabled():
    """sensor.py imports Home Assistant, so the generated definition is checked in source."""
    source = (COMPONENT / "sensor.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    defs = next(
        n.value for n in tree.body
        if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "SENSOR_DEFINITIONS"
    )
    entries = {
        k.value: ast.get_source_segment(source, v)
        for k, v in zip(defs.keys, defs.values)
        if isinstance(k, ast.Constant)
    }
    for f in FIELDS:
        body = entries[f]
        assert '"hex": True' in body, f
        assert '"disabled_by_default": True' in body, f
        assert "EntityCategory.DIAGNOSTIC" in body, f
        assert "state_class" not in body, f  # a hex string is not a measurement
        assert f'"attr": "{f}"' in body, f
    for f in FIELDS:
        assert _const.get_device_type_for_sensor(f) == _const.DEVICE_TYPE_INVERTER


def _hex_formatter():
    """The formatting branch of GrowattModbusSensor.native_value, run on its own."""
    source = (COMPONENT / "sensor.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    branch = next(
        n for n in ast.walk(tree)
        if isinstance(n, ast.If) and 'self._sensor_def.get("hex")' in ast.get_source_segment(source, n.test)
    )
    ret = branch.body[0]
    expr = ast.get_source_segment(source, ret.value)
    return lambda value: eval(expr, {"int": int}, {"value": value})


@pytest.mark.parametrize("raw, shown", [
    (0x0080, "0x0080"), (0x1000, "0x1000"), (0x0C00, "0x0C00"), (0, "0x0000"), (0xFFFF, "0xFFFF"),
])
def test_values_are_shown_as_four_digit_hex(raw, shown):
    assert _hex_formatter()(raw) == shown
