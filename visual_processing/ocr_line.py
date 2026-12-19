"""Optional CPU text recognition for pre-localized UI lines. No capture or input."""

from dataclasses import dataclass
from math import ceil


@dataclass(frozen=True)
class LineReading:
    text: str
    # Uncalibrated CTC token scores, never an authorization to click.
    score: float | None = None


class OnnxLine:
    """One warmed PP-OCR recognizer with an embedded alphabet, BGR input."""

    def __init__(self, path, *, threads=2):
        # Some Windows wheels fault inside the native loader after Qt starts.
        # This cannot be caught with a Python exception after the import.
        import sys

        if (
            sys.platform == "win32"
            and "PyQt5.QtCore" in sys.modules
            and "onnxruntime" not in sys.modules
        ):
            from importlib.metadata import version

            if version("onnxruntime") != "1.20.1":
                raise RuntimeError("Install the Qt-compatible runtime in requirements-capture.txt")
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.model = ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])
        self.input = self.model.get_inputs()[0].name
        alphabet = self.model.get_modelmeta().custom_metadata_map["character"].splitlines()
        self.symbols = ["", *alphabet, " "]
        if self.model.get_outputs()[0].shape[-1] != len(self.symbols):
            raise ValueError("model and alphabet disagree")

    def recognize(self, image, *, compact=False):
        import cv2
        import numpy as np

        height, width = image.shape[:2]
        if not height or not width or image.ndim != 3 or image.shape[2] not in (3, 4):
            raise ValueError("empty or unsupported line crop")
        w = min(1536, ceil(48 * width / height))
        scaled = cv2.resize(image[:, :, :3], (w, 48)).astype(np.float32)
        padded = max(64, 32 * ceil(w / 32)) if compact else max(320, w)
        tensor = np.zeros((1, 3, 48, padded), np.float32)
        tensor[0, :, :, :w] = (scaled.transpose(2, 0, 1) / 127.5) - 1
        scores = self.model.run(None, {self.input: tensor})[0][0]
        tokens = scores.argmax(axis=1)
        keep = (tokens != 0) & (tokens != np.r_[-1, tokens[:-1]])
        indices = tokens[keep]
        text = "".join(self.symbols[i] for i in indices)
        score = float(scores[keep, indices].mean()) if len(indices) else None
        return LineReading(text, score)
