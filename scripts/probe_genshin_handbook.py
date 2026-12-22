"""Collect a new-version login and handbook baseline. No resin or commission input."""

import argparse
import itertools
import json
import time
from contextlib import contextmanager
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

from apps.field_route import traverse
from apps.genshin.supervision import Entry
from apps.recovery import Supervisor
from apps.sweep_routes import travel
from apps.terra import Terra
from dataset_paths import DATASET
from ext_intf import Manager, load_profile
from ext_intf.windows import launch_lock
from scripts.daily_sweep import Live
from scripts.run_field import installed
from visual_processing import WindowsOCR
from visual_processing.demonstration import Trace
from visual_processing.games.genshin import Genshin, blessing_prompt, entry_prompt
from visual_processing.games.genshin_menu import handbook
from visual_processing.games.menu_ocr import for_image


class HandbookProbe:
    """Compare old visual anchors but label all new frames with the observed build."""

    game = "genshin"

    def __init__(self, version, reference):
        self.version, self.reference = version, reference
        self.ocr = WindowsOCR()

    def identify(self, frame):
        im = frame.pixels
        if entry_prompt(im, self.ocr, self.reference.templates["LOGIN"]):
            return "genshin"
        if blessing_prompt(im, self.ocr):
            return "blessing"
        if self.match(im, "WORLD"):
            return "WORLD"

    def match(self, im, key, threshold=0.87):
        if key == "WORLD":
            return self.reference._world_icons(im)
        if key not in ("BOOK", "PAGE"):
            return False
        return self.reference.match(im, key, max(0.90, threshold))

    def daily(self, im):
        result = SimpleNamespace(facts={}, issues=[])
        handbook(for_image(im), result)
        return dict(result.facts, issues=result.issues)


@contextmanager
def retained(worker, profile, previous, probe, supervisor):
    """Recover a held, owned 7.3 Welkin receipt, with no authority to claim again."""
    import psutil
    from ext_intf import FrameCapture, WindowManager
    from visual_processing.demonstration import events, load_image
    from visual_processing.games.genshin_menu import welkin_receipt

    base = (DATASET / "genshin" / "calibration").resolve()
    old = (base / previous).resolve()
    if old.parent != base or old.name != previous:
        raise ValueError("invalid calibration")
    record = json.loads((old / "review.json").read_text(encoding="utf8"))
    window = WindowManager(profile).get_info()
    pid = window.pid
    if (
        record["version"] != probe.version
        or record.get("disposition") not in ("hold", "escalate")
        or record["owner"] != [pid, window.hwnd, window.process_started]
        or worker.manager.status()["state"] != "ON_TARGET"
        or Path(psutil.Process(pid).exe()) != profile.executable
    ):
        raise ValueError("retained process changed")
    origin = old / "entry-0"
    segments = sorted(old.glob("entry-*"))
    rows = [(p, e) for p in segments for e in events(p)]
    claims = [(p, e) for p, e in rows if e.get("intent") == "blessing" and e["event"] == "decision"]
    if len(claims) != 1 or any(e.get("intent") == "welkin_receipt" for _, e in rows):
        raise ValueError("wrong receipt history")
    origin, decision = claims[0]
    command = decision["command"]
    sent = [
        e
        for p, e in rows
        if p == origin
        and e["event"] == "receipt"
        and e["frame_id"] == command["frame_id"]
        and e["session_id"] == command["session_id"]
    ]
    before = [e for p, e in rows if p == origin and e["event"] == "frame"][-2:]
    if (
        len(sent) != 1
        or sent[0]["state"] != "SENT"
        or command["box_client"] != [954, 851, 962, 859]
        or not 0 < time.perf_counter_ns() - sent[0]["completed_ns"] < 900_000_000_000
        or len(before) != 2
        or not all(
            e["frame"]["pid"] == pid and blessing_prompt(load_image(origin, e), probe.ocr)
            for e in before
        )
    ):
        raise ValueError("unverified Welkin submission")
    tail, final = [pair for pair in rows if pair[1]["event"] == "frame"][-1]
    if (
        final["frame"]["session_id"] != command["session_id"]
        or final["frame"]["pid"] != pid
        or final["frame"]["captured_ns"] <= sent[0]["completed_ns"]
        or not welkin_receipt(for_image(load_image(tail, final)))
    ):
        raise ValueError("receipt not archived")
    with FrameCapture(profile, reference_1080=True, shared=True, fps=3) as camera:
        a, b = camera.read(), camera.read()
        if not (
            a.session_id == b.session_id
            and a.frame_id + 1 == b.frame_id
            and all(
                f.input_ready
                and f.origin == "WGC"
                and f.window.is_foreground
                and [f.window.pid, f.window.hwnd, f.window.process_started] == record["owner"]
                and welkin_receipt(for_image(f.pixels))
                for f in (a, b)
            )
        ):
            raise ValueError("Welkin receipt changed")
        decision = supervisor.advisor.review(
            "genshin",
            "world",
            "timeout",
            1,
            1,
            b,
            control={
                "episode": b.session_id,
                "state": "world.WELKIN_RECEIPT",
                "observed": "WELKIN_RECEIPT",
                "allowed": ["recover", "hold", "escalate"],
                "targets": {"recover": ["WELKIN_RECEIPT"]},
                "detail": "首笔空月已核实，核对获得90和点击空白区域继续。仅关闭回执，核实世界后打开手册，不领委托或花树脂。",
            },
        )
    if not decision or decision["choice"] != "recover" or decision["scene"] != "WELKIN_RECEIPT":
        raise ValueError("unapproved receipt")
    supervisor.reviews.append(decision)
    try:
        yield window
    finally:
        if not worker.hold_owned and psutil.Process(pid).create_time() == window.process_started:
            worker.manager.close(expected_pid=pid)


def run(session, previous=None):
    profile = load_profile("genshin")
    version = installed(profile)
    if version != "7.3.0":
        raise ValueError("This calibration session targets 7.3.0 only")
    model = Genshin()
    model.load_entry(DATASET / "genshin" / "field-calibration")
    if "LOGIN" not in model.templates:
        raise ValueError("Verified local login anchors are required")
    probe = HandbookProbe(version, model)
    worker = Live(Event(), terra=True, terra_session=session, record=True)
    worker.manager = Manager(profile)
    if not previous and worker.manager.status()["state"] != "NOT_RUNNING":
        raise ValueError("existing game instance")
    folder = DATASET / "genshin" / "calibration" / uuid4().hex
    print(folder, flush=True)
    supervisor = Supervisor(
        "genshin",
        Terra.configured("live", game="genshin", session=session),
        owned=True,
        check=worker.check,
    )
    counter = itertools.count()

    def guard():
        worker.check()
        if installed(profile) != version:
            raise ValueError("version changed during calibration")

    def trace():
        return Trace(folder / f"entry-{next(counter)}", "genshin", source="local", version=version)

    context = (
        retained(worker, profile, previous, probe, supervisor)
        if previous
        else worker.owned(profile, print)
    )
    with context as window:
        owner = window.pid, window.hwnd, window.process_started
        print("owned", owner, flush=True)
        try:
            entry = Entry(supervisor, trace)
            if previous:
                entry.sent_once("blessing")
                entry.trace.append("restored", source=previous)
            travel(
                profile,
                owner,
                probe.identify,
                ("genshin", "WORLD"),
                guard,
                timeout=30 if previous else 170,
                entry=entry,
            )
            frame = traverse(
                profile,
                owner,
                probe,
                (("WORLD", "field_guide"), ("BOOK", (145, 170)), ("DAILY", None)),
                folder / "book",
                guard=guard,
                supervisor=supervisor,
            )
            print(json.dumps(probe.daily(frame.pixels), ensure_ascii=False), flush=True)
        finally:
            worker.hold_owned = supervisor.preserve
            result = dict(version=version, reference=probe.reference.version, owner=owner)
            supervisor.archive(result)
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "review.json").write_text(
                json.dumps(result, ensure_ascii=False), encoding="utf8"
            )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--execute", action="store_true", required=True)
    cli.add_argument("--terra-session", required=True)
    cli.add_argument("--resume-blessing", help="Retained calibration ID for the 90-gem receipt")
    args = cli.parse_args()
    # Manager.launch owns the per-game lock.
    with launch_lock("launcher.sweep"):
        run(args.terra_session, args.resume_blessing)
