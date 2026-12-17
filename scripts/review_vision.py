"""Read the local queue or append a reviewed label. No network or controller access."""

import argparse
import json
from pathlib import Path

from apps.vision_review import ReviewInbox, encode


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("inbox", type=Path)
    cmd = cli.add_subparsers(dest="command", required=True)
    cmd.add_parser("pending")
    label = cmd.add_parser("label")
    label.add_argument("case")
    label.add_argument("sha256")
    label.add_argument("labels", help="JSON object with visible facts only")
    label.add_argument("--by", choices=("codex", "human", "external"), required=True)
    label.add_argument("--note", required=True)
    export = cmd.add_parser("export")
    export.add_argument("filename")
    args = cli.parse_args()
    if not args.inbox.is_dir():
        cli.error("select an existing review directory")
    inbox = ReviewInbox(args.inbox)
    if args.command == "pending":
        for req in inbox.pending():
            print(
                encode(
                    {
                        "case": req["id"],
                        "game": req["source"]["game"],
                        "image_sha256": req["source"]["image_sha256"],
                        "reason": req["steps"][-1]["decision"]["reason"],
                    }
                )
            )
    elif args.command == "label":
        inbox.label(
            args.case,
            args.sha256,
            json.loads(args.labels),
            author=args.by,
            note=args.note,
        )
    else:
        print(inbox.export(args.filename), "reviewed development cases")


if __name__ == "__main__":
    main()
