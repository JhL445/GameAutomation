"""Optional independent CNN proposals. Never read historical predictions or labels."""

import hashlib
import json
from pathlib import Path

import cv2
import numpy as np


class Candidates:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.spec = json.loads((self.folder / "manifest.json").read_text(encoding="utf8"))
        self.networks = {}

    def _forward(self, name, x):
        if name not in self.networks:
            data = (self.folder / (name + ".onnx")).read_bytes()
            if hashlib.sha256(data).hexdigest() != self.spec[name]["sha256"]:
                raise ValueError("Unexpected candidate weights")
            self.networks[name] = cv2.dnn.readNetFromONNX(np.frombuffer(data, np.uint8))
        net = self.networks[name]
        net.setInput(x)
        y = net.forward()
        if not np.isfinite(y).all():
            raise ValueError("Non-finite prediction")
        return y

    def classify(self, game, pixels):
        if game == "starrail":
            roi, size = pixels[:1024], (128, 72)
        elif game == "wuthering":
            roi, size = pixels[178:572, 1710:1860], (40, 104)
        else:
            raise ValueError("Unsupported game")
        small = cv2.resize(roi, size, interpolation=cv2.INTER_LINEAR)
        blob = cv2.dnn.blobFromImage(cv2.cvtColor(small, cv2.COLOR_BGRA2RGB), 1 / 255)
        logits = self._forward(game, blob).flatten()
        labels = self.spec[game]["labels"]
        if len(logits) != len(labels) or len(labels) < 2:
            raise ValueError("Class dimension mismatch")
        probs = np.exp(logits - logits.max())
        probs /= probs.sum()
        second, first = np.argsort(probs)[-2:]
        return {
            "label": labels[first],
            "softmax": round(float(probs[first]), 6),
            "margin": round(float(probs[first] - probs[second]), 6),
        }

    def marker(self, pixels):
        gray = cv2.cvtColor(pixels[80:880, 312:1614], cv2.COLOR_BGRA2GRAY)
        small = cv2.resize(gray, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
        blob = small[None, None].astype(np.float32) / 127.5 - 1
        peak = self._forward("marker", blob)[0, 0]
        _, logit, _, (i, j) = cv2.minMaxLoc(peak)
        return {
            "center_client": [330 + 8 * i, 98 + 8 * j] if logit >= 0 else None,
            "peak_logit": round(logit, 5),
        }
