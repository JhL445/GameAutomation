"""Fit only the two menu headers from reviewed, hash-checked ZZZ v2 samples."""

import argparse
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from dataset_paths import DATASET, dataset_path
from visual_processing.games.zzz import crop, preview
from visual_processing.games.zzz_rewards import MenuHeaders
from visual_processing.levels.zzz import VERSION
from visual_processing.trace import load_sample


def fit(run, destination):
    summary = json.loads((run / "summary.json").read_text(encoding="utf8"))
    if summary["game"] != "zzz" or summary["version"] != VERSION or not summary.get("probe_menus"):
        raise ValueError("expected a version-matched ZZZ menu probe")
    pairs = {row["page"]: row for row in summary["menu_samples"]}
    labels = {
        row["frame"]: row
        for row in map(json.loads, (run / "review.jsonl").read_text(encoding="utf8").splitlines())
    }
    templates = {}
    held = {}
    for page, name in (
        ("events_sample", "EVENTS_LIST"),
        ("fund_sample", "CITY_FUND_LEVELS"),
    ):
        pair = pairs[page]
        for index in ("basis", "frame"):
            row = labels[pair[index]]
            if row["source"] != "codex_visual" or row["gt"] != name or row["run"] != run.name:
                raise ValueError("expected independent review of the frame pair")
            p = (run / row["sample"]).resolve()
            if (
                not p.is_relative_to((run / "daily/samples").resolve())
                or hashlib.sha256((p / "frame.png").read_bytes()).hexdigest() != row["sha256"]
            ):
                raise ValueError("mismatched sample")
            _, f = load_sample(p / "observation.json")
            if f.frame_id != pair[index] or f.window.game != "zzz":
                raise ValueError("wrong source")
            if index == "basis":
                first = f
            else:
                if f.session_id != first.session_id or f.frame_id != first.frame_id + 1:
                    raise ValueError("nonadjacent frames")
        # Reserve the second frame as a same-session sanity check.
        held[name] = f.pixels
        im = preview(first.pixels)
        for i, b in enumerate(MenuHeaders.regions[name]):
            templates[f"{name}_{i}"] = crop(im, b).copy()
    filename = f"menu-headers-{VERSION}.npz"
    with TemporaryDirectory() as tmp:
        fitted = Path(tmp) / filename
        np.savez_compressed(fitted, **templates)
        detector = MenuHeaders(Path(tmp), VERSION)
        for label, pixels in held.items():
            result = detector.read(pixels)
            if result is None or result[0] != label:
                raise ValueError("inconsistent menu header on paired frame")
        with (destination / filename).open("xb") as file:
            file.write(fitted.read_bytes())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=dataset_path)
    args = parser.parse_args()
    fit(args.run, DATASET / "zzz")
