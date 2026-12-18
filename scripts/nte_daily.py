"""CN NTE daily. Dry plan by default. --execute starts an owned client."""

import argparse
import json
import re
import time
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from apps.nte.agent import COSTS, STAGE, VERSION, Login, Routine, require
from apps.nte.session import ROOT, TRACES, Session
from apps.nte.strategy import DOVE, choose
from ext_intf import FrameCapture, Manager, WindowManager, load_profile
from ext_intf.control import InputController


def check_version(profile):
    cfg = profile.launcher.parent / "NTELauncher" / "UserData" / "Config" / "Config.ini"
    matches = re.findall(rb"(?m)^Version_=([0-9.]+)\s*$", cfg.read_bytes())
    require(matches == [VERSION.encode()], "CHECK_VERSION")


class Journal:
    """Leave uncertain claims pending across crashes, even across a reset."""

    def __init__(self, folder):
        self.path = folder / "latest.json"
        self.previous = (
            json.loads(self.path.read_text(encoding="utf8")) if self.path.exists() else {}
        )
        require(not self.previous.get("pending"), "PENDING_CLAIM")
        self.data = {
            "game": "nte",
            "version": VERSION,
            "stage": STAGE,
            "source": "local_fallback",
            "status": "running",
            "spent": 0,
            "restarts": 0,
            "pending": None,
        }
        folder.mkdir(exist_ok=True, parents=True)

    def __call__(self, **fields):
        self.data.update(fields, updated=datetime.now(timezone.utc).isoformat())
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf8")
        tmp.replace(self.path)
        print(json.dumps(fields, ensure_ascii=False), flush=True)


def game_day(now=None):
    # CN daily resets at 05:00 China time.
    return (
        ((now or datetime.now(timezone.utc)).astimezone(timezone.utc) + timedelta(hours=3))
        .date()
        .isoformat()
    )


def already_complete(row, account, day):
    """Only trust this account's confirmed production result on the same CN day."""
    required = {
        "game": "nte",
        "version": VERSION,
        "mode": "production",
        "day": day,
        "account": account,
        "status": "complete",
        "signin": "seven_claimed",
        "activity": 100,
        "boxes": 5,
        "pass_tasks": 4,
    }
    return row.get("pending") is None and all(row.get(k) == v for k, v in required.items())


def dove_trial(port, journal, day, account):
    """An isolated single settlement. No production history, daily or pass claims."""
    from apps.nte.strategy import TARGET, Plan

    plan = Plan(account, day, TARGET, *DOVE, "experiment")
    journal(
        day=day,
        account=account,
        stage=DOVE,
        source=plan.source,
        trace=str(port.s.folder),
    )
    port.go("guide", "nte_guide", "INDEX", "DAILY_DONE", "LOGIN_TASK", "DAILY20")
    require(port.travel(plan) == "DOVE", "STAGE_CHANGED")
    result = Routine(port, journal, plan=plan).challenge("DOVE", costs=(40,))
    journal(scene=result, action="trial_verified")
    return "complete"


def attempt(manager, vision, policy, journal, account, external, *, trial=False):
    import psutil

    from apps.nte.live import Live

    p = manager.p
    require(manager.status()["state"] == "NOT_RUNNING", "ALREADY_RUNNING")
    check_version(p)
    start = manager.launch()
    require(start.get("action") == "launched" and start.get("pid"), "CHECK_LAUNCH")
    pid = start["pid"]
    proc = psutil.Process(pid)
    born = proc.create_time()
    require(Path(proc.exe()) == p.executable, "INSTANCE_CHANGED")
    try:
        require(start["state"] == "ON_TARGET", "CHECK_WINDOW")
        check_version(p)
        w = WindowManager(p).get_info()
        require(
            (w.pid, w.process_started, w.monitor) == (pid, born, start["target"]),
            "INSTANCE_CHANGED",
        )
        owner = (pid, w.hwnd, born, w.monitor, w.display_key)
        with (
            InputController(p, allow_elevation=True) as ctrl,
            FrameCapture(p, reference_1080=True, fps=20, realtime=True) as camera,
        ):
            from visual_processing.processor import VisualProcessor

            processor = VisualProcessor()
            processor.prepare("nte")
            s = Session(
                camera,
                ctrl,
                vision,
                owner,
                TRACES / ("dove" if trial else "daily") / str(time.time_ns()),
                processor=processor,
            )
            port = Live(s, journal)
            if port.login(policy) == "restart":
                return "restart"
            day = game_day()
            s.guard = lambda: require(game_day() == day, "DAY_CHANGED")
            if trial:
                return dove_trial(port, journal, day, account)
            port.signin()
            target = port.snapshot()
            history = journal.previous.get("history", [])
            plan = choose(
                account,
                day,
                target,
                external=external,
                history=history,
                bag_full=journal.previous.get("reason") == "BAG_FULL",
            )
            journal(
                day=day,
                account=account,
                stage=plan.key,
                source=plan.source,
                target=target,
                plan=asdict(plan),
            )
            Routine(port, journal, plan=plan).run()
            s.guard()
            if journal.data["spent"] > 0:
                row = dict(asdict(plan), mode="production", settled=True, pending=False)
                journal(history=(history + [row])[-32:])
            return "complete"
    finally:
        if manager.status()["state"] != "NOT_RUNNING":
            require(
                proc.is_running() and psutil.Process(pid).create_time() == born,
                "INSTANCE_CHANGED",
            )
            manager.close(expected_pid=pid)
        require(manager.status()["state"] == "NOT_RUNNING", "CHECK_CLOSE")


def run(account="local", external=None, *, trial=False):
    from ext_intf.windows import launch_lock
    from visual_processing.games.nte_growth import GrowthVision

    with launch_lock("nte_daily"):
        manager = Manager(load_profile("nte"))
        require(manager.status()["state"] == "NOT_RUNNING", "ALREADY_RUNNING")
        require(not (trial and external is not None), "TRIAL_PLAN")
        root = ROOT / "state" / "nte"
        daily, experiment = Journal(root), Journal(root / "dove")
        journal = experiment if trial else daily
        if not trial and already_complete(journal.previous, account, game_day()):
            print(json.dumps({"action": "already_complete", "day": journal.previous["day"]}))
            return
        policy = Login()
        journal(
            action="prepare",
            mode="experiment" if trial else "production",
            history=journal.previous.get("history", []),
        )
        try:
            vision = GrowthVision(TRACES)
            while (
                attempt(manager, vision, policy, journal, account, external, trial=trial)
                == "restart"
            ):
                journal(action="restart", restarts=policy.restarts)
                time.sleep(4)
        except BaseException as exc:
            journal(status="review", reason=getattr(exc, "code", type(exc).__name__))
            raise
        journal(
            status="daily_complete_event_review"
            if journal.data.get("signin") == "review_event"
            else "complete"
        )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--execute", action="store_true")
    cli.add_argument("--trial-dove", action="store_true", help="单场小心鸽子 VII，仅结算 40")
    cli.add_argument("--account", default="local", help="本机账号别名。切换账号时使用不同别名")
    cli.add_argument("--plan", type=Path, help="当天的外部养成方案 JSON")
    args = cli.parse_args()
    if args.execute:
        run(
            args.account,
            json.loads(args.plan.read_text(encoding="utf-8-sig")) if args.plan else None,
            trial=args.trial_dove,
        )
    else:
        print(
            json.dumps(
                {
                    "mode": "plan",
                    "version": VERSION,
                    "stage": DOVE if args.trial_dove else STAGE,
                    "costs": (40,) if args.trial_dove else COSTS,
                    "refill": ["reserve", "vial_60"],
                    "strategy": "experiment" if args.trial_dove else "external/history/daily_only",
                },
                ensure_ascii=False,
            )
        )
