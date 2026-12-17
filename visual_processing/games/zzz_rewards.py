"""Chinese 3.4 HUD hints. A red badge cannot establish reward eligibility."""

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
