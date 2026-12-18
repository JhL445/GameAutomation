"""Bounded Star Rail daily route. One observed scene in, at most one command out."""

from __future__ import annotations

from datetime import datetime, timezone
from copy import deepcopy
import math
import re

from ext_intf.control import Command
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
        self.weekly_target = None
        self.no_progress = 0
        self.echo_remaining = self.echo_expected = None
        self.echo_stage = None
        self.scrolls = 0
        self.origin = "侵蚀隧洞"
        if trial and refresh_only:
            raise ValueError("更新培养时不能发起专项挑战。")
        self.refresh_only = refresh_only
        self.feedback_dir = feedback_dir
        self.trial, self.limit = trial, max_runs
        self.clock = now or (lambda: datetime.now(timezone.utc))
        self.day = game_day(self.clock())
        self.phase = "entry"
        self.final = False
        self.pending = None
        self.claims = set()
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
        self.network_retry = False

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
        probe = deepcopy(self)
        probe.feedback_dir = None
        if probe.drops is not None:
            probe.drops.feedback_dir = None
        step = probe.step(obs)
        return step.reason if step.intent == "REVIEW" else None

    def reenter(self):
        """Recovery never replays a click. Re-read the reward pages with the existing budget."""
        self.phase, self.pending = "entry", None
        self.expected_count = None
        self.network_retry = True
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
        activity = f["activity"]["current"]
        if (
            f["activity"]["track_end"] != 500
            or activity not in [0, *MILESTONES]
            or "uncertain_milestone" in obs.issues
        ):
            return self.stop("活跃度或奖励状态不明")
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
            for i, t in enumerate(f["tasks"]):
                progress = t["progress"] or {}
                if (
                    t["button"] == "领取"
                    and progress.get("target")
                    and progress.get("current") == progress["target"]
                    and t["reward_activity"] in MILESTONES
                ):
                    available.append((t["reward_activity"], -i))
            if available:
                reward, index = max(available)
                self.pending = ("task", min(activity + reward, 500))
                return self._click(obs, "daily", "CLAIM_TASK", f"claim_task_{-index}")
        # Batch the first milestones with the post-battle check when a challenge
        # is still needed. Claim partial rewards immediately on a claims-only pass.
        claims_only = self.build_first and (
            not self.limit or not self.strategy.get("stage") or not plan_runs(f, {})
        )
        if (activity == 500 or self.final or claims_only) and f.get("milestones_claimable"):
            self.pending = ("milestone", f["milestones_claimable"][0])
            return self._click(obs, "daily", "CLAIM_MILESTONES", f"milestone_{self.pending[1]}")
        if not self.final:
            self.snapshot["daily_before"] = f
        return self._key(obs, "to_phone", "CLOSE_DAILY")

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
        key = "battle_pass" if tab == "任务" else "pass_rewards"
        extra = self.snapshot.get("rewards")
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
        if self.final or self.build_first:
            daily = self.snapshot["daily"]
            if complete(daily) and self.echo_expected is None:
                return self._closing(obs) if self.planning else self.done()
            if self.planning and not self.planning.frozen:
                if self.snapshot.get("rewards", {}).get("pending"):
                    return self.stop("奖励未决，停止选本")
                try:
                    self.planning.freeze(self)
                except (ValueError, OSError) as exc:
                    return self.stop(f"养成方案未通过核验 · {exc}")
            if self.trial or self.snapshot.get("resume_only"):
                return self.stop("本轮结束，实训尚未全部核实，禁止重复挑战")
            count = completed_runs(self.snapshot["battles"])
            if count >= self.limit and self.echo_expected is None:
                return self.stop("本轮预算已用尽，每日尚未完成")
            # Only monotone counters are progress. Animated text and rollovers are not.
            progress = (
                daily["activity"]["current"],
                len(daily["milestones_claimed"]),
                sum((t.get("progress") or {}).get("current") or 0 for t in daily.get("tasks", [])),
                *(
                    (self.snapshot["missions"].get(k) or {}).get("current") or 0
                    for k in ("spent_daily", "spent_week")
                ),
            )
            if self.final and self.last_progress and count > self.progress_after:
                self.no_progress = (
                    0
                    if any(a > b for a, b in zip(progress, self.last_progress))
                    else self.no_progress + 1
                )
                if self.no_progress >= 2:
                    unit = (
                        "批"
                        if any(b.get("runs", 1) > 1 for b in self.snapshot["battles"][-2:])
                        else "场"
                    )
                    return self.stop(f"连续两{unit}无可核实进展，停止消耗")
            self.last_progress = progress
            self.progress_after = count
            missions = dict(self.snapshot["missions"])
            weekly = missions.get("spent_week") or {}
            if not count:
                self.weekly_target = weekly.get("target")
            elif weekly.get("target") != self.weekly_target:
                missions.pop("spent_week", None)
            need = plan_runs(daily, missions)
            if not need and self.echo_expected is None:
                return self.stop("没有可核实的体力或好友任务缺口")
            if not self.strategy.get("stage"):
                return self.stop("缺少可执行的副本方案，已完成可核实的领取")
            self.runs = min(self.limit, count + need)
            self.snapshot.update(planned_runs=self.runs, run_limit=self.limit)
            self.scrolls = 0
            return self._key(obs, "to_stage", "CLOSE_HONOR")
        planned = 1 if self.trial else plan_runs(self.snapshot["daily"], self.snapshot["missions"])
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
        if obs.scene == "ECHO_LIST":
            self.phase = "build"
            return self._back_to_build(obs)
        return self._key(obs, "to_guide", "CLOSE_HONOR")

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

    def _back_to_build(self, obs):
        ids = {e["id"] for e in obs.elements}
        phase = "build_tab" if self.phase in ("build", "build_tab") else "select_stage"
        if "back_build" in ids:
            return self._click(obs, phase, "BACK_BUILD", "back_build")
        if self.scrolls < 10 and "category_list" in ids:
            self.scrolls += 1
            return Step("BACK_BUILD", Command.for_frame(obs.frame, "guide_up"))
        return self.stop("未能返回培养页")

    def _select_stage(self, obs):
        f = obs.facts
        ids = {e["id"] for e in obs.elements}
        if obs.scene == "DAILY_TRAINING" and self.phase == "select_stage":
            return self._click(obs, "select_stage", "OPEN_BUILD", "build_tab")
        if obs.scene in ("GUIDE_CATEGORIES", "ECHO_LIST") and (
            self.echo_remaining == 0
            or self.day.weekday() != 0
            or self.strategy.get("needs_echo") is None
        ):
            return self._back_to_build(obs)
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
                if complete(self.snapshot["daily"]):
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
            self.day.weekday() == 0
            and self.echo_remaining != 0
            and self.strategy.get("needs_echo") is not None
        ):
            if "echo_tab" in ids:
                return self._click(obs, "echo_list", "ECHO_LIST", "echo_tab")
            if self.scrolls < 5 and "category_list" in ids:
                self.scrolls += 1
                return Step("FIND_ECHO", Command.for_frame(obs.frame, "guide_down"))
            return self.stop("未在已核实的列表内找到历战余响")
        self.origin = "侵蚀隧洞"
        return self._click(obs, "stage", "OPEN_CAVERN", "cavern")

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
            target = remaining if self.batch_cavern and self.origin == "侵蚀隧洞" else 1
            selected = f.get("runs")
            if not stage_matches(expected, obs, self.origin, selected):
                return self.stop("副本、难度、挑战次数或总费用未通过检查")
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
            self.snapshot["decisions"].append(
                {
                    "index": done + 1,
                    "runs": target,
                    "stage": f["stage"],
                    "difficulty": f["difficulty"],
                    "cost": f["cost"],
                    "reason": "周一历战余响" if self.origin == ECHO else "补足实训或勋礼任务缺口",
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
            if (
                obs.scene != "BATTLE_RESULT"
                or not f.get("success")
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
            if self.origin == ECHO:
                self.echo_expected = battle["echo_before"] - 1
            self.drops = ReviewDrops(
                self.strategy,
                target=self.strategy["target"],
                origin=self.origin,
                feedback_dir=self.feedback_dir,
            )
            self.phase = "drops"
        part = self.drops.step(obs)
        battle["decisions"] = [d["decision"] for d in self.drops.history]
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

    def _step(self, obs):
        if game_day(self.clock()) != self.day:
            return self.stop("游戏日已变化，请重新检查任务")
        if obs.scene == "RELIC_BAG_FULL":
            self.event("RELIC_BAG_FULL", "遗器背包已满，请手动清理。未分解或继续消耗")
            return self.stop("遗器背包已满，请手动清理")
        if obs.scene == "NETWORK_ERROR" or (
            obs.scene == "LOGIN_NETWORK_ERROR" and self.phase not in ("entry", "world")
        ):
            if obs.status == "ok" and obs.facts.get("network_verified") is True:
                return Step("NETWORK_FAILURE", reason="游戏报告网络中断")
            return self.stop("网络提示未核实")
        if (
            obs.scene == "LOGIN_NETWORK_ERROR"
            and self.phase in ("entry", "world")
            and obs.status == "ok"
            and obs.facts.get("error_code") == "1001_0"
        ):
            if self.network_retry:
                if self.build_first:
                    return Step("NETWORK_FAILURE", reason="网络错误 1001_0 再次出现")
                return self.stop("网络错误 1001_0 再次出现，停止重试")
            self.network_retry = True
            self.snapshot["network_retry"] = "1001_0"
            return self._click(obs, "entry", "ACK_NETWORK", "network_ack")
        guide_phase = "build" if self.inspect_build else "daily"
        if self.phase == "entry":
            if obs.scene == "NAMELESS_HONOR":
                return self._key(obs, "entry", "CLOSE_HONOR")
            if obs.scene == "PHONE":
                return self._click(obs, guide_phase, "OPEN_GUIDE", "guide")
            if obs.scene == "ENTRY":
                return self._click(obs, "world", "ENTER", "enter")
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
        if self.phase == "to_phone" and obs.scene == "WORLD":
            return self._key(obs, "phone", "OPEN_PHONE")
        if self.phase in ("to_phone", "phone") and obs.scene == "PHONE":
            return self._click(obs, "honor", "OPEN_HONOR", "nameless_honor")
        if self.phase in ("honor", "missions", "rewards"):
            return self._honor(obs)
        if self.phase == "skip_panel" and obs.scene == "CHARACTER":
            return self._key(obs, "daily", "CLOSE_CHARACTER")
        if self.phase in ("select_stage", "echo_list"):
            return self._select_stage(obs)
        if self.phase in ("to_guide", "to_stage"):
            phase = "build" if self.phase == "to_guide" else "select_stage"
            if obs.scene == "PHONE":
                return self._click(obs, phase, "OPEN_GUIDE", "guide")
            if obs.scene == "WORLD":
                return self._key(obs, phase, "OPEN_GUIDE", "f4")
        if self.phase in ("build", "build_tab", "panel", "panel_back", "equip", "return_build"):
            return self._build(obs)
        if self.phase in ("stage", "friend", "battle", "drops"):
            return self._battle(obs)
        if self.phase == "exited" and obs.scene == "STAGE":
            f = obs.facts
            if obs.facts.get("stage") != self.snapshot["battles"][-1]["stage"]:
                return self.stop("退出时关卡已变")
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
