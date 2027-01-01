"""ZZZ v2. Choose screen families from pixels only, never from the planned route."""

import asyncio
import json
import weakref
from dataclasses import asdict
from pathlib import Path

from ..weights import MODELS

from ext_intf.launch import LaunchError

from ..games.zzz import Vision
from ..games.zzz_disc import METERS, SCREENS, PatrolMenus, power
from ..games.zzz_menu import FIELDS as MENU_FIELDS
from ..games.zzz_menu import inspect_panel, training_link
from ..games.zzz_patrol import PatrolVision
from ..games.field import SampleTemplates, patch
from ..games.zzz_rewards import MenuHeaders, RewardHUD
from ..games.zzz_simulator import SimulatorVision, read_rewards, ultimate_ready
from ..games.zzz_variants import Variants

VERSION = "3.4.0"
ROLES = ("YIXUAN", "FUFU", "LUCIA")
FIELDS = {
    **MENU_FIELDS,
    "scene": 1,
    "active_slot": 1,
    "ultimate_ready": 1,
    "party": 1,
    "engagement": 2,
    "rewards_claimed": 2,
    "hud": 2,
    "counter_ready": 2,
    "interact_ready": 2,
    "training_link": 3,
    "fund_claimable": 2,
    "row_y": 2,
    "training": 2,
    "cost": 2,
    "power_check": 2,
    "power": 3,
    "drops": 3,
    "disc": 3,
    "attributes": 3,
    "materials": 3,
}


class Adapter:
    def __init__(self, root, owner):
        base = Path(root) / "zzz"
        self.build = base / "disc-calibration"
        self._pixels = None
        self._hits = {}
        try:
            pack = MODELS / "zzz"
            for name in ("daily", "team"):
                policy = json.loads((pack / f"{name}.json").read_text(encoding="utf8"))
                if policy["version"] != VERSION:
                    raise ValueError("uncalibrated ZZZ model version")
            self.daily = Vision.load(
                pack / "daily.npz",
                keycaps=True,
                local_region=MODELS.parent / ".local/zzz-region.npz",
            )
            self.variants = Variants(base, VERSION)
            self.headers = MenuHeaders(base, VERSION)
            self.hud = RewardHUD(base, VERSION)
            self.sim = SimulatorVision.load(pack / "team.npz")
            self.patrol = PatrolVision(self.build, reviewed_four=True)
            self.menus = PatrolMenus(self.build, VERSION)
            # The guide can open on Combat when a new event arrives.
            # The local cue must show the inactive Daily tab and the close control.
            self.guide = SampleTemplates(
                self.build,
                "zzz",
                VERSION,
                {
                    "inactive_daily": (
                        "inactive-daily",
                        (379, 80, 417, 101),
                        (473, 80, 511, 101),
                        (751, 80, 794, 101),
                        (853, 110, 909, 160),
                    )
                },
            )
        except (OSError, KeyError, ValueError, StopIteration) as exc:
            raise LaunchError("INVALID_MODEL", "缺少已校准的绝区零模型或参考图。") from exc

    async def extract(self, reader, depth, fields):
        await self._observe(reader, depth)
        if depth == 3 and not reader.result.issues:
            if reader.result.scene == "UNKNOWN":
                prompt = self.daily.login_variant(reader.result.frame.pixels)
                if prompt:
                    reader.result.scene = "ENTRY"
                    reader.result.facts["login_prompt"] = prompt
            inspect_panel(reader)

    async def _observe(self, reader, depth):
        obs = reader.result
        im = obs.frame.pixels
        facts = obs.facts
        # A depth upgrade can re-read the exact same immutable buffer. Do not
        # rescan unchanged regions, retain the pixels or reuse a mutable image.
        if im.flags.writeable or self._pixels is None or self._pixels() is not im:
            self._pixels = weakref.ref(im)
            self._hits = {}
        hits = self._hits
        if "sim" not in hits:
            hits["sim"] = self.sim.read(im)
        sim = hits["sim"]
        if sim in ROLES:
            obs.scene = sim
            facts["active_slot"] = ROLES.index(sim) + 1
            if sim == ROLES[0]:
                facts["ultimate_ready"] = ultimate_ready(im)
            return
        if reader.once("patrol_ready", self.patrol.ready, im):
            obs.scene = "DISC_CHARGED"
            party = self.patrol.party(im)
            if party:
                facts["party"] = list(party)
            else:
                obs.issues.append("party_unconfirmed")
            return
        if depth == 1:
            return

        # HIA and patrol share the result footer. Require the HIA-specific
        # material icons before even considering a generic result template.
        if sim:
            obs.scene = sim
            if sim == "YIXUAN_TEAM":
                facts["party"] = list(self.sim.party(im))
            if sim in ("EXP_4", "YIXUAN_TEAM", "CHECK_POWER"):
                facts["power_check"] = sim != "CHECK_POWER"
            if sim == "MATERIAL_CLEAR" and depth == 3:
                facts["materials"] = await asyncio.to_thread(read_rewards, obs.frame)
                if not facts["materials"]:
                    obs.issues.append("material_count_unreadable")
            return

        # A marked and an unmarked item are different states in IA.
        if reader.once("disc_rank", self.patrol.matches, im, "rank") and reader.once(
            "disc_level", self.patrol.matches, im, "level"
        ):
            obs.scene = "DISC_DETAIL"
            if depth == 3:
                disc = await asyncio.to_thread(self.patrol.detail, im)
                if not disc:
                    obs.issues.append("unverified_disc_identity")
                    return
                facts["disc"] = asdict(disc)
                if disc.mark == "new":
                    facts["attributes"] = await asyncio.to_thread(
                        self.patrol.attributes, im, full=True
                    )
                    if not facts["attributes"]:
                        obs.issues.append("disc_attributes_unreadable")
            return

        # Patrol transfer resembles the store confirmation. Its prompt and
        # BOTH button labels must agree before it can outrank the daily model.
        if "pages" not in hits:
            hits["pages"] = {p: self.menus.score(im, p, 0.90) for p in SCREENS if p != "DAILY"}
        pages = [p for p, score in hits["pages"].items() if score >= 0.90]
        if len(pages) > 1:
            obs.issues.append("conflicting_page_templates")
            return
        if pages:
            page = pages[0]
            obs.confidence.score("patrol_min_correlation", hits["pages"][page])
            obs.scene = "DISC_" + page
            if page == "LIST":
                facts.update(row_y=self.menus.row(im), cost=60)
                if facts["row_y"] is None:
                    obs.issues.append("stage_row_unverified")
            elif page == "TRAINING":
                facts["training"] = self.patrol.training(im)
                if depth == 3 and facts["training"]:
                    from ..games.menu_ocr import for_image

                    link = training_link(for_image(im))
                    if link:
                        facts["training_link"] = link
            elif page in METERS and depth == 3:
                meter = {}
                value = await asyncio.to_thread(power, im, page, self.menus.ocr, readback=meter)
                facts.update(power=value, cost=60, **meter)
                if facts["power"] is None:
                    obs.issues.append("power_unreadable")
                if page == "RESULT":
                    slots = [i for i in range(8) if self.patrol.gold(im, i)]
                    if (
                        not self.patrol.cleared(im)
                        or not 0 < len(slots) < 8
                        or slots != list(range(len(slots)))
                    ):
                        obs.issues.append("disc_slots_unverified")
                        if (
                            0 < len(slots) < 8
                            and slots == list(range(len(slots)))
                            and self.patrol.finish_only(im)
                        ):
                            facts["finish_only_drops"] = slots
                    else:
                        facts["drops"] = slots
            return

        tab = patch(im, (640, 74, 720, 105))
        yellow = (tab[:, :, 0] < 75) & (tab[:, :, 1] > 155) & (tab[:, :, 2] > 195)
        if yellow.mean() >= 0.55:
            score = self.guide.score(im, "inactive_daily")
            if score >= 0.94:
                obs.scene = "F2_COMBAT"
                obs.confidence.score("guide_min_correlation", score)
                return

        menu = reader.once("header", self.headers.read, im)
        if menu:
            obs.scene, score = menu
            if obs.scene == "CITY_FUND_LEVELS":
                variant = self.variants.read(im, "FUND_LEVELS_READY")
                if variant:
                    obs.scene, score = variant
            obs.confidence.score("header_min_correlation", score)
            return

        if "daily" not in hits:
            hits["daily"] = self.daily.read(im)
        daily = hits["daily"]
        if "variant" not in hits:
            hits["variant"] = self.variants.read(im, daily.scene)
        if hits["variant"]:
            obs.scene, score = hits["variant"]
            obs.confidence.score("reviewed_variant", score)
            if obs.scene == "FUND_TASKS":
                facts["fund_claimable"] = self.variants.tasks_ready(im)
            self._counter(obs, im)
            return
        obs.confidence.score("daily_min_correlation", daily.score)
        obs.scene = daily.scene
        facts.update(daily.facts)
        self._counter(obs, im)
        if daily.scene == "WORLD":
            facts["hud"] = self.hud.read(im)
            if self.variants.interact_ready(im):
                facts["interact_ready"] = True

    @staticmethod
    def _counter(obs, im):
        if obs.scene in {"STORE_COUNTER", "CAFE_COUNTER", "BOX_COUNTER"}:
            # Normalized correlation alone also matches a HUD during a fade.
            keys = im[30:153, 1320:1610, :3]
            obs.facts["counter_ready"] = int((keys.min(axis=2) >= 225).sum()) >= 600

    def assess(self, obs, depth, candidates):
        if obs.scene != "UNKNOWN":
            obs.confidence.scene = "high"
        for k, v in obs.facts.items():
            if v is not None:
                obs.confidence.fields[k] = "high"
        for issue in obs.issues:
            if issue in {
                "disc_slots_unverified",
                "party_unconfirmed",
                "unverified_disc_identity",
                "stage_row_unverified",
            }:
                obs.confidence.suspect(issue)
