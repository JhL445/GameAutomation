"""Opt-in development evidence. One writer per run, outside the VP worker."""

import json
import re
from pathlib import Path

from visual_processing.trace import save_trace


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


class VisionEvents:
    """Keep decisions and changes. Replay refers to verified originals, never copies them."""

    def __init__(self, folder):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=False)
        self.path = self.folder / "events.jsonl"
        self.kept = self.repeated = 0
        self._last = self._thumb = self._source = None

    def record(self, assessment, *, trace_sha256=None, handling=None, review_id=None):
        """Handling may include the action, receipt and verified or unknown outcome.

        Call after inference. No historical action or expected answer is a model input.
        Only pass a replay digest after the loader has checked the original bytes.
        """
        obs, decision = assessment.observation, assessment.decision
        f = obs.frame
        if f.origin == "REPLAY":
            if not isinstance(trace_sha256, str) or not re.fullmatch("[0-9a-f]{64}", trace_sha256):
                raise ValueError("a replay needs a verified source digest")
        elif f.origin != "WGC" or trace_sha256 is not None:
            raise ValueError("invalid evidence source")
        state = {
            "game": f.window.game,
            "session": f.session_id,
            "origin": f.origin,
            "scene": obs.scene,
            "requested": obs.requested,
            "facts": obs.facts,
            "objects": obs.objects,
            "elements": obs.elements,
            "decision": decision.metadata(),
            "handling": handling,
            "review_id": review_id,
        }
        # Scores and elapsed times jitter even on an unchanged screen.
        route = [
            {k: s[k] for k in ("level", "scene", "issues", "rejected", "ood", "decision")}
            for s in assessment.steps
        ]
        # Network latency and a countdown changing on a stable screen are not
        # new training targets unless the IA explicitly requested those fields.
        stable = {
            k: v
            for k, v in obs.facts.items()
            if k in obs.requested or k not in ("latency_ms", "refresh_in_minutes")
        }
        signature = encode(
            [
                {**state, "facts": stable},
                route,
                obs.confidence.scene,
                obs.confidence.fields,
            ]
        )
        # Unknown screens with the same error code can be visually quite different.
        thumb = None
        if obs.scene == "UNKNOWN" or decision.kind == "review":
            import cv2

            thumb = cv2.resize(f.pixels[:, :, :3], (32, 18), interpolation=cv2.INTER_AREA)
        if signature == self._last and (
            thumb is None
            or (self._thumb is not None and cv2.absdiff(self._thumb, thumb).mean() < 10)
        ):
            self.repeated += 1
            return None
        source = {
            "frame": f.frame_id,
            "captured_ns": f.captured_ns,
            "trace_sha256": trace_sha256,
        }
        if f.origin == "WGC" and not review_id:
            # A queued review already owns this image. Other selected live frames
            # keep their v2 observation and can be loaded again with load_sample().
            if self._source is not None and self._source[0] is f:
                path = self._source[1]
            else:
                path = save_trace(obs, self.folder / "samples")
                self._source = f, path
            source["sample"] = path.relative_to(self.folder).as_posix()
        item = {
            "schema": "vision-event.v1",
            "split": "development",
            **state,
            "source": source,
            "steps": assessment.steps,
            "usable_facts": decision.usable_facts(obs),
        }
        with self.path.open("a", encoding="utf8") as out:
            out.write(encode(item) + "\n")
        self._last, self._thumb = signature, thumb
        self.kept += 1
        return self.kept
