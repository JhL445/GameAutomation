"""Optional local instrumentation. Never sends inputs or changes inference outputs."""

from contextlib import contextmanager
from contextvars import ContextVar

_observer = ContextVar("observation_listener", default=None)


@contextmanager
def observe_with(listener):
    token = _observer.set(listener)
    try:
        yield
    finally:
        _observer.reset(token)


def enabled():
    return _observer.get() is not None


def review(reason, *, observe=False, frame=None):
    """Demo-only check point. No reply can authorize a game input."""
    listener = _observer.get()
    if listener is None:
        return "next"
    return listener.review(reason, observe=observe, frame=frame)


def emit(kind, frame=None, **fields):
    listener = _observer.get()
    if listener is not None:
        try:
            listener(kind, frame, **fields)
        except Exception:  # noqa: BLE001 - diagnostic failures must not repeat a game action
            listener.error = True
