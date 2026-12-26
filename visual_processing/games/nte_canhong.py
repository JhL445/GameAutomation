"""Read the changing E glyph at the NTE 1080p reference scale, independent of ring colour."""

from functools import lru_cache
from pathlib import Path
from zipfile import BadZipFile

import cv2
import numpy as np

from .human_cues import ROOT

GLYPHS = ("blade", "chaos", "extinction")
FILE = "canhong-e-v1.npz"
CHAOS_EFFECT_MIN = 0.58


def crop(image):
    if getattr(image, "shape", ())[:2] != (1080, 1920):
        return None
    return image[926:1004, 1635:1714, :3]


def feature(icon):
    light = cv2.cvtColor(icon, cv2.COLOR_BGR2GRAY).astype(np.float32)
    edges = light - cv2.GaussianBlur(light, (15, 15), 3.0)
    return edges / max(float(np.linalg.norm(edges)), 1.0)


def effect_view(image):
    """Downscale only the action area. HUD and E glyph are not evidence of 乱."""
    return cv2.resize(
        cv2.cvtColor(image[:824, 320:1600, :3], cv2.COLOR_BGR2GRAY),
        (320, 206),
        interpolation=cv2.INTER_AREA,
    )


def fit(record, directory=ROOT):
    # Use reviewed L1 frames. The gallery effect is independent of the HUD classifier.
    stack = np.stack([feature(crop(record.image(i))) for i in (721, 725, 955)])
    if (
        not np.allclose(np.linalg.norm(stack, axis=(1, 2)), 1)
        or np.max(np.abs(stack.reshape(3, -1) @ stack.reshape(3, -1).T - np.eye(3))) > 0.35
    ):
        raise ValueError("NTE E anchors missing or indistinguishable")
    dest = Path(directory) / "nte" / FILE
    dest.parent.mkdir(exist_ok=True, parents=True)
    effect = effect_view(record.image(307))[54:125, 86:168]
    if effect.std() < 24:
        raise ValueError("NTE chaos effect reference missing")
    np.savez_compressed(dest, glyphs=stack, chaos_effect=effect)
    load.cache_clear()
    effect_templates.cache_clear()


@lru_cache(maxsize=3)
def effect_templates(directory=ROOT):
    try:
        with np.load(Path(directory) / "nte" / FILE, allow_pickle=False) as archive:
            effect = archive["chaos_effect"]
        if effect.shape == (71, 82) and effect.dtype == np.uint8 and effect.std() >= 24:
            return tuple(
                cv2.resize(effect, None, fx=z, fy=z)
                for z in (0.75, 0.85, 0.925, 1.0, 1.075, 1.15, 1.25)
            )
    except (OSError, ValueError, KeyError, BadZipFile, EOFError):
        pass
    return ()


def chaos_effect_score(image, directory=ROOT):
    """Visual evidence only. A missed animation must never cause a second E."""
    templates = effect_templates(directory)
    if not templates or getattr(image, "shape", ())[:2] != (1080, 1920):
        return None
    view = effect_view(image)
    return max(float(cv2.matchTemplate(view, t, cv2.TM_CCOEFF_NORMED).max()) for t in templates)


@lru_cache(maxsize=3)
def load(directory=ROOT):
    try:
        with np.load(Path(directory) / "nte" / FILE, allow_pickle=False) as archive:
            glyphs = archive["glyphs"]
        if (
            glyphs.shape == (3, 78, 79)
            and glyphs.dtype == np.float32
            and np.allclose(np.linalg.norm(glyphs, axis=(1, 2)), 1)
        ):
            return glyphs
    except (OSError, ValueError, KeyError, BadZipFile, EOFError):
        pass
    return None


def cue(image, directory=ROOT):
    glyphs, icon = load(directory), crop(image)
    # The dim outline can persist under a numeric cooldown.
    if glyphs is None or icon is None or (icon.min(axis=2) > 219).mean() < 0.065:
        return None
    scores = np.einsum("ijk,jk->i", glyphs, feature(icon))
    index = int(scores.argmax())
    if scores[index] >= (0.76, 0.71, 0.80)[index]:
        return GLYPHS[index]
    return None
