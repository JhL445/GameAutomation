"""One discarded-only batch after a rejected patrol start. No generic dialog actions."""

from dataclasses import asdict
import time

from ext_intf import LaunchError
from ext_intf.control import Command
from ext_intf.feedback import validate_after
from visual_processing.games.zzz_recycle import read
from . import vision_policy
from .disc_sweep import COST


def require(ok, why):
    if not ok:
        raise LaunchError("DISC_RECYCLE_UNVERIFIED", why)


class Recycle:
    """Advance only after two fresh observations of the expected successor.

    The first selection may have been made by hand. Clear it even if it looks
    correct. One verified batch is enough to make room for the remaining runs.
    """

    buttons = {
        "open": (817, 628),
        "clear": (274, 1026),
        "quick": (274, 1026),
        "discarded_only": (781, 480),
        "apply": (1117, 777),
        "dismantle": (1713, 902),
        "confirm": (1121, 650),
        "dismiss": (968, 728),
        "exit": (115, 53),
    }

    def __init__(self):
        self.phase = "entry"
        self.matched = self.count = 0

    @property
    def page(self):
        return {
            "entry": "list",
            "cleared": "list",
            "filters": "quick",
            "filtered": "quick",
            "batch": "list",
            "confirm": "confirm",
            "reward": "reward",
            "reset": "list",
        }[self.phase]

    def advance(self, view):
        if not view:
            return None
        kind, n = view.kind, view.count
        if self.phase == "entry" and kind in ("selected", "mixed"):
            self.phase = "cleared"
            return "clear"
        if self.phase in ("entry", "cleared") and kind == "empty":
            self.phase = "filters"
            return "quick"
        if self.phase == "filters" and kind == "no_filter":
            self.phase = "filtered"
            return "discarded_only"
        if self.phase == "filtered" and kind == "discarded_only":
            require(n > 0, "没有已弃置盘，不扩大筛选范围")
            self.matched, self.count = n, min(n, 300)
            self.phase = "batch"
            return "apply"
        if self.phase == "batch" and kind == "selected":
            require(n == self.count and n > 0, "已选与弃置数量不符")
            self.phase = "confirm"
            return "dismantle"
        if self.phase == "confirm" and kind == "confirm_s" and self.count:
            self.phase = "reward"
            return "confirm"
        if self.phase == "reward" and kind == "reward":
            require(n == self.count and n > 0, "拆解回执与本批不符，禁止重发")
            self.phase = "reset"
            return "dismiss"
        if self.phase == "reset" and kind == "empty":
            self.phase = "return"
            return "exit"
        require(kind not in ("mixed", "unsafe_filter"), "存在未弃置盘或其他筛选条件")
        return None


def restore_cursor(patrol, intent, slots):
    """Undo only the rejected input. Do not undo previously verified drops or cost."""
    require(
        patrol.phase == "CHARGED"
        and not patrol.item
        and not patrol.mark
        and patrol.slots is None
        and patrol.budget >= COST
        and type(patrol.power) is int
        and patrol.power >= COST,
        "不是已核账的出战节点",
    )
    if intent == "DISC_TEAM":
        require(not patrol.runs and not patrol.rounds and not slots, "首次出战记录不符")
        patrol.phase = "TEAM"
    else:
        require(
            intent == "DISC_AGAIN"
            and patrol.runs
            and len(patrol.rounds) == patrol.runs
            and patrol.rounds[-1][1] == patrol.power
            and type(slots) is int
            and 0 < slots < 8
            and len(patrol.history) >= slots,
            "原批次未核实",
        )
        patrol.phase, patrol.slots, patrol.index = "RESULT", list(range(slots)), slots


def returned(obs, patrol):
    facts = obs.facts
    if (
        obs.detail != "L3"
        or obs.issues
        or obs.scene != "DISC_" + patrol.phase
        or facts.get("cost") != COST
        or type(facts.get("power")) is not int
        or facts["power"] not in (patrol.power, patrol.power + 1)
    ):
        return False
    return patrol.phase == "TEAM" or (
        patrol.phase == "RESULT" and patrol.slots and facts.get("drops") == patrol.slots
    )


def run(live, stream, ctrl, log, marker, popup, parent, patrol, slots, check_window):
    """Invoked only by live_v2 after its existing two-frame full-inventory guard."""
    status, plan = live.status, live.campaign.run
    f = popup.observation.frame
    rc = parent.get("receipt") or {}
    require(
        status.get("mode") == "production"
        and status.get("daily_verified") is True
        and status.get("pending") == parent
        and status.get("farm_pending") is True
        and not status.get("rewards", {}).get("pending")
        and rc.get("state") == "SENT"
        and rc.get("session_id") == f.session_id
        and rc.get("action") == "reviewed_click"
        and rc.get("frame_id") == parent["frame"]
        and rc.get("completed_ns", 0) < f.captured_ns
        and parent.get("scene")
        == ("DISC_TEAM" if parent.get("intent") == "DISC_TEAM" else "DISC_RESULT")
        and plan.get("kind") == "disc"
        and plan.get("cost") == COST
        and not plan.get("disc_recycle")
        and not parent.get("capacity_rejected"),
        "仅允许本轮正式巡防的一次满仓清理",
    )
    restore_cursor(patrol, parent["intent"], slots)
    machine = Recycle()
    ledger = plan["disc_recycle"] = dict(parent=parent["intent"], steps=[], count=0, state="entry")
    started = time.monotonic()
    previous = prior_frame = sent = None

    def emit(item, action, evidence):
        nonlocal prior_frame, sent
        frame = item.observation.frame
        x, y = machine.buttons[action]
        cmd = Command.for_frame(frame, "click_element", (x - 4, y - 4, x + 4, y + 4))
        cmd.point(frame)
        row = dict(action=action, frame=frame.frame_id, evidence=evidence, command=asdict(cmd))
        ledger["steps"].append(row)
        ledger.update(pending=action, state=machine.phase, matched=machine.matched)
        live.persist()
        live.prepare(row)
        live.check()
        sent = ctrl.perform(frame, cmd)
        row["receipt"] = asdict(sent)
        live.persist()
        log.record(item, marker, detour="recycle", **row)
        require(sent.state == "SENT", "拆解步骤未确认，禁止重发")
        prior_frame = frame
        # Ignore transitional frames including button-down and list rebuild.
        live.after = sent.completed_ns + 350_000_000

    stream.request(vision_policy.DETAIL)
    emit(popup, "open", "capacity_dialog_pair")
    while time.monotonic() - started < 42:
        live.check()
        item = stream.take(after_ns=live.after, timeout=6, max_age_ms=650)
        o = item.observation
        current = o.frame
        check_window(live.owner, current)
        require(current.window.is_foreground and current.input_ready, "拆解时窗口失焦")
        require(current.captured_ns > live.after, "拆解步骤等待新画面")
        validate_after(sent, prior_frame, current)
        live.after = current.captured_ns
        if machine.phase == "return":
            view = ("returned", o.scene, o.facts["power"]) if returned(o, patrol) else None
        else:
            view = read(current.pixels, machine.page)
        if (
            not previous
            or not view
            or previous[0] != view
            or previous[1] + 1 != current.frame_id
            or not 0 < current.captured_ns - previous[2] <= 2_500_000_000
        ):
            previous = (view, current.frame_id, current.captured_ns) if view else None
            log.record(
                item, marker, detour="recycle_check", phase=machine.phase, observed=str(view)
            )
            continue
        if machine.phase == "return":
            parent["capacity_rejected"] = dict(
                slots=slots, count=machine.count, return_frame=current.frame_id
            )
            ledger.update(state="verified", pending=None, count=machine.count, returned=o.scene)
            log.record(
                item, marker, detour="recycle_return", count=machine.count, basis=previous[1]
            )
            live.persist()
            live.campaign.monitor.update(plan)
            return
        log.begin(item, marker)
        action = machine.advance(view)
        if not action:
            log.record(item, marker, detour="recycle_wait", observed=str(view))
        else:
            if action == "exit":
                ledger["count"] = machine.count
            emit(item, action, dict(basis=previous[1], **asdict(view)))
        previous = None
    raise LaunchError("DISC_RECYCLE_TIMEOUT", "清理未完成核验，保留记录，不重发拆解")
