"""A poll of an inverter that has gone quiet ends at its first silent block (#515).

Two MOD TL3-X on one RS485 adapter share the bus lock, and a poll holds it for a whole
attempt. At dawn one inverter was still asleep: every block of its attempt sent
retries + 1 requests and waited out the timeout on each, past the 60 s lock timeout, so a
write to the other inverter waited the full minute and failed without being sent.

These tests run the real read path against a fake pymodbus client and count what goes on
the bus.
"""
from __future__ import annotations

import importlib

import pytest
from pymodbus.exceptions import ModbusIOException

_gm = importlib.import_module("growatt_under_test.growatt_modbus")

MAP = "MOD_6000_15000TL3_XH"


class _Ok:
    def __init__(self, count):
        self.registers = [0] * count

    def isError(self):
        return False


class _Rejected:
    """A Modbus exception reply - the inverter is awake and refusing the address."""
    exception_code = 2
    registers = []

    def isError(self):
        return True


class _Bus:
    def __init__(self):
        self.asleep = False
        self.never_answers: set[int] = set()   # ranges this hardware does not serve
        self.rejects: set[int] = set()         # ranges answered with an exception
        self.requests: list[int] = []

    def read_input_registers(self, address, count, device_id=None, **_):
        self.requests.append(address)
        if self.asleep or address in self.never_answers:
            raise ModbusIOException("No response received after 3 retries")
        if address in self.rejects:
            return _Rejected()
        return _Ok(count)

    def read_holding_registers(self, address, count, device_id=None, **_):
        if self.asleep:
            raise ModbusIOException("No response received after 3 retries")
        return _Ok(count)


def _client(bus: _Bus):
    client = _gm.GrowattModbus(connection_type="serial", device="/dev/null", register_map=MAP)
    client.client = bus
    client.min_read_interval = 0
    client._default_min_read_interval = 0
    client._fallback_min_read_interval = 0
    return client


def _poll(client, bus):
    bus.requests.clear()
    return client.read_all_data()


def test_awake_poll_reads_every_range():
    bus = _Bus()
    client = _client(bus)
    assert _poll(client, bus) is not None
    assert len(bus.requests) > 1


def test_a_quiet_inverter_stops_at_its_first_block():
    bus = _Bus()
    client = _client(bus)
    _poll(client, bus)
    awake_blocks = len(bus.requests)

    bus.asleep = True
    assert _poll(client, bus) is None
    assert len(bus.requests) == 1, f"sent {bus.requests}, an awake poll sends {awake_blocks}"


def test_it_resumes_when_the_inverter_wakes():
    bus = _Bus()
    client = _client(bus)
    _poll(client, bus)
    bus.asleep = True
    _poll(client, bus)

    bus.asleep = False
    assert _poll(client, bus) is not None


def test_no_history_means_no_shortcut():
    """Started at night: no block has replied yet, so silence proves nothing and every
    range is tried, as before."""
    bus = _Bus()
    bus.asleep = True
    client = _client(bus)
    _poll(client, bus)
    assert not client._attempt_silent
    # Past the base range into the 3000 and VPP ranges, as before this change.
    assert any(a >= 3000 for a in bus.requests), bus.requests


def test_a_range_that_never_answers_does_not_end_the_attempt():
    """Some hardware does not serve one of its profile's ranges. If that range happens to
    be read first it is silent on every poll - and must not stop the ranges after it."""
    probe = _Bus()
    _poll(_client(probe), probe)
    first = probe.requests[0]

    bus = _Bus()
    bus.never_answers = {first}
    client = _client(bus)
    _poll(client, bus)
    n = len(bus.requests)
    assert _poll(client, bus) is not None
    assert len(bus.requests) == n


def test_a_rejected_range_counts_as_a_reply():
    """An exception reply means the inverter is awake (#361). A later silent block that
    normally answers is then a glitch, not sleep, and the attempt carries on."""
    # A rejected base chunk ends the base range by design, so the glitch is put in the
    # next range read, the 3000 block.
    first, second = 0, 3000

    bus = _Bus()
    client = _client(bus)
    _poll(client, bus)                      # every range has now answered once

    bus.rejects = {first}
    bus.never_answers = {second}            # transient: this block normally answers
    assert _poll(client, bus) is not None
    assert not client._attempt_silent, "attempt ended although the inverter had replied"
    assert bus.requests.index(second) < len(bus.requests) - 1, "nothing read after the glitch"


def test_while_given_up_nothing_reaches_the_bus():
    """The point of #515: once the attempt is given up, later reads in it cost nothing."""
    bus = _Bus()
    client = _client(bus)
    _poll(client, bus)
    bus.asleep = True
    _poll(client, bus)
    assert client._attempt_silent
    before = len(bus.requests)
    assert client.read_input_registers(3000, 10) is None
    assert len(bus.requests) == before
