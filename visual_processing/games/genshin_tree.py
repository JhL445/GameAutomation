"""Experimental, offline horizontal localization for the Genshin reward tree.

The output is one steering coordinate on a 960-wide view. It is never proof
of a clear, payment permission, or an interaction prompt.
"""

from dataclasses import dataclass

import cv2
import numpy as np


def check_image(image):
    if (
        image.dtype != np.uint8
        or image.ndim != 3
        or image.shape[:2] != (1080, 1920)
        or image.shape[2] not in (3, 4)
    ):
        raise ValueError("expected normalized BGR or BGRA frame")


def column_features(image):
    """Extract a strip of descriptors, sharing the same classifier across X."""
    check_image(image)
    # 12x12 area bins. Keep all channels until after the resize to avoid
    # allocating a full-size BGRA -> BGR copy on each exposure.
    return strip_features(cv2.resize(image[:744], (160, 62), interpolation=cv2.INTER_AREA))


def strip_features(im):
    """Shared by clean inference and training-only strip augmentations."""
    b, g, r = cv2.split(im[:, :, :3].astype(np.float32) / 255)
    # Separate the luminous, low-saturation core from sky and warm fixtures.
    diff = np.maximum(abs(b - g), abs(r - g))
    edges = abs(cv2.Sobel(g, cv2.CV_32F, 1, 0))
    pixels = np.stack((g, r - g, b - g, diff, np.maximum(g - 0.45 - 2 * diff, 0), edges), axis=-1)
    bands = [pixels[y : y + 14].mean(axis=0) for y in range(0, 49, 8)]
    strip = np.concatenate(bands, axis=1)
    strip = cv2.blur(strip, (1, 3))
    padded = np.pad(strip, ((18, 18), (0, 0)), mode="edge")
    return np.hstack([padded[i : i + 160] for i in (0, 8, 13, 16, 18, 20, 23, 28, 36)])


@dataclass
class TreeAxis:
    mean: np.ndarray
    scale: np.ndarray
    hidden: np.ndarray
    bias: np.ndarray
    output: np.ndarray
    offset: np.ndarray
    threshold: float

    @classmethod
    def load(cls, path):
        with np.load(path, allow_pickle=False) as data:
            return cls(
                *(data[key] for key in ("mean", "scale", "hidden", "bias", "output", "offset")),
                float(data["threshold"]),
            )

    def peak(self, image):
        features = (column_features(image) - self.mean) / self.scale
        h = np.tanh(features @ self.hidden + self.bias)
        logits = (h @ self.output + self.offset).ravel()
        score = 1 / (1 + np.exp(-np.clip(logits, -40, 40)))
        x = int(score.argmax())
        return x * 6 + 3, float(score[x])

    def __call__(self, image):
        x, score = self.peak(image)
        return x if score >= self.threshold else None


class BetterGITree:
    """Optional local ONNX benchmark. Single class, only the top box is used."""

    def __init__(self, path, threads=4):
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.model = ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])
        (inp,) = self.model.get_inputs()
        (out,) = self.model.get_outputs()
        if inp.shape != [1, 3, 640, 640] or out.shape != [1, 5, 8400]:
            raise ValueError("unexpected tree detector layout")
        self.name = inp.name

    def peak(self, image):
        check_image(image)
        small = cv2.resize(image, (640, 360), interpolation=cv2.INTER_NEAREST_EXACT)
        data = np.zeros((1, 3, 640, 640), dtype=np.float32)
        data[0, :, 140:500] = small[:, :, 2::-1].transpose(2, 0, 1)
        data *= np.float32(1 / 255)
        pred = self.model.run(None, {self.name: data})[0][0]
        # Greedy NMS cannot remove the top-scoring box.
        x, y, w, h, score = pred[:, pred[4].argmax()]
        if not (
            np.isfinite([x, y, w, h, score]).all()
            and 0 <= x < 640
            and 140 <= y < 500
            and w > 0
            and h > 0
        ):
            return None, 0.0
        return int(1.5 * x), float(score)

    def __call__(self, image):
        x, confidence = self.peak(image)
        return x if confidence >= 0.30 else None


class NearThenAxis:
    """Experimental cascade. Retain the geometric cue for the cropped close-up."""

    def __init__(self, net):
        self.net = net

    def __call__(self, image):
        from .genshin_domain import near_trunk

        x = near_trunk(image)
        return self.net(image) if x is None else x


def interaction_visible(model, image):
    """A keycap on its own can only request a pause. It never authorizes F."""
    from .field import patch

    rect, key = model.templates["TREE"][1]
    return bool(cv2.matchTemplate(patch(image, rect), key, cv2.TM_CCOEFF_NORMED)[0, 0] >= 0.85)


def prompt_onset(model, image):
    """A fading F key or a bright interaction strip can brake, never claim."""
    if interaction_visible(model, image):
        return True
    b, g, r = cv2.split(image[510:562, 1180:1350, :3].astype(np.int16))
    return bool(((g > 200) & (r > 214) & (b < g - 26)).mean() > 0.60)


@dataclass(frozen=True)
class AxisEvidence:
    x: int | None
    source: str
    score: float
    near: bool = False


class FusedTree:
    """Fuse the shared horizontal network with independent shape cues.

    There is no domain ID in the feature set or selection rule. The horizon
    and minimap are search hints handled by the game policy, never by this VP.
    """

    def __init__(self, net, model):
        self.net, self.model = net, model

    def detect(self, image):
        from .genshin_domain import near_trunk, pale_trunk, gateway

        x, score = self.net.peak(image)
        # Pack once before slicing the columns of a captured BGRA frame.
        im = image[:672]
        if im.shape[2] == 4:
            im = cv2.cvtColor(im, cv2.COLOR_BGRA2BGR)
        close = near_trunk(im)
        accepted = score >= self.net.threshold
        if close is not None:
            if accepted and abs(close - x) <= 60:
                return AxisEvidence(round((2 * close + x) / 3), "near+net", score, True)
            if not accepted:
                return AxisEvidence(close, "near", score, True)

        # A bright character can outscore the actual trunk. Accept a pair of
        # consistent, independent geometric anchors over a lone weak peak.
        if score < 0.85 or close is not None:
            core = pale_trunk(im)
            gate = gateway(im)
            if core is not None and gate is not None and abs(core - gate) <= 36:
                return AxisEvidence((core + gate) // 2, "trunk+gate", score)
            if not accepted:
                contour = self.model.trunk(im)
                if contour is not None and any(
                    z is not None and abs(contour - z) <= 36 for z in (core, gate)
                ):
                    return AxisEvidence(contour, "contour", score)
            if accepted and gate is not None and abs(gate - x) <= 60:
                return AxisEvidence(round((gate + 2 * x) / 3), "net+gate", score)

        if accepted and (close is None or score >= 0.85):
            return AxisEvidence(x, "net", score)
        return AxisEvidence(None, "uncertain", score)

    def __call__(self, image):
        return self.detect(image).x
