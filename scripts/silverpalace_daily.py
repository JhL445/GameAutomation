"""Standalone daily run, using a fresh game instance and an explicit vitality limit."""

import argparse
import json
import time
from datetime import datetime
from pathlib import Path
from typing import ClassVar

import cv2

from apps.silverpalace.audit import Audit, load_pending
from apps.silverpalace.circuit import EXTRA_KEYS, EXTRA_POINTS, Circuit, enrich
from dataset_paths import DATASET
from ext_intf import load_profile
from ext_intf.control import InputController
from ext_intf.launch import LaunchError, Manager
from scripts.silverpalace_practice import GAME, KEYS, POINTS, Trial, run_owned
from visual_processing.demonstration import Trace


class DailyInput(InputController):
    silver_daily = True


class TestRun(Trial):
    controller_type = DailyInput
    duration = 850
    points: ClassVar = {**POINTS, **EXTRA_POINTS}
    keys: ClassVar = {**KEYS, **EXTRA_KEYS}

    def __init__(self, root, trace, limit, advisor=None):
        super().__init__(root, trace, advisor=advisor)
        self.regen_since = None
        self.repairs = {}
        self.la = Circuit(json.loads((root / "routine.json").read_text(encoding="utf8")), limit)

    def perceive(self, frame):
        scene, f, objects = super().perceive(frame)
        if self.la.phase not in ("battle", "seek", "loading", "map", "arrival", "list"):
            scene, f = enrich(frame.pixels, scene, f, self.la.phase)
        return scene, f, objects

    def repair_before(self, frame, scene, facts):
        from apps.claude_cli import full_access
        from apps.executor_repair import RecoveryLane
        from apps.repair_sites import allow_silver, silver_state

        la = self.la
        if (
            not self.advisor
            or not full_access(self.advisor.cfg)
            or la.auditing
            or la.reserved is not None
            or la.since is None
            or la.phase in ("battle", "loading", "login")
        ):
            return False
        now = frame.captured_ns / 1e9
        lane = self.repairs.get(la.phase)
        if lane and lane.trial:
            op = lane.observe(
                frame,
                silver_state(la, scene, facts),
                pending=False,
                authorize=allow_silver,
                log=self.trace.append,
            )
            if op and la.restore(now, op):
                self.retain()
                self.trace.append(
                    "repair_handoff",
                    operation=op,
                    frame_id=frame.frame_id,
                    phase=la.phase,
                )
                return True
            return lane.trial is not None
        if lane or now - la.since < (30 if la.phase == "seek" else 10) or now < la.until:
            return False
        from apps.executor_repair import SITES

        site = SITES[GAME]
        if scene not in site.pages:
            return False
        f = silver_state(la, scene, facts)
        if not any(allow_silver(scene, op, [f, f]) for op in site.operations):
            return False
        self.retain()
        lane = self.repairs[la.phase] = RecoveryLane(GAME)
        recent = [("pickup", "UNKNOWN")] if la.phase == "pay" and la.attempts else []
        lane.start(self.advisor, frame, f, pending=False, log=self.trace.append, recent=recent)
        self.check_stop()
        la.since = time.perf_counter()
        return True

    def review_before(self, frame, scene, facts):
        if self.audit.check(self, frame, scene, facts) or self.repair_before(frame, scene, facts):
            return True
        if self.la.phase == "list" and scene == "TRIALS" and self.la.gap and facts.get("gear"):
            value = (facts.get("vitality") or {}).get("value")
            required = 30 * ((self.la.gap + 29) // 30)
            if (
                value is not None
                and required <= self.la.budget.ceiling
                and 0 < required - value <= 1
            ):
                # A single natural tick can avoid a second launch. Never buy a refill.
                if self.regen_since is None:
                    self.regen_since = time.monotonic()
                    self.trace.append("await_regeneration", balance=value, needed=required)
                if time.monotonic() - self.regen_since < 380:
                    for _ in range(30):
                        self.check_stop()
                        time.sleep(0.5)
                    self.la.since = time.perf_counter()
                    return True
        return False

    def summary(self):
        return {
            "flags": sorted(self.la.flags),
            "reward_balances": self.la.prior_pairs + self.la.pairs,
            "before_confirm": self.la.reserved,
            "expected": self.la.expected,
            "verified_balance": self.la.balance_checked,
            "planned": self.la.planned,
            "carried_reward": self.la.carry,
        }


def recent_win(folder, now):
    """Only the latest stopped run, with verified combat and no payment instruction."""
    prior = max(folder.glob("*/events.jsonl"), default=None)
    if not prior:
        return
    started = datetime.strptime(prior.parent.name, "%Y%m%d-%H%M%S-%f")
    if started.date() != now.date() or not 0 <= (now - started).total_seconds() <= 1800:
        return
    events = [json.loads(l) for l in prior.read_text(encoding="utf8").splitlines()]
    if not events:
        return
    end = events[-1]
    if (
        end.get("event") != "finish"
        or end.get("stage") != "wolf"
        or not end.get("new_combat")
        or end.get("phase") not in ("seek", "pay")
        or end.get("before_confirm") is not None
        or end.get("reward_balances")
        or not end.get("expected")
        or any(
            e.get("action") == "claim" or e.get("scene") in ("PAY", "SETTLEMENT") for e in events
        )
    ):
        return
    if not all(any(e.get("scene") == s for e in events) for s in ("FIGHT", "STAGE", "PICKUP")):
        return
    for e in events:
        f = e.get("facts") or {}
        if f.get("first") == "狼王的狩猎" and f.get("target_label"):
            return f["target_label"], end["expected"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true", required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--budget", type=int, required=True, choices=[0, 60, 120, 180])
    parser.add_argument(
        "--claude",
        action="store_true",
        help="Enable the game-specific recovery and repair channel",
    )
    args = parser.parse_args()
    cv2.setNumThreads(1)
    p = load_profile(GAME)
    manager = Manager(p)
    if manager.status()["state"] != "NOT_RUNNING":
        raise LaunchError("PREEXISTING_GAME", "要从新实例开始")
    advisor = None
    if args.claude:
        from apps.claude_control import ClaudeControl

        advisor = ClaudeControl.silver_practice()
        advisor.silver_daily = True
    folder = DATASET / GAME / "daily"
    pending = load_pending(folder, datetime.now())
    if pending and not advisor:
        raise LaunchError("PENDING", "未决扣费必须由专属通道复核")
    unpaid = recent_win(folder, datetime.now())
    log = Trace(folder / datetime.now().strftime("%Y%m%d-%H%M%S-%f"), GAME, source="daily")
    trial = TestRun(args.model, log, args.budget, advisor=advisor)
    trial.la.unpaid_win = unpaid
    trial.audit = Audit(pending)
    trial.la.auditing = bool(pending)
    log.append(
        "policy",
        limit=args.budget,
        stage="wolf",
        source="demonstrated",
        previous_unpaid=bool(trial.la.unpaid_win),
    )
    result = run_owned(trial, p, manager, log)
    return 0 if result == "verified" else 1


if __name__ == "__main__":
    raise SystemExit(main())
