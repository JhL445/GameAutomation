"""Local state machines. Only observed elements can become one-frame commands."""

from __future__ import annotations

from dataclasses import dataclass

from ext_intf.control import Command
from . import FEEDBACK, decide


@dataclass(frozen=True)
class Step:
    intent: str
    command: Command | None = None
    reason: str = ""
    item_decision: str | None = None


class Task:
    def __init__(self):
        self.finished = False

    def stop(self, reason):
        self.finished = True
        return Step("REVIEW", reason=reason)

    def done(self):
        self.finished = True
        return Step("COMPLETE")

    def click(self, obs, intent, key, item_decision=None):
        boxes = [e["box_client"] for e in obs.elements if e["id"] == key]
        if len(boxes) != 1:
            return self.stop("未找到唯一的目标元素")
        return Step(
            intent,
            Command.for_frame(obs.frame, "click_element", boxes[0]),
            item_decision=item_decision,
        )

    def step(self, obs):
        if self.finished:
            return self.stop("本轮任务已经结束")
        if obs.frame.window.game != "starrail" or obs.detail != "full":
            return self.stop("需要完整的星铁观测")
        return self._step(obs)


class FriendSupport(Task):
    """Open support, select one verified swap, confirm the same four members."""

    def __init__(self):
        super().__init__()
        self.phase = "team"
        self.members = self.row = self.slot = self.team = None
        self.fallback = False
        self.portrait = None
        self.verified_swap_row = None
        self.selected_slot = None

    def _step(self, obs):
        facts = obs.facts
        members = facts.get("members", [])
        if self.phase == "vacant":
            if (
                obs.scene != "SUPPORT"
                or obs.status != "ok"
                or facts.get("empty_slot") != 4
                or members != [*self.members[:3], None]
                or facts.get("support") is not False
                or facts.get("message") == "队伍角色已满"
                or facts.get("selected_row")
                or self.row not in facts.get("friend_rows", [])
                or facts.get("first_friend_portrait") != self.portrait
            ):
                return self.stop("替补支援前未确认末位空缺、好友或前三人，停止调整")
            self.phase = "replacement"
            return self.click(obs, "PICK_FRIEND", f"friend_{self.row}")
        if (
            obs.status != "ok"
            or len(members) != 4
            or not all(members)
            or len(set(members)) != 4
            or facts.get("message") == "队伍角色已满"
        ):
            return self.stop("队伍信息不完整或操作被拒绝，不移除队员")
        if self.phase == "team":
            if obs.scene not in ("TEAM", "SUPPORT") or facts.get("support") is not False:
                return self.stop("请核实初始编队及现有支援")
            self.members, self.team = list(members), facts.get("team")
            self.phase = "choose"
            if obs.scene == "TEAM":
                return self.click(obs, "OPEN_SUPPORT", "open_support")
        if self.phase == "replacement":
            if (
                obs.scene != "SUPPORT"
                or members[:3] != self.members[:3]
                or facts.get("support_slot") != 4
                or facts.get("selected_row") != self.row
                or facts.get("first_friend_portrait") != self.portrait
            ):
                return self.stop("替补好友、选中行或前三人不匹配")
            self.members, self.phase = list(members), "confirm"
        if members != self.members:
            return self.stop("队员或站位发生变化")
        if self.phase == "choose":
            if (
                obs.scene != "SUPPORT"
                or facts.get("support") is not False
                or facts.get("selected_row")
            ):
                return self.stop("支援列表不明确")
            candidates = sorted(set(facts.get("swap_rows", [])) & set(facts.get("friend_rows", [])))
            if not candidates:
                friends = facts.get("friend_rows") or []
                if (
                    not friends
                    or facts.get("swap_rows") != []
                    or not facts.get("first_friend_portrait")
                    or facts.get("support") is not False
                    or facts.get("empty_slot")
                ):
                    return self.stop("未找到可核实的好友或末位，保留编队")
                self.row = min(friends)
                if not any(e["id"] == f"friend_{self.row}" for e in obs.elements):
                    return self.stop("首位好友不可选，保留编队")
                self.fallback, self.phase = True, "vacant"
                self.portrait = facts["first_friend_portrait"]
                return self.click(obs, "VACATE_LAST", "remove_last")
            self.row = candidates[0]
            self.verified_swap_row = self.row
            self.phase = "confirm"
            return self.click(obs, "SWAP_FRIEND", f"swap_{self.row}")
        slot = facts.get("support_slot")
        if (
            facts.get("support") is not True
            or type(slot) is not int
            or not 1 <= slot <= 4
            or facts.get("support_name") != members[slot - 1]
        ):
            return self.stop("未确认同名支援")
        if self.phase == "confirm":
            # The selected row highlights and may obscure 好友. Its identity
            # was already verified alongside the swap icon before clicking.
            prior_swap = (
                not self.fallback
                and self.verified_swap_row == self.row
                and type(self.row) is int
                and self.row not in facts.get("swap_rows", [])
            )
            if (
                obs.scene != "SUPPORT"
                or facts.get("selected_row") != self.row
                or self.selected_slot is not None
                and slot != self.selected_slot
                or (self.row not in facts.get("friend_rows", []) and not prior_swap)
            ):
                return self.stop("支援行与选择不符")
            self.slot = slot
            self.phase = "verify"
            return self.click(obs, "CONFIRM_SWAP", "confirm")
        if (
            obs.scene != "TEAM"
            or self.slot != slot
            or self.team is not None
            and facts.get("team") != self.team
        ):
            return self.stop("回到队伍后未验证支援")
        return self.done()


def _identity(facts):
    return tuple(
        facts.get(k) for k in ("set", "slot", "stars", "level", "main", "substats", "active_lines")
    )


class ReviewDrops(Task):
    """Start on a verified new result screen. Never iterate beyond the gold grid."""

    def __init__(self, strategy, *, target, origin, feedback_dir=FEEDBACK):
        super().__init__()
        self.strategy, self.target, self.origin = strategy, target, origin
        self.feedback_dir = feedback_dir
        self.phase = "result"
        self.history = []
        self.audit = []
        self.expected = []
        self.previous = None

    def _advance(self, obs, classification=None):
        self.phase = "item"
        if len(self.history) == len(self.expected):
            self.phase = "verify"
            return Step(
                "CLOSE_DROPS", Command.for_frame(obs.frame, "escape"), item_decision=classification
            )
        return self.click(obs, "NEXT_DROP", "next", classification)

    def _step(self, obs):
        f = obs.facts
        if self.phase in ("result", "verify"):
            if (
                obs.scene != "BATTLE_RESULT"
                or obs.status != "ok"
                or f.get("success") is not True
                or not f.get("marks")
                or f.get("gold_drops") != len(f["marks"])
            ):
                return self.stop("结算页或五星掉落范围未确认")
            if self.phase == "verify":
                if f["marks"] != self.expected:
                    return self.stop("结算页标记与逐件核对结果不一致")
                return self.done()
            if (
                self.origin not in ("侵蚀隧洞", "历战余响", "饰品提取")
                or not self.target
                or self.strategy.get("target") != self.target
                or any(mark != "none" for mark in f["marks"])
            ):
                return self.stop("需确认来源、培养目标和未处理的新结算批次")
            self.expected = list(f["marks"])
            self.phase = "item"
            return self.click(obs, "OPEN_DROPS", "first_drop")
        if obs.scene != "RELIC":
            return self.stop("未确认新遗器详情面板")
        current = _identity(f)
        if self.phase == "marked":
            if current != self.previous or f.get("mark") != self.expected[len(self.history) - 1]:
                return self.stop("标记结果与当前遗器不符")
            self.audit[-1].update(mark_after=f["mark"], receipt_frame=obs.frame.frame_id)
            return self._advance(obs)
        if self.previous == current:
            return self.stop("无法确认已翻到下一件，停止重试")
        self.previous = current
        report = decide(
            dict(
                kind="relic",
                strategy=self.strategy,
                view=dict(
                    target=self.target,
                    origin=self.origin,
                    set_verified=f.get("set_verified"),
                    new_drop=True,
                    relic=f,
                    session_id=obs.frame.session_id,
                    frame_id=obs.frame.frame_id,
                ),
            ),
            feedback_dir=self.feedback_dir,
        )
        if f.get("mark") != "none":
            return self.stop("物品标记与结算页不符")
        decision = report["decision"]
        self.history.append(report)
        self.audit.append(
            dict(
                frame=obs.frame.frame_id,
                item=dict(f),
                decision=decision,
                reason=report.get("feedback") or report.get("reason"),
                hits=report.get("hits"),
                mark_after=f["mark"] if decision == "KEEP" else None,
            )
        )
        if decision == "KEEP":
            return self._advance(obs, decision)
        main_excluded = (
            decision == "MARK_DISCARD"
            and report.get("reason") in ("excluded_main", "known_type_unmatched")
            and obs.issues == ["incomplete_substats"]
        )
        if (obs.status != "ok" and not main_excluded) or decision not in (
            "MARK_DISCARD",
            "MARK_LOCK",
        ):
            return self.stop("遗器观测或策略未核实")
        key = "lock" if decision == "MARK_LOCK" else "discard"
        self.expected[len(self.history) - 1] = key
        self.phase = "marked"
        return self.click(obs, decision, key, decision)
