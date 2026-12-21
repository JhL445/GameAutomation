"""Write one scoped reply to GameAutomation's private mailbox, never to a live game."""

import argparse

from apps.terra import RECOVERY, submit


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("token")
    cli.add_argument(
        "choice",
        choices=(
            "adopt",
            "weekly_then_cavern",
            "disc",
            "material",
            "coin",
            "dove",
            "clock",
            "defer",
            "stop",
            *RECOVERY,
        ),
    )
    cli.add_argument("reason")
    cli.add_argument("--scene")
    args = cli.parse_args()
    submit(args.token, args.choice, args.reason, args.scene)
    print("submitted")


if __name__ == "__main__":
    main()
