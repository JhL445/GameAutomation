"""One incident, one scoped delegation. The local controller owns side effects."""

import re
from dataclasses import dataclass, field

from apps.incidents import reference

GAMES = frozenset(("starrail", "zzz", "wuthering", "genshin", "nte"))
SCOPED = ("rejoin", "dismiss_blank", "rescan")
SCOPE = "game-recovery/v1"
BLOCKED = {
    "UPDATE_REQUIRED",
    "NETWORK_ERROR",
    "RECONNECT",
    "LOGIN_NETWORK_ERROR",
    "FULL",
    "BAG_FULL",
    "MAINTENANCE",
}
# A caption is evidence of safe dismissal, never of payment or collection.
PROMPTS = {"点击空白区域关闭", "点击空白处关闭", "点击空白区域继续", "点击空白处继续"}


def blank_prompt(image):
    if not hasattr(image, "dtype") or getattr(image, "shape", ())[:2] != (1080, 1920):
        return None
    from visual_processing.games.menu_ocr import for_image

    lines = for_image(image)
    if not lines.model:
        return None
    for box in ((842, 938, 1078, 982), (780, 972, 1140, 1022), (780, 900, 1140, 950)):
        text = lines.read("recovery.blank", box, min_score=0.94)
        if text in PROMPTS:
            return text, box
    # Also accommodate an unfamiliar layout. Return the actual text box.
    for text in lines.centered("recovery.footer", (655, 800, 1265, 1060), ("light", 180)):
        if text in PROMPTS:
            for key, item in lines.lines.items():
                if key.startswith("recovery.footer.") and item.get("text") == text:
                    return text, tuple(map(int, item["box"]))
    return None


def scoped_choice(req, choice, scene):
    c = req.get("control", {})
    if (
        req.get("game") not in GAMES
        or c.get("scope") != SCOPE
        or c.get("observed") in BLOCKED
        or not re.fullmatch("[A-Z][A-Z0-9_]{0,63}", scene)
    ):
        return False
    if choice == "dismiss_blank":
        return not req["pending"] and c.get("caption") in PROMPTS and scene == "BLANK_PROMPT"
    if choice == "rescan":
        return not req["pending"]
    return (
        choice == "rejoin"
        and not req["pending"]
        and scene not in BLOCKED | {"UNKNOWN"}
        and scene in c.get("targets", {}).get(choice, ())
        and scene in c.get("expected", ())
    )


def receipt_observation(audit, reply):
    """Hold freezes input. Only a named receipt or transition permits a passive check."""
    return bool(
        audit.get("pending")
        and audit.get("expected")
        and reply
        and reply.get("choice") == "hold"
        and not reply.get("unavailable")
        and reply.get("scene") in [*audit["expected"], "SETTLING"]
    )


def source(f):
    w = f.window
    return (
        w.game,
        f.origin,
        f.session_id,
        w.pid,
        w.hwnd,
        w.process_started,
        w.client_rect,
        w.display_key,
    )


@dataclass
class Delegation:
    """Expose only capabilities the current caller can actually consume."""

    controller: object = None
    check: object = None
    audit: dict = field(default_factory=dict)
    trace: object = None
    prompt: tuple | None = None
    identity: tuple | None = None
    previous: object = None
    completed: int = 0
    used: bool = False
    command: dict | None = None
    trigger_pixels: object = None
    adaptive: object = None

    def offer_control(self, frame, ctx, pending, trigger):
        """Only the bound live IA can offer a command or termination of its own process."""
        if frame.origin != "WGC" or not frame.input_ready or frame.window.game not in GAMES:
            return
        ctx["allowed"] = list(ctx.get("allowed", ()))
        if ctx.get("owned") is True:
            ctx["can_close"] = True
            if "abort" not in ctx["allowed"]:
                ctx["allowed"].append("abort")
        if (
            pending
            or not self.controller
            or self.identity is None
            or trigger == "network"
            or ctx.get("observed") in BLOCKED
            or not ctx.get("expected")
        ):
            return
        from apps.ext_control import operations

        offered = operations(frame.window.game)
        if (
            frame.window.game == "nte"
            and ctx.get("observed") == "VICTORY"
            and (ctx.get("task") or {}).get("stalled_actions")
        ):
            offered = [
                "field_left",
                "field_right",
                "field_back",
                "field_walk",
                "field_fine_left",
                "field_fine_right",
            ]
        if frame.window.game == "wuthering":
            offered.remove("wu_reward_down")
            if ctx.get("state") == "C4.seek":
                offered = ["field_left", "field_right", "field_walk"]
                if (
                    isinstance(ctx.get("detail"), dict)
                    and ctx["detail"].get("stacked_reward") is True
                    and not ctx["detail"].get("scrolled")
                ):
                    offered = ["wu_reward_down"]
        if frame.window.game == "wuthering" and (ctx.get("task") or {}).get("mode") == "practice":
            if ctx.get("state") == "C4.seek":
                offered = ["field_left", "field_right", "field_walk"]
            elif ctx.get("state") == "C6.free":
                offered = ["escape", "click_element"]
        if frame.window.game == "wuthering" and ctx.get("state") == "B1.events":
            if ctx.get("observed") == "EVENTS_REWARD":
                return  # Only the locally verified blank prompt may be dismissed.
            offered = ["click_element", "wu_events_down"]
        if frame.window.game == "wuthering" and ctx.get("state") in ("C4.leave", "C4.revive"):
            offered = ["escape", "click_element"]
            if ctx["state"] == "C4.revive":
                offered.extend(["field_map", "field_walk"])
        if (
            frame.window.game == "wuthering"
            and (ctx.get("task") or {}).get("mode") == "trial_pause"
        ):
            offered = (
                ["escape", "field_map"]
                if ctx.get("observed") == "WORLD"
                else ["escape", "click_element"]
            )
        ctx.update(control_intf=offered)
        ctx["allowed"].append("control")
        self.trigger_pixels = frame.pixels.copy()
        self.audit["offered"] = ctx["allowed"]

    def offer(self, frame, ctx, pending, trigger):
        if (
            frame.window.game not in GAMES
            or ctx.get("observed") in BLOCKED
            or trigger == "network"
            or not ctx.get("expected")
            or (not pending and "wait" not in ctx["allowed"])
        ):
            return
        self.identity = source(frame)
        if self.trace and frame.origin == "WGC":
            prior = self.trace.previous
            if not prior or (
                type(prior.captured_ns) is int and frame.captured_ns > prior.captured_ns
            ):
                self.trace.record(frame)
        expected = sorted(
            {
                s.upper()
                for s in ctx["expected"]
                if isinstance(s, str) and re.fullmatch("[a-zA-Z][a-zA-Z0-9_]{0,63}", s)
            }
            - BLOCKED
            - {"UNKNOWN"}
        )
        ctx.update(scope=SCOPE, expected=expected)
        ctx["allowed"] = list(ctx["allowed"])
        ctx["targets"] = dict(ctx.get("targets", {}))
        if pending:
            ctx["allowed"] = [v for v in ctx["allowed"] if v in ("hold", "escalate")]
            if expected:
                ctx["receipt_views"] = expected + ["SETTLING"]
        elif expected:
            ctx["targets"]["rejoin"] = expected
            ctx["allowed"].append("rejoin")
        if not pending:
            ctx["allowed"].append("rescan")
            if self.controller is not None or frame.origin == "REPLAY":
                self.prompt = blank_prompt(frame.pixels)
                if self.prompt:
                    ctx.update(caption=self.prompt[0])
                    ctx["allowed"].append("dismiss_blank")
                    ctx["targets"]["dismiss_blank"] = ["BLANK_PROMPT"]
        self.audit.update(
            trigger_frame=reference(frame, ctx.get("observed")),
            intent=ctx.get("last_intent"),
            phase=ctx.get("state"),
            expected=expected,
            offered=ctx["allowed"],
            pending=pending,
        )

    def record(self, result):
        if self.identity is not None:
            if result.get("choice") == "control":
                self.command = result["command"]
            self.audit.update(decision=dict(result))
            if self.trace:
                self.trace.append("delegation", evidence=self.audit.copy())

    def admit(self, f, choice):
        """Return true only for frames that may go back to the original reader."""
        if not self.identity:
            return True
        if self.identity != source(f):
            return False
        if self.adaptive and self.adaptive.pattern.reader:
            # A changed scene must still reach the ordinary IA (in particular,
            # network and inventory interrupts). It cannot serve as rule proof.
            self.adaptive.admit_reader(f)
            return True
        if choice not in ("dismiss_blank", "control") or self.used:
            if self.adaptive and self.used:
                self.adaptive.observe(f)
            return f.captured_ns > self.completed
        if choice == "control":
            return self._control(f)
        # No new input if the popup is gone, the CTA moved or focus was lost.
        anchor = self.adaptive.match(f) if self.adaptive else blank_prompt(f.pixels)
        if not anchor or anchor != self.prompt:
            if self.adaptive:
                self.adaptive.stop("prompt_changed")
            self.previous = None
            if not anchor:
                self.used = True
                self.audit["operation"] = "prompt_gone"
            return not anchor
        a, self.previous = self.previous, f
        if (
            not a
            or a.frame_id + 1 != f.frame_id
            or not 0 < f.captured_ns - a.captured_ns < 1_500_000_000
        ):
            return False
        self.used = True
        self.audit.update(proof=[reference(i, "BLANK_PROMPT") for i in (a, f)], box=list(anchor[1]))
        if f.origin == "REPLAY" and not f.input_ready:
            self.audit["operation"] = "simulated_dismiss"
            self.completed = f.captured_ns
            return False
        if (
            not self.controller
            or f.origin != "WGC"
            or not f.input_ready
            or not f.window.is_foreground
            or f.window.is_minimized
        ):
            raise ValueError("Unsafe recovery input")
        from ext_intf.control import Command

        if self.check:
            self.check()
        cmd = Command.for_frame(f, "click_element", anchor[1])
        self.audit["operation"] = "dismiss_blank"
        if self.trace:
            for item in (a, f):
                if not self.trace.previous or item.captured_ns > self.trace.previous.captured_ns:
                    self.trace.record(item)
            self.trace.append("recovery_intent", evidence=self.audit.copy())
        receipt = self.controller.perform(f, cmd)
        if (
            receipt.state != "SENT"
            or receipt.session_id != f.session_id
            or receipt.frame_id != f.frame_id
            or receipt.completed_ns <= f.captured_ns
        ):
            raise ValueError("Invalid recovery receipt")
        self.completed = receipt.completed_ns
        self.audit["completed_ns"] = self.completed
        if self.trace:
            self.trace.append("recovery_input", evidence=self.audit.copy())
        return False

    def _control(self, f):
        from apps.ext_control import command_for, unchanged
        from ext_intf import LaunchError

        if (
            not self.controller
            or not self.command
            or f.origin != "WGC"
            or not f.input_ready
            or not f.window.is_foreground
            or f.window.is_minimized
        ):
            raise LaunchError("UNSAFE_WINDOW", "Ext Agent 接管窗口失效")
        a, self.previous = self.previous, f
        if (
            a is None
            or f.frame_id != a.frame_id + 1
            or not 0 < f.captured_ns - a.captured_ns < 1_500_000_000
        ):
            return False
        # A consumed proposal is never attempted again, even on an uncertain receipt.
        self.used = True
        self.audit["proof"] = [reference(i, "CONTROL") for i in (a, f)]
        signin = f.window.game == "zzz" and self.audit.get("decision", {}).get("scene") in {
            "SIGN_IN",
            "SIGNIN",
        }
        if not all(
            unchanged(self.trigger_pixels, i.pixels, self.command, zzz_signin=signin)
            for i in (a, f)
        ):
            self.audit.update(operation="scene_changed", delivery="not_sent")
            return False
        cmd = command_for(f, self.command)
        self.audit["operation"] = cmd.operation
        if self.trace:
            for i in (a, f):
                if not self.trace.previous or i.captured_ns > self.trace.previous.captured_ns:
                    self.trace.record(i)
            self.trace.append("recovery_intent", evidence=self.audit.copy())
        if self.check:
            self.check()
        self.audit["delivery"] = "uncertain"
        receipt = self.controller.perform(f, cmd)
        if (
            receipt.state != "SENT"
            or receipt.session_id != f.session_id
            or receipt.frame_id != f.frame_id
            or receipt.completed_ns <= f.captured_ns
        ):
            raise LaunchError("INPUT_UNCERTAIN", "Ext Agent 控制回执未核实")
        self.audit["delivery"] = "sent_unverified"
        self.completed = self.audit["completed_ns"] = receipt.completed_ns
        if self.trace:
            self.trace.append("recovery_input", evidence=self.audit.copy())
        return False
