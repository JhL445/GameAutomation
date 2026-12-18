"""Wait for a scoped request in an already active Terra session, without starting a turn."""

import argparse
import re
import time
from uuid import uuid4

from apps.growth import read
from apps.terra import MAIL, fingerprint, prompt


def receive(session, mode, *, timeout=30, root=MAIL):
    if not re.fullmatch("[a-f0-9]{32}", session) or mode not in ("live", "replay"):
        raise ValueError("invalid session or mode")
    end = time.monotonic() + timeout
    while True:
        for marker in sorted((root / "sessions" / session).glob("*.json")):
            token = marker.stem
            if not re.fullmatch("[a-f0-9]{32}", token):
                continue
            folder = root / token
            if any((folder / k).exists() for k in ("closed.json", "claimed", "answer.json")):
                continue
            meta, req = read(marker), read(folder / "request.json")
            if (
                req.get("id") == token
                and req.get("session") == session
                and req.get("mode") == mode
                and req.get("expires", 0) > time.time()
                and meta.get("binding") == fingerprint(req)
            ):
                return req
        if time.monotonic() >= end:
            return None
        time.sleep(0.2)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("session", help="new or a private session id")
    cli.add_argument("--mode", choices=("live", "replay"), required=True)
    cli.add_argument("--wait", type=int, choices=range(1, 121), metavar="SECONDS", default=30)
    args = cli.parse_args()
    if args.session == "new":
        print(uuid4().hex)
        return
    req = receive(args.session, args.mode, timeout=args.wait)
    print(prompt(req) if req else "idle")


if __name__ == "__main__":
    main()
