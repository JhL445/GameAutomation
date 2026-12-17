"""One reviewed ZZZ patrol route. The launcher owns the instance and daily ledger."""

import time
from uuid import uuid4

from apps.combo_library import PATROL_TEAM
from ext_intf.reference import model_view, target_matches
from ext_intf import FrameCapture, LaunchError
from ext_intf.control import Command, InputController
from ext_intf.feedback import validate_after
from visual_processing.demonstration import Trace
from visual_processing.games.zzz_disc import PatrolMenus
from visual_processing.games.zzz_patrol import PatrolVision

from . import patrol
from .build import SUNBRINGER
from .daily import installed

COST = SUNBRINGER.cost
# 1920 x 1080 client coordinates from the approved b35–b68 trace.
BUTTONS = {
    "DAILY": (1166, 178),
    "TRAINING": (312, 602),
    "TRANSFER": (1148, 630),
    "STAGE": (1684, 1030),
    "TEAM": (1736, 1034),
    "AGAIN": (1352, 1034),
    "FINISH": (1692, 1032),
}


def verify_power(before, after, cost):
    """Allow one unit of natural regeneration across a short fight or a menu transition."""
    if not all(type(v) is int and v >= 0 for v in (before, after)) or (
        before < cost or after - (before - cost) not in (0, 1)
    ):
        raise LaunchError("UNVERIFIED_POWER", "巡防电量差额不符，保留现场并停止挑战")


class _Route:
    def __init__(self, profile, owner, root, version, guard, cam, ctrl):
        self.profile, self.owner, self.version = profile, owner, version
        self.guard, self.cam, self.ctrl = guard, cam, ctrl
        self.folder = root / "sweep" / uuid4().hex
        samples = root / "disc-calibration"
        self.pages = PatrolMenus(samples, version)
        self.model = PatrolVision(samples, reviewed_four=True)
        self.preceding = None
        self.seq = 0

    def wait(self, *allowed, timeout=12):
        """Observe the next menu twice. Never resubmit the preceding input."""
        self.seq += 1
        trace = Trace(
            self.folder / f"menu-{self.seq:02d}",
            "zzz",
            source="local",
            version=self.version,
        )
        deadline = time.monotonic() + timeout
        previous = None
        while time.monotonic() < deadline:
            self.guard()
            try:
                frame = self.cam.read()
            except LaunchError as exc:
                if exc.code != "FRAME_TIMEOUT":
                    raise
                previous = None
                continue
            w = frame.window
            if (
                frame.origin != "WGC"
                or w.game != "zzz"
                or not frame.input_ready
                or (w.pid, w.hwnd, w.process_started) != self.owner
                or not w.is_foreground
                or not target_matches(w, self.profile.monitor)
                or w.window_mode != "fullscreen_like"
                or not model_view(frame)
            ):
                raise LaunchError("UNSAFE_WINDOW", "巡防窗口、焦点或显示器已变化")
            if self.preceding:
                basis, receipt = self.preceding
                validate_after(receipt, basis, frame)
            trace.record(frame)
            reading = self.pages.read(frame.pixels, allowed)
            if reading is None:
                previous = None
                continue
            page, value = reading
            facts = {}
            if page in ("STAGE", "TEAM", "RESULT"):
                facts.update(power=value, cost=COST)
            if page == "LIST":
                facts.update(stage=SUNBRINGER.stage, row_y=value, cost=COST)
            trace.append("prediction", frame_id=frame.frame_id, scene="DISC_" + page, facts=facts)
            if previous:
                old, data = previous
                if (
                    data == reading
                    and frame.frame_id == old.frame_id + 1
                    and w.display_key == old.window.display_key
                    and 0 < frame.captured_ns - old.captured_ns < 1_000_000_000
                ):
                    self.preceding = None
                    return trace, frame, page, value
            previous = frame, reading
        raise LaunchError("UNVERIFIED", "未确认巡防界面或电量 " + "/".join(allowed))

    def click(self, view, button=None):
        trace, frame, page, value = view
        button = button or page
        if (page == "RESULT" and button not in ("AGAIN", "FINISH")) or (
            page != "RESULT" and page != button
        ):
            raise ValueError("unexpected patrol control")
        x, y = (1462, value) if button == "LIST" else BUTTONS[button]
        command = Command.for_frame(frame, "click_element", (x - 4, y - 4, x + 4, y + 4))
        self.guard()
        self.preceding = frame, trace.send(self.ctrl, command, "DISC_" + button)

    def enter(self):
        self.click(self.wait("DAILY"))
        self.click(self.wait("TRAINING"))
        self.click(self.wait("LIST"))
        # Some sessions open the stage immediately. Never acknowledge any
        # other dialog or accept a transfer outside the reviewed list route.
        view = self.wait("TRANSFER", "STAGE", timeout=45)
        if view[2] == "TRANSFER":
            self.click(view)
            view = self.wait("STAGE", timeout=75)
        return view

    def fight(self, index, power_before, before_start, view):
        items = []
        power_after = None

        def on_clear(first, second):
            nonlocal power_after
            a, b = (self.pages.read(f.pixels, ("RESULT",)) for f in (first, second))
            if power_after is not None:
                raise LaunchError("UNVERIFIED_POWER", "同一场不能重复结算")
            if not a or a != b:
                # Ask patrol.wait for fresh observations only, never another charge.
                return False
            verify_power(power_before, b[1], COST)
            power_after = b[1]
            return True

        self.guard()
        before_start()
        self.click(view, "TEAM" if index == 1 else "AGAIN")
        indices = patrol.run_one(
            self.profile,
            self.owner,
            self.model,
            SUNBRINGER,
            self.folder / f"battle-{index:02d}",
            check=self.guard,
            on_clear=on_clear,
            on_item=items.append,
            capture=self.cam,
            controller=self.ctrl,
            preceding=self.preceding,
        )
        self.preceding = None
        if (
            power_after is None
            or not indices
            or [it.get("index") for it in items] != [i + 1 for i in indices]
        ):
            raise LaunchError("UNVERIFIED", "本轮巡防结算或盘子核验记录不全")
        return {
            "index": index,
            "stage": SUNBRINGER.stage,
            "items": items,
            "power_before": power_before,
            "power_after": power_after,
            "verified_cost": COST,
        }


def run(profile, owner, root, version, guard, *, remaining, update, before_start, settled):
    """Start on the verified daily page; return to the stage after the final payout."""
    guard()
    if type(remaining) is not int or not COST <= remaining <= 300:
        raise LaunchError("BUDGET", "盘本剩余预算无效")
    if profile.game != "zzz" or version != "3.4.0" or installed(profile) != version:
        raise LaunchError("VERSION_CHANGED", "未校准的绝区零版本")
    patrol.patrol_combo(SUNBRINGER, PATROL_TEAM, version)
    with (
        InputController(profile, allow_elevation=True) as ctrl,
        FrameCapture(profile, reference_1080=True, fps=5) as cam,
    ):
        route = _Route(profile, owner, root, version, guard, cam, ctrl)
        update("区域巡防 · 核对扈从与私兵 60 级")
        stage = route.enter()
        if stage[3] < COST:
            return {
                "runs": 0,
                "spent": 0,
                "power_after": stage[3],
                "returned": True,
                "review": False,
                "reason": "low_power",
            }
        route.click(stage)
        view = route.wait("TEAM")
        verify_power(stage[3], view[3], 0)
        limit = min(remaining // COST, view[3] // COST)
        for index in range(1, limit + 1):
            update(f"扈从与私兵 · 第 {index}/{limit} 场 · 剩余 {view[3]} 电量")
            report = route.fight(index, view[3], before_start, view)
            settled(report)
            review = any(
                item.get("choice") not in ("discard", "lock") or item.get("verified") is not True
                for item in report["items"]
            )
            view = route.wait("RESULT")
            verify_power(report["power_after"], view[3], 0)
            if review or index == limit or view[3] < COST:
                break
        route.click(view, "FINISH")
        final = route.wait("STAGE", timeout=55)
        verify_power(view[3], final[3], 0)
        reason = "item_review" if review else ("low_power" if final[3] < COST else "budget")
        return {
            "runs": index,
            "spent": index * COST,
            "power_after": final[3],
            "returned": True,
            "review": review,
            "reason": reason,
        }
