"""Data-only conditional branches for AdaptiveRuleManager.

The author chooses page, probes, cutoffs and quorum. A branch is a navigation
hint, never a controller, action receipt, resource value, or reward result.
"""

import re
from base64 import b64decode, b64encode
from dataclasses import dataclass
from hashlib import sha256

import cv2
import numpy as np

from apps.growth import atomic, read


class StaleBranch(ValueError):
    """An old rule is quarantined until it is re-authored for the current LA."""


def raster(frame, game):
    if frame.window.game != game or frame.origin != "REPLAY" or frame.input_ready:
        raise ValueError("only inert replay frames of this game")
    # Same view as the reviewed PNG, without its compression cost on every frame.
    image = frame.pixels
    h, w = image.shape[:2]
    visible = image[: int(h * 0.962), :, :3]
    if w > 1280:
        visible = cv2.resize(
            visible, (1280, round(visible.shape[0] * 1280 / w)), interpolation=cv2.INTER_AREA
        )
    return cv2.cvtColor(visible, cv2.COLOR_BGR2GRAY)


def parse(answer, allowed):
    if (
        set(answer) != {"choice", "scene", "reason"}
        or answer["choice"] != "propose_patch"
        or answer["scene"] not in allowed
        or not re.fullmatch("[A-Z][A-Z0-9_]{0,63}", answer["scene"])
    ):
        raise ValueError("not a legal patch destination")
    raw = answer["reason"]
    if (
        not isinstance(raw, str)
        or len(raw) > 240
        or not re.fullmatch(r"规则[|][2-5]([|][0-9]{1,4}(,[0-9]{1,4}){4}){2,5}", raw)
    ):
        raise ValueError("invalid branch grammar")
    _, k, *rows = raw.split("|")
    boxes = []
    for row in rows:
        x, y, u, v, t = map(int, row.split(","))
        if not (
            12 <= u - x
            and 12 <= v - y
            and u <= 1000
            and v <= 1000
            and (u - x) * (v - y) <= 120000
            and 55 <= t <= 98
        ):
            raise ValueError("invalid probe")
        if any(max(x, a) < min(u, c) and max(y, b) < min(v, d) for a, b, c, d, _ in boxes):
            raise ValueError("overlapping probes")
        boxes.append((x, y, u, v, t))
    if int(k) > len(boxes):
        raise ValueError("unreachable branch")
    return int(k), tuple(boxes)


def owner(f):
    w = f.window
    return f.session_id, w.game, w.pid, w.hwnd, w.process_started, w.client_rect, w.display_key


@dataclass(frozen=True)
class Branch:
    game: str
    node: str
    intent: str
    scene: str
    quorum: int
    boxes: tuple
    template: np.ndarray

    @classmethod
    def compile(cls, game, node, intent, pages, answer, trigger):
        k, boxes = parse(answer, pages)
        view = raster(trigger, game)
        view.setflags(write=False)
        result = cls(game, node, intent, answer["scene"], k, boxes, view)
        for _, region, _ in result.regions():
            if region.std() < 6:
                raise ValueError("probe lacks visual structure")
        return result

    def regions(self):
        h, w = self.template.shape
        for x, y, u, v, t in self.boxes:
            a, b, c, d = (
                round(x * w / 1000),
                round(y * h / 1000),
                round(u * w / 1000),
                round(v * h / 1000),
            )
            yield (a, b, c, d), self.template[b:d, a:c], t

    def scores(self, frame):
        view = raster(frame, self.game)
        if view.shape != self.template.shape:
            raise ValueError("preview geometry changed")
        # Small, fixed translation tolerance. Never search for the best part
        # of the screen or tune a threshold from the evaluation recording.
        values = []
        for (x, y, u, v), patch, _ in self.regions():
            area = view[max(0, y - 4) : v + 4, max(0, x - 6) : u + 6]
            score = cv2.matchTemplate(area, patch, cv2.TM_CCOEFF_NORMED).max()
            values.append(float(score) * 100)
        return values

    def hit(self, scores):
        return sum(v >= b[-1] for v, b in zip(scores, self.boxes, strict=True)) >= self.quorum

    def evaluate(self, pair, *, node, intent, expected, pending, trigger=None):
        a, b = pair
        if (
            pending is not False
            or node != self.node
            or intent != self.intent
            or self.scene not in expected
            or owner(a) != owner(b)
            or b.frame_id != a.frame_id + 1
            or not 0 < b.captured_ns - a.captured_ns <= 1_500_000_000
            or (
                trigger is not None
                and (
                    owner(trigger) != owner(a)
                    or trigger.frame_id >= a.frame_id
                    or trigger.captured_ns >= a.captured_ns
                )
            )
        ):
            raise ValueError("stale or mismatched handoff")
        scores = [self.scores(f) for f in pair]
        matched = all(self.hit(v) for v in scores)
        return self.scene if matched else None, [[round(x, 1) for x in row] for row in scores]


class BranchTrial:
    """Freeze a replay-only rule after a fresh pair and a real LA continuation."""

    def __init__(self, manager, record, trigger, *, node, intent, pages, pending):
        from apps.claude_channel import event_hash
        from apps.terra import preview

        e = record["event"]
        d = e["data"]
        stats = record["transport"]
        if (
            manager.mode != "replay"
            or pending is not False
            or d["pending"] is not False
            or record["binding"] != event_hash(e)
            or d["phase"] != node
            or d["last_intent"] != intent
            or e["game"] != manager.game
            or e["mode"] != "replay"
            or e["kind"] != "review"
            or d["pages"] != list(pages)
            or e["ref"] != stats["channel_ref"]
            or stats["transport"] != "channels"
            or stats["session_verified"] is not True
            or stats["frame_read"] is not True
            or record["audit"]["source_read"] is not True
            or record["frame_id"] != trigger.frame_id
            or e["preview"] != sha256(preview(trigger.pixels, max_width=1280)).hexdigest()
        ):
            raise ValueError("unverified authoring evidence")
        self.branch = Branch.compile(manager.game, node, intent, pages, record["answer"], trigger)
        self.path = manager.directory / "branches-v1" / (record["binding"] + ".json")
        self.trigger = trigger
        self.session = trigger.session_id
        self.provenance = {
            "binding": record["binding"],
            "answer": record["answer"],
            "source": record["source_sha256"],
            "game": manager.game,
            "node": node,
            "intent": intent,
            "pages": list(pages),
            "session": self.session,
            "shape": list(self.branch.template.shape),
            "template": sha256(self.samples()).hexdigest(),
        }

    def samples(self):
        return b"".join(patch.tobytes() for _, patch, _ in self.branch.regions())

    @classmethod
    def restore(cls, manager, binding, *, node, intent, pages, digest):
        """Rebuild only the selected patches. No training frame or model needed."""
        from apps.claude_authoring import source_hint

        if manager.mode != "replay" or not re.fullmatch("[a-f0-9]{64}", binding):
            raise ValueError("bad branch scope")
        self = cls.__new__(cls)
        self.path = manager.directory / "branches-v1" / (binding + ".json")
        raw = self.path.read_bytes()
        if sha256(raw).hexdigest() != digest:
            raise ValueError("modified rule")
        import json

        data = json.loads(raw)
        info = self.provenance = data["rule"]
        if (
            data["status"] != "validated"
            or data["proof"].get("resumed") is not True
            or info["binding"] != binding
            or info["game"] != manager.game
            or info["node"] != node
            or info["intent"] != intent
            or info["pages"] != list(pages)
        ):
            raise ValueError("invalid branch or LA revision")
        if info["source"] != source_hint(manager.game)[1]:
            raise StaleBranch("invalid branch or LA revision")
        k, boxes = parse(info["answer"], pages)
        height, width = info["shape"]
        if not (1 <= height <= 2048 and 1 <= width <= 1280):
            raise ValueError("invalid shape")
        template = np.zeros((height, width), dtype=np.uint8)
        self.branch = Branch(
            manager.game, node, intent, info["answer"]["scene"], k, boxes, template
        )
        pixels = b64decode(data["samples"], validate=True)
        if sha256(pixels).hexdigest() != info["template"]:
            raise ValueError("damaged sample data")
        offset = 0
        for _, patch, _ in self.branch.regions():
            patch[:] = np.frombuffer(
                pixels, dtype=np.uint8, count=patch.size, offset=offset
            ).reshape(patch.shape)
            offset += patch.size
        if offset != len(pixels):
            raise ValueError("extra samples")
        template.setflags(write=False)
        self.trigger = None
        self.session = info["session"]
        return self

    def handoff(self, pair, continue_local, *, node, intent, expected, pending, training=False):
        if training:
            if self.trigger is None or self.path.exists():
                raise FileExistsError("trial already decided")
        else:
            sealed = read(self.path)
            if (
                sealed.get("status") != "validated"
                or sealed.get("rule") != self.provenance
                or self.session == pair[0].session_id
            ):
                raise ValueError("unvalidated branch or reused recording")
        scene, scores = self.branch.evaluate(
            pair,
            node=node,
            intent=intent,
            expected=expected,
            pending=pending,
            trigger=self.trigger if training else None,
        )
        result = {
            "scores": scores,
            "matched": scene,
            "resumed": False,
            "frames": [f.frame_id for f in pair],
        }
        if scene:
            actual, details = continue_local(scene, pair)
            result.update(local=details, resumed=actual == scene)
        if training:
            atomic(
                self.path,
                {
                    "status": "validated" if result["resumed"] else "rejected",
                    "rule": self.provenance,
                    "proof": result,
                    "samples": b64encode(self.samples()).decode("ascii")
                    if result["resumed"]
                    else "",
                },
            )
        return result
