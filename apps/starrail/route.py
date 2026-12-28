"""Bounded Star Rail daily route. One observed scene in, at most one command out."""

from __future__ import annotations

from datetime import datetime, timezone
from copy import deepcopy
import math
import re

from ext_intf.control import Command
from apps.menu_rewards import rewards as reward_report
from . import incidents
from .supervision import reauth_dialog
from .honor import confirmed_gain
from .agent import FriendSupport, ReviewDrops, Step, Task
from .policy import ECHO, ECHO_COST, FUEL_POWER, game_day, power_step, weekly_step
from . import FEEDBACK, _with_feedback

MILESTONES = [100, 200, 300, 400, 500]


def complete(f):
    return (
        f.get("activity") == {"current": 500, "track_end": 500}
        and f.get("milestones_claimed") == MILESTONES
        and f.get("milestones_claimable") == []
    )


def plan_runs(daily, honor):
    """Estimate ordinary cavern runs. The caller maintains the whole-session limit."""
    if complete(daily):
        return 0
    need = 0
    for t in daily.get("tasks", []):
        title, progress = t.get("title") or "", t.get("progress") or {}
        match = re.fullmatch(r"累计消耗(\d+)点开拓力", title)
        if (
            match
            and int(match[1]) == progress.get("target")
            and type(progress.get("current")) is int
            and 0 <= progress["current"] <= progress["target"]
        ):
            need = max(need, progress["target"] - progress["current"])
        if "使用支援角色" in title and progress.get("current") == 0:
            need = max(need, 40)
    for name in ("spent_daily", "spent_week"):
        power = honor.get(name) or {}
        if (
            power.get("target")
            and type(power.get("current")) is int
            and 0 <= power["current"] <= power["target"]
        ):
            gap = power["target"] - power["current"]
            if name == "spent_daily" or gap <= 200:
                need = max(need, gap)
    return math.ceil(need / 40)


def completed_runs(battles):
    """Count waves, including legacy journals where every settlement was one wave."""
    return sum(b.get("runs", 1) for b in battles)


def stage_matches(strategy, obs, origin, runs):
    f = obs.facts
    return (
        obs.scene == "STAGE"
        and obs.status == "ok"
        and f.get("origin") == origin
        and bool(strategy.get("stage"))
        and f.get("stage") == strategy["stage"]
        and bool(strategy.get("difficulty"))
        and f.get("difficulty") == strategy["difficulty"]
        and type(runs) is int
        and 1 <= runs <= (1 if origin == ECHO else 6)
        and type(f.get("runs")) is int
        and f["runs"] == runs
        and type(f.get("cost")) is int
        and f["cost"] == (ECHO_COST if origin == ECHO else 40 * runs)
    )


def check_stage(strategy, obs, origin="侵蚀隧洞", *, runs=1):
    f = obs.facts
    if not stage_matches(strategy, obs, origin, runs):
        return None
    cost = f["cost"]
    power = f.get("power") or {}
    if not all(type(power.get(k)) is int and power[k] >= 0 for k in ("current", "cap", "reserve")):
        return None
    if power["current"] < cost:
        payment = f.get("payment")
        if (
            f.get("quick_refill") is not True
            or not isinstance(payment, dict)
            or payment.get("后备开拓力") != f.get("reserve_cost")
            or set(payment) - {"开拓力", "后备开拓力", "燃料"}
            or ("燃料" in payment and f.get("fuel_verified") is not True)
        ):
            return None
    else:
        if any(key in f for key in ("quick_refill", "reserve_cost", "payment")):
            return None
        payment = {"开拓力": cost}
    if power_step(cost, power, payment)["decision"] == "PAYMENT_VERIFIED":
        return payment


def verified_cost(before, after, payment, cost=40):
    """Allow natural regeneration between reading a balance and battle completion."""
    if not all(type(after.get(k)) is int and after[k] >= 0 for k in ("current", "cap", "reserve")):
        return False
    reserve = before["reserve"] - after["reserve"]
    total = before["current"] - after["current"] + reserve
    gap = payment.get("后备开拓力", 0)
    total += FUEL_POWER * payment.get("燃料", 0)
    return (
        before["cap"] == after["cap"]
        and max(gap - 1, 0) <= reserve <= gap
        and cost - 2 <= total <= cost
    )


def reconcile_name(guide, panel):
    """A single confirmed OCR alias, never fuzzy matching item names or costs."""
    if guide and panel == guide:
        return guide
    if guide == "星神★阿哈" and panel in ("星神*阿哈", "星神女阿哈"):
        return guide


# Independent per-run budgets for login and resource download confirmations.
LOGIN_RETRY_LIMIT = 3


class DailyRoute(Task):
    def __init__(
        self,
        strategy,
        *,
        max_runs=5,
        trial=False,
        refresh_only=False,
        now=None,
        feedback_dir=FEEDBACK,
        build_first=False,
        batch_cavern=True,
    ):
        super().__init__()
        if type(max_runs) is not int or not 0 <= max_runs <= 5 or trial and max_runs != 1:
            raise ValueError("每日支持 0 至 5 次挑战，专项联测限一次。")
        self.strategy = deepcopy(strategy)
        self.build_first = build_first and not trial and not refresh_only
        self.planning = None
        self.closing_build = False
        self.inspect_build = self.build_first or refresh_only
        self.batch_cavern = batch_cavern and not trial and not refresh_only
        self.expected_count = None
        self.runs = 0
        self.last_progress = None
        self.progress_after = -1
        self.no_progress = 0
        self.echo_remaining = self.echo_expected = None
        self.echo_stage = None
        self.scrolls = 0
        self.guide_positions = {}
        self.guide_stalls = 0
        self.guide_extension = 0
        self.defer_weekly = False
        self.origin = "侵蚀隧洞"
        if trial and refresh_only:
            raise ValueError("更新培养时不能发起专项挑战。")
        self.refresh_only = refresh_only
        self.feedback_dir = feedback_dir
        self.trial, self.limit = trial, max_runs
        self.weekly_capacity = max_runs
        self.clock = now or (lambda: datetime.now(timezone.utc))
        self.day = game_day(self.clock())
        self.phase = "entry"
        self.final = False
        self.pending = None
        self.claims = set()
        self.defer_grid = False
        self.entry_label = None
        self.snapshot = dict(
            game_day=self.day.isoformat(),
            revision=strategy.get("revision"),
            mode="build" if refresh_only else "daily",
            battles=[],
            claims=[],
            trial=trial,
            events=[],
            decisions=[],
            restarts=0,
            strategy=self.strategy,
        )
        self.friend = self.drops = None
        self.member_check = None

    def event(self, code, message):
        self.snapshot["events"].append(
            dict(
                code=code,
                message=message,
                phase=self.phase,
                at=self.clock().isoformat(),
                restarts=self.snapshot["restarts"],
                remaining_runs=self.limit - completed_runs(self.snapshot["battles"]),
                last_receipt=self.snapshot.get("last_receipt"),
            )
        )

    def preview_review(self, obs):
        """Evaluate a fresh observation without mutating progress or writing feedback."""
        # The preview may check the daily exit, but must never consume a planner result.
        job = self.planning.job if self.planning else None
        probe = deepcopy(self, {id(job): None} if job else {})
        probe.feedback_dir = None
        probe.preview = True
        if probe.drops is not None:
            probe.drops.feedback_dir = None
        step = probe.step(obs)
        return step.reason if step.intent == "REVIEW" else None

    def reenter(self):
        """Recovery never replays a click. Re-read the reward pages with the existing budget."""
        self.phase, self.pending = "entry", None
        self.expected_count = None
        self.entry_label = None
        self.claims.clear()
        self.friend = self.drops = self.member_check = None
        self.snapshot.pop("pending_battle", None)
        self.inspect_build = self.refresh_only or (
            not self.planning
            and self.build_first
            and not self.snapshot.get("build")
            and not self.snapshot.get("build_skipped")
        )
        if self.snapshot["battles"]:
            self.final = True

    def _key(self, obs, phase, intent, key="escape"):
        self.phase = phase
        return Step(intent, Command.for_frame(obs.frame, key))

    def confirm_blocked_honor(self, obs):
        gate = self.blocked_honor
        keys = ("tab", "level", "xp", "weekly_xp", "claim_all", "claim_active", "missions_badge")
        if (
            obs.scene != "NAMELESS_HONOR"
            or obs.status != "ok"
            or any(obs.facts.get(k) != gate["facts"].get(k) for k in keys)
        ):
            raise ValueError("勋礼页与受阻前不一致，保留未决")
        self.snapshot["blocked_input_recheck"]["state"] = "not_sent"
        self.snapshot.pop("pending_action", None)
        self.snapshot["rewards"]["pending"] = None
        self.snapshot["rewards"]["review"] = [
            v for v in self.snapshot["rewards"]["review"] if v != "pending_reward"
        ]
        self.snapshot.pop("disposition", None)
        self.phase = "missions"

    def _click(self, obs, phase, intent, key):
        self.phase = phase
        return self.click(obs, intent, key)

    def _daily(self, obs):
        f = obs.facts
        if obs.scene in ("BUILD_PLAN", "GUIDE_CATEGORIES", "ECHO_LIST") and self.pending is None:
            return self._click(obs, "daily_tab", "OPEN_DAILY_TAB", "daily_tab")
        if obs.scene == "REWARDS" and self.pending and self.pending[0] == "milestone":
            self.pending = ("dismissed", self.pending[1])
            return self._click(obs, "daily", "CLOSE_DAILY_REWARD", "dismiss")
        if obs.scene != "DAILY_TRAINING":
            return self.stop("未确认每日实训")
        meter = f.get("activity") or {}
        activity = meter.get("current")
        if (
            meter.get("track_end") != 500
            or type(activity) is not int
            or activity not in [0, *MILESTONES]
            or "uncertain_milestone" in obs.issues
        ):
            return self.stop("活跃度或奖励状态不明")
        if (
            self.snapshot.get("login_claim_readback")
            and activity == 0
            and not self.pending
            and any(
                t.get("button") == "领取"
                and t.get("title") == "登录游戏"
                and t.get("reward_activity") == 100
                and t.get("progress") == {"current": 1, "target": 1}
                for t in f.get("tasks", [])
            )
        ):
            self.snapshot.pop("login_claim_readback")
            self.event("LOGIN_CLAIM_AVAILABLE", "新实训页仍有免费登录奖励，按当前按钮领取")
        if proof := self.snapshot.get("login_claim_readback"):
            if (
                activity != 100
                or proof.get("expected") != activity
                or self.pending
                or any(
                    t.get("button") == "领取" and t.get("title") == "登录游戏"
                    for t in f.get("tasks", [])
                )
                or f.get("milestones_claimed", []) + f.get("milestones_claimable", []) != [100]
            ):
                return self.stop("上次登录任务已点击，未核实 100 活跃，禁止重发")
            self.snapshot["claims"].append(["task", activity])
            self.snapshot["verified_login_claim"] = self.snapshot.pop("login_claim_readback")
            self.event("LOGIN_CLAIM_VERIFIED", "新实训页已核实上次登录任务的 100 活跃")
        if self.pending:
            kind, value = self.pending
            if (kind == "task" and activity != value) or (
                kind != "task" and value not in f.get("milestones_claimed", [])
            ):
                return self.stop("每日奖励领取后未看到目标变化")
            self.snapshot["claims"].append(["task" if kind == "task" else "milestone", value])
            self.pending = None
        self.snapshot["daily"] = f
        if activity < 500:
            available = []
            uncertain = False
            for i, t in enumerate(f.get("tasks", [])):
                if t.get("button") != "领取":
                    uncertain |= t.get("status_text", t.get("button")) is None
                    continue
                progress = t.get("progress") or {}
                reward = t.get("reward_activity")
                if (
                    type(progress.get("target")) is int
                    and progress["target"] > 0
                    and type(progress.get("current")) is int
                    and progress["current"] == progress["target"]
                    and reward in MILESTONES
                ):
                    available.append((reward, -i))
                else:
                    uncertain = True
            if available:
                reward, index = max(available)
                self.pending = ("task", min(activity + reward, 500))
                return self._click(obs, "daily", "CLAIM_TASK", f"claim_task_{-index}")
            if uncertain:
                return self.stop("任务按钮、进度或奖励不明，重新观察实训页")
        claimed, ready = f.get("milestones_claimed"), f.get("milestones_claimable")
        if (
            not isinstance(claimed, list)
            or not isinstance(ready, list)
            or claimed + ready != MILESTONES[: activity // 100]
        ):
            return self.stop("已达档位与可领、已领数量不符")
        if ready:
            self.pending = ("milestone", ready[0])
            return self._click(obs, "daily", "CLAIM_MILESTONES", f"milestone_{ready[0]}")
        if not self.final:
            self.snapshot["daily_before"] = f
        if not complete(f) and not self.trial:
            return self._daily_gap(obs)
        # Only a frozen allocation can spend after training. Never reopen a
        # finished daily for pass XP or when reconciling an earlier operation.
        if (
            complete(f)
            and self._remaining_allocation()
            and not self.pending
            and not self.snapshot.get("rewards", {}).get("pending")
        ):
            self._reset_guide()
            self.phase = "select_stage"
            return self._select_stage(obs)
        return self._key(obs, "to_phone", "CLOSE_DAILY")

    def _remaining_allocation(self):
        battles = self.snapshot["battles"]
        if (
            self.snapshot.get("allocation") != "weekly_then_cavern"
            or not battles
            or self.trial
            or self.refresh_only
            or self.snapshot.get("resume_only")
            or self.snapshot.get("pending_battle")
            or self.closing_build
        ):
            return False
        balance = battles[-1].get("after", {}).get("current")
        cost = ECHO_COST if self.echo_remaining and not self.defer_weekly else 40
        return (
            type(balance) is int
            and balance >= cost
            and completed_runs(battles) < min(self.runs, self.limit)
        )

    def _daily_gap(self, obs):
        """Only a verified daily deficit can open a new challenge, never pass XP."""
        daily = obs.facts
        count = completed_runs(self.snapshot["battles"])
        if (
            self.snapshot.get("resume_only")
            or self.snapshot.get("pending_battle")
            or self.snapshot.get("rewards", {}).get("pending")
        ):
            return self.stop("只允许对账或领奖，不可发起新挑战")
        need = plan_runs(daily, {})
        if not need or count >= self.limit:
            return self.stop("每日未满，未核实可执行的任务缺口或预算")
        if self.planning and not self.planning.frozen and not getattr(self, "preview", False):
            try:
                self.planning.freeze(self)
            except (ValueError, OSError) as exc:
                return self.stop(f"养成方案未通过核验 · {exc}")
        if not self.strategy.get("stage"):
            return self.stop("缺少可执行的副本方案")
        # Compare like-for-like counters. Row order, changing OCR titles and
        # rolling weekly pass targets must not buy another round.
        progress = (daily["activity"]["current"], -need)
        if self.last_progress and count > self.progress_after:
            advanced = any(a > b for a, b in zip(progress, self.last_progress))
            self.no_progress = 0 if advanced else self.no_progress + 1
            if self.no_progress >= 2:
                return self.stop("连续两场或两批无可核实进展，停止消耗")
        self.last_progress, self.progress_after = progress, count
        self.runs = (
            self.limit
            if self.snapshot.get("allocation") == "weekly_then_cavern"
            else min(self.limit, count + need)
        )
        self.snapshot.update(planned_runs=self.runs, run_limit=self.limit)
        self._reset_guide()
        self.phase = "select_stage"
        return self._select_stage(obs)

    def _honor(self, obs):
        f = obs.facts
        if obs.scene == "REWARDS" and self.pending and self.pending[0] == "honor":
            self.pending = ("dismissed", self.pending[1])
            return self._click(obs, self.phase, "CLOSE_HONOR_REWARD", "dismiss")
        if obs.scene != "NAMELESS_HONOR" or obs.status != "ok":
            return self.stop("勋礼页或等级经验不明")
        tab = f.get("tab")
        if tab not in ("任务", "奖励"):
            return self.stop("未确认勋礼分页")
        if (
            tab == "任务"
            and getattr(self, "blocked_honor", None)
            and self.pending is None
            and self.snapshot.get("blocked_input_recheck", {}).get("state") != "not_sent"
            and self.snapshot.get("rewards", {}).get("pending") == "claim_battle_pass"
        ):
            try:
                self.confirm_blocked_honor(obs)
            except ValueError as exc:
                return self.stop(str(exc))
        key = "battle_pass" if tab == "任务" else "pass_rewards"
        extra = self.snapshot.get("rewards")
        if (
            not self.trial
            and self.snapshot.get("daily")
            and not complete(self.snapshot["daily"])
            and not getattr(self, "blocked_honor", None)
        ):
            return self.stop("实训未核实，禁止领取勋礼")
        if (
            not self.trial
            and f.get("pass_max") is True
            and type(f.get("level")) is int
            and f["level"] > 0
            and complete(self.snapshot.get("daily", {}))
            and not self.pending
            and not (extra or {}).get("pending")
            and not self.snapshot.get("pending_battle")
        ):
            self.snapshot["honor_max"] = f["level"]
            if extra is not None:
                extra.update(battle_pass="skipped_max", pass_rewards="skipped_max")
            return self._after_honor(obs)
        if self.phase == "honor" and tab == "奖励":
            return self._click(obs, "missions", "OPEN_MISSIONS", "missions_tab")
        if (self.phase == "rewards") != (tab == "奖励"):
            return self.stop("勋礼分页不匹配")
        badge = f.get("missions_badge" if tab == "任务" else "rewards_badge")
        if type(f.get("claim_all")) is not bool or f.get("claim_active") is not f["claim_all"]:
            return self.stop("勋礼领取按钮与状态不符")
        if self.pending:
            if self.pending[1] != tab or badge is not False or f["claim_all"]:
                return self.stop("未确认一键领取结束")
            if tab == "任务":
                old = self.snapshot["missions"]
                try:
                    gain = confirmed_gain(old, f)
                except (KeyError, ValueError, TypeError):
                    return self.stop("勋礼周经验与等级经验增量不符，暂停复核")
                if extra is not None:
                    extra["mission_xp"] = extra.get("mission_xp", 0) + gain
            elif self.pending[0] != "dismissed":
                return self.stop("未看到勋礼奖励弹窗")
            self.snapshot["claims"].append(["honor", tab])
            if extra is not None:
                extra["claims"].append("claim_" + key)
                extra["pending"] = None
                extra["review"] = [v for v in extra["review"] if v != "pending_reward"]
            self.pending = None
        self.snapshot["missions" if tab == "任务" else "honor"] = f
        if f["claim_all"] or badge is not False:
            if (
                f.get("claim_all") is not True
                or f.get("claim_active") is not True
                or badge is not True
                or (self.final, tab) in self.claims
            ):
                return self.stop("勋礼可领取状态不一致，保留待复核")
            if extra is not None:
                extra[key] = "claimable"
                extra["pending"] = "claim_" + key
            self.pending = ("honor", tab)
            self.claims.add((self.final, tab))
            return self._click(
                obs, "missions" if tab == "任务" else "rewards", "CLAIM_HONOR", "claim_all"
            )
        if extra is not None:
            extra[key] = "claimed" if "claim_" + key in extra["claims"] else "checked"
        if tab == "任务":
            return self._click(obs, "rewards", "OPEN_REWARDS", "rewards_tab")
        return self._after_honor(obs)

    def _after_honor(self, obs):
        if getattr(self, "recheck_after_honor", False):
            self.recheck_after_honor = False
            return self._key(obs, "after", "CLOSE_HONOR")
        if not self.trial and (self.final or self.build_first):
            if not complete(self.snapshot.get("daily", {})):
                return self.stop("实训尚未核实，禁止从勋礼进入新挑战")
            if self.echo_expected is not None:
                self.scrolls = 0
                return self._key(obs, "to_stage", "CLOSE_HONOR")
            return self._closing(obs) if self.planning else self.done()
        planned = 1 if self.trial else 0
        self.snapshot.update(planned_runs=planned, run_limit=self.limit)
        self.runs = min(planned, self.limit)
        return self._key(obs, "to_guide", "CLOSE_HONOR")

    def _closing(self, obs):
        if (
            self.pending
            or self.snapshot.get("pending_battle")
            or self.snapshot.get("rewards", {}).get("pending")
        ):
            return self.stop("收尾前存在未决动作")
        if self.planning and not self.planning.frozen:
            self.snapshot["growth"]["planner"] = "unused"
            self.snapshot["selection"].update(source="not_needed", reason="实训已核实，无需选本")
        self.closing_build = True
        self.scrolls = 0
        self.snapshot["core_verified"] = True
        self.event("REFRESH_BUILD", "退出前核对培养目标、面板与六件遗器")
        if obs.scene == "PHONE":
            self.phase = "to_guide"
            return self._step(obs)
        if obs.scene == "ECHO_LIST":
            self.phase = "build"
            return self._back_to_build(obs)
        return self._key(obs, "to_guide", "CLOSE_HONOR")

    def _travel_log(self, obs):
        from .signin import step

        return step(self, obs)

    def _build(self, obs):
        f = obs.facts
        if self.phase in ("build", "build_tab") and obs.scene in ("GUIDE_CATEGORIES", "ECHO_LIST"):
            return self._back_to_build(obs)
        if self.phase == "build" and obs.scene == "DAILY_TRAINING":
            return self._click(obs, "build_tab", "OPEN_BUILD", "build_tab")
        if self.phase in ("build", "build_tab"):
            if obs.scene != "BUILD_PLAN" or not f.get("target"):
                if not self.closing_build and self.build_first and obs.scene == "BUILD_PLAN":
                    self.event("BUILD_PARTIAL", "培养目标未读出，跳过快照")
                    return self._click(obs, "daily_tab", "OPEN_DAILY_TAB", "daily_tab")
                return self.stop("需核实当前培养目标")
            self.snapshot["build"] = f
            self.snapshot["equipped"] = []
            return self._click(obs, "panel", "READ_CHARACTER", "inspect")
        if self.phase == "equip":
            items = self.snapshot["equipped"]
            if (
                obs.scene != "EQUIPPED_RELIC"
                or obs.status != "ok"
                or f.get("position") != len(items) + 1
                or f["slot"] in {item["slot"] for item in items}
            ):
                if not self.closing_build and self.build_first and obs.scene == "EQUIPPED_RELIC":
                    self.event("BUILD_PARTIAL", "装备读取不完整，跳过快照并继续每日")
                    return self._key(obs, "skip_panel", "CLOSE_EQUIPPED")
                return self.stop("已装备遗器识别不完整或页码冲突")
            items.append(f)
            if len(items) < 6:
                return self.click(obs, "NEXT_EQUIPPED", "next_equipped")
            return self._key(obs, "panel_back", "CLOSE_EQUIPPED")
        build = self.snapshot["build"]
        if self.phase in ("panel", "panel_back"):
            if obs.scene != "CHARACTER":
                return self.stop("面板与培养目标不符或有缺项")
            target = reconcile_name(build["target"], f.get("target"))
            if (
                not target
                or obs.status != "ok"
                or f.get("effective_substats") != build.get("effective_substats")
            ):
                reason = "请复核面板姓名、有效副属性和培养目标"
                view = dict(
                    target=build["target"],
                    panel_target=f.get("target"),
                    candidates=f.get("target_candidates"),
                    issues=obs.issues,
                    session_id=obs.frame.session_id,
                    frame_id=obs.frame.frame_id,
                )
                self.snapshot["agent_review"] = _with_feedback(
                    dict(decision="REVIEW", feedback=reason),
                    "character",
                    self.strategy,
                    view,
                    self.clock(),
                    self.feedback_dir,
                )
                if not self.closing_build and self.build_first:
                    self.event("BUILD_PARTIAL", reason)
                    return self._key(obs, "daily", "CLOSE_CHARACTER")
                return self.stop(reason)
            f = dict(f)
            candidates = f.pop("target_candidates", None)
            if target != f["target"] or candidates:
                self.snapshot["name_review"] = dict(guide=target, raw=candidates or [f["target"]])
            f["target"] = target
            if self.phase == "panel":
                self.snapshot["character"] = f
                return self._click(obs, "equip", "READ_EQUIPPED", "first_equipped")
            if (
                f != self.snapshot["character"]
                or sum(sum(i["hits"]) for i in self.snapshot["equipped"]) != f["effective_substats"]
            ):
                if not self.closing_build and self.build_first:
                    self.event("BUILD_PARTIAL", "面板前后不一致，跳过快照")
                    return self._key(obs, "daily", "CLOSE_CHARACTER")
                return self.stop("装备读取前后面板或有效词条合计不一致")
            return self._key(obs, "return_build", "CLOSE_CHARACTER")
        # This screen only opens the stage preview. Validate payment exclusively
        # on the live stage. A missing immersifier count cannot invalidate gear.
        if (
            obs.scene != "BUILD_PLAN"
            or not f.get("relic_grade")
            or not isinstance(f.get("effective_substats"), int)
            or any(
                build.get(k) != f.get(k)
                for k in ("target", "level_traces_complete", "effective_substats", "relic_grade")
            )
        ):
            if not self.closing_build and self.build_first and obs.scene == "BUILD_PLAN":
                self.event("BUILD_PARTIAL", "培养状态前后不一致，跳过快照")
                return self._click(obs, "daily_tab", "OPEN_DAILY_TAB", "daily_tab")
            return self.stop("返回时培养状态未核实")
        self.snapshot.update(build=f, build_verified_at=self.clock().isoformat())
        if self.closing_build:
            if self.strategy.get("target") != f["target"]:
                self.event("NEXT_TARGET", "新目标已保存，下轮生效")
            return self.done()
        if self.refresh_only:
            return self.done()
        if self.build_first:
            if self.strategy.get("target") != build["target"]:
                self.event("NEXT_TARGET", f"新目标 {build['target']} 下轮生效，本轮沿用已确定策略")
            return self._click(obs, "daily_tab", "OPEN_DAILY_TAB", "daily_tab")
        if self.strategy.get("target") != build["target"]:
            return self.stop("目标已更新，等待 AI 制定新策略")
        if not self.runs:
            return (
                self.done()
                if complete(self.snapshot["daily"])
                else self.stop("没有足够的任务需求依据或挑战预算")
            )
        if self.day.weekday() == 0 and not self.trial:
            return self._select_stage(obs)
        return self._click(obs, "stage", "OPEN_CAVERN", "cavern")

    def _reset_guide(self):
        self.scrolls = self.guide_stalls = self.guide_extension = 0
        self.guide_positions = {}

    def _guide_scroll(self, obs, *, down):
        # A visible row moves ~33 reference pixels per wheel action on 4K.
        # Compare labels present in both reads, ignoring clipped boundary rows.
        current = {name: box[1] for name, box in obs.facts.get("categories", ())}
        shifts = [
            (self.guide_positions[k] - current[k]) * (1 if down else -1)
            for k in current.keys() & self.guide_positions.keys()
        ]
        if self.guide_positions:
            moved = sum(delta >= 6 for delta in shifts) >= 2
            self.guide_stalls = 0 if moved else self.guide_stalls + 1
        self.guide_positions = current
        self.snapshot["guide_search"] = dict(
            direction="down" if down else "up",
            scrolls=self.scrolls,
            stalls=self.guide_stalls,
            visible=list(current),
        )
        if self.guide_stalls >= 3 or self.scrolls >= 18 + self.guide_extension:
            return self.stop("生存索引分类未继续移动或已到翻页上限")
        self.scrolls += 1
        return Step(
            "FIND_ECHO" if down else "BACK_BUILD",
            Command.for_frame(obs.frame, "guide_down" if down else "guide_up"),
        )

    def _back_to_build(self, obs):
        ids = {e["id"] for e in obs.elements}
        phase = "build_tab" if self.phase in ("build", "build_tab") else "select_stage"
        if "back_build" in ids:
            self._reset_guide()
            return self._click(obs, phase, "BACK_BUILD", "back_build")
        if "category_list" in ids:
            return self._guide_scroll(obs, down=False)
        return self.stop("未能返回培养页")

    def _select_stage(self, obs):
        f = obs.facts
        ids = {e["id"] for e in obs.elements}
        if obs.scene == "DAILY_TRAINING" and self.phase == "select_stage":
            return self._click(obs, "select_stage", "OPEN_BUILD", "build_tab")
        if obs.scene in ("GUIDE_CATEGORIES", "ECHO_LIST") and (
            self.defer_weekly
            or self.echo_remaining == 0
            or self.day.weekday() != 0
            or self.strategy.get("needs_echo") is None
        ):
            return self._back_to_build(obs)
        if self.phase == "echo_list" and obs.scene == "GUIDE_CATEGORIES":
            return self.stop("周本已经打开，未读全列表，不再重复点击分类")
        if obs.scene == "ECHO_LIST":
            if obs.status != "ok":
                return self.stop("周本列表证据不足")
            remaining = f.get("remaining")
            if type(remaining) is not int or not 0 <= remaining <= 3:
                return self.stop("周本剩余次数不明")
            if self.echo_remaining is not None and remaining > self.echo_remaining:
                return self.stop("周本剩余次数意外增加，请复核")
            if self.echo_expected is not None:
                if remaining != self.echo_expected:
                    return self.stop("周本领奖次数未核实，停止重试")
                self.echo_expected = None
                self.echo_remaining = remaining
                if complete(self.snapshot["daily"]) and not self._remaining_allocation():
                    return self._closing(obs) if self.planning else self.done()
                if completed_runs(self.snapshot["battles"]) >= self.runs:
                    return self.stop("周本次数已核实，本轮无剩余挑战预算")
            self.echo_remaining = remaining
            view = dict(
                f, target=self.strategy["target"], origin=ECHO, game_day=self.day.isoformat()
            )
            choice = weekly_step(self.strategy, view, self.clock())
            if choice["decision"] == "ECHO_COMPLETE":
                return self._back_to_build(obs)
            if choice["decision"] != "SELECT_ECHO":
                return self.stop(choice.get("feedback", "未确认周本首行或目标"))
            self.echo_stage = choice["stage"]
            self.origin = ECHO
            return self._click(obs, "stage", "OPEN_ECHO", "echo:" + self.echo_stage)
        if obs.scene not in ("BUILD_PLAN", "GUIDE_CATEGORIES"):
            return self.stop("未回到可核实的生存索引")
        if (
            self.day.weekday() == 0
            and self.echo_remaining != 0
            and self.strategy.get("needs_echo") is None
        ):
            if not any(e["code"] == "ECHO_UNKNOWN" for e in self.snapshot["events"]):
                self.event("ECHO_UNKNOWN", "周本材料需求未知，保留周本次数，核实普通本")
        if (
            not self.defer_weekly
            and self.day.weekday() == 0
            and self.echo_remaining != 0
            and self.strategy.get("needs_echo") is not None
        ):
            if "echo_tab" in ids:
                self._reset_guide()
                return self._click(obs, "echo_list", "ECHO_LIST", "echo_tab")
            if "category_list" in ids:
                return self._guide_scroll(obs, down=True)
            return self.stop("未在已核实的列表内找到历战余响")
        self.origin = "侵蚀隧洞"
        return self._click(obs, "stage", "OPEN_CAVERN", "cavern")

    def reconcile_selector(self, obs):
        """Accept one evidenced external step to the frozen target, never another click."""
        if self.phase != "stage" or self.origin != "侵蚀隧洞" or not self.batch_cavern:
            return False
        s = self.snapshot
        selection = s.get("run_selector") or {}
        target = selection.get("target")
        count = selection.get("expected")
        balance = (obs.facts.get("power") or {}).get("current")
        if (
            type(target) is not int
            or type(count) is not int
            or count != self.expected_count
            or abs(count - target) != 1
            or selection.get("current") != 2 * count - target
            or s.get("pending_battle")
            or s.get("rewards", {}).get("pending")
            or min(
                5,
                self.limit - completed_runs(s["battles"]),
                self.runs - completed_runs(s["battles"]),
            )
            != target
            or obs.issues
            or not stage_matches(self.strategy, obs, self.origin, target)
            or type(balance) is not int
            or balance < obs.facts["cost"]
        ):
            return False
        issues = s.get("incidents") or []
        d = issues[-1].get("delegation", {}) if issues else {}
        intent = "INCREASE_RUNS" if target > count else "DECREASE_RUNS"
        if not (
            d.get("intent") == intent
            and d.get("phase") == "stage"
            and d.get("delivery") == "sent_unverified"
            and d.get("operation") == "click_element"
            and d.get("decision", {}).get("choice") == "control"
            and d.get("trigger_frame", {}).get("session_id") == obs.frame.session_id
            and 0 < (d.get("completed_ns") or 0) < obs.frame.captured_ns
        ):
            return False
        self.expected_count = target
        self.event("SELECTOR_RECONCILED", "外部调整已达原定次数和总价，仍须新双帧核对")
        return True

    def _finish_echo(self, obs, battle):
        # Reuse the verified team only inside the frozen weekly allocation.
        left = battle["echo_after"]
        done = completed_runs(self.snapshot["battles"])
        if (
            left not in (1, 2)
            or left != self.echo_remaining
            or self.defer_weekly
            or self.snapshot.pop("echo_readback", False)
            or battle["stage"] != self.echo_stage
            or self.day.weekday() != 0
            or not self._remaining_allocation()
            or self.snapshot.get("rewards", {}).get("pending")
            or obs.facts.get("echo_price") != ECHO_COST
            or sum(e["id"] == "repeat_echo" for e in obs.elements) != 1
        ):
            return self._click(obs, "exited", "EXIT_STAGE", "exit_stage")
        self.snapshot["pending_battle"] = dict(
            stage=self.echo_stage,
            difficulty=battle["difficulty"],
            origin=ECHO,
            before=dict(battle["after"]),
            echo_before=left,
            runs=1,
            cost=ECHO_COST,
            payment={"开拓力": ECHO_COST},
            support_slot=battle.get("support_slot"),
            repeat=True,
        )
        self.snapshot["decisions"].append(
            dict(
                index=done + 1,
                stage=self.echo_stage,
                difficulty=battle["difficulty"],
                cost=ECHO_COST,
                runs=1,
                reason="历战余响同关续战",
            )
        )
        return self._click(obs, "battle", "REPEAT_ECHO", "repeat_echo")

    def _battle(self, obs):
        f = obs.facts
        if self.phase == "stage":
            expected = self.strategy
            if self.origin == ECHO:
                expected = dict(
                    stage=self.echo_stage,
                    difficulty=self.strategy.get("echo_difficulty", self.strategy["difficulty"]),
                )
                if type(f.get("remaining")) is not int or f["remaining"] != self.echo_remaining:
                    return self.stop("周本预览与列表的剩余次数不符")
            done = completed_runs(self.snapshot["battles"])
            remaining = min(self.runs, self.limit) - done
            if remaining <= 0:
                return self.stop("已无剩余挑战预算")
            target = min(5, remaining) if self.batch_cavern and self.origin == "侵蚀隧洞" else 1
            if self.snapshot.get("allocation") == "weekly_then_cavern":
                balance = (f.get("power") or {}).get("current")
                if type(balance) is not int:
                    return self.stop("分配开拓力前需核实当前余额")
                unit = ECHO_COST if self.origin == ECHO else 40
                gap = (
                    0
                    if complete(self.snapshot.get("daily", {}))
                    else plan_runs(self.snapshot.get("daily", {}), {})
                )
                # Only the ordinary daily deficit can justify refills. Bonus
                # waves after the weekly use the verified current pool alone.
                target = min(target, max(balance // unit, min(gap, max(0, 5 - done))))
                if target < 1:
                    return self.stop("无剩余预算，不为额外挑战补充开拓力")
                self.snapshot["power_allocation"] = dict(
                    balance=balance,
                    unit=unit,
                    runs=target,
                    remaining_limit=remaining,
                    origin=self.origin,
                )
            selected = f.get("runs")
            if not stage_matches(expected, obs, self.origin, selected):
                return self.stop("副本、难度、挑战次数或总费用未通过检查")
            if self.snapshot.get("selector_resume") and (
                selected != target
                or type((f.get("power") or {}).get("current")) is not int
                or f["power"]["current"] < f["cost"]
            ):
                return self.stop("续接预览的次数或余额变化，禁止加次或补充")
            if self.expected_count is not None and selected != self.expected_count:
                return self.stop("挑战次数未按预期变化，未重复点击")
            if selected != target and self.batch_cavern and self.origin == "侵蚀隧洞":
                # Use a single verified +/- per step. Require an exact delta and total on the next frame pair.
                delta = 1 if selected < target else -1
                self.expected_count = selected + delta
                self.snapshot["run_selector"] = {
                    "current": selected,
                    "target": target,
                    "expected": self.expected_count,
                }
                return self.click(
                    obs,
                    "INCREASE_RUNS" if delta > 0 else "DECREASE_RUNS",
                    "runs_more" if delta > 0 else "runs_less",
                )
            payment = check_stage(expected, obs, self.origin, runs=target)
            if not payment:
                return self.stop("副本、难度、预算或补充来源未通过检查")
            self.expected_count = None
            self.snapshot.pop("run_selector", None)
            self.snapshot.pop("selector_resume", None)
            self.snapshot["decisions"].append(
                {
                    "index": done + 1,
                    "runs": target,
                    "stage": f["stage"],
                    "difficulty": f["difficulty"],
                    "cost": f["cost"],
                    "reason": (
                        "周一历战余响"
                        if self.origin == ECHO
                        else "周本后按培养方案分配开拓力"
                        if self.snapshot.get("allocation") == "weekly_then_cavern"
                        else "补足实训任务缺口"
                    ),
                }
            )
            self.snapshot["pending_battle"] = dict(
                stage=f["stage"],
                difficulty=f["difficulty"],
                origin=self.origin,
                runs=target,
                cost=f["cost"],
                echo_before=self.echo_remaining,
                before=f["power"],
                payment=payment,
            )
            self.friend = FriendSupport()
            self.phase = "friend"
            return self.click(obs, "OPEN_TEAM", "challenge")
        if self.phase == "friend":
            if (
                self.friend.phase == "team"
                and self.member_check
                and obs.scene == "TEAM"
                and f.get("support") is True
                and obs.status == "ok"
            ):
                if self.member_check != f:
                    return self.stop("与上轮核实的好友队伍不一致")
            else:
                part = self.friend.step(obs)
                if part.intent == "VACATE_LAST":
                    self.event(
                        "SUPPORT_FALLBACK", f"无同名互换，换下末位后选择第 {self.friend.row} 行好友"
                    )
                if part.intent != "COMPLETE":
                    return self.stop(part.reason) if part.intent == "REVIEW" else part
                self.member_check = f
                if self.friend.fallback:
                    self.event("SUPPORT_VERIFIED", "首位好友已就位，前三名队员未变")
            self.snapshot["pending_battle"]["support_slot"] = f["support_slot"]
            return self._click(obs, "battle", "START_BATTLE", "start")
        battle = self.snapshot["pending_battle"]
        if self.phase == "battle":
            if "echo_after" in f and (
                self.origin != ECHO
                or battle.get("origin") != ECHO
                or battle.get("cost") != ECHO_COST
                or type(f["echo_after"]) is not int
                or f["echo_after"] != battle.get("echo_before", -1) - 1
            ):
                return self.stop("周本剩余领奖次数与本场扣费证据冲突")
            if (
                obs.scene != "BATTLE_RESULT"
                or f.get("success") is not True
                or type(f.get("runs")) is not int
                or f["runs"] != battle.get("runs", 1)
                or not verified_cost(
                    battle["before"],
                    f.get("power") or {},
                    battle["payment"],
                    battle.get("cost", 40),
                )
            ):
                return self.stop("结算或开拓力差额不明，不再次挑战")
            battle.update(
                after=f["power"], gold_drops=f.get("gold_drops"), seconds=f.get("battle_seconds")
            )
            self.snapshot.pop("echo_source", None)
            if self.origin == ECHO:
                self.echo_expected = battle["echo_before"] - 1
                if f.get("echo_after") == self.echo_expected:
                    battle["echo_after"] = self.echo_expected
                    self.echo_remaining = self.echo_expected
                    self.echo_expected = None
            # A drop read is optional after a settled battle. Never take this
            # path from an item view, after a mark or with ambiguous payment.
            # The weekly rewards mix materials and relics. Re-reading them as
            # a cavern grid cannot help. Cost and counter were checked above.
            mixed = (
                self.origin == ECHO
                and f.get("reward_layout") == "weekly_mixed"
                and "echo_after" in f
                and battle.get("echo_after") == f["echo_after"]
                and battle["echo_before"] in (1, 2, 3)
                and f["runs"] == 1
            )
            if (
                (mixed or self.defer_grid)
                and not self.trial
                and self.drops is None
                and not self.pending
                and f.get("success") is True
                and set(obs.issues) == {"incomplete_drop_grid"}
                and not f.get("marks")
                and not f.get("gold_drops")
                and sum(e["id"] == "exit_stage" for e in obs.elements) == 1
            ):
                self.defer_grid = False
                reason = (
                    "周本混合掉落，扣费与次数已核实，整批保留未标记"
                    if mixed
                    else "结算已核实，掉落范围不明，未标记"
                )
                battle.update(drops_status="unverified", decisions=[], reviews=[])
                if mixed:
                    battle["reward_layout"] = "weekly_mixed"
                self.snapshot["unresolved_drops"] = dict(
                    stage=battle["stage"], status="unknown", reason=reason
                )
                self.snapshot["battles"].append(self.snapshot.pop("pending_battle"))
                self.event("DROPS_DEFERRED", reason)
                incidents.record(
                    self,
                    obs,
                    "drops",
                    "weekly_mixed" if mixed else "grid_unverified",
                    unresolved=True,
                    reason=self.snapshot["unresolved_drops"]["reason"],
                )
                if mixed:
                    return self._finish_echo(obs, battle)
                return self._click(obs, "exited", "EXIT_STAGE", "exit_stage")
            self.drops = ReviewDrops(
                self.strategy,
                target=self.strategy["target"],
                origin=self.origin,
                feedback_dir=self.feedback_dir,
            )
            self.phase = "drops"
        if (
            self.phase == "drops"
            and obs.scene == "RELIC"
            and (f.get("detail_only") is True or self.snapshot.get("detail_origin"))
            and not self.trial
            and not self.pending
            and self.drops.phase == "item"
            and f.get("mark") == "none"
            and self.drops.expected
            and len(self.drops.expected) == battle["gold_drops"]
            and len(battle.get("decisions", [])) < battle["gold_drops"]
            and self.drops.expected[len(battle.get("decisions", [])) :]
            == ["none"] * (battle["gold_drops"] - len(battle.get("decisions", [])))
            and battle["gold_drops"]
            and verified_cost(battle["before"], battle["after"], battle["payment"], battle["cost"])
        ):
            self.deferred_marks = list(self.drops.expected)
            from apps.screening_feedback import gap

            gap(
                self.snapshot.setdefault("incidents", []),
                "starrail",
                "drops",
                len(self.snapshot["battles"]) + 1,
                "遗器详情布局未确认，返回结算复查标记",
                obs.frame,
                obs.scene,
                item=len(battle.get("decisions", [])) + 1,
                expected=battle["gold_drops"],
            )
            return self._key(obs, "verify_grid", "CLOSE_DROPS")
        if self.snapshot.get("detail_origin"):
            return self.stop("恢复对账时只允许关闭已确认的未标记详情")
        part = self.drops.step(obs)
        battle["decisions"] = [d["decision"] for d in self.drops.history]
        battle["screening"] = self.drops.audit
        if (
            part.item_decision == "KEEP"
            and self.drops.history[-1].get("feedback")
            and not self.trial
        ):
            from apps.screening_feedback import gap

            gap(
                self.snapshot.setdefault("incidents", []),
                "starrail",
                "drops",
                len(self.snapshot["battles"]) + 1,
                self.drops.history[-1]["feedback"],
                obs.frame,
                obs.scene,
                item=len(self.drops.history),
                expected=battle["gold_drops"],
            )
        battle["reviews"] = [
            {"index": i, "reason": d["feedback"], "note": d.get("note")}
            for i, d in enumerate(self.drops.history, 1)
            if d.get("feedback")
        ]
        if part.intent != "COMPLETE":
            return self.stop(part.reason) if part.intent == "REVIEW" else part
        battle["marks"] = f["marks"]
        self.snapshot["battles"].append(self.snapshot.pop("pending_battle"))
        return self._click(obs, "exited", "EXIT_STAGE", "exit_stage")

    def login_retry_field(self, obs):
        """Only a known login dialog can spend a confirmation. Never retry a reward."""
        if (
            obs.scene != "LOGIN_NETWORK_ERROR"
            or self.phase not in ("entry", "world")
            or self.pending
            or self.snapshot.get("pending_battle")
            or self.snapshot.get("resume_only")
            or self.snapshot.get("rewards", {}).get("pending")
            or self.closing_build
            or self.trial
            or self.refresh_only
            or obs.status != "ok"
            or obs.issues
            or obs.facts.get("network_verified") is not True
            or [e.get("label") for e in obs.elements if e.get("id") == "network_ack"] != ["确认"]
        ):
            return None
        if obs.facts.get("resource_retry") is True:
            return "resource_retries" if not obs.facts.get("error_code") else None
        # VP already verified the login-network message and unique button.
        # Numeric codes are diagnostic only and may be missing or change.
        return "login_retries" if len(obs.elements) == 1 else None

    def local_network_action(self, obs):
        if obs.scene == "LOGIN_NETWORK_ERROR":
            field = self.login_retry_field(obs)
            count = self.snapshot.get(field, 0)
            return bool(field) and type(count) is int and 0 <= count < LOGIN_RETRY_LIMIT
        if (
            self.pending
            or self.snapshot.get("pending_battle")
            or self.snapshot.get("resume_only")
            or self.snapshot.get("rewards", {}).get("pending")
            or self.closing_build
            or self.trial
            or self.refresh_only
            or obs.status != "ok"
        ):
            return False
        return (
            obs.scene == "NETWORK_ERROR"
            and self.phase
            in (
                "entry",
                "world",
                "daily",
                "daily_tab",
                "to_phone",
                "phone",
                "honor",
                "missions",
                "rewards",
                "after",
                "events",
                "event_detail",
            )
            and not self.snapshot.get("local_relogin")
            and reauth_dialog(obs)
        )

    def _step(self, obs):
        if game_day(self.clock()) != self.day:
            return self.stop("游戏日已变化，请重新检查任务")
        if obs.scene == "NETWORK_ERROR" and self.local_network_action(obs):
            self.snapshot["local_relogin"] = True
            self.entry_label = None
            self.claims.clear()
            self.event("LOCAL_RELOGIN", "断线提示已核实，原进程重登一次并重读实训")
            self.phase = "network_relogin"
        if self.phase == "network_relogin":
            if not reauth_dialog(obs):
                return self.stop("未确认断网重登提示")
            return self._click(obs, "entry", "ACK_DISCONNECT", "network_ack")
        if self.phase == "blocked_world" and obs.scene == "WORLD":
            from .supervision import world_evidence

            if not world_evidence(obs):
                return self.stop("未核实大世界，保留勋礼未决")
            return self._key(obs, "blocked_phone", "OPEN_PHONE")
        if self.phase == "blocked_phone" and obs.scene == "PHONE":
            return self._click(obs, "blocked_honor", "OPEN_HONOR", "nameless_honor")
        if self.phase == "blocked_honor" and obs.scene == "NAMELESS_HONOR":
            if obs.facts.get("tab") == "奖励":
                return self._click(obs, "blocked_missions", "OPEN_MISSIONS", "missions_tab")
            self.phase = "blocked_missions"
        if self.phase == "blocked_missions" and obs.scene == "NAMELESS_HONOR":
            try:
                self.confirm_blocked_honor(obs)
            except ValueError as exc:
                return self.stop(str(exc))
            return self._honor(obs)
        if obs.scene == "RELIC_BAG_FULL":
            self.event("RELIC_BAG_FULL", "遗器背包已满，请手动清理。未分解或继续消耗")
            return self.stop("遗器背包已满，请手动清理")
        if obs.scene == "NETWORK_ERROR" or (
            obs.scene == "LOGIN_NETWORK_ERROR" and self.phase not in ("entry", "world")
        ):
            if obs.status == "ok" and obs.facts.get("network_verified") is True:
                return Step("NETWORK_FAILURE", reason="游戏报告网络中断")
            return self.stop("网络提示未核实")
        if obs.scene == "LOGIN_NETWORK_ERROR":
            field = self.login_retry_field(obs)
            if not field:
                return self.stop("登录或下载重试条件不完整")
            attempts = self.snapshot.get(field, 0)
            login = field == "login_retries"
            if type(attempts) is not int or not 0 <= attempts <= LOGIN_RETRY_LIMIT:
                return self.stop("登录或下载重试计数异常")
            if attempts == LOGIN_RETRY_LIMIT:
                if login and self.build_first:
                    return Step("NETWORK_FAILURE", reason="登录网络异常确认三次后仍未恢复")
                return self.stop("登录或下载重试已达上限，保留错误现场")
            self.snapshot[field] = attempts + 1
            if login:
                self.snapshot["network_retry"] = obs.facts.get("error_code", "login_network")
            detail = (
                ("登录异常 " + str(obs.facts.get("error_code") or "")).rstrip()
                if login
                else "资源下载失败"
            )
            self.event(
                "LOGIN_RETRY" if login else "RESOURCE_RETRY",
                f"{detail}，确认重试 {attempts + 1}/{LOGIN_RETRY_LIMIT}",
            )
            return self._click(obs, "entry", "ACK_NETWORK", "network_ack")
        if self.phase in ("entry", "world") and obs.scene == "TRAIN_SUPPLY":
            days = obs.facts.get("supply_days")
            if (
                self.refresh_only
                or self.trial
                or self.pending
                or self.snapshot.get("supply")
                or type(days) is not int
                or not 1 <= days <= 999
                or obs.status != "ok"
                or sum(
                    e.get("id") == "supply_today" and e.get("label") == "点击领取今日补给"
                    for e in obs.elements
                )
                != 1
            ):
                return self.stop("列车补给不确定或已提交，不重复领取")
            self.snapshot["supply"] = {"days": days, "status": "pending"}
            self.pending = ("supply", days)
            return self._click(obs, "supply_result", "CLAIM_SUPPLY", "supply_today")
        if self.phase in ("supply_result", "after_supply"):
            if self.phase == "supply_result" and obs.scene == "TRAIN_SUPPLY":
                card = self.snapshot.get("supply", {})
                days = card.get("days")
                first = getattr(self, "supply_first_ns", None)
                if (
                    first
                    and obs.frame.captured_ns - first >= 2_500_000_000
                    and self.pending == ("supply", days)
                    and card.get("status") == "pending"
                    and not card.get("confirmed")
                    and obs.status == "ok"
                    and not obs.issues
                    and type(days) is int
                    and 1 <= days <= 999
                    and obs.facts.get("supply_days") == days
                    and sum(
                        e.get("id") == "supply_today" and e.get("label") == "点击领取今日补给"
                        for e in obs.elements
                    )
                    == 1
                ):
                    card["confirmed"] = True
                    return self._click(obs, "supply_result", "CONFIRM_SUPPLY", "supply_today")
                return self.stop("列车补给确认条件不满足，停止输入")
            if self.phase == "supply_result" and obs.scene == "REWARDS" and obs.status == "ok":
                self.snapshot["supply"]["status"] = "reward_shown"
                return self._click(obs, "after_supply", "CLOSE_SUPPLY", "dismiss")
            if obs.scene != "WORLD" or not (
                obs.facts.get("area") or obs.facts.get("world_hud") is True
            ):
                return self.stop("列车补给结果待确认")
            self.snapshot["supply"]["returned"] = True
            if self.snapshot["supply"]["status"] == "pending":
                self.snapshot["supply"]["status"] = "unverified"
            self.phase, self.pending = "world", None
        guide_phase = "build" if self.inspect_build else "daily"
        if self.phase in ("entry", "world") and obs.scene == "ENTRY":
            labels = [e.get("label") for e in obs.elements if e.get("id") == "enter"]
            if (
                obs.status != "ok"
                or len(labels) != 1
                or (
                    self.phase == "world"
                    and (self.entry_label, labels[0]) != ("开始游戏", "点击进入")
                )
            ):
                return self.stop("未确认下一步登录入口，不重发")
            self.entry_label = labels[0]
            return self._click(obs, "world", "ENTER", "enter")
        if self.phase == "entry":
            if obs.scene == "NAMELESS_HONOR":
                return self._key(obs, "entry", "CLOSE_HONOR")
            if obs.scene == "PHONE":
                return self._click(obs, guide_phase, "OPEN_GUIDE", "guide")
            if obs.scene == "EQUIPPED_RELIC":
                return self._key(obs, "entry", "BACK_TO_CHARACTER")
            if obs.scene == "CHARACTER":
                return self._key(obs, guide_phase, "BACK_TO_GUIDE")
            if obs.scene in ("BUILD_PLAN", "DAILY_TRAINING", "ECHO_LIST", "GUIDE_CATEGORIES"):
                self.phase = guide_phase
            else:
                self.phase = "world"
        if self.phase == "world" and obs.scene == "WORLD":
            return self._key(obs, guide_phase, "OPEN_GUIDE", "f4")
        if self.phase in ("daily", "daily_tab"):
            if self.phase == "daily_tab" and obs.scene != "DAILY_TRAINING":
                return self.stop("未切换至每日实训")
            return self._daily(obs)
        if (
            self.phase in ("to_phone", "phone")
            and not self.trial
            and not complete(self.snapshot.get("daily", {}))
        ):
            return self.stop("未核实实训五档，禁止前往勋礼")
        if self.phase == "to_phone" and obs.scene == "WORLD":
            return self._key(obs, "phone", "OPEN_PHONE")
        if self.phase in ("to_phone", "phone") and obs.scene == "PHONE":
            if (
                not self.trial
                and obs.status == "ok"
                and obs.facts.get("honor_entry") == "not_listed"
                and not any(e.get("id") == "nameless_honor" for e in obs.elements)
            ):
                self.snapshot["honor_unlisted"] = True
                report = reward_report(self.snapshot)
                for name in ("battle_pass", "pass_rewards", "signin"):
                    if report.get(name) == "unchecked":
                        report[name] = "unverified"
                if "needs_calibration_open_signin" not in report["review"]:
                    report["review"].append("needs_calibration_open_signin")
                self.event("HONOR_UNLISTED", "本轮手机菜单未列出无名勋礼，保留待核对")
                return self._closing(obs)
            return self._click(obs, "honor", "OPEN_HONOR", "nameless_honor")
        if self.phase in ("honor", "missions", "rewards"):
            return self._honor(obs)
        if self.phase == "skip_panel" and obs.scene == "CHARACTER":
            return self._key(obs, "daily", "CLOSE_CHARACTER")
        if self.phase in ("select_stage", "echo_list"):
            return self._select_stage(obs)
        if self.phase in ("events", "event_detail", "signin_result", "signin_return"):
            return self._travel_log(obs)
        if self.phase in ("to_guide", "to_stage"):
            if self.snapshot.get("rewards", {}).get("pending"):
                return self.stop("奖励回执未决，禁止继续导航")
            phase = "build" if self.phase == "to_guide" else "select_stage"
            report = self.snapshot.get("rewards", {})
            check_event = (
                self.phase == "to_guide"
                and self.closing_build
                and self.snapshot.get("core_verified")
                and report.get("signin") in ("unverified", "unchecked")
                and not report.get("pending")
                and not self.snapshot.get("pending_battle")
                and not self.pending
                and not report.get("signin_evidence")
            )
            if obs.scene == "PHONE":
                if (
                    check_event
                    and sum(
                        e.get("id") == "events" and e.get("label") == "旅情事记"
                        for e in obs.elements
                    )
                    == 1
                ):
                    report["signin"] = "unverified"
                    report["signin_evidence"] = "phone_entry"
                    return self._click(obs, "events", "OPEN_EVENTS", "events")
                return self._click(obs, phase, "OPEN_GUIDE", "guide")
            if obs.scene == "WORLD":
                if check_event and not report.get("phone_requested"):
                    report["phone_requested"] = True
                    return self._key(obs, "to_guide", "OPEN_PHONE")
                return self._key(obs, phase, "OPEN_GUIDE", "f4")
        if self.phase in ("build", "build_tab", "panel", "panel_back", "equip", "return_build"):
            step = self._build(obs)
            if (
                step.intent == "REVIEW"
                and self.closing_build
                and self.snapshot.get("core_verified")
                and not self.pending
                and not self.snapshot.get("pending_battle")
                and not self.snapshot.get("rewards", {}).get("pending")
                and obs.scene in ("BUILD_PLAN", "CHARACTER", "EQUIPPED_RELIC")
                and any(
                    i.startswith("incomplete_") or i == "inconsistent_character_name"
                    for i in obs.issues
                )
            ):
                # Closing is read-only. Keep the diagnostic, not a new timestamp
                # or a partial replacement for the last verified build.
                self.snapshot["build_refresh"] = "unverified"
                from apps.learning import Finding, observe

                observe(
                    "build." + self.phase,
                    obs.frame,
                    obs.scene,
                    Finding("unreadable", "培养刷新未核实", "保留上次已核实的档案"),
                )
                incidents.record(self, obs, "build", "partial", reason=step.reason, unresolved=True)
                self.event("BUILD_PARTIAL", step.reason)
                return self.done()
            return step
        if self.phase == "verify_grid":
            battle = self.snapshot["pending_battle"]
            if (
                obs.scene != "BATTLE_RESULT"
                or obs.status != "ok"
                or obs.facts.get("success") is not True
                or obs.facts.get("power") != battle["after"]
                or obs.facts.get("runs") != battle["runs"]
                or obs.facts.get("gold_drops") != battle["gold_drops"]
                or obs.facts.get("marks") != self.deferred_marks
                or sum(e["id"] == "exit_stage" for e in obs.elements) != 1
            ):
                return self.stop("退出详情后结算批次、体力或原标记不符")
            battle.update(marks=self.deferred_marks, drops_status="deferred")
            self.snapshot["unresolved_drops"] = dict(
                stage=battle["stage"],
                status="deferred",
                reason="详情识别不全，剩余保留，已核对整批标记",
            )
            self.snapshot["battles"].append(self.snapshot.pop("pending_battle"))
            self.event("DROPS_DEFERRED", "详情识别不全，原标记未变，返回实训")
            return self._click(obs, "exited", "EXIT_STAGE", "exit_stage")
        if (
            self.phase == "drops"
            and obs.scene == "STAGE"
            and self.snapshot.get("resume_only")
            and self.snapshot.get("detail_origin")
        ):
            # The settlement and all preceding mark receipts were checked on resume.
            # Fresh stage evidence can only authorize leaving, never another run.
            battle = self.snapshot["pending_battle"]
            if (
                self.pending
                or self.snapshot.get("pending_action") not in ("NEXT_DROP", "OPEN_DROPS")
                or self.snapshot.get("rewards", {}).get("pending")
                or any(obs.facts.get(k) != battle[k] for k in ("stage", "origin", "difficulty"))
                or set(obs.issues) - {"power_unreadable"}
                or not verified_cost(
                    battle["before"], battle["after"], battle["payment"], battle["cost"]
                )
            ):
                return self.stop("离开结算后的关卡或扣费不一致")
            battle.update(drops_status="unknown", detail_origin=self.snapshot["detail_origin"])
            self.snapshot["battles"].append(self.snapshot.pop("pending_battle"))
            self.snapshot["unresolved_drops"] = dict(
                stage=battle["stage"], status="unknown", reason="已回原关卡，无法回读最终标记"
            )
            incidents.record(
                self,
                obs,
                "drops",
                "left_settlement",
                unresolved=True,
                reason=self.snapshot["unresolved_drops"]["reason"],
            )
            self.snapshot.pop("pending_action", None)
            self.phase = "exited"
            self.event("RECONCILED", "原结算与扣费已确认，最终标记未知，仅返回实训领奖")
        if self.phase in ("stage", "friend", "battle", "drops"):
            return self._battle(obs)
        if self.phase == "exited" and obs.scene == "STAGE":
            f = obs.facts
            if obs.facts.get("stage") != self.snapshot["battles"][-1]["stage"]:
                return self.stop("退出时关卡已变")
            verified = self.snapshot["battles"][-1].get("echo_after")
            if (
                verified is not None
                and f.get("remaining") is not None
                and f["remaining"] != verified
            ):
                return self.stop("周本退场时的剩余次数与结算不一致")
            if self.echo_expected is not None and f.get("remaining") is not None:
                if type(f["remaining"]) is not int or f["remaining"] != self.echo_expected:
                    return self.stop("周本结算次数未减少一次")
                self.echo_remaining, self.echo_expected = f["remaining"], None
            return self._key(obs, "after", "RETURN_WORLD")
        if self.phase in ("exited", "after") and obs.scene == "WORLD":
            self.final = True
            self.claims.clear()
            return self._key(obs, "daily", "RECHECK_DAILY", "f4")
        return self.stop("未预期的界面，停止操作")
