"""Opt-in local inbox for external annotation. Never sends input or changes a decision."""

import hashlib
import json
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from apps.vision_triage import Assessment, Decision, step


def encode(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def validate(labels, game):
    """Only structured observations may enter the development dataset."""
    if (
        not isinstance(labels, dict)
        or not isinstance(labels.get("scene"), str)
        or not re.fullmatch("[A-Z][A-Z0-9_]{0,63}", labels["scene"])
    ):
        raise ValueError("expected scene label")
    allowed = {"scene"}
    if game == "starrail":
        allowed.update(("phase", "mark"))
        if "mark" in labels and (
            labels["scene"] != "RELIC"
            or labels["mark"] not in ("none", "discard", "lock", "uncertain")
        ):
            raise ValueError("invalid equipment mark")
        if "phase" in labels and (
            labels["scene"] != "UNKNOWN"
            or labels["phase"]
            not in (
                "startup_warning",
                "startup_animation",
                "title_animation",
                "black_screen",
            )
        ):
            raise ValueError("unexpected phase")
    elif game == "zzz":
        allowed.update(("engagement", "power", "mark"))
        if "engagement" in labels and (
            labels["scene"] not in {"DAILY_START", "DAILY_200", "DAILY_300", "DAILY_FULL", "DONE"}
            or type(labels["engagement"]) is not int
            or labels["engagement"] not in (100, 200, 300, 400)
        ):
            raise ValueError("invalid engagement")
        if "power" in labels and (
            labels["scene"] not in {"DISC_STAGE", "DISC_TEAM", "DISC_RESULT"}
            or type(labels["power"]) is not int
            or not 0 <= labels["power"] <= 999
        ):
            raise ValueError("invalid power")
        if "mark" in labels and (
            labels["scene"] != "DISC_DETAIL"
            or labels["mark"] not in ("new", "discard", "lock", "uncertain")
        ):
            raise ValueError("invalid disc mark")
    elif game in ("nte", "genshin"):
        from apps.node_control import profile

        scenes = {key.split(".")[1] for key in profile(game).views}
        if labels["scene"] not in scenes | {"UNKNOWN"}:
            raise ValueError("unknown game screen")
        counters = (
            {
                "commission_rewards": ({"DAILY"}, 4),
                "resin_progress": ({"DAILY"}, 120),
                "resin_balance": ({"RESIN"}, 200),
            }
            if game == "genshin"
            else {
                "energy": (
                    {"COIN", "CLOCK", "DOVE", "DROPS", "SINGLE", "DOUBLE", "DOVE40", "DOVE80"},
                    360,
                ),
                "activity": ({"DAILY20", "DAILY_DONE"}, 100),
                "boxes": ({"DAILY_DONE"}, 5),
            }
        )
        allowed.update(counters)
        for name, (views, limit) in counters.items():
            if name in labels and (
                labels["scene"] not in views
                or type(labels[name]) is not int
                or not 0 <= labels[name] <= limit
            ):
                raise ValueError("invalid reviewed counter")
    elif game == "wuthering":
        allowed.update(("activity", "active_slot", "marker_present"))
        if "activity" in labels and (
            labels["scene"] != "DAILY"
            or type(labels["activity"]) is not int
            or not 0 <= labels["activity"] <= 999
        ):
            raise ValueError("expected displayed activity")
        if "active_slot" in labels and (
            labels["scene"] not in ("FIGHT", "START")
            or type(labels["active_slot"]) is not int
            or not 1 <= labels["active_slot"] <= 3
        ):
            raise ValueError("expected slot")
        if "marker_present" in labels and type(labels["marker_present"]) is not bool:
            raise ValueError("expected marker flag")
    else:
        raise ValueError("unsupported game")
    if labels.keys() - allowed:
        raise ValueError("unsupported label")


class ReviewInbox:
    """One immutable record per frame. Labels are distinct from the prediction."""

    def __init__(self, root):
        self.root = Path(root)

    def record(self, assessment, *, trace_sha256=None, context=None):
        import cv2

        obs = assessment.observation
        f = obs.frame
        if f.origin not in ("WGC", "REPLAY") or f.window.game not in (
            "starrail",
            "wuthering",
            "zzz",
            "genshin",
            "nte",
        ):
            raise ValueError("unexpected source")
        ok, buf = cv2.imencode(".png", f.pixels, [cv2.IMWRITE_PNG_COMPRESSION, 1])
        if not ok:
            raise ValueError("cannot encode evidence")
        image = buf.tobytes()
        key = digest(image)
        source = {
            "game": f.window.game,
            "origin": f.origin,
            "session": f.session_id,
            "frame": f.frame_id,
            "captured_ns": f.captured_ns,
            "trace_sha256": trace_sha256,
            "image_sha256": key,
        }
        case = digest(encode(source).encode())
        folder = self.root / case
        request = {
            "schema": "vision-review.v1",
            "id": case,
            "source": source,
            "steps": assessment.steps,
            "kind": assessment.decision.kind,
            "observation": {
                "scene": obs.scene,
                "facts": obs.facts,
                "objects": obs.objects,
            },
            "context": context,
            "split": "development",
        }
        self.root.mkdir(exist_ok=True, parents=True)
        if not folder.exists():
            with TemporaryDirectory(dir=self.root, prefix=".writing-") as temp:
                p = Path(temp)
                try:
                    self.archive_image(source)
                except (ValueError, FileNotFoundError):
                    (p / "frame.png").write_bytes(image)
                else:
                    (p / "frame.ref.json").write_text(encode({"sha256": key}), encoding="utf8")
                (p / "request.json").write_text(encode(request), encoding="utf8")
                p.rename(folder)
        elif self.request(case)["kind"] != request["kind"]:
            raise ValueError("use a new inbox for new predictions")
        return case

    def archive_image(self, source):
        """Only allow the canonical original for this exact local replay frame."""
        base = self.root.resolve()
        session, number = source["session"], source["frame"]
        if (
            base.name != "inbox"
            or base.parent.parent.name != "vp-bench"
            or source["origin"] != "REPLAY"
            or source["game"] != "starrail"
            or source["image_sha256"] != source["trace_sha256"]
            or not re.fullmatch("[a-zA-Z0-9_-]{1,80}", session)
            or type(number) is not int
            or number < 1
        ):
            raise ValueError("not a local replay reference")
        archive = base.parent.parent.parent
        image = archive / "visual" / "starrail" / session / f"{number:06d}" / "frame.png"
        if (
            image.resolve(strict=True) != image
            or digest(image.read_bytes()) != source["image_sha256"]
        ):
            raise ValueError("invalid original evidence")
        return image

    def image_path(self, case):
        if not re.fullmatch("[0-9a-f]{64}", case):
            raise ValueError("invalid case id")
        p = self.root / case
        if (p / "frame.ref.json").is_file():
            source = read(p / "request.json")["source"]
            if read(p / "frame.ref.json") != {"sha256": source["image_sha256"]}:
                raise ValueError("invalid evidence reference")
            return self.archive_image(source)
        return p / "frame.png"

    def request(self, case):
        if not re.fullmatch("[0-9a-f]{64}", case):
            raise ValueError("invalid case id")
        p = self.root / case
        req = read(p / "request.json")
        if (
            req["id"] != case
            or digest(encode(req["source"]).encode()) != case
            or digest(self.image_path(case).read_bytes()) != req["source"]["image_sha256"]
        ):
            raise ValueError("incorrect review source")
        return req

    def pending(self):
        for p in sorted(self.root.glob("*/request.json")):
            if not (p.parent / "label.json").exists():
                req = self.request(p.parent.name)
                if req["kind"] == "review":
                    yield req

    def label(self, case, image_sha256, labels, *, author, note):
        req = self.request(case)
        if (
            not isinstance(note, str)
            or not note.strip()
            or image_sha256 != req["source"]["image_sha256"]
            or author not in ("codex", "human", "external", "prior_annotation")
            or (req["kind"] == "review" and author == "prior_annotation")
        ):
            raise ValueError("unverified review")
        validate(labels, req["source"]["game"])
        with (self.root / case / "label.json").open("x", encoding="utf8") as out:
            out.write(
                encode(
                    {
                        "id": case,
                        "image_sha256": image_sha256,
                        "author": author,
                        "labels": labels,
                        "note": note,
                    }
                )
            )

    def export(self, path):
        """Export labeled cases only. Keep local hypotheses out of the label column."""
        if Path(path).name != str(path) or Path(path).suffix != ".jsonl":
            raise ValueError("choose a new jsonl filename within the inbox")
        items = []
        for p in sorted(self.root.glob("*/label.json")):
            case = p.parent.name
            req = self.request(case)
            answer = read(p)
            if answer["id"] != case or answer["image_sha256"] != req["source"]["image_sha256"]:
                raise ValueError("label mismatch")
            validate(answer["labels"], req["source"]["game"])
            items.append(
                encode(
                    {
                        **answer,
                        "split": "development",
                        "source": req["source"],
                        "image": Path(os.path.relpath(self.image_path(case), self.root)).as_posix(),
                        "history": f"{case}/request.json",
                    }
                )
            )
        with (self.root / path).open("x", encoding="utf8") as out:
            for row in items:
                out.write(row + "\n")
        return len(items)


class StreamReviewer:
    """IA-side debounce. Call on consumed items only. Keep one instance per stream."""

    def __init__(self, inbox, *, wait_seconds=12, events=None):
        self.events = events
        self.inbox = inbox
        self.wait_ns = int(wait_seconds * 1e9)
        self.reset()

    def reset(self):
        self.episode = None
        self.problem = None
        self.count = 0
        self.last_ns = None
        self.sent = False
        self.wait_start = None
        self.steps = []

    def consume(self, item, *, trace_sha256=None, handling=None):
        obs, d = item.observation, item.decision
        if d is None:
            raise ValueError("requires an IA assessment")
        f = obs.frame
        episode = (f.window.game, f.origin, f.session_id, obs.requested)
        if episode != self.episode:
            self.reset()
            self.episode = episode
        if self.last_ns is not None and f.captured_ns <= self.last_ns:
            return None
        if self.last_ns is not None and f.captured_ns - self.last_ns > 3_000_000_000:
            self.reset()
            self.episode = episode
        self.last_ns = f.captured_ns
        key = self._review(obs, d, episode, trace_sha256, handling)
        if self.events is not None and not (self.sent and not key):
            if key and d.kind == "wait":
                d = Decision("review", "transition_timeout")
            self.events.record(
                Assessment(obs, (step(obs, d),), d),
                trace_sha256=trace_sha256,
                handling=handling,
                review_id=key,
            )
        return key

    def _review(self, obs, d, episode, trace_sha256, handling):
        f = obs.frame
        if d.kind in ("accept", "partial"):
            self.reset()
            self.episode = episode
            self.last_ns = f.captured_ns
            return None
        self.steps = (self.steps + [dict(step(obs, d), frame_id=f.frame_id)])[-6:]
        if d.kind == "upgrade":
            return None
        problem = (obs.scene, d.reason, tuple(obs.issues)) if d.kind == "review" else ("wait",)
        if self.problem != problem:
            self.count = 0
            self.problem = problem
            self.sent = False
        if d.kind == "wait":
            self.count = 0
            if self.wait_start is None:
                self.wait_start = f.captured_ns
            if f.captured_ns - self.wait_start < self.wait_ns:
                return None
            d = Decision("review", "transition_timeout")
            self.steps[-1]["decision"] = d.metadata()
        else:
            self.wait_start = None
            self.count += 1
            if self.count < 2:
                return None
        if self.sent:
            return None
        key = self.inbox.record(
            Assessment(obs, tuple(self.steps), d),
            trace_sha256=trace_sha256,
            context=handling,
        )
        self.sent = True
        return key
