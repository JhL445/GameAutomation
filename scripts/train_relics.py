"""Fit a local Star Rail glyph model and leave one distinct drop out per fold."""

import argparse
from collections import Counter
import json
import sys

from dataset_paths import dataset_path
from visual_processing.games.relic_model import Classifier, layout
from visual_processing.trace import TRACE_ROOT
from .visual_dataset import _run_key, compare, samples, write_new


def train(root, model):
    groups, runs, hashes = {}, set(), set()
    for label, item, frame in samples(root, "train"):
        expected = label["expected"]
        facts = expected.get("facts", {})
        if (
            expected["scene"] != "RELIC"
            or facts.get("mark") != "none"
            or facts.get("level") != 0
            or facts.get("stars") != 5
        ):
            continue
        runs.add(_run_key(item["source"]))
        hashes.add(label["sha256"])
        # Marked copies, duplicate frames and identical stat lines must not
        # provide a second view of a held-out item.
        key = json.dumps(
            [facts[k] for k in ("set", "slot", "main", "substats")], ensure_ascii=False
        )
        groups.setdefault(key, (frame, facts))
    drops = sorted(groups.values(), key=lambda pair: pair[0].captured_ns)
    if len(drops) < 2:
        raise ValueError("至少需要两件不同的未标记五星遗器。")
    folds, accepted, correct = [], 0, 0
    for i, (frame, facts) in enumerate(drops):
        classifier = Classifier.fit(drops[:i] + drops[i + 1 :])
        predicted, _ = classifier.predict(frame.pixels, layout(frame.pixels))
        expected = {k: facts[k] for k in predicted}
        changes = list(compare(expected, predicted))
        complete = None not in predicted.values() and None not in predicted["substats"]
        accepted += int(complete)
        correct += int(not changes)
        folds.append(
            dict(session=frame.session_id, frame=frame.frame_id, complete=complete, errors=changes)
        )
    final = Classifier.fit(drops)
    final.save(model, runs=runs, hashes=hashes)
    return dict(
        distinct_drops=len(drops),
        runs=len(runs),
        held_out_complete=accepted,
        held_out_correct=correct,
        classes={k: len(v[0]) for k, v in final.groups.items()},
        counts=dict(Counter(d["set"] for _, d in drops)),
        folds=folds,
    )


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf8")
    parser = argparse.ArgumentParser(description="只读训练组，按遗器留一验证。不会运行游戏。")
    parser.add_argument("model", type=dataset_path)
    parser.add_argument("--root", type=dataset_path, default=TRACE_ROOT / "starrail")
    parser.add_argument("--report", type=dataset_path)
    args = parser.parse_args()
    result = train(args.root, args.model)
    if args.report:
        write_new(args.report, result)
    print(json.dumps({k: v for k, v in result.items() if k != "folds"}, ensure_ascii=False))
