"""SPH-TL3 EPS / UPS output (input 1067-1079, V1.39 "UPS information (offline)").

The values in FULL_CACHE are a real read from an SPH 10000TL3 BH-UP on grid, with backup loads
on the EPS port: 225.4/225.5/223.1 V, 0.2/0.2/0.3 A, 63.7/57.4/74.2 VA. Frequency (1067)
read 0 while on-grid, which is published as unknown rather than 0 Hz.

Covers the decode, the derived total and "EPS Active", the unread handling that stops a
missed block from publishing 0 V (#384, #450), and that the EPS device only reaches the
SPH-TL3 profiles.
"""
from __future__ import annotations

import importlib

import pytest

_gm = importlib.import_module("growatt_under_test.growatt_modbus")
_const = importlib.import_module("growatt_under_test.const")
_dp = importlib.import_module("growatt_under_test.device_profiles")

GrowattData = _gm.GrowattData

SPH_TL3_MAP = _const.REGISTER_MAPS["SPH_TL3_3000_10000"]

FULL_CACHE = {
    1067: 0,
    1068: 2254, 1069: 2, 1070: 0, 1071: 637,
    1072: 2255, 1073: 2, 1074: 0, 1075: 574,
    1076: 2231, 1077: 3, 1078: 0, 1079: 742,
}

EPS_FIELDS = (
    "eps_frequency",
    "eps_voltage_r", "eps_voltage_s", "eps_voltage_t",
    "eps_current_r", "eps_current_s", "eps_current_t",
    "eps_power_r", "eps_power_s", "eps_power_t",
)


def _client(cache: dict, register_map: dict = SPH_TL3_MAP) -> _gm.GrowattModbus:
    c = _gm.GrowattModbus.__new__(_gm.GrowattModbus)
    c.register_map = register_map
    c._register_cache = cache
    c._pair_shape_suspect = {}
    c._pair_shape_warned = set()
    c._underflow_warned = set()
    c._battery_power_scale_override = None
    return c


def _read(cache: dict, status: int = 5, register_map: dict = SPH_TL3_MAP) -> GrowattData:
    data = GrowattData()
    data.status = status
    _client(cache, register_map)._read_eps_data(data)
    return data


def test_the_measured_on_grid_read_decodes_to_the_values_seen_on_the_unit():
    data = _read(FULL_CACHE)

    assert data.eps_voltage_r == pytest.approx(225.4)
    assert data.eps_voltage_s == pytest.approx(225.5)
    assert data.eps_voltage_t == pytest.approx(223.1)
    assert data.eps_current_r == pytest.approx(0.2)
    assert data.eps_current_s == pytest.approx(0.2)
    assert data.eps_current_t == pytest.approx(0.3)
    assert data.eps_power_r == pytest.approx(63.7)
    assert data.eps_power_s == pytest.approx(57.4)
    assert data.eps_power_t == pytest.approx(74.2)
    assert data.eps_power == pytest.approx(195.3)
    assert data.unread_fields == {"eps_frequency"}  # 1067 read 0, see below


@pytest.mark.parametrize("status", [5, 7])
def test_a_zero_frequency_is_unknown_not_0_hz(status):
    """1067 reads 0 on-grid while the port carries 225 V, so 0 is not a measurement."""
    data = _read(FULL_CACHE, status=status)

    assert "eps_frequency" in data.unread_fields
    assert "eps_voltage_r" not in data.unread_fields


def test_a_non_zero_frequency_is_published():
    """Synthetic value: 1067 has not been read off-grid yet. Scale 0.01 Hz per V1.39."""
    data = _read({**FULL_CACHE, 1067: 5000}, status=7)

    assert data.eps_frequency == pytest.approx(50.0)
    assert data.unread_fields == set()


def test_power_is_a_32_bit_pair():
    cache = dict(FULL_CACHE)
    # 1 x 65536 + 4464 = 70000 raw -> 7000.0 VA (a low word at either end of its range
    # would trip the word-corruption guard, #446)
    cache[1070], cache[1071] = 1, 4464
    assert _read(cache).eps_power_r == pytest.approx(7000.0)


@pytest.mark.parametrize("status, active", [
    (5, 0),  # PV On-Grid
    (6, 0),  # Bat On-Grid
    (7, 1),  # PV+Bat Off-Grid
    (8, 1),  # Bat Off-Grid
    (3, 0),  # Fault - EPS output is not supplying either
    (1, 0),  # Self-test
])
def test_eps_active_follows_the_hybrid_off_grid_states(status, active):
    assert _read(FULL_CACHE, status=status).eps_active == active


def test_a_missed_block_is_unknown_not_zero_volts():
    """0 V on the backup port would read as an outage. A block that did not arrive must be
    reported unknown, and the total must not be built from defaults."""
    data = _read({})

    for attr in EPS_FIELDS:
        assert attr in data.unread_fields, f"{attr} read failed but was not marked unread"
    assert "eps_power" in data.unread_fields


def test_one_missing_phase_withholds_only_that_phase_and_the_total():
    cache = dict(FULL_CACHE)
    del cache[1075]
    data = _read(cache)

    assert data.unread_fields == {"eps_power_s", "eps_power", "eps_frequency"}
    assert data.eps_power_r == pytest.approx(63.7)
    assert data.eps_voltage_s == pytest.approx(225.5)


def test_a_profile_without_eps_registers_is_left_alone():
    data = _read(FULL_CACHE, status=7, register_map={"name": "no eps", "input_registers": {}})

    assert data.eps_active == 0
    assert data.unread_fields == set()


@pytest.mark.parametrize("map_key", ["SPH_TL3_3000_10000", "SPH_TL3_3000_10000_V201"])
def test_both_sph_tl3_maps_carry_the_eps_block(map_key):
    names = {r["name"] for r in _const.REGISTER_MAPS[map_key]["input_registers"].values()}
    for attr in EPS_FIELDS:
        reg = attr if not attr.startswith("eps_power_") else f"{attr}_low"
        assert reg in names, f"{map_key} lacks {reg}"


@pytest.mark.parametrize("profile_key", ["sph_tl3_3000_10000", "sph_tl3_3000_10000_v201"])
def test_sph_tl3_profiles_create_the_eps_sensors(profile_key):
    sensors = _dp.INVERTER_PROFILES[profile_key]["sensors"]
    assert _dp.SPH_TL3_EPS_SENSORS <= sensors


def test_eps_sensors_reach_no_other_profile():
    """SPA-TL3 shares the register map but was not checked against 1067-1079."""
    for key, profile in _dp.INVERTER_PROFILES.items():
        if key.startswith("sph_tl3_"):
            continue
        assert not (_dp.SPH_TL3_EPS_SENSORS & profile.get("sensors", set())), key


def test_every_eps_sensor_lands_on_the_eps_device():
    for key in _dp.SPH_TL3_EPS_SENSORS:
        assert _const.get_device_type_for_sensor(key) == _const.DEVICE_TYPE_EPS, key
