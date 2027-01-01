"""Silver Palace daily planner. Replay has no driver, channel, or action sink."""

from dataclasses import dataclass
from math import ceil

from apps.node_control import Workflow

from .combat import Reflex, seek


@dataclass(frozen=True)
class Budget:
    # Demonstrated policy: use doubles until the daily threshold is covered.
    # An explicit ceiling is required for this branch, including rounding up.
    ceiling: int = 0
    multiplier: int = 2

    def rounds(self, remaining, price, balance):
        if self.multiplier not in (1, 2) or price <= 0 or remaining <= 0:
            return 0
        cost = price * self.multiplier
        return min(ceil(remaining / cost), min(balance, self.ceiling) // cost)


class Daily:
    """Consume only VP facts and relative time. Never read GT, frame numbers or actions."""

    def __init__(self, budget, *, allow_resync=True, **routine):
        self.allow_resync = allow_resync
        self.sm = Workflow("silverpalace")
        self.sm.signal("recorded")
        self.budget = budget
        self.routine = routine
        self.last = None
        self.prev = ""
        self.flags = set()
        self.notices = set()
        self.counts = {}
        self.steps = None
        self.checks = ()
        self.progress = None
        self.farm = None
        self.pending = None
        self.fight = None
        self.fights = 0
        self.ledger = []
        self.recheck = None
        self.target = None
        self.stage = None
        self.balance = None
        self.expected = None
        self.streak = 0
        self.closed = False
        self.charge = None
        self.last_prompt = -100.0
        self.last_simple = None
        self.deferred = None
        self.pass_opened = None

    def _stable(self, key, value):
        last, n = self.counts.get(key, (None, 0))
        n = n + 1 if value == last and self.streak > 1 else 1
        self.counts[key] = (value, n)
        return n >= 2

    def _go(self, event):
        self.edges.append((self.sm.current, event, self.sm.signal(event)))

    def _flag(self, label):
        self.flags.add(label)
        return label

    def _notice(self, label):
        self.notices.add(label)
        return "review_" + label

    def observe(self, t, scene, facts):
        if self.last is not None and t <= self.last:
            raise ValueError("unordered observations")
        self.streak = self.streak + 1 if scene == self.prev and t - self.last <= 1.5 else 1
        if self.streak == 1:
            self.counts.clear()
        self.last, self.prev = t, scene
        self.edges = []
        intent = self._decide(t, scene, facts)
        # Avoid repeated proposals on a single unchanged menu. Each tick still logs evidence.
        if intent in {
            "enter",
            "open_card",
            "dismiss_card",
            "collect_task",
            "collect_tiers",
            "select_multiplier",
            "collect_income",
            "read_assist",
            "quick_travel",
            "inspect_pass_rewards",
            "approach_entrance",
            "dispatch_verified",
        }:
            key = (intent, scene, self.fights, self.steps, self.checks)
            if self.last_simple == key:
                intent = "verify_page"
            else:
                self.last_simple = key
        return {"state": self.sm.current, "intent": intent, "edges": self.edges}

    def _decide(self, t, s, f):
        state = self.sm.current
        stable = self.streak >= 2
        # Counterfactual budget runs must not take credit for the human's
        # subsequent rewards after the planner has already left the trial.
        if "trace_diverged" in self.notices:
            return "stop_scoring"
        if (
            stable
            and s in {"FIGHT", "PAY"}
            and self.ledger
            and state in {"daily", "rewards", "pass"}
        ):
            return self._notice("trace_diverged")
        if s == "TRIALS" and self.ledger and self.expected is not None:
            check = f.get("vitality")
            if check and self._stable("recheck", check):
                self.recheck = check["value"]
                if not self.expected <= self.recheck <= self.expected + 1:
                    return self._notice("final_balance")
                self._flag("balance_verified")
        if state == "end":
            return "closed"
        if state == "login":
            if s == "WORLD" and stable:
                self._go("hud")
                return "inspect_extras"
            return {
                "LOGIN": "enter",
                "MONTHLY": "open_card",
                "MONTHLY_REWARD": "dismiss_card",
            }.get(s, "wait_hud")
        if state in ("world", "extras"):
            if s == "EVENTS" and stable:
                if state == "world":
                    self._go("extras")
                return self._flag("events_seen")
            if s != "DAILY":
                return "inspect_schedule"
            # Browsing the events screen proves neither sign-in nor mail collection.
            self._flag("extras_unverified")
            self._go("open" if state == "world" else "defer")
            state = "daily"
        if state in ("combat", "seek", "settle"):
            return self._battle(t, s, f)
        if state == "entry":
            if s == "FIGHT" and self.farm and self.fights < self.farm["rounds"]:
                self._go("verified")
                self.fight = Reflex(**self.routine)
                self.fights += 1
                return self.fight.step(t, f)
            if s == "MAP":
                return "quick_travel"
            if s == "ENTRANCE":
                return "approach_entrance"
            if s == "STAGE":
                if self.farm:
                    return (
                        "wait_entry"
                        if f.get("stage") == self.stage
                        else self._notice("stage_changed")
                    )
                price = f.get("base_cost")
                label = f.get("stage")
                if not price or not label or self.progress is None or self.balance is None:
                    return self._notice("stage_evidence")
                count = self.budget.rounds(self.progress, price, self.balance)
                if not count:
                    return self._notice("budget_or_no_gap")
                self.stage = label
                self.farm = {"rounds": count, "base": price}
                self.expected = self.balance
                return "begin_trial"
            return "locate_entrance" if s == "WORLD" else "wait_entry"
        if state == "pass":
            if s == "PASS" and stable:
                if self._stable("pass_ticks", f.get("daily_ticks")) and f.get("daily_ticks") == 4:
                    return self._flag("pass_daily_checked")
                return "inspect_pass_tasks"
            if s == "PASS_REWARDS" and stable and "pass_daily_checked" in self.flags:
                self.pass_opened = t
                return self._flag("inspect_pass_rewards")
            if (
                s == "RECEIPT"
                and stable
                and self.pass_opened is not None
                and t - self.pass_opened < 3
            ):
                self._flag("pass_reward_receipt")
                self._go("checked")
                return "close_summary"
            return "await_pass"
        if s == "DAILY":
            return self._daily(f)
        if s == "RECEIPT" and state == "rewards":
            return "reread_steps"
        if s in ("PROPERTY", "TRIALS") and state == "rewards" and stable:
            self._go("defer")
            self._flag("deferred_steps")
            self.deferred = self.pending
            self.pending = None
        if s == "PROPERTY" and stable:
            if "income_cleared" in self.flags:
                return "back_to_schedule"
            if self.sm.current == "daily":
                self._go("gap")
            if self.sm.current == "plan":
                self._go("property")
            if f["available"]:
                return self._flag("collect_income")
            if "collect_income" in self.flags and self._stable("income", f["available"]):
                self._flag("income_cleared")
                self._go("checked")
                return "inspect_assist"
        if s == "ASSIST" and "income_cleared" in self.flags:
            return self._flag("read_assist")
        if s == "DISPATCHED" and stable and "read_assist" in self.flags:
            return self._flag("dispatch_verified")
        if s == "TRIALS":
            value = f.get("vitality")
            label = f.get("target_label")
            if not value or not label or not self._stable("target", (label, value)):
                return "reread_target"
            self.target, self.balance = label, value["value"]
            if self.progress and f.get("gear"):
                if self.sm.current == "daily":
                    self._go("gap")
                if self.sm.current == "plan":
                    self._go("farm")
                    return "inspect_stage"
            return "inspect_category"
        return "observe"

    def _daily(self, f):
        value = (f.get("steps") or {}).get("value")
        ticks = tuple(f.get("checked", []))
        if value is None or not self._stable("score", (value, ticks)):
            return "wait_score"
        if self.steps is not None and (value < self.steps or not set(self.checks) <= set(ticks)):
            if self.streak <= 3:
                return "wait_score"
            return self._notice("inconsistent_steps")
        self.steps, self.checks = value, ticks
        if "deferred_steps" in self.flags and self.deferred and value > self.deferred[0]:
            self._flag("deferred_steps_verified")
            self.deferred = None
        if self.sm.current == "rewards" and self.pending:
            score, prev = self.pending
            if value > score or len(ticks) > len(prev):
                self._go("receipt")
                self.pending = None
        if self.sm.current not in ("daily", "rewards"):
            return "await_daily"
        if value >= 100 and ticks == (20, 40, 60, 80, 100) and self.sm.current == "daily":
            self._go("verified")
            return self._flag("all_tiers")
        tasks = f.get("tasks", [])
        for row in tasks:
            if "消耗" in row["name"] and "精力" in row["name"] and (p := row.get("progress")):
                self.progress = p["limit"] - p["value"]
        ready = any(row["claim"] for row in tasks)
        missing = any(v <= value and v not in ticks for v in (20, 40, 60, 80, 100))
        if ready or missing:
            if self.sm.current == "daily":
                self._go("available")
                self.pending = value, ticks
            return "collect_task" if ready else "collect_tiers"
        return "look_for_income" if "income_cleared" not in self.flags else "inspect_trials"

    def _battle(self, t, s, f):
        if self.sm.current == "combat":
            if s == "FIGHT":
                return self.fight.step(t, f)
            if s not in ("SEEK", "PICKUP", "PAY", "SETTLEMENT"):
                return self.fight.step(t, {})
            self.fight.release()
            if s in ("PAY", "SETTLEMENT"):
                if not self.allow_resync:
                    return self._notice("missed_marker")
                self._go("result")
                self._notice("missed_marker")
            else:
                self._go("clear")
        if self.sm.current == "seek":
            if s == "PICKUP":
                self._flag(f"prompt_{self.fights}")
                if t - self.last_prompt < 1.5:
                    return "verify_prompt"
                self.last_prompt = t
                return seek(s, f)
            if s not in ("PAY", "SETTLEMENT"):
                return seek(s, f)
            if f"prompt_{self.fights}" not in self.flags:
                self._notice(f"prompt_not_observed_{self.fights}")
                if not self.allow_resync:
                    return "await_missing_prompt"
                self._go("reacquired")
            else:
                self._go("prompt")
        if s == "PAY":
            if self.closed:
                return "wait_receipt"
            costs = f.get("costs")
            balance = (f.get("vitality") or {}).get("value")
            price = self.farm["base"]
            if (
                costs != [price, 2 * price]
                or balance is None
                or not self.expected <= balance <= self.expected + 1
            ):
                self.counts.pop("pay", None)
                return self._notice("balance_or_price")
            mult = self.budget.multiplier
            cost = price * mult
            if cost > balance or cost + sum(x["cost"] for x in self.ledger) > self.budget.ceiling:
                return self._notice("budget")
            if f.get("multiplier") != mult:
                self.counts.pop("pay", None)
                return "select_multiplier" if f.get("multiplier") else "recheck_multiplier"
            if not self._stable("pay", (self.fights, balance, cost)):
                return "recheck_multiplier"
            self.closed = True
            self.charge = {"cost": cost, "before": balance}
            return "confirm_reward"
        if s == "SETTLEMENT" and self.streak >= 2:
            if not self.closed or not f.get("again"):
                return self._notice("unconfirmed_payment")
            # The demonstration only proves a positive double badge. Absence
            # of the badge cannot by itself certify a single claim.
            if self.budget.multiplier != 2:
                return self._notice("single_receipt_uncalibrated")
            if not f.get("double"):
                return "verify_drop"
            self.ledger.append(self.charge)
            self.expected = self.charge["before"] - self.charge["cost"]
            self.closed = False
            if len(self.ledger) < self.farm["rounds"]:
                self._go("repeat_verified")
                return "repeat"
            self._go("receipt")
            return "leave_trial"
        return "wait_receipt"
