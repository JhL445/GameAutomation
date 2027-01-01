"""Direct-entry Tacet Fields share a combat profile. Route and payment stay per visit."""

import os
from dataclasses import dataclass

from apps.combo_library import HUMAN, demonstrated, valid_client_version
from apps.field_route import traverse
from ext_intf import LaunchError
from visual_processing.games import wuthering_tacet as vp
from visual_processing.games.resource import Counter

from .agent import DAILY, TARGET, chest_move
from .controller import ChestTracker, payment_matches, repeat_candidate
from .strategy import FARM, STAGES, tacet_name

UNIT = STAGES[FARM][1]


def unfinished_practice():
    """An owned zero-cost practice may restore its unclaimed arena on next login."""
    import json
    import time
    from dataset_paths import DATASET

    try:
        path = max(
            (DATASET / "wuthering" / "practice").glob("*/review.json"),
            key=lambda item: item.stat().st_mtime,
        )
        run = json.loads(path.read_text(encoding="utf8"))
        return (
            0 <= time.time() - path.stat().st_mtime <= 86400
            and run["game"] == "wuthering"
            and run["mode"] == "practice"
            and run["budget"] == run.get("spent", 0) == 0
            and not run["pending"]
            and run["result"] == "CLEAR"
            and run["status"] == "passed"
            and run["client"] == "NOT_RUNNING"
            and tacet_name(run["stage"])
            and bool(run["clears"])
            and not run.get("left_arena")
        )
    except (OSError, ValueError, KeyError, TypeError):
        return False


def free_exit_step(model, image, index):
    from .tacet import unclaimed, leave_prompt

    if index == 0 and unclaimed(model, image):
        return "UNCLAIMED", "escape"
    if index == 1 and leave_prompt(image):
        # Screen-relative 960x540. The left button would repeat the old trial.
        return "FREE_EXIT", (630, 339)
    if index == 2 and model.match(image, "WORLD", 0.82):
        return "WORLD", None


def leave_practice(port, supervisor, check):
    previous = supervisor.context.get("intent")
    supervisor.context["intent"] = (
        "退出上次免费练习，右侧确认离开。禁止重挑、交互领奖和消耗波片。回到大世界再开始每日。"
    )
    try:
        traverse(
            port.profile,
            port.owner,
            port.model,
            (("UNCLAIMED", None), ("FREE_EXIT", None), ("WORLD", None)),
            port.path("practice-exit"),
            decide=lambda im, i: free_exit_step(port.model, im, i),
            supervisor=supervisor,
            guard=check,
        )
    finally:
        supervisor.context["intent"] = previous


def reconcile_guide(report, root, owner, day):
    """Re-read archived payment, independent result and daily pairs after a return timeout.

    No game input. A missing, ambiguous or unmatched debit remains pending.
    """
    from uuid import uuid4
    from visual_processing.demonstration import events, load_image
    from visual_processing.games.field_steps import Steps
    from visual_processing.games.wuthering import Wuthering
    from visual_processing.games.wuthering_daily import MenuEvidence
    from visual_processing.games.field_tasks import FieldTasks
    from .strategy import VERSION

    try:
        failure, event = report["failure"], report["events"][-1]
        if (
            report["day"] != day
            or report["game"] != "wuthering"
            or report["version"] != VERSION
            or report["mode"] != "production"
            or report["pending"] != "challenge"
            or report["disposition"] != "hold"
            or report["stop"] != "UNVERIFIED"
            or failure["detail"] != "GUIDE"
            or failure["last_confirmed"]["scene"] != "SETTLED"
            or tuple(report["launch_owner"]) != owner
            or not report["run_id"].isalnum()
            or len(report["run_id"]) != 32
            or event["action"] != "challenge"
            or not tacet_name(event["stage"])
            or event.get("verified")
            or event.get("settled")
            or (
                event["stage"] != FARM
                and (
                    (report.get("selection") or {}).get("stage") != event["stage"]
                    or report["selection"].get("route_status") != "direct"
                )
            )
            or event["multiplier"] not in (1, 2)
            or event["unit_cost"] != UNIT
            or event["cost"] != UNIT * event["multiplier"]
            or report["spent"] + event["cost"] > report["budget"]
        ):
            return False
        first = failure["trace"].split("/")[0]
        if (
            len(first) != 10
            or not first[:3].isdigit()
            or first[3:] != "-single"
            or failure["trace"] != first + "/one/after/01"
            or failure["last_confirmed"]["trace"] != first + "/one/claim/02"
        ):
            return False
        folder = root / "daily" / report["run_id"] / first / "one"
        model = Wuthering(root / "field-calibration", client_version=VERSION)
        multiple, balance = event["multiplier"], event["balance"]
        claim = Claim(model, balance, multiple)

        def pair(name):
            rows = list(events(folder / name))
            frames = [r for r in rows if r["event"] == "frame"][-2:]
            a, b = [r["frame"] for r in frames]
            if (
                any(
                    (f["pid"], f["hwnd"]) != owner[:2]
                    or not f["is_foreground"]
                    or f["source"] != "WGC"
                    for f in (a, b)
                )
                or a["session_id"] != b["session_id"]
                or a["frame_id"] + 1 != b["frame_id"]
                or a["captured_ns"] >= b["captured_ns"]
            ):
                raise ValueError("invalid observation pair")
            return rows, [load_image(folder / name, r) for r in frames], a, b

        rows, images, _, before = pair("claim/01")
        cmd, ack = rows[-2]["command"], rows[-1]
        if (
            ack["event"] != "receipt"
            or ack["state"] != "SENT"
            or cmd["operation"] != "click_element"
            or cmd["box_client"]
            != ([664, 674, 672, 682] if multiple == 1 else [1266, 676, 1274, 684])
            or any(ack[k] != before[k] or cmd[k] != before[k] for k in ("session_id", "frame_id"))
            or any(not claim.decide(im, 1) or claim.paid != balance for im in images)
        ):
            return False
        expected = balance - UNIT * multiple
        timestamp = ack["completed_ns"]
        for name in ("claim/02", "verify/00"):
            rows, images, a, b = pair(name)
            if (
                a["captured_ns"] <= timestamp
                or any(r["event"] == "receipt" for r in rows)
                or any(vp.result(model, im, multiple) != expected for im in images)
            ):
                return False
            timestamp = b["captured_ns"]
        rows, images, a, b = pair("after/01")
        if (
            a["captured_ns"] <= timestamp
            or any(r["event"] == "receipt" for r in rows)
            or b["session_id"] != failure["session_id"]
            or b["frame_id"] != failure["frame_id"]
        ):
            return False
        activity = FieldTasks(model).pair(*images)
        detail = MenuEvidence(Steps(root, "wuthering", model.calibration_version)).pair(
            *images, "daily", activity.get("activity")
        )
        if (
            activity.get("scene") != "daily"
            or not detail
            or detail.get("waveplate_task_remaining") != 0
            or detail.get("ready_task") != "waveplate"
            or activity.get("activity") != report["activity"]
            or report["last"]["waveplate_task_remaining"] > report["spent"] + event["cost"]
        ):
            return False
        event.update(
            payment_balance=balance,
            balance_after=expected,
            verified=True,
            settled=True,
            batch=uuid4().hex,
            echo="game_managed",
            recovery="archived_settlement_and_task",
            combo=demonstrated(HUMAN["tacet"]).id,
            progress="advanced",
        )
        report.update(
            spent=report["spent"] + event["cost"],
            last={**activity, **detail},
            pending=None,
            stop="settlement_verified",
            recovered_failure=report.pop("failure"),
        )
        return True
    except (KeyError, IndexError, TypeError, OSError, ValueError, LaunchError):
        return False


@dataclass(frozen=True)
class Ticket:
    """Kept only by the existing same-instance LivePort after a verified debit."""

    owner: tuple
    paid_from: int
    multiplier: int
    balance: int
    stage: str = FARM


def entry(model, image, step, expected, counter, battle, *, stage=None):
    from apps.field_single import tab_balance

    if step == "DAILY" and model.match(image, "PAGE"):
        return step, TARGET[1][1]
    if step == "TACET_TAB" and vp.category(model, image):
        return step, (185, 387)
    if step == "TACET" and model.match(image, "GUIDE", 0.82):
        button = vp.direct_button(image, stage or battle.stage)
        if button:
            balance = tab_balance(model, image, counter)
            if balance is not None and not payment_matches(expected, balance):
                raise LaunchError("BALANCE_CHANGED", "入场前波片与计划不符")
            if balance is not None:
                return step, tuple(n // 2 for n in button), balance, stage or battle.stage
    if step == "TEAM" and vp.formation(model, image, battle.slots):
        return step, (865, 492), battle.slots
    if step == "TACET_FIGHT" and vp.fight(model, image, battle.slots):
        return step, None, battle.slots


def result_action(model, image, multiplier, balance, *, repeat):
    """Re-read both buttons and the balance just before leaving the result."""
    if vp.result(model, image, multiplier) != balance:
        return None
    return ("RECHALLENGE", (610, 460), balance) if repeat else ("SETTLED", (350, 460), balance)


def enter(p, owner, model, folder, combo, balance, ticket, previous, options, *, stage=FARM):
    counter = Counter()
    if ticket is None:
        steps = ("DAILY", "TACET_TAB", "TACET", "TEAM", "TACET_FIGHT")
    else:
        if (
            not isinstance(ticket, Ticket)
            or ticket.owner != owner
            or ticket.stage != stage
            or type(previous) is not int
            or previous not in (1, 2)
            or ticket.multiplier != previous
            or ticket.balance != balance
            or ticket.paid_from - UNIT * previous != balance
        ):
            raise LaunchError("NO_PLAN", "无音区重挑缺少本场的已核实结算")
        steps = ("RECHALLENGE", "TACET_FIGHT")

    def decide(im, i):
        if steps[i] == "RECHALLENGE":
            return result_action(model, im, previous, balance, repeat=True)
        return entry(model, im, steps[i], balance, counter, combo.battle, stage=stage)

    traverse(p, owner, model, [(name, None) for name in steps], folder, decide=decide, **options)


class Claim:
    """Called by traverse only after a fresh CLEAR pair. No payment retry."""

    def __init__(self, model, expected, multiplier):
        self.model, self.expected, self.multiplier = model, expected, multiplier
        self.tracker, self.counter = ChestTracker(), Counter()
        self.paid = self.after = None
        self.uncover_at = None
        self.regen_limit = 1

    def quick(self, image, index):
        if (
            self.model.match(image, "CLOCK", 0.35)
            or self.model.match(image, "WORLD", 0.82)
            or vp.matches("wuthering", "reward", image, upper_key_only=True)
            or vp.matches("wuthering", "reward", image)
        ):
            return None
        marker = self.model._chest_marker(image, 0.79)
        if marker is not None:
            return chest_move(marker, index, self.tracker)

    def seek(self, image, index):
        if vp.reward(self.model, image):
            return "IN_RANGE", None
        # The objective can fade before reaching the chest. The controller has
        # already confirmed this clear. Only steer on a distinct chest icon.
        if self.model.match(image, "CLOCK", 0.35) or self.model.match(image, "WORLD", 0.82):
            return None
        if vp.stacked_reward(image):
            return "CHEST", "wu_reward_down"
        marker = self.model._chest_marker(image, 0.79)
        if marker is not None:
            return chest_move(marker, index, self.tracker)
        # Once per clear, continue an established right turn if the competing
        # interaction covers that icon. Never approach or interact on this cue.
        if (
            index
            and self.tracker.action == "field_right"
            and self.uncover_at in (None, index)
            and vp.obstructed_marker(self.model, image)
        ):
            self.uncover_at = index
            return "CHEST", "field_right"

    def decide(self, im, i):
        if i == 0 and vp.reward(self.model, im):
            return "REWARD", "field_interact"
        if i == 1:
            value = vp.offer(im, self.counter, self.multiplier)
            if value is None:
                return None
            if not payment_matches(self.expected, value) and not (
                self.regen_limit > 1
                and self.expected <= value <= min(240, self.expected + self.regen_limit)
            ):
                raise LaunchError("BALANCE_CHANGED", "无音区领取前余额发生变化")
            self.paid = value
            if self.multiplier == 2:
                return "DOUBLE", (635, 340), value
            return "SINGLE", (334, 339), value
        if i == 2 and self.paid is not None:
            value = vp.result(self.model, im, self.multiplier)
            if value is not None and self.paid - value in (
                UNIT * self.multiplier,
                UNIT * self.multiplier - 1,
            ):
                # A passive tick may only be reconciled back on the daily page.
                self.after = value
                return "SETTLED", None, value


def trial(
    p,
    owner,
    model,
    folder,
    *,
    expected_balance,
    stage=FARM,
    multiplier=1,
    guard=None,
    supervisor=None,
    progress=None,
    repeat_budget=None,
    remaining=None,
    rejoin=None,
    previous_multiplier=None,
):
    from .reflex import TACET_LIMIT, rescue
    from .tacet import DEFAULT_MODE

    combo = demonstrated(HUMAN["tacet"])
    if (
        not tacet_name(stage)
        or not combo
        or not valid_client_version(model.version)
        or p.game != "wuthering"
        or not progress
        or type(multiplier) is not int
        or multiplier not in (1, 2)
        or type(expected_balance) is not int
        or not UNIT * multiplier <= expected_balance <= 240
        or (rejoin is None) != (previous_multiplier is None)
    ):
        raise LaunchError("NO_PLAN", "未核实无音区路线、队伍或授权")
    options = dict(guard=guard, supervisor=supervisor, progress=progress)
    mode = "macro" if os.environ.get("GA_WUTHERING_TEAM_MACRO") == "1" else DEFAULT_MODE
    for attempt in range(2):
        path = folder if not attempt else folder / "restored"
        enter(
            p,
            owner,
            model,
            path / "entry",
            combo,
            expected_balance,
            rejoin,
            previous_multiplier,
            options,
            stage=stage,
        )
        try:
            if not rescue(
                p,
                owner,
                model,
                combo,
                path / "combat",
                limit=TACET_LIMIT,
                tacet_mode=mode,
                **options,
            ):
                raise LaunchError("UNVERIFIED", "无音区通关未确认")
            break
        except LaunchError as exc:
            if exc.code != "REVIVE_REQUIRED" or attempt or not supervisor:
                raise
            from .revive import restore

            restore(p, owner, model, folder / "revive", supervisor, guard, progress)
            traverse(p, owner, model, DAILY, folder / "return", **options)
            rejoin = previous_multiplier = None

    return collect_cleared(
        p,
        owner,
        model,
        folder,
        combo,
        expected_balance,
        multiplier,
        options,
        stage,
        progress,
        repeat_budget,
        remaining,
    )


def collect_cleared(
    p,
    owner,
    model,
    folder,
    combo,
    expected_balance,
    multiplier,
    options,
    stage,
    progress,
    repeat_budget=None,
    remaining=None,
    *,
    resume_ticks=None,
    prior_moves=0,
):
    claim = Claim(model, expected_balance, multiplier)
    claim.regen_limit = resume_ticks or 1
    traverse(
        p,
        owner,
        model,
        [("CHEST", None)] * 15,
        folder / "seek",
        decide=claim.seek,
        resume_stall=prior_moves,
        **options,
    )
    traverse(
        p,
        owner,
        model,
        [("CLAIM", None)] * 3,
        folder / "claim",
        decide=claim.decide,
        multiplier=multiplier,
        **options,
    )
    cost = UNIT * multiplier
    if claim.paid is None or claim.after is None:
        raise LaunchError("UNVERIFIED_SETTLEMENT", "无音区结算缺少余额")
    result = dict(
        payment_balance=claim.paid,
        cost=cost,
        multiplier=multiplier,
        rewards=True,
        combo=combo.id,
        settlement_balance=claim.after,
    )

    # Re-read only the settlement. The traversal compares the complete value
    # across two fresh frames. Never reuse the images that authorized payment.
    readings = []

    def check(im, _):
        value = vp.result(model, im, multiplier)
        readings.append(value)
        if value == claim.after:
            return "SETTLED", None, value

    traverse(
        p,
        owner,
        model,
        [("SETTLED", None)],
        folder / "verify",
        decide=check,
        settling=True,
        **options,
    )
    result["repeat_readings"] = readings[-2:]
    if (
        repeat_candidate(
            paid_from=claim.paid,
            cost=cost,
            remaining=remaining,
            budget=repeat_budget,
            readings=readings[-2:],
            unit=UNIT,
        )
        == "rechallenge"
    ):
        progress.pair("BALANCE")
        return dict(
            **result,
            at_settlement=True,
            repeat_combo=Ticket(owner, claim.paid, multiplier, claim.after, stage),
        )

    def leave(im, index):
        if not index:
            return result_action(model, im, multiplier, claim.after, repeat=False)
        if model.match(im, "WORLD", 0.82):
            return "WORLD", None

    traverse(
        p,
        owner,
        model,
        [("SETTLED", None), ("WORLD", None)],
        folder / "exit",
        decide=leave,
        settling=True,
        **options,
    )
    f = traverse(p, owner, model, DAILY, folder / "after", settling=True, **options)
    return dict(**result, daily=model.daily(f.pixels))
