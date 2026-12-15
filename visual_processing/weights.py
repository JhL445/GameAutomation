"""Compact local correlation filters. Model packs contain numeric arrays only."""

from pathlib import Path

MODELS = Path(__file__).resolve().parents[1] / "models"
QUANTUM = 4.0


def encode(samples):
    """Quantize one batch of fixed-size gray or BGR cues, padding odd edges."""
    import cv2
    import numpy as np

    def transform(plane):
        h, w = plane.shape
        plane = np.pad(plane.astype(np.float32), ((0, h % 2), (0, w % 2)), mode="edge")
        return np.rint(cv2.dct(plane) / QUANTUM).astype(np.int16)

    return np.stack([cv2.merge([transform(c) for c in cv2.split(row)]) for row in samples])


def decode(weights, shape):
    """Restore uint8 kernels once at load time for OpenCV's normalized matcher."""
    import cv2
    import numpy as np

    h, w = shape
    if weights.dtype != np.int16 or weights.shape[1:3] != (h + h % 2, w + w % 2):
        raise ValueError("Invalid filter size or format")

    def restore(plane):
        values = cv2.idct(plane.astype(np.float32) * QUANTUM)
        return np.rint(values[:h, :w]).clip(0, 255).astype(np.uint8)

    return np.stack([cv2.merge([restore(c) for c in cv2.split(row)]) for row in weights])


def load_bank(path, regions):
    """Use the caller's region map as a contract. Reject missing or extra filters."""
    import numpy as np

    with np.load(path, allow_pickle=False) as data:
        if set(data.files) != set(regions):
            raise ValueError(f"Filter names do not match {path.name}")
        return {key: decode(data[key], (b - y, r - x)) for key, (x, y, r, b) in regions.items()}
