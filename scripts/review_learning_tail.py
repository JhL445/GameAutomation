"""Drain unsent observations on dedicated channels, with no foreground phase."""

from argparse import ArgumentParser
from uuid import uuid4

from apps.learning import GAMES, Journal, pending
from apps.learning_queue import LIVE, enqueue, publish
from time import time


def drain(games):
    current = {
        r["game"]
        for r in pending()
        if r.get("decision") == "unreviewed"
        and not r.get("attempted")
        and r.get("until", 0) > time()
    }
    if not set(games).intersection(current):
        return {}
    run = uuid4().hex
    folder = LIVE / run
    folder.mkdir(parents=True, exist_ok=False)
    (folder / "background-only").touch(exist_ok=False)
    for game in dict.fromkeys(games):
        if game not in current:
            continue
        worker = enqueue(Journal(game), run, backlog_only=True)
        if worker:
            worker.wait(timeout=295)
    report = publish(folder)
    if report["rechecks"]["state"] != "diagnosis_only" or report["rechecks"]["tickets"]:
        raise RuntimeError("background task cannot issue tickets")
    return report["games"]


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--channels", action="store_true", required=True)
    parser.add_argument("games", nargs="+", choices=GAMES)
    print(drain(parser.parse_args().games))
