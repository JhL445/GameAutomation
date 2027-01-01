"""Silver Palace v2. Calibrated vision is opt-in and archive-only."""

from pathlib import Path

from ..games.silverpalace import interpret

FIELDS = {
    "scene": 1,
    "objects": 3,
    "steps": 3,
    "vitality": 3,
    "free_time": 3,
    "claim_text": 3,
    "checked": 3,
    "tasks": 3,
    "base_cost": 3,
    "available": 3,
    "stage": 3,
    "gear": 3,
    "target_label": 3,
    "kit": 1,
    "heat": 1,
    "ultimate": 1,
    "heavy": 1,
    "q_ready": 1,
    "marker_x": 1,
    "costs": 3,
    "multiplier": 3,
    "double": 3,
    "again": 3,
    "daily_ticks": 3,
}


def _panel(im, scene):
    """Only a selected tab may disambiguate the shared header of the daily book."""
    from ..games.menu_ocr import for_image
    from ..navigation_badges import support

    if scene not in ("UNKNOWN", "DAILY", "TRIALS"):
        return
    if scene == "UNKNOWN" and support("silverpalace", "MENU", im):
        lines = for_image(im)
        if (
            lines.line("menu.todo", (511, 463, 611, 498), ("light", 164)) == "待办事项"
            and lines.line("menu.pass", (1404, 460, 1525, 501), ("light", 164)) == "侦探行令"
        ):
            return "MENU"
    left = im[215:261, 255:496, :3].min(axis=2).mean()
    right = im[211:264, 539:790, :3].min(axis=2).mean()
    if min(left, right) < 75 and max(left, right) > 130:
        lines = for_image(im)
        if (
            left > right
            and lines.line("book.daily", (306, 218, 467, 259), ("dark", 155)) == "城中漫游"
        ):
            return "DAILY"
        if (
            left < right
            and lines.line("book.trials", (586, 218, 761, 258), ("dark", 155)) == "历练"
        ):
            return "TRIALS"


class Adapter:
    def __init__(self, root, owner):
        self.detector = None
        model = Path(root) / "silverpalace-v1.npz"
        if model.is_file():
            from ..games.silverpalace_hud import SilverVision

            self.detector = SilverVision(model)

    async def extract(self, reader, depth, requested):
        obs = reader.result
        if self.detector is not None and obs.frame.origin == "REPLAY":
            obs.scene, obs.facts, obs.objects = self.detector.read(obs.frame.pixels, depth)
            if depth == 3 and obs.scene == "UNKNOWN":
                panel = _panel(obs.frame.pixels, obs.scene)
                if panel:
                    obs.scene, obs.facts, obs.objects = panel, {}, []
                    reader.note("selected_panel", page=panel)
            return
        if depth < 3:
            obs.issues.append("awaiting_hud_calibration")
            return
        h, w = obs.frame.pixels.shape[:2]
        # No learned regions yet. Restrict the first pass to a single
        # full-frame read at reference resolution and retain matched boxes.
        lines = await reader.lines("silverpalace_menu", (0, 0, w, h), scale=1)
        obs.scene, obs.facts, obs.objects, obs.issues = interpret(lines)
        if not obs.issues and (panel := _panel(obs.frame.pixels, obs.scene)) and panel != obs.scene:
            # An inactive tab may have contributed arbitrary OCR words. Never
            # transplant claim targets or counters across the correction.
            obs.scene, obs.facts, obs.objects = panel, {}, []
            reader.note("selected_panel", page=panel)

    def assess(self, obs, depth, candidates):
        obs.confidence.scene = "medium" if obs.scene != "UNKNOWN" else "unknown"
        for key in obs.facts:
            obs.confidence.fields[key] = "medium"
        for issue in obs.issues:
            obs.confidence.suspect(issue)
