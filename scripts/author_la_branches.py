"""Purely offline access to user-provided branch evidence, with no built-in recordings."""

import cv2
from ext_intf.frame_capture import Frame
from ext_intf.window_manager import WindowInfo
from visual_processing.demonstration import load_image
from visual_processing.weights import MODELS
import asyncio
import itertools
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256

from dataset_paths import DATASET, PROJECT

from visual_processing.demonstration import events
from visual_processing.trace import load_sample


def archived_frame(path, event, game):
    """Verify the image digest and strip all live input authority."""
    src = event["frame"]
    if src["game"] != game or src["source"] != "WGC":
        raise ValueError("unexpected source")
    pixels = cv2.cvtColor(load_image(path, event), cv2.COLOR_BGR2BGRA)
    pixels.flags.writeable = False
    rect = tuple(src["client_rect"])
    info = WindowInfo(
        pid=0,
        hwnd=0,
        thread_id=0,
        process_started=0,
        window_class="",
        title="",
        game=game,
        monitor=src["monitor"],
        is_foreground=False,
        client_rect=rect,
        window_rect=rect,
        client_size=tuple(src["client_size"]),
        dpi=event["dpi"],
        dpi_scale=event["dpi"] / 96,
        window_mode="fullscreen_like",
        is_minimized=False,
        is_maximized=False,
        has_frame=False,
        mode_reason="replay",
    )
    frame = Frame(
        src["session_id"],
        src["frame_id"],
        info,
        src["captured_ns"],
        src["received_ns"],
        src["ready_ns"],
        pixels,
        origin="REPLAY",
        input_ready=False,
        reference_size=tuple(src["image_size"]) if "image_size" in src else None,
    )
    return frame


@dataclass(frozen=True)
class Case:
    node: str
    intent: str
    expected: tuple
    train: tuple
    held: tuple
    negative: tuple
    observed: str = "UNKNOWN"


class Cases(dict):
    def __missing__(self, game):
        if game not in ("starrail", "zzz", "wuthering", "genshin", "nte"):
            raise KeyError(game)
        file = PROJECT / ".local/branch-cases.json"
        if not file.is_file():
            raise ValueError("Configure local authoring evidence in .local/branch-cases.json")
        spec = json.loads(file.read_text("utf-8-sig"))[game]

        def point(raw):
            pattern, ids = raw
            if (
                not isinstance(pattern, str)
                or not pattern
                or not isinstance(ids, list)
                or not ids
                or any(type(n) is not int or n < 0 for n in ids)
            ):
                raise ValueError("missing local branch evidence")
            return pattern, tuple(ids)

        case = Case(
            spec["node"],
            spec["intent"],
            tuple(spec["expected"]),
            point(spec["train"]),
            tuple(point(p) for p in spec["held"]),
            point(spec["negative"]),
            spec.get("observed", "UNKNOWN"),
        )
        if not case.held or len(case.train[1]) < 2 or any(len(p[1]) < 2 for p in case.held):
            raise ValueError("independent validation evidence required")
        self[game] = case
        return case


TASKS = Cases()


def one(root, pattern):
    (result,) = root.glob(pattern)
    if not result.resolve().is_relative_to(root.resolve()):
        raise ValueError("outside dataset")
    return result


def load(game, point):
    prefix, numbers = point
    if game == "starrail":
        root = one(DATASET / "visual/starrail", prefix + "*")
        frames = [load_sample(root / f"{i:06}" / "sample.json")[1] for i in numbers]
    elif game == "zzz":
        root = one(DATASET / "zzz-v2", prefix + "*") / "daily"
        rows = [json.loads(line) for line in (root / "events.jsonl").read_text("utf8").splitlines()]
        frames = []
        for i in numbers:
            (row,) = [e for e in rows if e["source"]["frame"] == i]
            path = (root / row["source"]["sample"]).resolve()
            if not path.is_relative_to((root / "samples").resolve()):
                raise ValueError("outside ZZZ samples")
            f = load_sample(path)[1]
            if f.session_id != row["session"]:
                raise ValueError("wrong session")
            frames.append(f)
    else:
        root = one(DATASET / game / "daily", prefix)
        rows = events(root)
        frames = []
        for i in numbers:
            (row,) = [e for e in rows if e.get("event") == "frame" and e["frame"]["frame_id"] == i]
            frames.append(archived_frame(root, row, game))
    if (
        len({f.session_id for f in frames}) != 1
        or any(
            f.origin != "REPLAY" or f.input_ready or f.window.game != game or f.frame_id != n
            for f, n in zip(frames, numbers, strict=True)
        )
        or any(
            a.captured_ns >= b.captured_ns or a.frame_id >= b.frame_id
            for a, b in itertools.pairwise(frames)
        )
    ):
        raise ValueError("wrong evidence order or authority")
    if len(frames) == 3:
        a, b = frames[-2:]
        if a.frame_id + 1 != b.frame_id or b.captured_ns - a.captured_ns >= 1_500_000_000:
            raise ValueError("no contiguous confirmation pair")
    return frames


def identity(frames):
    return {
        "session": frames[0].session_id,
        "hashes": [sha256(f.pixels.tobytes()).hexdigest() for f in frames],
    }


def independent(before, after):
    return before["session"] != after["session"] and not set(before["hashes"]).intersection(
        after["hashes"]
    )


def local_exit(game, w, pair):
    """Recompute the game's own continuation. Never execute the proposal."""
    if game in ("starrail", "zzz"):
        from visual_processing import VisualProcessor

        vp = VisualProcessor(
            assets=DATASET,
            model=MODELS / "starrail/relic-v1.npz",
            guide=MODELS / "starrail/guide-v2.npz",
        )
        a, b = [asyncio.run(vp.process(f, level="L3")) for f in pair]
        if game == "starrail":
            from apps.starrail.live import _signature
            from apps.starrail.route import DailyRoute

            if (
                _signature(a) != _signature(b)
                or b.scene != "BUILD_PLAN"
                or set(b.issues) - {"incomplete_build_plan"}
                or not any(e["id"] == "category_list" for e in b.elements)
            ):
                return None, {
                    "observed": [a.scene, b.scene],
                    "stable": _signature(a) == _signature(b),
                }
            route = DailyRoute(
                {"needs_echo": True},
                now=lambda: datetime(2026, 12, 21, 8, tzinfo=UTC),
                feedback_dir=None,
            )
            route.phase = "select_stage"
            proposal = route._select_stage(b)
            return (b.scene if proposal.intent in ("FIND_ECHO", "ECHO_LIST") else None), {
                "next": proposal.intent
            }
        from apps.zzz.submachines import Daily, stable

        agent = Daily(DATASET / "zzz")
        agent.agent.last = "ENTRY"
        agent.agent.expected = {"READY"}
        if (
            a.scene != b.scene
            or b.scene != "READY"
            or not stable(a, b, "daily")
            or a.issues
            or b.issues
        ):
            return None, {"observed": [a.scene, b.scene]}
        proposal = agent.propose(b)
        return (b.scene if proposal and proposal.intent == "enter_world" else None), {
            "next": getattr(proposal, "intent", None)
        }
    if game == "wuthering":
        from apps.field_single import tab_balance
        from visual_processing.games.resource import Counter
        from visual_processing.games.wuthering import Wuthering

        model = Wuthering(DATASET / "wuthering/field-calibration")
        counter = Counter()
        nums = [tab_balance(model, f.pixels, counter) for f in pair]
        return ("BALANCE" if type(nums[0]) is int and nums[0] == nums[1] else None), {
            "waveplates": nums
        }
    raise ValueError("unknown branch")
