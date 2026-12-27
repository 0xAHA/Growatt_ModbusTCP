#!/usr/bin/env python3
"""
Growatt MIN-10000 Modbus Reader
Home Assistant Integration Module

This module handles communication with Growatt MIN series inverters via RS485 Modbus.
Based on Growatt Modbus RTU Protocol V1.39 documentation.

REQUIREMENTS:
- Python 3.7+
- pymodbus (pip install pymodbus)
- pyserial (pip install pyserial) 

Hardware Setup:
- Connect RS485-to-USB/TCP converter to inverter SYS COM port pins 3&4
- Set converter to 9600 baud, 8N1, no flow control
"""

import os
import time
import logging
import threading
import weakref
from datetime import datetime, timedelta
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Dict, Any, Optional, Tuple, Union
from homeassistant.config_entries import ConfigEntry

# Import register definitions
from .const import STATUS_CODES, combine_registers, REGISTER_MAPS

from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from pymodbus.client import ModbusTcpClient, ModbusSerialClient

try:
    # For RS485-to-USB connection
    import serial
    # Try new import style first (pymodbus 3.x+)
    try:
        from pymodbus.client import ModbusSerialClient as ModbusClient
    except ImportError:
        # Fall back to old import style (pymodbus 2.x)
        from pymodbus.client.sync import ModbusSerialClient as ModbusClient
    SERIAL_AVAILABLE = True
except ImportError:
    SERIAL_AVAILABLE = False

try:
    # For RS485-to-TCP connection (like EW11)
    # Try new import style first (pymodbus 3.x+)
    try:
        from pymodbus.client import ModbusTcpClient
    except ImportError:
        # Fall back to old import style (pymodbus 2.x)
        from pymodbus.client.sync import ModbusTcpClient
    TCP_AVAILABLE = True
except ImportError:
    TCP_AVAILABLE = False

try:
    from pymodbus.exceptions import ConnectionException as _PymodbusConnectionException
except ImportError:  # pragma: no cover - pymodbus always provides this
    _PymodbusConnectionException = None

# Configure logging
logger = logging.getLogger(__name__)

# --- Bounded wait for a serial reply (#529) --------------------------------------------
#
# pymodbus waits for a reply in a loop (sync_get_response) that ends only when a valid
# frame arrives or when a whole timeout passes with nothing received. Its RTU decoder
# never discards bytes it cannot match. So a line that keeps delivering bytes that are not
# a Modbus reply - noise on an RS485 bus left floating when the inverter powers down at
# night - is neither: the loop never ends, the buffer grows, and each decode pass over it
# gets slower. A MIN 3000 TL-XE on a USB adapter held a core at 95-98% for hours, and
# disabling the integration could not stop it because the stuck call runs in a worker
# thread nothing can interrupt.
#
# The bound: a reply wait ends after twice the configured timeout, or once more bytes
# have arrived than any Modbus RTU reply can hold (256, plus a local echo of the request).
# Either way recv returns nothing, which pymodbus already treats as a timeout. A working
# link never comes near either limit.
SERIAL_REPLY_WAIT_FACTOR = 2
SERIAL_REPLY_MAX_BYTES = 512


def _bounded_serial_client_class(base):
    """Return a subclass of the pymodbus serial client with a bounded reply wait."""

    class BoundedSerialClient(base):
        def __init__(self, *args, **kwargs):
            timeout = kwargs.get('timeout') or 3
            self._reply_wait_s = float(timeout) * SERIAL_REPLY_WAIT_FACTOR
            self._reply_deadline: Optional[float] = None
            self._reply_bytes = 0
            self._reply_noise_warned = False
            super().__init__(*args, **kwargs)

        def send(self, request, *args, **kwargs):
            self._reply_deadline = time.monotonic() + self._reply_wait_s
            self._reply_bytes = 0
            return super().send(request, *args, **kwargs)

        def _give_up(self, reason: str) -> bytes:
            self._reply_deadline = None
            try:
                if self.socket is not None:
                    self.socket.reset_input_buffer()
            except Exception:  # pylint: disable=broad-except
                pass
            if not self._reply_noise_warned:
                self._reply_noise_warned = True
                logger.warning(
                    "Serial port %s: giving up on a reply - %s. This is usually noise "
                    "on an idle RS485 bus while the inverter is off; bias resistors on the "
                    "adapter stop it. Further occurrences are logged at debug level.",
                    getattr(self.comm_params, 'host', None) if hasattr(self, 'comm_params')
                    else None,
                    reason,
                )
            else:
                logger.debug("Serial reply abandoned: %s", reason)
            return b""

        def recv(self, size):
            deadline = self._reply_deadline
            if deadline is not None and time.monotonic() > deadline:
                return self._give_up(
                    f"no valid frame within {self._reply_wait_s:.0f} s"
                )
            data = super().recv(size)
            if data and deadline is not None:
                self._reply_bytes += len(data)
                if self._reply_bytes > SERIAL_REPLY_MAX_BYTES:
                    return self._give_up(
                        f"{self._reply_bytes} bytes received, more than any reply holds"
                    )
            return data

    BoundedSerialClient.__name__ = f"Bounded{base.__name__}"
    return BoundedSerialClient


if SERIAL_AVAILABLE:
    ModbusClient = _bounded_serial_client_class(ModbusClient)

# --- Optional-register backoff --------------------------------------------------------
# The optional VPP holding blocks (30100, 30200-30201, 30407-30410) are skipped for a
# while after they fail, so firmware that genuinely does not implement them is not asked
# every poll. #370 made that skip time-limited; these two constants make it also require
# more than one failure, because a single Modbus timeout on a healthy inverter is a
# routine transient event and not evidence about the register.
#
# The window is spelled out rather than derived from _OPTIONAL_RANGE_RETRY_SECONDS
# because tests/test_vpp_holding_retry.py asserts the two numbers are literally the same.
_VPP_HOLDING_RETRY_S = 300
_VPP_HOLDING_FAIL_THRESHOLD = 3

# Why an optional read came back empty. The two cases need opposite treatment when the
# connection is re-established:
#
#   ERROR_KIND_LINK        the transport raised (broken pipe, connection reset, no client
#                          at all). Says nothing about the register, and a fresh socket
#                          makes it worth retrying at once.
#   ERROR_KIND_NO_RESPONSE the request went out on a working socket and came back as an
#                          error response, a short frame or nothing. That is evidence
#                          about the register itself, and re-arming it on every reconnect
#                          costs a full timeout per poll, so it must survive one.
#
# This is the limitation #370 recorded honestly and left open: "a transport error and a
# genuine illegal data address are still conflated here, because read_holding_registers
# returns None for both".
ERROR_KIND_LINK = "link"
ERROR_KIND_NO_RESPONSE = "no-response"

# MIN TL-XH holding 3018 uses a different numeric encoding from the common priority_mode
# sensor (0/1/2). Keep the raw value for the writable select and translate it for the
# existing diagnostic sensor so both entities describe the same inverter state (#400).
TL_XH_PRIORITY_MODE_TO_STANDARD = {0: 0, 2: 1, 3: 2}


def _peer_closed_the_connection(exc: Exception) -> bool:
    """True when the failure was the far end hanging up, not failing to answer.

    These are two different faults and the post-failure quiet window only makes sense for
    one of them:

    - **The peer stopped answering.** A gateway that serialises clients is busy with
      somebody else, and opening another socket queues behind whatever is stalling it.
      Backing off is right, and that is what the window is for.
    - **The peer closed the socket.** There is nothing left to queue behind - pymodbus
      calls `close()` before raising, so the transport is already gone. The only way back
      is a new connection, and refusing to make one just extends the outage.

    Treating the second as the first is a regression from v1.10.0. On a ShineWiFi-X that
    drops its end regularly, the reset-and-retry that used to recover the block was refused
    from the second consecutive failure onward, so a recoverable blip took the entities
    offline instead (#433):

        read_input_registers(0, 7) transport error ... Connection unexpectedly closed
        not reconnecting yet: 2.0s of the post-failure quiet window remain (2 reset(s))
        not reconnecting yet: 4.0s of the post-failure quiet window remain (3 reset(s))
        Failed to read register block (0-6)
        -> entities unavailable

    Typed rather than matched on the message: pymodbus raises `ConnectionException` for a
    closed socket and `ModbusIOException` for a timeout, which is exactly the distinction
    needed. `OSError` covers the socket errors that can surface underneath it.
    """
    if _PymodbusConnectionException is not None and isinstance(
            exc, _PymodbusConnectionException):
        return True
    return isinstance(exc, (ConnectionResetError, BrokenPipeError, ConnectionAbortedError))


# =============================================================================
# Custom Exceptions for better error reporting
# =============================================================================

# Registers whose 0 hands control back to the inverter: VPP control authority and remote
# power control. Writing 0 to either is exempt from the WIT control cooldown (#481).
VPP_RELEASE_REGISTERS = (30100, 30407)

# Raised to Home Assistant when the cooldown refused a control write, so an automation
# sees the failure instead of a service call that returned normally (#481).
RATE_LIMITED_MESSAGE = (
    "{name} was not written: WIT control registers accept one write every 30 seconds, "
    "and this one was written less than 30 seconds ago. Nothing was sent to the "
    "inverter. Try again shortly."
)


def read_back_note(client) -> str:
    """How the last verified write's read-back went, for the caller's success log line.

    write_register_verified reports an unreadable read-back as success, so as not to fail
    a write the inverter acknowledged. The log line used to call that "verified" straight
    after the debug line saying it could not be read back (#515).
    """
    if getattr(client, 'last_write_read_back', 'match') == 'unreadable':
        return "not read back"
    return "verified"


class ModbusWriteError(Exception):
    """Raised for a failed Modbus operation - not only writes.

    `_bus()` serialises reads, writes and whole polls on the same lock and raises this on
    a timeout regardless of which one was waiting, so callers that only distinguish it from
    other exceptions (everything except _bus() itself) keep working unchanged. `operation`
    exists so the message says what actually failed: a lock timeout on a read is not a
    write failure, and telling a user their read timed out via "Failed to write registers"
    sends them looking at the wrong half of the driver (#432, @JHPHendriks - the read/write
    mismatch in a bus-busy message on a plain register read).
    """
    def __init__(self, register: int, values: list, error_message: str, operation: str = "write"):
        self.register = register
        self.values = values
        self.error_message = error_message
        if operation == "write":
            summary = f"Failed to write registers {register}-{register + len(values) - 1}: {error_message}"
        else:
            summary = f"Failed to {operation}: {error_message}"
        super().__init__(summary)


class ModbusConnectionError(ModbusWriteError):
    """Nothing was sent: the connection itself could not be opened (#501).

    A subclass, so every existing `except ModbusWriteError` still catches it, while a caller
    that adds its own advice can tell "the inverter refused" from "the inverter was never
    asked".
    """
    def __init__(self, error_message: str):
        super().__init__(0, [], error_message, operation="connect")


def _format_modbus_error(result) -> str:
    """Format a Modbus error response into a human-readable string.

    Extracts exception codes and provides descriptive messages for common errors.
    """
    EXCEPTION_CODES = {
        1: "Illegal function (function code not supported)",
        2: "Illegal data address (register address not valid)",
        3: "Illegal data value (value rejected by device)",
        4: "Slave device failure (device internal error)",
        5: "Acknowledge (request accepted, processing)",
        6: "Slave device busy (device is busy, retry later)",
        7: "Negative acknowledge",
        8: "Memory parity error",
        10: "Gateway path unavailable",
        11: "Gateway target device failed to respond",
    }

    error_parts = []

    exception_code = None
    if hasattr(result, 'exception_code'):
        exception_code = result.exception_code
    elif hasattr(result, 'function_code') and result.function_code >= 0x80:
        exception_code = getattr(result, 'exception_code', None)

    if exception_code is not None:
        code_desc = EXCEPTION_CODES.get(exception_code, f"Unknown exception code {exception_code}")
        error_parts.append(f"Modbus exception {exception_code}: {code_desc}")

    result_str = str(result)
    if result_str and result_str not in str(error_parts):
        error_parts.append(f"Raw response: {result_str}")

    return " | ".join(error_parts) if error_parts else str(result)


# =============================================================================
# Write verification constants (cloud override detection)
# =============================================================================

# How long to leave a gateway alone after a reset before re-opening a socket.
#
# Enforced by REFUSING to connect during the window, never by sleeping. The hub
# lock is held for a whole poll, so sleeping inside it would block every other
# user of the same gateway -- a second config entry's poll, and any user-initiated
# write -- for the length of the wait. Refusing instead lets the poll fail fast and
# release the bus; the coordinator retries on its next cycle, which is exactly the
# spacing this is trying to achieve.
#
# The first window is deliberately SHORT. Most transport errors are one-offs, and
# making every one of them cost tens of seconds would turn a blip into a missed
# poll. Two seconds is enough to stop a tight reconnect loop, which is all the
# first retry needs to do.
#
# Repeated resets are a different situation, and the reason this escalates. On the
# gateway that prompted this change, a second client is stalled for about 30
# seconds (measured: a 300 ms read took 30,338 ms while another client held a
# connection). A fixed 2 s wait cannot outlast that, so a run of failures would
# keep re-opening sockets into a peer that is still busy — which is exactly the
# behaviour that never recovers. Doubling per consecutive reset takes the wait
# past the stall within a few attempts, and the ceiling keeps it bounded.
#
# The counter is cleared by a successful READ, not a successful connect: during
# the failure this addresses, connects succeed and reads time out, so keying it to
# connects would reset the escalation on every attempt and never escalate at all.
# How many discarded frames a single poll may re-read before giving up on the rest.
#
# One extra request per stale frame, on a socket that is otherwise working. The ceiling is
# a stop on a pathological gateway doubling every request indefinitely, not a rationing of
# a scarce resource - a healthy adapter never reaches this path at all, and the worst real
# one measured needs about 17 (#433).
MAX_STALE_FRAME_RETRIES_PER_POLL = 30

# Above this magnitude, a sign-bit-set 32-bit pair is a not-implemented sentinel rather
# than a value that dipped below zero.
#
# Every unsigned pair we map is a physical quantity at 0.1 scale, so 1,000,000 raw is
# 100 kW, 100 kAh or 100,000 kWh - past anything domestic or light-commercial hardware
# produces, and far past the small negatives an underflow makes. A daily counter going
# one count below zero arrives as 4,294,967,279; an unimplemented register answers with
# something from the 0xFF.. family (#401).
_UNDERFLOW_PLAUSIBLE_MAGNITUDE = 1_000_000

# A 32-bit pair whose HIGH word carries a small integer while its LOW word sits at one end
# of its range is a word-level corruption, not a reading (#446).
#
# An SPH-TL3 owner captured 16 of them over two days on grid import (1021/1022):
#
#     published W        raw        hex        high    low
#        6,553.8       65538   0x00010002       1        2
#       19,661.0      196610   0x00030002       3        2
#       98,301.9      983019   0x000EFFEB      14    65515
#    1,841,481.3    18414813   0x0118FCDD     280    64733
#
# In all 16 the high word held 1-280 where a correct reading has 0, and the low word was
# within 7 counts of 0x0000 or within 803 of 0xFFFF - never in between. The published
# figure is essentially `high x 6553.6 W`, with the true small reading sitting in the low
# word. The rest of the frame decoded cleanly in the same poll, so this is not a corrupt
# frame: RTU checksums the whole frame and a bad one costs every value in it.
#
# Magnitude alone cannot catch this. His smallest sample published 6,553.8 W, which is an
# ordinary reading for a house with an EV charger - only the word shape distinguishes it.
#
# The margin is asymmetric, and has to be: his 16 samples cluster tight at the bottom (low
# within 7 of 0x0000, nine of them) and loose at the top (within 74 of 0xFFFF in six, and
# one outlier at 802). A single margin wide enough for the top outlier - 1000 - left the
# bottom permissive from 8 up to 1000, and a MOD TL3-XH owner hit it: power_to_load read
# high=1 low=167, a genuine 6,570 W load with an EV charger on it, confirmed against an
# independent register (backup_box_load_power) reading 6,506.9 W the same poll. 167 is nine
# times the widest genuine bottom sample seen and comfortably clear of the withheld reading
# below it - narrowing here recovers real load readings without touching the sample that
# set the top margin (#446, @KevlarD-67).
_PAIR_WORD_LOW_END_MARGIN = 16
_PAIR_WORD_HIGH_END_MARGIN = 1000

# ...and the high word has to be SMALL. His 16 samples ran 1 to 280, which is what a value
# landing in the wrong half looks like when the true reading is near zero.
#
# Without this bound the rule would also catch 0x7FFFFFFF - high 32767, low 65535 - which
# tests/test_register_decoding.py pins as decoding normally: the line for the sign-bit guard
# is drawn at the sign bit and not at plausibility (#401). A genuine reading that large is
# absurd but it is not this fault, and narrowing here costs nothing.
_PAIR_HIGH_WORD_MAX_FOR_CORRUPTION = 1024

# The same fault on a SIGNED pair needs a different test (#447).
#
# A signed pair cannot use the rule above: a legitimate small negative carries 0xFFFF in its
# high word, which is the corrupt shape for an unsigned pair. But the real values still sit
# at one end or the other, and the corruption sits in between:
#
#     -0.9 W      high 65535        +1,810 W     high 0
#     -246 W      high 65535       +11,862 W     high 1
#  -11,862 W      high 65534       +30,000 W     high 4
#
#     corrupt:    high 579, 915, 1373, 63726, 65289   <- neither end
#
# A second SPH 10000 TL3 BH-UP owner photographed +9 MW and +6 MW spikes on grid power,
# which decode from high words of 1373 and 915. His own register scan caught two of them
# live, at 1017 and 1019. Grid power is declared signed on his profile, so the unsigned
# guard steps over it - the gap this closes.
#
# 16 counts of headroom at each end is roughly +/-107 kW at 0.1 W, far beyond any inverter
# this integration supports, so no real reading can reach the middle.
_SIGNED_PAIR_HIGH_WORD_BAND = 16

# ...but on an UNSIGNED pair a genuine reading near a multiple of 65536 raw counts has the
# same shape, and a steady one would be withheld for ever. So the same high word repeating
# this many polls in a row for one register is believed and published. The same high word,
# not just any suspect shape: garbage varies from poll to poll and a steady load does not,
# and counting any shape published multi-megawatt readings (#446).
#
# Signed pairs have no such escape - the middle band they withhold starts ~107 kW from
# zero, where no genuine reading can be.
#
# Warnings for either guard are emitted once per register per session; repeats are debug
# lines, so counting WARNING lines in a log undercounts events (@KevlarD-67, #446).
_PAIR_SHAPE_REPEATS_BEFORE_BELIEVED = 3

RECONNECT_QUIET_BASE_SECONDS = 2.0
RECONNECT_QUIET_MAX_SECONDS = 32.0

WRITE_VERIFY_DELAY = 0.5           # seconds — delay before read-back after write
WRITE_VERIFY_MAX_RETRIES = 3       # read-back checks after the single write (#402)
WRITE_VERIFY_MAX_DELAY = 2.0       # seconds - ceiling for the backoff between checks

# Minimum battery power before the WIT scale detection will draw a conclusion (#406).
# Below this the current registers disagree and the comparison is meaningless.
_BATTERY_SCALE_MIN_POWER_W = 500.0

# Below this a battery-current candidate is treated as NOT REPORTING rather than as a
# reading that contradicts the others (#430). Some models map several current addresses and
# implement only one; the rest sit at zero permanently, and counting that as dissent blocked
# scale detection for the life of the connection.
_BATTERY_CURRENT_SILENT_A = 0.2
WRITE_VERIFY_RETRY_DELAY = 1.5     # seconds — delay between retry attempts


@dataclass
class GrowattData:
    """Container for Growatt inverter data"""

    # Fields whose register could not be read this poll (#384).
    #
    # A block read that fails leaves its addresses absent from the register cache, and the
    # decode below turned that into 0.0 - so a single dropped frame published "the sun went
    # out" for one poll, with no error anywhere because from Home Assistant's side the poll
    # succeeded. A reporter's graph showed PV voltage, current and power all dropping to zero
    # together and recovering on the next poll, which is what a shared block failing looks
    # like.
    #
    # Recorded as names rather than by setting the fields to None, because several are summed
    # (pv_total_power = pv1 + pv2 + pv3 + pv4) and None would raise. The value keeps its
    # previous or default number and the sensor consults this set to decide whether to report
    # it at all - so the entity goes unknown for that poll and leaves a gap in history, rather
    # than recording a zero that reads as a real measurement.
    unread_fields: set = field(default_factory=set)

    # True when this profile's directional meter registers are the only usable source of
    # grid direction, so the energy-balance estimate must not stand in for them. Carried on
    # the data rather than read from the map in sensor.py, which never sees the profile.
    # Set from the register map on every poll; see _signed_grid_power() in sensor.py.
    grid_flow_from_meter_only: bool = False

    # Whether the grid-side measurement source is being received, from MeterLink (V1.39
    # holding 180: 0 = Missed, 1 = Received). None means we never established it - the
    # register is not mapped on this profile, or it did not answer this poll. Only read on
    # profiles that declare `grid_flow_from_meter_only`, which are the only ones that act
    # on it. See _signed_grid_power() in sensor.py.
    meter_link: int | None = None

    # Solar Input
    pv1_voltage: float = 0.0          # V
    pv1_current: float = 0.0          # A
    pv1_power: float = 0.0            # W
    pv1_energy_today: float = 0.0     # kWh (WIT per-MPPT energy tracking - Issue #146)
    pv1_energy_total: float = 0.0     # kWh (MIN per-MPPT lifetime total - Issue #265)
    pv2_voltage: float = 0.0          # V
    pv2_current: float = 0.0          # A
    pv2_power: float = 0.0            # W
    pv2_energy_today: float = 0.0     # kWh (WIT per-MPPT energy tracking - Issue #146)
    pv2_energy_total: float = 0.0     # kWh (MIN per-MPPT lifetime total - Issue #265)
    pv3_voltage: float = 0.0          # V
    pv3_current: float = 0.0          # A
    pv3_power: float = 0.0            # W
    pv3_energy_today: float = 0.0     # kWh (3-string models like SPH TL3 10000 - Issue #211)
    pv3_energy_total: float = 0.0     # kWh (MIN 7-10kW per-MPPT lifetime total - Issue #265)
    pv4_voltage: float = 0.0          # V (WIT 29.9-50K-XHU 4th MPPT - Issue #338)
    pv4_current: float = 0.0          # A
    pv4_power: float = 0.0            # W
    pv4_energy_today: float = 0.0     # kWh
    pv4_energy_total: float = 0.0     # kWh
    pv_total_power: float = 0.0       # W
    pv_energy_total: float = 0.0      # kWh (WIT total PV lifetime energy - Issue #146)
    
    # AC Output (generic - usually Phase R for 3-phase)
    ac_voltage: float = 0.0           # V
    ac_current: float = 0.0           # A
    ac_power: float = 0.0             # W
    ac_frequency: float = 0.0         # Hz

    # Three-Phase AC Output (individual phases)
    ac_voltage_r: float = 0.0         # V (Phase R/L1)
    ac_current_r: float = 0.0         # A (Phase R/L1)
    ac_power_r: float = 0.0           # W (Phase R/L1)
    ac_voltage_s: float = 0.0         # V (Phase S/L2)
    ac_current_s: float = 0.0         # A (Phase S/L2)
    ac_power_s: float = 0.0           # W (Phase S/L2)
    ac_voltage_t: float = 0.0         # V (Phase T/L3)
    ac_current_t: float = 0.0         # A (Phase T/L3)
    ac_power_t: float = 0.0           # W (Phase T/L3)

    # Line-to-Line Voltages (3-phase only)
    ac_voltage_rs: float = 0.0        # V
    ac_voltage_st: float = 0.0        # V
    ac_voltage_tr: float = 0.0        # V
    
    # Power Flow (storage/hybrid models)
    power_to_user: float = 0.0        # W
    power_to_grid: float = 0.0        # W (export)
    power_to_load: float = 0.0        # W
    # SPH-HU US split-phase CT / local-load legs (#418). R maps to L1, S maps to L2.
    ct_grid_import_l1: float = 0.0    # W
    ct_grid_import_l2: float = 0.0    # W
    ct_grid_export_l1: float = 0.0    # W
    ct_grid_export_l2: float = 0.0    # W
    inverter_to_load_l1: float = 0.0  # W
    inverter_to_load_l2: float = 0.0  # W
    system_output_power: float = 0.0  # W (total system output per inverter)
    
    # Energy & Status
    energy_today: float = 0.0         # kWh
    energy_total: float = 0.0         # kWh
    energy_to_user_today: float = 0.0 # kWh
    energy_to_user_total: float = 0.0 # kWh
    energy_to_grid_today: float = 0.0 # kWh
    energy_to_grid_total: float = 0.0 # kWh
    load_energy_today: float = 0.0    # kWh
    load_energy_total: float = 0.0    # kWh

    # SPF Off-Grid AC Input (from grid/generator)
    grid_voltage: float = 0.0         # V (AC input voltage)
    grid_frequency: float = 0.0       # Hz (AC input frequency)
    ac_input_power: float = 0.0       # W (AC input power)
    ac_apparent_power: float = 0.0    # VA (AC apparent power)
    extra_inverter_power: float = 0.0  # W (SPA CT2: external inverter's AC output, 2102/2103)
    load_percentage: float = 0.0      # % (Load percentage)

    # SPF Generator Sensors
    generator_power: float = 0.0      # W
    generator_voltage: float = 0.0    # V
    generator_discharge_today: float = 0.0  # kWh
    generator_discharge_total: float = 0.0  # kWh

    # SPF/WIT AC Charge/Discharge Energy (from grid/generator)
    ac_charge_energy_today: float = 0.0     # kWh
    ac_charge_energy_total: float = 0.0     # kWh (WIT/SPF)
    ac_discharge_energy_today: float = 0.0  # kWh
    ac_discharge_energy_total: float = 0.0  # kWh

    # SPF Operational Discharge Energy
    op_discharge_energy_today: float = 0.0  # kWh
    op_discharge_energy_total: float = 0.0  # kWh

    # WIT Extra/Parallel Inverter Sensors (multi-inverter systems)
    extra_power_to_grid: float = 0.0  # W
    extra_energy_today: float = 0.0   # kWh
    extra_energy_total: float = 0.0   # kWh

    # Backup Box (Growatt SYN backup box, RS485 via TL-X/TL-XH inverter, input regs 3281-3342)
    box_connect_flag: int = 0          # 0=Abnormal/absent, 1=Normal/connected (reg 3320)
    box_bypass_status: int = 0         # 0=Off, 1=On (reg 3281)
    box_work_mode: int = 0             # 0=Offgrid, 1=Ongrid, 2=Generator (reg 3282)
    box_error_code: int = 0            # Error code 700-800 range (reg 3284)
    box_warning_code: int = 0          # Warning code 700-800 range (reg 3285)
    box_temperature: float = 0.0       # °C, scale 1, signed Int8 (reg 3286)
    box_grid_voltage: float = 0.0      # V, scale 0.1 (reg 3287)
    box_grid_power: float = 0.0        # W, scale 0.1, signed Int32 (regs 3289-3290)
    box_load_power: float = 0.0        # W, scale 0.1, Uint32 (regs 3297-3298)
    box_relay_status: int = 0          # 0=Not supported/comm error, 1=Open, 2=Close (reg 3342)

    # EPS / UPS output (SPH-TL3, storage input regs 1067-1079, V1.39 "UPS information")
    eps_active: int = 0                # 1 = hybrid status 7/8 (off-grid, EPS supplying)
    eps_frequency: float = 0.0         # Hz (reg 1067)
    eps_voltage_r: float = 0.0         # V (reg 1068)
    eps_voltage_s: float = 0.0         # V (reg 1072)
    eps_voltage_t: float = 0.0         # V (reg 1076)
    eps_current_r: float = 0.0         # A (reg 1069)
    eps_current_s: float = 0.0         # A (reg 1073)
    eps_current_t: float = 0.0         # A (reg 1077)
    eps_power_r: float = 0.0           # VA (regs 1070-1071)
    eps_power_s: float = 0.0           # VA (regs 1074-1075)
    eps_power_t: float = 0.0           # VA (regs 1078-1079)
    eps_power: float = 0.0             # VA, sum of the three phases

    # Temperatures
    inverter_temp: float = 0.0        # °C
    ipm_temp: float = 0.0             # °C
    boost_temp: float = 0.0           # °C
    dcdc_temp: float = 0.0            # °C (SPF off-grid)
    dcdc_temp_b: float = 0.0          # °C (MOD/MID input 3177, BDC TempB, #517)
    buck1_temp: float = 0.0           # °C (SPF off-grid MPPT1)
    buck2_temp: float = 0.0           # °C (SPF off-grid MPPT2)

    # Fan Speeds (SPF off-grid)
    mppt_fan_speed: float = 0.0       # %
    inverter_fan_speed: float = 0.0   # %

    # Battery (storage/hybrid models)
    battery_voltage: float = 0.0      # V
    battery_current: float = 0.0      # A (signed: +discharge, -charge)
    battery_soc: float = 0.0          # %
    battery_temp: float = 0.0         # °C
    # battery_soh and battery_voltage_bms are NOT in the dataclass — they are added
    # dynamically via setattr() only when the register is present in the active profile.
    # This makes hasattr(data, 'battery_soh') a reliable profile gate.
    # NOTE: all other fields above have float defaults, so hasattr() on them is always True.
    # Sensor conditions that use hasattr() on dataclass fields are effectively dead code;
    # the sensor group system (device_profiles.py) is the actual profile gate.
    # Phase 4 plan: change profile-specific fields to Optional[float] = None and update
    # conditions to `is not None` to restore meaningful hasattr-style gating.
    charge_power: float = 0.0         # W
    discharge_power: float = 0.0      # W
    charge_energy_today: float = 0.0  # kWh
    discharge_energy_today: float = 0.0  # kWh
    charge_energy_total: float = 0.0  # kWh
    discharge_energy_total: float = 0.0  # kWh
        
    # Diagnostics
    status: int = 0                   # Inverter status
    equipment_status: int = 0         # VPP hybrid equipment status (reg 31000); see equipment_status_valid
    equipment_status_valid: bool = False  # True when reg 31000 was read from the active profile
    derating_mode: int = 0
    real_output_power_percent: float = 0.0  # % of rated output (WIT input 101, #522)
    fault_code: int = 0
    warning_code: int = 0
    # Storage-range system fault words, input 1001-1008 (SPH-TL3, #518). Raw bit fields.
    storage_fault_word_0: int = 0
    storage_fault_word_1: int = 0
    storage_fault_word_2: int = 0
    storage_fault_word_3: int = 0
    storage_fault_word_4: int = 0
    storage_fault_word_5: int = 0
    storage_fault_word_6: int = 0
    storage_fault_word_7: int = 0
    # Input 200-205, NOT 3087-3091 — that block returns serial-number text (#404).
    pv_iso: float = 0.0          # kΩ — PV insulation resistance (input 200)
    dci_r: float = 0.0           # mA — DC injection R-phase (input 201)
    dci_s: float = 0.0           # mA — DC injection S-phase (input 202, 3-phase only)
    dci_t: float = 0.0           # mA — DC injection T-phase (input 203, 3-phase only)
    gfci: float = 0.0            # mA — residual/leakage current (input 205)
    # Safety/compliance diagnostic registers 235-238 (read-only, Issue #282)
    ntognd_detect: int = 0           # reg 235 — NToGND grounding protection detection
    nonstd_vac_enable: int = 0       # reg 236 — non-standard VAC enable
    enable_spec_set: int = 0         # reg 237 — appointed spec / grid-code setting
    fast_mppt_enable: int = 0        # reg 238 — fast MPPT algorithm enable
    # WIT GEN port configuration (holding 781/898, undocumented, read-only, #503). None until
    # read: 0 means "Off" / "Generator", so a default of 0 would look like a real setting.
    ac_couple_enable: int | None = None
    gen_port_device_type: int | None = None

    # Control registers (writable holding registers)
    spf_blu_lbu_mode: int = 0         # SPF holding 116: 0=BLU (battery first), 1=LBU (load first)
    export_limit_mode: int = 0        # 0=Disabled, 1=RS485, 2=RS232, 3=CT
    export_limit_power: int = 0       # 0-1000 (0-100.0%)
    export_limit_failed_power_rate: int = 0       # 0-1000 raw (×0.1 = 0-100%); fallback output power cap when export limit fails
    active_power_rate: int = 100      # 0-100 (max output power %)
    export_limit_w: int = 0           # WIT holding reg 203: export limit in watts (0=zero export)

    # SPH/SPM Battery Control registers (1000+ range)
    priority_mode: int = 0            # 0=Load First, 1=Battery First, 2=Grid First
    load_first_battery_minimum_soc: int = 10  # 10-100 (min SOC % in Load First mode, register 608)
    discharge_power_rate: int = 0     # 0-100 (battery discharge power %)
    discharge_stopped_soc: int = 0    # 0-100 (stop discharge at SOC %)
    charge_power_rate: int = 0        # 0-100 (battery charge power %)
    charge_stopped_soc: int = 0       # 0-100 (stop charge at SOC %)
    ac_charge_enable: int = 0         # 0=Disabled, 1=Enabled

    # WIT VPP Remote Control (30000+ range)
    control_authority: int = 0        # 0=Disabled, 1=Enabled (VPP master enable)
    remote_power_control_enable: int = 0  # 0=Disabled, 1=Enabled (timed override enable)
    remote_power_control_charging_time: int = 0  # 0-1440 minutes (duration)
    remote_charge_and_discharge_power: int = 0   # -100 to +100% (negative=discharge, positive=charge)
    vpp_ac_charge_enable: int = 0                # 0=off, 1=PV priority, 2=AC priority
    vpp_export_limit_enable: int = 0          # 0=Disabled, 1=Enabled
    vpp_export_limit_power_rate: int = 0      # -100 to +100% (positive=export, 0=zero export)
    vpp_export_limit_available: bool = False  # True if inverter actually responded to registers 30200-30201
    static_active_power_limit: int = 0        # 0-100 % of rated power (VPP 30154, not stored)
    vpp_static_power_limit_available: bool = False  # True if inverter actually responded to register 30154
    vpp_control_authority_available: bool = False  # True if inverter actually responded to register 30100
    vpp_remote_power_available: bool = False  # True if inverter actually responded to registers 30407-30410

    # MOD TL3-XH TOU periods (FC04 holding registers 3038-3045, raw packed values)
    # Start reg: bit15=enable, bit13-14=priority(0=Load,1=Batt,2=Grid), bit8-12=hour, bit0-7=min
    # End reg: bit8-12=hour, bit0-7=min (hex-packed, same as SPH time periods)
    mod_tou_1_start: int = 0
    mod_tou_1_end:   int = 0
    mod_tou_2_start: int = 0
    mod_tou_2_end:   int = 0
    mod_tou_3_start: int = 0
    mod_tou_3_end:   int = 0
    mod_tou_4_start: int = 0
    mod_tou_4_end:   int = 0
    # MOD GEN4 TOU slots 5-9 (registers 3050-3059; gap at 3046-3049 is EMS/grid-charge controls)
    mod_tou_5_start: int = 0
    mod_tou_5_end:   int = 0
    mod_tou_6_start: int = 0
    mod_tou_6_end:   int = 0
    mod_tou_7_start: int = 0
    mod_tou_7_end:   int = 0
    mod_tou_8_start: int = 0
    mod_tou_8_end:   int = 0
    mod_tou_9_start: int = 0
    mod_tou_9_end:   int = 0
    # MOD GEN4 prerequisite gate for TOU persistence (register 3049)
    allow_grid_charge: int = 0
    # MOD GEN4 power rate limits per priority mode
    grid_first_discharge_power_rate: int = 0  # 0-100% discharge rate when Grid First (register 3036)
    batt_first_charge_power_rate: int = 0      # 0-100% charge rate when Battery First (register 3047)
    tl_xh_priority_mode: int = 3               # MIN TL-XH priority mode: 0=Load First, 2=Battery First, 3=Grid First (register 3018)
    off_grid_discharge_stopped_soc: int = 0    # SOC % to stop discharging off-grid (register 3037)
    batt_first_charge_stopped_soc: int = 0     # SOC % to stop charging in Battery First mode (register 3048)
    grid_first_discharge_stopped_soc: int = 0  # SOC % to stop discharging in Grid First mode (register 3067)
    vpp_offgrid_discharge_soc: int = 10        # SOC % to stop discharging off-grid (register 30475)
    vpp_ongrid_discharge_soc: int = 10         # SOC % to stop discharging on-grid (register 30405)
    vpp_charge_stop_soc: int = 100             # SOC % to stop charging (register 30404)

    # Battery working status (VPP input 31001, #460): 0 standby, 1 disconnected, 2 charging,
    # 3 discharging, 4 fault, 5 upgrade
    battery_working_status: int = 0

    # Battery pack description (VPP input 31225-31228, #460)
    battery_cluster_sum: float = 0.0            # Number of battery clusters
    battery_module_number: float = 0.0          # Modules per cluster
    battery_module_rated_voltage: float = 0.0   # V, per module
    battery_module_rated_capacity: float = 0.0  # Ah, per module
    # Maximum allowable battery charge / discharge power (VPP input 31210-31213, #507).
    # A live limit, not a rating: it moves with the battery's state.
    battery_max_charge_power: float = 0.0       # W
    battery_max_discharge_power: float = 0.0    # W
    # BMS cell temperatures, MOD TL3-XH/HU input 3191-3192 (#517)
    bms_cell_temp_avg: float = 0.0              # °C
    bms_cell_temp_max: float = 0.0              # °C
    bms_cell_temp_min: float = 0.0              # °C (input 3193, MOD only)

    # MOD TL3-XH peak shaving / demand management (holding 3307-3312, #372).
    # Undocumented in any public protocol; mapped from portal round-trips. See mod.py.
    # None rather than 0.0 so an unset limit publishes nothing instead of a plausible
    # number. These sit at a ceiling (30000 / 65535) when peak shaving was never
    # configured, and the read succeeds, so 0.0 would be indistinguishable from a real
    # reading of zero. See PEAK_SHAVING_UNSET_RAW (#380).
    demand_import_limit: Optional[float] = None   # kW  (3307, x0.1)
    demand_export_limit: Optional[float] = None   # kW  (3308, x0.1)
    peak_shaving_reserve_soc: int = 0             # %   (3310) — unset not detectable
    ac_charge_max_power: Optional[float] = None   # kW  (3311, x0.1)
    grid_charge_stopped_soc: int = 0       # %   (3312) — grid-charge cap, distinct from 3048

    # Mirror of the last commanded VPP power setpoint (holding 30474, #373). Write-ignored.
    vpp_last_setpoint: int = 0             # % (-100..+100)

    # Dry Contact (SPH/MIN TL-X/TL-XH — V1.39 registers 3016/3017/3019/3119)
    dry_contact_state: int = 0       # input reg 3119: current relay state (0=Off, 1=On)
    dry_contact_enable: int = 0      # holding reg 3016: function enable (0=Disabled, 1=Enabled)
    dry_contact_on_rate: int = 0     # holding reg 3017: close relay power threshold (raw ×0.1%)
    dry_contact_off_rate: int = 0    # holding reg 3019: open relay power threshold (raw ×0.1%)

    time_period_1_enable: int = 0     # 0=Disabled, 1=Enabled
    time_period_1_start: int = 0      # hex-packed (hours*256+minutes, e.g. 06:00 = 0x0600 = 1536)
    time_period_1_end: int = 0        # hex-packed
    time_period_2_enable: int = 0     # 0=Disabled, 1=Enabled
    time_period_2_start: int = 0      # hex-packed
    time_period_2_end: int = 0        # hex-packed
    time_period_3_enable: int = 0     # 0=Disabled, 1=Enabled
    time_period_3_start: int = 0      # hex-packed
    time_period_3_end: int = 0        # hex-packed
    # SPH GEN3 Battery First extended slots 4-6 (registers 1017-1025)
    batt_first_time_period_4_start: int = 0
    batt_first_time_period_4_end:   int = 0
    batt_first_time_period_4_enable: int = 0
    batt_first_time_period_5_start: int = 0
    batt_first_time_period_5_end:   int = 0
    batt_first_time_period_5_enable: int = 0
    batt_first_time_period_6_start: int = 0
    batt_first_time_period_6_end:   int = 0
    batt_first_time_period_6_enable: int = 0
    # SPH GEN3 Grid First extended slots 4-6 (registers 1026-1034)
    grid_first_time_period_4_start: int = 0
    grid_first_time_period_4_end:   int = 0
    grid_first_time_period_4_enable: int = 0
    grid_first_time_period_5_start: int = 0
    grid_first_time_period_5_end:   int = 0
    grid_first_time_period_5_enable: int = 0
    grid_first_time_period_6_start: int = 0
    grid_first_time_period_6_end:   int = 0
    grid_first_time_period_6_enable: int = 0
    # SPH GEN3 Grid First extended slots 7-9 (registers 1080-1088)
    grid_first_time_period_7_start: int = 0
    grid_first_time_period_7_end:   int = 0
    grid_first_time_period_7_enable: int = 0
    grid_first_time_period_8_start: int = 0
    grid_first_time_period_8_end:   int = 0
    grid_first_time_period_8_enable: int = 0
    grid_first_time_period_9_start: int = 0
    grid_first_time_period_9_end:   int = 0
    grid_first_time_period_9_enable: int = 0

    # SPF Off-Grid Control registers
    output_config: int = 0            # 0=SBU, 1=SOL, 2=UTI, 3=SUB
    charge_config: int = 0            # 0=CSO, 1=SNU, 2=OSO
    ac_input_mode: int = 0            # 0=APL, 1=UPS, 2=GEN
    battery_type: int = 0             # 0=AGM, 1=FLD, 2=USE, 3=Lithium, 4=USE2
    max_charge_current: int = 0       # A, total solar + utility (holding 34, LCD Program 02)
    bulk_charge_voltage: int = 0      # raw, x0.1 V (holding 35, LCD Program 19)
    float_charge_voltage: int = 0     # raw, x0.1 V (holding 36, LCD Program 20)
    ac_charge_current: int = 0        # 0-800 (0-80A with scale 0.1)
    gen_charge_current: int = 0       # 0-800 (0-80A with scale 0.1)
    bat_low_to_uti: int = 0           # Battery-dependent: Non-Lithium 200-640 (20-64V), Lithium 5-100 (0.5-10%)
    ac_to_bat_volt: int = 0           # Battery-dependent: Non-Lithium 200-640 (20-64V), Lithium 5-100 (0.5-10%)
    bat_low_cutoff: int = 0           # Battery-dependent, same encoding (holding 82, wBatLowCutOff)

    # Device Info
    firmware_version: str = ""
    serial_number: str = ""


class _SerialPortBus:
    """The bus for one physical serial port, shared by every client on it (#501).

    Several inverters on one RS485 adapter is an ordinary setup: one config entry per slave
    ID, all naming the same device. Each entry used to get its own lock, so nothing stopped
    entry 2 opening the port while entry 1 had it, and a serial port is exclusive - the
    open failed with "Could not exclusively lock port". Polling hid it by retrying three
    times; a service call does not retry, so it failed outright.

    Sharing the lock makes the entries queue instead. That alone is not enough, because
    pymodbus opens the port on any request and only the poll path ever closed it: a write
    or a service read left the port open after it released the lock, and the next entry
    to take the lock still could not open it. So when more than one client is on the port,
    the outermost holder closes the port on its way out. A single-entry setup keeps the
    old behaviour exactly.

    This is not the serial hub reverted in v1.7.5. Nothing here opens the port; each
    client still owns its own connection and only one of them has it open at a time.
    """

    def __init__(self) -> None:
        self.lock = threading.RLock()
        # Nesting depth of the current holder. Only touched with the lock held, so the
        # holder's thread is the only one that can change it.
        self.depth = 0
        # Weak, so the short-lived clients the config flow builds do not make a
        # single-entry port look shared for ever.
        self.clients: "weakref.WeakSet" = weakref.WeakSet()

    @property
    def shared(self) -> bool:
        return len(self.clients) > 1


_SERIAL_PORT_BUSES: Dict[str, _SerialPortBus] = {}
_SERIAL_PORT_BUSES_GUARD = threading.Lock()


def _serial_port_key(device: str) -> str:
    """One key per physical port, whatever name the entry uses for it.

    /dev/serial/by-id/... and /dev/serial/by-path/... are symlinks to /dev/ttyUSBn, and
    two entries naming the same adapter differently is a known way to collide (#384).
    """
    try:
        return os.path.realpath(device)
    except (OSError, ValueError, TypeError):
        return str(device)


def _serial_port_bus(device: str) -> _SerialPortBus:
    key = _serial_port_key(device)
    with _SERIAL_PORT_BUSES_GUARD:
        bus = _SERIAL_PORT_BUSES.get(key)
        if bus is None:
            bus = _SERIAL_PORT_BUSES[key] = _SerialPortBus()
        return bus


def _describe_socket(client) -> str:
    """The OS-level identity of a pymodbus client's socket, for #426.

    Counting sockets says something leaked; the local port says WHICH one, and it is the
    field that maps a log line onto a row of `ss -tn` output. The hub's own bookkeeping was
    shown correct by the b2 tracing - one hub, one client, released and closed cleanly -
    while the OS still held two connections per client and freed one on close. That gap is
    below the hub, so this looks at what pymodbus actually holds.
    """
    socket_obj = getattr(client, "socket", None)
    if socket_obj is None:
        return "socket=None"
    try:
        local = socket_obj.getsockname()
        peer = socket_obj.getpeername()
        return f"socket=fd{socket_obj.fileno()} {local[0]}:{local[1]}->{peer[0]}:{peer[1]}"
    except Exception:
        # A closed or half-open socket raises rather than answering, which is itself the
        # useful signal here.
        try:
            return f"socket=fd{socket_obj.fileno()} (no address - closed or half-open)"
        except Exception:
            return "socket=<unusable>"


class SharedModbusConnection:
    """One Modbus client shared across every GrowattModbus instance on the same transport.

    For TCP that means the same host:port; for serial, the same device path.

    Serializes all Modbus transactions with a threading.Lock (because _fetch_data runs in
    executor threads, not on the asyncio event loop).  Reference-counted so the connection
    stays open as long as at least one coordinator needs it.

    **Serial was excluded from this until v1.7.0**, which was backwards. The hub's stated
    purpose is preventing RS485 cross-talk, and an RS485 bus is exactly where two
    uncoordinated masters collide: each config entry opened its own ModbusSerialClient on
    the same adapter and paced itself with a per-instance `min_read_interval`, which says
    nothing about what the other entry is doing. Two inverters on one USB-RS485 adapter —
    the normal way to wire a parallel SPF stack — interleaved their frames on one physical
    bus with nothing serializing them.
    """

    def __init__(
        self,
        host: str = "",
        port: int = 502,
        timeout: int = 10,
        device: str = "",
        baudrate: int = 9600,
        parity: str = "N",
        stopbits: int = 1,
        bytesize: int = 8,
    ) -> None:
        self.host = host
        self.port = port
        self.device = device
        self.baudrate = baudrate
        self.parity = parity
        self.stopbits = stopbits
        self.bytesize = bytesize
        self._timeout = timeout
        self._client: Optional[Union['ModbusTcpClient', 'ModbusSerialClient']] = None
        # Reentrant so a caller can hold the bus across a sequence of writes while the
        # individual write methods still take it themselves (#331). A plain Lock would
        # deadlock the moment write_batch() wrapped anything. Reentrancy is per-thread,
        # which is why the batched sequence has to run in ONE executor job — see
        # GrowattModbus.write_batch().
        self._lock = threading.RLock()
        self._refcount = 0
        self._connected = False
        # Incremented every time a *new* socket is established. Consumers use it to drop
        # state derived from the previous session — see
        # GrowattModbus._sync_optional_blacklists_with_connection().
        self.connection_generation = 0
        # Why the most recent read on this hub failed: ERROR_KIND_LINK /
        # ERROR_KIND_NO_RESPONSE, or None after a successful read.
        self.last_error_kind: Optional[str] = None
        # Per-poll budget for transport-error recoveries (Issue #364). A block-level
        # reset+retry (see read_input_registers/read_holding_registers) is cheap for the
        # one-off silent connection loss it's meant to catch, but on a gateway that is
        # genuinely down every block would trip it, turning one poll into a chain of full
        # TCP reconnects. begin_poll() resets the budget once per poll cycle.
        self._recoveries_this_poll = 0
        self._max_recoveries_per_poll = 2

        # Separate, much larger budget for re-reading a discarded frame (#433). Set here as
        # well as in begin_poll() because reads happen outside a poll: the setup connection
        # test and the device-identification reads both run before begin_poll() is ever
        # called, and an attribute that only exists once a poll has started would fail there.
        self._stale_frame_retries_this_poll = 0

        # Set by release_ref(). A hub that has been released must never build a new
        # client: an in-flight poll survives unload (it runs in an executor thread that
        # nothing cancels), and without this flag its next reset() would call
        # ensure_connected(), find _client None, and open a socket owned by a hub that
        # is already out of the registry. That orphan then races the socket the NEW hub
        # opens on reload -- two clients against a gateway that serialises the second one
        # for ~30 s, which is longer than the read timeout. The timeouts read as
        # transport errors, whose handler resets and reconnects, and the cascade never
        # ends. Measured on a WIT gateway, 2026-09-06.
        self._released = False
        # When the last reset() happened, and how many resets have run without a
        # successful read in between, so a reconnect can leave the peer a moment of
        # quiet instead of immediately re-opening a socket it is still busy stalling.
        self._reset_at = 0.0
        self._consecutive_resets = 0

        # Lifetime tallies of frames this gateway answered correctly vs. answered with
        # something that was not a reply to the question asked. Read by the coordinator to
        # decide whether to raise a repair issue — a gateway can sit at a double-digit
        # failure rate indefinitely and the only visible sign is log lines nobody reads.
        self.good_reads = 0
        self.malformed_reads = 0

    @property
    def is_serial(self) -> bool:
        return bool(self.device)

    @property
    def connection_id(self) -> str:
        """Identifier used in log lines — the device path, or host:port."""
        return self.device if self.is_serial else f"{self.host}:{self.port}"

    # ------------------------------------------------------------------
    # Reference counting
    # ------------------------------------------------------------------

    def acquire_ref(self) -> None:
        self._refcount += 1
        # Lifecycle tracing for #426. A reload should reuse one hub or build exactly one
        # replacement; a reporter measured a socket added per reload that was never
        # reaped. Identity is the thing to follow - counting sockets says something
        # leaked, saying WHICH hub opened them says what failed to close.
        logger.debug(
            "[SharedConn %s] hub=0x%x acquire_ref -> refcount %d",
            self.connection_id, id(self), self._refcount,
        )

    def begin_poll(self) -> None:
        """Reset the per-poll recovery budgets. Call once per poll, before any reads."""
        self._recoveries_this_poll = 0
        self._stale_frame_retries_this_poll = 0

    def end_poll(self) -> None:
        """Give an exclusive serial port back between polls.

        A TCP socket is cheap to hold and reconnecting costs a round trip, so TCP keeps its
        connection open across polls. A serial port is different: it is **exclusive**, and
        holding it denies it to every other process on the machine — including a second
        config entry that names the same adapter by a different path.

        Before v1.7.0 the port was opened and closed per poll, so two such entries alternated
        and mostly worked, with occasional collisions. Holding it open turned that into a
        permanent lockout for whichever entry lost the race, with pyserial reporting
        "Could not exclusively lock port" on every poll thereafter (#384).

        Reopening a serial port costs about 2 ms, which is nothing next to a poll that reads
        98 registers. The lock still serializes entries that do share a hub.
        """
        if self._released:
            # The hub was released while this poll was running (a reload, or Home
            # Assistant shutting down). The poll owns the socket until it ends, so this
            # is the first safe moment to close it -- and closing it here is what stops
            # an orphaned connection outliving its hub.
            with self._lock:
                self.disconnect()
                self._client = None
            return

        if not self.is_serial:
            return
        with self._lock:
            self.disconnect()
            self._client = None

    def _note_transaction_succeeded(self) -> None:
        """The gateway answered a question correctly, so start the escalation over.

        Any completed transaction counts, read or write: what the counter tracks is
        "how many times in a row has this connection failed with nothing working in
        between". Counting only reads made a poll of writes look like an unbroken run
        of failures and blocked the next write's legitimate #364 retry.
        """
        self._consecutive_resets = 0

    def _quiet_period(self) -> float:
        """Seconds to leave the peer alone before reconnecting, after N resets.

        ZERO for the first reset, deliberately. That one is the reset-and-retry-once
        recovery from #364, which exists for a silently-dropped socket that pymodbus
        has not noticed: it is cheap, it usually works, and delaying it would turn a
        recoverable blip into a lost poll. The window starts at the SECOND consecutive
        reset, where a one-off has already been ruled out.
        """
        if self._consecutive_resets <= 1:
            return 0.0
        exponent = max(0, self._consecutive_resets - 2)
        return min(RECONNECT_QUIET_BASE_SECONDS * (2 ** exponent),
                   RECONNECT_QUIET_MAX_SECONDS)

    def connect_refusal_reason(self) -> str:
        """Why the last ensure_connected() said no — for a caller's error message.

        A write refused during the quiet window is not the same failure as a gateway
        that cannot be reached, and telling them apart is the difference between
        "try again shortly" and "go and look at the wiring".
        """
        remaining = self._quiet_remaining()
        if remaining > 0:
            return (f"Gateway is in a post-failure quiet period after "
                    f"{self._consecutive_resets} reset(s); retry in "
                    f"{remaining:.0f}s")
        if self._released:
            return "This shared connection has been released"
        return "Could not connect to shared Modbus gateway"

    def _quiet_remaining(self) -> float:
        """Seconds still to run on the post-failure window; 0 when clear."""
        if not self._reset_at:
            return 0.0
        return max(0.0, self._quiet_period() - (time.monotonic() - self._reset_at))

    def _begin_recovery(self) -> bool:
        """True if a reset+retry is still within this poll's recovery budget."""
        if self._recoveries_this_poll >= self._max_recoveries_per_poll:
            return False
        self._recoveries_this_poll += 1
        return True

    def _begin_stale_frame_retry(self) -> bool:
        """True if a discarded frame may be re-read, within this poll's budget.

        Deliberately NOT the recovery budget above. That one is two per poll because it
        *resets the connection*, and reset storms are their own failure. Re-reading after a
        stale frame costs one extra request on a socket that is working, so it is bounded
        far more generously - and it has to be, because the gateways that need it are the
        ones that do this many times per poll.

        A ShineWiFi-X answered 17 of 200 requests with a frame belonging to some other
        request (#433), and a PUSR bridge managed roughly one poll in three (#360, #367).
        A budget of two would have left both of them losing almost everything they lose now.
        """
        if self._stale_frame_retries_this_poll >= MAX_STALE_FRAME_RETRIES_PER_POLL:
            return False
        self._stale_frame_retries_this_poll += 1
        return True

    def release_ref(self, lock_timeout: float = 5.0) -> None:
        """Drop a reference; close the transport once nobody needs it.

        The flag is set FIRST and without the lock, because it is what makes the
        teardown safe: a poll running in an executor thread cannot be cancelled, and
        marking the hub released stops that poll from re-creating a client no matter
        when it next looks.

        Then the lock is taken, so the socket is closed BETWEEN reads rather than
        underneath one. Taking it is best-effort: a poll can legitimately hold the bus
        for tens of seconds, and blocking unload on that would be worse than leaving the
        socket to end_poll(), which now closes it for a released hub.
        """
        self._refcount -= 1
        logger.debug(
            "[SharedConn %s] hub=0x%x release_ref -> refcount %d (client=%s)",
            self.connection_id, id(self), self._refcount,
            f"0x{id(self._client):x}" if self._client is not None else "None",
        )
        if self._refcount > 0:
            return

        self._released = True

        if self._lock.acquire(timeout=lock_timeout):
            try:
                self.disconnect()
                self._client = None
            finally:
                self._lock.release()
            return

        logger.debug(
            "[SharedConn %s] release: a poll still holds the bus after %.0fs; the "
            "hub is marked released and end_poll() will close it",
            self.connection_id, lock_timeout,
        )

    # ------------------------------------------------------------------
    # Connection lifecycle (call only while lock is held)
    # ------------------------------------------------------------------

    def ensure_connected(self) -> bool:
        """Connect if not already open; flush stale bytes on a new connection."""
        if self._released:
            # See _released in __init__. An orphaned poll must die quietly rather than
            # open a socket nobody will ever close.
            logger.debug(
                "[SharedConn %s] refusing to connect: this hub has been released",
                self.connection_id,
            )
            return False

        if self._client is None:
            if self.is_serial:
                if not SERIAL_AVAILABLE:
                    logger.error(
                        "[SharedConn %s] pyserial/pymodbus serial support is not installed",
                        self.connection_id,
                    )
                    return False
                # NB: the runtime name is ModbusClient — ModbusSerialClient is imported only
                # under TYPE_CHECKING and does not exist when this executes.
                self._client = ModbusClient(
                    port=self.device,
                    baudrate=self.baudrate,
                    parity=self.parity,
                    stopbits=self.stopbits,
                    bytesize=self.bytesize,
                    timeout=self._timeout,
                )
            else:
                try:
                    self._client = ModbusTcpClient(host=self.host, port=self.port, timeout=self._timeout)
                except TypeError:
                    self._client = ModbusTcpClient(self.host, self.port)
                    if hasattr(self._client, 'timeout'):
                        self._client.timeout = self._timeout

        try:
            if hasattr(self._client, 'is_socket_open') and self._client.is_socket_open():
                return True
        except Exception:
            pass

        # A reset means the peer just failed to answer. Re-opening a socket
        # immediately is the worst thing to do to a gateway that serialises clients:
        # the new connection queues behind whatever is still stalling it, times out in
        # turn, and produces another reset.
        #
        # So the reconnect is REFUSED until the window has passed, rather than waited
        # out: this runs with the hub lock held, and sleeping here would stall every
        # other user of the gateway. The caller fails fast and the next poll picks it up.
        remaining = self._quiet_remaining()
        if remaining > 0:
            logger.debug(
                "[SharedConn %s] not reconnecting yet: %.1fs of the post-failure "
                "quiet window remain (%d consecutive reset(s))",
                self.connection_id, remaining, self._consecutive_resets,
            )
            return False

        result = self._client.connect()
        if result:
            self._connected = True
            self._reset_at = 0.0
            # Counts sockets, not connects: the optional-register backoff is scoped to the
            # connection it was learned on, and a new socket invalidates a skip that only
            # happened because the old one was dead (#409).
            self.connection_generation += 1
            # #426: pairs with the acquire/release/close lines so one reload cycle can be
            # read end to end - which hub opened which socket, and whether anything closed it.
            logger.debug(
                "[SharedConn %s] hub=0x%x opened client=0x%x %s",
                self.connection_id, id(self), id(self._client),
                _describe_socket(self._client),
            )
            self._flush_receive_buffer()
        elif self.is_serial:
            # pyserial logs "[Errno 11] Could not exclusively lock port ..." and pymodbus
            # turns it into a bare "Failed to connect", which tells the user nothing about
            # the one cause that actually matters: somebody else already has this port.
            #
            # The usual somebody else is a second config entry naming the same adapter by a
            # different path. That is easy to do by accident with cheap CH340 adapters
            # (USB vendor 1a86), which ship without a serial number — so two of them produce
            # by-id names that do not distinguish them, and the /dev/ttyUSBn numbering swaps
            # on reboot. by-path is stable per physical socket and is the right choice there.
            logger.warning(
                "[SharedConn %s] Could not open the serial port. If the log above shows "
                "'Could not exclusively lock port', another process or another Growatt "
                "config entry already has it open. Check whether two entries point at the "
                "same adapter under different names (/dev/ttyUSBn vs /dev/serial/by-id/... "
                "vs /dev/serial/by-path/...) — run: ls -l /dev/serial/by-id/ "
                "/dev/serial/by-path/",
                self.connection_id,
            )
        return result

    def disconnect(self) -> None:
        if self._client is not None:
            logger.debug(
                "[SharedConn %s] hub=0x%x closing client=0x%x %s",
                self.connection_id, id(self), id(self._client),
                _describe_socket(self._client),
            )
            try:
                self._client.close()
            except Exception as err:
                # Swallowed deliberately - a close that fails must not stop teardown. Logged
                # because a socket that would not close is exactly the shape being chased in
                # #426, and it was previously invisible.
                logger.debug(
                    "[SharedConn %s] hub=0x%x close() raised: %s",
                    self.connection_id, id(self), err,
                )
            # What close() actually did. A client still reporting an open socket here is a
            # connection the hub believes it has released (#426).
            logger.debug(
                "[SharedConn %s] hub=0x%x after close: %s",
                self.connection_id, id(self), _describe_socket(self._client),
            )
            self._connected = False

    def reset(self, reason: str = "", peer_closed: bool = False) -> None:
        """Force-close the socket so the next ensure_connected() does a real reconnect.

        pymodbus sync clients never clear their socket after a silent connection loss
        (receive timeouts don't trigger close(), and connection_lost() is a no-op for
        sync clients), so is_socket_open() keeps returning True and ensure_connected()
        would reuse the dead socket forever. Without this, only an HA restart recovers
        a wedged connection.

        `peer_closed` says the far end hung up rather than failed to answer, and it skips
        the post-failure quiet window entirely - see _peer_closed_the_connection(). A closed
        socket has nothing to back off from: the only route back is a new connection, and
        the reconnect is still bounded by the per-poll recovery budget, so exempting it
        cannot turn into a reconnect storm.
        """
        logger.warning(
            "[SharedConn %s] Resetting connection%s",
            self.connection_id, f": {reason}" if reason else "",
        )
        if peer_closed:
            # No window, and no escalation: repeated hang-ups are not evidence that the
            # gateway is overloaded, which is the state the escalation is metering.
            self._reset_at = 0.0
            logger.debug(
                "[SharedConn %s] peer closed the connection - reconnecting without a "
                "quiet window", self.connection_id,
            )
        else:
            self._reset_at = time.monotonic()
            self._consecutive_resets += 1
        self.disconnect()

    def _flush_receive_buffer(self) -> None:
        """Drain stale Modbus responses left in the adapter's buffer after reconnect."""
        if self.is_serial:
            # pyserial exposes its own drain; the socket recv() path below does not apply
            # and would raise on a Serial object.
            serial_port = getattr(self._client, 'socket', None)
            if serial_port is None:
                return
            try:
                waiting = getattr(serial_port, 'in_waiting', 0)
                serial_port.reset_input_buffer()
                if waiting:
                    logger.debug(
                        "[SharedConn %s] Flushed %d stale bytes from serial input buffer",
                        self.connection_id, waiting,
                    )
            except Exception as exc:
                logger.debug(
                    "[SharedConn %s] Serial buffer flush failed (non-critical): %s",
                    self.connection_id, exc,
                )
            return

        sock = getattr(self._client, 'socket', None)
        if sock is None:
            transport = getattr(self._client, 'transport', None)
            if transport is not None:
                sock = getattr(transport, 'socket', None) or getattr(transport, '_sock', None)
        if sock is None:
            return
        try:
            original_timeout = sock.gettimeout()
            sock.settimeout(0)
            discarded = 0
            try:
                while True:
                    chunk = sock.recv(4096)
                    if not chunk:
                        break
                    discarded += len(chunk)
            except (BlockingIOError, OSError):
                pass
            finally:
                sock.settimeout(original_timeout)
            if discarded:
                logger.debug(
                    "[SharedConn %s] Flushed %d stale bytes from receive buffer after reconnect",
                    self.connection_id, discarded,
                )
        except Exception as exc:
            logger.debug("[SharedConn %s] Buffer flush failed (non-critical): %s", self.connection_id, exc)

    # ------------------------------------------------------------------
    # Register access (slave_id passed per call, not stored on hub)
    # ------------------------------------------------------------------

    def _validate_registers(self, resp, start: int, count: int) -> Optional[list]:
        """Return the response's registers, or None if the frame cannot be trusted.

        Callers write results into the register cache *positionally* — regs[0] is assumed
        to be `start`, regs[1] to be `start + 1`, and so on across 11 call sites. So a
        response whose length doesn't match the request is not a partial success to
        salvage: every word in it lands on an address it does not belong to. That is how
        string registers (a serial number, a firmware version string) ended up decoded and
        published as instantaneous power — 0x33325354 is "32ST", four characters of the
        reporter's serial number, shown as 85,893,614.8 W (#367).

        The non-shared path has guarded this since v1.3.5, but every TCP entry goes through
        the shared hub (a hub is created even for a single entry), so in practice the guard
        only ever protected serial/RTU users — the ones least exposed to gateway framing
        problems in the first place.

        Length is compared with != rather than <: a response *longer* than requested is an
        equally strong sign of a misaligned or stale frame, and costs nothing to catch.
        """
        if hasattr(resp, 'isError') and callable(resp.isError) and resp.isError():
            return None

        registers = resp.registers if hasattr(resp, 'registers') else None
        if registers is None:
            return None

        if len(registers) != count:
            logger.warning(
                "[SharedConn %s] Short/misaligned read at %d: got %d of %d registers — "
                "discarding frame and flushing buffer",
                self.connection_id, start, len(registers), count,
            )
            # A misaligned stream stays misaligned — which is why the corrupt values
            # repeat byte-for-byte rather than varying. Draining the buffer here gives the
            # next read a clean start instead of inheriting the same offset.
            self._flush_receive_buffer()
            # Counted so the coordinator can surface a repair issue. Field reports put
            # this at roughly one poll in three on an affected gateway, and the only way
            # anyone noticed was by reading the log (#367).
            self.malformed_reads += 1
            return None

        self.good_reads += 1
        # Whatever went wrong before is over — see _note_transaction_succeeded().
        # Deliberately not on a successful CONNECT: see RECONNECT_QUIET_BASE_SECONDS.
        self._note_transaction_succeeded()
        return registers

    def _retry_after_stale_frame(self, attempt: int, malformed_before: int,
                                 start: int, count: int) -> bool:
        """True when the frame just discarded should be re-read on the same socket.

        A frame whose length does not match the request is not a refusal and not a broken
        socket: it is somebody else's answer arriving on our stream. Until now that cost the
        whole block for the poll - the guard discarded the frame, correctly, and returned
        None with nothing to publish. On the gateways that do this often, the effect was
        entities going unavailable in ones and twos with the connection working fine.

        `_validate_registers` has already drained the receive buffer by this point, so the
        re-read is asking into a clean stream rather than the misaligned one that produced
        the bad frame. That is what makes a plain retry worth anything here.

        Distinguished from a protocol refusal by the malformed counter having moved. An
        `isError()` response also returns None, and re-reading that is pointless: several
        profiles probe ranges their hardware rejects on every poll, and retrying each one
        would double those requests for nothing (#360, #361).
        """
        if attempt != 0:
            return False
        if self.malformed_reads <= malformed_before:
            return False        # a refusal, not a stale frame
        if not self._begin_stale_frame_retry():
            logger.debug(
                "[SharedConn %s] %d stale frames re-read this poll already; leaving "
                "%d (+%d) unread",
                self.connection_id, self._stale_frame_retries_this_poll, start, count,
            )
            return False
        logger.debug(
            "[SharedConn %s] re-reading %d (+%d) after a discarded frame",
            self.connection_id, start, count,
        )
        return True

    def read_input_registers(self, start: int, count: int, slave_id: int) -> Optional[list]:
        if self._client is None:
            # No socket at all is a link problem, not evidence about the register.
            self.last_error_kind = ERROR_KIND_LINK
            return None
        # Issue #364: a block read can fail two structurally different ways.
        #
        # - Transport failure (raised exception: socket dropped, frame corruption). The
        #   connection is suspect and pymodbus's sync client won't notice on its own
        #   (see reset()'s docstring) — reset and retry once, budget permitting.
        # - Protocol refusal (isError(), e.g. Illegal Function/Address). The device
        #   answered and declined. The socket is healthy; several profiles legitimately
        #   probe ranges their hardware rejects on every poll (#360, #361), so resetting
        #   here would be a permanent tax rather than a recovery.
        for attempt in (0, 1):
            try:
                try:
                    resp = self._client.read_input_registers(address=start, count=count, device_id=slave_id)
                except TypeError:
                    try:
                        resp = self._client.read_input_registers(address=start, count=count, slave=slave_id)
                    except TypeError:
                        try:
                            resp = self._client.read_input_registers(address=start, count=count, unit=slave_id)
                        except TypeError:
                            resp = self._client.read_input_registers(start, count)
            except Exception as exc:
                self.last_error_kind = ERROR_KIND_LINK
                if attempt == 0 and self._begin_recovery():
                    logger.debug(
                        "[SharedConn %s] read_input_registers(%d, %d) transport error "
                        "(%s) — resetting and retrying once",
                        self.connection_id, start, count, exc,
                    )
                    self.reset("transport error during block read",
                               peer_closed=_peer_closed_the_connection(exc))
                    if self.ensure_connected():
                        continue
                logger.debug("[SharedConn %s] read_input_registers(%d, %d, slave=%d) error: %s",
                             self.connection_id, start, count, slave_id, exc)
                return None

            before = self.malformed_reads
            registers = self._validate_registers(resp, start, count)
            # A discarded frame is re-read once before any of this is believed (#433). A
            # stale frame is somebody else's answer arriving on our stream, which is not
            # evidence about the register we asked for - classifying it as such would back
            # a block off for a reason that has nothing to do with the block.
            if registers is None and self._retry_after_stale_frame(
                    attempt, before, start, count):
                continue
            # The request went out on a working socket, so an error response or a short
            # frame is evidence about the register itself and must survive a reconnect.
            self.last_error_kind = None if registers is not None else ERROR_KIND_NO_RESPONSE
            return registers
        return None

    def read_holding_registers(self, start: int, count: int, slave_id: int) -> Optional[list]:
        if self._client is None:
            # No socket at all is a link problem, not evidence about the register.
            self.last_error_kind = ERROR_KIND_LINK
            return None
        # Same transport-vs-protocol distinction as read_input_registers() above.
        for attempt in (0, 1):
            try:
                try:
                    resp = self._client.read_holding_registers(address=start, count=count, device_id=slave_id)
                except TypeError:
                    try:
                        resp = self._client.read_holding_registers(address=start, count=count, slave=slave_id)
                    except TypeError:
                        try:
                            resp = self._client.read_holding_registers(address=start, count=count, unit=slave_id)
                        except TypeError:
                            resp = self._client.read_holding_registers(address=start, count=count)
            except Exception as exc:
                self.last_error_kind = ERROR_KIND_LINK
                if attempt == 0 and self._begin_recovery():
                    logger.debug(
                        "[SharedConn %s] read_holding_registers(%d, %d) transport error "
                        "(%s) — resetting and retrying once",
                        self.connection_id, start, count, exc,
                    )
                    self.reset("transport error during block read",
                               peer_closed=_peer_closed_the_connection(exc))
                    if self.ensure_connected():
                        continue
                logger.debug("[SharedConn %s] read_holding_registers(%d, %d, slave=%d) error: %s",
                             self.connection_id, start, count, slave_id, exc)
                return None

            before = self.malformed_reads
            registers = self._validate_registers(resp, start, count)
            # A discarded frame is re-read once before any of this is believed (#433). A
            # stale frame is somebody else's answer arriving on our stream, which is not
            # evidence about the register we asked for - classifying it as such would back
            # a block off for a reason that has nothing to do with the block.
            if registers is None and self._retry_after_stale_frame(
                    attempt, before, start, count):
                continue
            # The request went out on a working socket, so an error response or a short
            # frame is evidence about the register itself and must survive a reconnect.
            self.last_error_kind = None if registers is not None else ERROR_KIND_NO_RESPONSE
            return registers
        return None

    # Writes reset and retry once on a transport error, exactly as the reads above do
    # (#375). They did not until then: they dropped the socket and returned False, with a
    # comment saying the *next* call would reconnect — so on a gateway or datalogger that
    # reaps idle sockets, the first read after a drop recovered silently and the first
    # write after a drop failed. The user saw a control that did not take effect and an
    # ERROR in the log; whether anything retried depended on having an external controller
    # that did so. Found by @alanmk while field-testing #358.
    #
    # Retrying a write is safe in this integration because every write is idempotent —
    # each sets a register to an absolute value, none increments or toggles relative to
    # the current one. Replaying one whose transport attempt failed cannot compound, and
    # the failure it prevents (a silently ineffective control) is worse than the one it
    # risks (writing the same value twice).
    #
    # Only transport-level exceptions retry. A register-level refusal arrives as an
    # isError() response, not an exception, and still fails immediately — retrying an
    # illegal-address write achieves nothing and doubles the log volume on the registers
    # known to reject writes (#371).

    def write_register(self, register: int, value: int, slave_id: int) -> bool:
        if self._client is None:
            return False
        if value < 0:
            value = value & 0xFFFF
        for attempt in (0, 1):
            try:
                try:
                    result = self._client.write_register(address=register, value=value, unit=slave_id)
                except TypeError:
                    try:
                        result = self._client.write_register(address=register, value=value, slave=slave_id)
                    except TypeError:
                        try:
                            result = self._client.write_register(address=register, value=value, device_id=slave_id)
                        except TypeError:
                            result = self._client.write_register(register, value)
            except Exception as exc:
                if attempt == 0 and self._begin_recovery():
                    logger.debug(
                        "[SharedConn %s] write_register(%d, %d) transport error (%s) — "
                        "resetting and retrying once",
                        self.connection_id, register, value, exc,
                    )
                    self.reset("transport error during write",
                               peer_closed=_peer_closed_the_connection(exc))
                    if self.ensure_connected():
                        continue
                logger.debug("[SharedConn %s] write_register(%d, %d, slave=%d) error: %s",
                             self.connection_id, register, value, slave_id, exc)
                self.disconnect()
                return False

            if hasattr(result, 'isError') and callable(result.isError) and result.isError():
                # Same reasoning as write_registers above: keep the device's own reason.
                logger.warning(
                    "[SharedConn %s] write_register(%d, %d) refused by the device: %s",
                    self.connection_id, register, value, result,
                )
                return False
            self._note_transaction_succeeded()
            return True
        return False

    def write_registers(self, register: int, values: list, slave_id: int) -> bool:
        if self._client is None:
            return False
        for attempt in (0, 1):
            try:
                try:
                    result = self._client.write_registers(address=register, values=values, device_id=slave_id)
                except TypeError:
                    try:
                        result = self._client.write_registers(address=register, values=values, slave=slave_id)
                    except TypeError:
                        try:
                            result = self._client.write_registers(address=register, values=values, unit=slave_id)
                        except TypeError:
                            result = self._client.write_registers(register, values)
            except Exception as exc:
                if attempt == 0 and self._begin_recovery():
                    logger.debug(
                        "[SharedConn %s] write_registers(%d, %d values) transport error "
                        "(%s) — resetting and retrying once",
                        self.connection_id, register, len(values), exc,
                    )
                    self.reset("transport error during write",
                               peer_closed=_peer_closed_the_connection(exc))
                    if self.ensure_connected():
                        continue
                logger.debug("[SharedConn %s] write_registers(%d, slave=%d) error: %s",
                             self.connection_id, register, slave_id, exc)
                self.disconnect()
                return False

            if hasattr(result, 'isError') and callable(result.isError) and result.isError():
                # Surface the device's own reason. Reducing this to False threw away the
                # only thing that distinguishes "this register does not exist" (Illegal
                # Data Address) from "this value is not acceptable" (Slave Device Failure),
                # and the caller could then only report "returned error" — which is what a
                # clock write failure looked like from the outside (#393).
                logger.warning(
                    "[SharedConn %s] write_registers(%d, %d values) refused by the device: %s",
                    self.connection_id, register, len(values), result,
                )
                return False
            self._note_transaction_succeeded()
            return True
        return False


class GrowattModbus:
    """Growatt MIN series Modbus client"""
    
    def __init__(self, connection_type='tcp', host='192.168.1.100', port=502,
             device='/dev/ttyUSB0', baudrate=9600, slave_id=1,
             register_map='MIN_7000_10000TL_X', timeout=10, invert_battery_power=False,
             shared_conn: Optional['SharedModbusConnection'] = None):
        """
        Initialize Modbus connection

        Args:
            connection_type: 'tcp' for RS485-to-TCP converter, 'serial' for RS485-to-USB
            host: IP address for TCP connection
            port: Port for TCP connection
            device: Serial device path for USB connection
            baudrate: Serial baud rate (usually 9600)
            slave_id: Modbus slave ID (usually 1)
            register_map: Which register mapping to use (see const.py)
            timeout: Connection timeout in seconds (default: 10)
            invert_battery_power: Invert battery power sign for inverters with opposite convention (default: False)
            shared_conn: Optional shared connection hub (TCP only). When set, all socket
                operations are delegated to the hub and connect/disconnect become no-ops.
        """
        self._shared_conn = shared_conn

        # Serialises bus access when there is no shared hub - which is every serial entry,
        # since the hub is TCP-only. Without it a coordinator poll and a service-call write
        # could use the same client concurrently; when one path hit a transport timeout and
        # reconnected, the other was left holding a closed file descriptor and the write
        # died with [Errno 9] Bad file descriptor, roughly ten times a day for one reporter
        # (#398).
        #
        # Reentrant for the same reason the hub's lock is: write_batch() holds it across a
        # sequence while the individual writes still take it themselves. Reentrancy is
        # per-thread, so a batched sequence must run in one executor job.
        #
        # This is NOT the serial shared connection that was reverted in v1.7.5. Nothing
        # here opens the port - the client still owns its own socket. It only stops two
        # callers using that socket at once.
        #
        # For serial the lock belongs to the PORT, not the client, so several entries on one
        # adapter queue behind each other rather than fighting over an exclusive open (#501).
        # See _SerialPortBus.
        self._serial_bus: Optional[_SerialPortBus] = None
        if connection_type == 'serial' and shared_conn is None:
            self._serial_bus = _serial_port_bus(device)
            self._serial_bus.clients.add(self)
            self._local_bus_lock = self._serial_bus.lock
        else:
            self._local_bus_lock = threading.RLock()

        # Battery temperature scale detection (#397). Latched per connection so the
        # decision cannot flap between polls as the temperature moves.
        # Registers already warned about for 32-bit underflow, so a persistent case is
        # reported once rather than every poll (#401).
        self._underflow_warned: set = set()

        # Impossible-PV-zero suppressions this session. Warned once, then debug (#384).
        self._impossible_pv_zero_count: int = 0
        # Warn-once: the PVISO sentinel is reported on every poll for the whole life of
        # an affected device, so one line a session is enough (#404).
        self._pv_iso_sentinel_logged: bool = False
        self._ac_charge_impossible_logged: bool = False
        # Warn-once for the orphan-socket check; see _check_for_orphan_client_socket (#426).
        self._orphan_socket_warned: bool = False

        # Whether the battery current candidates agreed on the last poll, and whether we
        # have already said so. Gates the battery power scale detection (#406).
        self._battery_current_candidates_agree: bool = True
        self._battery_power_scale_input_warned: bool = False

        self._battery_temp_scale_confirmed = False
        self._battery_temp_whole_degrees = False

        self.connection_type = connection_type
        self.slave_id = slave_id
        self.client: Optional[Union['ModbusTcpClient', 'ModbusSerialClient']] = None
        self.last_read_time = 0
        self.min_read_interval = 0.25  # 250ms minimum between reads (reduced from 1s, safe for serial and TCP)
        self._timeout = timeout
        self._invert_battery_power = invert_battery_power
        self._battery_voltage_range = "Auto-detect"  # updated by coordinator from config_entry.options

        # Store connection details for logging
        self.host = host
        self.port = port
        self.device = device

        # Load register map
        if register_map not in REGISTER_MAPS:
            raise ValueError(f"Unknown register map: {register_map}. Available: {list(REGISTER_MAPS.keys())}")

        self.register_map = REGISTER_MAPS[register_map]
        self.register_map_name = register_map

        # Build connection identifier for logs
        if connection_type == 'tcp':
            self.connection_id = f"{host}:{port}"
        else:
            self.connection_id = f"{device}"

        logger.info(f"Initializing {self.register_map['name']} profile for {self.connection_id}")

        # Cache for raw register data
        self._register_cache = {}

        # Track failed optional register ranges with timestamps for retry.
        # Format: dict mapping (start_addr, count) → (first_fail_time, fail_count)
        # Entries expire after _OPTIONAL_RANGE_RETRY_SECONDS and are retried.
        self._failed_optional_ranges: dict = {}

        # Anchor address -> (last_fail_time, consecutive_fail_count) for the optional VPP
        # holding blocks (30100, 30200, 30407). Skipped only after
        # _VPP_HOLDING_FAIL_THRESHOLD consecutive failures, and even then only until the
        # retry window expires — see the read path for what a permanent skip cost the user
        # who found it in #370, and why one failure is not enough to act on.
        self._failed_optional_holding_addrs: dict = {}

        # Generation of the shared connection the two records above were built against.
        # A reconnect invalidates the failures that were caused by the connection itself.
        self._optional_blacklist_conn_generation: int = (
            getattr(shared_conn, 'connection_generation', 0) if shared_conn is not None else 0
        )

        # Why each backed-off optional read last failed, so a reconnect can re-arm the ones
        # that were only ever a symptom of a dead socket while leaving the ones the inverter
        # genuinely does not answer backed off. Keys are ('range', range_key) and
        # ('holding', anchor); values are ERROR_KIND_LINK / ERROR_KIND_NO_RESPONSE.
        self._optional_failure_kinds: dict = {}

        # Classification of the most recent read, set by the read methods below and
        # consumed by _note_optional_failure_kind().
        self._last_read_error_kind: Optional[str] = None

        # Last successfully read battery SOC — used to hold value if VPP range is
        # temporarily unavailable rather than reporting a misleading 0%.
        self._cached_battery_soc: Optional[float] = None

        # WIT control rate limiting (v0.4.6) - track last write time per register
        # Prevents oscillation and unstable control behavior
        self._wit_control_last_write = {}  # {register: timestamp}
        self._wit_control_rate_limit_seconds = 30  # 30 second cooldown
        # WIT control registers that require rate limiting
        self._wit_control_registers = {
            201,    # active_power_rate (Legacy VPP)
            202,    # work_mode (Legacy VPP)
            203,    # export_limit_w
            30100,  # control_authority (VPP master enable)
            30200,  # vpp_export_limit_enable
            30201,  # vpp_export_limit_power_rate
            30407,  # remote_power_control_enable
            30408,  # remote_power_control_charging_time
            30409,  # remote_charge_and_discharge_power
        }

        # Adaptive polling: automatic backoff on errors
        self._consecutive_read_failures = 0
        self._read_failure_threshold = 5  # Back off after 5 consecutive failures
        self._default_min_read_interval = 0.25  # Fast polling default
        self._fallback_min_read_interval = 1.0  # Safe fallback on errors
        self._backed_off = False  # Track if we've backed off

        # User override for the maximum registers per Modbus request (Issue #360).
        # None = use the profile's 'max_block_size', or dense 125-register reads if it has
        # none. Set from the "Max Register Block Size" option by the coordinator.
        #
        # This is a property of the RS485 link, not of the inverter model, so it does not
        # belong in the profile: at 9600 baud a 125-register response is ~265 ms of
        # continuous serial data, and gateways with a shorter serial response window forward
        # a truncated frame. The client then decodes garbage — "Unable to decode request"
        # and unit-ID mismatches — and stays desynced. The same inverter on a faster or
        # better-behaved gateway has no such limit.
        self._block_size_override: int | None = None

        # Battery power scale auto-detection (WIT profile specific)
        self._battery_power_scale_override = None  # None = use profile default, 0.1 or 1.0 = detected scale
        self._battery_power_scale_samples = []  # Store validation samples
        self._battery_power_scale_validated = False  # Set to True once detection is complete

        # True when this poll's voltage x current says the profile's documented scale is
        # wrong, but the override has not committed yet. Set by _detect_battery_power_scale
        # and consumed at the decode, which withholds the reading rather than publish a
        # figure it has just been told is a factor of ten out (#434).
        self._battery_power_scale_disputed = False

        # Set when a validated scale was restored from storage rather than detected in
        # this session. The override is in force, but `_validated` stays False on purpose
        # so detection keeps running and can correct a stored value that turns out to be
        # wrong - a persisted mistake that could not be re-earned would be #406 made
        # permanent.
        self._battery_power_scale_restored = False

        # Warn-once for the withheld reading above. The condition can hold for several
        # polls, and a guard working as designed should not file a line a minute.
        self._battery_power_scale_disputed_warned = False

        # Consecutive polls in which a 32-bit pair showed the word-level corruption shape
        # (#446), keyed by (address, pair address). Cleared by any normal reading.
        self._pair_shape_suspect: dict = {}
        # Phase-total quantities whose total register has read non-zero this session, so
        # the firmware is known to populate it and a zero there is a real zero (#446).
        self._phase_total_populated: set = set()
        self._pair_shape_warned: set = set()

        # Ending a poll attempt early on an inverter that has gone quiet (#515). See
        # _note_attempt_outcome().
        self._ranges_answered: set = set()   # input starts, and ('holding', start), that replied
        self._attempt_heard = False          # anything replied in this poll attempt
        self._attempt_silent = False         # attempt given up - no further bus traffic
        self._in_poll_attempt = False        # between begin_ and end_poll_attempt()
        self._last_read_outcome = None       # 'data' | 'exception' | 'silent' | None
        self._poll_recovering = False        # set by the coordinator: still waking up

        # Battery register range detection (VPP vs fallback)
        self._battery_register_range = None  # 'vpp' or 'fallback' - determined on first read
        self._battery_range_detected = False  # Set to True once detection is complete

        if connection_type == 'tcp':
            if not TCP_AVAILABLE:
                raise ImportError("pymodbus not available for TCP connection")
            
            # Handle different pymodbus versions for TCP client
            try:
                # New style (pymodbus 3.x+) - supports timeout parameter
                self.client = ModbusTcpClient(host=host, port=port, timeout=self._timeout)
            except TypeError:
                # Old style (pymodbus 2.x) - timeout must be set after creation
                self.client = ModbusTcpClient(host, port)
                # Set timeout on the client object if supported
                if hasattr(self.client, 'timeout'):
                    self.client.timeout = self._timeout
            
            logger.info(f"Connecting to Growatt via TCP: {host}:{port} (timeout: {self._timeout}s)")
            
        elif connection_type == 'serial':
            if not SERIAL_AVAILABLE:
                raise ImportError("pymodbus and/or pyserial not available for serial connection")
            
            # Handle different pymodbus versions
            try:
                # New style (pymodbus 3.x+)
                self.client = ModbusClient(
                    port=device,
                    baudrate=baudrate,
                    timeout=self._timeout,  # Use configured timeout, not hardcoded 3
                    parity='N',
                    stopbits=1,
                    bytesize=8
                )
            except TypeError:
                # Old style (pymodbus 2.x)
                self.client = ModbusClient(
                    method='rtu',
                    port=device,
                    baudrate=baudrate,
                    timeout=self._timeout,  # Use configured timeout
                    parity='N',
                    stopbits=1,
                    bytesize=8
                )
            logger.info(f"Connecting to Growatt via Serial: {device} @ {baudrate} baud (timeout: {self._timeout}s)")
        else:
            raise ValueError("connection_type must be 'tcp' or 'serial'")
    
    def connect(self) -> bool:
        """Establish connection to inverter"""
        if self._shared_conn is not None:
            # Connection is managed by the hub; _fetch_data calls hub.ensure_connected() directly.
            return True
        try:
            # Check if already connected (prevents double-open and file descriptor leaks)
            if hasattr(self.client, 'is_socket_open'):
                try:
                    if self.client.is_socket_open():
                        logger.debug(f"[{self.register_map['name']}@{self.connection_id}] Already connected")
                        return True
                except Exception as e:
                    logger.debug(f"[{self.register_map['name']}@{self.connection_id}] is_socket_open() check failed: {e}")
                    # Continue to connect attempt below

            result = self.client.connect()
            if result:
                logger.info(f"[{self.register_map['name']}@{self.connection_id}] Successfully connected")
                self._flush_receive_buffer()
            else:
                logger.error(f"[{self.register_map['name']}@{self.connection_id}] Failed to connect")
                if self.connection_type == 'serial':
                    # pyserial logs "[Errno 11] Could not exclusively lock port ..." and
                    # pymodbus reduces it to a bare "Failed to connect", which says nothing
                    # about the one cause that matters: somebody else already holds the port.
                    #
                    # Usually that is a second config entry naming the same adapter by a
                    # different path. Easy to do by accident with CH340 adapters (USB vendor
                    # 1a86), which ship without a serial number — two of them produce by-id
                    # names that cannot be told apart, and /dev/ttyUSBn numbering is assigned
                    # in enumeration order. by-path is stable per physical socket (#384).
                    logger.warning(
                        "[%s@%s] Could not open the serial port. If the line above reads "
                        "'Could not exclusively lock port', another process or another "
                        "Growatt config entry already has it open. Check whether two entries "
                        "point at the same adapter under different names (/dev/ttyUSBn vs "
                        "/dev/serial/by-id/... vs /dev/serial/by-path/...) — run: "
                        "ls -l /dev/serial/by-id/ /dev/serial/by-path/",
                        self.register_map['name'], self.connection_id,
                    )
            return result
        except Exception as e:
            logger.error(f"[{self.register_map['name']}@{self.connection_id}] Connection error: {e}")
            return False

    def _flush_receive_buffer(self) -> None:
        """Drain stale Modbus TCP responses from the adapter's receive buffer after reconnect.

        RS485-to-TCP adapters buffer late responses from a previous connection session.
        When pymodbus restarts with a fresh transaction counter (e.g. after an HA restart),
        the old high-ID responses sitting in the adapter's buffer cause repeated
        transaction ID mismatches on every read until the buffer is drained (Issue #317).

        This method reads and discards all pending bytes on the socket immediately after
        connect() succeeds, before the first real request is sent.
        """
        if self.connection_type != 'tcp':
            return

        # Locate the underlying socket — attribute name varies by pymodbus version
        sock = getattr(self.client, 'socket', None)
        if sock is None:
            # pymodbus 3.4+ wraps in a transport; try common attribute paths
            transport = getattr(self.client, 'transport', None)
            if transport is not None:
                sock = getattr(transport, 'socket', None) or getattr(transport, '_sock', None)

        if sock is None:
            logger.debug(
                "[%s@%s] _flush_receive_buffer: socket not accessible (pymodbus transport abstraction)",
                self.register_map['name'], self.connection_id
            )
            return

        try:
            original_timeout = sock.gettimeout()
            sock.settimeout(0)  # non-blocking
            discarded = 0
            try:
                while True:
                    chunk = sock.recv(4096)
                    if not chunk:
                        break
                    discarded += len(chunk)
            except (BlockingIOError, OSError):
                pass  # no more data — expected
            finally:
                sock.settimeout(original_timeout)

            if discarded:
                logger.debug(
                    "[%s@%s] Flushed %d stale bytes from receive buffer after reconnect "
                    "(adapter had buffered responses from a previous session)",
                    self.register_map['name'], self.connection_id, discarded
                )
        except Exception as e:
            logger.debug(
                "[%s@%s] Receive buffer flush failed (non-critical): %s",
                self.register_map['name'], self.connection_id, e
            )

    def disconnect(self):
        """Close connection and release resources (critical for preventing file descriptor leaks)"""
        if self._shared_conn is not None:
            # Connection lifetime is managed by the hub — except for serial, where the hub
            # gives the port back between polls. See SharedModbusConnection.end_poll().
            self._shared_conn.end_poll()
            return
        if self.client:
            try:
                self.client.close()
                logger.info(f"[{self.register_map['name']}@{self.connection_id}] Disconnected successfully")
            except Exception as e:
                # Log disconnect errors - these can indicate resource leaks
                logger.warning(f"[{self.register_map['name']}@{self.connection_id}] Error during disconnect: {e}")
                # Re-raise if it's a critical error (file descriptor issues)
                if "Too many open files" in str(e) or "errno 24" in str(e):
                    logger.error(f"[{self.register_map['name']}@{self.connection_id}] CRITICAL: File descriptor leak detected!")
                    raise
    
    # ------------------------------------------------------------------
    # Optional-register backoff bookkeeping
    # ------------------------------------------------------------------

    def _optional_holding_blocked(self, anchor: int) -> bool:
        """Whether an optional holding block should be skipped on this poll."""
        entry = self._failed_optional_holding_addrs.get(anchor)
        if not entry:
            return False
        last_fail, fail_count = entry
        if fail_count < _VPP_HOLDING_FAIL_THRESHOLD:
            # Not enough consecutive failures yet. A transient error must not take a
            # control block out of service, which is what a threshold of one did.
            return False
        if time.time() - last_fail >= _VPP_HOLDING_RETRY_S:
            # Retry window expired. The entry is deliberately kept so the count keeps
            # growing (and the log line stays suppressed) if the re-read fails again; a
            # successful read clears it.
            return False
        return True

    def _record_optional_holding_failure(self, anchor: int, label: str) -> None:
        """Count a failed optional holding-block read and log the transition once."""
        previous = self._failed_optional_holding_addrs.get(anchor)
        fail_count = (previous[1] + 1) if previous else 1
        self._failed_optional_holding_addrs[anchor] = (time.time(), fail_count)
        self._note_optional_failure_kind(('holding', anchor))
        if fail_count == _VPP_HOLDING_FAIL_THRESHOLD:
            logger.debug(
                "[VPP] %s failed %d consecutive polls — skipping for %ds, then retrying. "
                "If this repeats indefinitely the firmware likely does not implement it.",
                label, fail_count, _VPP_HOLDING_RETRY_S,
            )
        else:
            logger.debug("[VPP] %s read failed (attempt %d)", label, fail_count)

    def _note_optional_failure_kind(self, key) -> None:
        """Remember why an optional read last failed (see clear_optional_blacklists)."""
        kind = self._last_read_error_kind
        if kind is None and self._shared_conn is not None:
            kind = getattr(self._shared_conn, 'last_error_kind', None)
        self._optional_failure_kinds[key] = kind or ERROR_KIND_LINK

    def clear_optional_blacklists(self, reason: str = "", link_failures_only: bool = True) -> None:
        """Re-arm optional reads that were only backed off because the link was down.

        A read that failed because the transport raised (ERROR_KIND_LINK) says nothing
        about the register, so a fresh socket must retry it. A read that failed with
        ERROR_KIND_NO_RESPONSE went out on a working socket and was not answered;
        re-arming that on every reconnect is how a poll ends up paying a full timeout per
        unanswered register again and again, so those entries survive and keep counting
        down their retry window.

        ``link_failures_only=False`` clears everything.
        """
        def _keep(key) -> bool:
            if not link_failures_only:
                return False
            # An unknown kind is treated as a link failure: that is the conservative
            # direction, since a transient error must never take a control block out of
            # service for the life of the process.
            return self._optional_failure_kinds.get(key) == ERROR_KIND_NO_RESPONSE

        dropped_ranges = [k for k in self._failed_optional_ranges if not _keep(('range', k))]
        dropped_holdings = [
            a for a in self._failed_optional_holding_addrs if not _keep(('holding', a))
        ]
        if not dropped_ranges and not dropped_holdings:
            return
        logger.info(
            "[%s@%s] Clearing optional-register backoff (%d range(s), %d holding block(s))%s",
            self.register_map['name'], self.connection_id,
            len(dropped_ranges), len(dropped_holdings),
            f": {reason}" if reason else "",
        )
        for key in dropped_ranges:
            self._failed_optional_ranges.pop(key, None)
            self._optional_failure_kinds.pop(('range', key), None)
        for anchor in dropped_holdings:
            self._failed_optional_holding_addrs.pop(anchor, None)
            self._optional_failure_kinds.pop(('holding', anchor), None)

    def _sync_optional_blacklists_with_connection(self) -> None:
        """Drop backoff state built against a connection that has since been replaced.

        The shared hub owns the socket and can reconnect underneath us (#354, #364). Its
        connection_generation changes on every fresh connect, which is the signal that the
        previous session's failures no longer say anything.

        Only the shared path is handled here. The non-shared path reconnects on *every*
        poll by design, so clearing there would disable the backoff entirely; that path
        relies on the failure threshold and the retry window instead.
        """
        if self._shared_conn is None:
            return
        generation = getattr(self._shared_conn, 'connection_generation', 0)
        if generation != self._optional_blacklist_conn_generation:
            self._optional_blacklist_conn_generation = generation
            self.clear_optional_blacklists("connection re-established")

    def _track_read_success(self):
        """Track successful read and restore fast polling if we had backed off"""
        if self._consecutive_read_failures > 0:
            self._consecutive_read_failures = 0
            if self._backed_off:
                logger.info(
                    "[%s@%s] Communication restored - resuming fast polling (%.0fms intervals)",
                    self.register_map['name'],
                    self.connection_id,
                    self._default_min_read_interval * 1000
                )
                self.min_read_interval = self._default_min_read_interval
                self._backed_off = False

    def _track_read_failure(self):
        """Track read failure and back off to safe polling if threshold exceeded"""
        self._consecutive_read_failures += 1

        if not self._backed_off and self._consecutive_read_failures >= self._read_failure_threshold:
            logger.warning(
                "[%s@%s] %d consecutive read failures detected - backing off to safe polling interval (%.0fs) to prevent communication errors. "
                "This may indicate serial connection issues, low baudrate, or device processing limitations.",
                self.register_map['name'],
                self.connection_id,
                self._consecutive_read_failures,
                self._fallback_min_read_interval
            )
            self.min_read_interval = self._fallback_min_read_interval
            self._backed_off = True

    def _enforce_read_interval(self):
        """Ensure minimum time between reads per Growatt spec"""
        current_time = time.time()
        time_since_last = current_time - self.last_read_time
        if time_since_last < self.min_read_interval:
            sleep_time = self.min_read_interval - time_since_last
            logger.debug(f"Sleeping {sleep_time:.2f}s to respect read interval")
            time.sleep(sleep_time)
        self.last_read_time = time.time()
    
    def begin_poll_attempt(self) -> None:
        """Start a poll attempt (#515). Call with the bus held for the whole attempt."""
        self._attempt_heard = False
        self._attempt_silent = False
        self._in_poll_attempt = True

    def end_poll_attempt(self) -> bool:
        """End the poll attempt; True if it was cut short. Call before releasing the bus.

        Giving an attempt up must not outlive it. A write's own reads - the check before
        it and the read-back after it - wait for the bus while the poll holds it, then
        run once the poll is over. When the flag survived the poll they were answered
        None without being sent: the write went out unchecked, and its read-back reported
        "comm error" for a register nobody had asked (#515).
        """
        cut_short = self._attempt_silent
        self._in_poll_attempt = False
        self._attempt_silent = False
        self._attempt_heard = False
        return cut_short

    def _attempt_given_up(self) -> bool:
        """True inside a poll attempt that has been given up. Call with the bus held.

        The poll holds the bus for its whole attempt, so a read that has the bus while an
        attempt is open is the poll's own. Checked under the lock for that reason: a
        write's read that queued for the bus during the poll is checked after it.
        """
        if getattr(self, '_in_poll_attempt', False) and getattr(self, '_attempt_silent', False):
            self._last_read_error_kind = ERROR_KIND_NO_RESPONSE
            return True
        return False

    def read_input_registers(self, start_address: int, count: int, log_errors: bool = True) -> Optional[list]:
        """Read registers, holding the bus for the transaction (#398)."""
        with self._bus("read"):
            if self._attempt_given_up():
                return None  # this attempt has been given up (#515): no bus traffic
            self._last_read_outcome = None
            registers = self._read_input_registers_locked(start_address, count, log_errors)
            self._note_attempt_outcome(start_address)
        return registers

    def _note_attempt_outcome(self, start_address: int, space: str = 'input') -> None:
        """Give up the rest of a poll attempt once the inverter has plainly gone quiet (#515).

        Two inverters on one RS485 adapter share the bus lock, and a poll holds it for a
        whole attempt. When one inverter sleeps, every block of its attempt sends
        retries + 1 requests and waits out the timeout on each, and with several ranges
        that ran past the 60 s lock timeout. A write to the other inverter at dawn waited
        on the lock for the full minute and failed without being sent.

        So the attempt stops at the first block that gets no reply at all, provided:

        - the same block has replied before, on this client. A range that has never
          answered on this hardware - a dead VPP or 3000 range - says nothing about
          whether the inverter is awake, and some profiles carry one. Without this guard
          such a profile would stop at its dead range on every poll.
        - nothing else has replied in this attempt. A Modbus error reply is a reply: the
          inverter is awake and rejecting the address (#361), which is not this case.

        Or, while the inverter is waking up (the coordinator sets _poll_recovering), at
        the first block that gets no reply at all, whatever answered before it. An
        inverter that is just waking can answer its input range and then ignore every
        holding read for over a minute: one MOD TL3-X held the bus 91.5 s that way, seven
        holding reads at 12 s each, after its input range had replied. It stayed
        half-awake for minutes, and the polls after the first chained timeouts again -
        61 s and 84 s - so waking lasts until a poll gets through with no silent block,
        or 15 minutes, whichever is first. The cap bounds what a range a model never
        serves can cost: cut short for those minutes after an outage, never for ever.
        The identification reads a cut-short poll skips are retried on the next poll.

        Only inside a poll attempt. A write's own reads are not part of one, and are
        neither cut short nor able to cut a poll short.

        Input and holding addresses overlap (input 43 is not holding 43), so holding
        reads are recorded as ('holding', start).

        Only the direct path classifies replies; the shared TCP hub reports no outcome,
        and its behaviour is unchanged.
        """
        outcome = self._last_read_outcome
        key = start_address if space == 'input' else (space, start_address)
        if outcome in ('data', 'exception'):
            self._ranges_answered.add(key)
            self._attempt_heard = True
        elif outcome == 'silent':
            if not getattr(self, '_in_poll_attempt', False):
                return
            # Waking named first when both apply: the waking state is what governs the
            # rest of the poll, and "normally answers" alone read as if it had ended (#515).
            if getattr(self, '_poll_recovering', False):
                reason = "while the inverter is still waking up after being unreachable"
            elif not self._attempt_heard and key in self._ranges_answered:
                reason = "which normally answers"
            else:
                return
            self._attempt_silent = True
            logger.info(
                "[%s@%s] No reply from %s %d, %s - ending this poll attempt to free the "
                "bus (inverter asleep or still starting up)",
                self.register_map.get('name', '?'), self.connection_id, space,
                start_address, reason,
            )

    def _read_input_registers_locked(self, start_address: int, count: int, log_errors: bool = True) -> Optional[list]:
        """Read input registers with error handling.

        Args:
            start_address: First register address to read
            count: Number of registers to read
            log_errors: If False, downgrade Modbus errors to DEBUG (for optional ranges expected to fail on some models)
        """
        self._enforce_read_interval()
        self._last_read_error_kind = None

        if self._shared_conn is not None:
            registers = self._shared_conn.read_input_registers(start_address, count, self.slave_id)
            # The hub classifies *why* the read came back empty; the optional-register
            # backoff needs that to tell a dead socket from a register the inverter does
            # not answer (see _note_optional_failure_kind).
            self._last_read_error_kind = self._shared_conn.last_error_kind
            # This used to return directly, bypassing the failure counters below — so
            # _consecutive_read_failures never moved for any TCP entry and the adaptive
            # backoff could not engage for them at all (#367).
            if registers is None:
                self._track_read_failure()
            else:
                self._track_read_success()
            return registers

        try:
            # Try keyword arguments with different parameter names for pymodbus versions
            try:
                # Newer pymodbus uses device_id
                response = self.client.read_input_registers(
                    address=start_address,
                    count=count,
                    device_id=self.slave_id
                )
            except TypeError:
                # Try with 'slave' parameter
                try:
                    response = self.client.read_input_registers(
                        address=start_address, 
                        count=count, 
                        slave=self.slave_id
                    )
                except TypeError:
                    # Try with 'unit' parameter (pymodbus 2.5.x)
                    try:
                        response = self.client.read_input_registers(
                            start_address, 
                            count, 
                            unit=self.slave_id
                        )
                    except TypeError:
                        # Simplest - just address and count
                        response = self.client.read_input_registers(
                            start_address, 
                            count
                        )
            
            # Handle different pymodbus versions for error checking
            if hasattr(response, 'isError'):
                if response.isError():
                    # An ExceptionResponse carries the inverter's exception code: it
                    # answered. Anything else here is no reply (#515).
                    self._last_read_outcome = (
                        'exception' if getattr(response, 'exception_code', None) is not None
                        else 'silent')
                    _log = logger.warning if log_errors else logger.debug
                    _log(f"Modbus error reading input registers {start_address}-{start_address+count-1}: {response}")
                    self._last_read_error_kind = ERROR_KIND_NO_RESPONSE
                    self._track_read_failure()
                    return None
            elif hasattr(response, 'is_error') and callable(response.is_error):
                if response.is_error():
                    # An ExceptionResponse carries the inverter's exception code: it
                    # answered. Anything else here is no reply (#515).
                    self._last_read_outcome = (
                        'exception' if getattr(response, 'exception_code', None) is not None
                        else 'silent')
                    _log = logger.warning if log_errors else logger.debug
                    _log(f"Modbus error reading input registers {start_address}-{start_address+count-1}: {response}")
                    self._last_read_error_kind = ERROR_KIND_NO_RESPONSE
                    self._track_read_failure()
                    return None

            if hasattr(response, 'registers'):
                registers = response.registers
                if not registers:
                    logger.warning(
                        "Inverter returned empty register list for %d-%d "
                        "(adapter online but inverter not responding — likely night-time sleep)",
                        start_address, start_address + count - 1
                    )
                    self._last_read_error_kind = ERROR_KIND_NO_RESPONSE
                    self._last_read_outcome = 'silent'
                    self._track_read_failure()
                    return None
                if len(registers) < count:
                    logger.warning(
                        "Inverter returned only %d of %d requested registers at %d — treating as failure",
                        len(registers), count, start_address
                    )
                    self._last_read_error_kind = ERROR_KIND_NO_RESPONSE
                    self._last_read_outcome = 'silent'
                    self._track_read_failure()
                    return None
                logger.debug("Successfully read %d registers from %d", len(registers), start_address)
                self._last_read_outcome = 'data'
                self._track_read_success()
                return registers

            logger.warning(f"Unknown response type: {type(response)}, response: {response}")
            self._last_read_error_kind = ERROR_KIND_NO_RESPONSE
            self._last_read_outcome = 'silent'
            self._track_read_failure()
            return None

        except Exception as e:
            logger.debug(f"Exception reading input registers: {e}")
            self._last_read_outcome = 'silent'  # pymodbus raises on no reply (#515)
            self._last_read_error_kind = ERROR_KIND_LINK
            self._track_read_failure()
            return None
    
    def read_holding_registers(self, start_address: int, count: int) -> Optional[list]:
        """Read registers, holding the bus for the transaction (#398)."""
        with self._bus("read"):
            if self._attempt_given_up():
                return None  # this attempt has been given up (#515): no bus traffic
            self._last_read_outcome = None
            registers = self._read_holding_registers_locked(start_address, count)
            self._note_attempt_outcome(start_address, 'holding')
        return registers

    def _read_holding_registers_locked(self, start_address: int, count: int) -> Optional[list]:
        """Read holding registers with error handling and slave_id compatibility fallback."""
        self._enforce_read_interval()
        self._last_read_error_kind = None

        if self._shared_conn is not None:
            registers = self._shared_conn.read_holding_registers(start_address, count, self.slave_id)
            self._last_read_error_kind = self._shared_conn.last_error_kind
            # Same bypass as read_input_registers above (#367).
            if registers is None:
                self._track_read_failure()
            else:
                self._track_read_success()
            return registers

        try:
            try:
                response = self.client.read_holding_registers(address=start_address, count=count, device_id=self.slave_id)
            except TypeError:
                try:
                    response = self.client.read_holding_registers(address=start_address, count=count, slave=self.slave_id)
                except TypeError:
                    try:
                        response = self.client.read_holding_registers(address=start_address, count=count, unit=self.slave_id)
                    except TypeError:
                        response = self.client.read_holding_registers(address=start_address, count=count)
            if hasattr(response, "isError") and callable(response.isError) and response.isError():
                # Same classification as the input path (#515): an exception code means
                # the inverter answered.
                self._last_read_outcome = (
                    'exception' if getattr(response, 'exception_code', None) is not None
                    else 'silent')
                logger.debug("Modbus error reading holding registers %d-%d: %r", start_address, start_address + count - 1, response)
                self._last_read_error_kind = ERROR_KIND_NO_RESPONSE
                self._track_read_failure()
                return None
            if hasattr(response, "registers"):
                self._last_read_outcome = 'data'
                self._track_read_success()
                return response.registers
            logger.debug("Unexpected response type from read_holding_registers(%d, %d): %r", start_address, count, response)
            self._last_read_outcome = 'silent'
            self._last_read_error_kind = ERROR_KIND_NO_RESPONSE
            self._track_read_failure()
            return None
        except Exception as e:
            self._last_read_outcome = 'silent'  # pymodbus raises on no reply (#515)
            logger.debug("Exception reading holding registers %d-%d: %s", start_address, start_address + count - 1, e)
            self._last_read_error_kind = ERROR_KIND_LINK
            self._track_read_failure()
            return None

    def _validate_spf_battery_power_sign(self, battery_power: float, data: 'GrowattData') -> float:
        """
        Validate and correct battery power sign for SPF off-grid inverters.

        SPF intermittently reports the battery power register with wrong sign during
        PV charging. The inverter_status code is a reliable indicator of the actual
        operational mode and is used to detect and correct sign errors.

        Note: battery_current cannot be used here - SPF hardware only measures
        current during AC charging (register 68 returns 0 during PV charging or
        discharging), which is exactly when this bug manifests.

        Only applies when abs(battery_power) > 10W to avoid correcting near-zero noise.
        Only called when offgrid_protocol=True (SPF models only).

        SPF status codes:
          5=PV Charge, 6=AC Charge, 7=Combine Charge, 8=Combine Charge+Bypass,
          9=PV Charge+Bypass, 10=AC Charge+Bypass → battery_power must be positive
          2=Discharge → battery_power must be negative
          29=Battery+Grid Load, 30=PV+Battery+Grid Load → battery_power must be negative.
            An SPE 8000 ES reports the register with the opposite sign to the one the SPE
            profile was built from, so in these two states every discharge was published
            as charge power and a Riemann sum on it counted discharge as energy in.
          0,1,3,4,11,12 → skipped (ambiguous or no meaningful correction)
        """
        MIN_POWER_THRESHOLD = 10.0  # W - avoid correcting near-zero noise

        if abs(battery_power) < MIN_POWER_THRESHOLD:
            return battery_power

        status = int(data.status)

        # Charging states: battery is receiving power — sign must be positive
        CHARGING_STATES = {5, 6, 7, 8, 9, 10}
        # Discharging states: battery is supplying power — sign must be negative
        DISCHARGING_STATES = {2, 29, 30}
        # Status 0,1,3,4,11 are standby/fault/bypass — skip correction

        if status in CHARGING_STATES and battery_power < 0:
            pv_power = getattr(data, 'pv1_power', 0.0) + getattr(data, 'pv2_power', 0.0)
            logger.warning(
                f"[SPF sign correction] Status {status} indicates charging but "
                f"battery_power={battery_power:.1f}W is negative — correcting to "
                f"{-battery_power:.1f}W (PV={pv_power:.0f}W) [issue #174]"
            )
            return -battery_power

        if status in DISCHARGING_STATES and battery_power > 0:
            # 29/30 at debug (#505): an SPE 8000 ES sits in them most of the day with the
            # register's sign reversed, so this fires on nearly every poll as routine. At
            # warning it lands in Home Assistant's error log looking like a fault, the
            # reason status 12 moved to debug (#384).
            logger.log(
                logging.DEBUG if status in (29, 30) else logging.WARNING,
                "[SPF sign correction] Status %s indicates discharging but "
                "battery_power=%.1fW is positive — correcting to %.1fW [issue #174]",
                status, battery_power, -battery_power,
            )
            return -battery_power

        # Status 12 (PV Charge+Discharge): hardware sign is unreliable in this settled
        # off-grid state. Resolve direction from power balance: PV >> load means the
        # battery must be net charging; load >> PV means the battery must be net discharging.
        # A 200 W margin avoids flip-flopping when PV ≈ load.  Issue #345.
        #
        # Logged at debug, not warning. This is expected behaviour firing many times a day
        # on an off-grid inverter in normal operation, and at warning level it lands in Home
        # Assistant's error log looking like a fault — one reporter raised it twice as "this
        # error" while chasing something unrelated. A routine correction that is working as
        # designed should not train users to report it (#384).
        if status == 12:
            pv_power = getattr(data, 'pv1_power', 0.0) + getattr(data, 'pv2_power', 0.0)
            load_power = getattr(data, 'ac_power', 0.0)
            BALANCE_MARGIN = 200.0
            if pv_power > load_power + BALANCE_MARGIN and battery_power < 0:
                logger.debug(
                    "[SPF sign correction] Status 12 (PV Charge+Discharge): PV=%.0fW >> "
                    "Load=%.0fW — battery is net charging, correcting %.1fW to %.1fW [issue #345]",
                    pv_power, load_power, battery_power, -battery_power,
                )
                return -battery_power
            if load_power > pv_power + BALANCE_MARGIN and battery_power > 0:
                logger.debug(
                    "[SPF sign correction] Status 12 (PV Charge+Discharge): Load=%.0fW >> "
                    "PV=%.0fW — battery is net discharging, correcting %.1fW to %.1fW [issue #345]",
                    load_power, pv_power, battery_power, -battery_power,
                )
                return -battery_power

        return battery_power

    # Battery temperature scale detection (#397).
    #
    # A raw value of 100 or more can only come from a tenths device: it would mean 100 C
    # or hotter read as whole degrees, which no battery reaches. Seeing one proves the
    # documented scale is right and ends the question for this connection.
    _TEMP_TENTHS_PROOF_RAW = 100

    # The window in which a reading is implausible as tenths but ordinary as whole
    # degrees: raw 15-45 is 1.5-4.5 C on the documented scale. A battery that is actively
    # charging or discharging does not sit there, and 15-45 C is unremarkable.
    #
    # Deliberately narrow. Widening it to raw 50 would misread a spec-compliant inverter
    # at 5.0 C as 50 C - the exact failure of the "three digits means tenths" rule that
    # was proposed, which breaks in cold weather and nowhere else.
    _TEMP_WHOLE_DEGREE_RAW_MIN = 15
    _TEMP_WHOLE_DEGREE_RAW_MAX = 45
    _TEMP_IMPLAUSIBLE_AS_TENTHS_C = 5.0

    def _resolve_battery_temp_scale(self, register: int, scaled_value: float) -> float:
        """Correct battery temperature on firmware that reports whole degrees.

        V1.39 specifies register 1040 as 0.1 C and most hardware follows it: 24.0 C
        arrives as 240. An SPH3600 reports whole degrees instead - 25 for 25 C - which the
        documented scale renders as 2.5 C. Confirmed on that unit against an independent
        BMS temperature register reading the same 25, and against a thermal camera (#397).

        The two cases are genuinely ambiguous from a single reading: raw 25 is 25 C on one
        firmware and 2.5 C on the other. So this corrects only where the documented scale
        yields a value a working battery could not hold, and stops correcting for good the
        moment the device proves itself spec-compliant.

        Biased towards leaving the reading alone. The spec says tenths, exactly one unit is
        known to disagree, and reporting a wrong-but-plausible temperature is worse than
        reporting a right-but-odd one.
        """
        if scaled_value is None:
            return scaled_value

        definition = self.register_map.get('input_registers', {}).get(register, {})
        scale = definition.get('scale', 1)
        if scale == 1:
            return scaled_value  # nothing to undo

        raw = round(scaled_value / scale)

        # Proof of a tenths device. Latch it and never intervene again on this connection,
        # so a cold morning later in the session cannot undo the conclusion.
        if raw >= self._TEMP_TENTHS_PROOF_RAW:
            if not self._battery_temp_scale_confirmed:
                self._battery_temp_scale_confirmed = True
                logger.debug(
                    "[TEMP] Register %d reports the documented tenths scale (raw %d); "
                    "no correction will be applied on this connection.", register, raw,
                )
            return scaled_value

        if self._battery_temp_scale_confirmed:
            return scaled_value

        if (
            self._TEMP_WHOLE_DEGREE_RAW_MIN <= raw <= self._TEMP_WHOLE_DEGREE_RAW_MAX
            and scaled_value < self._TEMP_IMPLAUSIBLE_AS_TENTHS_C
        ):
            if not self._battery_temp_whole_degrees:
                self._battery_temp_whole_degrees = True
                logger.info(
                    "[TEMP] Battery temperature register %d appears to report whole "
                    "degrees on this firmware rather than the documented tenths: raw %d "
                    "reads as %.1f C, which a working battery would not hold. Reporting "
                    "%d C. If this is wrong, say so on issue #397.",
                    register, raw, scaled_value, raw,
                )
            return float(raw)

        return scaled_value

    @staticmethod
    def _candidates_agree(values: list) -> bool:
        """Do these candidate readings describe the same quantity?

        A single candidate agrees with itself. Several agree when they point the same way
        and are the same size; disagreement means at least one of them is not the register
        we think it is, and none of them can be trusted to validate anything.

        **A register sitting at zero is not disagreeing - it is not reporting.** That
        distinction is the whole of #430. On a WIT 4-15kW under a 35 A discharge the three
        candidates read:

            reg 31215 (VPP)  -0.1 A     never carries current on this model
            reg 3170  (3k)    0.0 A     never carries current on this model
            reg 8035  (base) 34.1 A     the real reading, and the one selected

        Counting the two dead registers as dissent made the candidates *permanently*
        disagree while discharging, so the scale detector was blocked on every poll for the
        life of the connection and the documented scale stood - which is wrong on that unit.
        Battery power published a tenth of the truth, ~180 W against a measured ~1.8 kW.

        Dropping them keeps #406 caught, which is the case this guard was built for. That
        reporter's candidates were -0.1 A, 6.3 A and -4.3 A: discard the near-zero one and
        6.3 against -4.3 still point opposite ways, so they still disagree and no scale is
        inferred from them.

        Genuine conflict is two registers each claiming a real current and contradicting
        each other. Silence from a register that does not implement the address is not
        evidence about the one that does.
        """
        live = [v for v in values if abs(v) > _BATTERY_CURRENT_SILENT_A]
        if len(live) <= 1:
            # Nothing left to contradict. Detection is still gated on real load by
            # _BATTERY_SCALE_MIN_POWER_W, so an idle battery cannot latch a scale here.
            return True
        if not (all(v > 0 for v in live) or all(v < 0 for v in live)):
            return False
        mags = [abs(v) for v in live]
        lo, hi = min(mags), max(mags)
        if hi - lo <= 0.5:            # same size to within half an amp
            return True
        return hi <= lo * 2.0         # or at least the same order of magnitude

    def _detect_battery_power_scale(self, voltage: float, current: float, power_register_value: int) -> Optional[float]:
        """
        Auto-detect correct battery power scale using V×I validation.

        WIT inverters have firmware variants - some use 0.1W scale (VPP spec), some use 1.0W.
        This method validates which scale is correct by comparing V×I with register reading.

        Args:
            voltage: Battery voltage in volts
            current: Battery current in amps (absolute value)
            power_register_value: Raw 32-bit power register value

        Returns:
            Detected scale (0.1 or 1.0), or None if detection uncertain
        """
        # Nothing is in dispute until this poll's arithmetic says so.
        self._battery_power_scale_disputed = False

        # Skip detection if already validated
        if self._battery_power_scale_validated:
            return self._battery_power_scale_override

        # Refuse to decide when the inputs are untrustworthy.
        #
        # This check compares the power register against voltage x current. That is only
        # meaningful if the current is right, and on some WIT hardware several registers
        # claim to be battery current while disagreeing by orders of magnitude. One
        # reporter's inverter offered -0.1 A, 6.3 A and -4.3 A simultaneously; the largest
        # was selected, the expected power came out roughly ten times too high, the 1.0
        # scale was chosen to match it, and the decision then latched for the session -
        # producing 40 kW readings on a 6.5 kW battery (#406).
        #
        # The three-sample consistency check did not catch it, because the current was
        # consistently wrong rather than noisy. Consistency is not accuracy.
        #
        # So when the candidates do not agree, no decision is made and the profile's
        # scale stands. That scale comes from the VPP specification, and the commit that
        # restored it (v0.1.8) recorded it as correct for 95%+ of WIT inverters, so it is
        # the right thing to fall back to rather than a guess built on a bad input.
        if not getattr(self, '_battery_current_candidates_agree', True):
            if not self._battery_power_scale_input_warned:
                self._battery_power_scale_input_warned = True
                logger.info(
                    "[SCALE] Not auto-detecting the battery power scale: the battery "
                    "current registers disagree, so voltage x current cannot validate it. "
                    "Using the profile's documented scale instead (#406)."
                )
            return None

        # Calculate expected power from V×I
        expected_power = abs(voltage * current)

        # Skip detection unless the battery is genuinely working.
        #
        # The threshold was 50 W, which is far too low to tell a 10x scale error apart from
        # a bad current reading. A reporter upgraded while his battery was full and his
        # house ran on PV alone: with almost no current flowing, detection fired at 144 W,
        # chose the wrong scale and latched it, giving 40 kW readings on a 6.5 kW battery.
        # Rebooting later while the battery was actually working produced the right scale
        # immediately - his own test, and the clearest evidence for this threshold (#406).
        #
        # At real load the current registers agree and the comparison means something. Near
        # idle they do not, and the arithmetic amplifies whichever one is wrong.
        if expected_power < _BATTERY_SCALE_MIN_POWER_W:
            return None

        # Test both possible scales
        power_with_0_1_scale = abs(power_register_value) * 0.1
        power_with_1_0_scale = abs(power_register_value) * 1.0

        # Calculate relative errors
        error_0_1 = abs(power_with_0_1_scale - expected_power) / expected_power if expected_power > 0 else 1.0
        error_1_0 = abs(power_with_1_0_scale - expected_power) / expected_power if expected_power > 0 else 1.0

        # Determine which scale is better (allow 20% tolerance for measurement variation)
        detected_scale = None
        if error_0_1 < 0.20 and error_0_1 < error_1_0:
            detected_scale = 0.1
        elif error_1_0 < 0.20 and error_1_0 < error_0_1:
            detected_scale = 1.0

        # Store sample for validation
        if detected_scale is not None:
            # Does this poll contradict the scale currently in force?
            #
            # The three-sample rule protects against *latching* a wrong scale; it was never
            # meant to make us publish a number we have this moment measured to be a factor
            # of ten out. A WIT reporter watched exactly that: at 12:25:19 the first poll of
            # a session read 230 W where voltage x current said 2310 W, because the override
            # had not committed yet and the profile's documented 0.1 stood (#434).
            #
            # Recorded rather than acted on here - the decode withholds the reading. That is
            # the trade this project takes everywhere: an unknown leaves a visible gap, a
            # plausible-looking number goes into long-term statistics and cannot be told
            # apart from a real one afterwards.
            #
            # Deliberately NOT "withhold until validated". Detection cannot run at all when
            # the current candidates disagree (#406) or below the load gate, so a blanket
            # rule would leave those owners with no battery power sensor for ever. This
            # fires only when there is positive evidence of a contradiction.
            in_force = self._battery_power_scale_override
            if in_force is None:
                in_force = self._documented_battery_power_scale()
            if in_force is not None and detected_scale != in_force:
                self._battery_power_scale_disputed = True

            self._battery_power_scale_samples.append(detected_scale)

            # Validate after collecting 3 consistent samples
            if len(self._battery_power_scale_samples) >= 3:
                # Check if samples are consistent
                if all(s == detected_scale for s in self._battery_power_scale_samples[-3:]):
                    self._battery_power_scale_override = detected_scale
                    self._battery_power_scale_validated = True
                    self._battery_power_scale_disputed = False
                    self._battery_power_scale_restored = False
                    logger.info(
                        f"WIT Battery Power Scale Auto-Detected: {detected_scale}W "
                        f"(V={voltage:.1f}V, I={current:.1f}A, Expected={expected_power:.0f}W, "
                        f"With 0.1={power_with_0_1_scale:.0f}W, With 1.0={power_with_1_0_scale:.0f}W)"
                    )
                    return detected_scale

        return None

    @staticmethod
    def _signed_pair_words_look_corrupted(high_value: int) -> bool:
        """Does this SIGNED pair's high word sit in neither extreme band? (#447)

        Real values cluster at both ends - near 0x0000 going up, near 0xFFFF going down.
        A value that landed in the wrong half puts a mid-range number there instead.
        """
        return not (high_value <= _SIGNED_PAIR_HIGH_WORD_BAND
                    or high_value >= 0xFFFF - _SIGNED_PAIR_HIGH_WORD_BAND)

    @staticmethod
    def _pair_words_look_corrupted(high_value: int, low_value: int) -> bool:
        """Does this 32-bit pair have the word-level corruption shape? (#446)

        A correct reading below 6553.6 W has a high word of 0. These have a small integer
        there and a low word jammed against 0x0000 or 0xFFFF, which is what a value landing
        in the wrong half of the pair looks like.
        """
        if high_value == 0 or high_value > _PAIR_HIGH_WORD_MAX_FOR_CORRUPTION:
            return False
        return (low_value <= _PAIR_WORD_LOW_END_MARGIN
                or low_value >= 0xFFFF - _PAIR_WORD_HIGH_END_MARGIN)

    def _documented_battery_power_scale(self) -> Optional[float]:
        """The `combined_scale` the profile declares for battery power, or None.

        This is what the decode applies when no override is in force, so it is the figure a
        detected scale has to be compared against to know whether anything is in dispute.

        Advisory only, and returns None rather than raising if the map cannot be reached:
        the caller's fallback is "nothing is in dispute", which leaves the existing
        behaviour exactly as it was. A lookup that exists to make the reading *more*
        careful must not be able to break the reading itself.
        """
        try:
            addr = self._find_register_by_name_with_fallback('battery_power_low')
            if addr is None:
                return None
            register_map = getattr(self, 'register_map', None) or {}
            info = (register_map.get('input_registers', {}).get(addr)
                    or register_map.get('holding_registers', {}).get(addr))
            if not info:
                return None
            scale = info.get('combined_scale')
            return float(scale) if isinstance(scale, (int, float)) else None
        except Exception:  # pragma: no cover - defensive, see docstring
            return None

    # ------------------------------------------------------------------
    # Carrying a validated scale across the life of this object (#434)
    #
    # The override is instance state, and a WIT owner's gateway drops idle connections.
    # Something rebuilds the client around those drops - the trigger is still unidentified -
    # and a fresh object starts at None, so the documented 0.1 stands again. Above the
    # detector's 500 W gate that self-heals within about three polls; below it detection
    # cannot run, so the tenth persists until load rises. Overnight it never does, which is
    # the whole of #434: not "it latched the wrong scale" but "it lost the right one and
    # could not re-earn it while gated".
    #
    # So the coordinator persists a validated scale and hands it back here on the next
    # setup. Two constraints, both from #406, where a bad detection at low load latched a
    # wrong scale and produced 40 kW readings on a 6.5 kW battery:
    #
    #   * only a scale that passed the full validation is ever stored - never a restored
    #     one, or a mistake would copy itself forward for ever
    #   * a restored scale does not mark detection complete, so the detector keeps
    #     watching and overwrites it the moment real load contradicts it
    # ------------------------------------------------------------------

    @property
    def validated_battery_power_scale(self) -> Optional[float]:
        """The scale this session detected and confirmed, or None. Safe to persist."""
        if self._battery_power_scale_validated:
            return self._battery_power_scale_override
        return None

    def _battery_scale_detection_applies(self) -> bool:
        """False when the profile's battery power scale is confirmed on hardware.

        The V x I detector exists for WIT firmware that disagrees with the specification
        (#75). It runs on whatever voltage and current the profile provides, and where the
        current register is wrong it latches a wrong scale: a MIN 4200TL-XH2 read -90.9 A
        at 397 V, and showed battery power ten times too high from then on (#488). Where
        the documented scale has been checked against the hardware, nothing at runtime
        should override it - and a scale persisted from an earlier session must not either.
        """
        register_map = getattr(self, 'register_map', None)
        if not isinstance(register_map, dict):
            return True
        if register_map.get('battery_power_scale_confirmed', False):
            return False
        # A negative documented scale carries the sign convention as well as the
        # magnitude: SPF and SPE report discharge as positive, and -0.1 flips it. The
        # detector only knows 0.1 and 1.0, and an override replaces combined_scale
        # outright, so applying one there loses the sign - and a 1.0 also multiplies by
        # ten. An SPE 8000-12000 ES showed a 350 W discharge as 3.2 kW of charging from a
        # stored 1.0 (#530). Comparing a detected 0.1 against -0.1 would also mark every
        # poll as disputed and withhold the reading.
        documented = self._documented_battery_power_scale()
        if documented is not None and documented < 0:
            return False
        return True

    def restore_battery_power_scale(self, scale: float) -> None:
        """Adopt a previously validated scale without treating detection as finished."""
        if scale not in (0.1, 1.0):
            logger.debug("[SCALE] Ignoring restored battery power scale %r", scale)
            return
        if not self._battery_scale_detection_applies():
            logger.info(
                "[SCALE] Ignoring a stored battery power scale of %sW: this profile's "
                "documented scale is confirmed on hardware or carries the sign "
                "(#488, #530).", scale,
            )
            return
        self._battery_power_scale_override = scale
        self._battery_power_scale_restored = True
        self._battery_power_scale_validated = False
        logger.info(
            "[SCALE] Restored the battery power scale of %sW confirmed in an earlier "
            "session. Detection stays active and will correct it if real load disagrees.",
            scale,
        )

    # Plausible mains for the SPA fallback below: 100-280 V covers 120 V and 230 V grids
    # with margin; frequency 45-65 Hz covers 50 and 60 Hz.
    _SPA_FALLBACK_LIMITS = {
        'ac_voltage': ('ac_voltage_bms_block', 100.0, 280.0),
        'ac_frequency': ('ac_frequency_bms_block', 45.0, 65.0),
    }

    def _spa_ac_fallback(self, data: "GrowattData") -> None:
        """SPA: use 1105/1113 only when 2038/2037 were not read and they look like mains.

        The protocol puts BMS fields at 1105/1113, and on one SPA firmware they read 2.56 V
        and 32.39 Hz (#510). On another they read 215.75 V and 49.86-50.00 Hz (#249). That
        earlier firmware's 2000 range has never been read, so it is unknown whether it
        answers there; this keeps its readings if it does not, and never publishes the
        #510 values. No-op for profiles without the *_bms_block names.
        """
        for field_name, (alt_name, lo, hi) in self._SPA_FALLBACK_LIMITS.items():
            if field_name not in data.unread_fields:
                continue
            alt_addr = self._find_register_by_name(alt_name)
            if not alt_addr:
                continue
            value = self._get_register_value(alt_addr)
            if value is None or not (lo <= value <= hi):
                continue
            setattr(data, field_name, value)
            data.unread_fields.discard(field_name)

    def _read_bms_cell_temps(self, data: "GrowattData") -> None:
        """BMS average and maximum cell temperature, MOD TL3-XH/HU input 3191-3192 (#517).

        With the battery idle at minimum SOC the BMS sleeps and the whole block 3189-3195
        reads 0. Both temperatures reading exactly 0 is that, not a pack at 0.0 °C - the
        maximum is the warmest cell - so both are reported unknown rather than 0 °C.

        The WIT 4-15K maps the average alone (#517): its maximum held a stale value. There
        a lone 0 is treated the same way, since nothing else distinguishes a sleeping BMS.
        """
        fields = tuple(f for f in ('bms_cell_temp_avg', 'bms_cell_temp_max', 'bms_cell_temp_min')
                       if self._find_register_by_name(f) is not None)
        if not fields:
            return
        for field in fields:
            self._set_from_register(data, field, self._find_register_by_name(field))
        if (not set(fields) & data.unread_fields
                and all(getattr(data, f) == 0 for f in fields)):
            data.unread_fields.update(fields)

    def _set_from_register(self, data: "GrowattData", field_name: str, address: int) -> None:
        """Assign a decoded register to a field, or record that it could not be read.

        Replaces `data.x = self._get_register_value(addr) or 0.0`, which could not tell a
        genuine zero from a failed read and published both as zero (#384).
        """
        value = self._get_register_value(address)
        if value is None:
            data.unread_fields.add(field_name)
            logger.debug(
                "[%s] %s: register %d not read this poll — reporting unknown rather than 0",
                self.register_map.get('name', '?'), field_name, address,
            )
            return
        setattr(data, field_name, value)

    # Raw values at or above this from PVISO (input 200) are a not-measured sentinel, not
    # an insulation resistance.
    #
    # Two unrelated inverters both report exactly 65530 - 0xFFFA, or -6 signed. Growatt's
    # own app displays the same 65530 rather than a resistance, so it is what the inverter
    # sends and not a decode error at either end. 65 MOhm is not a measurement.
    #
    # The threshold covers 0xFFFA-0xFFFF, the usual all-ones family of "no value" codes.
    # The highest reading anyone has seen that behaves like a real measurement is 41077
    # kOhm, well clear of it, and readings between scans move the way a measurement does
    # (15489 -> 41077 on the same device).
    #
    # Withheld rather than published: a falling insulation resistance is how you find water
    # in a connector, so a fixed 65530 that looks like a healthy array is worse than no
    # sensor at all (#404).
    PV_ISO_NOT_MEASURED_MIN = 65530.0

    # Generator charge current (holding 83) at or above this is the same all-ones family of
    # "not supported" codes, not a current.
    #
    # An SPF 5000 ES reads exactly 65535 there — it has no generator charge setting, and
    # ShinePhone does not offer one on that model. Published raw it filled a writable number
    # entity with 65535, which invites someone to correct it to a sensible figure and write
    # a value the inverter does not have a register for. The profile's own ceiling is 80 A,
    # so nothing legitimate comes near this (#444).
    GEN_CHARGE_CURRENT_NOT_SUPPORTED = 65530

    # Deficit, in watts, that AC output must exceed before a PV reading of zero is treated
    # as impossible. Matches the margin the SPF sign correction uses for the same kind of
    # power-balance reasoning (#345), so the two agree about what counts as significant.
    PV_ZERO_BALANCE_MARGIN = 200.0

    # Headroom for the AC-charge check below. AC charge is metered on the grid side and
    # battery charge on the battery side, so conversion loss lets the first run a little
    # ahead of the second - never by a quarter, and never by a whole kilowatt-hour.
    AC_CHARGE_HEADROOM_FACTOR = 1.25
    AC_CHARGE_HEADROOM_KWH = 1.0

    def _withhold_impossible_ac_charge(self, data: "GrowattData") -> None:
        """Withhold an AC charge counter that exceeds the battery's own charge counter.

        Energy charged from the grid into the battery is part of all energy charged into it,
        so AC charge can never meaningfully exceed battery charge. Protocol V1.39 gives input
        112-115 two meanings, and SPH reads them as AC charge energy, confirmed on an SPH
        3000-6000 (#390). An SPM 6000TL-HU uses the other meaning: 114 holds the inverter's
        60 s start delay, so AC Charge Energy Total decoded as 393,216 kWh against a battery
        charge total of 1.2 kWh, on a system that never charges from the grid (#463).

        A test of the reading rather than of the model, so the units where 112-115 really
        are the counter keep it, and nobody has to guess which side of the protocol's column
        a given firmware falls on.
        """
        unread = data.unread_fields
        for ac_attr, battery_attr in (
            ("ac_charge_energy_today", "charge_energy_today"),
            ("ac_charge_energy_total", "charge_energy_total"),
        ):
            if ac_attr in unread or battery_attr in unread:
                continue
            ac_value = getattr(data, ac_attr, 0) or 0
            battery_value = getattr(data, battery_attr, 0) or 0
            if battery_value <= 0:
                continue  # nothing to compare against
            limit = battery_value * self.AC_CHARGE_HEADROOM_FACTOR + self.AC_CHARGE_HEADROOM_KWH
            if ac_value > limit:
                unread.add(ac_attr)
                if not self._ac_charge_impossible_logged:
                    self._ac_charge_impossible_logged = True
                    logger.info(
                        "[%s] %s reads %.1f kWh, more than the battery has been charged in "
                        "total (%s = %.1f kWh). The registers behind it do not hold AC charge "
                        "energy on this inverter, so it is reported as unknown (#463). Not "
                        "logged again this session.",
                        self.register_map.get('name', '?'), ac_attr, ac_value,
                        battery_attr, battery_value,
                    )

    def _suppress_impossible_pv_zero(self, data: "GrowattData") -> None:
        """Withhold a PV reading of zero the inverter's own registers contradict (#384).

        An off-grid SPF intermittently reports 0 in its PV registers while still producing.
        This is not a failed read — the block arrives complete, the registers are present,
        and their contents are zero. A reporter's poll showed 1,907 W of AC output with the
        battery supplying only 329 W, no grid, no generator, and PV reading 0. The missing
        ~1,578 W had nowhere to come from but the panels.

        We cannot recover the real figure; it is not in the response. But publishing zero
        writes a fabricated measurement into long-term statistics that can never afterwards
        be told from a genuine one, and it misleads the sign correction above, which reads a
        false PV=0 against a real load and concludes the battery must be discharging.

        So the field is marked unread and the sensor reports unknown — the same treatment a
        failed read gets, for the same reason: a gap is honest about what we know.

        Deliberately narrow, because the cost of a false positive is suppressing a genuine
        zero:

        * off-grid profiles only — this is where the behaviour is observed, and where the
          power balance is simple enough to be conclusive
        * every alternative source must read zero. An SPF has an AC input and a generator
          input; if either is supplying the load then PV need not be
        * the shortfall must exceed PV_ZERO_BALANCE_MARGIN, so a battery covering the load
          on its own never trips it
        * PV must read exactly zero. A low-but-nonzero reading may be real curtailment
        """
        if not self.register_map.get('offgrid_protocol', False):
            return
        if data.pv_total_power != 0:
            return

        ac_output = float(getattr(data, 'ac_power', 0.0) or 0.0)
        if ac_output <= 0:
            return  # nothing being produced — zero PV is entirely plausible

        # Anything else that could be supplying the load. Each is a real register on SPF,
        # and any of them being non-zero makes the balance inconclusive rather than wrong.
        from_elsewhere = (
            float(getattr(data, 'discharge_power', 0.0) or 0.0)
            + float(getattr(data, 'ac_input_power', 0.0) or 0.0)
            + float(getattr(data, 'generator_power', 0.0) or 0.0)
        )

        shortfall = ac_output - from_elsewhere
        if shortfall <= self.PV_ZERO_BALANCE_MARGIN:
            return

        for field in ('pv_total_power', 'pv1_power', 'pv2_power', 'pv3_power', 'pv4_power'):
            data.unread_fields.add(field)

        # Warn once per session, then debug.
        #
        # The condition is worth knowing about - the inverter is contradicting itself, and
        # the reporter found it useful to see the suppression working. But it is a firmware
        # fault we cannot cure, so once you know your unit does it, every further line is
        # noise. The frequency is unbounded: nine in three days on the reporting hardware,
        # but nothing stops a worse-affected inverter doing it on every poll.
        #
        # It also lands in Home Assistant's error log under "originated from a custom
        # integration", and the same reporter twice raised a different routine warning as
        # "this error" on that basis. One line tells them; a thousand tells them the
        # integration is broken.
        #
        # Same shape as the 32-bit underflow warning (#401).
        self._impossible_pv_zero_count += 1
        if self._impossible_pv_zero_count == 1:
            logger.warning(
                "[%s] PV reads 0 W while the inverter reports %.0f W of AC output with only "
                "%.0f W from battery, grid and generator combined — %.0f W is unaccounted "
                "for, so the PV registers cannot be correct. Reporting PV as unknown for "
                "this poll rather than publishing a zero. This is a known firmware fault on "
                "some units; further occurrences are logged at debug level (#384).",
                self.register_map.get('name', '?'), ac_output, from_elsewhere, shortfall,
            )
        else:
            logger.debug(
                "[%s] Impossible PV zero #%d: %.0f W AC output, %.0f W from elsewhere, "
                "%.0f W unaccounted - PV withheld (#384)",
                self.register_map.get('name', '?'), self._impossible_pv_zero_count,
                ac_output, from_elsewhere, shortfall,
            )

    def _inherit_unread(self, data: "GrowattData", target: str, *sources: str) -> bool:
        """Mark a derived field unread when any input it is computed from was not read.

        A calculated value is only as readable as its inputs. Unread inputs keep their 0.0
        default, so the arithmetic still succeeds and produces a confident-looking zero —
        which is the defect `_set_from_register` exists to prevent, reintroduced one step
        downstream (#384).

        Returns True when the target was marked unread, so callers can skip the calculation.
        """
        if any(source in data.unread_fields for source in sources):
            data.unread_fields.add(target)
            return True
        return False

    def _get_register_value(self, address: int) -> Optional[float]:
        """
        Get scaled value from register, handling 32-bit pairs automatically
        """
        reg_info = self.register_map['input_registers'].get(address)
        if not reg_info:
            return None
        
        raw_value = self._register_cache.get(address)
        if raw_value is None:
            return None
        
        # Check if this is part of a 32-bit pair
        pair_addr = reg_info.get('pair')
        if pair_addr is not None:
            # This register is part of a pair
            # Determine if we're HIGH or LOW word
            pair_info = self.register_map['input_registers'].get(pair_addr)
            if not pair_info:
                # Fallback to single register
                scale = reg_info.get('scale', 1)
                return raw_value * scale
            
            # A 32-bit value ALWAYS occupies both registers — the protocol defines
            # UINT32/INT32 as "high word first, low word last", and every 32-bit entry in
            # the register table declares a length of 2. So a partner missing from the
            # cache never means "zero"; it means the read did not complete.
            #
            # Substituting 0 here fabricated values out of data that never arrived. A
            # truncated block that captured the high word but not the low word decoded as
            # (high << 16): a high word of 10000 was published as 65,536,000 W of PV power,
            # and went straight into Home Assistant's long-term statistics (Issue #367).
            #
            # Returning None instead lets the caller treat the value as unread.
            partner_value = self._register_cache.get(pair_addr)
            if partner_value is None:
                logger.debug(
                    "Register %d is a 32-bit pair with %d, but %d was not read — "
                    "returning no value rather than assuming 0",
                    address, pair_addr, pair_addr,
                )
                return None

            # Check which register is HIGH and which is LOW
            if address < pair_addr:
                # Current address is HIGH, pair is LOW
                high_value = raw_value
                low_value = partner_value
                combined_scale = pair_info.get('combined_scale', 1)
            else:
                # Current address is LOW, pair is HIGH
                low_value = raw_value
                high_value = partner_value
                combined_scale = reg_info.get('combined_scale', 1)
            
            # Combine 32-bit value
            combined = (high_value << 16) | low_value

            # Handle signed values if specified
            if reg_info.get('signed') or pair_info.get('signed'):
                # Same word-level corruption as #446, on a pair the unsigned guard cannot
                # test (#447). See _SIGNED_PAIR_HIGH_WORD_BAND for the measured shapes.
                #
                # Never believed, however often it repeats. The band leaves ~107 kW of
                # headroom each way, so a reading in the middle is never real - and an
                # escape hatch here published a +8.5 MW spike on grid power, where the same
                # impossible shape happened to hold for three polls (#446, @AzraelsDisk).
                if self._signed_pair_words_look_corrupted(high_value):
                    name = reg_info.get('name') or pair_info.get('name')
                    _as_signed = (combined - 0x100000000
                                  if combined > 0x7FFFFFFF else combined)
                    if name not in self._pair_shape_warned:
                        self._pair_shape_warned.add(name)
                        logger.warning(
                            "[PAIR SHAPE] %s (registers %d/%d) read HIGH=%d LOW=%d "
                            "(0x%08X), which would publish %s. On a signed pair a real "
                            "reading keeps its high word near 0 or near 65535; this one "
                            "is in between, which is the signature of a value landing "
                            "in the wrong half. Withholding it - no real reading can land "
                            "here, so it is never published (#447). Repeats log at debug.",
                            name, address, pair_addr, high_value, low_value, combined,
                            f"{_as_signed * combined_scale:,.1f}",
                        )
                    else:
                        logger.debug(
                            "[PAIR SHAPE] %s withheld again: HIGH=%d LOW=%d",
                            name, high_value, low_value,
                        )
                    return None

                if combined > 0x7FFFFFFF:  # If sign bit is set
                    combined = combined - 0x100000000
            elif combined > 0x7FFFFFFF:
                # Sign bit set on a pair that is not declared signed: the inverter has
                # written a small negative value and we are reading it as a huge positive
                # one. Around the midnight rollover a daily counter can dip just below
                # zero, and -17 arrives as 4,294,967,279 - which at 0.1 kWh is
                # 429,496,727.9 kWh (#401).
                #
                # Every unsigned 32-bit pair we map is a physical quantity: energy in kWh,
                # power in W or VA, reactive power, charge in Ah, runtime. At the scales
                # involved a genuine value with this bit set would mean something like
                # 214 million kWh or 214 MW, so there is no case where it is real.
                #
                # Withheld rather than converted or clamped. Converting publishes a
                # negative daily energy to a total_increasing sensor; clamping to zero
                # invents a reading. Returning None marks the field unread, so the sensor
                # goes unknown for that poll and recovers on the next one - the same
                # treatment every other untrustworthy reading gets.
                # Two quite different faults land here and they cannot be told apart from
                # one reading:
                #
                #   * the register really is unsigned and the inverter glitched - rare,
                #     transient, nothing to fix (this issue)
                #   * the register is signed and the profile forgot the flag - persistent,
                #     and exactly how AC power shipped as 429,496,471 W in v1.2.1 (#361)
                #
                # Withholding is right for the reader either way; neither garbage nor a
                # wrongly-signed value belongs on a dashboard. But silently withholding
                # would hide the second case, which used to announce itself with an absurd
                # number somebody reported. So: warn once per register per session, naming
                # the value it would have had if signed, then drop to debug. A missing flag
                # shows up on the first negative reading; a rollover glitch costs one line
                # a day rather than one per poll.
                name = reg_info.get('name') or pair_info.get('name')
                if name not in self._underflow_warned:
                    self._underflow_warned.add(name)
                    as_signed = combined - 0x100000000

                    # Say which of the two faults this looks like, rather than assuming.
                    #
                    # The message used to advise "the profile is probably missing 'signed':
                    # True" for every case. That is right for a counter dipping a hair below
                    # zero - -17 arriving as 4,294,967,279 - and badly wrong for a register
                    # the firmware does not implement, which answers with an all-ones
                    # pattern. One reporter read 0xFFED0000 and 0xFFE5FFE5 on per-phase grid
                    # import and concluded the flag was missing, exactly as told. As signed
                    # those are -124 kW and -170 kW on a 10 kW inverter: adding the flag
                    # would have published them (#401).
                    #
                    # A genuine underflow sits just below zero. A sentinel does not.
                    looks_like_sentinel = abs(as_signed) > _UNDERFLOW_PLAUSIBLE_MAGNITUDE
                    if looks_like_sentinel:
                        advice = (
                            "That is too large to be a value dipping below zero, so this "
                            "register is more likely not implemented on this firmware and "
                            "answering with a not-set pattern. Do NOT add 'signed': True - "
                            "it would publish that number. Report it on #401 with the raw "
                            "value if the sensor matters to you."
                        )
                    else:
                        advice = (
                            "If this repeats, the profile is probably missing "
                            "'signed': True for this register (#401)."
                        )

                    logger.warning(
                        "[UNDERFLOW] %s (registers %d/%d) read %d (0x%08X), which has the "
                        "sign bit set on a pair not declared signed. As a signed value that "
                        "is %s. Withholding it. %s",
                        name, address, pair_addr, combined, combined, as_signed, advice,
                    )
                else:
                    logger.debug(
                        "[UNDERFLOW] %s: %d withheld again (signed: %s)",
                        name, combined, combined - 0x100000000,
                    )
                # A poll of a different kind breaks a word-corruption streak - "in a row"
                # has to mean consecutive polls. Left alone, garbage alternating between
                # this and the shape below accumulated into a believed reading (#446).
                self._pair_shape_suspect.pop((address, pair_addr), None)
                return None

            else:
                # An unsigned pair with the sign bit clear. This is where a word-level
                # corruption lands, because it is small enough not to trip the guard above
                # (#446). See _PAIR_WORD_LOW_END_MARGIN / _PAIR_WORD_HIGH_END_MARGIN for
                # the measured signature.
                #
                # Only reached for unsigned pairs: a signed pair legitimately carries
                # 0xFFFF in its high word for small negatives, which is the same shape.
                shape_key = (address, pair_addr)
                if self._pair_words_look_corrupted(high_value, low_value):
                    # Only the SAME high word counts toward belief. A genuine steady
                    # reading near a 65536 boundary keeps its high word (1 for a 6.6 kW
                    # load, 2 for a 13 kW EV charge); garbage does not. Counting any
                    # suspect shape published an SPH-TL3 owner's per-phase import at
                    # 6,022,667 W after three different corrupted reads - high words 19,
                    # 724 and 918 - fed straight into grid import (#446, @AzraelsDisk).
                    prev_seen, prev_high = self._pair_shape_suspect.get(shape_key, (0, None))
                    seen = prev_seen + 1 if prev_high == high_value else 1
                    self._pair_shape_suspect[shape_key] = (seen, high_value)
                    if seen < _PAIR_SHAPE_REPEATS_BEFORE_BELIEVED:
                        name = reg_info.get('name') or pair_info.get('name')
                        if name not in self._pair_shape_warned:
                            self._pair_shape_warned.add(name)
                            logger.warning(
                                "[PAIR SHAPE] %s (registers %d/%d) read HIGH=%d LOW=%d "
                                "(0x%08X), which would publish %s. The high word carries a "
                                "small value where a correct reading has 0, and the low "
                                "word is at one end of its range - the signature of a "
                                "word-level corruption rather than a measurement. "
                                "Withholding it. If the same high word repeats %d polls in "
                                "a row it will be published as genuine (#446). Repeats log "
                                "at debug.",
                                name, address, pair_addr, high_value, low_value, combined,
                                f"{combined * combined_scale:,.1f}",
                                _PAIR_SHAPE_REPEATS_BEFORE_BELIEVED,
                            )
                        else:
                            logger.debug(
                                "[PAIR SHAPE] %s withheld again: HIGH=%d LOW=%d",
                                name, high_value, low_value,
                            )
                        return None
                    logger.debug(
                        "[PAIR SHAPE] %s has held the same shape for %d polls - publishing "
                        "it as a genuine reading",
                        reg_info.get('name') or pair_info.get('name'), seen,
                    )
                else:
                    self._pair_shape_suspect.pop(shape_key, None)

            # WIT Battery Power Scale Override (auto-detected if needed)
            reg_name = reg_info.get('name') or pair_info.get('name')
            if (reg_name in ('battery_power_low', 'battery_power')
                    and self._battery_power_scale_override is not None
                    and self._battery_scale_detection_applies()):
                # Use detected scale instead of profile default
                combined_scale = self._battery_power_scale_override
                logger.debug(f"Applying detected battery power scale override: {combined_scale}W")

            return combined * combined_scale
        
        else:
            # Single register, apply its scale
            scale = reg_info.get('scale', 1)

            # Handle signed 16-bit values if specified
            if reg_info.get('signed'):
                if raw_value > 0x7FFF:  # If sign bit is set in 16-bit value
                    raw_value = raw_value - 0x10000  # Convert to negative

            return raw_value * scale

    def _check_for_orphan_client_socket(self) -> None:
        """Warn if this client has a socket of its own while a hub is in charge (#426).

        Under a shared hub every read and write is routed through the hub's client, and
        `connect()` returns early without opening anything - so `self.client`, which is
        constructed regardless, should never hold a connection. pymodbus sync clients
        auto-connect on their first transaction, so if any path reached this one directly it
        would open a socket the hub does not know about, never closes, and cannot see.

        That would fit what was measured on #426 exactly: two OS connections per logged
        client, one freed by close() and one left behind, accumulating one per reload.

        Stated as a hypothesis under test rather than a finding. Reading the code, the read
        and write paths do branch on `_shared_conn` and return before touching this client -
        so if this never fires, the second socket is inside pymodbus and this rules out a
        whole layer. Warned once per connection either way; it must not become per-poll
        noise on a system that is behaving.
        """
        if self._shared_conn is None or self._orphan_socket_warned:
            return
        client = getattr(self, "client", None)
        if client is None:
            return
        try:
            if not client.is_socket_open():
                return
        except Exception:
            return

        self._orphan_socket_warned = True
        logger.warning(
            "[%s@%s] This client holds its own socket while the shared hub is in charge - "
            "%s. Nothing closes it, and the hub cannot see it. Please report this line on "
            "issue #426.",
            self.register_map.get('name', '?'), self.connection_id,
            _describe_socket(client),
        )

    def read_all_data(self) -> Optional[GrowattData]:
        """Read all relevant data from inverter"""
        self._check_for_orphan_client_socket()

        # A reconnect invalidates the optional-register backoff built up on the previous
        # socket (see _sync_optional_blacklists_with_connection).
        self._sync_optional_blacklists_with_connection()

        data = GrowattData()

        # A fresh attempt: nothing has replied yet and nothing has been given up (#515).
        self._attempt_heard = False
        self._attempt_silent = False

        # Determine register range based on map
        input_regs = self.register_map['input_registers']
        
        # Find min and max addresses to read
        addresses = list(input_regs.keys())
        # Registers marked 'optional_read' are requested one at a time after the main
        # ranges (#530). Folding one into a range would widen a read whose failure can
        # end the whole poll - input 205 on SPF/SPE would add a 125-205 block to the base
        # range, which is fatal there - for a value the unit may simply not have.
        optional_addrs = sorted(a for a, r in input_regs.items() if r.get('optional_read'))
        if optional_addrs:
            addresses = [a for a in addresses if a not in optional_addrs]
        if not addresses:
            logger.error("No input registers defined in map")
            return None
        
        min_addr = min(addresses)
        max_addr = max(addresses)

        logger.debug(f"[{self.register_map['name']}] Register range: {min_addr}-{max_addr} ({len(addresses)} registers defined)")

        # Clear cache
        self._register_cache = {}

        # Per-profile block size limit. When 'max_block_size' is set in the register map,
        # sparse mode is used: only the register addresses defined in the profile are read,
        # grouped into consecutive runs of at most max_block_size. This avoids reading unused
        # gaps and satisfies inverters that reject multi-register reads (e.g. MIC 2500-5500MTL-S).
        # Profiles without 'max_block_size' use the original dense mode (contiguous 0-to-max
        # range reads in 125-register chunks).
        # A user override takes precedence over the profile's own max_block_size, so a
        # marginal RS485 link can be accommodated without changing the profile for everyone
        # on that model (Issue #360).
        _raw_block_size = self._block_size_override or self.register_map.get('max_block_size')
        _sparse_mode = _raw_block_size is not None
        _block_size = int(_raw_block_size) if _sparse_mode else 125

        def _read_sparse(addr_list: list, fatal: bool = False) -> bool:
            """Read only the listed addresses, batching consecutive ones into runs."""
            idx = 0
            while idx < len(addr_list):
                run_start = addr_list[idx]
                run_end = run_start
                j = idx + 1
                while (j < len(addr_list)
                       and addr_list[j] == run_end + 1
                       and (run_end - run_start + 2) <= _block_size):
                    run_end = addr_list[j]
                    j += 1
                count = run_end - run_start + 1
                regs = self.read_input_registers(run_start, count)
                if regs is None:
                    if fatal:
                        logger.error("Failed to read register block (%d-%d)", run_start, run_end)
                        return False
                    logger.warning("Failed to read register block (%d-%d)", run_start, run_end)
                else:
                    for k, value in enumerate(regs):
                        self._register_cache[run_start + k] = value
                idx = j
            return True

        # Determine which ranges we need to read
        # Check if we have registers in different ranges
        # 875-999 is a separate WIT-only range handled below — exclude it from base range
        # to avoid requesting a single oversized read spanning the 0-874 gap up to ~999
        has_base_range = any(0 <= addr < 875 for addr in addresses)
        has_storage_range = any(1000 <= addr < 2000 for addr in addresses)
        # SPA 2000-2124 (#510). The SPA profile mapped this range from v1.5.2 on, but no
        # window here covered it, so it was never requested: every field in it stayed
        # unread. tests/test_input_read_windows.py fails if a profile maps an input address
        # that no window below reads.
        has_2000_range = any(2000 <= addr < 3000 for addr in addresses)
        has_3000_range = any(3000 <= addr < 4000 for addr in addresses)
        has_875_range = any(875 <= addr < 1000 for addr in addresses)
        has_8000_range = any(8000 <= addr < 8200 for addr in addresses)
        has_31000_range = any(31000 <= addr < 32000 for addr in addresses)

        # Is the base range this profile's ONLY source of input data?
        #
        # Same reasoning as _3000_is_primary below (Issue #361). A base-range failure was
        # unconditionally fatal, which is right for MIC/MID-X/WIT/TL3-S where 0-874 is all
        # there is — but wrong for hybrid profiles that also carry 3000+ and 31000+ ranges.
        #
        # MIN_TL_XH_3000_10000_V201 is the case that exposed it: 101 of its 104 input
        # registers live at 3000+/31000+, but three legacy stragglers (91, 92 fallback PV
        # energy and 97 boost_temp) make has_base_range true. On MIN TL-XH2 hardware, which
        # serves only the VPP ranges, the poll died reading 0-97 and never reached the
        # 31000 block that works — every entity unavailable despite live data being there.
        #
        # When other ranges exist, a base failure is now a warning and the poll continues.
        # The empty-cache guard further down still catches "every range failed".
        _base_is_primary = not (has_storage_range or has_2000_range or has_3000_range
                                or has_875_range or has_8000_range or has_31000_range)

        # Read base range (0-N) if needed — size trimmed to profile's actual max address.
        # Excludes 875-999 (WIT range handled separately).
        if has_base_range:
            if _sparse_mode:
                base_addrs = sorted(a for a in addresses if a < 875)
                logger.debug("Reading base range sparse (%d registers, block_size=%d)",
                             len(base_addrs), _block_size)
                if not _read_sparse(base_addrs, fatal=_base_is_primary):
                    return None
            else:
                max_base_addr = max(a for a in addresses if a < 875)
                base_count = max_base_addr + 1
                logger.debug("Reading base range (0-%d, %d registers)", max_base_addr, base_count)
                for chunk_start in range(0, base_count, 125):
                    chunk_count = min(125, base_count - chunk_start)
                    chunk_regs = self.read_input_registers(chunk_start, chunk_count)
                    if chunk_regs is None:
                        if _base_is_primary:
                            logger.error("Failed to read base input register block (%d-%d)",
                                         chunk_start, chunk_start + chunk_count - 1)
                            return None
                        # Other ranges may still carry this profile's data — don't abort.
                        logger.warning(
                            "Failed to read base input register block (%d-%d) — continuing to "
                            "other ranges (this profile also defines 3000+/31000+ registers)",
                            chunk_start, chunk_start + chunk_count - 1
                        )
                        break
                    for i, value in enumerate(chunk_regs):
                        self._register_cache[chunk_start + i] = value

        # Read business storage range (875-999) if needed - WIT/WIS models
        if has_875_range:
            addrs_875 = sorted(a for a in addresses if 875 <= a < 1000)
            if _sparse_mode:
                logger.debug("Reading 875 range sparse (%d registers, block_size=%d)",
                             len(addrs_875), _block_size)
                _read_sparse(addrs_875)
            else:
                min_addr_875 = addrs_875[0]
                max_addr_875 = addrs_875[-1]
                count_875 = max_addr_875 - min_addr_875 + 1
                logger.debug("Reading 875 range (%d-%d, %d registers)", min_addr_875, max_addr_875, count_875)
                for chunk_start in range(min_addr_875, max_addr_875 + 1, 125):
                    chunk_count = min(125, max_addr_875 - chunk_start + 1)
                    registers = self.read_input_registers(chunk_start, chunk_count)
                    if registers is None:
                        logger.warning("Failed to read 875 block (%d-%d)", chunk_start, chunk_start + chunk_count - 1)
                    else:
                        for i, value in enumerate(registers):
                            self._register_cache[chunk_start + i] = value

        # Read storage range (1000-N) if needed — size trimmed to profile's actual max address.
        # Chunked if > 125 registers (defensive — current profiles peak at ~121).
        if has_storage_range:
            if _sparse_mode:
                storage_addrs = sorted(a for a in addresses if 1000 <= a < 2000)
                logger.debug("Reading storage range sparse (%d registers, block_size=%d)",
                             len(storage_addrs), _block_size)
                _read_sparse(storage_addrs)
            else:
                max_storage_addr = max(a for a in addresses if 1000 <= a < 2000)
                storage_count = max_storage_addr - 1000 + 1
                logger.debug("Reading storage range (1000-%d, %d registers)", max_storage_addr, storage_count)
                for chunk_start in range(1000, max_storage_addr + 1, 125):
                    chunk_count = min(125, max_storage_addr - chunk_start + 1)
                    chunk_regs = self.read_input_registers(chunk_start, chunk_count)
                    if chunk_regs is None:
                        logger.warning("Failed to read storage register block (%d-%d)",
                                       chunk_start, chunk_start + chunk_count - 1)
                    else:
                        for i, value in enumerate(chunk_regs):
                            self._register_cache[chunk_start + i] = value

        # Read 2000 range if needed - SPA inverter/AC side (#510). Optional: a failure
        # leaves these fields unread (unknown), and the storage range still carries the
        # battery data.
        if has_2000_range:
            addrs_2000 = sorted(a for a in addresses if 2000 <= a < 3000)
            if _sparse_mode:
                logger.debug("Reading 2000 range sparse (%d registers, block_size=%d)",
                             len(addrs_2000), _block_size)
                _read_sparse(addrs_2000)
            else:
                min_addr_2000, max_addr_2000 = addrs_2000[0], addrs_2000[-1]
                logger.debug("Reading 2000 range (%d-%d)", min_addr_2000, max_addr_2000)
                for chunk_start in range(min_addr_2000, max_addr_2000 + 1, 125):
                    chunk_count = min(125, max_addr_2000 - chunk_start + 1)
                    chunk_regs = self.read_input_registers(chunk_start, chunk_count)
                    if chunk_regs is None:
                        logger.warning("Failed to read 2000 register block (%d-%d)",
                                       chunk_start, chunk_start + chunk_count - 1)
                    else:
                        for i, value in enumerate(chunk_regs):
                            self._register_cache[chunk_start + i] = value

        # Read 3000 range if needed - MIN/MOD models
        if has_3000_range:
            addrs_3000 = sorted([addr for addr in addresses if 3000 <= addr < 4000])
            max_3000_addr = max(addrs_3000)
            count_3000 = (max_3000_addr - 3000) + 1
            _3000_key = ('3000_block', count_3000)
            _3000_RETRY_S = 300

            # Is the 3000 range this profile's ONLY source of input data?
            #
            # If so, a total failure here means the poll produced nothing: suppressing
            # retries would leave _register_cache empty for 5 minutes, every field below
            # would decode to 0, and the coordinator would publish an all-zero reading as
            # if the inverter were healthy — sensors reading 0 instead of going unavailable,
            # with none of the reconnect/backoff paths running because the poll "succeeded"
            # (the overnight Waiting->Normal transition never picked up until a manual
            # reload — Issue #357).
            #
            # But it is NOT the only source when the profile also defines a base range
            # (0-874) or a VPP range (31000+). V2.01 profiles carry both 3000+ and 31000+,
            # and some hardware serves only the VPP range — notably MIN TL-XH2, where the
            # entire 3000 block is dead while 31000-31199 returns live data (Issue #361).
            # Treating 3000 as primary there aborted the poll before the working VPP range
            # was ever read. The empty-cache guard further down is the correct safety net
            # for "every range failed"; this flag only covers "the sole range failed".
            _3000_is_primary = not has_base_range and not has_31000_range

            # Skip-on-failure: after the first failure, suppress retries for 5 minutes.
            # This prevents log flooding when an inverter simply doesn't support this range
            # (e.g. one model in a two-inverter setup where only one uses 3000-range registers).
            # Never applied when the range is primary — see above.
            _3000_prev = self._failed_optional_ranges.get(_3000_key)
            _3000_skip = False
            if _3000_prev and not _3000_is_primary:
                _3000_fail_time, _3000_fail_count = _3000_prev
                if time.time() - _3000_fail_time < _3000_RETRY_S:
                    _3000_skip = True
                else:
                    logger.debug(f"Retrying previously failed 3000-range block (3000-{max_3000_addr})")

            if not _3000_skip:
                _3000_any_fail = False
                _3000_any_ok = False

                # Check if we need to split the read (max 125 registers per read)
                if count_3000 > 125:
                    # Split into contiguous blocks
                    logger.debug(f"Splitting 3000 range into blocks (total range: 3000-{max_3000_addr}, {count_3000} registers)")

                    blocks = []
                    current_block = [addrs_3000[0]]
                    for addr in addrs_3000[1:]:
                        if addr - current_block[-1] <= 10:  # Group if gap is small
                            current_block.append(addr)
                        else:
                            blocks.append(current_block)
                            current_block = [addr]
                    blocks.append(current_block)

                    # Read each block separately
                    for block in blocks:
                        min_addr_block = min(block)
                        max_addr_block = max(block)
                        count_block = (max_addr_block - min_addr_block) + 1

                        # Further split if block still exceeds 125 registers
                        if count_block > 125:
                            # Read in 125-register chunks
                            for chunk_start in range(min_addr_block, max_addr_block + 1, 125):
                                chunk_count = min(125, max_addr_block - chunk_start + 1)
                                logger.debug(f"Reading 3000 sub-chunk ({chunk_start}-{chunk_start+chunk_count-1}, {chunk_count} registers)")
                                registers = self.read_input_registers(chunk_start, chunk_count, log_errors=_3000_is_primary)
                                if registers is None:
                                    _3000_any_fail = True
                                    logger.debug(f"3000 sub-chunk failed ({chunk_start}-{chunk_start+chunk_count-1})")
                                else:
                                    _3000_any_ok = True
                                    for i, value in enumerate(registers):
                                        self._register_cache[chunk_start + i] = value
                        else:
                            logger.debug(f"Reading 3000 sub-range ({min_addr_block}-{max_addr_block}, {count_block} registers)")
                            registers = self.read_input_registers(min_addr_block, count_block, log_errors=_3000_is_primary)
                            if registers is None:
                                _3000_any_fail = True
                                logger.debug(f"3000 sub-range failed ({min_addr_block}-{max_addr_block})")
                            else:
                                _3000_any_ok = True
                                for i, value in enumerate(registers):
                                    addr = min_addr_block + i
                                    self._register_cache[addr] = value
                                    if addr in [3075, 3076, 3077, 3078]:
                                        logger.debug(f"[{self.register_map['name']}@{self.connection_id}] Cached 3000 range: reg {addr} = {value}")
                else:
                    # Single read is sufficient
                    logger.debug(f"Reading 3000 range (3000-{max_3000_addr}, {count_3000} registers)")
                    # An optional block reports its own failure once, then retries every
                    # _3000_RETRY_S at debug. The per-request warning inside
                    # read_input_registers fired on every one of those retries, so a model
                    # without the range logged it every five minutes indefinitely (#467).
                    registers = self.read_input_registers(3000, count_3000, log_errors=_3000_is_primary)
                    if registers is None:
                        _3000_any_fail = True
                    else:
                        _3000_any_ok = True
                        for i, value in enumerate(registers):
                            self._register_cache[3000 + i] = value

                # Update failure tracking based on outcome
                if _3000_any_fail and not _3000_any_ok and _3000_is_primary:
                    # Primary range failed completely — there is no data to report. Return
                    # None so the coordinator marks the inverter offline, increments its
                    # failure counter and runs its reconnect/backoff path, rather than
                    # publishing zeros as a healthy reading.
                    logger.warning(
                        "Failed to read primary 3000 register block (3000-%d) — "
                        "reporting poll as failed",
                        max_3000_addr
                    )
                    return None

                if _3000_any_fail and not _3000_any_ok:
                    _prev = self._failed_optional_ranges.get(_3000_key)
                    _count = (_prev[1] + 1) if _prev else 1
                    self._failed_optional_ranges[_3000_key] = (time.time(), _count)
                    self._note_optional_failure_kind(('range', _3000_key))
                    if _count == 1:
                        logger.warning(
                            f"Failed to read 3000 register block (extended data may be unavailable). "
                            f"Will suppress and retry in {_3000_RETRY_S}s."
                        )
                    else:
                        logger.debug(f"3000 register block still failing (attempt {_count})")
                elif _3000_any_ok:
                    self._failed_optional_ranges.pop(_3000_key, None)
                    self._optional_failure_kinds.pop(('range', _3000_key), None)

        # Read 8000 range if needed - WIT/WIS battery/storage data
        if has_8000_range:
            addrs_8000 = sorted([addr for addr in addresses if 8000 <= addr < 8200])
            min_addr_8000 = min(addrs_8000)
            max_addr_8000 = max(addrs_8000)
            count_8000 = (max_addr_8000 - min_addr_8000) + 1

            is_wit_profile = 'WIT' in self.register_map['name']
            logger.debug(f"Reading 8000 range ({min_addr_8000}-{max_addr_8000}, {count_8000} registers)")
            # Critical WIT battery registers to retry individually on block failure
            _CRITICAL_8000 = [8034, 8035, 8093, 8094, 8095]

            if count_8000 > 125:
                for chunk_start in range(min_addr_8000, max_addr_8000 + 1, 125):
                    chunk_count = min(125, max_addr_8000 - chunk_start + 1)
                    chunk_end = chunk_start + chunk_count - 1
                    registers = self.read_input_registers(chunk_start, chunk_count)
                    if registers is None:
                        logger.warning(f"Failed to read 8000 block ({chunk_start}-{chunk_end}) - retrying critical registers individually")
                        for critical_addr in _CRITICAL_8000:
                            if chunk_start <= critical_addr <= chunk_end:
                                single = self.read_input_registers(critical_addr, 1)
                                if single:
                                    self._register_cache[critical_addr] = single[0]
                                    logger.debug(f"  8000-range retry OK: reg {critical_addr} = {single[0]}")
                                else:
                                    logger.debug(f"  8000-range retry failed: reg {critical_addr}")
                    else:
                        for i, value in enumerate(registers):
                            self._register_cache[chunk_start + i] = value
            else:
                registers = self.read_input_registers(min_addr_8000, count_8000)
                if registers is None:
                    logger.warning(f"Failed to read 8000 register block ({min_addr_8000}-{max_addr_8000}) - retrying critical battery registers individually")
                    for critical_addr in _CRITICAL_8000:
                        if min_addr_8000 <= critical_addr <= max_addr_8000:
                            single = self.read_input_registers(critical_addr, 1)
                            if single:
                                self._register_cache[critical_addr] = single[0]
                                logger.debug(f"  8000-range retry OK: reg {critical_addr} = {single[0]}")
                            else:
                                logger.debug(f"  8000-range retry failed: reg {critical_addr}")
                else:
                    for i, value in enumerate(registers):
                        self._register_cache[min_addr_8000 + i] = value

        # Read 31000 range if needed - MOD extended battery/BMS range
        if has_31000_range:
            # Split into contiguous blocks to avoid reading large gaps
            # (e.g., 31126-31127 and 31200-31209 are separate blocks with a 73-register gap)
            addrs_31000 = sorted([addr for addr in addresses if 31000 <= addr < 32000])

            # Group into contiguous blocks (max gap of 10 registers)
            blocks = []
            current_block = [addrs_31000[0]]
            for addr in addrs_31000[1:]:
                if addr - current_block[-1] <= 10:
                    current_block.append(addr)
                else:
                    blocks.append(current_block)
                    current_block = [addr]
            blocks.append(current_block)

            # Read each block separately
            for block in blocks:
                min_addr_block = min(block)
                max_addr_block = max(block)
                count_block = (max_addr_block - min_addr_block) + 1

                # Determine if this range is truly optional or critical
                # WIT profiles: 31200-31223 range contains CRITICAL battery data (no fallback)
                # MIN profiles: 31000+ ranges are optional VPP duplicates of 3000-range data
                is_wit_critical_range = (
                    'WIT' in self.register_map['name'] and
                    31200 <= min_addr_block <= 31224
                )

                # Check if this range recently failed — skip if within retry window
                _OPTIONAL_RANGE_RETRY_SECONDS = 300
                range_key = (min_addr_block, count_block)
                if not is_wit_critical_range and range_key in self._failed_optional_ranges:
                    _fail_time, _fail_count = self._failed_optional_ranges[range_key]
                    if time.time() - _fail_time < _OPTIONAL_RANGE_RETRY_SECONDS:
                        continue
                    # Retry window expired — fall through to re-read.
                    # Do NOT delete the entry here: the fail_count must survive so that
                    # "warn once, then DEBUG" works correctly. If the re-read fails below,
                    # _prev will find the existing entry and increment the count past 1,
                    # suppressing the WARNING. The entry is cleared only on a successful read.
                    logger.debug(f"Retrying previously failed optional VPP range ({min_addr_block}-{max_addr_block})")

                logger.debug(f"Reading 31000 sub-range ({min_addr_block}-{max_addr_block}, {count_block} registers)")
                registers = self.read_input_registers(min_addr_block, count_block, log_errors=is_wit_critical_range)
                if registers is None:
                    # Only track as failed if it's truly optional
                    if not is_wit_critical_range:
                        _prev = self._failed_optional_ranges.get(range_key)
                        _fail_count = (_prev[1] + 1) if _prev else 1
                        self._failed_optional_ranges[range_key] = (time.time(), _fail_count)
                        self._note_optional_failure_kind(('range', range_key))
                        # Battery stacks 2-4 (31300-31599) are optional hardware. With a
                        # single stack the block simply does not answer, every session, and a
                        # warning that "battery sensors may be temporarily unavailable" sends
                        # people looking for a fault on a healthy one-battery system (#483).
                        # A missing second stack is visible anyway: its sensors never appear.
                        extra_stack = 31300 <= min_addr_block < 31600
                        if _fail_count == 1 and extra_stack:
                            logger.debug(
                                f"Battery stack range ({min_addr_block}-{max_addr_block}) did "
                                f"not answer - expected with a single battery stack. "
                                f"Will retry in {_OPTIONAL_RANGE_RETRY_SECONDS}s."
                            )
                        elif _fail_count == 1:
                            logger.warning(
                                f"Optional VPP range ({min_addr_block}-{max_addr_block}) failed — "
                                f"battery sensors may be temporarily unavailable. "
                                f"Will retry in {_OPTIONAL_RANGE_RETRY_SECONDS}s."
                            )
                        else:
                            logger.debug(f"Optional VPP range ({min_addr_block}-{max_addr_block}) still failing (attempt {_fail_count}) - using 3000-range data")
                    else:
                        # Critical WIT battery range - keep trying, log warning
                        logger.warning(f"Failed to read critical WIT battery range ({min_addr_block}-{max_addr_block}) - will retry next poll")
                    # Don't return None - continue with what we have
                else:
                    # Range succeeded — clear any previous failure record so the
                    # next failure is treated as fresh (warn again on first failure).
                    self._failed_optional_ranges.pop(range_key, None)
                    self._optional_failure_kinds.pop(('range', range_key), None)
                    # Populate cache
                    for i, value in enumerate(registers):
                        self._register_cache[min_addr_block + i] = value

        # Optional single registers (#530). A refusal leaves the register out of the cache,
        # so its field reads as unread rather than 0, and the read is retried after the
        # same window as the optional VPP ranges. Skipped when nothing else answered, so a
        # dead link is not probed once more per optional register.
        if optional_addrs and self._register_cache:
            for _oaddr in optional_addrs:
                _okey = (_oaddr, 1)
                _oprev = self._failed_optional_ranges.get(_okey)
                if _oprev and time.time() - _oprev[0] < 300:
                    continue
                _oregs = self.read_input_registers(_oaddr, 1, log_errors=False)
                if _oregs:
                    self._register_cache[_oaddr] = _oregs[0]
                    self._failed_optional_ranges.pop(_okey, None)
                    self._optional_failure_kinds.pop(('range', _okey), None)
                else:
                    _ocount = (_oprev[1] + 1) if _oprev else 1
                    self._failed_optional_ranges[_okey] = (time.time(), _ocount)
                    self._note_optional_failure_kind(('range', _okey))
                    if _ocount == 1:
                        logger.debug(
                            "Optional input register %d did not answer - retrying in 300s",
                            _oaddr,
                        )

        # Safety net: if every range failed or was suppressed the cache is empty and every
        # field below would decode to 0. Returning that as valid data makes the coordinator
        # read a dead link as a healthy inverter reporting zeros — entities stay "available"
        # showing 0, _consecutive_failures never increments, and no reconnect or adaptive
        # backoff ever runs, so the state persists until a manual reload.
        if not self._register_cache:
            logger.warning(
                "[%s@%s] No registers read this poll (all ranges failed or suppressed) — "
                "reporting poll as failed",
                self.register_map['name'], self.connection_id
            )
            return None

        # Now extract values using the register map
        try:
            # Status — look up by name rather than assuming it's at min_addr
            status_addr = self._find_register_by_name('inverter_status') or self._find_register_by_name('status')
            if status_addr:
                data.status = int(self._get_register_value(status_addr) or 0)
            else:
                data.status = int(self._get_register_value(min_addr) or 0)
            equipment_status_addr = self._find_register_by_name('equipment_status')
            if equipment_status_addr:
                data.equipment_status = int(self._get_register_value(equipment_status_addr) or 0)
                data.equipment_status_valid = True

            # PV String 1
            pv1_voltage_addr = self._find_register_by_name('pv1_voltage')
            pv1_current_addr = self._find_register_by_name('pv1_current')
            pv1_power_low_addr = self._find_register_by_name('pv1_power_low')
            
            if pv1_voltage_addr:
                self._set_from_register(data, 'pv1_voltage', pv1_voltage_addr)
            if pv1_current_addr:
                self._set_from_register(data, 'pv1_current', pv1_current_addr)
            if pv1_power_low_addr:
                self._set_from_register(data, 'pv1_power', pv1_power_low_addr)
            
            # PV String 2
            pv2_voltage_addr = self._find_register_by_name('pv2_voltage')
            pv2_current_addr = self._find_register_by_name('pv2_current')
            pv2_power_low_addr = self._find_register_by_name('pv2_power_low')
            
            if pv2_voltage_addr:
                self._set_from_register(data, 'pv2_voltage', pv2_voltage_addr)
            if pv2_current_addr:
                self._set_from_register(data, 'pv2_current', pv2_current_addr)
            if pv2_power_low_addr:
                self._set_from_register(data, 'pv2_power', pv2_power_low_addr)
            
            # PV String 3 (if available)
            pv3_voltage_addr = self._find_register_by_name('pv3_voltage')
            pv3_current_addr = self._find_register_by_name('pv3_current')
            pv3_power_low_addr = self._find_register_by_name('pv3_power_low')
            
            if pv3_voltage_addr:
                self._set_from_register(data, 'pv3_voltage', pv3_voltage_addr)
            if pv3_current_addr:
                self._set_from_register(data, 'pv3_current', pv3_current_addr)
            if pv3_power_low_addr:
                self._set_from_register(data, 'pv3_power', pv3_power_low_addr)

            # PV String 4 (if available — 4-MPPT models like WIT 29.9-50K-XHU)
            pv4_voltage_addr = self._find_register_by_name('pv4_voltage')
            pv4_current_addr = self._find_register_by_name('pv4_current')
            pv4_power_low_addr = self._find_register_by_name('pv4_power_low')

            if pv4_voltage_addr:
                self._set_from_register(data, 'pv4_voltage', pv4_voltage_addr)
            if pv4_current_addr:
                self._set_from_register(data, 'pv4_current', pv4_current_addr)
            if pv4_power_low_addr:
                self._set_from_register(data, 'pv4_power', pv4_power_low_addr)

            # Derive per-string power where the profile has no power register for that
            # string (Issue #361). Some hardware reports only per-string voltage and
            # current plus a single combined total — MIN TL-XH2 is the first confirmed
            # case. Without this the per-string power sensors sit at 0 while their own
            # voltage and current sensors show live values, which reads as a fault
            # rather than a gap in the register map.
            for _pv in (1, 2, 3, 4):
                if self._find_register_by_name(f'pv{_pv}_power_low'):
                    continue  # real register present — never override it
                # A derived value is only as readable as its inputs. If either was not
                # read this poll they are still sitting at their 0.0 default, so the
                # product would publish a confident zero (#384).
                if (f'pv{_pv}_voltage' in data.unread_fields
                        or f'pv{_pv}_current' in data.unread_fields):
                    data.unread_fields.add(f'pv{_pv}_power')
                    continue
                _v = getattr(data, f'pv{_pv}_voltage', 0.0) or 0.0
                _i = getattr(data, f'pv{_pv}_current', 0.0) or 0.0
                if _v and _i:
                    setattr(data, f'pv{_pv}_power', round(_v * _i, 1))

            # Total PV Power
            pv_total_addr = self._find_register_by_name('pv_total_power_low')
            if pv_total_addr:
                self._set_from_register(data, 'pv_total_power', pv_total_addr)
            elif any(f'pv{_pv}_power' in data.unread_fields for _pv in (1, 2, 3, 4)):
                # Summed from the strings, so it inherits their read state. Unread
                # strings keep their 0.0 default, which made the total the one PV field
                # still publishing a plausible zero after the #384 fix.
                data.unread_fields.add('pv_total_power')
            else:
                # Calculate from strings if not available
                data.pv_total_power = data.pv1_power + data.pv2_power + data.pv3_power + data.pv4_power

            # PV Energy (WIT per-MPPT tracking - Issue #146)
            # These registers track DC input from solar panels only (not total system output)
            pv1_energy_today_addr = self._find_register_by_name('pv1_energy_today_low')
            if pv1_energy_today_addr:
                self._set_from_register(data, 'pv1_energy_today', pv1_energy_today_addr)
                logger.debug(f"[{self.register_map['name']}] PV1 energy today from reg {pv1_energy_today_addr}: {data.pv1_energy_today} kWh")

            pv2_energy_today_addr = self._find_register_by_name('pv2_energy_today_low')
            if pv2_energy_today_addr:
                self._set_from_register(data, 'pv2_energy_today', pv2_energy_today_addr)
                logger.debug(f"[{self.register_map['name']}] PV2 energy today from reg {pv2_energy_today_addr}: {data.pv2_energy_today} kWh")

            pv3_energy_today_addr = self._find_register_by_name('pv3_energy_today_low')
            if pv3_energy_today_addr:
                self._set_from_register(data, 'pv3_energy_today', pv3_energy_today_addr)
                logger.debug(f"[{self.register_map['name']}] PV3 energy today from reg {pv3_energy_today_addr}: {data.pv3_energy_today} kWh")

            pv4_energy_today_addr = self._find_register_by_name('pv4_energy_today_low')
            if pv4_energy_today_addr:
                self._set_from_register(data, 'pv4_energy_today', pv4_energy_today_addr)
                logger.debug(f"[{self.register_map['name']}] PV4 energy today from reg {pv4_energy_today_addr}: {data.pv4_energy_today} kWh")

            pv1_energy_total_addr = self._find_register_by_name('pv1_energy_total_low')
            if pv1_energy_total_addr:
                self._set_from_register(data, 'pv1_energy_total', pv1_energy_total_addr)
                logger.debug(f"[{self.register_map['name']}] PV1 energy total from reg {pv1_energy_total_addr}: {data.pv1_energy_total} kWh")

            pv2_energy_total_addr = self._find_register_by_name('pv2_energy_total_low')
            if pv2_energy_total_addr:
                self._set_from_register(data, 'pv2_energy_total', pv2_energy_total_addr)
                logger.debug(f"[{self.register_map['name']}] PV2 energy total from reg {pv2_energy_total_addr}: {data.pv2_energy_total} kWh")

            pv3_energy_total_addr = self._find_register_by_name('pv3_energy_total_low')
            if pv3_energy_total_addr:
                self._set_from_register(data, 'pv3_energy_total', pv3_energy_total_addr)
                logger.debug(f"[{self.register_map['name']}] PV3 energy total from reg {pv3_energy_total_addr}: {data.pv3_energy_total} kWh")

            pv4_energy_total_addr = self._find_register_by_name('pv4_energy_total_low')
            if pv4_energy_total_addr:
                self._set_from_register(data, 'pv4_energy_total', pv4_energy_total_addr)
                logger.debug(f"[{self.register_map['name']}] PV4 energy total from reg {pv4_energy_total_addr}: {data.pv4_energy_total} kWh")

            pv_energy_total_addr = self._find_register_by_name('pv_energy_total_low')
            if pv_energy_total_addr:
                self._set_from_register(data, 'pv_energy_total', pv_energy_total_addr)
                logger.debug(f"[{self.register_map['name']}] PV energy total from reg {pv_energy_total_addr}: {data.pv_energy_total} kWh")
                if data.pv_energy_total == 0.0:
                    # Some MIN TL-XH firmware variants return 0 in the 3000-range Epv registers
                    # (3053/3054) but report valid lifetime totals in the legacy 0-range registers
                    # (91/92). Fall back when the primary read produces exactly zero so that a
                    # genuinely zero value is still honoured if the legacy register is also zero.
                    pv_energy_total_legacy_addr = self._find_register_by_name('pv_energy_total_legacy_low')
                    if pv_energy_total_legacy_addr:
                        legacy_value = self._get_register_value(pv_energy_total_legacy_addr) or 0.0
                        if legacy_value > 0.0:
                            data.pv_energy_total = legacy_value
                            logger.debug(f"[{self.register_map['name']}] PV energy total fallback to legacy reg {pv_energy_total_legacy_addr}: {data.pv_energy_total} kWh")

            # AC Output (generic - will use Phase R via alias for 3-phase)
            ac_voltage_addr = self._find_register_by_name('ac_voltage')
            ac_current_addr = self._find_register_by_name('ac_current')
            ac_power_addr = self._find_register_by_name('ac_power_low')
            if not ac_power_addr:
                # SPF off-grid models use 'load_power_low' instead
                ac_power_addr = self._find_register_by_name('load_power_low')
            ac_freq_addr = self._find_register_by_name('ac_frequency')

            if ac_voltage_addr:
                self._set_from_register(data, 'ac_voltage', ac_voltage_addr)
            if ac_current_addr:
                self._set_from_register(data, 'ac_current', ac_current_addr)
            if ac_power_addr:
                self._set_from_register(data, 'ac_power', ac_power_addr)
                logger.debug(f"AC Power from reg {ac_power_addr}: {data.ac_power}W")
            if ac_freq_addr:
                self._set_from_register(data, 'ac_frequency', ac_freq_addr)
            self._spa_ac_fallback(data)

            # SPA CT2: AC power of a second, external inverter (input 2102/2103, #510)
            extra_power_addr = self._find_register_by_name('extra_inverter_power_low')
            if extra_power_addr:
                self._set_from_register(data, 'extra_inverter_power', extra_power_addr)

            # AC Apparent Power (SPF Off-Grid, some other models)
            ac_apparent_power_addr = self._find_register_by_name('ac_apparent_power_low')
            if ac_apparent_power_addr:
                self._set_from_register(data, 'ac_apparent_power', ac_apparent_power_addr)
                logger.debug(f"AC Apparent Power from reg {ac_apparent_power_addr}: {data.ac_apparent_power} VA")

            # Load Percentage (SPF Off-Grid)
            load_percentage_addr = self._find_register_by_name('load_percentage')
            if load_percentage_addr:
                self._set_from_register(data, 'load_percentage', load_percentage_addr)
                logger.debug(f"Load Percentage from reg {load_percentage_addr}: {data.load_percentage}%")

            # Grid/AC Input (SPF Off-Grid, other models)
            grid_voltage_addr = self._find_register_by_name('grid_voltage')
            grid_frequency_addr = self._find_register_by_name('grid_frequency')
            ac_input_power_low_addr = self._find_register_by_name('ac_input_power_low')
            if grid_voltage_addr:
                self._set_from_register(data, 'grid_voltage', grid_voltage_addr)
                logger.debug(f"Grid voltage from reg {grid_voltage_addr}: {data.grid_voltage} V (raw cache: {self._register_cache.get(grid_voltage_addr)})")
            else:
                logger.debug("Grid voltage register not found in profile")
            if grid_frequency_addr:
                self._set_from_register(data, 'grid_frequency', grid_frequency_addr)
                logger.debug(f"Grid frequency from reg {grid_frequency_addr}: {data.grid_frequency} Hz (raw cache: {self._register_cache.get(grid_frequency_addr)})")
            else:
                logger.debug("Grid frequency register not found in profile")
            if ac_input_power_low_addr:
                self._set_from_register(data, 'ac_input_power', ac_input_power_low_addr)
                logger.debug(f"AC input power from reg {ac_input_power_low_addr}: {data.ac_input_power} W")
            else:
                logger.debug("AC input power register not found in profile")

            # Generator Sensors (SPF Off-Grid with generator input)
            generator_power_addr = self._find_register_by_name('generator_power')
            generator_voltage_addr = self._find_register_by_name('generator_voltage')
            generator_discharge_today_low_addr = self._find_register_by_name('generator_discharge_today_low')
            generator_discharge_total_low_addr = self._find_register_by_name('generator_discharge_total_low')
            if generator_power_addr:
                self._set_from_register(data, 'generator_power', generator_power_addr)
                logger.debug(f"Generator power from reg {generator_power_addr}: {data.generator_power} W (raw cache: {self._register_cache.get(generator_power_addr)})")
            else:
                logger.debug("Generator power register not found in profile")
            if generator_voltage_addr:
                self._set_from_register(data, 'generator_voltage', generator_voltage_addr)
                logger.debug(f"Generator voltage from reg {generator_voltage_addr}: {data.generator_voltage} V (raw cache: {self._register_cache.get(generator_voltage_addr)})")
            else:
                logger.debug("Generator voltage register not found in profile")
            if generator_discharge_today_low_addr:
                self._set_from_register(data, 'generator_discharge_today', generator_discharge_today_low_addr)
                logger.debug(f"Generator discharge today from reg {generator_discharge_today_low_addr}: {data.generator_discharge_today} kWh")
            else:
                logger.debug("Generator discharge today register not found in profile")
            if generator_discharge_total_low_addr:
                self._set_from_register(data, 'generator_discharge_total', generator_discharge_total_low_addr)
                logger.debug(f"Generator discharge total from reg {generator_discharge_total_low_addr}: {data.generator_discharge_total} kWh")
            else:
                logger.debug("Generator discharge total register not found in profile")

            # Three-Phase AC Output (individual phases)
            # Read voltages, currents, and power registers for all phases upfront so we can
            # decide whether to use register values or fall back to V×I consistently.
            ac_voltage_r_addr = self._find_register_by_name('ac_voltage_r')
            ac_current_r_addr = self._find_register_by_name('ac_current_r')
            ac_power_r_addr = self._find_register_by_name('ac_power_r_low')
            ac_voltage_s_addr = self._find_register_by_name('ac_voltage_s')
            ac_current_s_addr = self._find_register_by_name('ac_current_s')
            ac_power_s_addr = self._find_register_by_name('ac_power_s_low')
            ac_voltage_t_addr = self._find_register_by_name('ac_voltage_t')
            ac_current_t_addr = self._find_register_by_name('ac_current_t')
            ac_power_t_addr = self._find_register_by_name('ac_power_t_low')

            if ac_voltage_r_addr:
                self._set_from_register(data, 'ac_voltage_r', ac_voltage_r_addr)
            if ac_current_r_addr:
                self._set_from_register(data, 'ac_current_r', ac_current_r_addr)
            if ac_voltage_s_addr:
                self._set_from_register(data, 'ac_voltage_s', ac_voltage_s_addr)
            if ac_current_s_addr:
                self._set_from_register(data, 'ac_current_s', ac_current_s_addr)
            if ac_voltage_t_addr:
                self._set_from_register(data, 'ac_voltage_t', ac_voltage_t_addr)
            if ac_current_t_addr:
                self._set_from_register(data, 'ac_current_t', ac_current_t_addr)

            power_r_reg = (self._get_register_value(ac_power_r_addr) or 0.0) if ac_power_r_addr else 0.0
            power_s_reg = (self._get_register_value(ac_power_s_addr) or 0.0) if ac_power_s_addr else 0.0
            power_t_reg = (self._get_register_value(ac_power_t_addr) or 0.0) if ac_power_t_addr else 0.0

            # For 3-phase models, only use register values if ALL three phases return valid data.
            # Some firmware (e.g. SPH-TL3, MOD TL3-X) only populates the phase R register
            # (which holds total output power, not a true per-phase R value) while returning 0
            # for S and T. In that case, calculate all three phases from V×I so values are
            # consistent with each other. Models with fully-functional per-phase registers
            # (e.g. MOD TL3-XH, WIT) never take this path.
            is_three_phase = ac_power_s_addr is not None or ac_power_t_addr is not None
            all_phase_powers_valid = bool(power_r_reg and power_s_reg and power_t_reg)

            if is_three_phase and not all_phase_powers_valid:
                for _ph in ('r', 's', 't'):
                    if self._inherit_unread(data, f'ac_power_{_ph}',
                                            f'ac_voltage_{_ph}', f'ac_current_{_ph}'):
                        continue
                    _v = getattr(data, f'ac_voltage_{_ph}')
                    _i = getattr(data, f'ac_current_{_ph}')
                    if _v > 0 and _i > 0:
                        setattr(data, f'ac_power_{_ph}', round(_v * _i, 1))
                logger.debug(
                    f"Phase power registers incomplete (R={power_r_reg}, S={power_s_reg}, T={power_t_reg}), "
                    f"using V×I: R={data.ac_power_r}W, S={data.ac_power_s}W, T={data.ac_power_t}W"
                )
            else:
                data.ac_power_r = power_r_reg
                data.ac_power_s = power_s_reg
                data.ac_power_t = power_t_reg

            # Aggregate AC power from the phases when the total register does not answer.
            #
            # On a MID 25KTL3-XH the 35/36 pair is simply not served: AC Power sat unknown
            # while the three phase sensors read normally. Those phase figures were already
            # V x I - 236.2 V x 0.7 A = 165.3 W, to the tenth - so the phase registers are
            # not answered either. The phases had a fallback and the aggregate did not, so
            # one entity was permanently unknown on hardware where the information was
            # entirely available (#427).
            #
            # Same rule the grid flow already uses in _resolve_phase_total(): believe the
            # total where it is populated, otherwise sum the phases. Only reached when the
            # total did not read, so a working aggregate register is never overridden.
            if is_three_phase and 'ac_power' in data.unread_fields:
                if not self._inherit_unread(data, 'ac_power',
                                            'ac_power_r', 'ac_power_s', 'ac_power_t'):
                    data.ac_power = round(
                        data.ac_power_r + data.ac_power_s + data.ac_power_t, 1)
                    data.unread_fields.discard('ac_power')
                    logger.debug(
                        "AC Power: total register did not read; using the phase sum "
                        "%.1f + %.1f + %.1f = %.1f W",
                        data.ac_power_r, data.ac_power_s, data.ac_power_t, data.ac_power,
                    )

            # Line-to-Line Voltages
            ac_voltage_rs_addr = self._find_register_by_name('line_voltage_rs')
            ac_voltage_st_addr = self._find_register_by_name('line_voltage_st')
            ac_voltage_tr_addr = self._find_register_by_name('line_voltage_tr')
            if ac_voltage_rs_addr:
                self._set_from_register(data, 'ac_voltage_rs', ac_voltage_rs_addr)
            if ac_voltage_st_addr:
                self._set_from_register(data, 'ac_voltage_st', ac_voltage_st_addr)
            if ac_voltage_tr_addr:
                self._set_from_register(data, 'ac_voltage_tr', ac_voltage_tr_addr)
            
            # System output power (total per inverter)
            system_output_addr = self._find_register_by_name('system_output_power_low')
            if system_output_addr:
                self._set_from_register(data, 'system_output_power', system_output_addr)

            # Power Flow (if available - storage/hybrid models)
            power_to_user_addr = self._find_register_by_name('power_to_user_low')
            power_to_load_addr = self._find_register_by_name('power_to_load_low')

            # Grid flow: take the first address carrying a reading, wherever it lives.
            #
            # These used to defer to _find_register_by_name_with_fallback(), which picks a
            # range using _detect_battery_register_range(). That is battery detection, and
            # it has nothing to do with a grid meter — but on an inverter with **no
            # battery** every battery test sensor reads zero, so the detector takes its
            # "both ranges are zero" branch and returns 'fallback'. The VPP address is then
            # filtered out, the fallback resolves to the same 3000-range address it started
            # from, and the guard `vpp_addr != power_to_grid_addr` refuses to fire.
            #
            # Net effect: on a batteryless grid-tied inverter the metered value at
            # 31112/31113 could never be reached, however good the meter. A reporter with a
            # working DTSU666 — reading -211.2 W from those registers with his own script at
            # the same moment — had his grid sensors falling through to an estimate, because
            # 3043/3044 read 0 on that firmware and nothing was allowed to look further
            # (#228).
            #
            # Note 31113 is meter_power, NOT 31101 active power: on a grid-tied MID,
            # 31100/31101 is the inverter's own 3-phase output while 31112/31113 is metered
            # grid exchange. v0.8.6 remapped it for that reason; re-read mid.py before
            # changing it.
            data.grid_flow_from_meter_only = bool(
                self.register_map.get('grid_flow_from_meter_only', False))
            for _flow_attr, _flow_name, _phase_names in (
                ('power_to_grid', 'power_to_grid_low', ()),
                ('power_to_user', 'power_to_user_low',
                 ('power_to_user_r_low', 'power_to_user_s_low', 'power_to_user_t_low')),
            ):
                self._resolve_phase_total(data, _flow_attr, _flow_name, _phase_names)
            if power_to_load_addr:
                self._set_from_register(data, 'power_to_load', power_to_load_addr)

            # SPH-HU split-phase CT/local-load legs. These names exist only on the HU
            # profile, so this loop is a no-op for every other inverter family.
            for _leg_attr in (
                'ct_grid_import_l1', 'ct_grid_import_l2',
                'ct_grid_export_l1', 'ct_grid_export_l2',
                'inverter_to_load_l1', 'inverter_to_load_l2',
            ):
                _leg_addr = self._find_register_by_name(f'{_leg_attr}_low')
                if _leg_addr is not None:
                    self._set_from_register(data, _leg_attr, _leg_addr)
            
            # Energy Today
            # For hybrid inverters (WIT/SPH-TL3 etc.), the AC energy_today register (e.g. reg 53/54)
            # reflects total system output including battery discharge — not solar-only production.
            # Those profiles set 'use_mppt_energy_today': True so we sum the per-MPPT DC string
            # registers instead, which track true solar input unaffected by battery activity.
            # Issue #146, #225: do NOT gate on pv*_connected (voltage drops at sunset but
            # accumulated daily totals remain valid until midnight reset).
            # For pure grid-tied profiles (MIN, MIC, MOD) this flag is absent/False and
            # energy_today is read directly from its register — no summation.
            use_mppt = self.register_map.get('use_mppt_energy_today', False)
            pv1_energy_addr = self._find_register_by_name('pv1_energy_today_low')

            if use_mppt and pv1_energy_addr:
                # SPH/WIT hybrid: reg 53/54 counts all AC output including battery discharge,
                # so it rises at night as the battery powers the house. Per-MPPT DC registers
                # track solar input only — 0 at night or on a cloudy day is the correct value.
                # Gate on register *existence* not *value > 0* to avoid falling back to the
                # battery-inflated register at night when the daily total resets to zero.
                pv_energy_sum = data.pv1_energy_today + data.pv2_energy_today + data.pv3_energy_today + data.pv4_energy_today

                # Sanity check: guard against corrupt/unresponsive register reads (e.g. 65535 values).
                # 1000 kWh threshold accommodates large 4-MPPT commercial systems (50 kW × 8 hrs × 2.5× = ~1000).
                if pv_energy_sum < 1000:
                    data.energy_today = pv_energy_sum
                    logger.debug(f"[{self.register_map['name']}@{self.connection_id}] Energy today from per-MPPT registers: PV1={data.pv1_energy_today} + PV2={data.pv2_energy_today} + PV3={data.pv3_energy_today} + PV4={data.pv4_energy_today} = {data.energy_today} kWh")
                else:
                    # Garbage data — fall back to direct register
                    logger.warning(f"[{self.register_map['name']}@{self.connection_id}] Per-MPPT energy {pv_energy_sum} kWh unrealistic - using fallback register instead")
                    energy_today_addr = self._find_register_by_name('energy_today_low')
                    if energy_today_addr:
                        self._set_from_register(data, 'energy_today', energy_today_addr)
                        logger.debug(f"[{self.register_map['name']}@{self.connection_id}] Energy today from reg {energy_today_addr}: {data.energy_today} kWh")
            else:
                # Grid-tied profiles (MIC/MIN/MOD): energy_today register is solar-only, read directly
                energy_today_addr = self._find_register_by_name('energy_today_low')
                if energy_today_addr:
                    self._set_from_register(data, 'energy_today', energy_today_addr)
                    logger.debug(f"[{self.register_map['name']}@{self.connection_id}] Energy today from reg {energy_today_addr}: {data.energy_today} kWh (cache: {self._register_cache.get(energy_today_addr)})")

            # Energy Total — read directly from register; no override.
            # pv_energy_total (Epv) is a separate entity from energy_total (Eac).
            # On hybrids: Eac inflates with battery discharge; Epv is pure solar DC input.
            # On pure grid-tied: Eac is the correct total; Epv is slightly higher (~7% losses).
            # Both are exposed as distinct sensor entities — do not substitute one for the other.
            energy_total_addr = self._find_register_by_name('energy_total_low')
            if energy_total_addr:
                self._set_from_register(data, 'energy_total', energy_total_addr)
            
            # Energy Breakdown (if available)
            self._read_energy_breakdown(data)
            
            # Battery Data (if available - storage/hybrid models)
            self._read_battery_data(data)

            # Backup Box Data (Growatt SYN backup box, regs 3281-3342)
            self._read_backup_box_data(data)

            # EPS / UPS output (SPH-TL3, regs 1067-1079)
            self._read_eps_data(data)

            # Live priority mode, where the profile maps an input register for it (MOD/MID-XH
            # input 3144: 0 Load, 1 Battery, 2 Grid). Mapped since the profile was written and
            # never read, so Priority Mode fell back to a holding register instead (#475).
            _pm_addr = self._find_register_by_name('priority_mode')
            if _pm_addr is not None:
                _pm = self._get_register_value(_pm_addr)
                if _pm is None:
                    data.unread_fields.add('priority_mode')
                else:
                    data.priority_mode = int(_pm)

            # Battery working status (VPP 31001) and pack description (31225-31228), #460
            for _pack_field in ('battery_working_status',
                                'battery_cluster_sum', 'battery_module_number',
                                'battery_module_rated_voltage', 'battery_module_rated_capacity'):
                _pack_addr = self._find_register_by_name(_pack_field)
                if _pack_addr:
                    self._set_from_register(data, _pack_field, _pack_addr)

            # 32-bit pairs whose dataclass field nothing else assigned. The register maps
            # decoded them correctly, but no step copied the result into the data, so the
            # sensors published their 0.0 default: WIT Extra Power to Grid read 0 W while
            # 8102-8103 decoded to 2605.3 W (#503). Battery power limits, VPP 31210-31213 (#507).
            for _pair_field in ('battery_max_charge_power', 'battery_max_discharge_power',
                                'extra_power_to_grid', 'extra_energy_today',
                                'extra_energy_total'):
                _pair_addr = self._find_register_by_name(f'{_pair_field}_low')
                if _pair_addr:
                    self._set_from_register(data, _pair_field, _pair_addr)

            self._read_bms_cell_temps(data)

            # Temperatures
            inverter_temp_addr = self._find_register_by_name('inverter_temp')
            ipm_temp_addr = self._find_register_by_name('ipm_temp')
            boost_temp_addr = self._find_register_by_name('boost_temp')
            
            if inverter_temp_addr:
                self._set_from_register(data, 'inverter_temp', inverter_temp_addr)
            if ipm_temp_addr:
                self._set_from_register(data, 'ipm_temp', ipm_temp_addr)
            if boost_temp_addr:
                self._set_from_register(data, 'boost_temp', boost_temp_addr)

            # SPF Off-Grid additional temperatures
            dcdc_temp_addr = self._find_register_by_name('dcdc_temp')
            buck1_temp_addr = self._find_register_by_name('buck1_temp')
            buck2_temp_addr = self._find_register_by_name('buck2_temp')

            if dcdc_temp_addr:
                self._set_from_register(data, 'dcdc_temp', dcdc_temp_addr)
            dcdc_temp_b_addr = self._find_register_by_name('dcdc_temp_b')
            if dcdc_temp_b_addr:
                self._set_from_register(data, 'dcdc_temp_b', dcdc_temp_b_addr)
                # TempB reads 0 while the battery sleeps at minimum SOC, alongside the
                # BMS block 3189-3195 (#517). Only a 0 that coincides with the sleeping
                # BMS is withheld; with the BMS awake a 0 is published as a reading.
                if ('dcdc_temp_b' not in data.unread_fields
                        and data.dcdc_temp_b == 0
                        and self._find_register_by_name('bms_cell_temp_avg') is not None
                        and self._find_register_by_name('bms_cell_temp_max') is not None
                        and {'bms_cell_temp_avg', 'bms_cell_temp_max'} <= data.unread_fields):
                    data.unread_fields.add('dcdc_temp_b')
            if buck1_temp_addr:
                self._set_from_register(data, 'buck1_temp', buck1_temp_addr)
            if buck2_temp_addr:
                self._set_from_register(data, 'buck2_temp', buck2_temp_addr)

            # SPF Off-Grid fan speeds
            mppt_fan_speed_addr = self._find_register_by_name('mppt_fan_speed')
            inverter_fan_speed_addr = self._find_register_by_name('inverter_fan_speed')

            if mppt_fan_speed_addr:
                self._set_from_register(data, 'mppt_fan_speed', mppt_fan_speed_addr)
            if inverter_fan_speed_addr:
                self._set_from_register(data, 'inverter_fan_speed', inverter_fan_speed_addr)

            # Diagnostics
            derating_addr = self._find_register_by_name('derating_mode')
            fault_addr = self._find_register_by_name('fault_code')
            warning_addr = self._find_register_by_name('warning_code')
            
            if derating_addr:
                data.derating_mode = int(self._get_register_value(derating_addr) or 0)
            # WIT input 101, actual output as % of rated (#522)
            real_op_addr = self._find_register_by_name('real_output_power_percent')
            if real_op_addr:
                self._set_from_register(data, 'real_output_power_percent', real_op_addr)
            if fault_addr:
                data.fault_code = int(self._get_register_value(fault_addr) or 0)
            if warning_addr:
                data.warning_code = int(self._get_register_value(warning_addr) or 0)

            # Storage-range system fault words (input 1001-1008), raw (#518). A word that
            # did not read is unknown, not 0x0000 - a zero here would claim "no fault".
            for _n in range(8):
                _field = f'storage_fault_word_{_n}'
                _a = self._find_register_by_name(_field)
                if _a is not None:
                    self._set_from_register(data, _field, _a)

            # Insulation resistance, DC injection and leakage current (ISO/DCI/GFCI)
            for _attr, _reg in (
                ('pv_iso', 'pv_iso'),
                ('dci_r',  'dci_r'),
                ('dci_s',  'dci_s'),
                ('dci_t',  'dci_t'),
                ('gfci',   'gfci'),
            ):
                _a = self._find_register_by_name(_reg)
                if _a is None:
                    continue
                _v = self._get_register_value(_a)
                if _v is None:
                    data.unread_fields.add(_attr)
                    continue
                if _attr == 'pv_iso' and _v >= self.PV_ISO_NOT_MEASURED_MIN:
                    # See PV_ISO_NOT_MEASURED_MIN. Reported as unknown rather than as a
                    # 65 MOhm array in perfect health.
                    data.unread_fields.add(_attr)
                    if not self._pv_iso_sentinel_logged:
                        self._pv_iso_sentinel_logged = True
                        logger.info(
                            "[%s] PV insulation resistance reads %.0f, which this inverter "
                            "uses to mean 'not measured' - reporting unknown rather than a "
                            "healthy-looking value. Not logged again this session (#404).",
                            self.register_map.get('name', '?'), _v,
                        )
                    continue
                setattr(data, _attr, float(_v))

            # Dry Contact State (input reg 3119 — SPH/MIN TL-X/TL-XH)
            dry_contact_state_addr = self._find_register_by_name('dry_contact_state')
            if dry_contact_state_addr:
                data.dry_contact_state = int(self._get_register_value(dry_contact_state_addr) or 0)

            self._suppress_impossible_pv_zero(data)
            self._withhold_impossible_ac_charge(data)

            logger.debug(f"Read data: PV={data.pv_total_power}W, AC={data.ac_power}W, Battery={getattr(data, 'battery_soc', 'N/A')}%, Temp={data.inverter_temp}°C")
            
        except Exception as e:
            logger.error(f"Error parsing register data: {e}", exc_info=True)
            return None
        
        # Read device info from holding registers
        self._read_device_info(data)
        
        return data
    
    def _ensure_connection(self, tag: str) -> None:
        """Ensure Modbus client is initialized and socket is connected.

        Checks socket state and attempts reconnection if needed.
        Used by write_register() and write_registers() to avoid duplication.

        Args:
            tag: Log prefix for identifying the caller (e.g. "[WRITE]")

        Raises:
            ModbusWriteError: If client is not initialized or reconnection fails
        """
        if not self.client:
            raise ModbusWriteError(0, [], "Client not initialized")

        if hasattr(self.client, 'is_socket_open'):
            try:
                socket_is_open = self.client.is_socket_open()
                logger.debug(f"{tag} is_socket_open() returned: {socket_is_open}")

                if not socket_is_open:
                    logger.debug(f"{tag} Socket not open, attempting reconnect...")
                    if not self.connect():
                        raise ModbusWriteError(0, [], "Reconnect failed - not connected")
                    logger.info(f"{tag} Reconnect successful, proceeding with write")

            except ModbusWriteError:
                raise
            except Exception as e:
                logger.warning(f"{tag} is_socket_open() threw exception: {e}")
                logger.warning(f"{tag} Attempting reconnect due to error...")
                if not self.connect():
                    raise ModbusWriteError(0, [], "Reconnect failed after exception")
                logger.info(f"{tag} Reconnect successful after exception")
        else:
            logger.debug(f"{tag} Client has no is_socket_open(), attempting reconnect...")
            if not self.connect():
                raise ModbusWriteError(0, [], "Reconnect failed - cannot determine socket state")
            logger.info(f"{tag} Reconnect successful (no is_socket_open available)")

    @contextmanager
    def _bus(self, what: str = "bus operation"):
        """Hold the bus for the duration of the block.

        Returns the hub's lock when a shared connection is in use and the per-client lock
        otherwise, so both transports serialise the same way. Both are RLocks, so the
        nested acquisition inside the individual read/write methods re-enters rather than
        deadlocking.
        """
        from .const import SHARED_LOCK_TIMEOUT

        lock = (
            self._shared_conn._lock if self._shared_conn is not None
            else self._local_bus_lock
        )
        if not lock.acquire(timeout=SHARED_LOCK_TIMEOUT):
            raise ModbusWriteError(
                0, [], f"Modbus bus busy (lock timeout after {SHARED_LOCK_TIMEOUT}s)",
                operation=what,
            )
        self._enter_serial_bus()
        try:
            yield
        finally:
            try:
                self._leave_serial_bus()
            finally:
                lock.release()

    def _enter_serial_bus(self) -> None:
        """Count one more level of holding the port's bus. Call with the lock held."""
        if self._serial_bus is not None:
            self._serial_bus.depth += 1

    def _leave_serial_bus(self) -> None:
        """Give the port back when the outermost holder on a shared port lets go (#501).

        Call with the lock still held. pymodbus opens the port on any request and nothing
        but the poll closes it, so without this the next entry to take the lock finds the
        port still open in another entry's client and cannot open it.
        """
        bus = self._serial_bus
        if bus is None:
            return
        bus.depth -= 1
        if bus.depth > 0 or not bus.shared or self.client is None:
            return
        try:
            self.client.close()
        except Exception as err:  # noqa: BLE001 - closing must never fail the caller
            logger.debug("[%s] closing the shared serial port raised: %s",
                         self.connection_id, err)

    @contextmanager
    def write_batch(self, what: str = "write sequence"):
        """Hold the shared bus for a sequence of writes that must not be interleaved.

        Some controls are not one register. The WIT VPP mode select writes six to eight —
        control authority, AC charge enable, a TOU period, the period count, remote enable,
        the power setpoint — and they only mean anything together. Each one used to take
        the shared lock separately, so a poll could land in the middle of the sequence and
        any single acquisition could time out, leaving the inverter with authority granted
        and no setpoint, or a TOU period with no count. A half-applied command is worse
        than one that plainly failed, and it is what drove one user to bypass the
        integration entirely (#331).

        Inside this block the bus is held from first write to last, so the sequence either
        lands complete or fails without having started.

        TWO CONSTRAINTS, both easy to get wrong:

        1. Everything inside must run on ONE thread. The lock is an RLock, and reentrancy
           is per-thread — so a sequence split across several executor jobs would deadlock
           against itself rather than nest. Call the whole sequence from a single
           hass.async_add_executor_job().
        2. Keep the block short. The poll waits on this same lock, so a long batch delays
           polling for every entity on the connection.

        It is NOT a no-op without a shared connection. That was the original shape, on the
        reasoning that a direct client owns its socket outright and has nothing to contend
        with — true when it was written, false since #398 gave the direct path a
        `_local_bus_lock` and made a whole poll hold it. With the no-op, each write inside
        the batch took and released that lock on its own, so a poll could land between two
        registers of the sequence, and a mid-sequence acquisition could time out with
        authority already granted and no setpoint written — exactly the half-applied
        command this method exists to prevent, reached on the one transport that was
        supposed to be exempt from it.

        Both locks are RLocks, so holding the local one here and re-entering it per write
        behaves identically to the shared path.
        """
        from .const import SHARED_LOCK_TIMEOUT

        lock = (
            self._shared_conn._lock if self._shared_conn is not None
            else self._local_bus_lock
        )
        scope = "shared" if self._shared_conn is not None else "local"
        if not lock.acquire(timeout=SHARED_LOCK_TIMEOUT):
            raise ModbusWriteError(
                0, [], f"Modbus bus busy (lock timeout on {what})"
            )
        self._enter_serial_bus()
        try:
            logger.debug("[BATCH] Holding %s bus for %s", scope, what)
            yield
        finally:
            # Released even if a write inside raised. A leaked lock would stall every
            # subsequent poll on this connection — a worse failure than the one this
            # method exists to prevent.
            try:
                self._leave_serial_bus()
            finally:
                lock.release()
            logger.debug("[BATCH] Released %s bus after %s", scope, what)

    def write_register(self, register: int, value: int,
                       bypass_rate_limit: bool = False) -> bool:
        """Write, holding the bus for the transaction (#398)."""
        with self._bus("write"):
            return self._write_register_locked(register, value, bypass_rate_limit)

    def _write_register_locked(self, register: int, value: int,
                               bypass_rate_limit: bool = False) -> bool:
        """
        Write a single holding register.

        Args:
            register: Register address (relative to base address 0)
            value: Value to write (already scaled as integer)

        Returns:
            bool: True if write successful, False only for WIT rate limiting
                  (which `bypass_rate_limit=True` skips - see below)

        Raises:
            ModbusWriteError: If the write fails, with detailed error information
        """
        try:
            logger.debug(f"[WRITE] Request to write register {register} with value {value}")

            # WIT control rate limiting (v0.4.6) - prevent oscillation
            #
            # `bypass_rate_limit` is for a write that is one step of a larger command, where
            # skipping it leaves the inverter in a state no user asked for. The limit exists
            # to stop the same control being driven back and forth; it was never meant to
            # veto part of a mode change (#400).
            #
            # The case that found it: 30407 selects between the direct setpoint and the TOU
            # roster, and Charge sets it to 1. Hold clears it before writing its roster - but
            # Charge had just stamped 30407's cooldown, so a Hold chosen within 30 s had the
            # clear refused, logged a warning, and then wrote the hold period into the branch
            # that was not selected, leaving the battery charging at 100 %. A fast
            # Charge -> Hold is exactly how someone tries it.
            #
            # Only ever pass this for a write whose absence is worse than its cost. The
            # timestamp below is still updated on success, so a bypassed write does not
            # blind the limiter afterwards.
            # A release - control authority or remote control set back to 0 - is never held
            # back. The limiter stops a control being driven back and forth; refusing the
            # "off" half of that leaves the inverter under remote command, which is the
            # state the user was trying to leave. A WIT owner's disarm 22 s after arming was
            # refused, 30100 stayed 1, and the inverter sat in VPP self-consumption while
            # every automation believed it had been released (#481).
            is_release = register in VPP_RELEASE_REGISTERS and value == 0
            if register in self._wit_control_registers and not bypass_rate_limit and not is_release:
                # NO local `import time` here. It would bind `time` as a local name for the
                # whole function, and this branch is skipped when the write bypasses the
                # limiter - leaving the stamp further down raising UnboundLocalError AFTER
                # the register had been written (#400). `time` is imported at module scope.
                current_time = time.time()
                last_write_time = self._wit_control_last_write.get(register, 0)
                time_since_last_write = current_time - last_write_time

                if time_since_last_write < self._wit_control_rate_limit_seconds:
                    remaining = self._wit_control_rate_limit_seconds - time_since_last_write
                    logger.warning(
                        f"[WIT CTRL] Rate limit: Register {register} write blocked. "
                        f"Must wait {remaining:.1f}s more (30s cooldown between WIT control writes). "
                        f"See docs/WIT_CONTROL_GUIDE.md for details."
                    )
                    return False

                logger.debug(f"[WIT CTRL] Rate limit check passed for register {register}")

            # Shared connection path — acquire hub lock, delegate to hub
            if self._shared_conn is not None:
                from .const import SHARED_LOCK_TIMEOUT
                acquired = self._shared_conn._lock.acquire(timeout=SHARED_LOCK_TIMEOUT)
                if not acquired:
                    raise ModbusWriteError(register, [value], "Shared connection busy (lock timeout on write)")
                try:
                    if not self._shared_conn.ensure_connected():
                        raise ModbusWriteError(
                            register, [value],
                            self._shared_conn.connect_refusal_reason())
                    success = self._shared_conn.write_register(register, value, self.slave_id)
                finally:
                    self._shared_conn._lock.release()
                if not success:
                    raise ModbusWriteError(register, [value], "Shared connection write_register returned error")
                logger.info(f"[WRITE] Successfully wrote value {value} → register {register} (shared conn)")
                if register in self._wit_control_registers:
                    self._wit_control_last_write[register] = time.time()
                    self._check_wit_control_conflicts(register, value)
                return True

            self._ensure_connection("[WRITE]")

            # ---- Perform actual write ---------------------------------------------
            # Modbus FC06 requires an unsigned 16-bit value; convert signed Python int
            if value < 0:
                value = value & 0xFFFF
            logger.debug(f"[WRITE] Sending write_register({register}, {value}) to inverter")

            # Try different keyword arguments for pymodbus version compatibility
            result = None
            try:
                # Preferred for ModbusTcpClient / recent pymodbus
                result = self.client.write_register(address=register, value=value, unit=self.slave_id)
            except TypeError:
                try:
                    # Some versions use 'slave'
                    result = self.client.write_register(address=register, value=value, slave=self.slave_id)
                except TypeError:
                    try:
                        # Older/newer variants may accept 'device_id'
                        result = self.client.write_register(address=register, value=value, device_id=self.slave_id)
                    except TypeError:
                        # Fallback: positional args only
                        result = self.client.write_register(register, value)

            # Handle different pymodbus error APIs
            if result is None:
                error_msg = "No response from inverter"
                logger.error(f'[WRITE] {error_msg}')
                raise ModbusWriteError(register, [value], error_msg)

            if hasattr(result, 'isError') and callable(getattr(result, 'isError')) and result.isError():
                error_msg = _format_modbus_error(result)
                logger.error(f"[WRITE] Inverter responded with error: {error_msg}")
                raise ModbusWriteError(register, [value], error_msg)

            logger.info(f"[WRITE] Successfully wrote value {value} → register {register}")

            # Update WIT cooldown timestamp only after confirmed successful write (F-005)
            if register in self._wit_control_registers:
                self._wit_control_last_write[register] = time.time()
                self._check_wit_control_conflicts(register, value)

            return True
            # -----------------------------------------------------------------------

        except ModbusWriteError:
            raise  # Re-raise our custom exceptions
        except Exception as e:
            error_msg = f"Exception: {type(e).__name__}: {e}"
            logger.error(f"[WRITE] {error_msg}")
            raise ModbusWriteError(register, [value], error_msg)

    def write_single_register_any_fc(self, register: int, value: int) -> bool:
        """Write one register, falling back to FC 0x10 when FC 0x06 is refused.

        Some VPP registers accept only Write Multiple Registers, even for a single value.
        30410 (VPP AC charge enable) is the reported case: on a WIT 8000TL3-HU it rejects
        FC 0x06 and accepts FC 0x10 with count=1 (#353).

        That mattered more than a rejected write usually does, because the caller logged a
        warning and carried on. Every other register in the mode sequence succeeded, so grid
        charging silently never engaged while the control reported success.

        FC 0x06 is tried first deliberately. It is what the rest of the integration uses and
        what most hardware expects; switching everything to FC 0x10 would risk the opposite
        failure on devices that only accept the single-register form. This only adds a second
        attempt where the first is refused outright, so it cannot make a working write worse.
        """
        try:
            if self.write_register(register, value):
                return True
            logger.debug(
                "[FC FALLBACK] register %d refused FC 0x06 (no exception) — trying FC 0x10",
                register,
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug(
                "[FC FALLBACK] register %d raised on FC 0x06 (%s) — trying FC 0x10",
                register, exc,
            )

        try:
            if self.write_registers(register, [value]):
                logger.info(
                    "[FC FALLBACK] register %d accepted FC 0x10 after refusing FC 0x06",
                    register,
                )
                return True
        except Exception as exc:  # noqa: BLE001
            logger.debug("[FC FALLBACK] register %d also refused FC 0x10: %s", register, exc)

        return False

    def write_register_verified(self, register: int, value: int) -> tuple:
        """Write a holding register with read-back verification and retry.

        After each write, reads the register back to confirm the value stuck.
        If the read-back differs, retries up to WRITE_VERIFY_MAX_RETRIES times.
        Reversion can be caused by a ShineWiFi/cloud override, inverter firmware
        rejecting the value, or another controller on the bus.

        Returns:
            tuple of (write_success: bool, value_verified: bool):
            - (True, True)   — write succeeded and read-back confirmed
            - (True, False)  — write succeeded but read-back differs (value reverted)
            - (False, False) — write itself failed (Modbus error)
        """
        # ONE write, then read until it settles. Never re-write.
        #
        # This used to write, wait 0.5 s, read, and write again on a mismatch - up to three
        # times. On an inverter that commits slowly the read-back returns the *previous*
        # value, which is indistinguishable from a reversion, so every write was re-issued
        # two more times for no reason. A reporter dragging a slider produced this on an
        # SPF 6000, each read-back showing the value from the write before it (#402).
        #
        # That is the wrong response twice over. The Modbus write already succeeded - the
        # inverter acknowledged it - so re-writing is speculative, and these registers are
        # likely EEPROM-backed (#392), so it spends a write cycle to learn nothing. A
        # genuine cloud override re-reverts anyway and the extra writes do not win the
        # race; a genuine firmware rejection is deterministic and will refuse them all.
        #
        # So the read-back is now purely diagnostic: write once, then poll the register
        # with a growing delay until it either matches or the budget runs out.
        # write_register returns False for exactly one reason: the WIT control cooldown
        # refused it, and nothing was sent. Verifying that would read back the old value and
        # report it as a reversion - which is what happened, and the coordinator then raised
        # a write-reversion notice blaming the cloud for a write that never left (#481).
        if not self.write_register(register, value):
            return (False, False)

        expected = value & 0xFFFF
        delay = WRITE_VERIFY_DELAY
        last_seen = None
        self.last_write_read_back = 'match'

        for attempt in range(WRITE_VERIFY_MAX_RETRIES):
            time.sleep(delay)

            read_back = self.read_holding_registers(register, 1)
            if read_back is None:
                logger.debug(
                    "[WRITE VERIFY] Could not read back register %d (comm error) - "
                    "treating as unverifiable", register,
                )
                # Not a failure, so (True, True) - but not a confirmation either, and the
                # caller's log line must not call it one (#515).
                self.last_write_read_back = 'unreadable'
                return (True, True)  # Don't fail the write on a read error

            last_seen = read_back[0]
            if last_seen == expected:
                if attempt:
                    logger.debug(
                        "[WRITE VERIFY] Register %d settled to %d after %.1f s - this "
                        "inverter commits slowly, which is normal",
                        register, value, delay * attempt,
                    )
                else:
                    logger.debug("[WRITE VERIFY] Register %d verified (value=%d)", register, value)
                return (True, True)

            # Not there yet. Give it longer before looking again rather than writing again.
            delay = min(delay * 2, WRITE_VERIFY_MAX_DELAY)

        self.last_write_read_back = 'mismatch'
        # Never settled. The write was accepted at the Modbus level and the register still
        # does not hold it, which is the silent-rejection case (#400) or an override.
        logger.warning(
            "[WRITE VERIFY] Register %d: wrote %d, still reads %s after %d checks. The "
            "write was accepted but the value did not stick. Either the inverter firmware "
            "rejected it silently - some models discard out-of-range SOC limits and "
            "voltages this way - the Growatt cloud overwrote it, or a prerequisite "
            "register is not set. No further write was attempted.",
            register, value, last_seen, WRITE_VERIFY_MAX_RETRIES,
        )
        return (True, False)

    def write_registers(self, register: int, values: list) -> bool:
        """Write, holding the bus for the transaction (#398)."""
        with self._bus("write"):
            return self._write_registers_locked(register, values)

    def _write_registers_locked(self, register: int, values: list) -> bool:
        """
        Write multiple consecutive holding registers (Modbus function 0x10).

        Required for atomic multi-register writes such as TOU period configuration
        where all registers (start, end, power) must be written together.

        Note: WIT control rate limiting is intentionally not applied here.
        This method is for TOU period configuration, not WIT control registers
        which use single-register writes via write_register().

        Args:
            register: Starting register address
            values: List of integer values to write to consecutive registers

        Returns:
            bool: True if write successful

        Raises:
            ModbusWriteError: If the write fails, with detailed error information
        """
        try:
            logger.debug(f"[WRITE_MULTI] Request to write {len(values)} registers starting at {register}: {values}")

            if not values:
                raise ModbusWriteError(register, values, "Cannot write empty values list")

            # Shared connection path — acquire hub lock, delegate to hub
            if self._shared_conn is not None:
                from .const import SHARED_LOCK_TIMEOUT
                acquired = self._shared_conn._lock.acquire(timeout=SHARED_LOCK_TIMEOUT)
                if not acquired:
                    raise ModbusWriteError(register, values, "Shared connection busy (lock timeout on write_registers)")
                try:
                    if not self._shared_conn.ensure_connected():
                        raise ModbusWriteError(
                            register, values,
                            self._shared_conn.connect_refusal_reason())
                    success = self._shared_conn.write_registers(register, values, self.slave_id)
                finally:
                    self._shared_conn._lock.release()
                if not success:
                    raise ModbusWriteError(register, values, "Shared connection write_registers returned error")
                logger.info(f"[WRITE_MULTI] Successfully wrote {len(values)} registers starting at {register} (shared conn)")
                return True

            self._ensure_connection("[WRITE_MULTI]")

            # ---- Perform actual write (function 0x10) -----------------------------
            logger.debug(f"[WRITE_MULTI] Sending write_registers({register}, {values}) to inverter")

            result = None
            try:
                result = self.client.write_registers(address=register, values=values, unit=self.slave_id)
            except TypeError:
                try:
                    result = self.client.write_registers(address=register, values=values, slave=self.slave_id)
                except TypeError:
                    try:
                        result = self.client.write_registers(address=register, values=values, device_id=self.slave_id)
                    except TypeError:
                        result = self.client.write_registers(register, values)

            # Handle different pymodbus error APIs
            if result is None:
                error_msg = "No response from inverter"
                logger.error(f'[WRITE_MULTI] {error_msg}')
                raise ModbusWriteError(register, values, error_msg)

            if hasattr(result, 'isError') and callable(getattr(result, 'isError')) and result.isError():
                error_msg = _format_modbus_error(result)
                logger.error(f"[WRITE_MULTI] Inverter responded with error: {error_msg}")
                raise ModbusWriteError(register, values, error_msg)

            logger.info(f"[WRITE_MULTI] Successfully wrote {len(values)} values → registers {register}-{register + len(values) - 1}")
            return True
            # -----------------------------------------------------------------------

        except ModbusWriteError:
            raise  # Re-raise our custom exceptions
        except Exception as e:
            error_msg = f"Exception: {type(e).__name__}: {e}"
            logger.error(f"[WRITE_MULTI] {error_msg}")
            raise ModbusWriteError(register, values, error_msg)

    # ------------------------------------------------------------------
    # Inverter real-time clock — holding registers 45-51 (#393)
    # ------------------------------------------------------------------
    #
    # Protocol V1.39 documents the block as writable:
    #
    #   45 Sys Year | 46 Sys Month | 47 Sys Day
    #   48 Sys Hour | 49 Sys Min   | 50 Sys Sec  | 51 Sys Weekly
    #
    # Confirmed on hardware from two unrelated device classes. An SPH 3600 scan read
    # 2026/8/22 14:08:19 with weekday 6 — 22 August 2026 was a Saturday, so the weekday
    # field counts Monday as 1. A GroHomeManager-X (DTC 82) on a different site read
    # 2026/8/22 09:42:17 in the same registers. The year is the full four digits, not an
    # offset.
    #
    # Off-grid reads the same, and writes are still withheld — but for a narrower reason
    # than this note used to give (#444).
    #
    # An SPF 5000 ES on firmware 067.02 has now been read against a known-good clock:
    #
    #   host  2026-09-14 08:19:35 .. 08:19:38
    #   45: 2026  46: 9  47: 14  48: 8  49: 20  50: 29  51: 0
    #
    # So register 45 reads back the **full four-digit year**, not the offset from 2000 that
    # the off-grid document records, and 46-50 are month/day/hour/minute/second in the same
    # order as V1.39. Reading the off-grid clock is therefore the same operation as reading
    # any other, and is no longer refused. (Register 51 read 0, consistent with the
    # document's Chip Select rather than a weekday; the off-grid weekday is at 72.)
    #
    # Writing was withheld for the same reason a four-digit read could not settle it: V1.39
    # accepts the year as an offset (write 26, read back 2026), an asymmetry in neither
    # protocol document, and there was no way to know which form off-grid wanted without
    # actually writing to one.
    #
    # That measurement now exists. On an SPF 3000-6000 ES PLUS (#443), with a friend at the
    # inverter to watch the front panel:
    #
    #   holding 49 (minute) written 55 -> read back 55, panel showed 55 -> single-register
    #   writes into this block work on off-grid, same as every other family.
    #
    #   holding 45 (year) written 26 -> panel briefly showed 26, then reverted to 2026 on
    #   its own. Written 2027 -> panel showed 2027, read back 2027, held.
    #
    # So off-grid takes the opposite form from V1.39: the full four digits, not an offset.
    # Writing 26 is not refused - it is accepted, displayed, and then quietly discarded,
    # which is a worse failure than an error would have been. write_inverter_time() now
    # writes register 45 as when.year on an off-grid profile and when.year - 2000
    # everywhere else. Confirmed on this one device; SPE shares offgrid_protocol and the
    # same clock block with no reason yet to expect it differs, but has not been tested
    # directly - if it turns out to disagree, that is a real report to want on #443.
    #
    # Note for anyone tempted to cite the old reason: write_inverter_time() writes 45-50
    # only. It has never touched register 51.
    CLOCK_REGISTER_START = 45
    CLOCK_REGISTER_COUNT = 7  # 45-51 inclusive

    # Pacing between the six single-register clock writes. The reference implementation
    # spaces them by 200 ms; these registers are committed individually and are not a
    # burst target.
    CLOCK_WRITE_INTERVAL = 0.2

    # How far the read-back may differ before it is reported. Six paced writes take about a
    # second, and the seconds field is written first-to-last, so the clock legitimately
    # lands a little behind the value asked for.
    CLOCK_VERIFY_TOLERANCE = 5.0

    # Worst-case wall time for the six paced writes including Modbus round-trips. Used
    # only to keep the sequence off a minute boundary; being generous here costs at most
    # this many seconds of waiting, and only on a sync that starts late in a minute.
    CLOCK_WRITE_BUDGET = 6.0

    @property
    def clock_register_start(self) -> int:
        """First register of this profile's clock block.

        45 everywhere except a VPP-only profile, which names 30104 with 'clock_register'.
        The MIN TL-XH2 answers Illegal Function across 0-124, so a read of 45 there always
        failed and the Inverter Clock sensor sat unavailable, while 30104-30109 held the
        right time: a reporter read 26/9/30/20/13/33 against his own clock (#461).
        """
        return self.register_map.get('clock_register', self.CLOCK_REGISTER_START)

    @property
    def is_clock_readable(self) -> bool:
        """Whether this profile's clock can be decoded.

        Every profile, now that the off-grid layout has been read against a known-good
        clock (#444). read_inverter_time() already accepted both year encodings, so the
        only thing that was missing was a device to confirm which one off-grid uses.
        """
        return True

    @property
    def is_clock_writable(self) -> bool:
        """Whether this profile's clock can be *set*.

        True everywhere now. Off-grid used to be excluded because a four-digit read said
        nothing about which form register 45 accepts to write - that was settled on an
        SPF 3000-6000 ES PLUS with a controlled single-register test (#443), and it takes
        the opposite form from V1.39: the full year, not an offset. See the note above
        CLOCK_REGISTER_START, and write_inverter_time() for where the two forms diverge.

        The VPP clock block (MIN TL-XH2) is writable too, in a different way: see
        write_inverter_time() for the single FC16 transaction it needs (#461).
        """
        return True

    def read_inverter_time(self) -> Optional[datetime]:
        """Read the inverter's real-time clock, or None if it cannot be decoded."""
        if not self.is_clock_readable:
            return None

        start = self.clock_register_start
        # 45-51 on V1.39. The VPP block has only the six fields; 30110 is a reserved UINT32.
        count = self.CLOCK_REGISTER_COUNT if start == self.CLOCK_REGISTER_START else 6
        regs = self.read_holding_registers(start, count)
        if not regs or len(regs) < 6:
            logger.debug("[CLOCK] Could not read registers %d-%d", start, start + 5)
            return None

        year, month, day, hour, minute, second = (int(v) for v in regs[:6])

        # Two conventions in the wild for the same register. Most V1.39 devices read back a
        # full four-digit year; some store it as an offset from 2000, which the off-grid
        # protocol documents explicitly. Without this a "26" would decode as the year 26 AD
        # and the drift would come out as two millennia (#393).
        if 0 <= year < 100:
            year += 2000

        try:
            return datetime(year, month, day, hour, minute, second)
        except ValueError as err:
            # A freshly reset or unconfigured inverter can hold zeroes or nonsense here.
            # Returning None rather than raising lets the caller still set the clock.
            logger.debug(
                "[CLOCK] Registers %d-%d do not form a valid date (%s): %s",
                start, start + 5, list(regs[:6]), err,
            )
            return None

    def write_inverter_time(self, when: datetime) -> bool:
        """Set the inverter's real-time clock.

        Follows the method in a published, working ESP32 implementation for an SPH5000
        (cosminpop.uk, Feb 2026), corroborated by an ESPHome forum finding three years
        earlier and by two failures on this tracker:

        **The year is written as `year - 2000`, and read back as the full four digits.**
        Write 26, read 2026. That asymmetry is the whole problem — it is not in either
        protocol document for the V1.39 range, and an earlier version of this method
        detected the format by reading the register, which can only ever produce the
        four-digit form and therefore always wrote a value the inverter rejects (#393).

        **Off-grid takes the opposite form: the full year, not an offset.** Confirmed on an
        SPF 3000-6000 ES PLUS by writing register 45 directly and watching the front panel
        (#443) — `26` is accepted, displayed, and then quietly reverted to what was already
        there; `2027` is accepted and held. Guessing the V1.39 form on an off-grid inverter
        would not have errored, and the front panel would have shown it working, right up
        until the write silently discarded itself.

        Each field is written on its own with FC 0x06, spaced apart, in the reference's
        order. Its author notes that settings registers on that hardware generally need
        FC 0x10 and answer FC 0x06 with Illegal Function, but that the RTC block at 45-50
        is an exception and does take single writes. The same SPF confirmed single writes
        into this block work at all, by writing its minute register and reading it back
        before the year was ever touched.

        The year goes first on purpose. It is the field observed to fail, so a refusal
        leaves the clock untouched rather than half-written — a MIN TL-X reset its RTC to
        the year 2000 when five fields landed and the year did not.
        """
        # Seconds is written last, roughly 1.2-1.5 s after the first field on TCP and
        # longer on a slow gateway. Writing `when.second` therefore lands the clock that
        # far behind: a reporter measured a consistent 1.4-1.6 s residual immediately
        # after every sync, which was this and not his inverter (#393). The seconds value
        # is computed at the moment it is written instead, from elapsed monotonic time.
        #
        # That compensation can only push seconds forward, so it must never cross a minute
        # boundary - the minute has already been written by then. If there is not room in
        # the current minute, wait for the next one and start there.
        if when.second + self.CLOCK_WRITE_BUDGET >= 60:
            wait = 60 - when.second
            logger.debug(
                "[CLOCK] Starting %.0f s late in the minute; waiting for the next one so "
                "the write cannot cross the boundary", when.second,
            )
            time.sleep(wait)
            when = when + timedelta(seconds=wait)

        # Find out whether the inverter can be reached at all before writing anything. A
        # write that never left the adapter returns False exactly like one the inverter
        # refused, and the year's refusal message below then blames the model's firmware.
        # That sent one reporter comparing firmware on two identical inverters when the
        # port simply could not be opened (#501).
        if self._shared_conn is None:
            with self._bus("connect"):
                reachable = self.connect()
            if not reachable:
                raise ModbusConnectionError(
                    "could not open the connection to the inverter (see the log line "
                    "above), so nothing was sent and the clock is exactly as it was"
                )

        # Year first, in whichever form this hardware family takes. Off-grid wants the
        # full four digits; everything else wants the offset from 2000 (#443). Seconds is
        # a placeholder - see below.
        is_offgrid = self.register_map.get('offgrid_protocol', False)
        year_value = when.year if is_offgrid else when.year - 2000
        fields = [
            (self.CLOCK_REGISTER_START,     year_value,       "year"),
            (self.CLOCK_REGISTER_START + 1, when.month,       "month"),
            (self.CLOCK_REGISTER_START + 2, when.day,         "day"),
            (self.CLOCK_REGISTER_START + 3, when.hour,        "hour"),
            (self.CLOCK_REGISTER_START + 4, when.minute,      "minute"),
            (self.CLOCK_REGISTER_START + 5, when.second,      "second"),
        ]

        logger.info(
            "[CLOCK] Setting inverter clock to %s (year written as %d, %s form)",
            when.strftime("%Y-%m-%d %H:%M:%S"), year_value,
            "off-grid" if is_offgrid else "offset",
        )

        # The VPP clock block (30104-30109, MIN TL-XH2) takes all six fields as ONE FC16
        # write. Measured on a MIN 3000TL-XH2 (#461): single-register writes into the block
        # were acknowledged and silently discarded, while one six-register write with the
        # year as 27 set the clock and read back 27/10/2/15/34/22. A single transaction also
        # needs no seconds compensation and cannot leave the clock part-written.
        start = self.clock_register_start
        if start != self.CLOCK_REGISTER_START:
            values = [year_value, when.month, when.day, when.hour, when.minute, when.second]
            if not self.write_registers(start, values):
                raise ModbusWriteError(
                    start, values,
                    f"the inverter refused the clock write to registers {start}-{start + 5}. "
                    f"Nothing was written, so the clock is exactly as it was.",
                )
            self._verify_clock_write(when)
            return True

        started = time.monotonic()

        for index, (register, value, label) in enumerate(fields):
            if index:
                # The reference paces its writes; these registers are not a burst target
                # and the inverter has to commit each one.
                time.sleep(self.CLOCK_WRITE_INTERVAL)

            if label == "second":
                # How long the five preceding writes actually took, rather than an
                # assumption about it - a LoRa bridge is far slower than TCP.
                value = when.second + int(round(time.monotonic() - started))

            if self.write_single_register_any_fc(register, value):
                continue

            if index == 0:
                raise ModbusWriteError(
                    register, [value],
                    f"the inverter refused register {register} (year, written as "
                    f"{value}). Nothing else was written, so the clock is exactly as it "
                    f"was. This model may not allow its clock to be set over Modbus.",
                )

            raise ModbusWriteError(
                register, [value],
                f"register {register} ({label}) was refused after the year had already "
                f"been written, so the clock is now part-updated. Check it in the Growatt "
                f"app.",
            )

        self._verify_clock_write(when)
        return True

    def _verify_clock_write(self, intended: datetime) -> None:
        """Read the clock back and complain if it does not match.

        Compares against the four-digit year, because that is what the register reports
        regardless of the two-digit value used to set it.

        Advisory only — the write has already happened. This exists because a write can be
        acknowledged and quietly discarded, which is how a MIN TL-X reported success for a
        year it never stored.
        """
        actual = self.read_inverter_time()
        if actual is None:
            logger.debug("[CLOCK] Could not read the clock back to verify it")
            return

        drift = abs((actual - intended).total_seconds())
        if drift > self.CLOCK_VERIFY_TOLERANCE:
            logger.warning(
                "[CLOCK] The inverter did not store what was written: asked for %s, reads "
                "%s. The clock may be wrong — check it in the Growatt app before relying "
                "on time-based schedules.",
                intended.strftime("%Y-%m-%d %H:%M:%S"),
                actual.strftime("%Y-%m-%d %H:%M:%S"),
            )
        else:
            logger.info("[CLOCK] Verified: inverter now reads %s",
                        actual.strftime("%Y-%m-%d %H:%M:%S"))


    def _check_wit_control_conflicts(self, register: int, value: int) -> None:
        """
        Check for potential WIT control conflicts (v0.4.6 - Issue #143).

        Detects situations that may cause unstable control behavior:
        - Multiple VPP remote control registers active simultaneously
        - Conflicting control commands within short time windows
        - Potential TOU vs remote control conflicts

        Args:
            register: The register that was just written
            value: The value that was written
        """
        try:
            # Check for multiple active VPP remote controls
            active_controls = []

            # Check if remote power control is being enabled
            if register == 30407 and value == 1:
                active_controls.append("Remote Power Control (30407)")

                # Check if control authority is also enabled
                control_authority = self._register_cache.get(30100, 0)
                if control_authority == 1:
                    active_controls.append("Control Authority (30100)")

            # Check for legacy VPP controls being active
            if register == 202:  # work_mode
                if value > 0:  # 1=charge, 2=discharge
                    active_controls.append(f"Legacy Work Mode (202={value})")

            # Warn if multiple control mechanisms are active
            if len(active_controls) > 1:
                logger.warning(
                    f"[WIT CTRL] Multiple control mechanisms active simultaneously: {', '.join(active_controls)}. "
                    f"This may cause conflicts. See docs/WIT_CONTROL_GUIDE.md for recommended patterns."
                )

            # Detect potential TOU conflicts when enabling remote control
            if register == 30407 and value == 1:
                # Check if any TOU periods are enabled (registers 954, 957, 960, 963, 966, 969)
                tou_enabled_registers = [954, 957, 960, 963, 966, 969]
                tou_periods_active = False

                for tou_reg in tou_enabled_registers:
                    if tou_reg in self._register_cache:
                        # Bit 15 indicates if period is enabled
                        tou_value = self._register_cache[tou_reg]
                        if tou_value & 0x8000:  # Check bit 15
                            tou_periods_active = True
                            break

                if tou_periods_active:
                    logger.warning(
                        f"[WIT CTRL] Remote power control enabled while TOU periods are configured. "
                        f"TOU schedule may override remote commands during scheduled periods. "
                        f"Consider disabling TOU via inverter panel if full remote control is needed."
                    )

        except Exception as e:
            # Don't fail the write if conflict detection has issues
            logger.debug(f"[WIT CTRL] Conflict detection error (non-critical): {e}")

    def _find_register_by_name(self, name: str) -> Optional[int]:
        """Find register address by its name, alias, or maps_to attribute.

        Searches input_registers for a matching register using three strategies:
        1. Exact name match - standard register lookup
        2. Alias match - for 3-phase registers that alias single-phase names
        3. maps_to match - for VPP registers that map to standard sensor names
           (e.g., a VPP register with maps_to='grid_power' resolves when
           looking up 'grid_power')
        """
        input_regs = self.register_map['input_registers']
        for addr, reg_info in input_regs.items():
            if reg_info['name'] == name:
                return addr
            if reg_info.get('alias') == name:
                return addr
            if reg_info.get('maps_to') == name:
                return addr
        return None

    def _resolve_phase_total(self, data, attr: str, total_name: str,
                             phase_names: tuple = ()) -> None:
        """Whole-service value for a quantity the inverter also reports per phase.

        V1.39 lays the storage power-flow range out as R / S / T / Total. Grid import was
        read from `PactouserR` - **one phase** - because on the single-phase hardware it was
        first mapped against, R and Total are the same measurement and the choice was
        invisible. On a three-phase SPH it reports a third of the truth, and on a US
        split-phase HU, half (#419).

        The total is now the primary source. It is not blindly trusted, because we have
        never confirmed 1021 populates on every firmware while we know 1015 does on at
        least one device - so a swap alone could take working users to zero:

            total > 0            -> total          the firmware fills it; authoritative
            sum(phases) > 0      -> sum(phases)    the firmware fills only per-phase
            otherwise            -> 0              genuinely nothing flowing

        **A zero total is never accepted while the phases carry real values.** A zero there
        is a register the firmware does not populate, not a measurement, and publishing it
        would repeat #228 - a plausible number that means nothing.

        Summing rather than preferring R costs nothing and needs no knowledge of the phase
        count: on single-phase, S and T read zero and the sum *is* R.

        Three states, not two. A phase that failed to read is not a phase reading zero, so
        a partial sum is withheld rather than published as a confidently wrong number.
        Quantities with no phase registers mapped degrade to total-only, which is what
        export and load do today.
        """
        addresses = self._find_all_registers_by_name(total_name)
        if not addresses:
            return

        total = None
        for addr in addresses:
            candidate = self._get_register_value(addr)
            if candidate is None:
                continue
            if total is None:
                total = candidate
            if candidate != 0.0:
                total = candidate
                break

        if total:
            self._phase_total_populated.add(attr)
            setattr(data, attr, total)
            return

        # Once the total has read non-zero this session, the firmware fills it, and a zero is
        # a measurement - nothing flowing - not an unpopulated register. The legs exist for
        # firmware that never fills the total; consulting them anyway cost twice on an SPH
        # 10000 TL3 BH-UP whose S/T legs often read garbage. With no import the sum went
        # unknown whenever a leg was withheld, and a leg that got past the guard reached
        # grid import as a multi-megawatt spike (@acsel91, @AzraelsDisk, #446).
        if total is not None and attr in self._phase_total_populated:
            setattr(data, attr, total)
            return

        phase_sum = 0.0
        any_phase_mapped = False
        for phase_name in phase_names:
            phase_addr = self._find_register_by_name(phase_name)
            if phase_addr is None:
                continue
            any_phase_mapped = True
            value = self._get_register_value(phase_addr)
            if value is None:
                # Unread, not zero. Summing what did arrive would understate the total.
                data.unread_fields.add(attr)
                logger.debug(
                    "%s: %s did not read this poll and the total is %s - reporting nothing "
                    "rather than a partial sum", attr, phase_name,
                    "zero" if total is not None else "unavailable",
                )
                return
            phase_sum += value

        if any_phase_mapped and phase_sum:
            logger.debug(
                "%s: total register read %s but the phases sum to %.1f W - the firmware "
                "does not populate the total on this device, using the sum",
                attr, "0" if total is not None else "nothing", phase_sum,
            )
            setattr(data, attr, phase_sum)
            return

        if total is None:
            # Mapped, but no address answered this poll and there are no phase registers to
            # fall back on. This is #384 in the place it costs most: on a metered profile a
            # zero is a balanced site, so a failed read published as 0.0 is indistinguishable
            # from a measurement, and _signed_grid_power() would believe it.
            data.unread_fields.add(attr)
            logger.debug(
                "%s: %s did not read this poll and no phase registers are mapped - "
                "reporting unknown rather than 0", attr, total_name,
            )
            return

        setattr(data, attr, total)

    def _find_all_registers_by_name(self, name: str) -> list[int]:
        """Find ALL register addresses matching a name, alias, or maps_to attribute.

        Returns a list of all matching addresses, sorted by preference:
        1. Fallback ranges first (1000-1999, 3000-3999)
        2. VPP ranges last (31000+)

        This allows smart fallback when VPP registers return zero but fallback registers have valid data.
        """
        input_regs = self.register_map['input_registers']
        matches = []

        for addr, reg_info in input_regs.items():
            if (reg_info['name'] == name or
                reg_info.get('alias') == name or
                reg_info.get('maps_to') == name):
                matches.append(addr)

        # Sort by priority: fallback ranges (1000-3999) before VPP (31000+)
        def register_priority(addr):
            if 1000 <= addr < 4000:  # Fallback ranges
                return 0
            elif addr >= 31000:  # VPP range
                return 1
            else:  # Other ranges
                return 2

        matches.sort(key=register_priority)
        return matches

    def _detect_battery_register_range(self) -> str:
        """Detect which register range contains valid battery data (VPP vs fallback).

        Checks multiple key battery sensors to determine if VPP (31000+) or
        fallback (1000+/3000+) registers contain the active data. This ensures
        consistent register usage across all battery sensors.

        Returns:
            'vpp', 'fallback', 'legacy', or 'unknown'
        """
        if self._battery_range_detected:
            return self._battery_register_range

        # SPF off-grid inverters use legacy 0-97 range only — skip VPP/fallback detection
        # (Issue #204: range scoring only covers 1000-3999 and 31000+, so SPF registers
        # at 0-97 always scored 0 and defaulted to 'fallback', filtering out register 17)
        if self.register_map.get('offgrid_protocol', False):
            self._battery_register_range = 'legacy'
            self._battery_range_detected = True
            logger.debug("Battery register range: legacy (0-999) — offgrid_protocol=True")
            return 'legacy'

        # Key sensors to check for valid data (non-zero indicates active range)
        # Include both naming conventions: battery_*_today_low (most profiles) and
        # discharge_energy_today_low / charge_energy_today_low (SPH TL3 profile)
        test_sensors = [
            'battery_voltage',
            'battery_soc',
            'battery_power_low',
            'battery_discharge_today_low',
            'battery_charge_today_low',
            'discharge_energy_today_low',
            'charge_energy_today_low',
        ]

        vpp_score = 0
        fallback_score = 0

        for sensor_name in test_sensors:
            addresses = self._find_all_registers_by_name(sensor_name)

            for addr in addresses:
                value = self._register_cache.get(addr)
                if value is not None and value > 0:
                    # This register has valid data
                    if addr >= 31000:
                        vpp_score += 1
                        logger.debug(f"VPP range active for {sensor_name}: reg {addr} = {value}")
                    elif 8000 <= addr < 9000:
                        # WIT 8000-range is a native battery range equivalent to VPP
                        vpp_score += 1
                        logger.debug(f"WIT 8000-range active for {sensor_name}: reg {addr} = {value}")
                    elif 1000 <= addr < 4000:
                        fallback_score += 1
                        logger.debug(f"Fallback range active for {sensor_name}: reg {addr} = {value}")

        # Determine winner
        if vpp_score > fallback_score:
            self._battery_register_range = 'vpp'
            logger.info(f"Battery register range detected: VPP (31000+) - VPP score: {vpp_score}, Fallback score: {fallback_score}")
        elif fallback_score > 0:
            self._battery_register_range = 'fallback'
            logger.info(f"Battery register range detected: Fallback (1000-3999) - VPP score: {vpp_score}, Fallback score: {fallback_score}")
        else:
            # Both ranges are zero - default to fallback (more universal)
            self._battery_register_range = 'fallback'
            logger.info(f"Battery register range detected: Fallback (default) - All sensors zero or unavailable")

        self._battery_range_detected = True
        return self._battery_register_range

    def _find_register_by_name_with_fallback(self, name: str) -> Optional[int]:
        """Find register address by name, respecting detected battery register range.

        Similar to _get_register_value_with_fallback() but returns the address instead of the value.
        This is useful when we need the address for debugging or accessing paired registers.

        Args:
            name: The register name to look up (e.g., 'charge_power_low')

        Returns:
            The register address in the preferred range, or None if not found
        """
        addresses = self._find_all_registers_by_name(name)

        if not addresses:
            return None

        # Detect which register range to use (only done once per session)
        preferred_range = self._detect_battery_register_range()

        # Filter addresses by preferred range
        if preferred_range == 'vpp':
            # Prefer VPP range (31000+), then WIT 8000-range (native battery range with no VPP counterpart)
            preferred_addrs = [a for a in addresses if a >= 31000]
            if not preferred_addrs:
                # Also check 8000-range (WIT extended battery registers with no VPP counterpart, e.g. battery_current at 8035)
                preferred_addrs = [a for a in addresses if 8000 <= a < 9000]
                if not preferred_addrs:
                    # Register doesn't exist in VPP or 8000 range - return None to trigger fallback logic
                    return None
        elif preferred_range == 'legacy':
            # Off-grid/SPF: registers in base range 0-999 (Issue #204)
            preferred_addrs = [a for a in addresses if a < 1000]
            if not preferred_addrs:
                # Also check 8000-range as secondary for any legacy models that use it
                preferred_addrs = [a for a in addresses if 8000 <= a < 9000]
                if not preferred_addrs:
                    return None
        else:  # 'fallback' or 'unknown'
            # Prefer fallback range (1000-3999), strict - no fallback
            preferred_addrs = [a for a in addresses if 1000 <= a < 4000]
            if not preferred_addrs:
                # Also check 8000-range as secondary
                preferred_addrs = [a for a in addresses if 8000 <= a < 9000]
                if not preferred_addrs:
                    # Register doesn't exist in fallback range - return None to trigger alternative registers
                    return None

        # Return the first address from preferred range
        return preferred_addrs[0]

    def _get_register_value_with_fallback(self, name: str) -> Optional[float]:
        """Get register value using detected battery register range preference.

        When both VPP (31000+) and fallback (1000+/3000+) registers exist for the same sensor:
        1. On first call, detect which range has valid data by checking multiple key sensors
        2. Use the detected range consistently for all subsequent reads
        3. This prevents mixing VPP and fallback values and handles legitimate zeros correctly

        Args:
            name: The register name to look up (e.g., 'battery_discharge_today_low')

        Returns:
            The scaled register value, or None if no valid value found
        """
        addr = self._find_register_by_name_with_fallback(name)

        if addr is None:
            return None

        value = self._get_register_value(addr)
        preferred_range = self._battery_register_range

        if value is not None:
            logger.debug(f"Using {preferred_range} range register {addr} for '{name}': {value}")

        return value

    def _read_energy_breakdown(self, data: GrowattData) -> None:
        """Read detailed energy breakdown (storage/hybrid models)"""
        try:
            # Energy to user
            addr = self._find_register_by_name('energy_to_user_today_low')
            if addr:
                self._set_from_register(data, 'energy_to_user_today', addr)
            
            addr = self._find_register_by_name('energy_to_user_total_low')
            if addr:
                self._set_from_register(data, 'energy_to_user_total', addr)
            
            # Energy to grid
            # Prefer 32-bit pair (_low suffix); fall back to standalone single register.
            # SPE uses a single 16-bit register for today (Protocol V0.26 reg 45).
            addr = self._find_register_by_name('energy_to_grid_today_low') or \
                   self._find_register_by_name('energy_to_grid_today')
            if addr:
                self._set_from_register(data, 'energy_to_grid_today', addr)

            addr = self._find_register_by_name('energy_to_grid_total_low')
            if addr:
                self._set_from_register(data, 'energy_to_grid_total', addr)
            
            # Load energy
            addr = self._find_register_by_name('load_energy_today_low')
            if addr:
                self._set_from_register(data, 'load_energy_today', addr)
                logger.debug(f"[{self.register_map['name']}@{self.connection_id}] Load energy today from reg {addr}: {data.load_energy_today} kWh (cache: {self._register_cache.get(addr)})")
            else:
                logger.debug(f"[{self.register_map['name']}@{self.connection_id}] load_energy_today_low register not found (expected for off-grid models like SPF)")

            addr = self._find_register_by_name('load_energy_total_low')
            if addr:
                self._set_from_register(data, 'load_energy_total', addr)
                logger.debug(f"[{self.register_map['name']}@{self.connection_id}] Load energy total from reg {addr}: {data.load_energy_total} kWh (cache: {self._register_cache.get(addr)})")

            # Operational discharge energy (SPF off-grid models)
            addr = self._find_register_by_name('op_discharge_energy_today_low')
            if addr:
                self._set_from_register(data, 'op_discharge_energy_today', addr)
                logger.debug(f"[{self.register_map['name']}@{self.connection_id}] Operational discharge energy today from reg {addr}: {data.op_discharge_energy_today} kWh (cache: {self._register_cache.get(addr)})")

            addr = self._find_register_by_name('op_discharge_energy_total_low')
            if addr:
                self._set_from_register(data, 'op_discharge_energy_total', addr)
                logger.debug(f"[{self.register_map['name']}@{self.connection_id}] Operational discharge energy total from reg {addr}: {data.op_discharge_energy_total} kWh (cache: {self._register_cache.get(addr)})")

            # AC Discharge Energy (SPF off-grid models - battery to load via inverter)
            addr = self._find_register_by_name('ac_discharge_energy_today_low')
            if addr:
                self._set_from_register(data, 'ac_discharge_energy_today', addr)
                logger.debug(f"[{self.register_map['name']}@{self.connection_id}] AC discharge energy today from reg {addr}: {data.ac_discharge_energy_today} kWh (cache: {self._register_cache.get(addr)})")

            addr = self._find_register_by_name('ac_discharge_energy_total_low')
            if addr:
                self._set_from_register(data, 'ac_discharge_energy_total', addr)
                logger.debug(f"[{self.register_map['name']}@{self.connection_id}] AC discharge energy total from reg {addr}: {data.ac_discharge_energy_total} kWh (cache: {self._register_cache.get(addr)})")

        except Exception as e:
            logger.debug(f"Energy breakdown not available: {e}")
    
    def _read_battery_data(self, data: GrowattData) -> None:
        """Read battery data (storage/hybrid models)"""
        try:
            # Battery voltage
            # Issue #247: on some WIT firmware variants, VPP register 31214 (maps_to='battery_voltage')
            # reports a spuriously low value (e.g. 5.2 V) while the native 8034 register is correct
            # (53.7 V). Apply the same multi-candidate / largest-plausible-value strategy used for
            # battery_current: read all available voltage registers, discard implausibly low values,
            # and pick the highest (most likely correct) reading.
            _VOLTAGE_LOOKUP_NAMES = (
                'battery_voltage',       # native 8000-range or VPP maps_to (e.g. WIT 8034 / 31214)
                'battery_voltage_bms',   # BMS voltage (WIT-only, typically more accurate)
                'battery_voltage_legacy',
            )
            _VOLTAGE_MIN_V = 10.0    # below this is implausible for any connected battery pack
            _VOLTAGE_MAX_V = 1100.0  # MOD TL3-XH HV batteries operate up to 950V
            _bvr = self._battery_voltage_range

            seen_voltage_addrs: set = set()
            voltage_candidates: list = []
            for _vname in _VOLTAGE_LOOKUP_NAMES:
                # Use _find_all_registers_by_name to get EVERY address for this name
                # (including maps_to matches across all ranges). Previously only one
                # address was returned (the preferred-range winner), so when the VPP range
                # was preferred the native 8000-range register was never evaluated as a
                # candidate — meaning the spurious VPP value was never compared against
                # the correct native value. (Issue #247 root cause)
                for _a in self._find_all_registers_by_name(_vname):
                    if _a not in seen_voltage_addrs:
                        seen_voltage_addrs.add(_a)
                        _v = self._get_register_value(_a)
                        if _v is not None and _VOLTAGE_MIN_V <= _v <= _VOLTAGE_MAX_V:
                            voltage_candidates.append((_a, _v))
                            logger.debug(f"Battery voltage candidate reg {_a} ({_vname}): {_v}V")

            if voltage_candidates:
                _best_addr, _best_val = max(voltage_candidates, key=lambda c: c[1])

                # Validate result against user-selected battery voltage range.
                # The cascade above runs identically regardless of this setting;
                # the selection acts as a post-hoc sanity gate on the winning value.
                if "High-voltage" in _bvr and _best_val < 100:
                    # HV gate: result below 100V on a declared HV system means register 3169
                    # overflowed (16-bit wrap at 655.36V when using 0.01V/unit scale).
                    _corrected = _best_val + 655.36
                    logger.debug(f"Battery voltage {_best_val}V below HV range — overflow correction → {_corrected:.1f}V")
                    _best_val = _corrected
                elif "Standard" in _bvr and _best_val > 600:
                    # Standard gate: result above 600V is implausible for a standard battery.
                    # Try reading register 3169 directly (0.01V/unit, no overflow for <600V).
                    _3169_raw = self._get_register_value(3169)
                    if _3169_raw is not None and _VOLTAGE_MIN_V <= _3169_raw <= 600:
                        logger.debug(f"Battery voltage {_best_val}V outside standard range — using reg 3169 directly: {_3169_raw:.1f}V")
                        _best_val = _3169_raw
                    else:
                        logger.warning(f"Battery voltage {_best_val}V outside expected standard range (<600V); check battery_voltage_range setting")

                data.battery_voltage = _best_val
                logger.debug(f"Battery voltage: {_best_val}V (selected from {len(voltage_candidates)} candidate(s), reg {_best_addr})")
            else:
                # All candidates out of range or absent — fall back to smart-fallback lookup
                value = self._get_register_value_with_fallback('battery_voltage')
                data.battery_voltage = value if value is not None else 0.0

            # Battery current (signed: positive=discharge, negative=charge)
            # Issue #226: some WIT firmware returns a small wrong non-zero on VPP reg 31215
            # while the native reg 8035 carries the correct value.  Rather than a zero-only
            # fallback, read all available registers and pick the one with the largest
            # absolute value (bounded to a plausible ±300 A range).
            _CURRENT_LOOKUP_NAMES = (
                'battery_current_low',   # 32-bit paired VPP (e.g. WIT 31215 via maps_to)
                'battery_current',       # native 8000-range (e.g. WIT 8035)
                'battery_current_legacy',
                'battery_current_3k',    # 3k-range fallback (e.g. WIT 3170)
            )
            _CURRENT_MAX_A = 300.0  # sanity ceiling — discard clearly out-of-range readings

            seen_current_addrs: set = set()
            current_candidates: list = []
            for _cname in _CURRENT_LOOKUP_NAMES:
                # Same fix as voltage: iterate ALL addresses per name so the native
                # 8000-range register is always evaluated alongside the VPP register.
                for _a in self._find_all_registers_by_name(_cname):
                    if _a not in seen_current_addrs:
                        seen_current_addrs.add(_a)
                        _v = self._get_register_value(_a)
                        if _v is not None and abs(_v) <= _CURRENT_MAX_A:
                            current_candidates.append((_a, _v))
                            logger.debug(f"Battery current candidate reg {_a} ({_cname}): {_v}A")

            if current_candidates:
                _best_addr, _best_val = max(current_candidates, key=lambda c: abs(c[1]))
                data.battery_current = _best_val
                logger.debug(f"Battery current: {_best_val}A (selected from {len(current_candidates)} candidate(s), reg {_best_addr})")

                # Record whether the candidates actually agree. Several registers claim to
                # be battery current and on some WIT hardware they disagree wildly - one
                # reporter's inverter returned -0.1 A, 6.3 A and -4.3 A at the same instant
                # (#406). Picking the largest is a guess; what matters here is that the
                # guess must not then be used to validate anything else.
                self._battery_current_candidates_agree = self._candidates_agree(
                    [v for _a, v in current_candidates]
                )
            else:
                data.battery_current = 0.0
                self._battery_current_candidates_agree = False
                # The profile maps a battery current that did not answer (an optional
                # read, #530): unknown, not a measured 0 A.
                if seen_current_addrs:
                    data.unread_fields.add('battery_current')

            # Battery SOC (use smart fallback if multiple ranges available)
            value = self._get_register_value_with_fallback('battery_soc')
            # If preferred-range returns None (e.g. MIN TL-XH: VPP detected for other sensors
            # but 'battery_soc' only exists at 3171 in the 3000-range), fall through to any
            # address named 'battery_soc' so we never cache-freeze when VPP range is latched.
            if value is None:
                for _soc_addr in self._find_all_registers_by_name('battery_soc'):
                    _soc_v = self._get_register_value(_soc_addr)
                    if _soc_v is not None:
                        value = _soc_v
                        logger.debug(
                            "battery_soc preferred-range miss — using fallback reg %d: %.1f%%",
                            _soc_addr, value,
                        )
                        break
            if value is not None:
                data.battery_soc = value
                self._cached_battery_soc = value
            elif self._cached_battery_soc is not None:
                # All register ranges unavailable — use last known value to avoid reporting
                # 0% to battery control consumers. Recovers on next successful range read.
                data.battery_soc = self._cached_battery_soc
                logger.warning(
                    "battery_soc unavailable across all register ranges — "
                    "serving last cached value %.1f%%",
                    self._cached_battery_soc,
                )
            else:
                data.battery_soc = 0.0

            # Battery temperature
            # Use range-aware lookup to respect VPP vs fallback detection
            addr = self._find_register_by_name_with_fallback('battery_temp')
            if addr:
                self._set_from_register(data, 'battery_temp', addr)
                data.battery_temp = self._resolve_battery_temp_scale(addr, data.battery_temp)
                logger.debug(f"Battery temp from reg {addr}: {data.battery_temp}°C")

            # Battery State of Health (WIT-only - only set if register exists in profile)
            addr = self._find_register_by_name('battery_soh')
            if addr:
                value = self._get_register_value(addr)
                if value is not None:
                    setattr(data, 'battery_soh', value)
                    logger.debug(f"Battery SOH from reg {addr}: {value}%")

            # Battery Voltage BMS (WIT-only - more accurate than standard battery_voltage)
            addr = self._find_register_by_name('battery_voltage_bms')
            if addr:
                value = self._get_register_value(addr)
                if value is not None:
                    # Some BMS firmware (e.g. JK BMS DIY) report in whole volts (raw ~54 for 54V)
                    # while the profile scale of 0.1 assumes tenths (raw ~527 for 52.7V).
                    # If the result is ~1/10th of battery_voltage (reg 8034, same 0.1 scale),
                    # multiply by 10 to correct for whole-volt BMS firmware.
                    if data.battery_voltage > 0 and value > 0 and value < data.battery_voltage * 0.2:
                        value = round(value * 10, 1)
                        logger.debug(f"Battery voltage BMS from reg {addr}: whole-volt BMS detected, corrected to {value}V")
                    else:
                        logger.debug(f"Battery voltage BMS from reg {addr}: {value}V")
                    setattr(data, 'battery_voltage_bms', value)

            # Battery power (signed: positive=charging, negative=discharging)
            # Use range-aware lookup to respect VPP vs fallback detection
            addr = self._find_register_by_name_with_fallback('battery_power_low')
            if addr:
                raw_low = self._register_cache.get(addr, 0)
                pair_addr = self._find_register_by_name_with_fallback('battery_power_high')
                raw_high = self._register_cache.get(pair_addr, 0) if pair_addr else 0

                # WIT Battery Power Scale Auto-Detection (before applying scale)
                # Combine raw 32-bit value for detection
                combined_raw = (raw_high << 16) | raw_low
                if combined_raw > 0x7FFFFFFF:  # Handle signed
                    combined_raw = combined_raw - 0x100000000

                # Attempt scale detection if we have V and I data
                if (data.battery_voltage > 0 and data.battery_current != 0
                        and self._battery_scale_detection_applies()):
                    detected_scale = self._detect_battery_power_scale(
                        data.battery_voltage,
                        abs(data.battery_current),
                        abs(combined_raw)
                    )

                # BUGFIX: When battery is truly disconnected/dead (both voltage AND SOC near zero),
                # power registers may contain garbage values that produce astronomical
                # power readings when combined as signed 32-bit (e.g., SPF 5000 ES reports
                # reg77=50000, reg78=0 → combined=-1018167296 → scaled to 101MW).
                # Guard condition: voltage < 10V AND SOC < 5% — both must be near-zero.
                # If SOC > 5%, battery is connected; some SPF hardware reports 0V in certain
                # modes (e.g. bypass/standby) while battery is actually present and active.
                BATTERY_VOLTAGE_THRESHOLD = 10.0  # Volts
                BATTERY_SOC_THRESHOLD = 5.0       # % (below this = battery may be disconnected)
                battery_appears_disconnected = (data.battery_voltage < BATTERY_VOLTAGE_THRESHOLD
                                                and data.battery_soc < BATTERY_SOC_THRESHOLD)
                if battery_appears_disconnected:
                    battery_power = 0.0
                    logger.debug(f"Battery power set to 0W (voltage {data.battery_voltage}V < {BATTERY_VOLTAGE_THRESHOLD}V AND SOC {data.battery_soc}% < {BATTERY_SOC_THRESHOLD}% — battery appears disconnected, ignoring registers HIGH={raw_high} LOW={raw_low})")
                elif self._battery_power_scale_disputed:
                    # This poll's voltage x current has just contradicted the scale about to
                    # be applied, and the override has not committed yet. Publishing anyway
                    # means writing a figure we have measured to be ten times out into a
                    # sensor and its statistics (#434).
                    data.unread_fields.update(
                        ('battery_power', 'charge_power', 'discharge_power')
                    )
                    battery_power = 0.0
                    if not self._battery_power_scale_disputed_warned:
                        self._battery_power_scale_disputed_warned = True
                        logger.warning(
                            "[SCALE] Withholding battery power: voltage x current says the "
                            "profile's documented scale is wrong for this inverter, and the "
                            "corrected scale has not been confirmed yet. It needs three "
                            "consistent readings above %.0f W. The sensor will be unknown "
                            "until then (#434).", _BATTERY_SCALE_MIN_POWER_W,
                        )
                    else:
                        logger.debug(
                            "[SCALE] Battery power withheld again: scale still disputed "
                            "(HIGH=%s LOW=%s)", raw_high, raw_low,
                        )
                else:
                    _bp = self._get_register_value(addr)
                    if _bp is None:
                        # Not read this poll. Coercing to 0 here is worse than elsewhere:
                        # the sign split below would then set BOTH charge and discharge to
                        # zero, which is indistinguishable from an idle battery (#384).
                        data.unread_fields.update(
                            ('battery_power', 'charge_power', 'discharge_power')
                        )
                    battery_power = 0.0 if _bp is None else _bp
                    logger.debug(f"Battery power (signed): HIGH={raw_high} (reg {pair_addr}), LOW={raw_low} (reg {addr}) → {battery_power}W")

                # Apply inversion if configured (for inverters with opposite sign convention)
                if self._invert_battery_power:
                    battery_power = -battery_power
                    logger.debug(f"  → Inverted battery power: {battery_power}W (invert_battery_power=True)")

                # SPF-only: validate sign against inverter status code to correct
                # intermittent hardware sign errors during PV charging (issue #174)
                if self.register_map.get('offgrid_protocol', False):
                    battery_power = self._validate_spf_battery_power_sign(battery_power, data)

                # Split into charge/discharge based on sign
                # Convention: positive=charging, negative=discharging
                if battery_power > 0:
                    data.charge_power = battery_power
                    data.discharge_power = 0.0
                    logger.debug(f"  → Charging: {data.charge_power}W")
                elif battery_power < 0:
                    data.charge_power = 0.0
                    data.discharge_power = abs(battery_power)
                    logger.debug(f"  → Discharging: {data.discharge_power}W")
                else:
                    data.charge_power = 0.0
                    data.discharge_power = 0.0
            else:
                # Fallback: Try old separate charge/discharge registers (SPH series)
                # These registers are absolute values, but may be swapped for opposite convention inverters
                # Use range-aware lookup to respect VPP vs fallback detection
                addr = self._find_register_by_name_with_fallback('charge_power_low')
                if addr:
                    raw_low = self._register_cache.get(addr, 0)
                    pair_addr = self._find_register_by_name_with_fallback('charge_power_high')
                    raw_high = self._register_cache.get(pair_addr, 0) if pair_addr else 0
                    _rcp = self._get_register_value(addr)
                    if _rcp is None:
                        data.unread_fields.add(
                            'discharge_power' if self._invert_battery_power else 'charge_power'
                        )
                    raw_charge_power = 0.0 if _rcp is None else _rcp
                    logger.debug(f"Charge power (raw): HIGH={raw_high} (reg {pair_addr}), LOW={raw_low} (reg {addr}) → {raw_charge_power}W")

                    # Apply swapping if battery power is inverted (opposite convention)
                    if self._invert_battery_power:
                        # Opposite convention: "charge" register contains discharge, "discharge" contains charge
                        data.discharge_power = raw_charge_power
                        logger.debug(f"  → Swapped charge→discharge: {data.discharge_power}W (invert_battery_power=True)")
                    else:
                        data.charge_power = raw_charge_power
                elif data.battery_voltage > 0 and data.battery_current < 0:
                    # Fallback: Calculate from V×I when charging (negative current)
                    data.charge_power = data.battery_voltage * abs(data.battery_current)
                    logger.debug(f"Charge power (calculated): {data.battery_voltage}V × {abs(data.battery_current)}A = {data.charge_power}W")

                addr = self._find_register_by_name_with_fallback('discharge_power_low')
                if addr:
                    raw_low = self._register_cache.get(addr, 0)
                    pair_addr = self._find_register_by_name_with_fallback('discharge_power_high')
                    raw_high = self._register_cache.get(pair_addr, 0) if pair_addr else 0
                    _rdp = self._get_register_value(addr)
                    if _rdp is None:
                        data.unread_fields.add(
                            'charge_power' if self._invert_battery_power else 'discharge_power'
                        )
                    raw_discharge_power = 0.0 if _rdp is None else _rdp
                    logger.debug(f"Discharge power (raw): HIGH={raw_high} (reg {pair_addr}), LOW={raw_low} (reg {addr}) → {raw_discharge_power}W")

                    # Apply swapping if battery power is inverted (opposite convention)
                    if self._invert_battery_power:
                        # Opposite convention: "discharge" register contains charge, "charge" contains discharge
                        data.charge_power = raw_discharge_power
                        logger.debug(f"  → Swapped discharge→charge: {data.charge_power}W (invert_battery_power=True)")
                    else:
                        data.discharge_power = raw_discharge_power
                elif data.battery_voltage > 0 and data.battery_current > 0:
                    # Fallback: Calculate from V×I when discharging (positive current)
                    data.discharge_power = data.battery_voltage * data.battery_current
                    logger.debug(f"Discharge power (calculated): {data.battery_voltage}V × {data.battery_current}A = {data.discharge_power}W")
            
            # Charge energy today
            # Try both naming conventions with smart fallback: "charge_energy_today" and "battery_charge_today"
            value = self._get_register_value_with_fallback('charge_energy_today_low')
            if value is None:
                value = self._get_register_value_with_fallback('battery_charge_today_low')
            if value is not None:
                data.charge_energy_today = value
                # On an off-grid inverter every charge is an AC charge, so the same counter
                # serves both. On a grid-tied hybrid it does not: this register is total
                # battery charge (PV + grid), while AC charge is grid-only and lives at
                # 112-115. Copying it here made AC Charge Energy report battery charge —
                # 13820.7 kWh against a true 7099.8 on the reporter's SPH (#390).
                if self.register_map.get('offgrid_protocol', False):
                    data.ac_charge_energy_today = data.charge_energy_today
                # Log which register was used
                addr = self._find_register_by_name('charge_energy_today_low') or self._find_register_by_name('battery_charge_today_low')
                logger.debug(f"Charge energy today from register {addr}: {data.charge_energy_today} kWh")
            else:
                data.charge_energy_today = 0.0

            # Discharge energy today
            # Try both naming conventions with smart fallback: "discharge_energy_today" and "battery_discharge_today"
            value = self._get_register_value_with_fallback('discharge_energy_today_low')
            if value is None:
                value = self._get_register_value_with_fallback('battery_discharge_today_low')
            if value is not None:
                data.discharge_energy_today = value
                # Log which register was used
                addr = self._find_register_by_name('discharge_energy_today_low') or self._find_register_by_name('battery_discharge_today_low')
                logger.debug(f"Discharge energy today from register {addr}: {data.discharge_energy_today} kWh")
            else:
                data.discharge_energy_today = 0.0

            # Charge energy total
            # Try both naming conventions with smart fallback: "charge_energy_total" and "battery_charge_total"
            value = self._get_register_value_with_fallback('charge_energy_total_low')
            if value is None:
                value = self._get_register_value_with_fallback('battery_charge_total_low')
            if value is not None:
                data.charge_energy_total = value
                # Off-grid only — see the matching note on charge_energy_today above.
                if self.register_map.get('offgrid_protocol', False):
                    data.ac_charge_energy_total = data.charge_energy_total
                # Log which register was used
                addr = self._find_register_by_name('charge_energy_total_low') or self._find_register_by_name('battery_charge_total_low')
                logger.debug(f"Charge energy total from register {addr}: {data.charge_energy_total} kWh")
            else:
                data.charge_energy_total = 0.0

            # Discharge energy total
            # Try both naming conventions with smart fallback: "discharge_energy_total" and "battery_discharge_total"
            value = self._get_register_value_with_fallback('discharge_energy_total_low')
            if value is None:
                value = self._get_register_value_with_fallback('battery_discharge_total_low')
            if value is not None:
                data.discharge_energy_total = value
                # Log which register was used
                addr = self._find_register_by_name('discharge_energy_total_low') or self._find_register_by_name('battery_discharge_total_low')
                logger.debug(f"Discharge energy total from register {addr}: {data.discharge_energy_total} kWh")
            else:
                data.discharge_energy_total = 0.0

            # AC Charge Energy Today (WIT-specific - SPF populates this from charge_energy_today above)
            addr = self._find_register_by_name('ac_charge_energy_today_low')
            if addr:
                raw_low = self._register_cache.get(addr, 0)
                pair_addr = self._find_register_by_name('ac_charge_energy_today_high')
                raw_high = self._register_cache.get(pair_addr, 0) if pair_addr else 0
                self._set_from_register(data, 'ac_charge_energy_today', addr)
                logger.debug(f"AC charge energy today: HIGH={raw_high} (reg {pair_addr}), LOW={raw_low} (reg {addr}) → {data.ac_charge_energy_today} kWh")

            # AC Charge Energy Total (WIT-specific - SPF populates this from charge_energy_total above)
            addr = self._find_register_by_name('ac_charge_energy_total_low')
            if addr:
                raw_low = self._register_cache.get(addr, 0)
                pair_addr = self._find_register_by_name('ac_charge_energy_total_high')
                raw_high = self._register_cache.get(pair_addr, 0) if pair_addr else 0
                self._set_from_register(data, 'ac_charge_energy_total', addr)
                logger.debug(f"AC charge energy total: HIGH={raw_high} (reg {pair_addr}), LOW={raw_low} (reg {addr}) → {data.ac_charge_energy_total} kWh")

            # Grid import on SPF = AC charge + AC discharge (#523); see the profile flag.
            # Set dynamically so the grid energy sensors' hasattr() check sees it only here.
            if self.register_map.get('grid_import_from_ac_energy', False):
                for _period in ('today', 'total'):
                    _target = f'energy_from_grid_{_period}'
                    if self._inherit_unread(
                        data, _target,
                        f'charge_energy_{_period}', f'ac_charge_energy_{_period}',
                        f'ac_discharge_energy_{_period}',
                    ):
                        setattr(data, _target, 0.0)
                        continue
                    setattr(data, _target, round(
                        (getattr(data, f'ac_charge_energy_{_period}', 0) or 0)
                        + (getattr(data, f'ac_discharge_energy_{_period}', 0) or 0), 2))

            if data.battery_voltage > 0:
                logger.debug(f"Battery summary: {data.battery_voltage}V, {data.battery_current}A, {data.battery_soc}%, {data.battery_temp}°C, Charge={data.charge_power}W, Discharge={data.discharge_power}W")

            # Battery clusters 2/3/4 (VPP 31300/31400/31500 — multi-battery models e.g. WIT-XHU, MOD)
            # Only populated when voltage > 0 so hasattr(data, 'batteryN_voltage') is a reliable gate.
            for _bn in (2, 3, 4):
                _pfx = f"battery{_bn}"
                _volt_addr = self._find_register_by_name(f"{_pfx}_voltage")
                if _volt_addr is None:
                    continue
                _volt = self._get_register_value(_volt_addr) or 0.0
                if _volt <= 0:
                    continue
                setattr(data, f"{_pfx}_voltage", _volt)
                for _reg in (
                    f"{_pfx}_power",
                    f"{_pfx}_current_low",
                    f"{_pfx}_soc",
                    f"{_pfx}_soh",
                    f"{_pfx}_temp",
                    f"{_pfx}_charge_energy_today",
                    f"{_pfx}_charge_energy_total",
                    f"{_pfx}_discharge_energy_today",
                    f"{_pfx}_discharge_energy_total",
                    f"{_pfx}_full_charge_capacity",
                ):
                    _addr = self._find_register_by_name(_reg)
                    if _addr is not None:
                        setattr(data, _reg, self._get_register_value(_addr) or 0.0)
                logger.debug(
                    f"Battery {_bn}: {_volt}V "
                    f"SOC={getattr(data, f'{_pfx}_soc', 'N/A')}% "
                    f"P={getattr(data, f'{_pfx}_power', 0):.0f}W"
                )

            # Battery 1's own energy counters (VPP 31202-31209, mapped as *_vpp_*), published
            # only when a second pack is present. The main Battery Charge/Discharge counters
            # are inverter-wide - on a MID 25KTL3-XH with two APX packs they equal pack 1 +
            # pack 2 exactly, on all four - so with two packs there was no per-pack figure for
            # pack 1 (#451). With one pack these would only duplicate the main counters.
            if hasattr(data, 'battery2_voltage'):
                for _field in ('charge_energy_today', 'charge_energy_total',
                               'discharge_energy_today', 'discharge_energy_total'):
                    _addr = self._find_register_by_name(f"{_field}_vpp_low")
                    if _addr is None:
                        continue
                    _value = self._get_register_value(_addr)
                    if _value is None:
                        data.unread_fields.add(f"battery1_{_field}")
                    setattr(data, f"battery1_{_field}", _value or 0.0)

            # BMS Information (SPH HU and other models with BMS monitoring)
            # Registers 1082-1120 contain detailed battery management system data
            bms_attrs = [
                ('bms_status_old', 'BMS Status Old'),
                ('bms_status', 'BMS Status'),
                ('bms_error_old', 'BMS Error Old'),
                ('bms_error', 'BMS Error'),
                ('bms_max_current', 'BMS Max Current'),
                ('bms_gauge_rm', 'BMS Gauge RM'),
                ('bms_gauge_fcc', 'BMS Gauge FCC'),
                ('bms_fw_version', 'BMS FW Version'),
                ('bms_delta_volt', 'BMS Delta Volt'),
                ('bms_cycle_count', 'BMS Cycle Count'),
                ('bms_soh', 'Battery State of Health'),
                ('bms_constant_volt', 'BMS Constant Voltage'),
                ('bms_warn_info_old', 'BMS Warning Old'),
                ('bms_warn_info', 'BMS Warning'),
                ('bms_max_cell_volt', 'BMS Max Cell Voltage'),
                ('bms_min_cell_volt', 'BMS Min Cell Voltage'),
                ('bms_module_num', 'BMS Module Count'),
                ('bms_battery_count', 'BMS Battery Count'),
                ('bms_max_soc', 'BMS Max SOC'),
                ('bms_min_soc', 'BMS Min SOC'),
            ]

            bms_found = False
            for attr_name, friendly_name in bms_attrs:
                addr = self._find_register_by_name(attr_name)
                if addr:
                    value = self._get_register_value(addr)
                    if value is not None:
                        setattr(data, attr_name, value)
                        if not bms_found:
                            logger.debug(f"BMS data available - reading BMS attributes")
                            bms_found = True
                        logger.debug(f"  {friendly_name} from reg {addr}: {value}")

        except Exception as e:
            logger.debug(f"Battery data not available: {e}")

    @staticmethod
    def _peak_shaving_kw(raw: int) -> Optional[float]:
        """Decode a demand-management power limit, or None if it was never configured.

        Returning None matters more than it looks. The register read succeeds — an unset
        limit answers with a ceiling rather than an error — so a caller that trusts the
        read publishes 3000 kW on a 25 kW inverter and nothing anywhere reports a fault
        (#380).
        """
        from .const import PEAK_SHAVING_UNSET_RAW, PEAK_SHAVING_MAX_PLAUSIBLE_KW

        if raw in PEAK_SHAVING_UNSET_RAW:
            return None
        kw = round(raw * 0.1, 1)
        if kw > PEAK_SHAVING_MAX_PLAUSIBLE_KW:
            return None
        return kw

    def _read_peak_shaving(self, data: GrowattData) -> None:
        """MOD/MID TL3-XH peak shaving and demand management (3307-3312, #372).

        Read as one 6-register block: 3307-3312 is contiguous and the two addresses we
        deliberately do not map (3309, 3313) fall inside or beside it, so a block read
        costs no more than the five individual reads would and is gentler on a marginal
        gateway.

        Applies to MID as well as MOD — the MID profile loads the same register map, which
        is how #380 was found.
        """
        try:
            ps_regs = self.read_holding_registers(3307, 6)
            if ps_regs is None or len(ps_regs) < 6:
                return

            data.demand_import_limit = self._peak_shaving_kw(ps_regs[0])
            data.demand_export_limit = self._peak_shaving_kw(ps_regs[1])
            # ps_regs[2] is 3309 — unidentified, deliberately unmapped
            # SOCs are assigned raw: unset is indistinguishable from configured on these
            data.peak_shaving_reserve_soc = int(ps_regs[3])
            data.ac_charge_max_power = self._peak_shaving_kw(ps_regs[4])
            data.grid_charge_stopped_soc = int(ps_regs[5])

            unset = [
                name for name, value in (
                    ("import_limit", data.demand_import_limit),
                    ("export_limit", data.demand_export_limit),
                    ("ac_charge_max", data.ac_charge_max_power),
                ) if value is None
            ]
            if unset:
                logger.debug(
                    "[MOD PEAK] peak shaving not configured for %s (raw %s/%s/%s) — "
                    "these sensors stay unavailable rather than publishing a ceiling",
                    ", ".join(unset), ps_regs[0], ps_regs[1], ps_regs[4],
                )
            logger.debug(
                "[MOD PEAK] import_limit=%s export_limit=%s reserve_soc=%s%% "
                "ac_charge_max=%s grid_charge_stop=%s%%",
                data.demand_import_limit, data.demand_export_limit,
                data.peak_shaving_reserve_soc, data.ac_charge_max_power,
                data.grid_charge_stopped_soc,
            )
        except Exception as e:
            logger.debug(f"Could not read peak shaving registers 3307-3312: {e}")

    def _read_min_tlxh_grid_charge_settings(
        self, data: GrowattData, holding_map: dict[int, dict]
    ) -> None:
        """Read the MIN TL-XH grid-charge controls without assuming the MOD block exists."""
        for address, field in (
            (3311, 'ac_charge_max_power'),
            (3312, 'grid_charge_stopped_soc'),
        ):
            if address not in holding_map:
                continue

            registers = None
            try:
                registers = self.read_holding_registers(address, 1)
            except Exception as e:
                logger.debug("Could not read MIN TL-XH register %d: %s", address, e)

            if registers is None or len(registers) < 1:
                data.unread_fields.add(field)
                continue

            raw = int(registers[0])
            if address == 3311:
                value = self._peak_shaving_kw(raw)
                if value is None:
                    data.unread_fields.add(field)
                    continue
                data.ac_charge_max_power = value
            else:
                data.grid_charge_stopped_soc = raw

            logger.debug("[MIN TL-XH CTRL] %s=%s (raw=%s)", field, getattr(data, field), raw)

    def _read_eps_data(self, data: GrowattData) -> None:
        """Populate EPS / UPS output fields (SPH-TL3 storage range 1067-1079).

        A register that did not read this poll is marked unread rather than left at its
        dataclass default (#384, #450): 0 V on the EPS port would read as a real outage.
        The total is only published when all three phases read.
        """
        from .const import HYBRID_STATUS_OFF_GRID

        if self._find_register_by_name('eps_voltage_r') is None:
            return  # Profile has no EPS registers

        # EPS is supplying the backup port exactly when the hybrid working state is
        # off-grid (7 PV+Bat Off-Grid, 8 Bat Off-Grid) - the same table that drives
        # Grid Connection Status (#474).
        data.eps_active = int(data.status in HYBRID_STATUS_OFF_GRID)

        for attr in ('eps_frequency',
                     'eps_voltage_r', 'eps_voltage_s', 'eps_voltage_t',
                     'eps_current_r', 'eps_current_s', 'eps_current_t'):
            addr = self._find_register_by_name(attr)
            if addr is not None:
                self._set_from_register(data, attr, addr)

        # 1067 reads 0 on-grid while the port itself is live at ~225 V, so 0 is "not
        # measured", not a frequency. Unknown rather than 0 Hz.
        if data.eps_frequency == 0:
            data.unread_fields.add('eps_frequency')

        # 32-bit pairs: _get_register_value on the _low address combines both words
        phases_read = True
        for attr in ('eps_power_r', 'eps_power_s', 'eps_power_t'):
            addr = self._find_register_by_name(f'{attr}_low')
            if addr is None:
                phases_read = False
                continue
            self._set_from_register(data, attr, addr)
            if attr in data.unread_fields:
                phases_read = False

        if phases_read:
            data.eps_power = data.eps_power_r + data.eps_power_s + data.eps_power_t
        else:
            data.unread_fields.add('eps_power')

    def _read_backup_box_data(self, data: GrowattData) -> None:
        """Populate backup box (Growatt SYN) fields from cached 3000-range registers."""
        try:
            # Connection flag — must be read first so sensors.py deferred mechanism
            # can gate the remaining 8 conditional sensors on box_connect_flag == 1.
            addr = self._find_register_by_name('box_connect_flag')
            if addr is None:
                return  # Profile has no backup box registers — skip entirely
            value = self._get_register_value(addr)
            if value is not None:
                data.box_connect_flag = int(value)

            # A register that did not read this poll must not be reported as its default
            # (#450). box_connect_flag lives at 3320, outside the 3281-3298 sub-range these
            # fields share, so a block timeout on that sub-range leaves connect=1 (read fine)
            # sitting next to mode/temp/grid/load silently falling back to their dataclass
            # defaults - 0, which decodes as "Off-Grid" indistinguishably from a genuine
            # reading. Marking the field unread instead makes the sensor unknown for that
            # poll, matching the pattern _set_from_register already uses elsewhere (#384).
            for attr, reg_name in (
                ('box_bypass_status', 'box_bypass_status'),
                ('box_work_mode',     'box_work_mode'),
                ('box_error_code',    'box_error_code'),
                ('box_warning_code',  'box_warning_code'),
                ('box_relay_status',  'box_relay_status'),
            ):
                a = self._find_register_by_name(reg_name)
                if a is not None:
                    v = self._get_register_value(a)
                    if v is not None:
                        setattr(data, attr, int(v))
                    else:
                        data.unread_fields.add(attr)

            for attr, reg_name in (
                ('box_temperature',   'box_temperature'),
                ('box_grid_voltage',  'box_grid_voltage'),
            ):
                a = self._find_register_by_name(reg_name)
                if a is not None:
                    v = self._get_register_value(a)
                    if v is not None:
                        setattr(data, attr, float(v))
                    else:
                        data.unread_fields.add(attr)

            # 32-bit paired: call _get_register_value on the _low address
            for attr, low_name in (
                ('box_grid_power', 'box_grid_power_low'),
                ('box_load_power', 'box_load_power_low'),
            ):
                a = self._find_register_by_name(low_name)
                if a is not None:
                    v = self._get_register_value(a)
                    if v is not None:
                        setattr(data, attr, float(v))
                    else:
                        data.unread_fields.add(attr)

            if data.box_connect_flag:
                logger.debug(
                    "Backup box: connect=%d bypass=%d mode=%d temp=%.0f°C "
                    "grid=%.0fW load=%.0fW relay=%d",
                    data.box_connect_flag, data.box_bypass_status, data.box_work_mode,
                    data.box_temperature, data.box_grid_power, data.box_load_power,
                    data.box_relay_status,
                )
        except Exception as e:
            logger.debug(f"Backup box data not available: {e}")

    def _read_device_info(self, data: GrowattData) -> None:
        """Read device info from holding registers"""

        # Get holding register map once so we can use it even if 0–19 read fails
        holding_map = self.register_map.get("holding_registers", {})

        # --- Device info (0–19) ---
        holding_regs = self.read_holding_registers(0, 20)
        if holding_regs is None:
            logger.debug("Could not read holding registers 0–19 for device info")
        else:
            try:
                # Firmware version at register 3
                if len(holding_regs) > 3 and 3 in holding_map:
                    fw_version = holding_regs[3]
                    data.firmware_version = f"{fw_version >> 8}.{fw_version & 0xFF}"

                # Serial number from registers 9-13 (legacy range, used by TL-X and base models)
                if len(holding_regs) > 13:
                    serial_parts = []
                    for i in range(9, 14):
                        if i < len(holding_regs):
                            reg_val = holding_regs[i]
                            # Convert 16-bit register to 2 ASCII characters
                            if reg_val > 0:
                                char1 = (reg_val >> 8) & 0xFF
                                char2 = reg_val & 0xFF
                                if char1 > 0 and 32 <= char1 <= 126:
                                    serial_parts.append(chr(char1))
                                if char2 > 0 and 32 <= char2 <= 126:
                                    serial_parts.append(chr(char2))
                    data.serial_number = ''.join(serial_parts).rstrip('\x00')
            except Exception as e:
                logger.warning(f"Error reading device info: {e}")

        # VPP-range models (TL-XH, MOD, WIT) store serial in holding registers 3001-3005.
        # Try that range and override the legacy serial if it returns a valid result.
        _VPP_SERIAL_MAPS = ('TL_XH', 'MOD_', 'WIT_')
        if any(m in self.register_map_name for m in _VPP_SERIAL_MAPS):
            try:
                vpp_serial_regs = self.read_holding_registers(3001, 5)  # 5 regs = 10 ASCII chars
                if vpp_serial_regs is not None and len(vpp_serial_regs) >= 5:
                    vpp_parts = []
                    for reg_val in vpp_serial_regs:
                        for byte_val in ((reg_val >> 8) & 0xFF, reg_val & 0xFF):
                            if 32 <= byte_val <= 126:
                                vpp_parts.append(chr(byte_val))
                    vpp_serial = ''.join(vpp_parts).strip()
                    # Validate: reasonable length and starts with two letters (Growatt serial format)
                    if len(vpp_serial) >= 4 and vpp_serial[:2].isalpha():
                        data.serial_number = vpp_serial
                        logger.debug("[DEVICE INFO] VPP serial (3001-3005): %s", vpp_serial)
                    else:
                        logger.debug("[DEVICE INFO] VPP serial read returned unexpected data, keeping legacy: %r", vpp_serial)
            except Exception as e:
                logger.debug("[DEVICE INFO] VPP serial read failed, keeping legacy: %s", e)

        # --- BLU / LBU energy priority (116) --- SPF only, gated on the profile (#437)
        #
        # Read rather than left write-only so the select shows what the inverter is
        # actually set to. Gated on the register being in the profile, because it is a
        # documented off-grid register that only SPF maps - nothing else should pay for
        # the read, and firmware older than 100.08/101.07 does not have the setting.
        if 116 in holding_map:
            try:
                blu_lbu = self.read_holding_registers(116, 1)
                if blu_lbu is not None and len(blu_lbu) >= 1:
                    data.spf_blu_lbu_mode = int(blu_lbu[0])
                    logger.debug("[SPF] BLU/LBU mode (116): %s", data.spf_blu_lbu_mode)
                else:
                    data.unread_fields.add('spf_blu_lbu_mode')
            except Exception as e:
                data.unread_fields.add('spf_blu_lbu_mode')
                logger.debug("Could not read BLU/LBU mode register 116: %s", e)

        # --- Export control (122–123) --- ALWAYS ATTEMPTED
        if 122 in holding_map or 123 in holding_map:
            try:
                export_regs = self.read_holding_registers(122, 2)
                logger.debug("[EXPORT CTRL] Raw export_regs from 122–123: %r", export_regs)

                if export_regs is not None and len(export_regs) >= 2:
                    if 122 in holding_map:
                        data.export_limit_mode = int(export_regs[0])
                    if 123 in holding_map:
                        data.export_limit_power = int(export_regs[1])

                    logger.debug("[EXPORT CTRL] Read export control: mode=%s, power=%s",
                               data.export_limit_mode, data.export_limit_power)
            except Exception as e:
                logger.debug(f"Could not read export control registers: {e}")

        # --- Active Power Rate (3) --- Read if present in profile
        if 3 in holding_map:
            try:
                power_rate_regs = self.read_holding_registers(3, 1)
                logger.debug("[POWER CTRL] Raw active_power_rate from reg 3: %r", power_rate_regs)

                if power_rate_regs is not None and len(power_rate_regs) >= 1:
                    data.active_power_rate = int(power_rate_regs[0])
                    data.max_output_power_rate = data.active_power_rate  # Alias for number entity
                    logger.debug("[POWER CTRL] Read active_power_rate: %s%%", data.active_power_rate)
                else:
                    # Unknown, not the dataclass default of 100 - a firmware that refuses
                    # holding 3 would otherwise show a rate nobody read (#524).
                    data.unread_fields.add('max_output_power_rate')
            except Exception as e:
                data.unread_fields.add('max_output_power_rate')
                logger.debug(f"Could not read active_power_rate register: {e}")

        # --- PV Startup Voltage (holding 17, MIC MIN-range) --- Read if present in profile
        # Confirmed on a MIC 2000TL-X: reg 17 holds the PV connect voltage as x0.1 V.
        # Left undeclared on GrowattData (like max_output_power_rate) so it reads
        # 'unknown' until a poll populates it, rather than a misleading 0.
        if 17 in holding_map:
            try:
                start_v_regs = self.read_holding_registers(17, 1)
                if start_v_regs is not None and len(start_v_regs) >= 1:
                    data.pv_start_voltage = int(start_v_regs[0])
                    logger.debug("[PV START] Read pv_start_voltage: raw=%d (%.1f V)",
                                 data.pv_start_voltage, data.pv_start_voltage * 0.1)
                else:
                    data.unread_fields.add('pv_start_voltage')
            except Exception as e:
                data.unread_fields.add('pv_start_voltage')
                logger.debug(f"Could not read pv_start_voltage register 17: {e}")

        # --- WIT Export Limit W (holding 203) ---
        if 203 in holding_map:
            try:
                export_w_regs = self.read_holding_registers(203, 1)
                if export_w_regs is not None and len(export_w_regs) >= 1:
                    data.export_limit_w = int(export_w_regs[0])
                    logger.debug("[WIT CTRL] Read export_limit_w: %dW", data.export_limit_w)
            except Exception as e:
                logger.debug(f"Could not read export_limit_w register 203: {e}")

        # --- Export Limit Fallback Power Rate (holding 3000, TL-X / TL-XH) ---
        if 3000 in holding_map:
            try:
                elfpr_regs = self.read_holding_registers(3000, 1)
                if elfpr_regs is not None and len(elfpr_regs) >= 1:
                    data.export_limit_failed_power_rate = int(elfpr_regs[0])
                    logger.debug("[EXPORT CTRL] export_limit_failed_power_rate raw=%d (%.1f%%)",
                                 data.export_limit_failed_power_rate,
                                 data.export_limit_failed_power_rate * 0.1)
            except Exception as e:
                logger.debug(f"Could not read export_limit_failed_power_rate register 3000: {e}")

        # --- Dry Contact Controls (holding 3016/3017/3019, SPH/MIN TL-X/TL-XH) ---
        # Read as a 4-register block (3016–3019); index 2 (reg 3018 = tl_xh_priority_mode) is skipped.
        if any(reg in holding_map for reg in [3016, 3017, 3019]):
            try:
                dc_regs = self.read_holding_registers(3016, 4)
                if dc_regs is not None and len(dc_regs) >= 4:
                    if 3016 in holding_map:
                        data.dry_contact_enable = int(dc_regs[0])
                    if 3017 in holding_map:
                        data.dry_contact_on_rate = int(dc_regs[1])
                    if 3019 in holding_map:
                        data.dry_contact_off_rate = int(dc_regs[3])
                    logger.debug("[DRY CONTACT CTRL] enable=%d on_rate=%d off_rate=%d",
                                 data.dry_contact_enable, data.dry_contact_on_rate, data.dry_contact_off_rate)
            except Exception as e:
                logger.debug(f"Could not read dry contact control registers 3016-3019: {e}")

        # --- SPF Off-Grid Controls --- Read if present in profile
        # Read registers 1, 2, 8 (output config, charge config, AC input mode)
        if any(reg in holding_map for reg in [1, 2, 8]):
            try:
                spf_ctrl_regs = self.read_holding_registers(1, 8)
                logger.debug("[SPF CTRL] Raw SPF control regs 1-8: %r", spf_ctrl_regs)

                if spf_ctrl_regs is not None and len(spf_ctrl_regs) >= 8:
                    if 1 in holding_map:
                        data.output_config = int(spf_ctrl_regs[0])
                    if 2 in holding_map:
                        data.charge_config = int(spf_ctrl_regs[1])
                    if 8 in holding_map:
                        data.ac_input_mode = int(spf_ctrl_regs[7])
                    logger.debug("[SPF CTRL] output_config=%s, charge_config=%s, ac_input_mode=%s",
                               data.output_config, data.charge_config, data.ac_input_mode)
            except Exception as e:
                logger.debug(f"Could not read SPF control registers 1-8: {e}")

        # Read battery configuration registers (34-39)
        #
        # One block of six rather than 34 on its own plus 37-39: the addresses are
        # contiguous and 35/36 (bulk and float charge voltage) sit between them unmapped, so
        # a single read costs no more round trips than the old three-register one and is
        # gentler on a marginal gateway.
        if any(reg in holding_map for reg in [34, 37, 38, 39]):
            try:
                battery_ctrl_regs = self.read_holding_registers(34, 6)
                logger.debug("[SPF CTRL] Raw battery ctrl regs 34-39: %r", battery_ctrl_regs)

                if battery_ctrl_regs is not None and len(battery_ctrl_regs) >= 6:
                    if 34 in holding_map:
                        data.max_charge_current = int(battery_ctrl_regs[0])
                    if 35 in holding_map:
                        data.bulk_charge_voltage = int(battery_ctrl_regs[1])
                    if 36 in holding_map:
                        data.float_charge_voltage = int(battery_ctrl_regs[2])
                    if 37 in holding_map:
                        data.bat_low_to_uti = int(battery_ctrl_regs[3])
                    if 38 in holding_map:
                        data.ac_charge_current = int(battery_ctrl_regs[4])
                    if 39 in holding_map:
                        data.battery_type = int(battery_ctrl_regs[5])
                    logger.debug(
                        "[SPF CTRL] max_charge_current=%s, bat_low_to_uti=%s, "
                        "ac_charge_current=%s, battery_type=%s",
                        data.max_charge_current, data.bat_low_to_uti,
                        data.ac_charge_current, data.battery_type,
                    )
            except Exception as e:
                logger.debug(f"Could not read battery control registers 34-39: {e}")

        # Read battery cut-off (82) and generator charge current (83), then AC to battery
        # voltage (95). 82 and 83 are adjacent, so the pair costs the round trip that 83
        # alone used to.
        if 82 in holding_map or 83 in holding_map:
            try:
                cutoff_gen_regs = self.read_holding_registers(82, 2)
                logger.debug("[SPF CTRL] Raw regs 82-83: %r", cutoff_gen_regs)

                if cutoff_gen_regs is not None and len(cutoff_gen_regs) >= 2:
                    if 82 in holding_map:
                        data.bat_low_cutoff = int(cutoff_gen_regs[0])
                        logger.debug("[SPF CTRL] bat_low_cutoff=%s", data.bat_low_cutoff)
                    if 83 in holding_map:
                        gen_raw = int(cutoff_gen_regs[1])
                        if gen_raw >= self.GEN_CHARGE_CURRENT_NOT_SUPPORTED:
                            # 0xFFFF, not a charge limit. Leave the field unset and mark it
                            # unread so the entity goes unknown rather than publishing
                            # 65535 A into a control the user can then try to write back.
                            data.unread_fields.add('gen_charge_current')
                            logger.debug(
                                "[SPF CTRL] gen_charge_current raw %d is the all-ones "
                                "not-supported pattern; withholding it (#444)", gen_raw,
                            )
                        else:
                            data.gen_charge_current = gen_raw
                            logger.debug("[SPF CTRL] gen_charge_current=%s A", data.gen_charge_current)
            except Exception as e:
                logger.debug(f"Could not read battery cut-off / gen charge registers 82-83: {e}")

        if 95 in holding_map:
            try:
                ac_to_bat_regs = self.read_holding_registers(95, 1)
                logger.debug("[SPF CTRL] Raw ac_to_bat_volt from reg 95: %r", ac_to_bat_regs)

                if ac_to_bat_regs is not None and len(ac_to_bat_regs) >= 1:
                    data.ac_to_bat_volt = int(ac_to_bat_regs[0])
                    logger.debug("[SPF CTRL] ac_to_bat_volt=%s", data.ac_to_bat_volt)
            except Exception as e:
                logger.debug(f"Could not read ac_to_bat_volt register: {e}")

        # --- SPH/SPM Battery Control registers (1000+ range) ---
        # Priority Mode (1044 for SPH/SPH-TL3, 30476 for WIT)
        #
        # Only where the profile has no live input register for it. MOD/MID-XH maps both
        # input 3144 (the mode in force) and holding 30476, which there is the VPP *default*
        # mode and read 0 on a MID 25KTL3-XH in Load, Grid and Battery First alike. Read
        # here, it overwrote 3144 on every poll and Priority Mode never left Load First
        # (#475).
        priority_addr = 1044 if 1044 in holding_map else (30476 if 30476 in holding_map else None)
        if self._find_register_by_name('priority_mode') is not None:
            priority_addr = None
        if priority_addr:
            try:
                priority_regs = self.read_holding_registers(priority_addr, 1)
                if priority_regs is not None and len(priority_regs) >= 1:
                    data.priority_mode = int(priority_regs[0])
                    profile_name = "WIT" if priority_addr == 30476 else "SPH"
                    logger.debug("[%s CTRL] priority_mode=%s", profile_name, data.priority_mode)
            except Exception as e:
                logger.debug(f"Could not read priority_mode register {priority_addr}: {e}")

        # --- Grid-side measurement link (MeterLink, holding 180) ---
        #
        # V1.39 documents 180 as MeterLink, "whether to elect the meter", R/W, 0 = Missed,
        # 1 = Received. It reports whether the grid-side measurement source is being
        # received. WHICH source that is - a Growatt meter or an external CT - is chosen by
        # bCTMode (holding 1037: 0 = WiredCT, 1 = WirelessCT, 2 = METER), and all three
        # report through the same 8081-8084 registers, so this one flag covers every
        # grid-side arrangement the manual describes.
        #
        # _signed_grid_power() needs it before it can believe a meter reading of zero: on a
        # profile declaring `grid_flow_from_meter_only`, 0/0 is a balanced site only if
        # something is actually measuring. A site with neither meter nor CT - the manual's
        # "Zero export to GRID" arrangement, where output is restricted to the LOAD port
        # and no meter is required - reads the same 0/0 and means the opposite.
        #
        # The INPUT register at 180 is NOT usable for this. On a reference WIT whose meter
        # was demonstrably live (8.6 kW of export through 8081-8084 earlier the same day),
        # input 180 read 0 while holding 180 read 1 in the same second. Two registers
        # claiming one quantity and disagreeing are separate sources (only divergence proves
        # that), and the holding one is the one tracking reality.
        #
        # bCTMode is not read: V1.39 marks it write-only, and it read 0 on the same unit
        # whose measurement is live, so a read of it proves nothing either way.
        if self.register_map.get('grid_flow_from_meter_only'):
            meter_link_addr = next(
                (addr for addr, info in holding_map.items()
                 if info.get('name') == 'meter_link_set'), None)
            if meter_link_addr is not None:
                try:
                    meter_link_regs = self.read_holding_registers(meter_link_addr, 1)
                    if meter_link_regs is not None and len(meter_link_regs) >= 1:
                        data.meter_link = int(meter_link_regs[0])
                        logger.debug("[METER] meter_link=%s (0=Missed, 1=Received)",
                                     data.meter_link)
                except Exception as e:
                    # Left as None, which keeps the profile-level rule. One dropped read
                    # must not turn into "this site has no meter".
                    logger.debug("Could not read meter_link register %s: %s",
                                 meter_link_addr, e)

        # Load First Battery Minimum SOC (register 608 — undocumented, SPH hybrid only)
        if 608 in holding_map:
            try:
                load_first_regs = self.read_holding_registers(608, 1)
                if load_first_regs is not None and len(load_first_regs) >= 1:
                    data.load_first_battery_minimum_soc = int(load_first_regs[0])
                    logger.debug("[SPH CTRL] load_first_battery_minimum_soc=%s%%",
                                 data.load_first_battery_minimum_soc)
            except Exception as e:
                logger.debug(f"Could not read load_first_battery_minimum_soc register 608: {e}")

        # Discharge Control (1070-1071)
        if any(reg in holding_map for reg in [1070, 1071]):
            try:
                discharge_regs = self.read_holding_registers(1070, 2)
                if discharge_regs is not None and len(discharge_regs) >= 2:
                    if 1070 in holding_map:
                        data.discharge_power_rate = int(discharge_regs[0])
                    if 1071 in holding_map:
                        data.discharge_stopped_soc = int(discharge_regs[1])
                    logger.debug("[SPH CTRL] discharge_power_rate=%s%%, discharge_stopped_soc=%s%%",
                               data.discharge_power_rate, data.discharge_stopped_soc)
            except Exception as e:
                logger.debug(f"Could not read discharge control registers: {e}")

        # Charge Control (1090-1092)
        if any(reg in holding_map for reg in [1090, 1091, 1092]):
            try:
                charge_regs = self.read_holding_registers(1090, 3)
                if charge_regs is not None and len(charge_regs) >= 3:
                    if 1090 in holding_map:
                        data.charge_power_rate = int(charge_regs[0])
                    if 1091 in holding_map:
                        data.charge_stopped_soc = int(charge_regs[1])
                    if 1092 in holding_map:
                        data.ac_charge_enable = int(charge_regs[2])
                    logger.debug("[SPH CTRL] charge_power_rate=%s%%, charge_stopped_soc=%s%%, ac_charge_enable=%s",
                               data.charge_power_rate, data.charge_stopped_soc, data.ac_charge_enable)
            except Exception as e:
                logger.debug(f"Could not read charge control registers: {e}")

        # Time Period Controls (1100-1108)
        if any(reg in holding_map for reg in range(1100, 1109)):
            try:
                time_period_regs = self.read_holding_registers(1100, 9)
                if time_period_regs is not None and len(time_period_regs) >= 9:
                    if 1100 in holding_map:
                        data.time_period_1_start = int(time_period_regs[0])
                    if 1101 in holding_map:
                        data.time_period_1_end = int(time_period_regs[1])
                    if 1102 in holding_map:
                        data.time_period_1_enable = int(time_period_regs[2])
                    if 1103 in holding_map:
                        data.time_period_2_start = int(time_period_regs[3])
                    if 1104 in holding_map:
                        data.time_period_2_end = int(time_period_regs[4])
                    if 1105 in holding_map:
                        data.time_period_2_enable = int(time_period_regs[5])
                    if 1106 in holding_map:
                        data.time_period_3_start = int(time_period_regs[6])
                    if 1107 in holding_map:
                        data.time_period_3_end = int(time_period_regs[7])
                    if 1108 in holding_map:
                        data.time_period_3_enable = int(time_period_regs[8])
                    logger.debug("[SPH CTRL] time_period_1: %s-%s (enabled=%s), time_period_2: %s-%s (enabled=%s), time_period_3: %s-%s (enabled=%s)",
                               data.time_period_1_start, data.time_period_1_end, data.time_period_1_enable,
                               data.time_period_2_start, data.time_period_2_end, data.time_period_2_enable,
                               data.time_period_3_start, data.time_period_3_end, data.time_period_3_enable)
            except Exception as e:
                logger.debug(f"Could not read time period control registers: {e}")

        # SPH GEN3 Battery First / Grid First extended slots 4-6. 1018-1026 and 1027-1035:
        # one register later than Protocol V1.39 prints, measured on an SPH3600 (#484).
        for _base, _kind, _label in ((1018, 'batt', 'Battery'), (1027, 'grid', 'Grid')):
            if not any(reg in holding_map for reg in range(_base, _base + 9)):
                continue
            try:
                _slot_regs = self.read_holding_registers(_base, 9)
                if _slot_regs is not None and len(_slot_regs) >= 9:
                    for _i, (_period, _part) in enumerate(
                            (p, part) for p in (4, 5, 6) for part in ('start', 'end', 'enable')):
                        if _base + _i in holding_map:
                            setattr(data, f"{_kind}_first_time_period_{_period}_{_part}",
                                    int(_slot_regs[_i]))
                    logger.debug("[SPH CTRL] %s First periods 4-6 loaded", _label)
            except Exception as e:
                logger.debug(f"Could not read {_label} First extended time period registers "
                             f"{_base}-{_base + 8}: {e}")

        # SPH GEN3 Grid First extended slots 7-9 (registers 1080-1088)
        if any(reg in holding_map for reg in range(1080, 1089)):
            try:
                gf79_regs = self.read_holding_registers(1080, 9)
                if gf79_regs is not None and len(gf79_regs) >= 9:
                    if 1080 in holding_map: data.grid_first_time_period_7_start  = int(gf79_regs[0])
                    if 1081 in holding_map: data.grid_first_time_period_7_end    = int(gf79_regs[1])
                    if 1082 in holding_map: data.grid_first_time_period_7_enable = int(gf79_regs[2])
                    if 1083 in holding_map: data.grid_first_time_period_8_start  = int(gf79_regs[3])
                    if 1084 in holding_map: data.grid_first_time_period_8_end    = int(gf79_regs[4])
                    if 1085 in holding_map: data.grid_first_time_period_8_enable = int(gf79_regs[5])
                    if 1086 in holding_map: data.grid_first_time_period_9_start  = int(gf79_regs[6])
                    if 1087 in holding_map: data.grid_first_time_period_9_end    = int(gf79_regs[7])
                    if 1088 in holding_map: data.grid_first_time_period_9_enable = int(gf79_regs[8])
                    logger.debug("[SPH CTRL] Grid First periods 7-9 loaded")
            except Exception as e:
                logger.debug(f"Could not read Grid First extended time period registers 1080-1088: {e}")

        # MOD TL3-XH TOU schedule (FC04 holding registers 3038-3045)
        if 3038 in holding_map:
            try:
                tou_regs = self.read_holding_registers(3038, 8)
                if tou_regs is not None and len(tou_regs) >= 8:
                    data.mod_tou_1_start = int(tou_regs[0])
                    data.mod_tou_1_end   = int(tou_regs[1])
                    data.mod_tou_2_start = int(tou_regs[2])
                    data.mod_tou_2_end   = int(tou_regs[3])
                    data.mod_tou_3_start = int(tou_regs[4])
                    data.mod_tou_3_end   = int(tou_regs[5])
                    data.mod_tou_4_start = int(tou_regs[6])
                    data.mod_tou_4_end   = int(tou_regs[7])
                    logger.debug("[MOD TOU] periods 1-4 start: %s %s %s %s, end: %s %s %s %s",
                                 data.mod_tou_1_start, data.mod_tou_2_start, data.mod_tou_3_start, data.mod_tou_4_start,
                                 data.mod_tou_1_end, data.mod_tou_2_end, data.mod_tou_3_end, data.mod_tou_4_end)
            except Exception as e:
                logger.debug(f"Could not read MOD TOU registers 3038-3045: {e}")

        # MOD GEN4 Allow Grid Charge gate (register 3049)
        if 3049 in holding_map:
            try:
                agc_regs = self.read_holding_registers(3049, 1)
                if agc_regs is not None and len(agc_regs) >= 1:
                    data.allow_grid_charge = int(agc_regs[0])
                    logger.debug("[MOD TOU] allow_grid_charge=%s", data.allow_grid_charge)
            except Exception as e:
                logger.debug(f"Could not read allow_grid_charge register 3049: {e}")

        # MOD/MIN Grid First discharge rate (register 3036)
        if 3036 in holding_map:
            try:
                gfdr_regs = self.read_holding_registers(3036, 1)
                if gfdr_regs is not None and len(gfdr_regs) >= 1:
                    data.grid_first_discharge_power_rate = int(gfdr_regs[0])
                    logger.debug("[MOD CTRL] grid_first_discharge_power_rate=%s%%", data.grid_first_discharge_power_rate)
            except Exception as e:
                logger.debug(f"Could not read grid_first_discharge_power_rate register 3036: {e}")

        # MOD/MIN Battery First charge rate (register 3047)
        if 3047 in holding_map:
            try:
                bfcr_regs = self.read_holding_registers(3047, 1)
                if bfcr_regs is not None and len(bfcr_regs) >= 1:
                    data.batt_first_charge_power_rate = int(bfcr_regs[0])
                    logger.debug("[MOD CTRL] batt_first_charge_power_rate=%s%%", data.batt_first_charge_power_rate)
            except Exception as e:
                logger.debug(f"Could not read batt_first_charge_power_rate register 3047: {e}")

        # MIN TL-XH Priority Mode (register 3018: 0=Load First, 2=Battery First, 3=Grid First)
        #
        # The generic "Priority Mode" sensor reads data.priority_mode, a plain dataclass
        # field with no gate at all - not even the decorative hasattr() kind (rule 6). This
        # profile has never had a register named 'priority_mode', so that field sat at its
        # default (0, "Load First") on every poll, forever, regardless of the inverter's
        # actual state - which was being read correctly all along, just into a different
        # field (tl_xh_priority_mode) that only the writable select uses.
        #
        # A reporter selected Battery First, confirmed it on hardware (solar charged the
        # battery while the house imported its full load from the grid - Battery First
        # behaviour, unambiguously), while the diagnostic sensor kept reporting Load First
        # throughout. Translating into the shared field as well, not instead, keeps both
        # readings correct: the select still shows the raw hardware value, the generic
        # sensor now shows the same state in its own encoding (#400).
        if 3018 in holding_map:
            try:
                pm_regs = self.read_holding_registers(3018, 1)
                if pm_regs is not None and len(pm_regs) >= 1:
                    raw_priority_mode = int(pm_regs[0])
                    data.tl_xh_priority_mode = raw_priority_mode
                    standard_priority_mode = TL_XH_PRIORITY_MODE_TO_STANDARD.get(raw_priority_mode)
                    if standard_priority_mode is not None:
                        data.priority_mode = standard_priority_mode
                    logger.debug("[TL-XH CTRL] tl_xh_priority_mode=%s", data.tl_xh_priority_mode)
            except Exception as e:
                logger.debug(f"Could not read tl_xh_priority_mode register 3018: {e}")

        # MIN TL-XH portal: Off-grid Battery Discharge Stop SOC (register 3037).
        if 3037 in holding_map:
            ogds_regs = None
            try:
                ogds_regs = self.read_holding_registers(3037, 1)
            except Exception as e:
                logger.debug(
                    "Could not read off_grid_discharge_stopped_soc register 3037: %s", e
                )
            if ogds_regs is not None and len(ogds_regs) >= 1:
                data.off_grid_discharge_stopped_soc = int(ogds_regs[0])
                logger.debug(
                    "[TL-XH CTRL] off_grid_discharge_stopped_soc=%s%%",
                    data.off_grid_discharge_stopped_soc,
                )
            else:
                data.unread_fields.add('off_grid_discharge_stopped_soc')

        # TL-XH / MOD Battery First charge stopped SOC (register 3048)
        if 3048 in holding_map:
            try:
                bfcs_regs = self.read_holding_registers(3048, 1)
                if bfcs_regs is not None and len(bfcs_regs) >= 1:
                    data.batt_first_charge_stopped_soc = int(bfcs_regs[0])
                    logger.debug("[TL-XH CTRL] batt_first_charge_stopped_soc=%s%%", data.batt_first_charge_stopped_soc)
            except Exception as e:
                logger.debug(f"Could not read batt_first_charge_stopped_soc register 3048: {e}")

        # TL-XH Grid First discharge stopped SOC (register 3067; US model / firmware ZACA-08+)
        if 3067 in holding_map:
            try:
                gfds_regs = self.read_holding_registers(3067, 1)
                if gfds_regs is not None and len(gfds_regs) >= 1:
                    data.grid_first_discharge_stopped_soc = int(gfds_regs[0])
                    logger.debug("[TL-XH CTRL] grid_first_discharge_stopped_soc=%s%%", data.grid_first_discharge_stopped_soc)
            except Exception as e:
                logger.debug(f"Could not read grid_first_discharge_stopped_soc register 3067: {e}")

        # VPP V2.01 off-grid discharge floor (register 30475).
        if 30475 in holding_map:
            try:
                offgrid_soc_regs = self.read_holding_registers(30475, 1)
                if offgrid_soc_regs is not None and len(offgrid_soc_regs) >= 1:
                    data.vpp_offgrid_discharge_soc = int(offgrid_soc_regs[0])
                    logger.debug(
                        "[TL-XH CTRL] vpp_offgrid_discharge_soc=%s%%",
                        data.vpp_offgrid_discharge_soc,
                    )
            except Exception as e:
                logger.debug(f"Could not read vpp_offgrid_discharge_soc register 30475: {e}")

        # VPP V2.01 SOC limits: charge cut-off (30404) and on-grid discharge floor (30405).
        # A missed read is reported as unread, not as the dataclass default: 100 % and 10 %
        # are both plausible settings to show.
        for _soc_addr, _soc_field in ((30404, 'vpp_charge_stop_soc'),
                                      (30405, 'vpp_ongrid_discharge_soc')):
            if _soc_addr not in holding_map:
                continue
            soc_regs = None
            try:
                soc_regs = self.read_holding_registers(_soc_addr, 1)
            except Exception as e:
                logger.debug(f"Could not read {_soc_field} register {_soc_addr}: {e}")
            if soc_regs is not None and len(soc_regs) >= 1:
                setattr(data, _soc_field, int(soc_regs[0]))
                logger.debug("[VPP CTRL] %s=%s%%", _soc_field, soc_regs[0])
            else:
                data.unread_fields.add(_soc_field)

        # MOD TL3-XH peak shaving / demand management (3307-3312, #372).
        #
        # Read as one 6-register block: 3307-3312 is contiguous and the two addresses we
        # deliberately do not map (3309, 3313) fall inside or beside it, so a block read
        # costs no more than the five individual reads would and is gentler on a marginal
        # gateway. Values we do not trust are simply not assigned.
        if 3307 in holding_map:
            self._read_peak_shaving(data)
        elif any(reg in holding_map for reg in (3311, 3312)):
            self._read_min_tlxh_grid_charge_settings(data, holding_map)

        # Mirror of the last commanded VPP power setpoint (30474, #373).
        #
        # Not part of the 30407-30410 block and not covered by its availability probe, so
        # it gets its own guarded read. Signed: the setpoint runs -100..+100.
        if 30474 in holding_map:
            try:
                sp_regs = self.read_holding_registers(30474, 1)
                if sp_regs is not None and len(sp_regs) >= 1:
                    raw = sp_regs[0]
                    if raw > 32767:
                        raw -= 65536
                    data.vpp_last_setpoint = int(raw)
                    logger.debug("[VPP] last commanded setpoint (30474) = %s%%", data.vpp_last_setpoint)
            except Exception as e:
                logger.debug(f"Could not read VPP setpoint mirror register 30474: {e}")

        # MOD TL3-XH TOU slots 5-9 (registers 3050-3059)
        if 3050 in holding_map:
            try:
                tou59_regs = self.read_holding_registers(3050, 10)
                if tou59_regs is not None and len(tou59_regs) >= 10:
                    data.mod_tou_5_start = int(tou59_regs[0])
                    data.mod_tou_5_end   = int(tou59_regs[1])
                    data.mod_tou_6_start = int(tou59_regs[2])
                    data.mod_tou_6_end   = int(tou59_regs[3])
                    data.mod_tou_7_start = int(tou59_regs[4])
                    data.mod_tou_7_end   = int(tou59_regs[5])
                    data.mod_tou_8_start = int(tou59_regs[6])
                    data.mod_tou_8_end   = int(tou59_regs[7])
                    data.mod_tou_9_start = int(tou59_regs[8])
                    data.mod_tou_9_end   = int(tou59_regs[9])
                    logger.debug("[MOD TOU] periods 5-9 start: %s %s %s %s %s, end: %s %s %s %s %s",
                                 data.mod_tou_5_start, data.mod_tou_6_start, data.mod_tou_7_start,
                                 data.mod_tou_8_start, data.mod_tou_9_start,
                                 data.mod_tou_5_end, data.mod_tou_6_end, data.mod_tou_7_end,
                                 data.mod_tou_8_end, data.mod_tou_9_end)
            except Exception as e:
                logger.debug(f"Could not read MOD TOU registers 3050-3059: {e}")

        # --- Safety/compliance diagnostic registers 235-238 (read-only, Issue #282) ---
        if any(reg in holding_map for reg in [235, 236, 237, 238]):
            try:
                diag_regs = self.read_holding_registers(235, 4)
                if diag_regs is not None and len(diag_regs) >= 4:
                    if 235 in holding_map:
                        data.ntognd_detect = int(diag_regs[0])
                    if 236 in holding_map:
                        data.nonstd_vac_enable = int(diag_regs[1])
                    if 237 in holding_map:
                        data.enable_spec_set = int(diag_regs[2])
                    if 238 in holding_map:
                        data.fast_mppt_enable = int(diag_regs[3])
                    logger.debug("[DIAG] ntognd=%s nonstd_vac=%s enable_spec=%s fast_mppt=%s",
                                 data.ntognd_detect, data.nonstd_vac_enable,
                                 data.enable_spec_set, data.fast_mppt_enable)
            except Exception as e:
                logger.debug(f"Could not read diagnostic registers 235-238: {e}")

        # --- WIT GEN port configuration, holding 781 and 898 (read-only, #503) ---
        # 116 registers apart, so two single reads rather than one block.
        for gen_addr, gen_attr in ((781, "ac_couple_enable"), (898, "gen_port_device_type")):
            if gen_addr in holding_map:
                try:
                    gen_regs = self.read_holding_registers(gen_addr, 1)
                    if gen_regs is not None and len(gen_regs) >= 1:
                        setattr(data, gen_attr, int(gen_regs[0]))
                except Exception as e:
                    logger.debug("Could not read %s register %s: %s", gen_attr, gen_addr, e)

        # --- VPP holding registers (30000+ range) ---
        # These are optional — some firmware variants don't implement them. A failing
        # anchor address is recorded so the block is skipped for a while, avoiding
        # repeated transaction-ID mismatches from unanswered requests.
        #
        # The skip is time-limited (#370). It used to be permanent: the anchor went into
        # a set that was only ever added to, with no expiry, so a single dropped frame
        # latched "not supported by this firmware" for the rest of the session. A WIT
        # owner had control_authority frozen at Disabled for six hours while Growatt's
        # own cloud read the register as Enabled the whole time, and neither reloading
        # the entry nor restarting Home Assistant fixed it for more than one poll.
        #
        # That is the same defect #340 had on the input-register side, which #341 fixed
        # with exactly this retry. This set never received the same treatment — the two
        # mechanisms sit a few hundred lines apart and only one of them was corrected.
        #
        # #370 left one limitation stated openly: "a transport error and a genuine
        # illegal data address are still conflated here, because read_holding_registers
        # returns None for both". That is what the helpers below close, and it matters
        # because the retry window alone still lets ONE dropped frame blank a control
        # block for five minutes, over and over, on an inverter that answers perfectly.
        # Three things sit on top of the flat window now:
        #
        #   * a block is skipped only after _VPP_HOLDING_FAIL_THRESHOLD *consecutive*
        #     failures, so a single transient error suppresses nothing at all;
        #   * the failure is classified (ERROR_KIND_LINK / ERROR_KIND_NO_RESPONSE), so a
        #     reconnect re-arms the blocks that only failed because the socket was dead
        #     while leaving genuinely unimplemented registers backed off;
        #   * each block sets an *_available flag on success, and the control entities
        #     report unavailable rather than publishing the GrowattData default, which is
        #     indistinguishable from a real "Disabled"/0 reading.
        #
        # The two names below are #370's and are kept: this is one mechanism, not two.

        def _vpp_block_skipped(anchor: int) -> bool:
            """True while this anchor is inside its retry window."""
            return self._optional_holding_blocked(anchor)

        def _vpp_block_failed(anchor: int, what: str) -> None:
            """Record a failed optional block read."""
            self._record_optional_holding_failure(anchor, what)

        # Control Authority (30100)
        if 30100 in holding_map and not _vpp_block_skipped(30100):
            try:
                vpp_ctrl_regs = self.read_holding_registers(30100, 1)
                if vpp_ctrl_regs is not None and len(vpp_ctrl_regs) >= 1:
                    data.control_authority = int(vpp_ctrl_regs[0])
                    data.vpp_control_authority_available = True
                    # A good read re-arms the block at once: the failure record and the
                    # remembered error kind go together, or clear_optional_blacklists()
                    # would keep reasoning about a failure that no longer exists.
                    self._failed_optional_holding_addrs.pop(30100, None)
                    self._optional_failure_kinds.pop(('holding', 30100), None)
                    logger.debug("[VPP] control_authority=%s", data.control_authority)
                else:
                    _vpp_block_failed(30100, "Register 30100 (control authority)")
            except Exception as e:
                # An exception is a failure like any other. Not counting it here is how a
                # block could fail every poll forever without the backoff ever engaging.
                _vpp_block_failed(30100, "Register 30100 (control authority)")
                logger.debug(f"Could not read VPP control_authority register 30100: {e}")

        # VPP Export Limitation (30200-30201)
        if any(reg in holding_map for reg in [30200, 30201]) and not _vpp_block_skipped(30200):
            try:
                vpp_export_regs = self.read_holding_registers(30200, 2)
                if vpp_export_regs is not None and len(vpp_export_regs) >= 2:
                    if 30200 in holding_map:
                        data.vpp_export_limit_enable = int(vpp_export_regs[0])
                    if 30201 in holding_map:
                        # Register 30201 is signed (-100 to +100)
                        raw_val = vpp_export_regs[1]
                        if raw_val > 32767:  # Handle signed 16-bit
                            raw_val = raw_val - 65536
                        data.vpp_export_limit_power_rate = int(raw_val)
                    data.vpp_export_limit_available = True
                    self._failed_optional_holding_addrs.pop(30200, None)
                    self._optional_failure_kinds.pop(('holding', 30200), None)
                    logger.debug("[VPP] vpp_export_limit_enable=%s, vpp_export_limit_power_rate=%s%%",
                               data.vpp_export_limit_enable, data.vpp_export_limit_power_rate)
                else:
                    _vpp_block_failed(30200, "Registers 30200-30201 (export limit)")
            except Exception as e:
                _vpp_block_failed(30200, "Registers 30200-30201 (export limit)")
                logger.debug(f"Could not read VPP export limitation registers 30200-30201: {e}")

        # Static active power limitation (30154). Only the MIN TL-XH2 maps it (#524).
        if 30154 in holding_map and not _vpp_block_skipped(30154):
            try:
                vpp_limit_regs = self.read_holding_registers(30154, 1)
                if vpp_limit_regs is not None and len(vpp_limit_regs) >= 1:
                    data.static_active_power_limit = int(vpp_limit_regs[0])
                    data.vpp_static_power_limit_available = True
                    self._failed_optional_holding_addrs.pop(30154, None)
                    self._optional_failure_kinds.pop(('holding', 30154), None)
                    logger.debug("[VPP] static_active_power_limit=%s%%", data.static_active_power_limit)
                else:
                    _vpp_block_failed(30154, "Register 30154 (static active power limitation)")
            except Exception as e:
                _vpp_block_failed(30154, "Register 30154 (static active power limitation)")
                logger.debug(f"Could not read VPP static active power limitation register 30154: {e}")

        # Remote Power Control (30407-30410)
        if any(reg in holding_map for reg in [30407, 30408, 30409, 30410]) and not _vpp_block_skipped(30407):
            try:
                vpp_power_regs = self.read_holding_registers(30407, 4)
                # Four, not three. The read asks for four registers and the availability
                # flag below vouches for all four, including 30410 - which was only
                # assigned under `>= 4`. A three-register response would therefore have
                # asserted availability for a value that was never written this poll,
                # which is the fabricated reading this block exists to prevent.
                #
                # In practice the response-length guard discards any frame whose length
                # does not match the request, so a short read arrives here as None rather
                # than as a truncated list. Requiring 4 is what the code means regardless,
                # and it stops the intent depending on a check made somewhere else.
                if vpp_power_regs is not None and len(vpp_power_regs) >= 4:
                    if 30407 in holding_map:
                        data.remote_power_control_enable = int(vpp_power_regs[0])
                    if 30408 in holding_map:
                        data.remote_power_control_charging_time = int(vpp_power_regs[1])
                    if 30409 in holding_map:
                        # Register 30409 is signed (-100 to +100)
                        raw_val = vpp_power_regs[2]
                        if raw_val > 32767:  # Handle signed 16-bit
                            raw_val = raw_val - 65536
                        data.remote_charge_and_discharge_power = int(raw_val)
                    if 30410 in holding_map:
                        data.vpp_ac_charge_enable = int(vpp_power_regs[3])
                    logger.debug("[VPP] remote_power_control_enable=%s, charging_time=%s min, charge_discharge_power=%s%%, ac_charge_enable=%s",
                               data.remote_power_control_enable, data.remote_power_control_charging_time,
                               data.remote_charge_and_discharge_power, data.vpp_ac_charge_enable)
                    # The block responded. Without this flag the controls behind
                    # 30407-30410 cannot tell "the inverter says Disabled" from "the block
                    # was not read this poll", and publish the dataclass default as if it
                    # had been measured.
                    data.vpp_remote_power_available = True
                    self._failed_optional_holding_addrs.pop(30407, None)
                    self._optional_failure_kinds.pop(('holding', 30407), None)
                else:
                    _vpp_block_failed(30407, "Registers 30407-30410 (remote power control)")
            except Exception as e:
                _vpp_block_failed(30407, "Registers 30407-30410 (remote power control)")
                logger.debug(f"Could not read VPP remote power control registers 30407-30410: {e}")

    def get_status_text(self, status_code: int) -> str:
        """Convert status code to human readable text"""
        status_info = STATUS_CODES.get(status_code, {'name': f'Unknown ({status_code})', 'desc': 'Unknown status code'})
        return status_info['name']
