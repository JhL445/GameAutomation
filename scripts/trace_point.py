"""Read a local trace or daily journal. No game, controller or model imports."""

import argparse
import json
from collections import deque
from hashlib import sha256
from pathlib import Path

from dataset_paths import DATASET, dataset_path

# Only diagnostic fields. Do not dump the entire account snapshot or raw OCR.
FIELDS = (
    "phase",
    "source_phase",
    "requested_phase",
    "route",
    "scope",
    "trace_error",
    "next",
    "node",
    "prior_view",
    "view",
    "expected",
    "scene",
    "observed",
    "action_id",
    "follows",
    "intent",
    "action",
    "dispatch",
    "pending",
    "input_pending",
    "code",
    "reason",
    "status",
    "attempts",
    "level",
    "issues",
    "first_rejection",
    "first_frames",
    "final_frames",
    "trace",
    "previous_frame_id",
    "basis_frame_id",
    "basis_session",
    "position",
    "trigger",
    "error",
    "label",
    "gate",
    "probe_level",
    "probe_scene",
    "sample",
    "journal",
)


def point(row):
    data = {k: row[k] for k in FIELDS if row.get(k) is not None}
    # A failed observation can lack an image even when a previous pair exists.
    # Never substitute the address of that pair for the failing observation.
    confirmed = row.get("last_confirmed")
    if isinstance(confirmed, dict):
        data["last_confirmed"] = {
            k: confirmed[k]
            for k in (
                "phase",
                "scene",
                "session_id",
                "previous_frame_id",
                "frame_id",
                "trace",
            )
            if k in confirmed
        }
    return data


def address(row):
    return row.get("session_id"), row.get("frame_id")


def _lines(path):
    with path.open(encoding="utf-8-sig") as stream:
        for i, line in enumerate(stream, 1):
            if line.strip():
                yield i, json.loads(line)


def _log(path):
    """The same frame number in two different capture sessions is not a join."""
    game = None
    last = {}
    for i, x in _lines(path):
        kind = x.get("event")
        if kind == "begin":
            game, last = x["game"], {}
            continue
        if x.get("schema") == "vision-event.v1":
            h = x.get("handling") or {}
            s = x["source"]
            yield dict(
                point(h),
                game=x["game"],
                line=i,
                event="vision",
                session_id=x["session"],
                frame_id=s["frame"],
                sample=s.get("sample"),
                scene=x["scene"],
            )
            continue
        if game:
            # A v1 segment owns one command. For older rows without a frame,
            # show the last known frame explicitly as context, never as proof.
            if kind == "frame":
                last = x["frame"]
                yield {
                    "game": game,
                    "event": kind,
                    "line": i,
                    "session_id": last["session_id"],
                    "frame_id": last["frame_id"],
                    "image": x.get("file"),
                }
                continue
            ref = x.get("command") or x
            data = point(x)
            if kind == "observation" and x.get("facts"):
                data.setdefault("scene", x["facts"].get("scene"))
            if "frame_id" not in ref and last:
                data["context_frame_id"] = last["frame_id"]
            yield dict(
                game=game,
                event=kind,
                line=i,
                session_id=ref.get("session_id") or last.get("session_id"),
                frame_id=ref.get("frame_id"),
                **data,
            )
            continue
        # Star Rail primary journal and supervision sidecar.
        if "instance" in x:
            continue
        ref = x.get("frame")
        if type(ref) is int:
            ref = {"frame_id": ref}
        if ref is None:
            ref = x.get("receipt", {})
        data = point(x)
        if x.get("not_sent"):
            data["intent"] = x["not_sent"]
        if ref.get("sample"):
            data["sample"] = ref["sample"]
        for k in ("basis", "pair_start", "result_pair_start"):
            if x.get(k):
                data[k] = x[k]["frame_id"]
        session = ref.get("session_id") or x.get("session_id")
        if not session and data.get("sample"):
            session = Path(data["sample"]).parent.name
        yield dict(
            game="starrail",
            event=kind or ("receipt" if "receipt" in x else "decision"),
            line=i,
            session_id=session,
            frame_id=ref.get("frame_id", x.get("frame_id")),
            **data,
        )


def _daily(path, run):
    doc = json.loads(path.read_text(encoding="utf-8-sig"))
    if doc.get("trace_point"):
        p = doc["trace_point"]
        f = p.get("frame") or {
            "session_id": p.get("session_id"),
            "frame_id": p.get("frame_id"),
        }
        row = dict(point(p), game=doc.get("game", "starrail"), event=p["event"], **f)
        if doc.get("reason"):
            row.setdefault("reason", doc["reason"])
        if row["game"] == "nte" and doc.get("trace") and row.get("trace"):
            row["trace"] = (Path(doc["trace"]) / row["trace"]).as_posix()
        yield row
        return
    if doc.get("game") == "zzz" and doc.get("failure"):
        p = doc["failure"]
        last = p.get("last_observation") or {}
        kept = p.get("last_kept")
        if kept:
            yield {
                "game": "zzz",
                "event": "last_kept",
                "session_id": kept["session"],
                "frame_id": kept["frame"],
                "trace": kept["events"],
                "line": kept["line"],
            }
        yield dict(
            game="zzz",
            event="failure",
            session_id=last.get("session"),
            frame_id=last.get("frame"),
            **point({**last, **p}),
        )
        return
    if "run_id" in doc:
        records = [doc]
    else:
        records = [r for r in doc.values() if isinstance(r, dict) and "run_id" in r]
    records = [r for r in records if not run or r["run_id"] == run]
    if len(records) != 1:
        raise ValueError("请用 --run 指定唯一的执行记录")
    (r,) = records
    base = {"game": r["game"], "run_id": r["run_id"]}
    for item in r.get("events", []):
        for p in item.get("checkpoints", []):
            yield dict(
                base,
                event="checkpoint",
                session_id=p.get("session_id"),
                frame_id=p.get("frame_id"),
                **point(p),
            )
    p = r.get("failure") or {}
    if p or r.get("stop"):
        yield dict(
            base,
            event="failure" if p else "summary",
            session_id=p.get("session_id"),
            frame_id=p.get("frame_id"),
            stop=r.get("stop"),
            **point({"pending": r.get("pending"), **p}),
        )


def _inside(base, name):
    path = (base / name).resolve()
    if not path.is_relative_to(base.resolve()):
        raise ValueError("样本引用越界")
    return path


def _verify(path, row, root):
    """Validate a retained frame by both source identity and the original digest."""
    game = row["game"]
    if not all(address(row)):
        return "no_frame"
    if row["event"] == "last_kept":
        events = _inside(path.parent, row["trace"])
        target = next((e for e in _log(events) if e["line"] == row["line"]), None)
        if (
            not target
            or target["game"] != game
            or address(target) != address(row)
            or target["event"] != "vision"
        ):
            raise ValueError("留存行与帧号不符")
        return _verify(events, target, root)
    if row.get("sample"):
        if game == "starrail":
            manifest = _inside(root, Path(row["sample"]) / "sample.json")
        else:
            manifest = _inside(path.parent, row["sample"])
        doc = json.loads(manifest.read_text(encoding="utf8"))
        if address(doc["source"]) != address(row) or doc["source"]["game"] != game:
            raise ValueError("样本会话、游戏或帧号不匹配")
        image = _inside(manifest.parent, "frame.png")
        digest = doc["trace"]["sha256"]
    else:
        if game == "nte" and path.suffix == ".json" and row.get("trace"):
            path = _inside(root, Path(row["trace"]) / "events.jsonl")
        elif row.get("run_id") and row.get("trace"):
            path = _inside(
                root,
                Path(game) / "daily" / row["run_id"] / row["trace"] / "events.jsonl",
            )
        if path.name != "events.jsonl":
            return "no_reference"
        matches = [
            x
            for _, x in _lines(path)
            if x.get("event") == "frame" and address(x["frame"]) == address(row)
        ]
        if not matches and row["event"] == "vision":
            return "no_reference"
        if len(matches) != 1 or matches[0]["frame"]["game"] != game:
            raise ValueError("没有唯一的原始帧")
        image = _inside(path.parent, matches[0]["file"])
        digest = matches[0]["sha256"]
    if sha256(image.read_bytes()).hexdigest() != digest:
        raise ValueError("样本摘要不符")
    row["image"] = image.name if image.suffix == ".jpg" else "frame.png"
    return "verified"


def locate(path, *, session=None, frame=None, run=None, limit=12, verify=False, root=DATASET):
    path = Path(path)
    if path.is_dir():
        path = path / "events.jsonl"
    if not 1 <= limit <= 500:
        raise ValueError("limit 需要在 1 到 500 之间")
    rows = _daily(path, run) if path.suffix == ".json" else _log(path)
    selected = deque(maxlen=limit)
    sessions = set()
    for row in rows:
        if session is not None and row["session_id"] != session:
            continue
        if frame is not None and row["frame_id"] != frame:
            continue
        selected.append(row)
        sessions.add(row["session_id"])
    if frame is not None and len(sessions) > 1:
        raise ValueError("帧号跨会话重复，请指定 --session")
    if not selected:
        raise ValueError("没有匹配的状态事件")
    if verify:
        for row in selected:
            row["image_check"] = _verify(path, row, root)
    return list(selected)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("path", type=dataset_path)
    cli.add_argument("--session")
    cli.add_argument("--frame", type=int)
    cli.add_argument("--run")
    cli.add_argument("--limit", type=int, default=12)
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    try:
        for row in locate(**vars(args)):
            print(json.dumps(row, ensure_ascii=False))
    except (OSError, KeyError, ValueError) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    main()
