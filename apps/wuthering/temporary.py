"""Short-lived repair of the daily task reader or a missing free-task branch."""

import re
import time
from dataclasses import dataclass

from apps import temporary_branch
from visual_processing.games.menu_ocr import for_image
from visual_processing.games.wuthering_daily import daily_details
from visual_processing.games.wuthering_menu import daily_rows


RULES = (
    "仅限鸣潮每日页，scene=DAILY。title、ratio、button、points 是首行文本，activity 是已读活跃或 None。"
    "命中返回 'claim_activity' 让 LA 复核并领取新类型的免费任务，或 'read_daily' 仅重读每日。"
    "需要修正活跃识别时可返回 (动作名,(左,上,右,下)) 选择1920x1080活跃数字区域，"
    "范围 x=344..540、y=875..970。不得填入计数、已领结论或点击坐标。"
)


def fields(image, facts):
    lines = for_image(image)
    row = daily_rows(lines)[0]
    return dict(
        title=row["title"],
        ratio=row["ratio"],
        button=row["button"],
        points=lines.read("patch.points", (322, 237, 402, 298)),
        activity=facts.get("activity"),
    )


def read_score(lines, box):
    if not isinstance(box, tuple) or len(box) != 4 or not all(type(n) is int for n in box):
        return None
    x, y, r, b = box
    if not (
        344 <= x < r <= 540
        and 875 <= y < b <= 970
        and x <= 405
        and r >= 480
        and y <= 905
        and b >= 943
    ):
        return None
    text = lines.read("patch.score", box)
    wide = lines.read("patch.wide", (x - 4, y - 4, r + 4, b + 4))
    if text in ("0", "0.") and wide in ("0", "0."):
        return 0
    if text == wide and re.fullmatch(r"0|[1-9][0-9]?", text or ""):
        return int(text)


@dataclass(frozen=True)
class Repair:
    ref: str
    expression: str
    basis: dict
    after_ns: int

    def replay(self, image, facts, pages):
        if (
            facts.get("game") != "wuthering"
            or facts.get("scene") != "daily"
            or any(facts.get(k) for k in ("pending", "network_error", "bag_full", "complete"))
        ):
            return None
        values = fields(image, facts)
        if values != self.basis:
            return None
        action = temporary_branch.decide(self.expression, values)
        score = values["activity"]
        lines = for_image(image)
        if isinstance(action, tuple):
            action, box = action
            observed = read_score(lines, box)
            if observed is None or score not in (None, observed):
                return None
            score = observed
        if (
            action not in ("claim_activity", "read_daily")
            or type(score) is not int
            or not 0 <= score < 100
        ):
            return None
        result = daily_details(image, pages, score, lines)
        if not result:
            return None
        result.pop("daily_task", None)
        result.update(activity=score, label="wu_tasks")
        if action == "claim_activity" and not result.get("ready_task"):
            ratio = re.fullmatch(r"([1-9][0-9]{0,2})/\1", values["ratio"] or "")
            if (
                not ratio
                or not values["title"]
                or values["button"] != "领取"
                or values["points"] not in ("+10", "+20", "+30", "+40", "+60")
                or result.get("claimable")
                or facts.get("task_ready") is False
            ):
                return None
            result.update(
                task_ready=True, ready_task="temporary", ready_points=[int(values["points"][1:])]
            )
        if action == "claim_activity" and not result.get("task_ready"):
            return None
        if any(facts.get(k) is not None and facts[k] != v for k, v in result.items()):
            return None
        return {**facts, **result, "temporary_ref": self.ref}

    def pair(self, a, b, facts, pages, *, trial=False):
        from apps.field_routine import planned_action

        if not trial and a.captured_ns <= self.after_ns:
            return None
        left = self.replay(a.pixels, facts, pages)
        if not left or left != self.replay(b.pixels, facts, pages):
            return None
        if planned_action("wuthering", left, False) in (
            "claim_activity",
            "claim_tiers",
            "challenge",
        ):
            return left


def attempt(port, owner, decision, a, b, facts, trace):
    """Once per run, after normal recovery failed on a read-only navigation."""
    intent = owner.context.get("intent")
    if (
        getattr(port, "daily_repair_attempted", False)
        or owner.preserve
        or owner.context.get("pending")
        or owner.context.get("phase") != "B1.daily"
        or intent not in ("open_daily", "observe")
        or decision.get("choice") not in ("retry", "rejoin", "rescan")
        or decision.get("scene") != "DAILY"
        or facts.get("scene") != "daily"
        or facts.get("game") != "wuthering"
        or any(facts.get(k) for k in ("pending", "complete", "network_error", "bag_full"))
    ):
        return False
    port.daily_repair_attempted = True
    try:
        basis = fields(b.pixels, facts)
        if basis != fields(a.pixels, facts):
            return False
        proposal = temporary_branch.propose(
            port.advisor,
            b,
            game="wuthering",
            phase="B1.daily",
            intent=intent,
            source=["visual_processing/games/wuthering_daily.py", "apps/wuthering/temporary.py"],
            fields=basis,
            rules=RULES,
            trace=trace,
        )
        if not proposal or proposal[1] != "DAILY":
            return False
        # A replay advances on its recorded clock. Live samples queued while
        # Claude was thinking cannot count as the post-reply observation.
        after = b.captured_ns if b.origin == "REPLAY" else time.perf_counter_ns()
        repair = Repair(proposal[0], proposal[2], basis, after)
        passed = repair.pair(a, b, facts, port.steps.pages, trial=True) is not None
        trace.append(
            "temporary_validation", ref=repair.ref, passed=passed, frames=[a.frame_id, b.frame_id]
        )
        if passed:
            port.daily_repair = repair
            return True
    except InterruptedError:
        raise
    except (ValueError, SyntaxError, TypeError, KeyError, OSError, RuntimeError) as exc:
        trace.append("temporary_rejected", reason=type(exc).__name__)
    return False
