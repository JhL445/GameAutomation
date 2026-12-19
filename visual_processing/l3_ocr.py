"""Local line recognition for verified layouts. All boxes use reference-image pixels."""

import hashlib
import logging
import os
from functools import lru_cache
from pathlib import Path

from .observation import compact
from .ocr_line import OnnxLine

WEIGHT = "PP-OCRv6_rec_small.onnx"
SHA256 = "6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884"
DEFAULT = Path(__file__).resolve().parents[1] / ".local" / "models" / WEIGHT
THREADS = min(4, max(1, (os.cpu_count() or 2) // 2))


@lru_cache(maxsize=1)
def recognizer():
    """One CPU session per process. No network side effects on the capture path."""
    path = Path(os.environ.get("GAMEAUTOMATION_OCR_MODEL") or DEFAULT)
    if not path.is_file():
        return None
    try:
        if hashlib.sha256(path.read_bytes()).hexdigest() != SHA256:
            raise ValueError("unexpected weight digest")
        return OnnxLine(path, threads=THREADS)
    except (ImportError, OSError, ValueError, RuntimeError, KeyError) as exc:
        logging.getLogger(__name__).warning("PP-OCRv6 unavailable (%s)", type(exc).__name__)
        return None


def bounds(mask, origin, *, min_height=10, max_height=40, gap=0):
    """Localize the baseline and both ends of the text from the foreground mask."""
    import numpy as np

    ys, xs = np.nonzero(mask)
    if len(xs) < 18:
        return None
    if gap:
        # Stop before a muted (+3可激活) suffix separated by a wide gap.
        columns = np.unique(xs)
        breaks = np.flatnonzero(np.diff(columns) > gap)
        if len(breaks):
            keep = xs <= columns[breaks[0]]
            ys, xs = ys[keep], xs[keep]
    x, y = origin
    h = int(ys.max() - ys.min()) + 1
    if not min_height <= h <= max_height:
        return None
    return (
        x + int(xs.min()),
        y + int(ys.min()),
        x + int(xs.max()) + 1,
        y + int(ys.max()) + 1,
    )


class LocalLines:
    """Short-lived evidence attached to one frame. Do not cache across acquisitions."""

    def __init__(self, reader):
        # Reader.once may cache this helper. Do not retain the reader (and frame)
        # in a reference cycle on every full-resolution observation.
        self.image = reader.result.frame.pixels
        self.model = recognizer() if reader.line_ocr else None
        self.lines = {}
        if reader.line_ocr:
            reader.note(
                "l3_ocr",
                method="PP-OCRv6_rec_small/compact" if self.model else "unavailable",
                coordinates="image_px",
                lines=self.lines,
            )

    def read(self, key, box, *, pad=6, min_score=0.80):
        if not self.model or box is None:
            return ""
        x, y, right, bottom = box
        h, w = self.image.shape[:2]
        rect = (
            max(0, x - pad),
            max(0, y - pad),
            min(w, right + pad),
            min(h, bottom + pad),
        )
        l, t, r, b = rect
        result = self.model.recognize(self.image[t:b, l:r], compact=True)
        accepted = result.score is not None and result.score >= min_score
        self.lines[key] = {
            "box": list(box),
            "crop": list(rect),
            "text": result.text,
            "score": result.score,
            "accepted": accepted,
        }
        return compact(result.text) if accepted else ""
