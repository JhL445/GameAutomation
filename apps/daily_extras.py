"""Bounded free rewards detours. Only the active daily owner can supply input."""

from __future__ import annotations

from datetime import datetime, timezone
import re
import time
from uuid import uuid4

from apps.agent_recovery import SCOPE
from apps.ext_control import command_for, unchanged, valid_command
from apps.growth import atomic
from apps.recheck_calendar import lines_on, text_page
from apps.recheck_scope import game_day
from dataset_paths import DATASET
from ext_intf import LaunchError
from ext_intf.control import Command
from ext_intf.reference import model_view
from visual_processing.demonstration import Trace

MAIL = {"邮件", "邮箱", "我的邮件", "收件箱", "邮件列表", "邮件箱", "系统邮件"}
ALL = {"全部领取", "一键领取", "领取全部", "领取所有", "一键收取", "全部收取"}
EMPTY = (
    "全部邮件的附件已经领取完毕",
    "暂无邮件",
    "没有邮件",
    "邮箱空空",
    "暂无可领取",
    "暂无可领",
    "没有可领取",
    "无可领取",
    "没有可以领取",
)
OBTAIN = ("获得物品", "获得奖励", "获得道具", "恭喜获得", "获得以下物品", "奖励领取成功")
ACK = {"确认", "确定", "点击空白区域关闭", "点击空白处关闭", "点击空白区域继续", "点击空白处继续"}
SAFETY = re.compile(
    "确认删除|全部删除吗|是否删除|是否购买|是否消耗|确认购买|确认支付|补签需|充值|前往网页|确认兑换"
)
WORLD = {"WORLD", "DOOR"}
PHASE = {
    "starrail": "events",
    "wuthering": "B1.events",
    "genshin": "signin",
    "nte": "signin",
    "zzz": "daily.WORLD",
}


def classify(lines, task, submitted=False):
    """Interpret labels only as UI. No arbitrary body text, URLs or coordinates."""
    items = [("".join(x.text.split()), tuple(x.box_client)) for x in lines]
    if any(SAFETY.search(t) for t, _ in items):
        return "BLOCKED", None
    if submitted and any(t in OBTAIN for t, _ in items):
        hits = [b for t, b in items if t in ACK and b[1] > 500]
        if len(hits) == 1:
            return "ACK", hits[0]
        return "RECEIVED", None
    if task == "signin":
        page = text_page("zzz", lines)
        if page.kind == "claimed":
            return "SIGNIN_DONE", None
        if page.kind == "claimable" and not submitted:
            return "SIGNIN_CLAIM", page.box
        return "UNKNOWN", None
    candidates = [b for t, b in items if t in MAIL]
    header = any(b[1] < 230 for b in candidates)
    buttons = [b for t, b in items if t in ALL and b[1] > 650]
    if header and any(any(x in t for x in EMPTY) for t, _ in items):
        return "MAIL_EMPTY", None
    if header and len(buttons) == 1 and not submitted:
        return "MAIL_ALL", buttons[0]
    if not submitted and not buttons and len(candidates) == 1 and not header:
        return "MAIL_ENTRY", candidates[0]
    return "UNKNOWN", None


def instructions(task, lookup, submitted):
    if submitted:
        if task == "mail":
            return (
                "已尝试全部领取，不再领。获得弹窗 control/ACK 点确认。明确到账 observe/CLAIMED，"
                "灰色、空或暂无可领 observe/MAIL_EMPTY，无法判断 observe/UNCERTAIN。"
            )
        return (
            "刚才已点过领取，不再领。获得物品弹窗可 control/ACK 点关闭或确认。"
            "已领或暂无可领 observe/CLAIMED，未能核实 observe/UNCERTAIN。"
        )
    if task == "signin":
        intro = (
            "先用 WebSearch 或 WebFetch 查询当期国服游戏内登录赠礼准确名称、日期和公告来源，"
            "reason 写「全名」与来源域名。只查公开信息。找不到公告仍核对画面，注明未核实。"
            if lookup
            else "沿用本轮查名，不重复搜索。"
        )
        return intro + (
            "这是绝区零大世界按字母 O 打开的福利页。只找游戏内免费签到或累计登录。"
            "control/SIGNIN_TAB 点对应页签，control/SIGNIN_CLAIM 点明确免费当日签到领取。"
            "已领 observe/SIGNIN_DONE，没有 observe/NO_SIGNIN，不明确 observe/UNCERTAIN。"
        )
    return (
        "当前目标仅游戏内邮件。control/MAIL_MENU 点更多等导航，control/MAIL_ENTRY 点信封或邮箱入口，"
        "control/MAIL_ALL 仅在邮箱点全部领取。空、灰色不可领或已领 observe/MAIL_EMPTY。"
        "不点单封、删除、跳转或链接，不读取或复述信件内容。无法定位 observe/UNCERTAIN。"
    )


class Visit:
    """An optional SM inside the owned game. All reads come from its existing VI."""

    def __init__(self, game, read, ctrl, advisor, guard, report, save, anchor):
        self.game, self.read, self.ctrl, self.advisor = game, read, ctrl, advisor
        self.guard, self.report, self.save = guard, report, save
        self.anchor = anchor
        self.day = game_day(game, datetime.now(timezone.utc))
        self.folder = DATASET / game / "extras" / uuid4().hex
        self.log = dict(day=self.day, trace=self.folder.name, events=[])
        self.after = anchor.captured_ns
        self.target = WORLD
        self.ocr = None
        self.handoff = None

    def persist(self):
        self.report["extras"] = self.log
        atomic(self.folder / "summary.json", self.log)
        self.save()

    def validate(self, f):
        self.guard()
        a, w = self.anchor.window, f.window
        if (
            self.day != game_day(self.game, datetime.now(timezone.utc))
            or f.origin != "WGC"
            or self.game != w.game
            or f.session_id != self.anchor.session_id
            or (w.hwnd, w.pid, w.process_started, w.display_key)
            != (a.hwnd, a.pid, a.process_started, a.display_key)
            or not w.is_foreground
            or w.is_minimized
            or not model_view(f)
        ):
            raise LaunchError("EXTRAS_OWNER", "免费奖励检查时窗口或游戏日已变化")

    def pair(self):
        last = None
        deadline = time.monotonic() + 14
        while time.monotonic() < deadline:
            self.guard()
            frame, scene = self.read()
            self.validate(frame)
            if not frame.input_ready or frame.captured_ns <= self.after:
                continue
            home = scene in self.target
            if (
                last
                and last[1] == home
                and frame.frame_id > last[0].frame_id
                and 0 < frame.captured_ns - last[0].captured_ns < 3_500_000_000
            ):
                self.handoff = None
                if self.game == "wuthering" and scene in ("monthly_card", "monthly_received"):
                    if last[2] != scene:
                        last = frame, home, scene
                        continue
                    self.handoff = scene
                elif self.game == "wuthering" and last[2] in ("monthly_card", "monthly_received"):
                    last = frame, home, scene
                    continue
                return (last[0], frame), home
            last = frame, home, scene
        raise LaunchError("EXTRAS_TIMEOUT", "未取得稳定新帧")

    def trace(self, pair, purpose):
        trace = Trace(
            self.folder / f"{len(self.log['events']):03}-{purpose}", self.game, source="local"
        )
        for f in pair:
            trace.record(f)
        item = dict(task=self.task, step=purpose, frames=[f.frame_id for f in pair])
        self.log["events"].append(item)
        return trace, item

    def send(self, pair, purpose, command, *, settle_ns=850_000_000):
        f = pair[-1]
        self.validate(f)
        trace, row = self.trace(pair, purpose)
        if purpose in ("MAIL_ALL", "SIGNIN_CLAIM"):
            if self.submitted:
                raise LaunchError("EXTRAS_PENDING", "奖励操作未决")
            self.submitted = True
            self.log[self.task] = "submitted_unverified"
        self.persist()
        self.validate(f)
        receipt = trace.send(self.ctrl, command, purpose)
        if (
            receipt.state != "SENT"
            or receipt.session_id != f.session_id
            or receipt.frame_id != f.frame_id
        ):
            raise LaunchError("EXTRAS_RECEIPT", "未核对免费操作回执")
        row["sent"] = receipt.frame_id
        self.after = receipt.completed_ns + settle_ns
        self.persist()

    def ask(self, pair, lookup=False):
        if not self.advisor:
            return {}
        frame = pair[-1]
        issue = (
            "daily_inbox"
            if self.task == "mail"
            else ("zzz_benefits_lookup" if lookup else "zzz_benefits")
        )
        trace, row = self.trace(pair, issue)
        info = dict(
            goal=instructions(self.task, lookup, self.submitted),
            game_day=self.day,
            previous=[e["step"] for e in self.log["events"] if e.get("sent")][-3:],
        )
        if len(self.log["events"]) >= 2 and self.log["events"][-2]["step"] == "changed":
            info["delivery"] = "not_sent: 上次画面变化，未点击。请核对新帧。"
        if self.task == "signin" and self.log.get("lookup"):
            info["lookup"] = self.log["lookup"]
        control = dict(
            scope=SCOPE,
            owned=False,
            episode=self.folder.name + str(frame.frame_id),
            allowed=["control", "observe", "hold"],
            control_intf=["click_element"],
            expected=["WORLD"],
            state=PHASE[self.game],
            observed=issue.upper(),
            level="L3",
            detail=info,
        )
        reply = (
            self.advisor.review(
                self.game, PHASE[self.game], "unknown", 1, 1, frame, issues=[issue], control=control
            )
            or {}
        )
        row.update(
            choice=reply.get("choice"),
            scene=reply.get("scene"),
            request=reply.get("id"),
            reason=str(reply.get("reason", ""))[:240],
        )
        if lookup:
            self.log["lookup"] = row["reason"]
        trace.append("review", **row)
        self.persist()
        self.after = time.perf_counter_ns()
        return reply

    def finish(self, pair, home):
        pair, home = self.pair()
        for index in range(4):
            if self.handoff:
                self.trace(pair, "return_" + self.handoff)
                self.persist()
                return
            if home:
                self.trace(pair, "returned")
                self.persist()
                return
            if index == 3:
                break
            self.send(pair, "back", Command.for_frame(pair[-1], "escape"))
            pair, home = self.pair()
        raise LaunchError("EXTRAS_RETURN", "未确认返回日常入口")

    def local(self, pair):
        from visual_processing import WindowsOCR

        if self.game == "zzz" and self.submitted:
            from visual_processing.games.zzz_extras import received

            if all(received(f.pixels) for f in pair):
                return "ACK", (912, 710, 1016, 749)
        if self.task == "signin":
            from apps.recheck_calendar import zzz_calendar

            first, second = [zzz_calendar(f.pixels) for f in pair]
            if first == second:
                if second.kind == "claimed":
                    return "SIGNIN_DONE", None
                if second.kind == "claimable" and not self.submitted:
                    return "SIGNIN_CLAIM", second.box
        if self.task == "mail" and self.game == "zzz" and not self.submitted:
            from visual_processing.games.zzz_extras import mail_action, zzz_mail_entry

            a, b = [mail_action(f.pixels) for f in pair]
            if a or b:
                return b if a == b else ("UNKNOWN", None)
            a, b = [zzz_mail_entry(f.pixels) for f in pair]
            if a and a == b:
                return "MAIL_ENTRY", b
        self.ocr = self.ocr or WindowsOCR()
        votes = [classify(lines_on(f.pixels, self.ocr), self.task, self.submitted) for f in pair]
        if votes[0][0] == votes[1][0]:
            a, b = votes[0][1], votes[1][1]
            if (not a and not b) or (a and b and max(abs(x - y) for x, y in zip(a, b)) < 10):
                return votes[1]
        return "UNKNOWN", None

    def automatic_gift(self, page):
        """A post-login calendar interrupts the entry clock, not the F2 state."""
        from apps.recheck_calendar import zzz_calendar

        self.task, self.submitted = "signin", False
        pair, home = self.pair()
        if home or any(zzz_calendar(f.pixels) != page for f in pair):
            return False
        if page.kind == "claimable":
            self.send(pair, "SIGNIN_CLAIM", Command.for_frame(pair[-1], "click_element", page.box))
            pair, home = self.pair()
            if not home:
                scene, box = self.local(pair)
                if scene == "ACK":
                    self.send(pair, "ACK", Command.for_frame(pair[-1], "click_element", box))
                    self.log["signin"] = "claimed"
                    pair, home = self.pair()
        if not home:
            cards = [zzz_calendar(f.pixels) for f in pair]
            if all(
                p.kind == "claimed" and p.day == page.day and p.title == page.title for p in cards
            ):
                self.log["signin"] = "claimed" if self.submitted else "already_claimed"
                self.send(pair, "back", Command.for_frame(pair[-1], "escape"))
        self.trace(pair, "outcome")
        self.persist()
        return True

    def visit(self, task, *, from_phone=False):
        self.task, self.submitted = task, False
        self.target = {"PHONE"} if from_phone else WORLD
        self.log[task] = "unverified"
        pair, home = self.pair()
        if not home:
            self.trace(pair, "defer")
            self.persist()
            return False
        if not from_phone:
            op = "zzz_benefits" if task == "signin" else "escape"
            self.send(pair, op, Command.for_frame(pair[-1], op))
            pair, home = self.pair()
        used = set()
        reviewed = 0
        for n in range(7):
            if self.handoff or home and not (from_phone and n == 0):
                break
            lookup = task == "signin" and n == 0
            scene, box = self.local(pair)
            if scene == "BLOCKED":
                break
            if (lookup and self.advisor) or scene in ("UNKNOWN", "RECEIVED"):
                if reviewed >= 4:
                    break
                source = pair[-1]
                reply = self.ask(pair, lookup)
                reviewed += 1
                suggestion = reply.get("scene")
                if reply.get("choice") == "observe":
                    scene, box = suggestion, None
                elif reply.get("choice") == "control":
                    action = reply.get("command")
                    if not valid_command(self.game, action, ["click_element"]):
                        break
                    pair, home = self.pair()
                    if self.handoff or home and not (from_phone and n == 0):
                        break
                    if not all(
                        unchanged(
                            source.pixels,
                            x.pixels,
                            action,
                            zzz_signin=task == "signin" and suggestion == "SIGNIN_CLAIM",
                        )
                        for x in pair
                    ):
                        self.trace(pair, "changed")
                        continue
                    scene = suggestion
                    box = command_for(pair[-1], action).box_client
                elif scene not in ("SIGNIN_CLAIM", "SIGNIN_DONE"):
                    break
                elif scene == "SIGNIN_CLAIM":
                    pair, home = self.pair()
                    if home or self.local(pair) != (scene, box):
                        break
            terminal = (
                {"MAIL_EMPTY": "empty"}
                if task == "mail"
                else {"SIGNIN_DONE": "already_claimed", "NO_SIGNIN": "absent"}
            )
            if scene in terminal or (scene == "CLAIMED" and self.submitted):
                self.log[task] = (
                    "claimed"
                    if self.submitted and scene not in ("NO_SIGNIN", "MAIL_EMPTY")
                    else terminal.get(scene, "unverified")
                )
                break
            allowed = (
                {"ACK"}
                if self.submitted
                else {"MAIL_ENTRY", "MAIL_MENU", "MAIL_ALL"}
                if task == "mail"
                else {"SIGNIN_TAB", "SIGNIN_CLAIM"}
            )
            if not box or scene not in allowed or scene in used:
                break
            if scene == "MAIL_ENTRY" and "MAIL_ALL" in used:
                break
            used.add(scene)
            self.send(pair, scene, Command.for_frame(pair[-1], "click_element", box))
            pair, home = self.pair()
            if scene == "ACK":
                self.log[task] = "claimed"
                break
        self.trace(pair, "outcome")
        if task == "signin" and self.log[task] == "unverified" and not home:
            from apps.learning import event_outcome

            event_outcome("signin", pair[-1], "BENEFITS", status="unverified")
        if not self.handoff:
            self.finish(pair, home)
        return True
