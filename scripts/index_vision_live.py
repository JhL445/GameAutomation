"""Build a local development index without treating a prediction as a label."""

import argparse
import re
from collections import defaultdict
from pathlib import Path
from statistics import median

from apps.vision_review import ReviewInbox, digest, encode, read, validate
from scripts.compact_vision_reviews import local, update_export
from scripts.curate_traces import rows
from visual_processing.trace import TRACE_ROOT, load_sample, sample_image

ROOT = TRACE_ROOT.parent / "vp-live"


def receipts(folder, observations):
    """Check source, time order and destination before pairing a result to an input."""
    log = folder / "actions.jsonl"
    result = {}
    for a in rows(local(log)) if log.exists() else ():
        if a["event"] == "receipt":
            r = a["receipt"]
            key = (a["session"], a["frame"])
            m = observations[key]
            if (
                key != (r["session_id"], r["frame_id"])
                or r["state"] != "SENT"
                or key in result
                or not m["fg"]
                or not m["ready"]
                or m["captured_ns"] >= r["completed_ns"]
            ):
                raise ValueError("unverified input")
            result[key] = {
                "receipt": r,
                "destination": a["destination"],
                "postcondition": None,
            }
        elif a["event"] == "postcondition":
            action = result[a["session"], a["receipt_frame"]]
            after = observations[a["session"], a["after_frame"]]
            if (
                action["postcondition"] is not None
                or a["after_frame"] <= a["receipt_frame"]
                or a["phase"] != action["destination"]
                or after["phase"] != a["phase"]
                or after["scene"] != a["scene"]
                or after["local"] != "ready"
                or after["captured_ns"] <= action["receipt"]["completed_ns"]
            ):
                raise ValueError("unverified next view")
            action["postcondition"] = a
    return result


def collect(folder, groups):
    report = read(local(folder / "summary.json"))
    stream = rows(local(folder / "metrics.jsonl"))
    observations = {(m["session"], m["frame"]): m for m in stream}
    actions = receipts(folder, observations)
    events = rows(local(folder / "dataset/events.jsonl"))
    if (
        len(actions) != report["sent"]
        or len(observations) != report["frames"]
        or len(events) != report["kept"]
    ):
        raise ValueError("incomplete logs")
    report["confirmed"] = sum(v["postcondition"] is not None for v in actions.values())
    # VP time excludes control dispatch and the animation/confirmation interval.
    # Keep login loading separate so a slow connection cannot skew menu latency.
    menu = [
        (observations[k], action)
        for k, action in actions.items()
        if action["postcondition"]
        and observations[k].get("intent")
        not in {"enter", "supply_today", "dismiss", "monthly_card", "monthly_received"}
    ]
    if menu:
        report["menu_ms"] = {
            "n": len(menu),
            "frame_to_receipt_p50": round(
                median(a["receipt"]["completed_ns"] - m["captured_ns"] for m, a in menu) / 1e6,
                2,
            ),
            "receipt_to_confirmation_p50": round(
                median(a["postcondition"]["elapsed_ms"] for _, a in menu), 2
            ),
        }
    seen = set()
    records = []
    for line, e in enumerate(events, 1):
        src = e["source"]
        identity = e["session"], src["frame"]
        m = observations[identity]
        game = e["game"]
        if (
            not re.fullmatch("[0-9a-f]{32}", e["session"])
            or game != report["game"]
            or game not in ("starrail", "wuthering")
            or m["captured_ns"] != src["captured_ns"]
            or m["scene"] != e["scene"]
            or m["phase"] != e["handling"]["phase"]
        ):
            raise ValueError("event mismatch")
        seen.add(identity)
        case = e["review_id"]
        annotation = None
        if case:
            inbox = ReviewInbox(folder / "inbox")
            req = inbox.request(case)
            source = req["source"]
            if (source["session"], source["frame"]) != identity or source["game"] != game:
                raise ValueError("review identity mismatch")
            image = local(inbox.image_path(case))
            sha = source["image_sha256"]
            label = image.with_name("label.json")
            if label.exists():
                annotation = read(local(label))
                if annotation["id"] != case or annotation["image_sha256"] != sha:
                    raise ValueError("label mismatch")
                validate(annotation["labels"], game)
        else:
            sample = (
                Path("samples") / game / e["session"] / f"{src['frame']:06d}" / "observation.json"
            )
            if sample.as_posix() != src["sample"]:
                raise ValueError("invalid sample path")
            path = local(folder / "dataset" / sample)
            item, f = load_sample(path)
            if (
                (f.session_id, f.frame_id) != identity
                or f.captured_ns != m["captured_ns"]
                or f.window.game != game
            ):
                raise ValueError("sample identity mismatch")
            sha = item["trace"]["sha256"]
            image = local(sample_image(path, item))
            groups[sha].add(path)
        records.append(
            {
                "run": folder.name,
                "line": line,
                "game": game,
                "split": "development",
                "source": src,
                "image": image.relative_to(ROOT).as_posix(),
                "sha256": sha,
                "scene": m["scene"],
                "level": m["level"],
                "decision": e["decision"],
                "handling": e["handling"],
                "control": actions.get(identity),
                "review": annotation,
            }
        )
    if set(actions) - seen:
        raise ValueError("missing action sample")
    return records, report


def share(groups):
    # This volume may not support hard links. Publish the verified image before
    # removing any local copy. On interruption, either location remains readable.
    shared = ROOT / "shared"
    shared.mkdir(exist_ok=True)
    if shared.resolve() != shared:
        raise ValueError("redirected image directory")
    removed = 0
    for key, paths in groups.items():
        if len(paths) < 2:
            continue
        target = shared / (key + ".png")
        copies = [
            p.with_name("frame.png") for p in sorted(paths) if p.with_name("frame.png").exists()
        ]
        if not copies:
            continue
        data = local(copies[0]).read_bytes()
        if digest(data) != key or any(local(p).read_bytes() != data for p in copies):
            raise ValueError("evidence changed")
        if not target.exists():
            with target.open("xb") as dest:
                dest.write(data)
        if local(target).read_bytes() != data:
            raise ValueError("archive mismatch")
        for p in copies:
            if local(p).read_bytes() != data:
                raise ValueError("source changed")
            p.unlink()
            removed += 1
    return removed


def index(*, compact=False):
    groups = defaultdict(set)
    records = []
    reports = {}
    for f in sorted(ROOT.iterdir()):
        if not re.fullmatch(r"[0-9]{8}-[0-9]{6}-(starrail|wuthering)", f.name):
            continue
        if not (f / "lifecycle.jsonl").exists() or not (f / "summary.json").exists():
            continue
        entries, reports[f.name] = collect(f, groups)
        records.extend(entries)
    if not records:
        raise ValueError("no completed live trials")
    if compact and share(groups):
        # Load every frame again and regenerate the index using the new locations.
        return index()
    update_export(ROOT / "observations.jsonl", records)
    if rows(ROOT / "observations.jsonl") != records:
        raise ValueError("index verification failed")
    counts = {
        "runs": len(reports),
        "consumed": sum(s["frames"] for s in reports.values()),
        "events": len(records),
        "images": len({r["sha256"] for r in records}),
        "annotations": sum(bool(r["review"]) for r in records),
    }
    update_export(ROOT / "reports.jsonl", [{"run": name, **s} for name, s in reports.items()])
    return counts


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "--compact",
        action="store_true",
        help="Share identical verified PNGs within vp-live",
    )
    print(encode(index(compact=cli.parse_args().compact)))
