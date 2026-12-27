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

import logging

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
        self.holding_silent = False            # awake on input, ignoring holding reads
        self.holding_rejects = False
        self.requests: list[int] = []
        self.holding_requests: list[int] = []

    def read_input_registers(self, address, count, device_id=None, **_):
        self.requests.append(address)
        if self.asleep or address in self.never_answers:
            raise ModbusIOException("No response received after 3 retries")
        if address in self.rejects:
            return _Rejected()
        return _Ok(count)

    def read_holding_registers(self, address, count, device_id=None, **_):
        self.holding_requests.append(address)
        if self.asleep or self.holding_silent:
            raise ModbusIOException("No response received after 3 retries")
        if self.holding_rejects:
            return _Rejected()
        return _Ok(count)


def _client(bus: _Bus):
    client = _gm.GrowattModbus(connection_type="serial", device="/dev/null", register_map=MAP)
    client.client = bus
    client.min_read_interval = 0
    client._default_min_read_interval = 0
    client._fallback_min_read_interval = 0
    return client


def _poll(client, bus):
    """One poll attempt, as the coordinator runs it. Left open so the test can look at
    the attempt's state; the next _poll opens a fresh one."""
    bus.requests.clear()
    client.begin_poll_attempt()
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


# --- The first poll after the inverter was unreachable (#515, second report) ----------
#
# Waking at dawn, a MOD TL3-X answered its input range and then ignored seven holding
# reads (export and power control, then the identification reads) at 12 s each: the
# poll held the bus 91.5 s. Input had replied, so the rule above could not fire.

# Holding reads a wake-up poll makes after read_all_data, in the order the log showed.
WAKE_HOLDING = [(122, 2), (3, 1), (235, 4), (23, 5), (3000, 15), (9, 3), (125, 8)]


def _wake_poll(client, bus):
    bus.requests.clear()
    bus.holding_requests.clear()
    client.begin_poll_attempt()
    data = client.read_all_data()
    for start, count in WAKE_HOLDING:
        client.read_holding_registers(start, count)
    return data


def test_waking_inverter_stops_at_its_first_silent_holding_read():
    bus = _Bus()
    bus.holding_silent = True
    client = _client(bus)
    client._poll_recovering = True
    data = _wake_poll(client, bus)
    assert data is not None, "the input data that did arrive must still be published"
    assert len(bus.holding_requests) == 1, bus.holding_requests


def test_a_normal_poll_is_not_cut_short_by_a_silent_holding_read():
    """Outside recovery a silent holding range is tried and the poll carries on, so a
    range a model never serves cannot cost more than the one wake-up poll."""
    bus = _Bus()
    bus.holding_silent = True
    client = _client(bus)
    _wake_poll(client, bus)
    assert not client._attempt_silent
    assert bus.holding_requests[-len(WAKE_HOLDING):] == [s for s, _ in WAKE_HOLDING]


def test_a_rejected_holding_read_is_a_reply_while_recovering():
    bus = _Bus()
    bus.holding_rejects = True
    client = _client(bus)
    client._poll_recovering = True
    _wake_poll(client, bus)
    assert not client._attempt_silent
    assert bus.holding_requests[-len(WAKE_HOLDING):] == [s for s, _ in WAKE_HOLDING]


def test_holding_history_is_not_input_history():
    """Holding 0 answering says nothing about input 0 - the two spaces overlap (rule 2).
    With no input history a silent input range must not end the attempt."""
    bus = _Bus()
    client = _client(bus)
    client.read_holding_registers(0, 10)
    bus.asleep = True
    _poll(client, bus)
    assert not client._attempt_silent
    assert any(a >= 3000 for a in bus.requests), bus.requests


def test_coordinator_tells_the_client_it_is_waking():
    """The client only knows it is recovering because the coordinator says so. The
    state itself is tested in test_direct_poll_releases_bus.py."""
    import pathlib
    src = (pathlib.Path(__file__).parents[1] / "custom_components" / "growatt_modbus"
           / "coordinator.py").read_text(encoding="utf-8")
    assert "self._client._poll_recovering = self._waking" in src


# --- A write is not part of the poll (#515, third report) -----------------------------
#
# A write called during a wake-up poll waited for the bus, then ran its own reads after
# the poll had been cut short. The "given up" flag outlived the poll, so the check before
# the write and the read-back after it were answered None without being sent, and the
# log said "Could not read back register 3 (comm error)" and then "verified".

import threading
import time


def test_a_write_after_a_cut_short_poll_reads_the_bus():
    bus = _Bus()
    bus.holding_silent = True
    client = _client(bus)
    client._poll_recovering = True
    _wake_poll(client, bus)
    assert client.end_poll_attempt() is True, "the poll was cut short"

    bus.holding_silent = False
    bus.holding_requests.clear()
    assert client.read_holding_registers(2, 1) is not None
    assert bus.holding_requests == [2]


def test_a_read_queued_behind_the_poll_is_not_skipped():
    """The field case exactly: the write's first read asked for the bus while the poll
    held it, and got it only after the poll had given up."""
    bus = _Bus()
    bus.holding_silent = True
    client = _client(bus)
    client._poll_recovering = True
    got = {}

    with client._bus("poll"):
        _wake_poll(client, bus)
        assert client._attempt_silent
        bus.holding_silent = False     # the inverter answers by the time the write runs
        writer = threading.Thread(
            target=lambda: got.setdefault("regs", client.read_holding_registers(2, 1))
        )
        writer.start()
        time.sleep(0.2)
        assert "regs" not in got, "the read did not wait for the poll"
        client.end_poll_attempt()
    writer.join(5)

    assert got["regs"] is not None, "skipped as if it were part of the given-up poll"
    assert bus.holding_requests[-1] == 2


def test_a_silent_read_outside_a_poll_gives_nothing_up():
    """The write's own read timing out must not cut short the reads after it - nor say
    it is ending a poll."""
    bus = _Bus()
    client = _client(bus)
    client._poll_recovering = True
    bus.holding_silent = True
    assert client.read_holding_registers(2, 1) is None
    assert not client._attempt_silent

    bus.holding_silent = False
    bus.holding_requests.clear()
    assert client.read_holding_registers(3, 1) is not None
    assert bus.holding_requests == [3]


def _verified_write(monkeypatch, bus):
    monkeypatch.setattr(_gm, "WRITE_VERIFY_DELAY", 0)
    client = _client(bus)
    client.write_register = lambda register, value, **_: True
    return client, client.write_register_verified(3, 0)


def test_an_unreadable_read_back_is_not_called_verified(monkeypatch):
    bus = _Bus()
    bus.holding_silent = True
    client, result = _verified_write(monkeypatch, bus)
    assert result == (True, True), "an unreadable read-back still does not fail the write"
    assert _gm.read_back_note(client) == "not read back"


def test_a_matching_read_back_is_verified(monkeypatch):
    client, result = _verified_write(monkeypatch, _Bus())   # reads back 0, as written
    assert result == (True, True)
    assert _gm.read_back_note(client) == "verified"


def test_the_log_names_waking_when_both_reasons_apply(caplog):
    """#515: the first block of a waking poll logged only "which normally answers", which
    read as if the waking state had ended. It had not."""
    bus = _Bus()
    client = _client(bus)
    _poll(client, bus)                      # every range answers once: history
    client.end_poll_attempt()
    bus.asleep = True
    client._poll_recovering = True
    with caplog.at_level(logging.INFO):
        _poll(client, bus)
    assert "still waking up" in caplog.text
    assert "which normally answers" not in caplog.text
