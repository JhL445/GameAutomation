"""Shared guard for entering a field game. No raw inputs."""

from apps.state_watch import Streak


class FieldEntry:
    """Shared two-frame admission. Game policies own the prompt vocabulary."""

    initial = "A2.entry"
    world_seconds = 3

    def __init__(self, supervisor, trace_factory=None):
        self.trace_factory = trace_factory
        self.owner = supervisor
        self.run = Streak()
        self.sent = set()
        self.arm(self.initial)

    def arm(self, node):
        self.trace = self.trace_factory() if self.trace_factory else None
        self.review = self.owner.window(node)
        self.review.enable(trace=self.trace)
        self.run.clear()

    def observe(self, frame, name):
        if not self.review.admit(frame):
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
        if name == "WORLD" and "monthly_received" not in self.sent and elapsed < self.world_seconds:
            return "wait"
        if not self.review.agrees(scene):
            return "disagreement"
        if name == "WORLD":
            self.owner.confirm(frame, scene, self.review.node)
        return "finish" if name == "WORLD" else "send"

    def capture(self, frame, scene):
        if self.trace and frame and self.trace.previous is not frame:
            self.trace.record(frame)
            self.trace.append(
                "entry",
                frame_id=frame.frame_id,
                node=self.review.node,
                scene=scene,
                count=self.run.count,
                stable_seconds=self.run.seconds,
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
            startup=self.startup,
            level="login_templates+hud",
            trace=self.trace,
        )
