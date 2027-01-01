"""NTE. Observe combat and souvenir navigation independently from reward payment."""

import asyncio
from copy import copy

from ..games.nte_growth import GrowthVision, number
from ..games.nte_menu import FIELDS as MENU_FIELDS
from ..games.nte_menu import inspect_panel
from ..games.resource import Counter

FIELDS = {
    **MENU_FIELDS,
    "scene": 1,
    "active_slot": 1,
    "interaction_prompt": 1,
    "marker": 1,
    "objects": 1,
    "team_verified": 1,
    "portrait_order": 1,
    "activity": 2,
    "boxes": 2,
    "pass_tasks": 2,
    "signin": 2,
    "stage": 2,
    "cost": 2,
    "energy": 3,
    "materials": 3,
    "supply": 3,
    "cassette": 3,
    "drops": 3,
}
BOOKS = {"DOVE", "CLOCK", "COIN", "GALLERY"}
COSTS = {"DOVE40": 40, "DOVE80": 80, "DOUBLE": 80, "SINGLE": 40}
RESULTS = {*COSTS, "DROPS", "GALLERY_REWARD"}


def action_view(v, im):
    """Use the same victory and obstruction precedence as the game controller."""
    for key in ("FULL", "RECONNECT", "LOOT", "VICTORY"):
        if v.match(im, key, 0.74 if key == "VICTORY" else 0.88):
            return key
    if v.score(im, "FIGHT") > 0.70 or ("SECOND" in v.templates and v.score(im, "SECOND") > 0.70):
        return "FIGHT"
    return "UNKNOWN"


def details(v, im, scene):
    """Single-exposure readings. A second, independent image is required in IA."""
    if scene in ("DOUBLE", "SINGLE", "GALLERY_REWARD"):
        from ..games.nte_growth import result_energy

        reading = result_energy(im)
        if reading is not None:
            if scene == "GALLERY_REWARD":
                return {"energy": reading, "drops": [(2 * int(x), name) for x, name in v.drops(im)]}
            return {"energy": reading}
    if scene == "DETAIL":
        return {"cassette": v.cassette(im)}
    reader = Counter()
    if scene == "TOTAL":
        totals = v.totals(reader, im)
        return {"materials": totals if totals and totals[1] else None}
    if scene in ("VIAL", "RESERVE"):
        supply = v.supply(reader, im, scene)
        return {"supply": supply if supply and None not in supply else None}
    book = scene in BOOKS
    rect = (799, 24, 860, 45) if book else (585, 417, 644, 445)
    value = number(reader, im, rect, r"(\d{1,3})/360", True)
    if not value and book and im[56:82, 1598:1628, 2].max() < 90:
        value = number(reader, im, (814, 24, 860, 45), r"(\d)/360", True)
    if not value and not book:
        small = number(reader, im, (588, 417, 644, 445), r"(\d{1,3})/360", True)
        if small and small[0] < 40:
            value = small
    n = (
        value[0]
        if value
        else reader.read(im, rect if book else (580, 418, 645, 444), r"(\d{1,3})/360")
    )
    facts = {"energy": n if type(n) is int and 0 <= n <= 360 else None}
    if scene in ("DROPS", "GALLERY_REWARD"):
        facts["drops"] = [(2 * int(x), name) for x, name in v.drops(im)]
    return facts


class Adapter:
    def __init__(self, root, owner):
        self.model = GrowthVision(root / "nte")
        # Templates for these arenas share the same combat HUD. Never infer the
        # selected stage from the HUD or mutate the model across sessions.
        self.arena = copy(self.model)
        self.arena.templates = self.model.templates.copy()
        self.arena.use_stage("DOVE")

    async def extract(self, reader, depth, fields):
        o = reader.result
        im = o.frame.pixels
        v = self.model
        scene = action_view(v, im)
        if scene == "UNKNOWN":
            scene = action_view(self.arena, im)
        if depth >= 2 and scene == "UNKNOWN":
            # The login-only fallback runs synchronous Windows OCR. Keep the
            # VP event loop free, and never nest a synchronous run inside it.
            scene = await asyncio.to_thread(v.read, im)
        o.scene = scene
        facts = o.facts
        if scene == "FIGHT":
            active = [i for i in (1, 2, 3, 4) if v.active_slot(im, i)]
            if len(active) == 1:
                facts["active_slot"] = active[0]
            if hasattr(v, "gallery_start"):
                order = v.portrait_order(im)
                facts["team_verified"] = order is not None
                if order is not None:
                    facts["portrait_order"] = [i + 1 for i in order]
            else:
                facts["team_verified"] = bool(v.team(im))
        if scene == "VICTORY":
            marker = reader.once("souvenir", lambda: v.marker(im, full=False))
            if marker is None and depth >= 2:
                marker = reader.once("souvenir_full", lambda: v.marker(im, full=True))
            if marker is not None:
                facts["marker"] = [int(c) * 2 for c in marker]
                o.objects.append({"kind": "souvenir", "center": facts["marker"]})
            else:
                o.issues.append("marker_occluded")
        if scene == "LOOT":
            facts["interaction_prompt"] = True
        if depth >= 2:
            facts.update(
                {
                    "DAILY_DONE": {"activity": 100, "boxes": 5},
                    "DAILY20": {"activity": 20},
                    "PASS_DONE": {"pass_tasks": 4},
                    "GIFTS_DONE": {"signin": "seven_claimed"},
                }.get(scene, {})
            )
            if scene in BOOKS:
                facts["stage"] = scene
            if scene in COSTS:
                facts["cost"] = COSTS[scene]
        if depth == 3 and scene in BOOKS | RESULTS | {
            "TOTAL",
            "DETAIL",
            "VIAL",
            "RESERVE",
        }:
            facts.update(await asyncio.to_thread(details, v, im, scene))
        if depth == 3 and reader.line_ocr:
            inspect_panel(reader)
        reader.note("layout", method="reviewed_regions", value=o.scene)

    def assess(self, obs, depth, candidates):
        for k, v in obs.facts.items():
            if v is not None:
                obs.confidence.fields[k] = "high"
            elif k in ("energy", "supply", "materials", "cassette"):
                obs.issues.append(k + "_unreadable")
