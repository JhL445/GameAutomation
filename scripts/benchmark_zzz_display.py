"""Compare reviewed ZZZ display runs using the same VP, with no input or launch."""

import argparse
import asyncio
import hashlib
import json
from collections import Counter

import cv2
import numpy as np

from dataset_paths import DATASET, dataset_path
from visual_processing import VisualProcessor
from visual_processing.trace import load_sample


def percentiles(values):
    return np.round(np.percentile(values, [50, 95]), 3).tolist() if values else []


def records(path):
    return [json.loads(line) for line in path.read_text(encoding="utf8").splitlines()]


async def score(run, processor):
    labels = {row["frame"]: row for row in records(run / "review.jsonl")}
    daily = run / "daily"
    counts, misses, latency, capture, live = Counter(), [], [], [], []
    expected_size = None
    for row in records(daily / "events.jsonl"):
        n = row["source"]["frame"]
        if n not in labels:
            continue
        gt = labels.pop(n)
        p = (daily / row["source"]["sample"]).resolve()
        if (
            gt["run"] != run.name
            or not p.is_relative_to((daily / "samples").resolve())
            or gt["source"] != "codex_visual"
            or (run / gt["sample"]).resolve() != p.parent
            or hashlib.sha256((p.parent / "frame.png").read_bytes()).hexdigest() != gt["sha256"]
        ):
            raise ValueError("unverified label")
        _, f = load_sample(p)
        if (
            f.frame_id != n
            or f.origin != "REPLAY"
            or f.window.game != "zzz"
            or f.session_id != row["session"]
            or f.pixels.shape != (1080, 1920, 4)
        ):
            raise ValueError("source mismatch")
        size = f.window.client_size
        if expected_size and size != expected_size:
            raise ValueError("mixed resolutions")
        expected_size = size
        o = await processor.process(f, level="L3")
        counts[gt["gt"]] += 1
        if o.scene != gt["gt"]:
            misses.append([n, gt["gt"], o.scene])
        latency.append(o.elapsed_ms)
        capture.append((f.ready_ns - f.captured_ns) / 1e6)
        live.append(row["steps"][0]["elapsed_ms"])
    if labels or not counts:
        raise ValueError("missing samples")
    summary = json.loads((run / "summary.json").read_text(encoding="utf8"))
    return {
        "native": expected_size,
        "labels": dict(counts),
        "frames": len(latency),
        "matched": len(latency) - len(misses),
        "mismatches": misses,
        "replay_l3_ms": percentiles(latency),
        "retained_live_vp_ms": percentiles(live),
        "retained_source_to_raw_ready_ms": percentiles(capture),
        "all_live_vp_by_level_ms": summary["runs"]["daily"]["latency_ms"],
        "live_pipeline_ms": summary["runs"]["daily"].get("pipeline_ms"),
    }


async def compare(runs):
    cv2.setNumThreads(1)
    processor = VisualProcessor(assets=DATASET)
    processor.prepare("zzz")
    return {run.name: await score(run, processor) for run in runs}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("runs", type=dataset_path, nargs="+")
    print(json.dumps(asyncio.run(compare(cli.parse_args().runs)), indent=2))
