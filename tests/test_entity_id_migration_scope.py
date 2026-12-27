"""The v0.6.7 entity-ID migration renames only v0.6.6 double-prefix IDs (#528).

It runs on every setup. Before #528 it renamed any ID that differed from the generated
one, so an ID the user had customised in the entity settings reverted on every restart.

The full setup path is covered in tests_ha/test_entity_id_migration.py, which needs Home
Assistant and runs only in CI. This checks the shape rule on its own, locally.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

INIT = Path(__file__).parent.parent / "custom_components" / "growatt_modbus" / "__init__.py"


def _load_rule():
    source = INIT.read_text(encoding="utf-8")
    tree = ast.parse(source)
    node = next(
        n for n in tree.body
        if isinstance(n, ast.FunctionDef) and n.name == "_is_v066_entity_id"
    )
    ns: dict = {}
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(INIT), "exec"), ns)
    return ns["_is_v066_entity_id"]


is_v066 = _load_rule()


@pytest.mark.parametrize(
    ("entity_id", "domain", "device_slug"),
    [
        # The examples published in the v0.6.7 release notes.
        ("sensor.growatt_modbus_grid_growatt_modbus_energy_to_grid_today", "sensor", "growatt_modbus_grid"),
        ("sensor.growatt_modbus_battery_growatt_modbus_battery_soc", "sensor", "growatt_modbus_battery"),
        ("sensor.growatt_modbus_growatt_modbus_inverter_status", "sensor", "growatt_modbus"),
        ("number.growatt_modbus_battery_growatt_modbus_grid_first_stop_soc", "number", "growatt_modbus_battery"),
    ],
)
def test_a_v066_id_is_migrated(entity_id, domain, device_slug):
    assert is_v066(entity_id, domain, device_slug, "growatt_modbus")


@pytest.mark.parametrize(
    "entity_id",
    [
        # The ID the integration generates today.
        "sensor.growatt_modbus_grid_energy_to_grid_today",
        # IDs the user chose in the entity settings (#528).
        "sensor.wit_grid_export_today",
        "sensor.growatt_modbus_grid_export_today_custom",
        # Home Assistant's de-duplicated form.
        "sensor.growatt_modbus_grid_energy_to_grid_today_2",
    ],
)
def test_any_other_id_is_left_alone(entity_id):
    assert not is_v066(entity_id, "sensor", "growatt_modbus_grid", "growatt_modbus")


def test_the_rename_is_gated_on_the_rule():
    """The rule only helps if _try_rename actually consults it before renaming."""
    source = INIT.read_text(encoding="utf-8")
    tree = ast.parse(source)
    migrate = next(
        n for n in tree.body
        if isinstance(n, ast.FunctionDef) and n.name == "_migrate_entity_ids"
    )
    try_rename = next(
        n for n in ast.walk(migrate)
        if isinstance(n, ast.FunctionDef) and n.name == "_try_rename"
    )
    seg = ast.get_source_segment(source, try_rename)
    gate = seg.index("_is_v066_entity_id(")
    rename = seg.index("async_update_entity(")
    assert gate < rename
