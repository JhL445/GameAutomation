"""Offline regression for a successful ZZZ free-daily capture. No input backend."""

import argparse
import asyncio
import json
from dataclasses import asdict

from dataset_paths import DATASET, dataset_path
from apps.zzz import vision_policy
from apps.zzz.submachines import LocalAgent
from visual_processing import VisualProcessor
from visual_processing.trace import load_sample

ASSETS = DATASET


async def replay(run, assets=ASSETS):
    daily = run / "daily"
    vp = VisualProcessor(assets=assets)
    agent = LocalAgent(assets / "zzz")
    locator = agent.workflow.locator
    steps = []
    count = 0
    for line in (daily / "events.jsonl").read_text(encoding="utf8").splitlines():
        e = json.loads(line)
        h = e["handling"]
        if h.get("calibration"):
            break
        path = (daily / e["source"]["sample"]).resolve()
        if not path.is_relative_to((daily / "samples").resolve()):
            raise ValueError("sample outside run")
        old, frame = load_sample(path)
        if (
            frame.origin != "REPLAY"
            or frame.window.game != "zzz"
            or frame.frame_id != e["source"]["frame"]
            or frame.session_id != e["session"]
        ):
            raise ValueError("unexpected sample identity")
        o = await vp.process(frame, level=old["level"])
        point = locator.observe(o, vision_policy.decide(o))
        proposal = agent.observe(o, point)
        pred = json.loads(json.dumps(asdict(proposal))) if proposal else None
        count += 1
        if (
            agent.reason
            or h.get("proposal") != pred
            or o.scene != e["scene"]
            or point.node != h["node"]
        ):
            raise ValueError(f"first mismatch at {frame.frame_id}: {o.scene} {point.node} {pred}")
        if h.get("before_input") and h.get("error") == "STALE_FRAME":
            agent.offer = agent.previous = None
            continue
        if h.get("terminal"):
            if agent.workflow.current != "A7" or o.scene != "DONE":
                raise ValueError("missing verified end")
            return {"checked": count, "confirmed_inputs": steps, "end": o.scene}
        if proposal:
            cmd = h["command"]
            if (
                cmd["origin"] != "WGC"
                or cmd["session_id"] != frame.session_id
                or cmd["frame_id"] != frame.frame_id
                or cmd["captured_ns"] != frame.captured_ns
                or cmd["operation"] != proposal.operation
                or cmd["box_client"] != proposal.box
                or h["basis"] + 1 != frame.frame_id
            ):
                raise ValueError(f"recorded command mismatch at {frame.frame_id}")
            agent.confirm(h["receipt"])
            steps.append(proposal.intent)
    raise ValueError("incomplete daily trace")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=dataset_path)
    args = parser.parse_args()
    print(json.dumps(asyncio.run(replay(args.run)), ensure_ascii=False))
