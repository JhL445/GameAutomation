"""Chinese 3.4 HUD hints. A red badge cannot establish reward eligibility."""

from typing import ClassVar
from pathlib import Path

from visual_processing.demonstration import events, load_image
from visual_processing.games.zzz import crop, preview

# Icon, keycap and notification are distinct cues in the 960x540 preview.
HUD = {
    "events": ("F1", (678, 26, 703, 48), (682, 56, 701, 70), (674, 12, 690, 29)),
    "city_fund": ("F3", (766, 22, 792, 49), (768, 56, 791, 70), (762, 12, 778, 29)),
}


def _red(view):
    import cv2

    return cv2.inRange(view, (0, 0, 166), (89, 89, 255))


def _match(view, template):
    import cv2

    return cv2.matchTemplate(view, template, cv2.TM_CCOEFF_NORMED).max()


class RewardHUD:
    """Read only on a previously verified WORLD. This module issues no commands."""

    def __init__(self, root: Path, version: str):
        if version != "3.4.0":
            raise ValueError("Unsupported ZZZ HUD version")
        self.refs = {k: [] for k in HUD}
        for segment in ("06", "19"):  # Two phases of the pulsing red marker.
            folder = Path(root) / "daily-calibration" / segment
            log = events(folder)
            first = next((e for e in log if e["event"] == "frame"), None)
            if first is None:
                raise ValueError("Missing ZZZ HUD reference")
            meta = log[0]
            if (
                meta["game"] != "zzz"
                or meta["version"] != version
                or meta["source"] != "codex"
                or first["frame"]["source"] != "WGC"
                or not first["input_ready"]
                or not first["frame"]["is_foreground"]
                or [e["scene"] for e in log if e["event"] == "label"] != ["WORLD"]
            ):
                raise ValueError("Invalid ZZZ HUD reference")
            im = preview(load_image(folder, first))
            for name, (_, icon, key, badge) in HUD.items():
                self.refs[name].append(
                    (crop(im, icon).copy(), crop(im, key).copy(), _red(crop(im, badge)))
                )

    def read(self, im):
        result = dict.fromkeys(HUD)
        if im.shape[:2] != (1080, 1920):
            return result
        image = preview(im)
        for name, (shortcut, icon, key, badge) in HUD.items():
            if not any(
                _match(crop(image, icon, 3), i) >= 0.90 and _match(crop(image, key, 3), k) >= 0.94
                for i, k, _ in self.refs[name]
            ):
                continue
            marker = _red(crop(image, badge, 3))
            visible = any(_match(marker, b) >= 0.78 for _, _, b in self.refs[name])
            result[name] = {"key": shortcut, "badge": True if visible else None}
        return result

    def pair(self, before, after):
        first, second = self.read(before), self.read(after)
        return {k: first[k] if first[k] == second[k] else None for k in HUD}


class MenuHeaders:
    """Separate page identity from claim eligibility. No reward state is inferred."""

    regions: ClassVar = {
        "EVENTS_LIST": ((32, 10, 79, 43), (128, 14, 181, 39), (72, 83, 169, 113)),
        "CITY_FUND_LEVELS": (
            (12, 54, 170, 96),
            (24, 248, 155, 283),
            (580, 12, 685, 40),
        ),
    }

    def __init__(self, base, version):
        import numpy as np

        self.templates = {}
        file = base / f"menu-headers-{version}.npz"
        if file.exists():
            with np.load(file, allow_pickle=False) as saved:
                for scene, boxes in self.regions.items():
                    patches = []
                    for j, (l, t, r, b) in enumerate(boxes):
                        p = saved[f"{scene}_{j}"]
                        if p.shape != (b - t, r - l, 3) or p.dtype != np.uint8 or p.std() < 8:
                            raise ValueError("invalid menu template")
                        patches.append(p)
                    self.templates[scene] = patches

    def read(self, pixels):
        if not self.templates:
            return None
        image = preview(pixels)
        matches = []
        for label, refs in self.templates.items():
            score = min(
                float(_match(crop(image, box), ref))
                for box, ref in zip(self.regions[label], refs, strict=True)
            )
            if score >= 0.94:
                matches.append((label, score))
        return matches[0] if len(matches) == 1 else None
