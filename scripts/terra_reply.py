"""Write one scoped reply to GameAutomation's private mailbox, never to a live game."""

import argparse
import json

from apps.terra import RECOVERY, submit


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("token")
    cli.add_argument(
        "choice",
        choices=(
            "resume_seek",
            "adopt",
            "weekly_then_cavern",
            "disc",
            "material",
            "coin",
            "dove",
            "clock",
            "gallery",
            "prefer_echo_fallback",
            "echo",
            "switch_after_one",
            "defer",
            "stop",
            *RECOVERY,
        ),
    )
    cli.add_argument("reason")
    cli.add_argument("--scene")
    cli.add_argument("--advice", type=json.loads)
    cli.add_argument("--command", type=json.loads)
    args = cli.parse_args()
    submit(
        args.token, args.choice, args.reason, args.scene, advice=args.advice, command=args.command
    )
    print("submitted")


if __name__ == "__main__":
    main()
