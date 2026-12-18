"""Wuthering Waves login and settlement guards. No template or input ownership."""

from apps.state_watch import Streak


class Entry:
    """The HUD can precede the monthly overlay. It cannot prove receipt of a claim."""

    def __init__(self, supervisor, trace_factory=None):
        self.trace_factory = trace_factory
        self.owner = supervisor
        self.run = Streak()
        self.sent = set()
        self.arm("A2.entry")

    @staticmethod
    def scene(name):
        return "ENTRY" if name == "wuthering" else (name or "UNKNOWN").upper()

    def arm(self, node):
        self.trace = self.trace_factory() if self.trace_factory else None
        self.review = self.owner.window(node)
        self.run.clear()

    @property
    def pending(self):
        return "monthly_card" in self.sent and "monthly_received" not in self.sent

    @property
    def expected(self):
        if self.pending:
            return {"MONTHLY_RECEIVED"}
        if "monthly_received" in self.sent:
            return {"WORLD"}
        return {"MONTHLY_CARD", "WORLD"} | (set() if self.sent else {"ENTRY"})

    def observe(self, frame, name):
        if not self.review.fresh(frame):
            return "wait"
        scene = self.scene(name)
        self.owner.record(self.review.node, scene)
        # A fading overlay or the same login button after submission is not
        # permission to click twice. Cold loading has its own long deadline.
        bad = scene not in self.expected and name not in self.sent
        trigger = self.review.watch.check(
            frame,
            scene,
            conflict=bad and bool(name),
            waiting=not name or name in self.sent,
        )
        if trigger:
            return trigger
        elapsed = self.run.push(frame, scene)
        if self.trace and (self.run.count == 1 or self.run.count == 2 and name):
            self.capture(frame, scene)
        if bad or name in self.sent or self.run.count < 2:
            return "wait"
        if name == "WORLD" and "monthly_received" not in self.sent and elapsed < 3:
            return "wait"
        if not self.review.agrees(scene):
            return "disagreement"
        return "finish" if name == "WORLD" else "send"

    def capture(self, frame, scene):
        if self.trace and frame and self.trace.previous is not frame:
            self.trace.record(frame)
            self.trace.append(
                "entry",
                node=self.review.node,
                scene=scene,
                count=self.run.count,
                stable_seconds=self.run.seconds,
            )

    def sent_once(self, name):
        if self.scene(name) not in self.expected:
            raise ValueError("unexpected login step")
        self.owner.record(self.review.node, self.scene(name), "submitted")
        self.sent.add(name)
        self.arm(
            {
                "wuthering": "A2.monthly",
                "monthly_card": "A2.gift",
                "monthly_received": "A2.world",
            }[name]
        )

    def recover(self, frame, name, trigger):
        if frame and frame.origin == "WGC" and frame.input_ready and frame.window.is_foreground:
            self.capture(frame, self.scene(name))
        self.run.clear()
        return self.review.ask(
            frame,
            trigger,
            scene=self.scene(name),
            expected=self.expected,
            targets={"relocate": self.expected},
            pending=self.pending,
            startup="monthly_card" not in self.sent,
            level="login_templates+hud",
            trace=self.trace,
        )


async def login_prompt(frame, steps, vp):
    """Only escalate the animated prompt crop to OCR when both anchors match."""
    from visual_processing.levels.wuthering import card_anchors

    label = steps.identify(frame.pixels)
    if label in ("monthly_card", "monthly_received"):
        return label
    if not label and card_anchors(frame.pixels, steps.pages):
        o = await vp.process(frame, level="L3")
        if o.scene == "MONTHLY_CARD" and o.confidence.scene == "high" and not o.issues:
            return "monthly_card"
    return None


def claim_scope(step, index, multiplier):
    if step == "CHEST":
        return "C4.seek", {"IN_RANGE", "CHEST"}, False
    if step == "CLAIM":
        return (
            ("C4.interact", {"REWARD"}, False),
            ("C4.cost", {"DOUBLE" if multiplier == 2 else "SINGLE"}, False),
            ("C5.result", {"SETTLED"}, True),
        )[index]
    phases = {
        "WORLD": "A2.world",
        "GUIDE": "B1.guide",
        "DAILY": "B1.daily",
        "TARGET": "A6.target",
        "SUPPORTED_TARGET": "A6.target",
        "BUDGET": "A6.target",
        "DOMAIN": "B6.domain",
        "TEAM": "team.party",
        "READY": "C2.ready",
        "START": "C2.start",
        "SETTLED": "C5.result",
        "BALANCE": "A6.target",
    }
    return phases[step], {step}, False
