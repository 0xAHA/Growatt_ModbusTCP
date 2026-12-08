"""Writes to one control run in order, and only the latest request is sent (#510).

A SPA 3000TL-BL's AC Charge Stop SOC, stepped up one click at a time and then typed as 80,
read 51, 57, 63, 69, 75 - then 52 - then 80: an early click's write landed after later ones.
"""
from __future__ import annotations

import ast
import asyncio
import importlib
from pathlib import Path

import pytest

_gate = importlib.import_module("growatt_under_test.write_gate")

COMPONENT = Path(__file__).parent.parent / "custom_components" / "growatt_modbus"


class _Base:
    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        _gate.apply_to_class(cls)


class _Number(_Base):
    """Stands in for a control: each write takes a while on the bus."""

    def __init__(self, bus_time: float = 0.01, slow: dict | None = None):
        self.register: list = []
        self.sent: list = []
        self.bus_time = bus_time
        self.slow = slow or {}           # value -> bus time, for a write that gets held up

    async def async_set_native_value(self, value):
        self.sent.append(value)
        await asyncio.sleep(self.slow.get(value, self.bus_time))
        self.register.append(value)


async def _clicks(entity, values):
    """Calls arriving in order, faster than a write completes - as clicks do."""
    tasks = []
    for v in values:
        tasks.append(asyncio.ensure_future(entity.async_set_native_value(v)))
        await asyncio.sleep(0)          # let each call reach the gate in turn
    await asyncio.gather(*tasks)


def test_rapid_clicks_send_the_first_and_the_latest_only():
    entity = _Number()
    asyncio.run(_clicks(entity, [51, 52, 53, 54, 55, 80]))
    # 51 was already on the bus; everything that queued behind it but was overtaken is
    # dropped unsent - fewer EEPROM writes too.
    assert entity.sent == [51, 80]


def test_an_older_value_never_lands_after_a_newer_one():
    """52's write is held up on the bus - the shape of the SPA report. Ungated, it lands
    after 75 and 80."""
    entity = _Number(bus_time=0.005, slow={52: 0.1})
    asyncio.run(_clicks(entity, list(range(51, 76)) + [80]))
    assert entity.register[-1] == 80
    assert entity.register == sorted(entity.register)


def test_writes_awaited_one_after_another_all_go_out():
    """Only a request overtaken while waiting is dropped, never a completed sequence."""
    entity = _Number()

    async def run():
        for v in (60, 70, 80):
            await entity.async_set_native_value(v)

    asyncio.run(run())
    assert entity.sent == [60, 70, 80]


def test_a_failed_write_does_not_block_the_next():
    class _Failing(_Base):
        def __init__(self):
            self.sent = []

        async def async_select_option(self, option):
            self.sent.append(option)
            if option == "bad":
                raise RuntimeError("bus error")

    entity = _Failing()

    async def run():
        with pytest.raises(RuntimeError):
            await entity.async_select_option("bad")
        await entity.async_select_option("good")

    asyncio.run(run())
    assert entity.sent == ["bad", "good"]


def test_two_controls_do_not_drop_each_others_writes():
    a, b = _Number(), _Number()

    async def run():
        await asyncio.gather(a.async_set_native_value(1), b.async_set_native_value(2),
                             a.async_set_native_value(3), b.async_set_native_value(4))

    asyncio.run(run())
    assert a.register[-1] == 3 and b.register[-1] == 4


def test_wrapping_is_applied_once_through_a_subclass_chain():
    class _Child(_Number):
        pass

    assert _gate.is_wrapped(_Number.async_set_native_value)
    assert _Child.async_set_native_value is _Number.async_set_native_value


# ---------------------------------------------------------------------------
# Every real control gets it
# ---------------------------------------------------------------------------

def test_growatt_entity_applies_the_gate_to_every_subclass():
    tree = ast.parse((COMPONENT / "entity.py").read_text(encoding="utf-8"))
    klass = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "GrowattEntity")
    hook = next((n for n in klass.body
                 if isinstance(n, ast.FunctionDef) and n.name == "__init_subclass__"), None)
    assert hook is not None, "GrowattEntity no longer wraps its subclasses' writes"
    calls = {c.func.id for c in ast.walk(hook)
             if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)}
    assert "apply_to_class" in calls


@pytest.mark.parametrize("module", ["number.py", "select.py", "time.py"])
def test_every_control_class_is_a_growatt_entity(module):
    """The gate reaches a write only through GrowattEntity.__init_subclass__."""
    tree = ast.parse((COMPONENT / module).read_text(encoding="utf-8"))
    found = 0
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        writes = [n.name for n in node.body
                  if isinstance(n, ast.AsyncFunctionDef) and n.name in _gate.WRITE_METHODS]
        if not writes:
            continue
        found += 1
        bases = {b.id for b in node.bases if isinstance(b, ast.Name)}
        assert "GrowattEntity" in bases, f"{module}:{node.name} writes outside the gate"
    assert found, f"no write methods found in {module} - has the API changed?"
