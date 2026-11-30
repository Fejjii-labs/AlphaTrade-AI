"""Interruptible market-read sleeps for worker shutdown (audit M-4).

After SIGTERM the watcher must stop starting new work, but a read that is
sleeping inside a rate-limit or settlement wait (up to 60 s) used to ignore the
stop and outlast the join budget. ``interruptible_reads`` marks a block on the
current thread whose :func:`sleep` calls end early, by raising
:class:`ShutdownRequestedError`, once the given event is set.

Only the watcher's evaluation reads run inside such a block. Everything that
protects or closes a trade (exit monitor, governed demo reconciliation, the
partial-exit manager, BloFin order calls) keeps plain ``time.sleep`` and is
never cut short. Outside a block :func:`sleep` is exactly ``time.sleep``.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager

_SCOPE = threading.local()


class ShutdownRequestedError(Exception):
    """A read was abandoned because the worker is stopping. No trade is touched."""


@contextmanager
def interruptible_reads(stop: threading.Event) -> Iterator[None]:
    """Make :func:`sleep` on this thread end early once ``stop`` is set."""

    previous = getattr(_SCOPE, "stop", None)
    _SCOPE.stop = stop
    try:
        yield
    finally:
        _SCOPE.stop = previous


def sleep(seconds: float) -> None:
    """``time.sleep``, cut short with :class:`ShutdownRequestedError` inside a scope."""

    stop: threading.Event | None = getattr(_SCOPE, "stop", None)
    if stop is None:
        time.sleep(seconds)
        return
    if stop.wait(max(seconds, 0.0)):
        raise ShutdownRequestedError("worker is stopping")
