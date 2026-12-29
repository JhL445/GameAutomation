"""Read-only exception handoff after a missing SP settlement. No game input."""

import json
import time
from datetime import datetime

from ext_intf.launch import LaunchError

from .daily import Budget
from .delegation import SETTLE, consult


def progress(facts):
    for r in facts.get("tasks", ()):
        p = r.get("progress") or {}
        if "消耗" in r.get("name", "") and "精力" in r["name"] and p.get("limit") == 150:
            v = p.get("value")
            if type(v) is int and 0 <= v <= 150:
                return v


def single_receipt(rows):
    """Recover a final single from a real settlement and a second independent daily counter.
    This never asserts a post-payment balance that wasn't actually observed.
    """
    if not rows or rows[-1].get("event") != "finish" or rows[-1].get("before_confirm") != 30:
        return None
    claims = [e for e in rows if e["event"] == "decision" and e.get("action") == "claim"]
    if len(claims) != 1:
        return None
    cid = claims[0]["frame_id"]
    scenes = [e for e in rows if e["event"] == "scene"]
    before = [
        e
        for e in scenes
        if e["frame_id"] < cid and e["scene"] == "DAILY" and progress(e["facts"]) == 120
    ]
    receipt = [
        e
        for e in scenes
        if e["frame_id"] > cid
        and e["scene"] == "SETTLEMENT"
        and e["facts"].get("exit")
        and e["facts"].get("double") is False
        and e["facts"].get("again")
    ]
    if len(receipt) < 2 or len(before) < 2:
        return None
    after = [
        e
        for e in scenes
        if e["frame_id"] > receipt[-1]["frame_id"]
        and e["scene"] == "DAILY"
        and progress(e["facts"]) == 150
    ]
    pay = next((e["facts"] for e in scenes if e["frame_id"] == cid and e["scene"] == "PAY"), {})
    if (
        len(after) < 2
        or pay.get("multiplier") != 1
        or (pay.get("vitality") or {}).get("value") != 30
        or not pay.get("confirm")
        or pay.get("costs") != [30, 60]
        or not any(
            e["event"] == "outcome" and e.get("action") == "claim" and e.get("outcome") == "sent"
            for e in rows
        )
    ):
        return None
    ids = [e["frame_id"] for e in [*before[-2:], claims[0], *receipt[:2], *after[:2]]]
    if ids == sorted(set(ids)):
        return {
            "basis": "single_settlement_and_progress",
            "cost": 30,
            "frames": ids,
            "balance_observed": False,
        }


def load_pending(folder, now):
    resolved = set()
    problems = []
    for path in sorted(folder.glob("*/events.jsonl"), reverse=True):
        rows = [json.loads(line) for line in path.read_text(encoding="utf8").splitlines()]
        if not rows:
            continue
        resolved.update(
            e["source_run"]
            for e in rows
            if e.get("event") == "reconciled" and e.get("source_run") != path.parent.name
        )
        if path.parent.name in resolved:
            continue
        end = rows[-1]
        if single_receipt(rows):
            continue
        if end.get("event") == "finish" and end.get("before_confirm") is None:
            continue
        claims = [e for e in rows if e.get("event") == "decision" and e.get("action") == "claim"]
        if not claims:
            continue
        start = datetime.strptime(path.parent.name, "%Y%m%d-%H%M%S-%f")
        if (
            start.date() != now.date()
            or not 0 <= (now - start).total_seconds() <= 3600
            or problems
            or end.get("event") != "finish"
            or end.get("stage") != "wolf"
            or end.get("before_confirm") is None
        ):
            raise LaunchError("PENDING", "未决支付不在本次可复核的范围")
        scenes = [e for e in rows if e.get("event") == "scene"]
        pay = next(
            (
                e["facts"]
                for e in reversed(scenes)
                if e["frame_id"] == claims[-1]["frame_id"] and e["scene"] == "PAY"
            ),
            {},
        )
        initial = next(
            (
                progress(e["facts"])
                for e in reversed(scenes)
                if e["scene"] == "DAILY"
                and progress(e["facts"]) is not None
                and e["at_ns"] < claims[0]["at_ns"]
            ),
            None,
        )
        target = next(
            (
                e["facts"].get("target_label")
                for e in scenes
                if e["facts"].get("first") == "狼王的狩猎"
            ),
            None,
        )
        if (
            not target
            or initial is None
            or pay.get("multiplier") not in (1, 2)
            or pay.get("costs") != [30, 60]
            or not pay.get("confirm")
            or pay["vitality"]["value"] != end["before_confirm"]
            or len(claims) != len(end["reward_balances"]) + 1
        ):
            raise LaunchError("PENDING", "原扣费证据缺失")
        problems.append(
            {
                "source_run": path.parent.name,
                "target": target,
                "before": end["before_confirm"],
                "cost": pay["multiplier"] * 30,
                "spent": min(150, initial + sum(a - b for a, b in end["reward_balances"])),
            }
        )
    return problems[0] if problems else None


def verdict(problem, balance, activity):
    candidates = []
    for name, cost in (("resume_unpaid", 0), ("replan", problem["cost"])):
        low = problem["before"] - cost
        if low <= balance <= low + 12 and activity == min(problem["spent"] + cost, 150):
            candidates.append(name)
    return candidates[0] if len(candidates) == 1 else None


class Audit:
    def __init__(self, problem):
        self.problem = problem
        self.reading = None
        self.trial = None
        self.stable = None
        self.returned = 0

    def check(self, runner, frame, s, f):
        la = runner.la
        # A reward can post even when the F prompt comes back in place of
        # the expected result screen. Observe it twice, then read both ledgers.
        if (
            la.phase == "result"
            and not self.problem
            and la.reserved is not None
            and la.gap
            and runner.advisor
            and frame.captured_ns / 1e9 - la.since >= 4
        ):
            self.returned = self.returned + 1 if s == "PICKUP" and f.get("f_visible") else 0
            if self.returned >= 2:
                self.problem = {
                    "source_run": runner.trace.directory.name,
                    "before": la.reserved,
                    "cost": la.charge_cost,
                    "target": la.target,
                    "spent": 150 - la.gap + sum(a - b for a, b in la.pairs),
                }
                self.reading = self.trial = self.stable = None
                self.returned = 0
                runner.retain()
                runner.trace.append("audit_started", frame_id=frame.frame_id, phase=la.phase)
                la.auditing = True
                la.entered = False
                la.step(frame.captured_ns / 1e9, "schedule", wait=0.3)
                return True
        if not self.problem or la.phase != "schedule":
            return False
        if s == "TRIALS":
            value = (f.get("vitality") or {}).get("value")
            if value is not None:
                if self.reading == value:
                    self.trial = frame
                else:
                    self.trial = None
                self.reading = value
            return False
        if s != "DAILY":
            return False
        activity = progress(f)
        if self.trial is None:
            return False
        if activity is None:
            if time.perf_counter() - la.since < 6:
                return True
            raise LaunchError("PENDING", "缺少精力与消耗交叉证据")
        if activity != self.stable:
            self.stable = activity
            return True
        p = self.problem
        check = verdict(p, self.reading, activity)
        if not check or not runner.advisor:
            raise LaunchError("PENDING", "核对异常，需要保留未决账目")
        runner.retain()
        facts = {
            "previous_balance": p["before"],
            "selected_cost": p["cost"],
            "previous_daily_spend": p["spent"],
            "new_balance": self.reading,
            "daily_spend": activity,
            "incident": "确认领取后没有结算画面。对照历史历练页余额与最新待办累计消耗，独立判断是否已扣及应走的恢复路径。自然精力会慢慢恢复。",
            "choices": "resume_unpaid 表示确认未扣，回到同关卡重新核对奖励点。replan 表示确认已扣，按新缺口重新安排。证据不一致选 hold。",
        }
        choice = consult(runner.advisor, runner.trace, frame, "settle", SETTLE, facts, self.trial)
        runner.check_stop()
        if choice != check:
            raise LaunchError("PENDING", "外部复核保留或与本地证据不一致")
        runner.trace.append(
            "reconciled",
            source_run=p["source_run"],
            choice=choice,
            activity=activity,
            balance=self.reading,
            frames=[self.trial.frame_id, frame.frame_id],
        )
        if choice == "resume_unpaid":
            la.unpaid_win = (p["target"], self.reading)
        remaining = la.budget.ceiling
        if la.reserved is not None:
            # Replan on fresh facts, still respecting the original run cap.
            if choice == "replan":
                la.pairs.append((la.reserved, la.reserved - la.charge_cost))
            remaining -= sum(a - b for a, b in la.pairs)
            la.prior_pairs.extend(la.pairs)
            la.pairs = []
            la.gap = 150 - activity
            la.reserved = la.check = la.balance_checked = None
            la.attempts = la.verified_prompt = 0
            la.battled = la.carry = la.armed = la.payment_seen = la.walked = False
            la.counts = {
                k: v for k, v in la.counts.items() if k in {"guide", "back", "task", "claim"}
            }
            from .combat import Reflex

            la.combo = Reflex(**la.routine)
        la.budget = Budget(ceiling=max(0, min(remaining, 180 - activity)))
        la.flags.update({"income_checked", "audit_" + choice})
        la.obs_key = None
        la.since = la.until = time.perf_counter()
        la.audit_expected = (activity, self.reading)
        self.problem = None
        la.auditing = False
        return True
