"""Opt-in Silver Palace daily run. Practice remains a separate no-claim mode."""

from .daily import Budget
from .practice import Move, Practice, label

EXTRA_POINTS = {
    "card": (960, 848),
    "task": (1544, 359),
    "receipt": (1117, 949),
    "double": (1033, 589),
    "claim": (1160, 763),
    "again": (1190, 995),
    "leave": (715, 995),
    "menu_pass": (1463, 473),
    "chronicle": (880, 68),
    "levels": (785, 79),
    "claim_pass": (1415, 996),
    "city": (404, 573),
    "estate": (548, 438),
    "income": (337, 125),
    "events": (397, 464),
    "mail": (1415, 326),
    "mail_left": (290, 988),
    "mail_right": (1540, 988),
    **{f"tier{n}": (328, round(688 - 86.5 * i)) for i, n in enumerate(range(20, 101, 20))},
}
EXTRA_KEYS = {"back": "escape", "pickup": "field_interact"}
TIERS = [20, 40, 60, 80, 100]


def enrich(im, scene, data, phase):
    """Use the original VP for combat and identification, L3 for menu affordances."""
    f = dict(data)
    if phase == "login" and scene == "UNKNOWN":
        percent = label(im, (1823, 967, 1884, 1004)).replace("％", "%").rstrip(")")
        if percent.endswith("%") and percent[:-1].isdecimal() and 0 < int(percent[:-1]) <= 100:
            f["loading_percent"] = int(percent[:-1])
    if scene == "DAILY":
        f["claim_first"] = label(im, (1495, 325, 1648, 394)) == "领取"
    if scene in ("PAY", "SETTLEMENT", "PASS", "PASS_REWARDS", "PROPERTY"):
        if scene == "PAY":
            f["confirm"] = label(im, (1041, 737, 1290, 799)) == "领取奖励"
        elif scene == "SETTLEMENT":
            f["exit"] = label(im, (524, 961, 861, 1020)) == "退出历练"
            f["repeat"] = label(im, (1025, 958, 1320, 1022)) == "再来一次"
        elif scene == "PROPERTY":
            f["cta"] = label(im, (149, 85, 444, 150))
        else:
            f["cta"] = label(im, (1310, 964, 1550, 1037))
    if phase in (
        "menu",
        "city",
        "income",
        "mail",
        "events",
        "pass",
        "return",
        "schedule",
        "balance",
        "post",
        "pass_tasks",
        "pass_levels",
    ):
        daily = label(im, (511, 463, 611, 498))
        fallback = scene in ("UNKNOWN", "MENU") and daily in ("", "待办事项")
        if daily == "待办事项" or fallback:
            season = label(im, (1404, 460, 1525, 501))
            if daily == "待办事项" and season == "侦探行令":
                # Both strings can briefly survive the closing animation.
                from visual_processing.navigation_badges import compare

                panel = compare("silverpalace", "MENU", im)
                if panel and not panel.visible and panel.filtered < 0.65:
                    return "UNKNOWN", {}
                return "MENU", {}
            # Missing text is recoverable. A contradictory title is not.
            if fallback and (daily, season) in (("", "侦探行令"), ("待办事项", "")):
                from visual_processing.navigation_badges import support

                if support("silverpalace", "MENU", im):
                    return "MENU", {}
        top = label(im, (69, 38, 222, 92))
        if top == "城中动向" and label(im, (449, 571, 576, 608)) == "地产":
            return "CITY", {}
        if top == "城中大事":
            names = [label(im, (80, y - 26, 403, y + 26)) for y in range(213, 880, 70)]
            return "EVENTS", {"headers": [n for n in names if n]}
        if top in {"邮件", "邮箱", "信箱", "信件"}:
            buttons = {
                k: label(im, (x - 139, y - 35, x + 139, y + 35))
                for k, (x, y) in EXTRA_POINTS.items()
                if k in {"mail_left", "mail_right"}
            }
            return "MAIL", {
                "title": top,
                "collect": [
                    k for k, v in buttons.items() if v in {"一键领取", "全部领取", "领取全部"}
                ],
            }
    return scene, f


class Circuit(Practice):
    """Serial controller. Only a verified fight can authorize a spend, including a matching unpaid win."""

    def __init__(self, routine, ceiling):
        super().__init__(routine)
        if type(ceiling) is not int or not 0 <= ceiling <= 180:
            raise ValueError("At most the demonstrated three double claims")
        self.budget = Budget(ceiling=ceiling)
        self.routine = routine
        self.flags = set()
        self.gap = None
        self.pairs = []
        self.prior_pairs = []
        self.planned = 0
        self.finish_single = False
        self.charge_cost = 60
        self.progress = 0
        self.unpaid_win = None
        self.audit_expected = None
        self.auditing = False
        self.carry = False
        self.attempts = 0
        self.payment_seen = False
        self.reserved = None
        self.check = None
        self.armed = False
        self.tasks_wait = None
        self.tier_wait = None
        self.balance_checked = None
        self.expected = None
        self.saw_double = False
        self.obs_key = None
        self.until = 0

    def step(self, t, phase, action=None, wait=1.05, limit=3):
        self.change(t, phase)
        self.obs_key = None
        self.until = t + wait
        if action:
            self.counts[action] = self.counts.get(action, 0) + 1
            if self.counts[action] > limit:
                return self.stop("limit_" + action)
            return Move(action, phase)

    def restore(self, t, op):
        """A validated local branch re-enters observation. It never emits input."""
        if self.reserved is not None or self.auditing:
            return False
        if op == "reacquire":
            if self.payment_seen:
                return False
            self.beacon.cancel()
            self.armed = True
            self.verified_prompt = 0
            self.last_marker = None
            self.slow_turns = self.blind_steps = 0
            self.step(t, "seek", wait=0.3)
        elif op == "resume_schedule":
            self.step(t, "schedule")
        elif op == "reopen_pass":
            self.step(t, "pass")
        elif op == "resume_menu":
            self.step(t, "return")
        else:
            return False
        return True

    def aux(self, t):
        # Nonessential claims cannot hold up the five footprint tiers.
        if self.tiers == TIERS:
            if "pass_rechecked" not in self.flags:
                return self.step(t, "pass", "menu_pass")
            if "events_seen" not in self.flags:
                return self.step(t, "events", "events")
            if "mail_seen" not in self.flags:
                return self.step(t, "mail", "mail")
            return self.stop("verified")
        if "income_checked" not in self.flags:
            return self.step(t, "city", "city")
        return self.step(t, "schedule", "back", limit=20)

    def decide(self, t, s, f):
        now = self.phase
        if self.reason:
            return Move("stop", self.reason)
        if self.since is None:
            self.since = t
        age = t - self.since
        if (
            now == "login"
            and self.counts.get("login")
            and f.get("loading_percent", 0) > self.progress
        ):
            self.progress = f["loading_percent"]
            self.since = t
        if now == "login" and s in ("MONTHLY", "MONTHLY_REWARD"):
            if self.obs_key != s:
                self.obs_key = s
                return
            if t < self.until:
                return
            return self.step(t, "login", "card", 1.5, 4)
        if now in ("login", "list", "map", "arrival", "loading", "battle", "seek"):
            if now == "list" and s == "TRIALS" and f.get("gear") and f.get("vitality"):
                target = f.get("target_label")
                balance = f["vitality"]["value"]
                if not target or not self.gap or (self.target and self.target != target):
                    return self.stop("missing_or_changed_target")
                reading = (target, balance)
                if reading != self.check:
                    self.check = reading
                    return
                if self.audit_expected:
                    activity, remaining = self.audit_expected
                    if 150 - self.gap != activity or not remaining <= balance <= remaining + 2:
                        return self.stop("audit_changed")
                self.target = target
                self.planned = self.budget.rounds(self.gap, 30, balance)
                # When the last 30 covers the threshold but another double is
                # unaffordable, authorize only the default single reward. It must be
                # reconciled against the balance after leaving, never by a missing badge.
                remainder = self.gap - 60 * self.planned
                self.finish_single = (
                    0 < remainder <= 30
                    and min(balance, self.budget.ceiling) >= 60 * self.planned + 30
                )
                if self.finish_single:
                    self.planned += 1
                if not self.planned:
                    return self.stop("insufficient_vitality")
                self.expected = balance
            if now == "arrival" and s == "STAGE" and f.get("base_cost") == 30:
                self.armed = True
                self.carry = False
                self.unpaid_win = None
            if now in ("seek", "battle") and s == "PICKUP" and t < self.until:
                self.verified_prompt = self.stable = 0
                self.beacon.rear = None
                return
            if now == "arrival" and s in {"PICKUP", "SEEK"} and self.unpaid_win is not None:
                prior_target, prior_balance = self.unpaid_win
                if (
                    self.target == prior_target
                    and self.expected is not None
                    and prior_balance <= self.expected <= prior_balance + 6
                    and self.counts.get("travel") == 1
                    and not self.battled
                ):
                    self.armed = self.carry = True
            action = super().decide(t, s, f)
            if self.phase == "daily":
                self.change(t, "schedule")
            if action and action.name == "stop" and action.reason == "reward_prompt_no_interaction":
                if not (
                    self.armed
                    and (self.battled or self.carry)
                    and self.verified_prompt >= 2
                    and len(self.pairs) < self.planned
                    and self.reserved is None
                ):
                    return action
                self.reason = ""
                self.armed = False
                self.attempts += 1
                return self.step(t, "pay", "pickup", 1, 9)
            return action
        if now == "pay":
            self.payment_seen |= s in ("PAY", "SETTLEMENT")
            if self.payment_seen or self.reserved is not None:
                self.beacon.cancel()
            if (
                not self.payment_seen
                and self.reserved is None
                and 0 < self.attempts < 3
                and age >= 2
                and (s == "SEEK" and "marker_x" in f or s == "PICKUP" and f.get("f_visible"))
            ):
                # Only the F interaction can be retried, never the payment button.
                self.armed = True
                self.last_marker = None
                self.verified_prompt = self.blind_steps = 0
                return self.step(t, "seek", wait=0.2)
        if t < self.until:
            return
        if age > (50 if now in ("post", "balance", "return") else 19):
            return self.stop("timeout_" + now + "_" + s)
        # Decorative badge flashes on settlement. Verify both controls separately.
        if now == "result" and s == "SETTLEMENT" and self.reserved is not None:
            self.saw_double |= bool(f.get("double"))
            key = (
                s,
                f.get("again"),
                f.get("exit"),
                f.get("repeat") if len(self.pairs) + 1 < self.planned else None,
            )
        else:
            key = (s, str(f))
        if self.obs_key != key:
            self.obs_key = key
            return
        if now == "pay" and s == "PAY":
            value = (f.get("vitality") or {}).get("value")
            self.charge_cost = (
                30 if self.finish_single and len(self.pairs) + 1 == self.planned else 60
            )
            if (
                self.reserved
                or not 0 <= len(self.pairs) < self.planned <= 3
                or not f.get("confirm")
                or f.get("costs") != [30, 60]
                or value is None
                or not self.expected <= value <= self.expected + 2
                or value < self.charge_cost
                or 60 * len(self.pairs) + self.charge_cost > self.budget.ceiling
            ):
                return
            if f.get("multiplier") == 1 and self.charge_cost == 60:
                return self.step(t, "pay", "double", 0.8, 3)
            if f.get("multiplier") == self.charge_cost // 30:
                self.reserved = value
                self.saw_double = False
                return self.step(t, "result", "claim", 1, 3)
        if now == "result" and self.reserved is not None and s == "SETTLEMENT":
            self.saw_double |= bool(f.get("double"))
            if not (
                (self.saw_double if self.charge_cost == 60 else not self.saw_double)
                and f.get("exit")
                and f.get("again")
                and (f.get("repeat") or len(self.pairs) + 1 == self.planned)
            ):
                return
            self.expected = self.reserved - self.charge_cost
            if self.charge_cost == 30:
                self.entered = False
                return self.step(t, "post", "leave", 2, 1)
            self.pairs.append((self.reserved, self.expected))
            self.reserved = None
            if len(self.pairs) < self.planned:
                from .combat import Reflex

                self.battled = False
                self.carry = self.payment_seen = False
                self.attempts = 0
                self.armed = True
                self.verified_prompt = 0
                self.combo = Reflex(**self.routine)
                self.seek_actions = self.blind_steps = self.slow_turns = 0
                self.last_marker = None
                self.close_until = 0
                self.counts = {
                    k: v
                    for k, v in self.counts.items()
                    if k in ("task", "claim", "pickup", "again", "guide", "back")
                }
                return self.step(t, "loading", "again", 1, 2)
            self.entered = False
            return self.step(t, "post", "leave", 2, 1)
        if now in ("post", "balance", "schedule") and s in ("WORLD", "SEEK", "PICKUP"):
            return self.step(
                t,
                "balance" if self.pairs and not self.auditing else "schedule",
                "guide",
                2,
                7,
            )
        if now in ("schedule", "post", "balance") and s == "TRIALS":
            if not self.auditing and (self.pairs or self.reserved is not None):
                value = (f.get("vitality") or {}).get("value")
                if value is not None:
                    self.balance_checked = value
                    if self.expected <= value <= self.expected + 2:
                        self.flags.add("balance_verified")
                        if self.charge_cost == 30 and self.reserved is not None:
                            self.pairs.append((self.reserved, self.expected))
                            self.reserved = None
                    else:
                        self.flags.add("check_balance")
                elif age < 5:
                    return
            return self.step(t, "schedule", "tasks", 1, 6)
        if now == "schedule" and s == "DAILY":
            if self.auditing or (self.reserved is not None and self.balance_checked is None):
                return self.step(t, "schedule", "trials", 1, 3)
            return self.schedule(t, f)
        if now == "schedule" and s == "RECEIPT" and (self.tier_wait or self.tasks_wait):
            return self.step(t, "schedule", "receipt", 1, 9)
        if now == "events" and s == "EVENTS":
            self.flags.add("events_seen")
            if any("签到" in n for n in f.get("headers", [])):
                self.flags.add("check_signin")
            return self.step(t, "return", "back", limit=20)
        if now == "mail" and s == "MAIL":
            if f.get("collect") and len(f["collect"]) == 1 and "mail_sent" not in self.flags:
                self.flags.add("mail_sent")
                return self.step(t, "mail", f["collect"][0], 1.4, 1)
            self.flags.add("mail_seen")
            return self.stop("verified")
        if now == "mail" and s == "RECEIPT" and "mail_sent" in self.flags:
            self.flags.add("mail_receipt")
            return self.step(t, "mail", "receipt", limit=9)
        if now in ("return", "menu", "pass", "schedule", "income", "city") and s == "MENU":
            return self.aux(t)
        if now in ("return", "menu", "pass") and s == "WORLD":
            if self.tiers != TIERS and "income_checked" in self.flags:
                return self.step(t, "schedule", "guide", 1.6, 7)
            return self.step(t, "menu", "back", 1.3, 20)
        if now in ("city", "income", "return") and s == "CITY":
            if "income_checked" in self.flags:
                return self.step(t, "return", "back", limit=20)
            return self.step(t, "income", "estate", 2)
        if now == "income" and s == "PROPERTY":
            if f.get("available") and f.get("cta") == "当前可领取":
                if "income_sent" not in self.flags:
                    self.flags.add("income_sent")
                    return self.step(t, "income", "income", 1.5, 1)
                return
            if not f.get("available") and age > 2:
                self.flags.add("income_checked")
                if "income_sent" in self.flags:
                    self.flags.add("income_cleared")
                return self.step(t, "return", "back", limit=20)
        if now == "income" and s == "RECEIPT" and "income_sent" in self.flags:
            return self.step(t, "income", "receipt", limit=9)
        if now in ("pass", "pass_tasks", "pass_levels"):
            return self.pass_step(t, s, f, age)

    def schedule(self, t, f):
        tasks = f.get("tasks", [])
        points = (f.get("steps") or {}).get("value")
        ticks = f.get("checked", [])
        if points is None or self.footprints is not None and points < self.footprints:
            return
        if self.tiers and not set(self.tiers) <= set(ticks):
            return
        if self.tasks_wait is not None and points <= self.tasks_wait:
            return
        if self.tier_wait and self.tier_wait not in ticks:
            return
        self.tasks_wait = self.tier_wait = None
        self.footprints, self.tiers = points, ticks
        if points >= 100 and ticks == TIERS:
            self.flags.add("verified")
            return self.step(t, "return", "back", limit=20)
        for row in tasks:
            p = row.get("progress")
            if "消耗" in row["name"] and "精力" in row["name"] and p and p.get("limit") == 150:
                self.gap = p["limit"] - p["value"]
        if points < 100 and tasks and tasks[0]["claim"] and f.get("claim_first"):
            self.tasks_wait = points
            return self.step(t, "schedule", "task", 1.7, 6)
        missing = [n for n in TIERS if n <= points and n not in ticks]
        if missing:
            self.tier_wait = max(missing)
            return self.step(t, "schedule", "tier" + str(self.tier_wait), 1.4)
        if points >= 100:
            return
        if "income_checked" not in self.flags:
            return self.step(t, "return", "back", limit=20)
        if self.gap and not self.pairs and self.reserved is None:
            return self.step(t, "list", "trials", 1, 2)
        if self.pairs:
            return self.stop("daily_gap")

    def pass_step(self, t, s, f, age):
        if s == "PASS_REWARDS":
            if "tasks_checked" not in self.flags:
                return self.step(t, "pass_tasks", "chronicle")
            if f.get("cta") == "一键收取" and "level_sent" not in self.flags:
                self.flags.add("level_sent")
                return self.step(t, "pass_levels", "claim_pass", 1.4)
            if age > 2 and f.get("cta") != "一键收取":
                self.flags.add("pass_rechecked")
                return self.step(t, "return", "back", limit=20)
        if s == "PASS":
            if f.get("cta") == "一键收取" and "xp_sent" not in self.flags:
                self.flags.add("xp_sent")
                return self.step(t, "pass_tasks", "claim_pass", 2)
            if age > 1.6 and f.get("cta") != "一键收取":
                self.flags.add("tasks_checked")
                if f.get("daily_ticks") == 4:
                    self.flags.add("pass_daily_verified")
                return self.step(t, "pass_levels", "levels")
        if s == "RECEIPT" and ("xp_sent" in self.flags or "level_sent" in self.flags):
            self.flags.add("pass_receipt")
            return self.step(t, self.phase, "receipt", limit=9)
