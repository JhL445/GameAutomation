"""Zero-resin recovery of a solo practice interrupted before activation."""

from ext_intf import LaunchError
from ext_intf.control import Command
from ext_intf.feedback import validate_after
from visual_processing.games.genshin_domain import matches, for_image, entry_screen


def enabled(r):
    return (
        r.get("game") == "genshin"
        and r.get("mode") == "practice"
        and r.get("budget") == r.get("spent") == 0
        and r.get("payment_allowed") is False
        and not r.get("pending")
    )


def inspect(model, im, stage):
    """Recognize one exact next step. Never act on an isolated confirm button."""
    if stage == "RETURN" or model.match(im, "TIMER", 0.60):
        return None
    if stage == "CHECK" and matches("genshin", "ley", im):
        cue = entry_screen(im)
        if cue and cue.kind == "LEY" and cue.box:
            return "LEY", "click_element", cue.box
    if not model.match(im, "INSIDE", 0.60):
        return None
    if model.match(im, "ABORT", 0.85):
        if stage == "CONFIRM":
            text = for_image(im)
            if (
                text.line("exit.title", (852, 231, 1063, 320), ("dark", 129)) == "提示"
                and text.line("exit.body", (667, 466, 1265, 569), ("dark", 128)) == "退出秘境"
                and text.line("exit.confirm", (1104, 714, 1270, 796), ("light", 163)) == "确认"
            ):
                return "EXIT_CONFIRM", "click_element", text.box("exit.confirm")
        return None
    if (
        stage in ("CHECK", "DOMAIN")
        and model.slot(im) in (1, 2, 3, 4)
        and not model.after_clear(im)
        and not model.match(im, "LOOT", 0.75)
        and not model.match(im, "RESIN", 0.75)
    ):
        # Red activation key, at spawn in both tested domains. No walking,
        # challenge activation or assumption of the previously selected level.
        import cv2

        b, g, r = cv2.split(im[:560, 680:1240])[:3]
        if ((r > 138) & (cv2.subtract(r, g) > 67) & (cv2.subtract(r, b) > 29)).sum() > 3500:
            return "DOMAIN", "escape", None


class PracticeReturn:
    def __init__(self, session, *, inside=False):
        self.session = session
        self.stage = "DOMAIN" if inside else "CHECK"
        self.candidate = self.after = None

    def offer(self, frame, ctrl):
        """Return None to defer, 'pair' to resample, or an actual sent receipt."""
        s = self.session
        if (
            not enabled(s.r)
            or self.stage == "RETURN"
            or frame.origin != "WGC"
            or not frame.input_ready
            or not frame.window.is_foreground
        ):
            self.candidate = None
            return None
        if self.after:
            receipt, previous = self.after
            if frame.captured_ns <= receipt.completed_ns + 750_000_000:
                return "pair"
            validate_after(receipt, previous, frame)
        match = inspect(s.model, frame.pixels, self.stage)
        if not match:
            self.candidate = None
            return None
        old = self.candidate
        self.candidate = (frame, match[0])
        if not (
            old
            and old[1] == match[0]
            and old[0].session_id == frame.session_id
            and old[0].frame_id + 1 == frame.frame_id
            and 0 < frame.captured_ns - old[0].captured_ns <= 1_300_000_000
        ):
            return "pair"
        scene, action, box = match
        t = s.trace("practice_return")
        t.record(old[0])
        t.record(frame)
        t.append("practice_return", scene=scene, previous=self.stage)
        s.guard()
        receipt = t.send(ctrl, Command.for_frame(frame, action, box), "practice.return." + scene)
        if receipt.state != "SENT":
            raise LaunchError("INPUT_UNCERTAIN", "practice return receipt")
        self.stage = {"LEY": "DOMAIN", "DOMAIN": "CONFIRM", "EXIT_CONFIRM": "RETURN"}[scene]
        self.candidate = None
        self.after = receipt, frame
        s.r.setdefault("practice_return", []).append(
            dict(scene=scene, frame=frame.frame_id, action=action)
        )
        s.save()
        return receipt


def leave_before_start(s, cam, ctrl):
    """Bounded clean-up after roster mismatch, only before the first activation."""
    from time import monotonic

    policy = PracticeReturn(s, inside=True)
    end = monotonic() + 22
    while monotonic() < end:
        pair = s.pair(cam)
        if policy.stage == "RETURN":
            if all(s.probe.match(f.pixels, "WORLD") for f in pair):
                s.r["returned_before_start"] = True
                s.save()
                return
            s.after = pair[-1].captured_ns + 600_000_000
            continue
        for f in pair:
            outcome = policy.offer(f, ctrl)
            if outcome and outcome != "pair":
                s.after = outcome.completed_ns + 850_000_000
                break
        else:
            s.after = pair[-1].captured_ns + 300_000_000
