"""Movement-only observation for the two post-combat field routes."""

from apps.node_control import profile
from apps.vision_triage import assess_frame
from visual_processing import VisualProcessor


class SeekReader:
    """Return a movement proposal. traverse still owns pair checks and input."""

    def __init__(self, game, steer, *, processor=None):
        if game not in ("wuthering", "genshin"):
            raise ValueError("unsupported field tracking route")
        self.policy = profile(game).policy
        self.processor = processor or VisualProcessor()
        self.steer = steer
        self.last = None

    async def read(self, frame, index, trace):
        # Every new exposure starts fast. Intermediate passes cannot create
        # another exposure or consume a move from the steering controller.
        result = await assess_frame(self.processor, self.policy, frame, start=self.policy.SEEK)
        self.last = result
        o = result.observation
        if len(result.steps) > 1 or result.decision.kind != "accept":
            trace.append(
                "tracking_review",
                frame_id=frame.frame_id,
                session_id=frame.session_id,
                scene=o.scene,
                levels=[s["level"] for s in result.steps],
                reasons=[s["decision"]["reason"] for s in result.steps],
                outcome=result.decision.kind,
            )
        if result.decision.kind != "accept":
            return None
        if self.policy.game == "wuthering":
            if o.scene != "CLEAR":
                return None
            if o.facts.get("interaction_prompt") is True:
                return ("IN_RANGE", None) if o.detail == "L3" else None
            if o.facts.get("interaction_prompt") is not False or len(o.objects) != 1:
                return None
            marker = o.objects[0]
            if marker.get("type") != "reward_chest_marker":
                return None
            x, y = marker["center_client"]
            return self.steer((x // 2, y // 2), index)
        if o.scene == "TREE" and o.detail == "L3" and o.facts.get("interaction_prompt"):
            return "IN_RANGE", None
        if o.scene != "SEEK" or o.facts.get("interaction_prompt") is not False:
            return None
        x = o.facts.get("tree_x")
        if x is None and o.detail != "L3":
            return None
        return self.steer(x // 2 if x is not None else None, index)
