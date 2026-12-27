"""The configured slave ID must reach the device on every pymodbus version (#533).

pymodbus renamed the keyword twice: `unit`, then `slave`, then `device_id` (3.10). The
older names raise TypeError on newer versions, and a chain that does not try the current
name ends at a call without any ID. pymodbus then uses its default, 1, so an inverter with
another ID never sees the request.
"""
from __future__ import annotations

import importlib

import pytest

_gm = importlib.import_module("growatt_under_test.growatt_modbus")

SLAVE_ID = 111
KEYWORDS = ("device_id", "slave", "unit")


class _Response:
    def __init__(self, count):
        self.registers = [0] * count

    def isError(self):  # noqa: N802 - pymodbus spelling
        return False


class _Client:
    """Accepts one spelling of the ID keyword, like a given pymodbus version does."""

    def __init__(self, keyword):
        self.keyword = keyword
        self.ids = []

    def _call(self, count, kwargs):
        slave_id = kwargs.pop(self.keyword, 1)
        if kwargs:
            raise TypeError(f"unexpected keyword argument {next(iter(kwargs))!r}")
        self.ids.append(slave_id)
        return _Response(count)

    def read_input_registers(self, address, count=1, **kwargs):
        return self._call(count, kwargs)

    def read_holding_registers(self, address, count=1, **kwargs):
        return self._call(count, kwargs)

    def write_register(self, address, value, **kwargs):
        return self._call(1, kwargs)

    def write_registers(self, address, values, **kwargs):
        return self._call(len(values), kwargs)

    def is_socket_open(self):
        return True


@pytest.mark.parametrize("keyword", KEYWORDS)
@pytest.mark.parametrize("method, args", [
    ("read_input_registers", (0, 2)),
    ("read_holding_registers", (0, 2)),
    ("write_register", (0, 5)),
    ("write_registers", (0, [5, 6])),
])
def test_shared_connection_sends_the_configured_id(keyword, method, args):
    hub = _gm.SharedModbusConnection(host="10.0.0.1", port=502)
    hub._client = client = _Client(keyword)
    hub.begin_poll()

    assert getattr(hub, method)(*args, SLAVE_ID)
    assert client.ids == [SLAVE_ID]


# ---------------------------------------------------------------------------
# No call is ever made without the ID. The last fallback used to drop it, and pymodbus
# then sent the request to device 1 - on a shared gateway, another inverter.
# ---------------------------------------------------------------------------


class _NoKeywordClient(_Client):
    """A pymodbus that accepts none of the known spellings (a future rename)."""

    def __init__(self):
        super().__init__("never")


@pytest.mark.parametrize("method, args", [
    ("read_input_registers", (0, 2)),
    ("read_holding_registers", (0, 2)),
    ("write_register", (0, 5)),
    ("write_registers", (0, [5, 6])),
])
def test_shared_connection_never_sends_without_the_id(method, args):
    hub = _gm.SharedModbusConnection(host="10.0.0.1", port=502)
    hub._client = client = _NoKeywordClient()
    hub.begin_poll()

    assert not getattr(hub, method)(*args, SLAVE_ID)
    assert client.ids == [], "a request went out with no device ID, so to device 1"


@pytest.mark.parametrize("keyword", KEYWORDS)
def test_the_helper_passes_the_id_under_the_accepted_name(keyword):
    client = _Client(keyword)
    _gm._call_with_device_id(client.read_holding_registers, SLAVE_ID, address=0, count=2)
    assert client.ids == [SLAVE_ID]


def test_the_helper_raises_rather_than_dropping_the_id():
    client = _NoKeywordClient()
    with pytest.raises(TypeError):
        _gm._call_with_device_id(client.write_registers, SLAVE_ID, address=0, values=[1])
    assert client.ids == []


def test_no_modbus_call_in_the_client_module_omits_the_id():
    """Source-level: every request goes through the helper, none spells out a keyword."""
    import inspect
    src = inspect.getsource(_gm)
    for name in ("read_input_registers", "read_holding_registers",
                 "write_register", "write_registers"):
        for spelling in ("device_id=", "slave=", "unit="):
            assert f"{name}(address=start, count=count, {spelling}" not in src
    for fallback in ("read_input_registers(start, count)\n",
                     "read_holding_registers(address=start, count=count)\n",
                     "write_register(register, value)\n",
                     "write_registers(register, values)\n",
                     "read_holding_registers(address=start_address, count=count)\n"):
        assert f"client.{fallback}" not in src, fallback
