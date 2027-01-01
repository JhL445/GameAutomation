"""Shared double-exposure boundary. This controller never dispatches input.

One instance per capture session. The caller supplies the expected destination
of its *own* issued action, never the recorded result. Business guards still
have to reconcile the actual amounts and daily credit.
"""

from apps.node_control import Locator
from apps.state_watch import ActionProgress
from apps.vision_triage import Decision


class PairGate:
    def __init__(self, game):
        self.locator = Locator(game)
        self.policy = self.locator.config.policy
        self.previous = None
        self.expected = frozenset()
        self.last = None
        self.started = None
        self.signature = None
        self.owner = None
        self.actions = ActionProgress()

    def sent(self, receipt, expected):
        if not self.last or not expected or self.expected or self.locator.blocked:
            raise ValueError("unresolved input")
        self.locator.after_input(receipt)
        # Movement, combat and variable drop inspections have dedicated loops.
        if self.last.scene in {
            "FIGHT",
            "VICTORY",
            "SEEK",
            "DETAIL",
            "MARK_CHANGED",
            "LOADING",
            "MAP",
        }:
            self.actions.clear()
        else:
            self.actions.sent(receipt.get("action"), (self.last.scene, self.last.facts))
        self.expected = frozenset(expected)
        self.previous = self.last = None

    def fresh(self, f):
        w = f.window
        key = (
            w.game,
            f.origin,
            f.session_id,
            w.pid,
            w.hwnd,
            w.process_started,
            w.client_rect,
            w.display_key,
        )
        if w.game != self.policy.game or self.owner not in (None, key):
            raise ValueError("source changed")
        self.owner = key
        if f.origin == "REPLAY":
            if f.input_ready:
                raise ValueError("unsafe replay")
        elif f.origin != "WGC" or not f.input_ready or not w.is_foreground:
            raise ValueError("unsafe observation")
        return (
            f.frame_id > self.locator.frame_id
            and f.captured_ns > self.locator.at
            and min(f.captured_ns, f.received_ns) > self.locator.after
        )

    def adopt_navigation(self, pair, node):
        """A delegated location has no local facts and cannot settle a ledger."""
        from visual_processing.observation import Observation

        a, b = pair
        loc = self.locator
        scene = node.split(".", 1)[1]
        if (
            loc.blocked
            or node not in loc.config.views
            or (
                loc.current
                and loc.current != node
                and node not in loc.config.views[loc.current].edges
            )
            or (self.expected and scene not in self.expected)
            or a.frame_id + 1 != b.frame_id
            or not 0 < b.captured_ns - a.captured_ns <= 1_500_000_000
            or loc.session not in (None, (b.origin, b.session_id))
            or not self.fresh(a)
            or not self.fresh(b)
        ):
            raise ValueError("External navigation outside the current transition")
        loc.resume_observation()
        self.actions.clear()
        loc.session = (b.origin, b.session_id)
        loc.at = loc.last_verified = loc.tick_ns = b.captured_ns
        loc.frame_id = b.frame_id
        loc.current = loc.active = node
        loc.request = loc.config.views[node].request
        self.previous = self.signature = self.started = None
        self.expected = frozenset()
        self.last = Observation(b, scene=scene, detail="external", evidence={"source": "rejoin"})

    def feed(self, o, *, search_pair=None):
        """A new capture, never a second pass on the same pixels."""
        f = o.frame
        if self.locator.blocked:
            return "blocked"
        if not self.fresh(f):
            return "stale"
        before = self.previous
        if before and (
            f.frame_id <= before.frame.frame_id or f.captured_ns <= before.frame.captured_ns
        ):
            return "stale"
        self.last = None
        if o.scene in ("FULL", "ABORT", "EXIT"):
            self.locator.blocked = True
            self.previous = None
            return "stop"
        if (
            not before
            or not 0 < f.captured_ns - before.frame.captured_ns <= 1_500_000_000
            or (f.frame_id != before.frame.frame_id + 1 and o.scene != "FIGHT")
        ):
            self.previous = o
            return "confirm"
        self.previous = None
        d = self.policy.decide(o)
        if self.expected and o.scene not in self.expected:
            d = Decision("review", "awaiting_postcondition")
        elif before.scene != o.scene or self.policy.decide(before).kind != d.kind:
            d = Decision("wait", "page_changing")
        elif d.kind == "wait" and search_pair and search_pair(before, o):
            # The caller can rotate the camera, never act on a guessed location.
            o.evidence["search_only"] = True
            d = Decision("accept", "search_only")
        elif d.kind == "accept" and not self.policy.compatible(before, o):
            d = Decision("review", "unstable_fields")
        if d.kind == "accept" and not self.policy.ready(o):
            d = Decision("review", "incomplete_evidence")
        loc = self.locator.observe(o, d)
        if loc.status not in ("enter", "tick", "hold"):
            return loc.status
        if self.actions.stalled((o.scene, o.facts)):
            self.locator.attempts = len(self.actions.steps)
            self.locator.blocked = True
            self.actions.clear()
            return "external_review"
        signature = (loc.node, self.policy.progress(o))
        if signature != self.signature:
            self.started = f.captured_ns
            self.signature = signature
        elif f.captured_ns - self.started >= self.policy.timeout(o) * 1_000_000_000:
            self.locator.blocked = True
            return "external_review"
        self.last = o
        self.expected = frozenset()
        return "verified"

    async def inspect(self, processor, pair, *, request=None, record=None, search_pair=None):
        """Run the same two-exposure check on live frames, keeping native safety gates."""
        from apps.vision_triage import assess_frame

        first, second = pair
        for frame in (first, second):
            result = await assess_frame(
                processor, self.policy, frame, start=request or self.locator.request
            )
            if record is not None:
                record(result)
            status = self.feed(result.observation, search_pair=search_pair)
            if status in ("external_review", "stop", "blocked", "stale"):
                return status
        return status
