"""Optional, versioned multi-region evidence for reviewed ZZZ screen variants."""

import json
from hashlib import sha256
from pathlib import Path

import cv2
import numpy as np

from .zzz import preview


class Variants:
    """Only local, manually labelled images. Never infer the screen from the task."""

    def __init__(self, root: Path, version: str):
        self.rows = []
        self.interact = None
        f = root / "daily-variants-v1.json"
        if not f.is_file():
            return
        data = json.loads(f.read_text(encoding="utf8"))
        if data["version"] != version:
            raise ValueError("stale variant calibration")
        for row in data["samples"]:
            scene = row["scene"]
            if scene not in {
                "LOADING",
                "F2_TARGETS",
                "STORE_COUNTER",
                "BOX_COUNTER",
                "CAFE_COUNTER",
                "FUND_TASKS",
                "FUND_LEVELS_READY",
                "FUND_PRIZE",
                "DISC_CARD",
            }:
                raise ValueError("invalid variant")
            image = (root.parent / row["file"]).resolve(strict=True)
            if not image.is_relative_to(root.parent.resolve()) or image.name != "frame.png":
                raise ValueError("invalid variant image")
            data_bytes = image.read_bytes()
            if sha256(data_bytes).hexdigest() != row["sha256"]:
                raise ValueError("changed calibration frame")
            gray = cv2.cvtColor(
                preview(cv2.imdecode(np.frombuffer(data_bytes, np.uint8), 1)),
                cv2.COLOR_BGR2GRAY,
            )
            cues = []
            for x, y, r, b, pad in row["boxes"]:
                if not (0 <= x < r <= 960 and 0 <= y < b <= 540 and 0 <= pad <= 90):
                    raise ValueError("invalid region")
                t = gray[y:b, x:r].copy()
                if t.size < 150 or t.std() < 12:
                    raise ValueError("uninformative cue")
                cues.append((max(0, x - pad), max(0, y - pad), r + pad, b + pad, t))
            if len(cues) < 2:
                raise ValueError("an independent second cue is required")
            if scene == "FUND_TASKS":
                self.claim_all = gray[500:528, 808:918].copy()
            if scene == "BOX_COUNTER" and [714, 510, 740, 528, 4] in row["boxes"]:
                self.interact = gray[510:528, 714:740].copy()
            self.rows.append((scene, cues))

    def interact_ready(self, pixels):
        """The F glyph survives camera pans. Require a fully lit HUD as well."""
        if self.interact is None or pixels.shape[:2] != (1080, 1920):
            return False
        if (pixels[30:153, 1320:1610, :3].min(axis=2) >= 225).sum() < 600:
            return False
        tile = cv2.cvtColor(preview(pixels)[506:532, 710:744], cv2.COLOR_BGR2GRAY)
        return bool(cv2.matchTemplate(tile, self.interact, cv2.TM_CCOEFF_NORMED).max() >= 0.93)

    def tasks_ready(self, pixels):
        im = preview(pixels)
        g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
        claim = cv2.matchTemplate(g[498:531, 804:922], self.claim_all, cv2.TM_CCOEFF_NORMED).max()
        # The top-right red dot and button text must accompany a completed row.
        dot = im[57:74, 613:634]
        green = im[126:360, 835:877]
        return bool(
            claim > 0.94
            and ((dot[:, :, 2] > 180) & (dot[:, :, 1] < 85)).sum() > 30
            and ((green[:, :, 1] > 125) & (green[:, :, 0] < 70)).sum() > 90
        )

    def read(self, pixels, base):
        if not self.rows:
            return None
        gray = cv2.cvtColor(preview(pixels), cv2.COLOR_BGR2GRAY)
        matches = {}
        for scene, cues in self.rows:
            if base not in {"UNKNOWN", "WORLD", scene} and not (
                base == "BOX_REWARD" and scene == "FUND_PRIZE"
            ):
                continue
            score = 1.0
            # The loading lettering animates. This class may only defer input.
            threshold = 0.79 if scene == "LOADING" else 0.90
            shift = None
            for x, y, r, b, t in cues:
                # The blind-box shop pans horizontally on arrival. Track both
                # wall details under the same translation, never the static HUD.
                wall = scene == "BOX_COUNTER" and b < 270 and len(cues) >= 3
                left, right = x, r
                if wall:
                    dx = shift or 0
                    margin = 175 if shift is None else 0
                    left, right = max(0, x + dx - margin), r + dx + margin
                result = cv2.matchTemplate(gray[y:b, left:right], t, cv2.TM_CCOEFF_NORMED)
                _, peak, _, (px, _) = cv2.minMaxLoc(result)
                if wall:
                    dx = left + px - (x + r - t.shape[1]) // 2
                    if shift is not None and abs(shift - dx) > 12:
                        score = 0
                        break
                    shift = dx
                score = min(score, peak)
                if score < threshold:
                    break
            if score >= threshold:
                matches[scene] = max(matches.get(scene, 0), score)
        if len(matches) == 1:
            return next(iter(matches.items()))
        if matches:
            return "UNKNOWN", 0.0
        return None
