"""Small Star Rail scene index fitted exclusively on the labelled training split."""

from pathlib import Path

import cv2
import numpy as np


def descriptor(pixels):
    # Omit the bottom account strip. Spatial gradients help distinguish UI layouts.
    small = cv2.resize(pixels[:1024], (120, 64), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(np.float32)
    feature = np.concatenate(
        (
            (gray - gray.mean()).ravel(),
            np.diff(gray, axis=0).ravel(),
            np.diff(gray, axis=1).ravel(),
        )
    )
    return feature / max(float(np.linalg.norm(feature)), 1e-6)


class SceneIndex:
    def __init__(self, labels, vectors):
        self.labels = labels
        self.vectors = vectors

    @classmethod
    def load(cls, path: Path):
        with np.load(path, allow_pickle=False) as data:
            if str(data["schema"]) != "starrail.scenes.v1":
                raise ValueError("scene index version")
            names, vectors = data["labels"], data["vectors"]
            if (
                not len(names)
                or vectors.shape != (len(names), 22856)
                or not np.isfinite(vectors).all()
            ):
                raise ValueError("invalid scene index")
            return cls(names, vectors)

    def background_similarity(self, pixels):
        """Compare backdrop only. Never use this to infer a button or a specific page."""
        refs = self.vectors[self.labels == "LOADING", :7680]
        if len(refs) < 2:
            return None
        # Mask overlays (center title, age badge and progress strip).
        visible = np.ones((64, 120), bool)
        visible[13:46, 22:97] = False
        visible[:10, :12] = False
        visible[55:, :] = False
        values = np.vstack([refs, descriptor(pixels)[:7680]])[:, visible.ravel()]
        values -= values.mean(axis=1, keepdims=True)
        values /= np.maximum(np.linalg.norm(values, axis=1, keepdims=True), 1e-6)
        scores = np.einsum("ij,j->i", values[:-1], values[-1])
        return float(np.partition(scores, -2)[-2])

    def predict(self, pixels):
        sims = np.einsum("ij,j->i", self.vectors, descriptor(pixels))
        i = int(sims.argmax())
        label = str(self.labels[i])
        other = sims[self.labels != label]
        margin = float(sims[i]) - float(other.max(initial=-1))
        # Similarity is evidence, not a calibrated probability.
        return (
            label if sims[i] >= 0.73 and margin >= 0.035 else "UNKNOWN",
            round(float(sims[i]), 4),
            round(margin, 4),
        )
