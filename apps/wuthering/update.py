"""Resource updates and one supervised bulletin dismissal before login."""

from datetime import datetime, timedelta, timezone
from time import monotonic

from apps.state_watch import Streak
from ext_intf import LaunchError
from ext_intf.control import Command
from visual_processing.games.wuthering_entry import (
    maintenance_prompt,
    notice_title,
    progress,
    restart_prompt,
)

SERVER = timezone(timedelta(hours=8))


def maintenance_window(period, now):
    """Compare server times. A local calendar day can differ by one from UTC+8."""
    month, day, sh, sm, eh, em = period
    if now.tzinfo is None:
        raise ValueError("Current time must be timezone-aware")
    now = now.astimezone(SERVER)
    try:
        start = datetime(now.year, month, day, sh, sm, tzinfo=SERVER)
        end = datetime(now.year, month, day, eh, em, tzinfo=SERVER)
    except ValueError:
        return None
    if start <= now < end:
        return end
    return None


def confirm_maintenance(camera, controller, supervisor, trace, owner, guard):
    """Give the reviewer one bounded dismissal. Never send Enter or a login click here."""

    def sample():
        guard()
        frame = camera.read()
        win = frame.window
        if (
            frame.origin != "WGC"
            or not frame.input_ready
            or not win.is_foreground
            or win.game != "wuthering"
            or win.window_mode != "fullscreen_like"
            or (win.pid, win.hwnd, win.process_started) != owner
        ):
            raise LaunchError("UNSAFE_WINDOW", "维护公告窗口发生变化")
        trace.record(frame)
        return frame, maintenance_prompt(frame.pixels)

    def pair():
        first, left = sample()
        second, right = sample()
        if (
            not left
            or left != right
            or not 0 < second.captured_ns - first.captured_ns < 1_300_000_000
            or first.session_id != second.session_id
            or first.frame_id + 1 != second.frame_id
        ):
            raise LaunchError("ENTRY_REVIEW", "维护公告未稳定")
        return second, right

    frame, prompt = pair()
    now = datetime.now(SERVER)
    until = maintenance_window(prompt[0], now)
    if not until:
        raise LaunchError("ENTRY_REVIEW", "当前时间不在已核实维护时段")
    supervisor.context.update(maintenance_until=until.isoformat(), notice_closed=False)
    review = supervisor.window("A2.monthly")
    detail = (
        f"服务器当前时间 {now.isoformat(timespec='seconds')}，维护中。"
        "若确认为单纯维护通知，recover + MAINTENANCE_NOTICE 表示点击一次确认关闭公告，"
        "随后暂停连接至维护结束。wait 只等待。禁止切服、切换账号或重启。"
    )
    trace.append("server_maintenance", until=until.isoformat(), server_time=now.isoformat())
    from apps.incidents import begin

    incident = begin(
        supervisor.incidents,
        "A2.monthly",
        frame,
        "MAINTENANCE_NOTICE",
        "maintenance",
        "server_notice",
        startup=True,
        pending=False,
    )
    accepted = review.ask(
        frame,
        "timeout",
        scene="MAINTENANCE_NOTICE",
        incident=incident,
        targets={"recover": {"MAINTENANCE_NOTICE"}},
        expected={"ENTRY"},
        issues=(detail,),
        level="L3",
        trace=trace,
    )
    if not accepted or not review.gate.accepted or review.gate.result.get("choice") != "recover":
        review.unresolved()
        raise LaunchError("ENTRY_REVIEW", "未选择确认公告")
    fresh, proof = pair()
    if (
        proof != prompt
        or not review.fresh(fresh)
        or monotonic() - review.start > 25
        or datetime.now(SERVER) >= until
    ):
        raise LaunchError("ENTRY_REVIEW", "维护公告已变化")
    guard()
    trace.send(
        controller, Command.for_frame(fresh, "click_element", proof[1]), "close_maintenance_notice"
    )
    for _ in range(14):
        after, visible = sample()
        if not visible and after.captured_ns > trace.receipt.completed_ns + 750_000_000:
            from visual_processing.games.menu_ocr import for_image

            def returned(f):
                return for_image(f.pixels).line("entry", (873, 982, 1050, 1040)) == "点击连接"

            second, still_visible = sample()
            if not still_visible and returned(after) and returned(second):
                trace.append("notice_closed", until=until.isoformat())
                supervisor.context.update(notice_closed=True)
                supervisor.changed()
                return until
    raise LaunchError("ENTRY_REVIEW", "公告关闭未核实，禁止重发")


class DownloadClock:
    """Only increasing byte counts on the same package earn another wait."""

    def __init__(self):
        self.start = None
        self.changed = None
        self.total = None
        self.high = -1
        self.bucket = -1

    def observe(self, reading, now):
        if not reading:
            return None
        done, total = reading["done"], reading["total"]
        if self.start is None:
            self.start = self.changed = now
            self.total = total
        if now - self.start >= 3600 or now - self.changed >= 180:
            return "stalled"
        if total != self.total or done <= self.high:
            return "waiting"
        self.changed, self.high = now, done
        bucket = 4 * done // total
        if bucket > self.bucket:
            self.bucket = bucket
            return "milestone"
        return "progress"


class UpdateGate:
    """A download is read-only even in the background. Each input needs a fresh foreground pair."""

    def __init__(self, entry):
        self.entry = entry
        self.clock = DownloadClock()
        self.phase = "DOWNLOADING"
        self.probe_at = 0
        self.active = False
        self.approved = None
        self.attempted = False
        self.closed = False
        self.focused = False
        self.proof = Streak()
        self.dismissal = None

    def check(self, frame, controller, guard):
        now = monotonic()
        if self.entry.sent or not frame.input_ready:
            return None
        if self.dismissal:
            from ext_intf.feedback import validate_after

            receipt, basis = self.dismissal
            validate_after(receipt, basis, frame)
            if frame.captured_ns - receipt.completed_ns < 750_000_000:
                return "wait"
            self.dismissal = None
        if now < self.probe_at:
            return "wait" if self.active else None
        reading = progress(frame.pixels)
        if (
            reading
            and reading["done"] == reading["total"]
            and frame.window.is_foreground
            and restart_prompt(frame.pixels)
        ):
            self.entry.capture(frame, "UPDATE_RESTART")
            review = self.entry.owner.window("A2.entry")
            review.ask(
                frame,
                "timeout",
                scene="UPDATE_RESTART",
                expected={"ENTRY"},
                startup=True,
                issues=("更新完成，请判断是否需要重启。",),
                level="L3",
                trace=self.entry.trace,
            )
            review.unresolved()
            raise LaunchError("ENTRY_REVIEW", "已下载完成，等待核实重启")
        if (
            reading
            and reading.get("phase") == "COMPILING_SHADERS"
            and self.phase != reading["phase"]
        ):
            self.clock = DownloadClock()
            self.phase = reading["phase"]
        state = self.clock.observe(reading, now)
        self.active = bool(state)
        if state:
            self.probe_at = now + 2
            self.entry.run.clear()
            if state in ("milestone", "stalled"):
                self.entry.capture(frame, self.phase)
                if self.entry.trace:
                    self.entry.trace.append("resource_download", state=state, **reading)
                self.entry.owner.record("A2.entry", self.phase, reading["label"])
                self.entry.owner.context["resource_download"] = dict(
                    reading, state=state, elapsed_s=round(now - self.clock.start)
                )
                self.entry.owner.changed()
            if state == "stalled":
                return "stalled"
            return "extend" if state in ("progress", "milestone") else "wait"
        self.probe_at = now + 0.75
        if self.closed:
            return None
        title = notice_title(frame.pixels)
        if not title:
            self.proof.clear()
            self.approved = None
            return None
        self.probe_at = now
        self.entry.run.clear()
        self.proof.push(frame, title)
        if self.proof.count < 2:
            return "wait"
        if not frame.window.is_foreground:
            self.proof.clear()
            self.approved = None
            if self.focused:
                raise LaunchError("NOT_FOREGROUND", "公告复核期间失去焦点")
            self.focused = True
            guard()
            controller.request_foreground(frame)
            return "wait"
        if not self.attempted:
            self.entry.capture(frame, "ANNOUNCEMENT")
            if self.proof.count < 3:
                return "wait"
            self.attempted = True
            review = self.entry.owner.window("A2.entry")
            if not review.ask(
                frame,
                "unknown",
                attempts=self.proof.count,
                scene="ANNOUNCEMENT",
                expected={"ENTRY", "DOWNLOADING"},
                startup=True,
                targets={"recover": {"ANNOUNCEMENT"}},
                level="L3",
                trace=self.entry.trace,
            ):
                review.unresolved()
                raise LaunchError("ENTRY_REVIEW", "公告待复核")
            if review.gate.result.get("choice") == "recover" and review.gate.accepted:
                self.approved = (title, review)
            self.proof.clear()
            return "wait"
        if not self.approved:
            return "wait"
        expected, review = self.approved
        if expected != title or not review.fresh(frame) or now - review.start > 25:
            self.approved = None
            return "wait"
        guard()
        self.closed = True
        self.entry.capture(frame, "ANNOUNCEMENT")
        if not self.entry.trace:
            raise LaunchError("ENTRY_REVIEW", "未记录公告依据帧")
        receipt = self.entry.trace.send(
            controller, Command.for_frame(frame, "escape"), "dismiss_announcement"
        )
        self.dismissal = receipt, frame
        self.entry.arm("A2.entry")
        return "wait"
