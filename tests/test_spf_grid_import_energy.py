"""SPF grid import energy = AC charge + AC discharge (#523).

The off-grid protocol has no grid-import counter, and the SPF's Grid Energy and Grid
Import Energy sensors were derived from load energy this profile does not report, so all
four read 0 on every SPF.

Grid energy is split by where it goes: AC charge (input 56-59) into the battery, AC
discharge (input 64-67) through to the loads. On an SPF 6000 ES Plus the sum matched
ShinePhone's "Imported from Grid" to 0.1 kWh, on today and total, at two operating points
with both counters moving between them:

    0.1 + 3.1  = 3.2   and   3.3 + 15.3 = 18.6   (12 Dec, 13:10)
    0.7 + 0.9  = 1.6   and   4.0 + 16.2 = 20.2   (13 Dec, 09:36)
"""
from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pytest

_gm = importlib.import_module("growatt_under_test.growatt_modbus")
_const = importlib.import_module("growatt_under_test.const")
_dp = importlib.import_module("growatt_under_test.device_profiles")

COMPONENT = Path(__file__).resolve().parent.parent / "custom_components" / "growatt_modbus"
SPF_MAP = "SPF_3000_6000_ES_PLUS"
GRID_SENSORS = (
    "grid_energy_today", "grid_energy_total",
    "grid_import_energy_today", "grid_import_energy_total",
)


def _inputs(ac_charge_today, ac_charge_total, ac_dis_today, ac_dis_total):
    """Raw x0.1 kWh low words; all four values fit in the low word."""
    return {57: ac_charge_today, 59: ac_charge_total, 65: ac_dis_today, 67: ac_dis_total}


def _poll(inputs: dict, register_map: str = SPF_MAP, unread=()):
    client = _gm.GrowattModbus(connection_type="serial", register_map=register_map)
    client.read_input_registers = lambda start, count, log_errors=True: [
        inputs.get(a, 0) for a in range(start, start + count)
    ]
    client.read_holding_registers = lambda start, count: [0] * count

    # The SPF reads 0-97 as one block, so a failed block fails the whole poll. One
    # counter going unread is simulated where the poll records it.
    real_set = client._set_from_register

    def set_from_register(data, field_name, address):
        real_set(data, field_name, address)
        if field_name in unread:
            data.unread_fields.add(field_name)

    client._set_from_register = set_from_register
    data = client.read_all_data()
    assert data is not None
    return data


@pytest.mark.parametrize("raw, today, total", [
    (_inputs(1, 33, 31, 153), 3.2, 18.6),    # 12 Dec reading
    (_inputs(7, 40, 9, 162), 1.6, 20.2),     # 13 Dec reading
])
def test_the_sum_matches_shinephone(raw, today, total):
    data = _poll(raw)
    assert data.energy_from_grid_today == pytest.approx(today)
    assert data.energy_from_grid_total == pytest.approx(total)


def test_a_genuine_zero_is_published():
    data = _poll({})
    assert data.energy_from_grid_today == 0.0
    assert "energy_from_grid_today" not in data.unread_fields
    assert "energy_from_grid_total" not in data.unread_fields


def test_an_unread_counter_makes_the_sum_unread():
    """Half a sum is not a reading (#384): one counter missing must not publish the other
    alone as the day's grid import."""
    data = _poll(_inputs(1, 33, 31, 153), unread=("ac_discharge_energy_today",))
    assert "energy_from_grid_today" in data.unread_fields
    assert "energy_from_grid_total" not in data.unread_fields
    assert data.energy_from_grid_total == pytest.approx(18.6)


@pytest.mark.parametrize("register_map", sorted(
    name for name, m in _const.REGISTER_MAPS.items()
    if name != SPF_MAP and "input_registers" in m
))
def test_only_the_spf_sets_it(register_map):
    """The attribute is set dynamically so the sensors' hasattr() test means something
    (rule 6). Any other map setting it would switch that profile's grid energy over."""
    assert not _const.REGISTER_MAPS[register_map].get("grid_import_from_ac_energy")


def test_the_spf_profile_carries_the_flag_and_the_sensors():
    assert _const.REGISTER_MAPS[SPF_MAP].get("grid_import_from_ac_energy") is True
    sensors = _dp.INVERTER_PROFILES["spf_3000_6000_es_plus"]["sensors"]
    for key in GRID_SENSORS:
        assert key in sensors, key


def _sensor_branch(key: str) -> str:
    source = (COMPONENT / "sensor.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if (isinstance(node, ast.If) and isinstance(node.test, ast.Compare)
                and isinstance(node.test.comparators[0], ast.Constant)
                and node.test.comparators[0].value == key
                and "self._sensor_key" in ast.get_source_segment(source, node.test)):
            return "\n".join(ast.get_source_segment(source, n) for n in node.body)
    raise AssertionError(f"no native_value branch for {key}")


@pytest.mark.parametrize("key", GRID_SENSORS)
def test_every_grid_energy_sensor_uses_it_and_respects_unread(key):
    period = key.rsplit("_", 1)[1]
    body = _sensor_branch(key)
    assert f"energy_from_grid_{period}" in body, (
        f"{key} does not read energy_from_grid_{period} - it would stay 0 on SPF"
    )
    assert f'"energy_from_grid_{period}" in' in body, (
        f"{key} does not check whether the sum was read - a failed poll would publish 0"
    )


# --- Scanner labels ---------------------------------------------------------------
# The reporter's scan labelled input 57 (AC charge energy today) "Time_Total_H" and 65
# (AC discharge energy today) "PV2_Energy_Total_H": the grid-tied map, applied to an
# off-grid layout that gives the same addresses different meanings.

_diag = importlib.import_module("growatt_under_test.diagnostic")


class _Coordinator:
    def __init__(self, register_map: str):
        self._client = type("C", (), {"register_map": _const.REGISTER_MAPS[register_map]})()


@pytest.mark.parametrize("address, expected", [
    (57, "charge_energy_today_low"),
    (65, "ac_discharge_energy_today_low"),
])
def test_offgrid_scan_labels_come_from_the_profile(address, expected):
    label = _diag._input_register_label(address, _Coordinator(SPF_MAP))
    assert label.startswith(expected), label


def test_an_offgrid_address_the_profile_lacks_gets_no_grid_tied_label():
    regs = _const.REGISTER_MAPS[SPF_MAP]["input_registers"]
    address = next(a for a in range(0, 125) if a not in regs and a in _diag.INPUT_REGISTERS_BASE)
    assert _diag._input_register_label(address, _Coordinator(SPF_MAP)) is None


def test_grid_tied_profiles_keep_the_generic_labels():
    coordinator = _Coordinator("MIN_7000_10000TL_X")
    assert _diag._input_register_label(57, coordinator) == _diag._lookup_register_info(57)
    assert _diag._input_register_label(57, None) == _diag._lookup_register_info(57)


def test_the_input_range_export_uses_it():
    source = (COMPONENT / "diagnostic.py").read_text(encoding="utf-8")
    assert "suggested_match = _input_register_label(reg_addr, coordinator)" in source
