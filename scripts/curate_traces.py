"""Offline trace curation. Writes training indexes and a deletion proposal, never game inputs."""

from dataset_paths import DATASET, dataset_path

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path
import re

ROOT = DATASET
GAMES = ("starrail", "zzz", "wuthering", "genshin", "nte")


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def rows(path):
    return [json.loads(s) for s in path.read_text(encoding="utf8").splitlines() if s]


def write(path, data):
    with path.open("w", encoding="utf8") as out:
        for row in data:
            print(json.dumps(row, ensure_ascii=False, separators=(",", ":")), file=out)


def key(frame):
    return frame.get("session_id"), frame.get("frame_id")


def pin(log, referenced):
    """Keep temporal pairs, decision context, outcomes, and both sides of state changes."""
    frames, keep, previous, index = [], set(), None, -1
    for e in log:
        kind = e["event"]
        if kind == "frame":
            frames.append(e)
            index += 1
            if e["sha256"] in referenced:
                keep.add(index)
        elif kind == "prediction":
            state = tuple(
                e.get(k) for k in ("scene", "slot", "expected", "matched", "value", "facts")
            )
            if state != previous:
                keep.update((index - 1, index))
            previous = state
        elif kind != "begin":
            keep.update(range(index - 1, index + 3))
    keep.update((0, 1, len(frames) - 2, len(frames) - 1))
    ids = {key(e["command"]) for e in log if e["event"] == "decision"}
    # A timeout may span many similar frames. Keep the *first* rejection
    # in addition to the last pair and input boundaries.
    for e in log:
        if e.get("event") == "stop":
            for group in ("first_frames", "final_frames"):
                ids.update((e.get("session_id"), n) for n, _ in e.get(group, []))
    for idx, e in enumerate(frames):
        if key(e["frame"]) in ids:
            keep.update(range(idx - 1, idx + 3))
    return frames, keep


def similar(a, b):
    """Limit both global motion and small UI changes such as reward counters."""
    import cv2
    import numpy as np

    diff = cv2.absdiff(a, b)
    blocks = cv2.resize(diff, (40, 24), interpolation=cv2.INTER_AREA)
    return (
        diff.mean() < 4.0
        and np.mean(diff > 22) < 0.025
        and np.count_nonzero(blocks.max(axis=2) > 42) < 4
    )


def thumbnail(data):
    import cv2
    import numpy as np

    im = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_REDUCED_COLOR_8)
    return cv2.resize(im, (160, 96), interpolation=cv2.INTER_AREA)


def inventory(root):
    for game in GAMES:
        for directory, _, files in os.walk(root / game):
            if "events.jsonl" in files:
                path = Path(directory) / "events.jsonl"
                log = rows(path)
                if log and log[0].get("schema") == "gameplay-trace/v1":
                    assert log[0]["game"] == game
                    yield path, log


def collect(root, out, cache=None):
    import cv2

    cv2.setNumThreads(1)
    out.mkdir(parents=True, exist_ok=False)
    actions, candidates, images, by_id = [], [], [], {}
    protected = set()
    for file in root.rglob("*.json"):
        if "curated" not in file.as_posix():
            protected.update(re.findall(r"\b[0-9a-f]{64}\b", file.read_text(encoding="utf8")))
    if cache:
        import numpy as np

        bank = np.load(cache, allow_pickle=False)
        features = dict(zip(bank["hashes"], bank["ims"]))
    else:
        features = {}

    def add(game, path, digest, frame, role, **extra):
        row = dict(
            game=game,
            image=path.relative_to(root).as_posix(),
            sha256=digest,
            session=frame["session_id"],
            frame=frame["frame_id"],
            ns=frame["captured_ns"],
            role=role,
            **extra,
        )
        images.append(row)
        by_id[key(frame)] = row
        return row

    for file, log in inventory(root):
        meta, base = log[0], file.parent
        game = meta["game"]
        frames, keep = pin(log, protected)
        # Never shorten labelled demos or the timing benchmark's continuous stream.
        protect = (
            meta.get("source") != "local"
            or "party_fast" in file.parts
            or "sim_party_fast" in file.parts
            or any(e["event"] in ("label", "error", "timing") for e in log)
        )
        ref = visual = None
        last = representative = None
        digest = sha256(file.read_bytes()).hexdigest()
        for idx, e in enumerate(frames):
            path = base / e["file"]
            if not re.fullmatch(r"[0-9]+\.jpg", e["file"]):
                raise ValueError(path)
            h, frame = e["sha256"], e["frame"]
            feature = features.get(h)
            if feature is None:
                data = path.read_bytes()
                if sha256(data).hexdigest() != h:
                    raise ValueError(path)
                feature = thumbnail(data)
            duplicate = (
                last is not None
                and frame["session_id"] == last["session_id"]
                and 0 <= frame["captured_ns"] - last["captured_ns"] < 1_000_000_000
                and similar(feature, ref)
            )
            if not protect and idx not in keep and duplicate:
                candidates.append(
                    dict(
                        image=path.relative_to(root).as_posix(),
                        sha256=h,
                        log_sha256=digest,
                        representative=representative,
                        size=path.stat().st_size,
                    )
                )
                continue
            representative = path.name
            last, ref = frame, feature
            # Tighter training subset. Retain extra temporal neighbours only for replay.
            changed = visual is None or cv2.absdiff(visual, feature).mean() >= 14
            if changed:
                visual = feature
            add(
                game,
                path,
                h,
                frame,
                "change" if changed or idx == len(frames) - 1 else "context",
                segment=base.relative_to(root).as_posix(),
                version=meta.get("version"),
            )
        for decision in [e for e in log if e["event"] == "decision"]:
            cmd = decision["command"]
            receipt = next((e for e in log if e["event"] == "receipt" and key(e) == key(cmd)), None)
            label = next(
                (
                    e
                    for e in reversed(log)
                    if e["event"] in ("prediction", "label")
                    and e.get("at_ns", 0) <= decision.get("at_ns", 0)
                ),
                None,
            )
            basis = next(item for item in frames if key(item["frame"]) == key(cmd))
            assert basis["frame"]["captured_ns"] == cmd["captured_ns"]
            actions.append(
                (
                    key(cmd),
                    dict(
                        game=game,
                        basis=(base / basis["file"]).relative_to(root).as_posix(),
                        log=file.relative_to(root).as_posix(),
                        source=meta["source"],
                        decision=decision,
                        receipt=receipt,
                        observation=label,
                        feedback=[
                            e
                            for e in log
                            if e["event"] in ("error", "stop", "result", "verified", "item_result")
                        ],
                    ),
                )
            )

    # Star Rail has a second schema. Resolve the sample ID against the capture, not list order.
    for file in (root / "visual/starrail").rglob("sample.json"):
        sample = read(file)
        path = file.parent / sample["trace"]["image"]
        if sha256(path.read_bytes()).hexdigest() != sample["trace"]["sha256"]:
            raise ValueError(path)
        add(
            "starrail",
            path,
            sample["trace"]["sha256"],
            sample["source"],
            "change",
            annotations=[
                p.relative_to(root).as_posix() for p in file.parent.glob("*.json") if p != file
            ],
        )
    for file in sorted(root.glob("route-*.jsonl")):
        log = rows(file)
        for idx, e in enumerate(log):
            if not e.get("sample") or not e.get("intent"):
                continue
            path = root / Path(e["sample"].replace("\\", "/")) / "sample.json"
            if not path.is_file():
                continue
            ident = key(read(path)["source"])
            receipt = log[idx + 1].get("receipt") if idx + 1 < len(log) else None
            if receipt and key(receipt) != ident:
                receipt = None
            actions.append(
                (
                    ident,
                    dict(
                        game="starrail",
                        log=file.name,
                        source="route",
                        decision=e,
                        receipt=receipt,
                        observation=e.get("facts"),
                    ),
                )
            )
    for file in (root / "visual/starrail").rglob("action.json"):
        e = read(file)
        src = read(file.parent / "sample.json")["source"]
        actions.append(
            (
                key(src),
                dict(
                    game="starrail",
                    log=file.relative_to(root).as_posix(),
                    source="annotation",
                    decision=e,
                    receipt=e.get("receipt"),
                ),
            )
        )
    return finish(root, out, images, by_id, actions, candidates)


def examples(root, out, decisions):
    """Explicit labels and successful combat episodes only. A SENT click alone is not a win."""
    reviews = {}
    for review in (root / "zzz").glob("*/review.json"):
        for step in read(review).get("steps", []):
            if step.get("verified") is True:
                reviews[review.parent / step["segment"]] = step
    summaries = {
        file.parent: read(file) for game in GAMES for file in (root / game).rglob("summary.json")
    }
    labels = root / "curation-labels.json"
    supervised = read(labels) if labels.exists() else {}
    selected, review_only = [], []
    seen = set()
    for row in decisions:
        path = (root / row["log"]).parent
        outcome = summaries.get(path.parent, {})
        manual = supervised.get(path.relative_to(root).as_posix())
        reason = None
        if row["status"] != "sent" or row["after"] is None:
            reason = "no_receipt_or_followup"
        elif manual and manual["class"] == "negative":
            reason = manual["reason"]
        elif outcome.get("stop") or outcome.get("verified") is False:
            reason = "incomplete_episode"
        if reason:
            review_only.append(dict(row, reason=reason))
            continue
        label = None
        if manual and manual["class"] == "positive":
            label = manual["reason"]
        elif row["source"] == "annotation":
            label = "annotated_transition"
        elif path in reviews:
            label = "reviewed_step"
        elif outcome.get("verified") is True and row["decision"].get("intent") in (
            "START",
            "FIGHT",
            "ECHO",
        ):
            label = "cleared_combat"
        if label:
            # Identical input with a different operation remains a separate decision.
            d = row["decision"]
            cmd = d.get("command", {})
            signature = (
                row["game"],
                row["sha256"],
                d.get("intent"),
                cmd.get("operation"),
                str(cmd.get("box_client") or d.get("xy_client")),
            )
            if signature not in seen:
                selected.append(dict(row, evidence=label))
                seen.add(signature)
    write(out / "training.jsonl", selected)
    write(out / "review.jsonl", review_only)
    return {
        "training": len(selected),
        "review": len(review_only),
        "training_by_game": dict(Counter(x["game"] for x in selected)),
    }


def finish(root, out, images, by_id, actions, candidates):
    from bisect import bisect_right

    sessions = defaultdict(list)
    by_hash = {}
    for item in images:
        sessions[item["session"]].append((item["ns"], item["image"]))
        by_hash[item["sha256"]] = item["image"]
    for group in sessions.values():
        group.sort()
    indexed, context = {}, []
    by_name = {x["image"]: x for x in images}
    for ident, action in actions:
        current = by_name[action["basis"]] if "basis" in action else by_id.get(ident)
        receipt = action["receipt"]
        decision = action["decision"]
        if not current:
            raise ValueError("missing decision frame")
        after = None
        matched = receipt and key(receipt) == ident and receipt.get("state") == "SENT"
        if matched:
            group = sessions[ident[0]]
            pos = bisect_right(group, (receipt["completed_ns"], "\uffff"))
            if pos < len(group):
                after = group[pos][1]
        for result in action.get("feedback", ()):
            hit = by_id.get((ident[0], result.get("frame_id")))
            if matched and hit and hit["ns"] > receipt["completed_ns"]:
                after = hit["image"]
        if action["source"] == "annotation":
            after = by_hash.get(decision.get("result_sha256"), after)
        sample = dict(
            action,
            image=current["image"],
            sha256=current["sha256"],
            session=ident[0],
            frame=ident[1],
            after=after,
            status="sent" if matched else "review",
        )
        current["role"] = "decision"
        if ident in indexed:
            indexed[ident].setdefault("additional_records", []).append(action)
        else:
            indexed[ident] = sample
    # Demo overlays can mirror a real receipt. Keep the link without weighting it twice.
    for file in (root / "demo").glob("*/events.jsonl"):
        for row in rows(file):
            kind = row.get("kind")
            if kind not in (
                "decision",
                "receipt",
                "hold",
                "reviewed",
                "recheck",
                "plan",
                "recovery",
            ):
                continue
            ident = (row.get("session"), row.get("frame")) if kind == "decision" else key(row)
            if ident in indexed and kind in ("decision", "receipt"):
                indexed[ident].setdefault("demo_refs", []).append(
                    [file.parent.name, row.get("seq")]
                )
            else:
                context.append({"log": file.relative_to(root).as_posix(), "record": row})
    decisions = list(indexed.values())
    visuals = {}
    for row in images:
        if row["role"] != "context":
            visuals.setdefault((row["game"], row["sha256"]), row)
    for name, data in (
        ("decisions", decisions),
        ("images", images),
        ("vision", visuals.values()),
        ("context", context),
        ("prune", candidates),
    ):
        write(out / (name + ".jsonl"), data)
    report = dict(
        kept=len(images),
        vision=len(visuals),
        decisions=len(decisions),
        sent=sum(x["status"] == "sent" for x in decisions),
        after=sum(bool(x["after"]) for x in decisions),
        proposed=len(candidates),
        bytes=sum(x["size"] for x in candidates),
        per_game={
            g: dict(
                kept=sum(x["game"] == g for x in images),
                vision=sum(x["game"] == g for x in visuals.values()),
                decisions=sum(x["game"] == g for x in decisions),
                proposed=sum(x["image"].split("/")[0] == g for x in candidates),
            )
            for g in GAMES
        },
    )
    report.update(examples(root, out, decisions))
    (out / "report.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    print(report)


def verify(root, out):
    """Check a frozen index against local evidence. Never drive the game."""
    from concurrent.futures import ThreadPoolExecutor

    root = root.resolve()
    images = rows(out / "images.jsonl")
    by_image = {x["image"]: x for x in images}

    def check_image(row):
        path = (root / row["image"]).resolve()
        if not path.is_relative_to(root) or sha256(path.read_bytes()).hexdigest() != row["sha256"]:
            raise ValueError(f"Image missing or changed: {path}")

    with ThreadPoolExecutor(max_workers=4) as pool:
        for _ in pool.map(check_image, images):
            pass

    decisions = {}
    for row in rows(out / "decisions.jsonl"):
        ident = row["session"], row["frame"]
        before = by_image[row["image"]]
        if (
            ident in decisions
            or ident != (before["session"], before["frame"])
            or before["game"] != row["game"]
            or before["sha256"] != row["sha256"]
            or not (root / row["log"]).is_file()
        ):
            raise ValueError(f"Invalid decision reference: {row['image']}")
        receipt = row.get("receipt") or {}
        if row["status"] == "sent" and (key(receipt) != ident or receipt.get("state") != "SENT"):
            raise ValueError(f"Unmatched receipt: {row['image']}")
        if row["after"]:
            after = by_image[row["after"]]
            if (
                row["status"] != "sent"
                or after["game"] != row["game"]
                or after["session"] != row["session"]
                or after["ns"] <= receipt["completed_ns"]
            ):
                raise ValueError(f"Invalid follow-up: {row['after']}")
        decisions[ident] = row

    seen = set()
    counts = {"kept": len(images), "decisions": len(decisions)}
    for group, label in (("training", "evidence"), ("review", "reason")):
        subset = rows(out / (group + ".jsonl"))
        for row in subset:
            ident = row["session"], row["frame"]
            if (
                ident in seen
                or not row.pop(label, None)
                or row != decisions.get(ident)
                or (group == "training" and not row["after"])
            ):
                raise ValueError(f"Invalid {group} example: {row['image']}")
            seen.add(ident)
        counts[group] = len(subset)

    visual = rows(out / "vision.jsonl")
    if any(x != by_image.get(x["image"]) for x in visual):
        raise ValueError("Vision index out of sync")
    counts["vision"] = len(visual)
    report = read(out / "report.json")
    if any(report[k] != v for k, v in counts.items()):
        raise ValueError("Index counts do not match report")
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=dataset_path)
    parser.add_argument(
        "--verify", action="store_true", help="Audit an existing index without writing"
    )
    args = parser.parse_args()
    if args.verify:
        print(verify(ROOT, args.output))
    else:
        collect(ROOT, args.output)
