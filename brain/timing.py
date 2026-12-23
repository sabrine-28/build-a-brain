"""Where a slow command's time went: a line after `brain update` or `brain sync` when it took
long, so that a slow connection, computer or step can be told apart."""

from __future__ import annotations

import time
from contextlib import contextmanager

SLOW = 10.0          # seconds: a quicker command says nothing

_spent: dict[str, float] = {}


@contextmanager
def step(name: str):
    start = time.monotonic()
    try:
        yield
    finally:
        _spent[name] = _spent.get(name, 0.0) + time.monotonic() - start


@contextmanager
def command():
    """One whole command, its steps timed with `step`."""
    _spent.clear()
    start = time.monotonic()
    try:
        yield
    finally:
        total = time.monotonic() - start
        if total >= SLOW:
            print(summary(total), flush=True)


def summary(total: float) -> str:
    parts = sorted(_spent.items(), key=lambda s: -s[1])
    parts.append(("other", total - sum(_spent.values())))
    return f"took {total:.0f}s: " + ", ".join(f"{name} {spent:.0f}s" for name, spent in parts if spent >= 0.5)
