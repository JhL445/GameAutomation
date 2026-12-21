"""Recognize the reviewed 1.6.8 lead without learning from a live screen."""

from copy import copy
from hashlib import sha256

from apps.combo_library import Battle, NTE_COIN_168, select
from visual_processing.demonstration import events, load_image
from visual_processing.games.field import patch

from .agent import STAGE


def coin_lineup(vision, root, images, package, stage):
    """Fail closed for other versions, trials, missing assets and ambiguous teams."""
    if (
        package != "1.6.8"
        or stage != STAGE
        or len(images) != 2
        or getattr(vision, "coin_trial", None)
        or len(vision.portraits) != 4
    ):
        return None
    if any(vision.team(im) for im in images):
        return None
    # The public build contains no player portraits or session identifiers.
    # Only accept a locally reviewed, pinned calibration for this exact lineup.
    calibration = root / "coin-calibration" / "1.6.8"
    source = calibration / "approach"
    digest = calibration / "lead.sha256"
    if not digest.is_file():
        return None
    expected = digest.read_text(encoding="ascii").strip()
    if not (source / "events.jsonl").is_file():
        return None
    log = events(source)
    rows = [e for e in log if e["event"] == "frame"][:2]
    if (
        len(rows) != 2
        or log[0].get("version") != package
        or log[0].get("game") != "nte"
        or log[0].get("source") != "local"
        or not all(r["input_ready"] for r in rows)
    ):
        return None
    rect = vision.portraits[0][0]
    lead = patch(load_image(source, rows[0]), rect).copy()
    if sha256(lead.tobytes()).hexdigest() != expected:
        return None
    candidate = copy(vision)
    candidate.portraits = [(rect, lead), *vision.portraits[1:]]
    if not all(candidate.team(im) for im in images):
        return None
    return select(Battle("nte", package, *stage, NTE_COIN_168, 1)), candidate.portraits
