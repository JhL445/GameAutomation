"""Process a single game handoff. Never starts a game or a model host."""

import argparse

from apps.learning import GAMES
from apps.learning_queue import location, process


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("run")
    cli.add_argument("game", choices=GAMES)
    cli.add_argument("--replay", action="store_true")
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--holdout", action="store_true")
    mode.add_argument("--reconcile", action="store_true")
    args = cli.parse_args()
    job = location(args.run, args.game, args.replay)
    if args.reconcile:
        if not args.replay:
            cli.error("Reconcile is offline only")
        from apps.learning_queue import reconcile

        reconcile(job, args.game)
    elif args.holdout:
        if not args.replay:
            cli.error("Holdout is offline only")
        from apps.learning_repairs import holdout

        holdout(job, args.game)
    else:
        process(job, args.game, args.replay)


if __name__ == "__main__":
    main()
