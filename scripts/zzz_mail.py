"""Revisit an unverified mailbox once after a closed ZZZ daily, without replaying it."""

import argparse
from datetime import datetime, timezone
from threading import Event
from uuid import uuid4

from apps.growth import atomic, read
from apps.recheck_scope import game_day
from apps.terra import live_advisor
from apps.zzz.live_v2 import LEDGER, MAIL_LEDGER, RUNS, VERSION, Live, check_pending, pending
from ext_intf import LaunchError, Manager, load_profile, windows
from ext_intf.control import InputController
from scripts.daily_sweep import Live as Owner
from visual_processing import VisualProcessor


def eligible(source, previous, day):
    extras = source.get("extras", {})
    if not (
        source.get("game") == "zzz"
        and source.get("run_id")
        and source.get("daily_verified")
        and source.get("state") == "verified"
        and source.get("closed")
        and not pending(source)
        and not source.get("pending")
        and extras.get("day") == day
        and extras.get("mail") == "unverified"
    ):
        return False
    if previous.get("day") == day:
        if previous.get("state") != "stopped" or previous.get("extras", {}).get("mail") not in (
            None,
            "unverified",
        ):
            return False
    return not any(
        e.get("step") == "MAIL_ALL"
        for obj in (extras, previous.get("extras", {}) if previous.get("day") == day else {})
        for e in obj.get("events", [])
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--claude", action="store_true")
    args = parser.parse_args()
    with windows.launch_lock("launcher.sweep"), windows.launch_lock("zzz.daily"):
        check_pending()
        source = read(LEDGER)
        day = game_day("zzz", datetime.now(timezone.utc))
        last = read(MAIL_LEDGER)
        if (MAIL_LEDGER.exists() and not last) or not eligible(source, last, day):
            raise LaunchError("MAIL_SCOPE", "无可补查的同日未操作邮箱")
        if not args.execute:
            print("eligible: mailbox only")
            return
        profile = load_profile("zzz")
        owner = Owner(Event())
        owner.manager = Manager(profile)
        if owner.manager.status()["state"] != "NOT_RUNNING":
            raise LaunchError("RUNNING", "已有窗口，未接管")
        advisor = live_advisor("zzz", claude=True, cancel=owner.cancel) if args.claude else None
        vp = VisualProcessor()
        vp.prepare("zzz")
        status = dict(
            game="zzz",
            mode="mail_only",
            run_id=uuid4().hex,
            day=day,
            source=source["run_id"],
            version=VERSION,
            state="running",
        )
        folder = RUNS / status["run_id"]
        folder.mkdir(parents=True)
        atomic(MAIL_LEDGER, status)
        try:
            with (
                InputController(profile, allow_elevation=True) as ctrl,
                owner.owned(profile, print) as window,
            ):
                live = Live(profile, window, folder, status)
                live.supervisor.advisor = advisor
                live.run(vp, "daily", ctrl)
                status["state"] = "verified"
        except Exception as exc:
            status.update(state="stopped", code=getattr(exc, "code", type(exc).__name__))
            raise
        finally:
            status["closed"] = owner.released("zzz")
            atomic(folder / "summary.json", status)
            atomic(MAIL_LEDGER, status)
            print(status["state"], status.get("extras", {}).get("mail"), "closed", status["closed"])


if __name__ == "__main__":
    main()
