"""Build local Genshin Lv. edge templates using two annotated, closed practice frames."""

import argparse
import json
from pathlib import Path

import numpy as np

from dataset_paths import DATASET
from scripts.author_la_branches import archived_frame as frame
from visual_processing.demonstration import events
from visual_processing.games.genshin_marks import MODEL, contrast


def fit(entries):
    samples = {}
    root = (DATASET / "genshin" / "practice").resolve()
    for name, (h, w) in (("small", (16, 22)), ("large", (17, 27))):
        spec = entries[name]
        path = (DATASET / spec["path"]).resolve()
        run = path.relative_to(root).parts[0]
        report = json.loads((root / run / "review.json").read_text("utf-8-sig"))
        if report["game"] != "genshin" or report["client"] != "NOT_RUNNING":
            raise ValueError("closed practice required")
        log = events(path)
        if not any(e.get("event") == "practice" and e.get("scene") == "FIGHT" for e in log):
            raise ValueError("fight observation required")
        event = next(
            e for e in log if e["event"] == "frame" and e["frame"]["frame_id"] == spec["frame"]
        )
        x, y = spec["xy"]
        a = contrast(frame(path, event, "genshin").pixels)[y : y + h, x : x + w]
        if a.shape != (h, w) or a.std() < 8:
            raise ValueError("invalid Lv. crop")
        samples[name] = a
    MODEL.parent.mkdir(exist_ok=True, parents=True)
    np.savez_compressed(MODEL, **samples)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--manifest", type=Path, required=True)
    fit(json.loads(p.parse_args().manifest.read_text("utf-8-sig")))
