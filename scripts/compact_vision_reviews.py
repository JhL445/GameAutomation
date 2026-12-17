"""Share verified replay originals, including on volumes without hard links."""

import argparse
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from apps.vision_review import ReviewInbox, encode, read
from scripts.curate_traces import ROOT, rows


def local(path):
    if path.resolve(strict=True) != path or not path.is_file():
        raise ValueError("non-local or redirected reference")
    return path


def update_export(path, items):
    with NamedTemporaryFile("w", encoding="utf8", dir=path.parent, delete=False) as out:
        for row in items:
            print(encode(row), file=out)
    os.replace(out.name, path)


def compact(root, manifest, *, apply=False):
    bench = root.resolve(strict=True) / "vp-bench"
    if (
        bench.resolve() != bench
        or Path(manifest).name != str(manifest)
        or not manifest.endswith(".jsonl")
    ):
        raise ValueError("expected a local review export filename")
    export = local(bench / manifest)
    indexes = {export: rows(export)}
    counts = {
        "rows": 0,
        "distinct": 0,
        "shared": 0,
        "eligible": 0,
        "bytes": 0,
        "removed": 0,
    }
    plan, seen = [], set()
    for row in indexes[export]:
        counts["rows"] += 1
        src, case, key = row["source"], row["id"], row["image_sha256"]
        if key != src["image_sha256"] or case in seen:
            raise ValueError("ambiguous review identity")
        seen.add(case)
        history = local(bench / row["history"])
        if (
            history.name != "request.json"
            or history.parent.name != case
            or history.parents[1].name != "inbox"
            or history.parents[3] != bench
        ):
            raise ValueError("unexpected review layout")
        inbox = ReviewInbox(history.parents[1])
        if inbox.request(case)["source"] != src or src["origin"] != "REPLAY":
            raise ValueError("unverified replay")
        if key != src["trace_sha256"]:
            # Never substitute a JPEG for a PNG, even if they look alike.
            counts["distinct"] += 1
            continue
        original = inbox.archive_image(src)
        duplicate = history.with_name("frame.png")
        pointer = history.with_name("frame.ref.json")
        training = local(inbox.root / "training.jsonl")
        if training not in indexes:
            indexes[training] = rows(training)
        match = [r for r in indexes[training] if r["id"] == case]
        if len(match) != 1 or match[0]["source"] != src or match[0]["labels"] != row["labels"]:
            raise ValueError("training export mismatch")
        for path, item in ((export, row), (training, match[0])):
            if (path.parent / item["image"]).resolve(strict=True) not in (
                duplicate,
                original,
            ):
                raise ValueError("unexpected image link")
            item["image"] = Path(os.path.relpath(original, path.parent)).as_posix()
        if not duplicate.exists():
            if inbox.image_path(case) != original:
                raise ValueError("missing reference")
            counts["shared"] += 1
            continue
        if local(duplicate).read_bytes() != original.read_bytes():
            raise ValueError("different image bytes")
        counts["eligible"] += 1
        counts["bytes"] += duplicate.stat().st_size
        plan.append((inbox, case, key, pointer, original, duplicate))
    if apply and plan:
        # Publish and check both references before removing any redundant file.
        # Interruption only leaves extra copies. A second run can finish the job.
        for inbox, case, key, pointer, _, _ in plan:
            if not pointer.exists():
                with pointer.open("x", encoding="utf8") as out:
                    out.write(encode({"sha256": key}))
            inbox.request(case)
        for path, items in indexes.items():
            update_export(path, items)
            if rows(path) != items:
                raise ValueError("export verification failed")
        for inbox, case, key, pointer, original, duplicate in plan:
            if (
                read(local(pointer)) != {"sha256": key}
                or inbox.image_path(case) != original
                or local(duplicate).read_bytes() != original.read_bytes()
            ):
                raise ValueError("source changed during compaction")
            duplicate.unlink()
            counts["removed"] += 1
    return counts


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("manifest", help="export filename under traces/vp-bench")
    cli.add_argument("--apply", action="store_true", help="Remove verified redundant review copies")
    args = cli.parse_args()
    print(compact(ROOT, args.manifest, apply=args.apply))
