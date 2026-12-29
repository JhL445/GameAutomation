"""Replay one ordered Silver Palace sample sequence. No live controller or launcher."""

import argparse
import asyncio
import json
from dataclasses import asdict
from pathlib import Path

from apps.silverpalace.agent import Observer
from visual_processing import VisualProcessor
from visual_processing.trace import load_sample


async def run(paths, processor, *, review=False):
    observer = Observer()
    for path in paths:
        _, frame = load_sample(path)
        if frame.window.game != "silverpalace":
            raise ValueError("Wrong game's sample")
        obs = await processor.process(frame, level="L3")
        finding = observer.observe(obs)
        row = {
            **asdict(finding),
            "scene": obs.scene,
            "facts": obs.facts,
            "issues": obs.issues,
            "session_id": frame.session_id,
            "captured_ns": frame.captured_ns,
            "ms": obs.elapsed_ms,
        }
        if review and finding.intent == "retain_for_review":
            from apps.claude_control import ClaudeControl

            agent = ClaudeControl.configured("replay", game="silverpalace")
            row["external_suggestion"] = observer.request_label(agent, frame)
            review = False
        yield row


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "samples",
        nargs="+",
        type=Path,
        help="sample.json or observation.json, in capture order",
    )
    parser.add_argument(
        "--review-one",
        action="store_true",
        help="Ask the dedicated Claude channel to label the first unknown frame",
    )
    args = parser.parse_args()
    async for row in run(args.samples, VisualProcessor(), review=args.review_one):
        print(json.dumps(row, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
