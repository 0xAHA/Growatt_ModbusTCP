"""A serial line delivering noise must not hold a read for ever (#529).

pymodbus waits for a reply until a valid frame arrives or a whole timeout passes with
nothing received, and its RTU decoder never discards unmatched bytes. A MIN 3000 TL-XE on a
USB RS485 adapter held a core at 95-98% for hours after the inverter powered down, and
disabling the integration did not stop it.

These tests drive the real pymodbus client against a fake serial port, in a worker thread
so that a regression fails the test instead of hanging the suite.
"""

import importlib
import inspect
import random
import threading
import time

import pytest

pymodbus_client = pytest.importorskip("pymodbus.client")
from pymodbus.framer import FramerRTU  # noqa: E402  (exported here in 3.11 through 3.17)

_gm = importlib.import_module("growatt_under_test.growatt_modbus")

TIMEOUT_S = 0.3
# Generous: pymodbus retries a timed-out request a few times, each now bounded.
MUST_FINISH_WITHIN_S = 20


class _NoisePort:
    """A floating RS485 bus: a byte roughly every millisecond, never a valid frame."""

    is_open = True
    BYTES_PER_MS = 1

    def __init__(self):
        self._rng = random.Random(529)
        self._since = time.monotonic()

    @property
    def in_waiting(self):
        return max(1, int((time.monotonic() - self._since) * 1000 * self.BYTES_PER_MS))

    def read(self, size):
        self._since = time.monotonic()
        return bytes(self._rng.randrange(256) for _ in range(size))

    def write(self, data):
        return len(data)

    def reset_input_buffer(self):
        self._since = time.monotonic()

    def close(self):
        self.is_open = False


class _InverterPort:
    """An inverter that answers a read of input registers with a valid RTU frame."""

    is_open = True

    def __init__(self):
        self._pending = b""

    @property
    def in_waiting(self):
        return len(self._pending)

    def read(self, size):
        out, self._pending = self._pending[:size], self._pending[size:]
        return out

    def write(self, data):
        device, function, count = data[0], data[1], int.from_bytes(data[4:6], "big")
        body = bytes([device, function, count * 2]) + b"".join(
            (100 + i).to_bytes(2, "big") for i in range(count)
        )
        self._pending = body + FramerRTU.compute_CRC(body).to_bytes(2, "big")
        return len(data)

    def reset_input_buffer(self):
        self._pending = b""

    def close(self):
        self.is_open = False


def _client(port):
    client = _gm.ModbusClient(
        port="/dev/ttyFAKE", baudrate=9600, timeout=TIMEOUT_S,
        parity="N", stopbits=1, bytesize=8,
    )
    client.socket = port
    return client


def _read(client, count=10):
    params = inspect.signature(client.read_input_registers).parameters
    unit = "device_id" if "device_id" in params else "slave"
    return client.read_input_registers(0, count=count, **{unit: 1})


def _run_bounded(fn):
    result = {}

    def target():
        try:
            result["value"] = fn()
        except Exception as exc:  # pylint: disable=broad-except
            result["error"] = exc

    worker = threading.Thread(target=target, daemon=True)
    started = time.monotonic()
    worker.start()
    worker.join(MUST_FINISH_WITHIN_S)
    return not worker.is_alive(), time.monotonic() - started, result


def test_a_read_on_a_noisy_line_ends():
    finished, elapsed, result = _run_bounded(lambda: _read(_client(_NoisePort())))
    assert finished, (
        f"the read was still running after {MUST_FINISH_WITHIN_S} s on a line delivering "
        "only noise - the worker thread would spin for ever (#529)"
    )
    value = result.get("value")
    assert "error" in result or value is None or value.isError(), (
        f"noise was decoded as a reply: {value!r}"
    )


class _DenseNoisePort(_NoisePort):
    """Enough noise to pass SERIAL_REPLY_MAX_BYTES inside one wait.

    pymodbus 3.16 added its own deadline to sync_get_response, so on that version a slow
    trickle of noise times out there before the guard sees it. Home Assistant 2026.12 pins
    3.13.1, which has no deadline. This port trips the guard on either.
    """

    BYTES_PER_MS = 10


def test_noise_is_reported_once_then_at_debug(caplog):
    client = _client(_DenseNoisePort())
    with caplog.at_level("DEBUG", logger=_gm.logger.name):
        for _ in range(2):
            finished, _, _ = _run_bounded(lambda: _read(client))
            assert finished
    warnings = [r for r in caplog.records
                if r.levelname == "WARNING" and "giving up on a reply" in r.getMessage()]
    assert len(warnings) == 1, [r.getMessage() for r in warnings]


def test_a_working_inverter_still_reads():
    finished, _, result = _run_bounded(lambda: _read(_client(_InverterPort()), count=10))
    assert finished
    assert "error" not in result, result.get("error")
    response = result["value"]
    assert not response.isError()
    assert response.registers == [100 + i for i in range(10)]


def test_a_full_125_register_reply_is_within_the_byte_limit():
    # The largest read the integration makes: 5 + 250 bytes, under SERIAL_REPLY_MAX_BYTES.
    finished, _, result = _run_bounded(lambda: _read(_client(_InverterPort()), count=125))
    assert finished
    assert "error" not in result, result.get("error")
    assert len(result["value"].registers) == 125


def test_the_scanner_uses_the_bounded_client():
    import pathlib
    source = (pathlib.Path(_gm.__file__).with_name("diagnostic.py")).read_text(encoding="utf-8")
    assert "from .growatt_modbus import ModbusClient as ModbusSerialClient" in source
