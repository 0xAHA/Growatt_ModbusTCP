"""A direct (serial) poll gives the bus back between attempts (#501).

Two MOD TL3-X on one RS485 adapter share a bus lock. When one stopped answering at dusk,
its poll held the lock through three attempts and the pauses between them - past the
other entry's 60 s lock timeout - so an inverter still producing skipped its polls and
went unavailable.

The coordinator needs Home Assistant to import, so `_fetch_data` and
`_fetch_data_direct` are lifted out of the source with `ast` and run against a fake
client that counts how deeply the bus is held.
"""
from __future__ import annotations

import ast
import logging
from contextlib import contextmanager
from pathlib import Path

import pytest

SOURCE = (
    Path(__file__).parent.parent / "custom_components" / "growatt_modbus" / "coordinator.py"
).read_text(encoding="utf-8")


class _ModbusWriteError(Exception):
    pass


def _methods() -> dict:
    tree = ast.parse(SOURCE)
    cls = next(n for n in tree.body
               if isinstance(n, ast.ClassDef) and n.name == "GrowattModbusCoordinator")
    wanted = {"_fetch_data", "_fetch_data_direct", "_note_wake_progress"}
    funcs = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name in wanted]
    assert {f.name for f in funcs} == wanted
    consts = [n for n in tree.body if isinstance(n, ast.Assign)
              and any(isinstance(t, ast.Name) and t.id.startswith("DIRECT_POLL_")
                      for t in n.targets)]
    consts += [n for n in tree.body if isinstance(n, ast.Assign)
               and any(isinstance(t, ast.Name) and t.id == "WAKE_RECOVERY_MAX_S"
                       for t in n.targets)]
    module = ast.Module(body=consts + funcs, type_ignores=[])
    return ast.unparse(module)


class _Clock:
    def __init__(self, client):
        self.client = client
        self.sleeps: list[tuple[float, int]] = []
        self.now = 1000.0

    def sleep(self, seconds):
        self.sleeps.append((seconds, self.client.bus_depth))

    def monotonic(self):
        return self.now


class _Client:
    def __init__(self, answers):
        self.answers = list(answers)
        self.bus_depth = 0
        self.reads = 0
        self.read_depths: list[int] = []
        self.cut_short: list[bool] = []      # per attempt, what end_poll_attempt reports
        self.attempt_open = False
        self.attempt_open_at_release: list[bool] = []
        self._attempt_silent = False
        self._poll_recovering = False
        self.recovering_seen: list[bool] = []

    def begin_poll_attempt(self):
        self.attempt_open = True

    def end_poll_attempt(self):
        self.attempt_open = False
        return self.cut_short.pop(0) if self.cut_short else False

    @contextmanager
    def _bus(self, what):
        self.bus_depth += 1
        try:
            yield
        finally:
            if self.bus_depth == 1:
                self.attempt_open_at_release.append(self.attempt_open)
            self.bus_depth -= 1

    def connect(self):
        return True

    def disconnect(self):
        pass

    def read_all_data(self):
        self.reads += 1
        self.read_depths.append(self.bus_depth)
        self.recovering_seen.append(self._poll_recovering)
        return self.answers.pop(0) if self.answers else None


class _Coordinator:
    def __init__(self, client, failures):
        self._client = client
        self._consecutive_failures = failures
        self._hub = None
        self._identification_complete = True
        self.config = {}
        self._waking = False
        self._waking_answered_at = None

    def _apply_client_options(self):
        pass

    def _refresh_inverter_clock(self):
        pass

    def _refresh_onoff(self):
        pass

    def _refresh_tou_schedule(self):
        pass

    def _recheck_profile_against_dtc(self):
        pass

    identifications = 0

    def _read_device_identification(self):
        self.identifications += 1
        self._identification_complete = True


def _run(answers, failures):
    client = _Client(answers)
    clock = _Clock(client)
    ns = {
        "time": clock, "ModbusWriteError": _ModbusWriteError,
        "_LOGGER": logging.getLogger("test"), "GrowattData": object,
        "CONF_DEVICE_PATH": "device_path", "CONF_HOST": "host",
    }
    exec(compile("from __future__ import annotations\n" + _methods(), "coordinator", "exec"), ns)
    coord = _Coordinator(client, failures)
    for name in ("_fetch_data", "_fetch_data_direct", "_note_wake_progress"):
        setattr(coord, name, ns[name].__get__(coord))
    return coord._fetch_data(), client, clock


def test_the_pause_between_attempts_is_taken_with_the_bus_free():
    """THE #501 regression: the sleeps ran inside the bus lock."""
    _, client, clock = _run([], failures=0)
    assert clock.sleeps, "a failing poll on a working link should still retry"
    assert all(depth == 0 for _, depth in clock.sleeps), (
        f"bus held during the retry pause: {clock.sleeps}"
    )


def test_a_working_link_still_gets_three_attempts():
    _, client, _ = _run([], failures=0)
    assert client.reads == 3


def test_an_inverter_that_already_failed_a_poll_gets_one_attempt():
    """Asleep at dusk: three tries per cycle all night only blocks the other entry."""
    result, client, clock = _run([], failures=1)
    assert result is None
    assert client.reads == 1
    assert clock.sleeps == []


def test_a_retry_that_succeeds_returns_its_data():
    data = object()
    result, client, _ = _run([None, data], failures=0)
    assert result is data
    assert client.reads == 2


def test_success_first_time_does_not_pause():
    data = object()
    result, _, clock = _run([data], failures=0)
    assert result is data
    assert clock.sleeps == []


@pytest.mark.parametrize("failures", [0, 2])
def test_every_read_still_happens_under_the_bus(failures):
    """Releasing between attempts must not release DURING one (#398)."""
    _, client, _ = _run([], failures=failures)
    assert client.read_depths and all(d == 1 for d in client.read_depths)


# --- Waking up after being unreachable (#515, third report) ----------------------------
#
# A MOD TL3-X answered its first poll after dawn, then stayed half-awake for about nine
# minutes: its next polls took 61, 31 and 84 s, chaining 12 s timeouts, and the 84 s one
# held the bus past the other entry's 60 s lock timeout. The waking state - polls end at
# their first silent block - now lasts until a poll gets through cleanly, capped at
# WAKE_RECOVERY_MAX_S from the first answer.

DATA = object()


class _Rig:
    """One coordinator across several polls, keeping the failure count as the real
    coordinator does: +1 for a poll with no data, back to 0 for one with data."""

    def __init__(self):
        self.client = _Client([])
        self.clock = _Clock(self.client)
        ns = {
            "time": self.clock, "ModbusWriteError": _ModbusWriteError,
            "_LOGGER": logging.getLogger("test"), "GrowattData": object,
            "CONF_DEVICE_PATH": "device_path", "CONF_HOST": "host",
        }
        exec(compile("from __future__ import annotations\n" + _methods(), "coordinator",
                     "exec"), ns)
        self.cap = ns["WAKE_RECOVERY_MAX_S"]
        self.coord = _Coordinator(self.client, 0)
        for name in ("_fetch_data", "_fetch_data_direct", "_note_wake_progress"):
            setattr(self.coord, name, ns[name].__get__(self.coord))

    def poll(self, answers, cut_short=(), minutes=1.0):
        """Run one poll; return whether the client was told it is recovering."""
        self.clock.now += minutes * 60
        self.client.answers = list(answers)
        self.client.cut_short = list(cut_short)
        self.client.recovering_seen.clear()
        result = self.coord._fetch_data()
        self.coord._consecutive_failures = (
            self.coord._consecutive_failures + 1 if result is None else 0
        )
        return self.client.recovering_seen[0]

    def asleep(self):
        return self.poll([None])

    def half_awake(self):
        return self.poll([DATA], cut_short=[True])

    def clean(self):
        return self.poll([DATA], cut_short=[False])


def test_a_normal_poll_is_never_recovering():
    rig = _Rig()
    assert rig.clean() is False
    assert rig.clean() is False


def test_the_polls_after_a_half_awake_wake_up_are_still_recovering():
    """THE regression: the 61 s and 84 s polls came after the first answer."""
    rig = _Rig()
    rig.clean()
    rig.asleep()
    assert rig.half_awake() is True, "the wake-up poll itself"
    assert rig.half_awake() is True, "the poll after it - 61 s in the field"
    assert rig.half_awake() is True, "and the next - 31 s, then 84 s"


def test_a_clean_poll_ends_waking():
    rig = _Rig()
    rig.asleep()
    rig.half_awake()
    assert rig.clean() is True, "this poll still ran as recovering"
    assert rig.clean() is False, "and the one after it is normal"


def test_a_clean_wake_up_poll_ends_it_at_once():
    """The other inverter that morning answered everything on its first poll."""
    rig = _Rig()
    rig.asleep()
    assert rig.clean() is True
    assert rig.clean() is False


def test_waking_is_capped_from_the_first_answer():
    """A map with a range the model never serves is cut short on every poll. It must
    not stay recovering for ever - only for the cap after an outage."""
    rig = _Rig()
    rig.asleep()
    rig.asleep()                                   # time asleep does not count
    step = 60
    polls = int(rig.cap // step)
    seen = [rig.poll([DATA], cut_short=[True], minutes=step / 60) for _ in range(polls + 2)]
    assert all(seen[:polls]), seen
    assert seen[-1] is False, f"still recovering {rig.cap} s after the first answer"


def test_a_new_outage_restarts_waking():
    rig = _Rig()
    rig.asleep()
    rig.clean()
    assert rig.clean() is False
    rig.asleep()
    assert rig.half_awake() is True


def test_each_attempt_is_closed_before_the_bus_is_released():
    """A write's reads queue behind the poll for the bus. If the attempt were still open
    when they got it, they would be treated as the poll's own and skipped."""
    rig = _Rig()
    rig.poll([None, None, DATA])
    rig.asleep()
    rig.half_awake()
    assert rig.client.attempt_open_at_release
    assert not any(rig.client.attempt_open_at_release), rig.client.attempt_open_at_release


def test_a_write_after_the_clean_poll_is_not_told_waking():
    """#515: a write skips its optional reads while the client says it is waking. The
    flag is set at the start of each poll, so without this it stayed True from the clean
    poll until the next one, and a write in between skipped its no-op check."""
    rig = _Rig()
    rig.asleep()
    rig.half_awake()
    assert rig.client._poll_recovering is True, "between half-awake polls: still waking"
    rig.clean()
    assert rig.client._poll_recovering is False


def test_a_waking_inverter_keeps_telling_writes_between_polls():
    rig = _Rig()
    rig.asleep()
    rig.asleep()                            # the second poll after a failure is waking
    assert rig.client._poll_recovering is True


# #515: identification read half-way through waking returned "xx1.0" / "xxxxxxxx0018" as
# the firmware; read once awake it was DL1.0. It is taken only after waking ends.

def _unidentified_rig():
    rig = _Rig()
    rig.coord._identification_complete = False
    return rig


def test_identification_waits_until_waking_ends():
    rig = _unidentified_rig()
    rig.asleep()
    rig.asleep()
    rig.half_awake()
    rig.half_awake()
    assert rig.coord.identifications == 0, "read while half-awake"
    rig.clean()                            # ends waking - it still ran as waking
    assert rig.coord.identifications == 0
    rig.clean()
    assert rig.coord.identifications == 1


def test_an_inverter_awake_at_startup_is_identified_on_the_first_poll():
    rig = _unidentified_rig()
    rig.clean()
    assert rig.coord.identifications == 1
