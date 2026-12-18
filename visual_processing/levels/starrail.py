"""Route lightweight Star Rail perception and reuse the full v1 feature readers."""

import re

from ..games import starrail as rail
from ..games import starrail_panels as panels
from ..games.guide_model import GuideModel
from ..games.relic_model import TEXT, Classifier, layout
from .scenes import SceneIndex

FIELDS = {
    "scene": 1,
    "mark": 1,
    "battle_state": 1,
    "transition_hint": 3,
    "elements": 2,
    "activity": 2,
    "team": 2,
    "members": 2,
    "support": 2,
    "support_slot": 2,
    "power": 2,
    "milestones_claimed": 2,
    "milestones_claimable": 2,
    "area": 2,
    "tab": 2,
    "xp": 3,
    "weekly_xp": 3,
    "claim_all": 2,
    "claim_active": 2,
    "missions_badge": 2,
    "rewards_badge": 2,
    "refresh_in_minutes": 3,
    "level": 3,
    "tasks": 3,
    "relic": 3,
    "stats": 3,
    "target": 3,
    "main": 3,
    "substats": 3,
}
STATS = {
    "攻击力": "atk",
    "生命值": "hp",
    "防御力": "def",
    "速度": "speed",
    "暴击伤害": "crit_dmg",
    "暴击率": "crit_rate",
    "效果命中": "effect_hit",
    "效果抵抗": "effect_res",
    "击破特攻": "break_effect",
    "能量恢复效率": "energy_regen",
    "治疗量加成": "healing",
}


def stat(text, active):
    match = TEXT.fullmatch(text or "")
    if not match:
        return None
    name, amount = match.groups()
    pct = amount.endswith("%")
    return {
        "type": STATS.get(name, name) + ("_pct" if pct else "_flat"),
        "value": float(amount.rstrip("%")),
        "active": active,
    }


def relic(facts):
    count = facts.get("active_lines")
    return {
        "set": facts.get("set"),
        "slot": facts.get("slot"),
        "rarity": facts.get("stars"),
        "level": facts.get("level"),
        "mark": facts.get("mark"),
        "set_verified": facts.get("set_verified"),
        "main_stat": stat(facts.get("main"), True),
        "substats": [
            stat(s, None if count is None else i < count)
            for i, s in enumerate(facts.get("substats") or [])
        ],
    }


def has_loading_text(pixels):
    """The train animation can persist after the small progress text disappears."""
    import cv2

    x, y, r, b = rail.UPDATE_CHECK
    mask = (pixels[y:b, x:r, 1] > 230).astype("uint8")
    components = cv2.connectedComponentsWithStats(mask)[2][1:]
    return (
        sum(
            22 <= top <= 33 and 15 <= height <= 26 and 3 <= width <= 26
            for _, top, width, height, _ in components
        )
        >= 3
    )


async def train_supply(reader):
    """Recognize an already active login benefit, never a store or renewal page."""
    title = await reader.text("supply.title", (849, 43, 1071, 163))
    match = re.fullmatch(r"列车补给剩余:([1-9][0-9]{0,2})天", title)
    if not match:
        return False
    out = reader.result
    out.scene = "TRAIN_SUPPLY"
    out.facts["supply_days"] = int(match[1])
    box = (824, 894, 1104, 969)
    text = await reader.text("supply.today", box)
    verify = await reader.text("supply.verify", (854, 901, 1076, 958), scale=3, invert=True)
    if text == verify == "点击领取今日补给":
        out.elements.append({"id": "supply_today", "box_client": box, "label": text})
    else:
        out.issues.append("supply_prompt_unverified")
    return True


async def recover_card_amounts(reader):
    """Retry only unreadable counters, using two views and no task-name prior."""
    out = reader.result
    for index, task in enumerate(out.facts.get("tasks", ())):
        prefix = f"tasks.{index}.reward_activity"
        issue = prefix + "_unreadable"
        if issue not in out.issues or task["reward_activity"] is not None:
            continue
        x, _, right, _ = task["box_client"]
        mid = (x + right) // 2
        wide = await reader.text(prefix + ".wide", (mid - 37, 671, mid + 73, 722))
        tight = await reader.text(
            prefix + ".tight", (mid - 24, 684, mid + 59, 724), scale=3, language="en-US"
        )
        if wide == tight and re.fullmatch(r"[+]([1-5]00)", wide):
            task["reward_activity"] = int(wide[1:])
            out.issues.remove(issue)
            out.confidence.rejected[prefix] = "first_read_recovered_by_two_crops"
            reader.note(prefix, method="two_crops_agree", amount=task["reward_activity"])
        elif wide != tight and all(re.fullmatch(r"[+]([1-5]00)", v) for v in (wide, tight)):
            out.issues.append("conflicting_task_rewards")


def battle_hud(pixels):
    """Three independent HUD anchors. Never infer the combat result or grant input."""
    import cv2

    bars = pixels[25:76, 1830:1910, :3].min(axis=2)
    stats = cv2.connectedComponentsWithStats((bars > 145).astype("uint8"))[2][1:]
    pair = sorted(
        int(x)
        for x, y, w, h, n in stats
        if 12 <= y <= 16 and 2 <= w <= 5 and 16 <= h <= 20 and n >= 32
    )
    if len(pair) != 2 or not 11 <= pair[1] - pair[0] <= 13:
        return False
    blue, green, red = cv2.split(pixels[32:64, 1736:1788, :3].astype("int16"))
    auto = ((red > 220) & (green > 170) & (red - blue > 34)).sum()
    blue, green, red = cv2.split(pixels[960:1004, 152:914, :3])
    health = ((blue > 193) & (green > 190) & (red < 120)).sum()
    return 100 <= auto <= 300 and health > 400


def honor_animation(pixels):
    # The rank-up medallion covers the middle of the tabs. The rank in the
    # upper left and the rest of the underlying page are dimmed at the same time.
    green = pixels[:, :, 1]
    return (
        (green[218:286, 201:294] > 180).sum() < 80
        and (green[55:220, 843:1075] > 155).sum() > 5000
        and (green[230:266, 863:1050] > 175).sum() > 1000
    )


def check_daily(out):
    """Validate the track and its partition before projecting requested fields."""
    facts, q = out.facts, out.confidence
    activity = facts.get("activity") or {}
    value = activity.get("current")
    if (
        type(value) is not int
        or activity.get("track_end") != 500
        or not 0 <= value <= 500
        or value % 100
    ):
        q.fields["activity"] = "low"
        if "activity_unreadable" not in out.issues:
            out.issues.append("invalid_activity_track")
        return
    q.fields["activity"] = "high"
    keys = ("milestones_claimable", "milestones_claimed")
    expected = list(range(100, value + 1, 100))
    actual = [n for k in keys for n in facts.get(k, ())]
    verified = (
        all(k in facts for k in keys)
        and sorted(actual) == expected
        and "uncertain_milestone" not in out.issues
    )
    for k in keys:
        q.fields[k] = "high" if verified else "low"
    if verified:
        return
    if "uncertain_milestone" not in out.issues:
        out.issues.append("inconsistent_milestones")
        return
    # Wait for the bright pulse around one *unresolved* red gift to subside.
    # It is never evidence of a claimed or claimable reward.
    missing = set(expected) - set(actual)
    if len(missing) == 1:
        x = (637, 881, 1125, 1369, 1612)[missing.pop() // 100 - 1]
        roi = out.frame.pixels[289:334, x - 22 : x + 36]
        b, g, r = (roi[:, :, i] for i in range(3))
        if (
            ((r > 160) & (g < 90) & (b < 90)).sum() > 140
            and (r > 238).sum() > 1900
            and (r[12:34, 8:36] < 125).sum() < 30
        ):
            q.score("milestone_flash", int((r > 238).sum()))


class Adapter:
    def __init__(self, root, owner):
        self.root = root
        index = root / "starrail-scenes-v1.npz"
        self.index = SceneIndex.load(index) if index.exists() else None
        self.model, self.guide = owner.model, owner.guide

    @staticmethod
    def assess(out, depth, candidates):
        q = out.confidence
        if depth == 1:
            if out.scene != "UNKNOWN" and (
                q.scores.get("cosine", 1) < 0.85 or q.scores.get("margin", 1) < 0.10
            ):
                q.scene = "medium"
            if candidates is not None:
                guess = candidates.classify("starrail", out.frame.pixels)
                q.candidates["scene"] = guess
                if guess["label"] != out.scene:
                    # Even two classifiers agreeing cannot override a missing UI anchor.
                    q.rejected["scene"] = "not_confirmed_by_layout_or_index"
                    if out.scene != "UNKNOWN":
                        q.scene = "low"
                        q.suspect("scene_disagreement")
                elif guess["margin"] < 0.15 and q.scene == "medium":
                    q.scene = "low"
                    q.suspect("weak_class_separation")
        if out.scene == "RELIC":
            if "mark" in out.facts:
                q.fields["mark"] = "high" if out.facts["mark"] else "unknown"
            if depth == 3 and "relic" in out.facts:
                q.fields["relic"] = "low" if out.issues else "high"
        if "incomplete_honor" in out.issues:
            for k in ("level", "xp", "weekly_xp"):
                if not out.facts.get(k):
                    q.fields[k] = "unknown"
        if any(i.startswith("tasks.") for i in out.issues):
            q.fields["tasks"] = "low"
        if "incomplete_equipped_relic" in out.issues:
            q.fields["equipped_relic"] = "low"

    async def extract(self, reader, depth, names):
        result = reader.result
        pixels = result.frame.pixels
        q = result.confidence
        is_drop = reader.once("drop_layout", layout, pixels) is not None
        hint = "UNKNOWN"
        if is_drop:
            hint = "RELIC"
        elif self.index:
            hint, score, margin = reader.once("scene_index", self.index.predict, pixels)
            reader.note("scene_index", cosine=score, margin=margin)
            q.score("cosine", score)
            q.score("margin", margin)
            if depth == 1:
                q.candidates["index"] = hint
                if hint == "UNKNOWN":
                    q.suspect("weak_index_match" if score < 0.73 else "small_index_margin")
                elif hint in ("RELIC", "CONFIRM"):
                    q.suspect("drop_layout_missing" if hint == "RELIC" else "ambiguous_dialog")
                elif hint == "BUILD_PLAN":
                    # The same category sidebar is visible even when the body is empty.
                    ink = float((pixels[459:514, 777:1116, 1] < 145).mean())
                    q.score("recommendation_ink", ink)
                    if ink < 0.01:
                        q.suspect("missing_recommendation_body")
                        hint = "UNKNOWN"
            if hint in ("RELIC", "CONFIRM"):
                hint = "UNKNOWN"  # Similar dialogs require text verification at L2.
        if hint == "LOADING" and not (has_loading_text(pixels) or rail._loading(result.frame)):
            if depth == 1:
                q.suspect("loading_anchor_missing")
            hint = "UNKNOWN"
        if depth == 1:
            result.scene = hint
            if hint == "UNKNOWN":
                result.issues.append("scene_unresolved" if self.index else "scene_index_missing")
            if is_drop:
                result.facts["mark"] = panels._mark(pixels)
                if result.facts["mark"] is None:
                    result.issues.append("mark_unreadable")
            if hint in ("BATTLE", "BATTLE_RESULT"):
                result.facts["battle_state"] = "fighting" if hint == "BATTLE" else "result"
            return

        if is_drop and (depth == 2 or names and names <= {"scene", "mark", "elements"}):
            result.scene = "RELIC"
            result.facts["mark"] = panels._mark(pixels)
            if result.facts["mark"] is None:
                result.issues.append("mark_unreadable")
            elif result.facts["mark"] == "none":
                for key, title, box in (
                    ("lock", "锁定", panels.LOCK),
                    ("discard", "弃置", panels.DISCARD),
                ):
                    result.elements.append({"id": key, "label": title, "box_client": box})
            return

        # Honor ranks use the same digit centroids. Loading must not depend
        # on whether a relic screen happened to precede this menu.
        if self.model is None and (self.root / "relic-v1.npz").is_file():
            self.model = Classifier.load(self.root / "relic-v1.npz")
        if is_drop and self.model is None:
            result.scene = "RELIC"
            result.issues.append("relic_model_missing")
            return
        if not is_drop and self.guide is None and (self.root / "guide-v2.npz").is_file():
            self.guide = GuideModel.load(self.root / "guide-v2.npz")
        # L2 can use the navigation icons even if no L3 request has ever run.
        reader.model, reader.guide = self.model, self.guide
        if (
            depth == 2
            and hint == "CHARACTER"
            and (
                await reader.text("my_relics", (431, 230, 660, 312)) == "我的遗器"
                and await reader.text("current_relics", (785, 223, 1204, 298)) == "当前搭配遗器"
            )
        ):
            result.scene = "CHARACTER"
            return

        if names == {"tab"} or names == {"scene", "tab"}:
            if await rail.interruption(reader):
                return
            title = await reader.text("guide_header", (94, 22, 291, 107))
            if title in ("无名勋礼任务", "无名勋礼奖励"):
                result.scene = "NAMELESS_HONOR"
                if honor_animation(pixels):
                    result.issues.append("honor_level_animation")
                else:
                    result.facts["tab"] = title[-2:]
                    q.fields["tab"] = "high"
                return
        # Only checked panel titles can enable a specialised extractor.
        if (
            not is_drop
            and (
                depth == 2
                or names
                and names <= {"scene", "activity", "milestones_claimed", "milestones_claimable"}
            )
            and (
                await reader.text("guide", rail.GUIDE) == "星际和平指南"
                and await reader.text("guide_tab", rail.DAILY) == "每日实训"
            )
        ):
            if await rail.interruption(reader):
                return
            await rail.daily_training(reader, False, counters_only=True)
            if result.scene == "DAILY_TRAINING":
                check_daily(result)
            return
        if hint in ("TEAM", "SUPPORT") and await panels.party_panel(reader, False):
            return
        if hint in ("STAGE", "BATTLE_RESULT") and await rail.battle_panel(reader, False):
            if result.scene == "BATTLE_RESULT":
                result.facts["battle_state"] = "result"
            return
        await rail.extract(reader, brief=False)
        if (
            result.scene == "UNKNOWN"
            and result.issues == ["insufficient_anchors"]
            and await train_supply(reader)
        ):
            result.issues.remove("insufficient_anchors")
            return
        if result.scene == "DAILY_TRAINING":
            check_daily(result)
            if depth == 3 and (not names or "tasks" in names):
                await recover_card_amounts(reader)
        elif result.scene == "NAMELESS_HONOR":
            if honor_animation(pixels):
                result.issues.append("honor_level_animation")
                result.elements.clear()
                result.facts.clear()
            elif result.facts.get("tab") in ("任务", "奖励"):
                q.fields["tab"] = "high"
        elif result.scene == "WORLD" and result.facts.get("area"):
            q.fields["area"] = "high"
        if depth == 3 and result.scene == "UNKNOWN" and result.issues == ["insufficient_anchors"]:
            # Only offer read-only context after normal dialog recognition failed.
            if battle_hud(pixels):
                result.facts["transition_hint"] = "battle_hud"
                return
            body = pixels[:1024, :, :3]
            if body.max() <= 24 and int(body.max()) - int(body.min()) <= 2:
                result.facts["transition_hint"] = "dark_frame"
                return
            title = await reader.text("warning", (735, 366, 1185, 473), invert=True)
            if title == "警告:游戏前详阅":
                result.facts["transition_hint"] = "startup_warning"
            elif await reader.text("welcome", (997, 151, 1196, 218)) == "欢迎进入游戏":
                result.facts["transition_hint"] = "welcome_banner"
            elif self.index:
                similarity = self.index.background_similarity(pixels)
                if similarity is not None:
                    q.score("loading_background_second_match", similarity)
                    if similarity >= 0.85:
                        result.facts["transition_hint"] = "loading_backdrop"
        if result.scene == "RELIC":
            result.facts["relic"] = relic(result.facts)
        elif result.scene == "UNKNOWN" and hint == "BATTLE":
            # An unconfirmed thumbnail cannot authorize a combat action.
            reader.note("possible_scene", label=hint)
        elif result.scene == "BATTLE_RESULT":
            result.facts["battle_state"] = "result"
