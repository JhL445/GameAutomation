"""NTE dungeon return. Only a navigation hint, never a reward or health receipt."""

from contextlib import contextmanager
from contextvars import ContextVar
from weakref import ref

from .nte_city import field, for_image, health_check, party_arcs
from .nte_hud import KEYS as KEYS, toolbar

_SCOPE = ContextVar("nte_return_observations", default=None)


def read_keys(lines):
    return toolbar(lines, field, party=True, exit_only=True)


def return_cues(im):
    """Require independent toolbar, chat and party evidence, including low HP."""
    if (
        im.shape[:2] != (1080, 1920)
        or health_check(im) == "unknown"
        or sum(x in ("ok", "low", "full") for x in party_arcs(im)) < 3
    ):
        return ()
    return read_keys(for_image(im))


@contextmanager
def exit_scope(intent, before, receipt, expected, *, pending, still_current=None):
    """Share the same short-lived scope with the L3 reader in asyncio.to_thread."""
    active = (
        intent in ("leave", "confirm_practice_exit")
        and not pending
        and set(expected or ()) == {"WORLD", "DOOR"}
        and receipt is not None
        and getattr(receipt, "state", None) == "SENT"
        and before is not None
        and before.window.game == "nte"
        and receipt.session_id == before.session_id
        and receipt.frame_id == before.frame_id
        and receipt.completed_ns >= before.ready_ns
    )
    evidence = {} if active else None
    token = _SCOPE.set((evidence, still_current) if active else None)
    try:
        yield evidence
    finally:
        _SCOPE.reset(token)


def confirmed_cues(evidence, pair):
    """Keep evidence for the accepted images only, never a transient earlier hit."""
    if not evidence or not pair or len(pair) != 2:
        return {}
    keys = []
    for frame in pair:
        image, cues = evidence.get(id(frame.pixels), (None, ()))
        if image is None or image() is not frame.pixels:
            return {}
        keys.append(cues)
    return dict(reader="nte_return", keys=keys)


def return_world(im):
    """Consult only on an unclassified screen, after higher-priority views."""
    scope = _SCOPE.get()
    if scope is None:
        return False
    evidence, still_current = scope
    if still_current is not None and not still_current():
        return False
    keys = return_cues(im)
    if keys:
        evidence[id(im)] = (ref(im), keys)
        if len(evidence) > 8:
            del evidence[next(iter(evidence))]
    return bool(keys)
