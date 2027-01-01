"""MOD/MID TOU schedule on VPP V2.05 firmware: holding 3332-3340, read-only (#539).

On V2.05 firmware the TOU controls are withdrawn, because writes to 3038-3059 revert and
the new Idle / Idle Charge modes read back there as Load First (#485). larrybml found the
mode and weekdays in holding 3332-3340, one register per slot. No Growatt document has
them, so the decoding is tested against the only ground truth we have: robintheander's
baseline scan in #485, taken while he recorded the same schedule from the web UI.
"""
from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pytest

_const = importlib.import_module("growatt_under_test.const")
COMPONENT = Path(__file__).parent.parent / "custom_components" / "growatt_modbus"

# Robin's baseline (#485): holding 3038-3045 / 3050-3051 and 3332-3336, as scanned.
# Slots 2-5 are his web-UI listing; slot 1 is not in it, so only its registers are used.
BASELINE = [
    # slot, start, end, extended, mode, enabled, start, end, days
    (1, 0xA200, 0x021E, 0x0080, "Battery First", True, "02:00", "02:30", "Daily"),
    (2, 0x4C00, 0x0D00, 0x0100, "Grid First", False, "12:00", "13:00", "Daily"),
    (3, 0x8E00, 0x0F00, 0x0204, "Idle Charge", True, "14:00", "15:00", "Wed"),
    (4, 0x1000, 0x111E, 0x0320, "Idle", False, "16:00", "17:30", "Sat"),
    (5, 0x4C22, 0x172D, 0x0170, "Grid First", False, "12:34", "23:45", "Fri, Sat, Sun"),
]


@pytest.mark.parametrize("slot, start, end, ext, mode, enabled, t_on, t_off, days", BASELINE)
def test_robins_scan_decodes_to_his_web_ui_schedule(
        slot, start, end, ext, mode, enabled, t_on, t_off, days):
    decoded = _const.decode_mod_tou_schedule(start, end, ext)
    assert (decoded["mode"], decoded["enabled"], decoded["start"], decoded["end"],
            decoded["days"]) == (mode, enabled, t_on, t_off, days)


def test_the_mode_comes_from_the_extended_register_not_the_legacy_priority():
    """Slot 3's legacy start register says Load First (priority bits 0). The web UI said
    Idle Charge, and that is the whole reason the controls were withdrawn."""
    assert (0x8E00 >> 13) & 3 == 0
    assert _const.decode_mod_tou_schedule(0x8E00, 0x0F00, 0x0204)["mode"] == "Idle Charge"


def test_an_undocumented_mode_is_shown_as_such_not_guessed():
    """Mode 3 is PV-only storage in the VPP per-period table, but nobody has seen it here."""
    assert _const.decode_mod_tou_schedule(0, 0, 3 << 7)["mode"] == "Unknown (3)"


@pytest.mark.parametrize("missing", ["start", "end", "ext"])
def test_nothing_is_decoded_from_a_missing_register(missing):
    values = {"start": 0x8E00, "end": 0x0F00, "ext": 0x0204}
    values[missing] = None
    assert _const.decode_mod_tou_schedule(values["start"], values["end"], values["ext"]) is None


def test_nine_slots_start_at_3332():
    assert _const.MOD_TOU_EXTENDED_BASE == 3332
    assert [p["period"] for p in _const.MOD_TOU_PERIODS] == list(range(1, 10))


def _method(source: str, cls: str, name: str) -> ast.FunctionDef:
    tree = ast.parse(source)
    klass = next(n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == cls)
    return next(n for n in klass.body if isinstance(n, ast.FunctionDef) and n.name == name)


def test_the_registers_are_read_on_both_fetch_paths():
    """The two fetch paths have diverged before (v1.3.5)."""
    coordinator = (COMPONENT / "coordinator.py").read_text(encoding="utf-8")
    assert coordinator.count("self._refresh_tou_schedule()") >= 2


def test_nothing_is_read_until_a_sensor_asks():
    """An extra read per poll is not free on a gateway that needs small blocks."""
    body = ast.unparse(_method((COMPONENT / "coordinator.py").read_text(encoding="utf-8"),
                               "GrowattModbusCoordinator", "_refresh_tou_schedule"))
    assert "if not self._tou_schedule_wanted" in body
    assert "self._read_holding(" in body, "must go through the safe helper (#426)"


def test_the_sensors_are_offered_only_where_the_controls_were_withdrawn():
    """Only V2.05 firmware is known to keep the schedule here; on older firmware the TOU
    controls work and 3332-3340 read 0 (#539)."""
    source = (COMPONENT / "sensor.py").read_text(encoding="utf-8")
    setup = next(n for n in ast.walk(ast.parse(source))
                 if isinstance(n, ast.AsyncFunctionDef) and n.name == "async_setup_entry")
    body = ast.unparse(setup)
    assert "if coordinator.tou_legacy_locked:\n" in body
    assert "entities.extend(_tou_schedule_sensors(" in body


def test_the_sensors_are_named():
    import json
    for name in ("strings.json", "translations/en.json"):
        strings = json.loads((COMPONENT / name).read_text(encoding="utf-8"))
        assert strings["entity"]["sensor"]["mod_tou_schedule"]["name"] == "TOU Period {period} Schedule"
