"""Wuthering observations. Keep direction markers and costs separate from movement and spend decisions."""

import re
from types import SimpleNamespace

import cv2

from ext_intf.launch import LaunchError

from ..games.field import patch
from ..games.field_steps import Steps
from ..games.field_tasks import FieldTasks, _ConflictingReadings
from ..games.human_cues import matches
from ..games.menu_ocr import menu
from ..games.waveplate_ocr import prompt, read_currency
from ..games.wuthering import REWARD_PROMPT, Wuthering
from ..games.wuthering_daily import daily_details
from ..games.wuthering_menu import inspect_panel

FIELDS = {
    "scene": 1,
    "active_slot": 1,
    "battle_state": 1,
    "objects": 1,
    "interaction_prompt": 1,
    "activity": 2,
    "waveplate": 2,
    "monthly_prompt": 3,
    "login_prompt": 3,
    "daily_task": 3,
    "due": 3,
    "ready_task": 3,
    "reward_prompt": 3,
    "pass_level": 3,
    "pass_tab": 3,
    "pass_xp": 3,
    "pass_max": 3,
    "dialog": 3,
    "reward_options": 2,
    "elements": 2,
    "party": 2,
    "claimed_tiers": 2,
    "task_ready": 2,
    "claimable": 2,
    "complete": 2,
    "target": 3,
    "target_name": 3,
    "defeated": 3,
    "waveplate_task_remaining": 3,
    "signin": 2,
    "checked_campaign_badges": 2,
    "battle_pass": 2,
    "pass_rewards": 2,
}


async def number(reader, name, box, pattern):
    """OCR agreement on pixels. Do not infer inventory from the selected multiplier."""
    values = []
    for scale, threshold in ((2, 161), (2, None), (3, 130)):
        if name == "double":
            # The same number can be white or red on black.
            pixels = patch(reader.result.frame.pixels, box)
            region = SimpleNamespace(
                pixels=cv2.cvtColor(pixels[:, :, 2], cv2.COLOR_GRAY2BGR),
                rect=tuple(2 * v for v in box),
            )
            lines = await reader.ocr.read(
                region,
                scale=3,
                threshold={161: 75, None: None, 130: 100}[threshold],
                invert=True,
                language="en-US",
            )
            text = "".join("".join(line.text.split()) for line in lines)
        else:
            text = await reader.text(
                f"{name}.{scale}.{threshold}",
                tuple(2 * v for v in box),
                scale=scale,
                threshold=threshold,
                invert=True,
                language="en-US",
            )
        match = re.fullmatch(pattern, text)
        if match:
            values.append(int(match[1]))
    if len(values) >= 2 and len(set(values)) == 1:
        return values[0]
    reader.result.issues.append(f"{name}_unreadable")
    return None


async def material_counter(reader, rect, required):
    # Both white and red numerators are bright on the red channel. The right edge
    # of the fourth icon looks like a digit, so crop it out before recognition.
    pixels = patch(reader.result.frame.pixels, rect)
    region = SimpleNamespace(
        pixels=cv2.cvtColor(pixels[:, :, 2], cv2.COLOR_GRAY2BGR),
        rect=tuple(2 * v for v in rect),
    )
    values = []
    for scale, threshold in ((2, None), (3, 140), (3, 105 if required == 46 else None)):
        lines = await reader.ocr.read(
            region, scale=scale, threshold=threshold, invert=True, language="en-US"
        )
        text = "".join("".join(line.text.split()) for line in lines)
        match = re.fullmatch(r"(0|[1-9][0-9]{0,3})/([0-9]+)", text)
        if match:
            if match[2] != str(required):
                return None
            values.append(int(match[1]))
    return values[0] if len(values) >= 2 and len(set(values)) == 1 else None


async def read_inventory(reader, model, target):
    """Only use the reviewed first row for this particular material family."""
    im = reader.result.frame.pixels
    if not model.match(im, "ASH_MATERIAL", 0.96):
        target["green_blue_purple"] = target["gold"] = None
        return
    if target["green_blue_purple"] is None:
        counts = [
            await material_counter(reader, (x, 153, x + 42, 166), needed)
            for x, needed in ((544, 5), (601, 5), (658, 13))
        ]
        if None not in counts:
            target["green_blue_purple"] = counts
            reader.note("materials", method="verified_ratios", values=counts)
    if target["gold"] is None:
        gold = await material_counter(reader, (719, 153, 755, 166), 46)
        if gold is not None:
            target["gold"] = [gold, 46]
            reader.note("gold", method="verified_ratio", value=gold)


def single_zero(im):
    mask = cv2.inRange(patch(im, (180, 447, 264, 477)), (0, 185, 195), (216, 255, 255))
    stats = [s for s in cv2.connectedComponentsWithStats(mask)[2][1:] if s[4] > 35]
    if len(stats) != 1:
        return False
    x, y, w, h, _ = stats[0]
    contours, _ = cv2.findContours(
        mask[y : y + h, x : x + w], cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE
    )
    return (
        12 <= x <= 20
        and 22 <= w <= 28
        and 32 <= h <= 39
        and len(contours) == 2
        and min(map(cv2.contourArea, contours)) > 180
    )


def marker_position(model, im, confidence=None, *, full=False):
    # Coarse search followed by an original-resolution check. Reject weak peaks.
    gray = cv2.cvtColor(im[80:880, 312:1614], cv2.COLOR_BGRA2GRAY)
    ref = cv2.cvtColor(model.templates["CHEST"][0][1], cv2.COLOR_BGR2GRAY)

    if full:
        # Search every original-size location, not only the coarse winner.
        scores = cv2.matchTemplate(gray, ref, cv2.TM_CCOEFF_NORMED)
        _, score, _, (x, y) = cv2.minMaxLoc(scores)
        if confidence is not None:
            confidence.score("marker_ncc", score)
        return (x // 2 + 164, y // 2 + 48) if score >= 0.79 else None

    def small(a):
        return cv2.resize(a, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)

    peak = cv2.matchTemplate(small(gray), small(ref), cv2.TM_CCOEFF_NORMED)
    _, score, _, (x, y) = cv2.minMaxLoc(peak)
    if confidence is not None:
        confidence.score("marker_coarse", score)
    if score < 0.58:
        return None
    x0, y0 = max(0, 2 * x - 4), max(0, 2 * y - 4)
    fine = cv2.matchTemplate(gray[y0 : 2 * y + 36, x0 : 2 * x + 36], ref, cv2.TM_CCOEFF_NORMED)
    _, score, _, (dx, dy) = cv2.minMaxLoc(fine)
    if confidence is not None:
        confidence.score("marker_ncc", score)
    return ((x0 + dx) // 2 + 164, (y0 + dy) // 2 + 48) if score >= 0.79 else None


def checked_activity(value, completed):
    # 100 is the last reward threshold. More points may already have accrued.
    if type(value) is not int or not 0 <= value <= 999 or (completed and value < 100):
        return None
    return value


def card_anchors(im, pages):
    """Animated backdrop can change absolute brightness, not the prompt and day suffix."""
    if "monthly_card" not in pages:
        return None
    _, _, refs = pages["monthly_card"]
    for rect in ((396, 470, 566, 489), (509, 440, 536, 461)):
        if rect not in refs:
            return None
        score = float(cv2.matchTemplate(patch(im, rect), refs[rect], cv2.TM_CCOEFF_NORMED)[0, 0])
        if score < 0.96:
            return None
    return True


async def login_card(reader, pages):
    if not card_anchors(reader.result.frame.pixels, pages):
        return None
    if reader.line_ocr and reader.once("monthly_line", prompt, reader, "monthly_card"):
        return "monthly_card"
    text = "点击领取今日月相观测卡奖励"
    box = (757, 925, 1165, 999)
    if (
        await reader.text("monthly.prompt", box) == text
        or await reader.text("monthly.bright", box, scale=3, invert=True) == text
    ):
        reader.note("monthly", method="dual_anchors_and_text")
        return "monthly_card"
    return None


def training_tab_visible(model, im, confidence):
    """The two states of the guide icon differ by a 10% hover animation."""
    rect, icon = model.templates["TRAINING_TAB"][0]
    score = model.score(im, "TRAINING_TAB")
    if score < 0.90:
        x, y, right, bottom = (2 * v for v in rect)
        hover = cv2.resize(icon, (right - x + 6, bottom - y + 6))
        crop = im[y - 3 : bottom + 3, x - 3 : right + 3, :3]
        score = max(score, float(cv2.matchTemplate(crop, hover, cv2.TM_CCOEFF_NORMED)[0, 0]))
    confidence.score("training_tab_ncc", score)
    return score >= 0.90


def waveplate_title(im, pages):
    """Locate a reviewed counter independently of the digits in the page template.

    The match provides a crop only. Never copy task state, badges, or the original
    progress value from a partial page match.
    """
    hits = []
    titles = {
        "login_ready": (225, 257, 375, 275),
        "tier20_ready": (225, 188, 374, 204),
        "kill_gap": (224, 363, 370, 382),
    }
    for name, box in titles.items():
        if name not in pages:
            continue
        scene, _, regions = pages[name]
        if scene != "daily" or box not in regions:
            continue
        # The last three reference rows overlap the nearby number crop.
        ref = regions[box][:-6]
        view = patch(im, box)[:-6]
        if (
            cv2.matchTemplate(view, ref, cv2.TM_CCOEFF_NORMED)[0, 0] >= 0.965
            and cv2.absdiff(view, ref).mean() <= 8
        ):
            hits.append(name)
    if len(hits) > 1:
        raise ValueError("conflicting_waveplate_titles")
    return hits[0] if hits else None


def pending_guide(im, model, confidence):
    """The header slides into place before the tab or task list is visible."""
    box, header = model.templates["PAGE"][0]
    x, y, right, bottom = (2 * v for v in box)
    response = cv2.matchTemplate(im[y - 16 : bottom + 4, x:right, :3], header, cv2.TM_CCOEFF_NORMED)
    _, score, _, (_, offset) = cv2.minMaxLoc(response)
    confidence.score("guide_header_ncc", score)
    if score >= 0.90:
        confidence.score("guide_header_dy", offset - 16)
        return True
    return False


def pending_daily(im, confidence):
    # Require both the pale card bodies and the activity coin to be fading in.
    # A missing OCR result alone is not evidence of an animation.
    cards = float((im[211:381, 850:1289, 1] > 205).mean())
    coin = float((im[906:1020, 219:331, 1] > 220).mean())
    confidence.score("daily_card_ink", cards)
    confidence.score("daily_coin_ink", coin)
    return cards < 0.05 and coin < 0.27


class Adapter:
    def __init__(self, root, owner):
        base = root / "wuthering"
        try:
            self.model = Wuthering(base / "field-calibration")
            self.steps = Steps(base, self.model.game, self.model.version)
        except (ValueError, OSError, KeyError, StopIteration) as exc:
            raise LaunchError("INVALID_MODEL", "鸣潮模板缺失或版本不符。") from exc
        self.daily = FieldTasks(self.model)

    def assess(self, out, depth, candidates):
        from math import dist

        q = out.confidence
        im = out.frame.pixels
        anchors = {
            "FIGHT": "FIGHT",
            "START": "START",
            "CLEAR": "CLEAR",
            "ECHO": "ECHO",
            "TRAINING_TARGET": "LILY",
            "TEAM": "TEAM",
            "DOMAIN": "DOMAIN",
            "SETTLED": "SETTLED",
            "REWARD_CONFIRM": "PAY",
        }
        if out.scene in anchors:
            q.score("scene_ncc", self.model.score(im, anchors[out.scene]))
        if out.scene == "FIGHT":
            q.score("clock_ncc", self.model.score(im, "CLOCK"))
            q.score("hud_ncc", self.model.score(im, "HUD"))
        slot = out.facts.get("active_slot")
        if slot in (1, 2, 3):
            q.score("slot_ncc", self.model.score(im, slot))
            q.fields["active_slot"] = "high"
        if out.objects:
            q.fields["objects"] = "high" if q.scores.get("marker_ncc", 0) >= 0.85 else "medium"
        elif "marker_unobserved" in out.issues:
            q.fields["objects"] = "unknown"
        if "activity" in out.facts:
            q.fields["activity"] = "high" if out.facts["activity"] is not None else "unknown"
        if "material_count_unverified" in out.issues:
            q.fields["target"] = "low"
        if "waveplate" in out.facts:
            q.fields["waveplate"] = (
                "high"
                if out.facts["waveplate"]
                and all(v is not None for v in out.facts["waveplate"].values())
                else "low"
            )
        if "monthly_prompt" in out.facts:
            q.fields["monthly_prompt"] = "high" if out.facts["monthly_prompt"] else "unknown"
        if "reward_options" in out.facts:
            options = out.facts["reward_options"] or []
            q.fields["reward_options"] = (
                "high"
                if len(options) == 2 and all(x["cost"] is not None for x in options)
                else "low"
            )
        # An explicit conflict between the marker and the independent
        # detector cannot be cleared by omitting that detector on a reread.
        if candidates is None or (depth != 1 and out.scene != "CLEAR"):
            return
        if out.scene in ("FIGHT", "START") and slot is not None:
            guess = candidates.classify("wuthering", im)
            q.candidates["active_slot"] = guess
            if guess["label"] != str(slot):
                q.rejected["active_slot"] = "slot_hud_disagreement"
                q.fields["active_slot"] = "low"
        if out.requested and "objects" not in out.requested:
            return
        # Shadow detector is deliberately run even during combat to surface hard negatives.
        # Neither a logit nor a high NCC overrides the independent CLEAR and clock checks.
        marker = candidates.marker(im)
        q.candidates["marker"] = marker
        xy = marker["center_client"]
        if xy is not None:
            if out.scene != "CLEAR":
                q.rejected["marker"] = "outside_clear_scene"
            elif not out.objects:
                q.rejected["marker"] = "no_matching_template"
            elif dist(out.objects[0]["center_client"], xy) > 12:
                q.rejected["marker"] = "inconsistent_center"
                q.fields["objects"] = "low"
                out.issues.append("conflicting_marker")
                out.objects.clear()

    async def payment(self, reader, depth, names):
        out = reader.result
        im = out.frame.pixels
        if not names or "waveplate" in names:
            balance = await number(reader, "waveplate", (686, 19, 777, 45), r"([0-9]{1,3})/240")
            if balance is not None and balance > 240:
                balance = None
                out.issues.append("invalid_balance")
            out.facts["waveplate"] = {"current": balance, "maximum": 240}
            if depth == 3:
                out.facts["waveplate"]["reserve"] = await number(
                    reader, "reserve", (557, 19, 630, 45), r"([0-9]{1,4})"
                )
                if reader.line_ocr:
                    extra = read_currency(reader)
                    # Keep the independent multi-read payment guard. Disagreement
                    # must never promote a value to an authorization to spend.
                    if extra:
                        for k in ("current", "reserve"):
                            prior = out.facts["waveplate"][k]
                            if prior is not None and extra[k] is not None and extra[k] != prior:
                                out.facts["waveplate"][k] = None
                                out.issues.append("waveplate_conflict")
        if names and not names.intersection({"elements", "reward_options"}):
            return
        options = []
        paired_labels = matches("wuthering", "offer", im)
        for key, mult, box, roi in (
            ("SINGLE", 1, (235, 324, 412, 353), (260, 326, 294, 351)),
            ("DOUBLE", 2, (542, 324, 718, 353), (570, 326, 604, 351)),
        ):
            # The double cost may be red. Test the label independently of the number.
            present = self.model.match(im, key, 0.90)
            if not present:
                rect, icon = self.model.templates[key][-1]
                present = cv2.matchTemplate(patch(im, rect), icon, cv2.TM_CCOEFF_NORMED)[0, 0] >= (
                    0.90 if paired_labels else 0.95
                )
            if not present:
                out.issues.append(key.lower() + "_unconfirmed")
                continue
            cost = await number(reader, key.lower(), roi, r"([0-9]{1,3})")
            if cost is not None and cost not in (40 * mult, 60 * mult):
                out.issues.append("unexpected_cost")
                cost = None
            options.append({"id": key.lower(), "multiplier": mult, "cost": cost})
            out.elements.append({"id": key.lower(), "box_client": [2 * x for x in box]})
        if (
            len(options) == 2
            and all(o["cost"] is not None for o in options)
            and options[0]["cost"] * 2 != options[1]["cost"]
        ):
            out.issues.append("conflicting_costs")
            for option in options:
                option["cost"] = None
        out.facts["reward_options"] = options

    async def extract(self, reader, depth, names):
        out = reader.result
        im = out.frame.pixels
        model = self.model
        state, slot = reader.once("combat_state", model.read, im)
        if state:
            out.scene = state
            out.facts.update(active_slot=slot, battle_state=state.lower())
            if state == "CLEAR":
                out.facts["interaction_prompt"] = model.match(im, "REWARD", REWARD_PROMPT)
                if not names or "objects" in names:
                    marker = marker_position(model, im, out.confidence, full=depth >= 2)
                    if marker:
                        x, y = marker
                        out.objects.append(
                            {
                                "type": "reward_chest_marker",
                                "center_client": [2 * x, 2 * y],
                                "center_normalized": [x / 960, y / 540],
                            }
                        )
                    elif not out.facts["interaction_prompt"]:
                        out.issues.append("marker_unobserved")
            return
        # In a domain before the start prompt, the static HUD and objective
        # must agree. A missing combat clock alone never means ready or clear.
        if (
            model.match(im, "READY", 0.90)
            and model.match(im, "HUD", 0.90)
            and not model.match(im, "CLOCK", 0.65)
        ):
            out.scene = "READY"
            out.confidence.score("ready_ncc", model.score(im, "READY"))
            return
        for key, scene, threshold in (
            ("PAY", "REWARD_CONFIRM", 0.90),
            ("SETTLED", "SETTLED", 0.90),
            ("LILY", "TRAINING_TARGET", 0.91),
            ("TEAM", "TEAM", 0.90),
            ("PAGE", "DAILY", 0.87),
            ("DOMAIN", "DOMAIN", 0.90),
        ):
            if model.match(im, key, threshold) or (
                key == "PAY" and matches("wuthering", "offer", im)
            ):
                out.scene = scene
                break
        if out.scene == "UNKNOWN" and depth >= 2:
            is_entry = model.match(im, "ENTRY", 0.83)
            if depth == 3 and reader.line_ocr:
                lines = menu(reader)
                prompt_text = lines.line("entry", (873, 982, 1050, 1040))
                if prompt_text == "点击连接" and (
                    is_entry
                    or lines.line("entry.settings", (1753, 666, 1870, 775), ("light", 131))
                    == "设置"
                ):
                    is_entry = True
                    out.facts["login_prompt"] = prompt_text
            if is_entry:
                out.scene = "ENTRY"
                out.confidence.score("login_ncc", model.score(im, "ENTRY"))
                out.elements.append({"id": "enter", "box_client": [956, 1008, 964, 1016]})
                return
        label = None
        if out.scene in ("UNKNOWN", "DAILY") and depth >= 2:
            try:
                label = reader.once("menu_label", self.steps.identify, im)
            except ValueError:
                out.issues.append("conflicting_page_templates")
                return
            if not label and out.scene == "UNKNOWN":
                label = await login_card(reader, self.steps.pages)
            if label:
                scene, facts, _ = self.steps.pages[label]
                if out.scene == "DAILY" and scene != "daily":
                    out.scene = "UNKNOWN"
                    out.issues.append("conflicting_page_templates")
                    return
                # Navigation templates call the same events screen "menu" before
                # and "signin" after scrolling. A badge is not a page transition.
                if label in ("monthly_card", "monthly_received"):
                    out.scene = label.upper()
                    if reader.line_ocr and (
                        not names or "monthly_prompt" in names or "elements" in names
                    ):
                        message = reader.once("monthly_line", prompt, reader, label)
                        if message is not None:
                            out.facts["monthly_prompt"] = message or None
                            if not message:
                                out.issues.append("monthly_prompt_unverified")
                                return
                    y = 958 if label == "monthly_card" else 956
                    out.elements.append({"id": label, "box_client": [956, y - 4, 964, y + 4]})
                elif label == "leave_free":
                    out.scene = "LEAVE_FREE"
                elif label in ("wu_events", "wu_checked"):
                    out.scene = "EVENTS"
                    out.facts["checked_campaign_badges"] = label == "wu_checked"
                    facts = {k: v for k, v in facts.items() if k != "signin"}
                else:
                    out.scene = scene.upper()
                reader.note("page", template=label)
                # Numeric OCR must not be seeded from the replay label.
                out.facts.update(
                    {
                        k: v
                        for k, v in facts.items()
                        if k not in ("activity", "waveplate_task_remaining")
                    }
                )
        if depth == 3 and reader.line_ocr and out.scene in ("UNKNOWN", "MENU", "PASS"):
            inspect_panel(reader)
            if "unverified_modal" in out.issues:
                return
        if out.scene == "UNKNOWN":
            for key in ("GUIDE", "WORLD"):
                if model.match(im, key, 0.85):
                    out.scene = key
                    break
        if depth == 1:
            return
        if out.scene in ("GUIDE", "TRAINING_TARGET") and model.score(im, "GUIDE") >= 0.85:
            out.elements.append({"id": "daily_tab", "box_client": [68, 188, 76, 196]})
        if out.scene == "UNKNOWN" and pending_guide(im, model, out.confidence):
            out.issues.append("guide_body_pending")
            return
        if (
            out.scene == "UNKNOWN"
            and depth == 3
            and slot in (1, 2, 3)
            and model.match(im, "CLOCK", 0.90)
            and model.match(im, "HUD", 0.90)
            and not model.match(im, "CLEAR", 0.77)
        ):
            # Objective text fades in later than the clock. The IA may suspend
            # the start interaction here, but this is not a confirmed FIGHT.
            out.confidence.candidates["transition_hint"] = "combat_clock"
            out.confidence.score("clock_ncc", model.score(im, "CLOCK"))
            out.confidence.score("hud_ncc", model.score(im, "HUD"))
        if (
            out.scene in ("DOMAIN", "TRAINING_TARGET")
            and reader.line_ocr
            and (not names or "waveplate" in names)
        ):
            value = read_currency(reader)
            if value:
                out.facts["waveplate"] = value
        if out.scene == "REWARD_CONFIRM":
            await self.payment(reader, depth, names)
        elif out.scene == "DAILY":
            if not label and pending_daily(im, out.confidence):
                out.issues.append("daily_body_pending")
                return
            if training_tab_visible(model, im, out.confidence):
                out.elements.append({"id": "training_tab", "box_client": [70, 324, 78, 332]})
            details = (
                depth == 3
                and reader.line_ocr
                and (
                    not names
                    or names
                    & {
                        "activity",
                        "task_ready",
                        "claimable",
                        "claimed_tiers",
                        "due",
                        "daily_task",
                        "ready_task",
                        "complete",
                        "waveplate_task_remaining",
                    }
                )
            )
            if not names or "activity" in names or details:
                try:
                    value = (await self.daily._numbers(im))["activity"]
                    if value is None and single_zero(im):
                        value = 0
                        reader.note("activity", method="single_hollow_digit")
                except _ConflictingReadings:
                    value = None
                value = checked_activity(value, out.facts.get("complete"))
                if value is None:
                    out.issues.append("activity_unreadable")
                out.facts["activity"] = value
                if details and menu(reader).model and value is not None:
                    extra = daily_details(im, self.steps.pages, value, menu(reader))
                    if any(out.facts[k] != v for k, v in extra.items() if k in out.facts):
                        out.issues.append("conflicting_daily_observations")
                        out.confidence.suspect("conflicting_daily_observations")
                        out.facts.clear()
                        return
                    out.facts.update(extra)
            if depth == 3:
                if label == "kill_gap" and (not names or "defeated" in names):
                    out.facts["defeated"] = await number(
                        reader, "defeated", (220, 242, 267, 265), r"([0-9]|1[0-5])/15"
                    )
                rows = {
                    "login_ready": 3,
                    "tier20_ready": 2,
                    **self.steps.waveplate_rows,
                }
                if names and "waveplate_task_remaining" not in names:
                    return
                if "waveplate_task_remaining" in out.facts:
                    return
                counter = label
                if counter is None:
                    try:
                        counter = waveplate_title(im, self.steps.pages)
                    except ValueError:
                        out.issues.append("conflicting_waveplate_titles")
                        out.confidence.suspect("conflicting_waveplate_titles")
                        return
                    if counter:
                        reader.note("waveplate_title", template=counter)
                if counter == "kill_gap":
                    # The completed row is dimmed. Check two adjacent crop margins.
                    readings = [
                        await reader.text(
                            f"done.{y}",
                            (440, 2 * y, 576, 814),
                            scale=3,
                            invert=True,
                            language="en-US",
                        )
                        for y in (385, 386)
                    ]
                    if readings == ["180/180", "180/180"]:
                        out.facts["waveplate_task_remaining"] = 0
                    else:
                        out.issues.append("waveplate_progress_unreadable")
                if counter in rows:
                    y = 203 + 70 * (rows[counter] - 2)
                    used = await number(
                        reader,
                        "waveplate_progress",
                        (219, y, 289, y + 24),
                        r"([0-9]{1,3})/180",
                    )
                    if used is not None and used > 180:
                        out.issues.append("invalid_waveplate_progress")
                    out.facts["waveplate_task_remaining"] = (
                        180 - used if used is not None and used <= 180 else None
                    )
        elif (
            out.scene == "TRAINING_TARGET"
            and depth == 3
            and (not names or names & {"target", "target_name"})
        ):
            target = model.target(im)
            if target:
                out.facts["target_name"] = target["name"]
                out.confidence.fields["target_name"] = "high"
                if not names or "target" in names:
                    await read_inventory(reader, self.model, target)
                    if target["green_blue_purple"] is None or target["gold"] is None:
                        out.issues.append("material_count_unverified")
            out.facts["target"] = target
        elif out.scene == "TEAM":
            out.facts["party"] = model.party(im)
