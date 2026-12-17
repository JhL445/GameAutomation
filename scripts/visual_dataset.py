"""Label first, then fit a small local scene classifier and score offline replays."""

from __future__ import annotations

from dataset_paths import dataset_path
import argparse
import asyncio
from dataclasses import asdict
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

from ext_intf import Frame, LaunchError
from visual_processing import WindowsOCR, observe
from ext_intf.control import Receipt
from ext_intf.feedback import validate_after
from visual_processing.trace import SAMPLE_SCHEMA, TRACE_ROOT, load_sample, record_frame
from .review_daily import review

LABEL_SCHEMA = "gameautomation.annotation.v1"
ACTION_SCHEMA = "gameautomation.demonstration.v1"
MODEL_SCHEMA = "starrail.scene-centroid.v1"
SCENES = {
    "ENTRY",
    "LOADING",
    "WORLD",
    "PHONE",
    "DAILY_TRAINING",
    "UNKNOWN",
    "NAMELESS_HONOR",
    "ASSIGNMENTS",
    "GUIDE",
    "BUILD_PLAN",
    "CHARACTER",
    "RELIC",
    "SUPPORT",
    "TEAM",
    "BATTLE",
    "BATTLE_RESULT",
    "REWARDS",
    "CONFIRM",
    "INVENTORY",
    "STAGE",
    "EQUIPPED_RELIC",
    "LOGIN_NETWORK_ERROR",
}
SPLITS = ("train", "test", "dev")


def write_new(path, data):
    with Path(path).open("x", encoding="utf8") as out:
        json.dump(data, out, ensure_ascii=False, indent=2, allow_nan=False)
        out.write("\n")


def _check_expected(expected):
    if (
        not isinstance(expected, dict)
        or not isinstance(expected.get("scene"), str)
        or expected["scene"] not in SCENES
        or not isinstance(expected.get("facts", {}), dict)
        or not isinstance(expected.get("elements", []), list)
        or set(expected) - {"scene", "status", "facts", "elements", "decision"}
    ):
        raise ValueError("标注必须含场景，只填写图中可以判断的事实和规则决策。")


def annotate(path, expected, *, author, split, intent="", note=""):
    """Never fill expected fields from a saved prediction, even if one exists."""
    path = Path(path)
    item, frame = load_sample(path)
    _check_expected(expected)
    if frame.window.game != "starrail" or author not in ("codex", "human") or split not in SPLITS:
        raise ValueError("游戏、标注者或数据分组不受支持。")
    if item["schema"] != SAMPLE_SCHEMA and split != "dev":
        raise ValueError("已附带本地预测的样本仅用于 dev 排错。")
    annotation = dict(
        schema=LABEL_SCHEMA,
        sha256=item["trace"]["sha256"],
        session_id=frame.session_id,
        frame_id=frame.frame_id,
        manifest=path.name,
        author=author,
        split=split,
        annotated_at=datetime.now(timezone.utc).isoformat(),
        expected=expected,
        intent=intent,
        note=note,
    )
    target = path.with_name("annotation.json")
    write_new(target, annotation)
    return target


def _labelled(path, label):
    if (
        label["schema"] != LABEL_SCHEMA
        or label["manifest"] not in ("sample.json", "observation.json")
        or label["author"] not in ("codex", "human")
        or label["split"] not in SPLITS
    ):
        raise ValueError(f"无效的标注 {path}")
    _check_expected(label["expected"])
    item, frame = load_sample(path.with_name(label["manifest"]))
    if (
        frame.window.game != "starrail"
        or label["sha256"] != item["trace"]["sha256"]
        or label["session_id"] != frame.session_id
        or label["frame_id"] != frame.frame_id
        or (item["schema"] != SAMPLE_SCHEMA and label["split"] != "dev")
    ):
        raise ValueError(f"图像、来源和标注不一致 {path}")
    correction = path.with_name("correction.json")
    if correction.exists():
        change = json.loads(correction.read_text(encoding="utf8"))
        if (
            change["sha256"] != label["sha256"]
            or list(compare(change["original"], label["expected"]))
            or list(compare(label["expected"], change["original"]))
            or not change["reason"]
            or change["author"] not in ("human", "codex")
        ):
            raise ValueError(f"更正与原始标注不一致 {path}")
        _check_expected(change["expected"])
        label = dict(
            label, expected=change["expected"], note=label["note"] + " 修订 " + change["reason"]
        )
    return label, item, frame


def samples(root, split):
    """Unlabelled images are skipped. Never pair another image with a label."""
    for path in sorted(Path(root).glob("*/*/annotation.json")):
        label = json.loads(path.read_text(encoding="utf8"))
        if label["split"] == split:
            yield _labelled(path, label)


def record_transition(
    reference: Path,
    before: Frame,
    receipt: Receipt,
    after: Frame,
    *,
    xy_client=None,
    root=TRACE_ROOT,
):
    """Log a completed demonstration. No action is sent by this function."""
    validate_after(receipt, before, after)
    path = Path(reference).with_name("annotation.json")
    label, item, _ = _labelled(path, json.loads(path.read_text(encoding="utf8")))
    source = item["source"]
    win = before.window
    if (
        item["schema"] != SAMPLE_SCHEMA
        or not win.is_foreground
        or (source["game"], source["pid"], source["hwnd"], source["process_started"])
        != (win.game, win.pid, win.hwnd, win.process_started)
        or source["captured_ns"] > before.captured_ns
    ):
        raise ValueError("示范依据与动作来源不一致。")
    if receipt.action in ("click", "reviewed_click"):
        if not isinstance(xy_client, (tuple, list)) or len(xy_client) != 2:
            raise ValueError("点击示范需要客户区坐标。")
        win.client_to_screen(*xy_client)
    elif xy_client is not None:
        raise ValueError("按键示范没有点击坐标。")
    first, last = record_frame(before, root), record_frame(after, root)
    target = first.with_name("action.json")
    write_new(
        target,
        dict(
            schema=ACTION_SCHEMA,
            reference_sha256=label["sha256"],
            intent=label["intent"],
            receipt=asdict(receipt),
            xy_client=xy_client,
            source_sha256=json.loads(first.read_text(encoding="utf8"))["trace"]["sha256"],
            result_frame_id=after.frame_id,
            result_sha256=json.loads(last.read_text(encoding="utf8"))["trace"]["sha256"],
        ),
    )
    return target, last


def _features(frame):
    """Low-resolution luminance and edge density. No OCR or online service."""
    import cv2
    import numpy as np

    gray = cv2.cvtColor(frame.pixels, cv2.COLOR_BGRA2GRAY)
    # Ignore the UID strip and phone profile when fitting the scene baseline.
    gray[990:] = 0
    gray[:235, 1200:1830] = 0
    edges = cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 50, 130)
    parts = []
    for plane in (gray, edges):
        small = cv2.resize(plane, (48, 27), interpolation=cv2.INTER_AREA).astype(np.float32).ravel()
        small -= small.mean()
        parts.append(small / max(float(np.linalg.norm(small)), 1e-8))
    return np.concatenate(parts)


def _run_key(source):
    return f"{source['game']}/{source['pid']}/{source['process_started']}"


def _transitions(root, rows):
    """Link labelled states to the actual input and response, including waiting states."""
    by_hash = {row["sha256"]: row for row in rows}
    events = []
    for path in Path(root).glob("*/*/action.json"):
        event = json.loads(path.read_text(encoding="utf8"))
        ref = by_hash.get(event["reference_sha256"])
        if ref is None:
            continue
        receipt = event["receipt"]
        first, a = load_sample(path.with_name("sample.json"))
        last, b = load_sample(
            path.parent.parent / f"{event['result_frame_id']:06d}" / "sample.json"
        )
        if (
            event["schema"] != ACTION_SCHEMA
            or event["intent"] != ref["intent"]
            or receipt["state"] != "SENT"
            or (a.session_id, a.frame_id) != (receipt["session_id"], receipt["frame_id"])
            or a.session_id != b.session_id
            or a.frame_id >= b.frame_id
            or first["trace"]["sha256"] != event["source_sha256"]
            or last["trace"]["sha256"] != event["result_sha256"]
            or a.ready_ns > receipt["completed_ns"]
            or min(b.received_ns, b.captured_ns) <= receipt["completed_ns"]
            or _run_key(first["source"]) != _run_key(last["source"])
            or ref["run"] != _run_key(first["source"])
        ):
            raise ValueError(f"动作与前后帧不匹配 {path}")
        target = by_hash.get(event["result_sha256"])
        events.append(
            dict(
                event, from_scene=ref["reference"], to_scene=target["reference"] if target else None
            )
        )
    return sorted(events, key=lambda event: event["receipt"]["completed_ns"])


def fit(root, model):
    """Average features by annotated scene. Never read test pixels during fitting."""
    import numpy as np

    vectors, hashes, runs, sessions = {}, set(), set(), set()
    for label, item, frame in samples(root, "train"):
        scene = label["expected"]["scene"]
        if scene == "UNKNOWN" or label["sha256"] in hashes:
            continue
        hashes.add(label["sha256"])
        runs.add(_run_key(item["source"]))
        sessions.add(frame.session_id)
        vector = _features(frame)
        total, count = vectors.get(scene, (0, 0))
        vectors[scene] = (total + vector, count + 1)
    if len(vectors) < 2:
        raise ValueError("至少需要两个有明确标签的训练场景。")
    names = sorted(vectors)
    centers = np.stack([vectors[k][0] / vectors[k][1] for k in names])
    with Path(model).open("xb") as out:
        np.savez_compressed(
            out,
            schema=MODEL_SCHEMA,
            names=names,
            centers=centers,
            hashes=sorted(hashes),
            sessions=sorted(sessions),
            runs=sorted(runs),
        )
    return dict(model=str(model), training_counts={k: vectors[k][1] for k in names})


def compare(expected, actual, key=""):
    """Compare only annotated values. Lists describe all *visible* entries in order."""
    if isinstance(expected, dict) and isinstance(actual, dict):
        for name, value in expected.items():
            child = f"{key}.{name}" if key else name
            if name not in actual:
                yield dict(field=child, expected=value, missing=True)
            else:
                yield from compare(value, actual[name], child)
    elif isinstance(expected, list) and isinstance(actual, list):
        if len(expected) != len(actual):
            yield dict(field=f"{key}.length", expected=len(expected), actual=len(actual))
        for n, pair in enumerate(zip(expected, actual)):
            yield from compare(*pair, key=f"{key}.{n}")
    elif type(expected) is not type(actual) or expected != actual:
        yield dict(field=key, expected=expected, actual=actual)


async def evaluate(
    root, split, model=None, *, ocr=None, evidence=False, relic_model=None, guide_model=None
):
    """Read-only. No game, input program, or action execution during evaluation."""
    import numpy as np

    classifier = None
    hashes, sessions, runs = set(), set(), set()
    if model:
        with np.load(model, allow_pickle=False) as archive:
            if str(archive["schema"]) != MODEL_SCHEMA:
                raise ValueError("模型格式不匹配。")
            classifier = (archive["names"], archive["centers"])
            hashes, sessions, runs = (set(archive[key]) for key in ("hashes", "sessions", "runs"))
    glyphs = None
    if relic_model:
        from visual_processing.games.relic_model import Classifier

        glyphs = Classifier.load(relic_model)
        with np.load(relic_model, allow_pickle=False) as archive:
            hashes.update(archive["hashes"])
            runs.update(archive["runs"])
    guide = None
    if guide_model:
        from visual_processing.games.guide_model import GuideModel

        guide = GuideModel.load(guide_model)
        with np.load(guide_model, allow_pickle=False) as archive:
            hashes.update(archive["hashes"])
            if "runs" in archive:
                runs.update(archive["runs"])
    if split == "test":
        for label, item, frame in samples(root, "train"):
            hashes.add(label["sha256"])
            sessions.add(frame.session_id)
            runs.add(_run_key(item["source"]))
    rows = []
    for label, item, frame in samples(root, split):
        source = item["source"]
        run = _run_key(source) if item["schema"] == SAMPLE_SCHEMA else None
        if split == "test" and (
            label["sha256"] in hashes or frame.session_id in sessions or run in runs
        ):
            raise ValueError("训练集和测试集使用了同一图片、采集会话或游戏实例。")
        row = dict(
            session_id=frame.session_id,
            frame_id=frame.frame_id,
            author=label["author"],
            sha256=label["sha256"],
            run=run,
            expected=label["expected"],
            reference=label["expected"]["scene"],
            intent=label["intent"],
            note=label["note"],
        )
        if classifier is not None:
            names, centers = classifier
            distance = np.linalg.norm(centers - _features(frame), axis=1)
            row["prototype_scene"] = str(names[distance.argmin()])
        if ocr is None:
            ocr = WindowsOCR()
        result = await observe(frame, ocr, collect_evidence=evidence, model=glyphs, guide=guide)
        data = json.loads(json.dumps(result.as_dict(evidence=evidence), ensure_ascii=False))
        row["observation"] = data
        if "decision" in label["expected"]:
            row["decision"] = review(data)["decision"]
            data = dict(data, decision=row["decision"])
        row.update(local_scene=data["scene"], differences=list(compare(label["expected"], data)))
        rows.append(row)
    if not rows:
        raise ValueError(f"{split} 没有已标注样本。")
    rows.sort(key=lambda r: r["observation"]["source"]["captured_ns"])
    report = dict(
        split=split,
        count=len(rows),
        scene_matches=sum(r["reference"] == r["local_scene"] for r in rows),
        all_fields_match=sum(not r["differences"] for r in rows),
        rows=rows,
        transitions=_transitions(root, rows),
    )
    if classifier is not None:
        report["prototype_matches"] = sum(r["reference"] == r["prototype_scene"] for r in rows)
    return report


def main():
    parser = argparse.ArgumentParser(description="星铁观测标注、轻量场景模型训练和离线复测")
    parser.add_argument("--root", type=dataset_path, default=TRACE_ROOT / "starrail")
    commands = parser.add_subparsers(dest="command", required=True)
    label = commands.add_parser("label")
    label.add_argument("manifest", type=dataset_path)
    label.add_argument(
        "reference", type=dataset_path, help="含 expected、可选 intent 和 note 的 UTF-8 JSON"
    )
    label.add_argument("--author", choices=("codex", "human"), required=True)
    label.add_argument("--split", choices=SPLITS, required=True)
    train = commands.add_parser("fit")
    train.add_argument("model", type=dataset_path)
    score = commands.add_parser("evaluate")
    score.add_argument("--model", type=dataset_path)
    score.add_argument("--relic-model", type=dataset_path)
    score.add_argument("--guide-model", type=dataset_path)
    score.add_argument("--split", choices=SPLITS, default="test")
    score.add_argument("--output", type=dataset_path)
    score.add_argument("--evidence", action="store_true", help="附加每个区域的 OCR 原文与处理参数")
    args = parser.parse_args()
    if args.command == "label":
        ref = json.loads(args.reference.read_text(encoding="utf-8-sig"))
        result = dict(
            annotation=str(
                annotate(
                    args.manifest,
                    ref["expected"],
                    author=args.author,
                    split=args.split,
                    intent=ref.get("intent", ""),
                    note=ref.get("note", ""),
                )
            )
        )
    elif args.command == "fit":
        result = fit(args.root, args.model)
    else:
        result = asyncio.run(
            evaluate(
                args.root,
                args.split,
                args.model,
                evidence=args.evidence,
                relic_model=args.relic_model,
                guide_model=args.guide_model,
            )
        )
        if args.output:
            write_new(args.output, result)
            result = {k: v for k, v in result.items() if k not in ("rows", "transitions")}
            result["report"] = str(args.output)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        main()
    except (LaunchError, ValueError, KeyError, OSError) as exc:
        print(json.dumps(dict(state="DATASET_ERROR", message=str(exc)), ensure_ascii=False))
        sys.exit(1)
