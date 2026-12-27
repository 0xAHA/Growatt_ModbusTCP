"""One write at a time per control, and only the latest request (#510).

Every change to a control is its own Home Assistant service call, and each one runs as its
own task: a fresh read, the write, then up to three read-backs, each taking the bus lock
separately. That lock is a threading lock, which is not first-come-first-served, and polls
hold it too. So nothing kept two writes to the same control in the order they were asked
for.

On a SPA 3000TL-BL, AC Charge Stop SOC was stepped up from 50 % one click at a time, then
80 % was typed in. The register read 51, 57, 63, 69, 75 - then 52 - then 80. The entity shows
only polled values and the verify path never re-sends, so the 52 was an early click's own
write landing after later ones. Each intermediate write was also an EEPROM write nobody
wanted.

The gate fixes both. Writes to one control run one at a time, in the order they arrived
(asyncio.Lock is FIFO), and a request that is still waiting when a newer one arrives is
dropped without being sent: only the newest value is written. A write already on the bus is
never interrupted.

Per entity, not per register. Two entities that share registers (a TOU period's start and
end) are not ordered against each other; those already re-read their siblings before
writing.

Kept free of Home Assistant imports so it can be tested without it.
"""
from __future__ import annotations

import asyncio
import functools
import logging
from typing import Any, Awaitable, Callable

_LOGGER = logging.getLogger(__name__)

# The write entry points of the number, select and time platforms.
WRITE_METHODS = ("async_set_native_value", "async_select_option", "async_set_value")

_MARK = "_growatt_latest_write_wins"


class _WriteGate:
    """Per-entity ordering state. Only touched from the event loop, so no lock on it."""

    __slots__ = ("lock", "latest")

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.latest = 0


def latest_write_wins(method: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
    """Wrap an entity's write method: serialise its calls and drop superseded ones."""
    if getattr(method, _MARK, False):
        return method

    @functools.wraps(method)
    async def wrapper(self, *args, **kwargs):
        gate = self.__dict__.get("_write_gate")
        if gate is None:
            gate = _WriteGate()
            self.__dict__["_write_gate"] = gate
        # Taken before the first await, so tickets follow the order the calls arrived.
        gate.latest += 1
        ticket = gate.latest
        async with gate.lock:
            if ticket != gate.latest:
                _LOGGER.debug(
                    "%s: a newer value was requested while this one waited - not writing %s",
                    getattr(self, "entity_id", None) or type(self).__name__,
                    args[0] if args else kwargs,
                )
                return None
            return await method(self, *args, **kwargs)

    setattr(wrapper, _MARK, True)
    return wrapper


def apply_to_class(cls: type) -> None:
    """Wrap any write method the class itself defines. Called from __init_subclass__."""
    for name in WRITE_METHODS:
        fn = cls.__dict__.get(name)
        if fn is not None and not getattr(fn, _MARK, False):
            setattr(cls, name, latest_write_wins(fn))


def is_wrapped(fn: Any) -> bool:
    return bool(getattr(fn, _MARK, False))
