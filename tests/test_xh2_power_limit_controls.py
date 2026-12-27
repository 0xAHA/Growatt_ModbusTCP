"""MIN TL-XH2 power limiting (#524).

On a MIN 3000TL-XH2, holding 3 (V1.39 Active Power Rate) accepted 10 and 20, the inverter
limited its output to match, and the value was lost after an off/on cycle.

The VPP export limitation registers depend on the RJ45 port: on the "SYN" port writes to
30200 returned Illegal Function and 30154 refused FC 06 and FC 16, while on the port
labelled "RS485" (VPP communication) an FC 06 write to 30154 was accepted. So the VPP
Export Limit controls stay offered on the XH2.

The control filters below are the ones number.py and select.py apply to every generic
control; the HA platforms themselves need homeassistant to import.
"""
from __future__ import annotations

import importlib

import pytest

_const = importlib.import_module("growatt_under_test.const")
_gm = importlib.import_module("growatt_under_test.growatt_modbus")

XH2 = "MIN_TL_XH2_3000_10000_V201"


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


@pytest.mark.parametrize("control", ["vpp_export_limit_enable", "vpp_export_limit_power_rate"])
def test_the_export_limit_controls_stay_offered(control):
    """Refused on the SYN port, accepted on the RS485 (VPP) port: not read-only."""
    assert _offered(XH2, control)


def test_max_output_power_rate_is_offered():
    assert _offered(XH2, "max_output_power_rate")


def test_it_still_checks_whether_the_write_is_stored():
    """Holding 2 read 0 on the reporter's unit: V1.39 says 3-5 are then not stored."""
    assert _const.WRITABLE_REGISTERS["max_output_power_rate"]["stored_if_holding_reads"] == (2, 1)


@pytest.mark.parametrize("control", ["vpp_export_limit_enable", "vpp_export_limit_power_rate"])
def test_other_vpp_profiles_keep_the_export_limit_controls(control):
    assert _offered("MIN_TL_XH_3000_10000_V201", control)


def _client(holding):
    client = _gm.GrowattModbus(connection_type="tcp", host="10.0.0.1", port=502,
                               slave_id=1, register_map=XH2)
    client.read_input_registers = lambda start, count, log_errors=True: [0] * count

    def read_holding(start, count):
        if start <= 3 < start + count and 3 not in holding:
            return None                      # the inverter refuses holding 3
        return [holding.get(a, 0) for a in range(start, start + count)]

    client.read_holding_registers = read_holding
    return client


def test_a_read_rate_is_published():
    data = _client({3: 20}).read_all_data()
    assert data.max_output_power_rate == 20
    assert "max_output_power_rate" not in data.unread_fields


def test_a_refused_read_is_unknown_not_100():
    data = _client({}).read_all_data()
    assert "max_output_power_rate" in data.unread_fields


# ---------------------------------------------------------------------------
# Static active power limitation, VPP holding 30154 (#524)
#
# Holding 3 does not answer on the RS485 (VPP) port. Through that port 30154 limited
# output once Control Authority (30100) was 1, and was ignored while it was 0.
# ---------------------------------------------------------------------------

LIMIT = "static_active_power_limit"


def test_static_limit_is_offered_on_the_xh2():
    assert _offered(XH2, LIMIT)


@pytest.mark.parametrize("profile", sorted(p for p in _const.REGISTER_MAPS if p != XH2))
def test_static_limit_is_offered_nowhere_else(profile):
    assert not _offered(profile, LIMIT)


def test_static_limit_is_off_by_default():
    """It depends on Control Authority, which takes the TOU schedule out of circuit."""
    assert _const.WRITABLE_REGISTERS[LIMIT]["disabled_by_default"] is True


def test_static_limit_is_gated_on_its_own_read():
    assert _const.VPP_CONTROL_AVAILABILITY_FLAG[LIMIT] == "vpp_static_power_limit_available"


def test_static_limit_reading_is_published():
    data = _client({30154: 40}).read_all_data()
    assert data.static_active_power_limit == 40
    assert data.vpp_static_power_limit_available is True


def test_a_refused_static_limit_read_is_not_published():
    client = _client({})
    plain = client.read_holding_registers

    def refuse_30154(start, count):
        if start <= 30154 < start + count:
            return None
        return plain(start, count)

    client.read_holding_registers = refuse_30154
    data = client.read_all_data()
    assert data.vpp_static_power_limit_available is False
