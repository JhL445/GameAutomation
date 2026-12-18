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
        self._tail = self._first = None
        self._count = 0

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
        live = f.origin == "WGC"
        context = handling or {}
        # A first "enter" followed by "hold" is a single stationary state.
        # Retry counts, changed observations, decisions and action records remain distinct.
        selection = dict(context)
        if live:
            if selection.get("status") in ("enter", "hold", "tick"):
                selection.pop("status")
                selection.pop("reason", None)
            if "location" in selection:
                loc = dict(selection["location"])
                loc.pop("prior", None)
                if loc.get("status") in ("enter", "hold", "tick"):
                    loc.pop("status")
                    loc.pop("reason", None)
                selection["location"] = loc
        signature = encode(
            [
                {**state, "facts": stable, "handling": selection if live else handling},
                (f.input_ready, f.window.is_foreground, f.window.display_key) if live else None,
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
        protected = live and (
            review_id is not None
            or any(
                context.get(key) is not None
                for key in (
                    "basis",
                    "command",
                    "receipt",
                    "action",
                    "proposal",
                    "intent",
                    "terminal",
                    "error",
                    "after_input",
                    "before_input",
                    "trigger",
                    "detour",
                )
            )
        )
        same = not protected and signature == self._last
        if same and thumb is not None:
            same_view = self._thumb is not None and cv2.absdiff(self._thumb, thumb).mean() < 10
            # A loading animation can change visually every tick. Limit only
            # visual-only changes with an unchanged decision and OOD signature.
            same = same_view or (
                live
                and self._first is not None
                and 0 <= f.captured_ns - self._first.captured_ns < 500_000_000
            )
        if same and live:
            # Keep the last adjacent frame in RAM, never an unbounded video buffer.
            first = self._first
            if (
                first
                and f.frame_id > first.frame_id
                and f.captured_ns > first.captured_ns
                and not _small_change(first, f)
            ):
                self._tail = (assessment, state, trace_sha256)
                self._count += 1
                self.repeated += 1
                return None
        elif same:
            self.repeated += 1
            return None
        self._flush_hold(f, context)
        result = self._emit(assessment, state, trace_sha256)
        self._last, self._thumb = signature, thumb
        self._first = f if live else None
        return result

    def finish(self):
        """Close a final stationary interval without writing a duplicate tail."""
        self._flush_hold(None, {})
        self._first = self._last = self._source = self._thumb = None

    def _flush_hold(self, following, context):
        if self._tail is None:
            return
        assessment, state, digest = self._tail
        first, last = self._first, assessment.observation.frame
        boundary = (
            following is not None
            and following.origin == "WGC"
            and following.session_id == last.session_id
            and following.window.game == last.window.game
            and following.frame_id > last.frame_id
        )
        if boundary:
            # Recover the preceding evidence *before* writing the transition.
            # Only an explicit controller reference can designate an input basis.
            tag = "basis_for" if context.get("basis") == last.frame_id else "before_change"
            state["handling"] = {**(state["handling"] or {}), tag: following.frame_id}
            self._emit(assessment, state, digest)
            self.repeated -= 1
        interval = {
            "session": first.session_id,
            "first": first.frame_id,
            "last": last.frame_id,
            "observations": self._count + 1,
            "merged": self._count - int(boundary),
            "duration_ns": last.captured_ns - first.captured_ns,
            "kept_last": boundary,
        }
        with (self.folder / "holds.jsonl").open("a", encoding="utf8") as out:
            out.write(encode(interval) + "\n")
        self._tail = None
        self._count = 0

    def _emit(self, assessment, state, trace_sha256):
        obs, decision = assessment.observation, assessment.decision
        f = obs.frame
        review_id = state["review_id"]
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
        self.kept += 1
        return self.kept


def _small_change(first, current):
    """Protect small bright changes on otherwise still menus, even on a VP miss."""
    import cv2

    a, b = first.pixels, current.pixels
    if a is None or b is None:
        return False
    if a.shape != b.shape:
        return True
    # Native BGRA input. Ignore alpha, tiny noise and animated backgrounds.
    delta = cv2.absdiff(a, b)
    mask = cv2.inRange(delta, (0, 0, 0, 0), (42, 42, 42, 255))
    changed = mask.size - cv2.countNonZero(mask)
    return 12 <= changed <= max(64, mask.size // 100)
