"""Example rule-based consumer. Only reads JSON and never controls a window."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys


def review(item: dict) -> dict:
    """Separate visible completion from credited activity and from hidden tasks."""
    if item.get("schema") != "gameautomation.observation.v1":
        raise ValueError("不支持的观测格式。")
    source = item["source"]
    if (
        source["game"] != "starrail"
        or item.get("game_schema", "starrail.observation.v1") != "starrail.observation.v1"
    ):
        raise ValueError("此规则只适用于星铁观测 v1。")
    result = dict(session_id=source["session_id"], frame_id=source["frame_id"])
    if item["scene"] == "LOADING":
        return dict(result, decision="WAIT")
    if item["scene"] != "DAILY_TRAINING" or item["detail"] != "full":
        return dict(result, decision="NEED_DAILY_VIEW")
    facts = item["facts"]
    if facts.get("activity") == dict(current=500, track_end=500):
        claimed = facts.get("milestones_claimed", [])
        pending = facts.get("milestones_claimable", [])
        if sorted(claimed + pending) == [100, 200, 300, 400, 500]:
            return dict(
                result,
                decision="CLAIM_MILESTONES" if pending else "DAILY_COMPLETE",
                activity=facts["activity"],
                milestones_claimed=claimed,
                milestones_claimable=pending,
            )
        return dict(result, decision="REVIEW", activity=facts["activity"])
    completed, destinations, active, uncertain = [], [], [], []
    for index, task in enumerate(facts["tasks"]):
        name, progress, label = task["title"], task["progress"], task["status_text"]
        if not name or not progress or label is None:
            uncertain.append(index)
            continue
        done = progress["current"] == progress["target"]
        if done and label == task["button"] == "领取":
            completed.append(name)
        elif not done and label == task["button"] == "前往":
            destinations.append(name)
        elif not done and label == "进行中":
            active.append(name)
        elif not (done and label in ("已领取", "已完成")):
            uncertain.append(index)
    return dict(
        result,
        decision="REVIEW" if uncertain or item["issues"] else "REPORT_VISIBLE",
        activity=facts["activity"],
        complete_with_claim_label=completed,
        with_go_label=destinations,
        in_progress=active,
        uncertain_indices=uncertain,
        clipped_card_visible=facts["clipped_card_visible"],
    )


def report(data):
    if isinstance(data, dict) and data.get("state") == "REPLAYED":
        data = data["observation"]
    if isinstance(data, dict) and "state" in data and data["state"] != "OBSERVED":
        print(json.dumps(data, ensure_ascii=False), flush=True)
        return 1
    items = data if isinstance(data, list) else data.get("observations", [data])
    for observation in items:
        print(json.dumps(review(observation), ensure_ascii=False), flush=True)
    return 0


def main():
    parser = argparse.ArgumentParser(description="只读分析单帧、观测批次或回放结果")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("path", type=Path, nargs="?")
    source.add_argument("--stream", action="store_true", help="逐行消费标准输入中的 JSON")
    args = parser.parse_args()
    if args.stream:
        for line in sys.stdin:
            if line.strip() and report(json.loads(line)):
                return 1
        return 0
    raw = args.path.read_text(encoding="utf-8-sig") if args.path else sys.stdin.read()
    return report(json.loads(raw))


if __name__ == "__main__":
    sys.stdin.reconfigure(encoding="utf-8-sig")
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
