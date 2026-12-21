"""Genshin pixels. Keep an interaction prompt, payment and daily credit separate."""

import asyncio

from ..games.field_steps import Steps
from ..games.field_tasks import FieldTasks
from ..games.genshin import Genshin
from ..games.genshin_menu import FIELDS as MENU_FIELDS
from ..games.genshin_menu import inspect_panel
from ..games.resource import Counter
from ..games.training import Training

FIELDS = {
    **MENU_FIELDS,
    "scene": 1,
    "active_slot": 1,
    "interaction_prompt": 1,
    "tree_x": 1,
    "objects": 1,
    "party": 2,
    "difficulty": 2,
    "domain": 2,
    "signin": 2,
    "battle_pass": 2,
    "pass_rewards": 2,
    "commission_rewards": 3,
    "resin_progress": 3,
    "bonus_claimed": 3,
    "complete": 3,
    "claimable": 3,
    "long_term_points": 3,
    "resin_balance": 3,
    "target": 3,
    "talent": 3,
    "artifact": 3,
}


def action_view(model, im):
    """L1 has no OCR. The clear banner can persist while moving towards the tree."""
    scene, slot = model.read(im)
    if scene in ("START", "FIGHT"):
        return scene, {"active_slot": slot}
    if model.after_clear(im):
        if model.match(im, "TREE", 0.82):
            return "TREE", {"interaction_prompt": True}
        x = model.trunk(im)
        if x is not None:
            return "SEEK", {"tree_x": x * 2, "interaction_prompt": False}
        # The clear banner can persist after the post-combat HUD is ready.
        # Only after_clear() authorizes a scan when the trunk is off screen.
        return "SEEK", {"interaction_prompt": False}
    if scene == "CLEAR":
        return scene, {}
    return "UNKNOWN", {}


class Adapter:
    def __init__(self, root, owner):
        folder = root / "genshin"
        self.model = Genshin()
        self.model.load_entry(folder / "field-calibration")
        self.tasks = FieldTasks(self.model)
        self.steps = Steps(folder, "genshin", self.model.version)
        self.training = Training()

    def menu(self, im):
        m, t = self.model, self.training
        if m.match(im, "RESIN", 0.93):
            return "RESIN"
        if m.match(im, "LOOT", 0.91):
            return "LOOT"
        daily = self.tasks.scene(im)
        if daily == "daily":
            return "DAILY"
        if daily == "world":
            if m.match(im, "INTERACT", 0.82):
                return "INTERACT"
            return "DOOR" if m.match(im, "DOOR", 0.82) else "WORLD"
        for key in (
            "MAP",
            "TEAM",
            "LEY",
            "ABORT",
            "EXIT",
            "LEVELS",
            "DOMAINS",
            "GUIDE_ACTIVE",
            "BOOK",
        ):
            if m.match(im, key, 0.82):
                return key
        for key in ("PAIMON", "LIST", "TALENT", "LEVEL"):
            if t.match(im, key, 0.91):
                return key
        if t.artifact(im):
            return "ARTIFACT"
        if m.match(im, "INSIDE", 0.82) and not m.match(im, "TIMER", 0.67):
            return "INSIDE"
        return "UNKNOWN"

    async def extract(self, reader, depth, fields):
        o = reader.result
        im = o.frame.pixels
        m, t = self.model, self.training
        scene, facts = action_view(m, im)
        if scene == "SEEK" and depth >= 2 and "tree_x" not in facts:
            x = reader.once("tree_fine", lambda: m.trunk(im, scale=2))
            if x is not None:
                facts["tree_x"] = 2 * x
        if scene == "UNKNOWN" and depth >= 2:
            scene = self.menu(im)
            try:
                label = self.steps.identify(im)
                if label:
                    view = self.steps.merge(label, {"scene": scene.lower()})
                    scene = view.pop("scene").upper()
                    facts.update(
                        {k: v for k, v in view.items() if k in FIELDS and FIELDS[k] <= depth}
                    )
            except ValueError:
                o.issues.append("conflicting_page_templates")
                return
        o.scene = scene
        if depth >= 2 and scene in ("TEAM", "START"):
            facts["party"] = m.party(im, hud=scene == "START")
        if scene == "DOMAINS":
            facts["domain"] = m.match(im, "ICE", 0.82)
        if scene == "LEVELS":
            low = m.match(im, "SOLO", 0.82) and m.match(im, "ICE_I", 0.86)
            high = m.match(im, "ICE_IV", 0.82)
            if high != low:
                facts["difficulty"] = "IV" if high else "I"
            elif high:
                o.issues.append("conflicting_anchors")
        if depth == 3:
            if scene == "DAILY":
                view = await self.tasks.read_async(im)
                if view["scene"] != "daily" or any(
                    k in facts and v is not None and facts[k] != v for k, v in view.items()
                ):
                    o.issues.append("conflicting_anchors")
                else:
                    facts.update(
                        {
                            k: v
                            for k, v in view.items()
                            if k in FIELDS and k != "scene" and v is not None
                        }
                    )
            elif scene == "RESIN":
                facts["resin_balance"] = await asyncio.to_thread(lambda: m.resin(im, Counter()))
            elif scene == "LIST":
                facts["target"] = t.target(im)
            elif scene == "LEVEL":
                facts["talent"] = t.talent(im)
            elif scene == "ARTIFACT":
                facts["artifact"] = t.artifact(im)
        o.facts.update(facts)
        if depth == 3 and reader.line_ocr:
            inspect_panel(reader, m)
        reader.note("layout", method="reviewed_regions", value=o.scene)

    def assess(self, obs, depth, candidates):
        for k, v in obs.facts.items():
            if v is not None:
                obs.confidence.fields[k] = "high"
            elif k in ("resin_balance", "party", "target", "talent", "artifact"):
                obs.issues.append(k + "_unreadable")
