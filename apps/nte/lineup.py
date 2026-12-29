"""Recognize the reviewed 1.6.8 lead without learning from a live screen."""

from copy import copy
from hashlib import sha256

from apps.combo_library import NTE_COIN_168, Battle, select
from version_manager.nte import REFERENCE, gallery_compatible
from visual_processing.demonstration import events, load_image
from visual_processing.games.field import patch

from .agent import STAGE


def coin_lineup(vision, root, images, package, stage):
    """Require the reviewed team and both exposures, irrespective of the live build."""
    if (
        not gallery_compatible(package)
        or stage != STAGE
        or len(images) != 2
        or getattr(vision, "coin_trial", None)
        or len(vision.portraits) != 4
    ):
        return None
    if any(vision.team(im) for im in images):
        return None
    portraits = reviewed_portraits(vision, root, REFERENCE)
    if not portraits:
        return None
    candidate = copy(vision)
    candidate.portraits = portraits
    if not all(candidate.team(im) for im in images):
        return None
    return select(Battle("nte", package, *stage, NTE_COIN_168, 1)), candidate.portraits


def reviewed_portraits(vision, root, package):
    if package != "1.6.8" or len(vision.portraits) != 4:
        return None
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
    return [(rect, lead), *vision.portraits[1:]]


def bind_gallery_hud(models, root):
    """Use only the two approved HUD crops, keeping original controls on any mismatch."""
    import cv2

    calibration = root / "gallery-calibration" / "1.6.8"

    def approved(name, crop):
        manifest = calibration / (name + ".sha256")
        return (
            manifest.is_file()
            and sha256(crop.tobytes()).hexdigest() == manifest.read_text(encoding="ascii").strip()
        )

    src = calibration / "enter.jpg"
    im = cv2.imread(str(src)) if src.exists() else None
    if im is None:
        return False
    box = (40, 149, 110, 167)
    title = patch(im, box).copy()
    zero = patch(im, (41, 168, 70, 185)).copy()
    if not approved("title", title) or not approved("zero", zero):
        return False
    repeat = calibration / "opener.jpg"
    sample = cv2.imread(str(repeat)) if repeat.exists() else None
    starts = [zero]
    if sample is not None:
        opening = patch(sample, (41, 168, 70, 185)).copy()
        if approved("opening", opening):
            starts.append(opening)
    for v in models:
        v.templates["FIGHT"] = [(box, title), v.templates["FIGHT"][-1]]
        v.gallery_start = starts
        v.templates["VICTORY"] = v.templates["VICTORY"][:1]
    return True
