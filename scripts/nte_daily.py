"""CN NTE daily. Dry plan by default. --execute starts an owned client."""

import argparse
import json
import re
import time
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

from apps.nte.agent import COSTS, STAGE, VERSION, Login, Routine, require
from apps.nte.session import ROOT, TRACES, Session
from apps.nte.strategy import DOVE, choose
from ext_intf import FrameCapture, Manager, WindowManager, load_profile
from ext_intf.control import InputController


def check_version(profile):
    """Record the selected package. Only the official launch button admits entry."""
    from configparser import ConfigParser

    cfg = profile.launcher.parent / "NTELauncher" / "UserData" / "Config" / "Config.ini"
    parser = ConfigParser(interpolation=None, strict=False)
    parser.read_string(cfg.read_bytes().decode("utf-8-sig", errors="replace"))
    active = parser.get("MulClient", "Category", fallback="")
    value = (
        parser.get("Game_" + active, "Version", fallback="")
        if active
        else parser.get("Game", "Version_", fallback="")
    )
    return value if re.fullmatch(r"[0-9]+(?:\.[0-9]+){2,3}", value) else None


class Journal:
    """Leave uncertain claims pending across crashes, even across a reset."""

    def __init__(self, folder, *, resume_signin=False):
        self.path = folder / "latest.json"
        self.previous = (
            json.loads(self.path.read_text(encoding="utf8")) if self.path.exists() else {}
        )
        if resume_signin:
            require(gift_checkpoint(self.previous), "GIFT_CHECKPOINT")
            self.data = dict(self.previous)
            return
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
        self.data.update(fields, updated=datetime.now(UTC).isoformat())
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf8")
        tmp.replace(self.path)
        print(json.dumps(fields, ensure_ascii=False), flush=True)


def game_day(now=None):
    # CN daily resets at 05:00 China time.
    return ((now or datetime.now(UTC)).astimezone(UTC) + timedelta(hours=3)).date().isoformat()


def gift_checkpoint(row):
    """Only a held free login receipt can use this recovery path."""
    point = row.get("trace_point") or {}
    day = (row.get("gift") or {}).get("day")
    try:
        when = datetime.fromisoformat(row["updated"])
    except (KeyError, TypeError, ValueError):
        return False
    return (
        row.get("game") == "nte"
        and row.get("mode") == "production"
        and row.get("status") == "review"
        and row.get("node") == "world"
        and row.get("reason") == "GIFT_PROMPT"
        and row.get("preserved") is True
        and row.get("pending") == "claim_signin"
        and row.get("spent") == 0
        and point.get("event") == "result"
        and point.get("observed") == "GIFT_RECEIPT"
        and str(point.get("trace")).endswith("-claim_signin")
        and type(day) is int
        and 1 <= day <= 7
        and when.tzinfo is not None
        and game_day(when) == game_day()
    )


def resume_gift(manager, vision, advisor, journal):
    """Reconcile a delivered free gift on the same client. No claim is sent."""
    import psutil

    row, live = journal.previous, manager.status()
    require(
        advisor
        and live.get("state") == "ON_TARGET"
        and live["pid"] == row.get("owned_pid")
        and psutil.Process(live["pid"]).create_time() == row["owned_started"]
        and check_version(manager.p) == row["package"],
        "GIFT_OWNER",
    )
    with FrameCapture(manager.p, reference_1080=True, fps=3) as camera:
        probe = Session(camera, None, vision, None)
        a, b = camera.read(), camera.read()
        require(
            a.session_id == b.session_id
            and a.frame_id + 1 == b.frame_id
            and all(
                f.origin == "WGC"
                and f.input_ready
                and f.window.is_foreground
                and f.window.hwnd == live["hwnd"]
                and f.window.pid == live["pid"]
                and f.window.process_started == row["owned_started"]
                and vision.read(f.pixels) == "GIFT_RECEIPT"
                and probe.prompt(f, "GIFT_RECEIPT")
                for f in (a, b)
            ),
            "GIFT_CHANGED",
        )
        journal(
            gift_receipt=True,
            pending=None,
            prompt=probe.state["prompt"],
            gift_source=row["trace"],
            gift_point=row["trace_point"],
        )
        result = advisor.review(
            "nte",
            "world",
            "exhausted",
            1,
            1,
            b.pixels,
            control={
                "episode": b.session_id,
                "allowed": ["relocate", "hold", "escalate", "abort"],
                "targets": {"relocate": ["GIFT_RECEIPT"]},
                "observed": "GIFT_RECEIPT",
                "detail": "Confirmed obtained items and close prompt twice after a free event. No payment. Relocate only to dismiss receipt once, check same tile and resume daily.",
            },
        )
        journal(gift_review=result)
        if result and result["choice"] == "abort":
            require(psutil.Process(live["pid"]).create_time() == row["owned_started"], "GIFT_OWNER")
            manager.close(expected_pid=live["pid"])
            journal(preserved=False)
        require(
            result and result["choice"] == "relocate" and result["scene"] == "GIFT_RECEIPT",
            "GIFT_REVIEW",
        )
    return live


def already_complete(row, account, day):
    """Only trust this account's confirmed production result on the same CN day."""
    required = {
        "game": "nte",
        "version": VERSION,
        "mode": "production",
        "day": day,
        "account": account,
        "status": "complete",
        "activity": 100,
        "boxes": 5,
        "pass_tasks": 4,
    }
    return (
        row.get("signin") in ("seven_claimed", "today_claimed")
        and row.get("pending") is None
        and all(row.get(k) == v for k, v in required.items())
    )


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


def resume_entry(manager, vision, advisor, journal):
    """Adopt only our preserved, idle login instance. Never resume a claim."""
    import psutil

    prev = journal.previous
    live = manager.status()
    require(
        advisor
        and live["state"] == "ON_TARGET"
        and prev.get("preserved")
        and prev.get("node") == "login"
        and prev.get("status") == "review"
        and not prev.get("pending")
        and prev.get("spent") == 0
        and prev.get("scene") in (None, "MONTHLY", "MONTHLY_RECEIPT")
        and live["pid"] == prev.get("owned_pid")
        and psutil.Process(live["pid"]).create_time() == prev.get("owned_started"),
        "ENTRY_OWNER",
    )
    with FrameCapture(manager.p, reference_1080=True, fps=3) as camera:

        def pair(scene=None):
            a, b = camera.read(), camera.read()
            scene = scene or vision.read(a.pixels)
            possible = {
                None: ("ENTRY", "MONTHLY", "WORLD", "DOOR"),
                "MONTHLY": ("MONTHLY_RECEIPT", "WORLD", "DOOR"),
                "MONTHLY_RECEIPT": ("WORLD", "DOOR"),
            }
            require(scene in possible[prev.get("scene")], "ENTRY_UNKNOWN")
            require(
                a.session_id == b.session_id
                and a.frame_id + 1 == b.frame_id
                and all(
                    f.origin == "WGC"
                    and f.input_ready
                    and f.window.pid == live["pid"]
                    and f.window.process_started == prev["owned_started"]
                    and f.window.hwnd == live["hwnd"]
                    and vision.read(f.pixels) == scene
                    for f in (a, b)
                ),
                "ENTRY_CHANGED",
            )
            return b, scene

        f, scene = pair()
        result = advisor.review(
            "nte",
            "login",
            "timeout",
            1,
            1,
            f.pixels,
            control={
                "episode": f.session_id,
                "allowed": ["relocate", "hold", "escalate", "abort"],
                "targets": {"relocate": [scene]},
                "observed": scene,
                "previous": prev.get("scene"),
                "detail": "New anchors agree. Confirm candidate to resume. MONTHLY_RECEIPT is obtained items; close only, never re-claim.",
            },
        )
        if result and result["choice"] == "abort":
            require(
                manager.status().get("pid") == live["pid"]
                and psutil.Process(live["pid"]).create_time() == prev["owned_started"],
                "ENTRY_OWNER",
            )
            manager.close(expected_pid=live["pid"])
        require(
            result and result["choice"] == "relocate" and result["scene"] == scene, "ENTRY_REVIEW"
        )
        after, _ = pair(scene)
        require(after.captured_ns > f.captured_ns, "STALE_ENTRY")
        journal.data.update(entry_review=result, entry_source=prev.get("trace"))
    return live


def attempt(
    manager, vision, policy, journal, account, external, *, trial=False, advisor=None, resume=None
):
    import psutil

    from apps.nte.live import Live

    p = manager.p
    if resume is None:
        require(manager.status()["state"] == "NOT_RUNNING", "ALREADY_RUNNING")
        start = manager.launch()
        require(start.get("action") == "launched" and start.get("pid"), "CHECK_LAUNCH")
    else:
        start = resume
        require(
            psutil.Process(start["pid"]).create_time() == journal.previous["owned_started"],
            "ENTRY_OWNER",
        )
    pid = start["pid"]
    proc = psutil.Process(pid)
    born = proc.create_time()
    require(Path(proc.exe()) == p.executable, "INSTANCE_CHANGED")
    keep, s = False, None
    try:
        require(start["state"] == "ON_TARGET", "CHECK_WINDOW")
        journal(
            package=check_version(p), reference_version=VERSION, owned_pid=pid, owned_started=born
        )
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
                state=journal.data,
            )
            # This attempt has a fresh camera session, including on a login restart.
            journal.data.pop("trace_point", None)
            gift = resume is not None and journal.data.get("gift_receipt") is True
            journal(trace=str(s.folder), node="world" if gift else "login")
            port = Live(s, journal)
            if not gift and port.login(policy) == "restart":
                return "restart"
            journal(node="world")
            day = game_day()
            s.guard = lambda: require(game_day() == day, "DAY_CHANGED")
            if trial:
                return dove_trial(port, journal, day, account)
            if gift:
                require(s.observe(8, expected=("GIFT_RECEIPT",)) == "GIFT_RECEIPT", "GIFT_CHANGED")
                port.finish_gift("GIFT_RECEIPT", journal.previous["gift"]["day"])
            else:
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
            if advisor:
                from apps.nte.strategy import supervised_plan

                plan = supervised_plan(
                    advisor,
                    account,
                    day,
                    target,
                    plan,
                    bag_full=journal.previous.get("reason") == "BAG_FULL",
                )
                journal(planning=advisor.records[-1])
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
    except Exception as exc:
        if advisor and s and s.observed is not None:
            f = s.observed
            pending = bool(journal.data.get("pending"))
            keep = True
            result = advisor.review(
                "nte",
                journal.data.get("node", "login"),
                "exhausted",
                1,
                1,
                f.pixels,
                pending=pending,
                issues=[getattr(exc, "code", type(exc).__name__)],
                control={
                    "episode": f.session_id,
                    "last_intent": s.intent,
                    "frame": f.frame_id,
                    "allowed": ["hold", "escalate"] if pending else ["abort", "hold", "escalate"],
                    "targets": {},
                    "owned": True,
                    "scene": journal.data.get("scene"),
                    "spent": journal.data["spent"],
                    "restarts": policy.restarts,
                },
            )
            keep = not result or result["choice"] != "abort"
            journal(review=result, preserved=keep)
        raise
    finally:
        if not keep and manager.status()["state"] != "NOT_RUNNING":
            require(
                proc.is_running() and psutil.Process(pid).create_time() == born,
                "INSTANCE_CHANGED",
            )
            manager.close(expected_pid=pid)
        if not keep:
            require(manager.status()["state"] == "NOT_RUNNING", "CHECK_CLOSE")


def run(
    account="local",
    external=None,
    *,
    trial=False,
    terra_session=None,
    resume_login=False,
    resume_signin=False,
):
    from ext_intf.windows import launch_lock
    from visual_processing.games.nte_growth import GrowthVision

    with launch_lock("nte_daily"):
        advisor = None
        if terra_session:
            from apps.terra import Terra

            require(not trial and external is None, "PLAN_CONFLICT")
            advisor = Terra.configured("live", session=terra_session)
        manager = Manager(load_profile("nte"))
        require(not resume_signin or (advisor and not resume_login and not trial), "GIFT_CONFLICT")
        require(
            resume_login or resume_signin or manager.status()["state"] == "NOT_RUNNING",
            "ALREADY_RUNNING",
        )
        require(not (trial and external is not None), "TRIAL_PLAN")
        root = ROOT / "state" / "nte"
        daily, experiment = Journal(root, resume_signin=resume_signin), Journal(root / "dove")
        journal = experiment if trial else daily
        if not trial and already_complete(journal.previous, account, game_day()):
            print(json.dumps({"action": "already_complete", "day": journal.previous["day"]}))
            return
        policy = Login()

        def milestone(label, elapsed):
            timeline = journal.data.setdefault("launch_times", {})
            timeline[label] = elapsed
            journal(launch_state=label, launch_times=timeline)

        manager.on_state = milestone
        vision = GrowthVision(TRACES)
        resume = resume_entry(manager, vision, advisor, journal) if resume_login else None
        if resume_signin:
            resume = resume_gift(manager, vision, advisor, journal)
            journal(status="running", reason=None, preserved=False, review=None)
        journal(
            action="prepare",
            mode="experiment" if trial else "production",
            history=journal.previous.get("history", []),
        )
        try:
            while (
                attempt(
                    manager,
                    vision,
                    policy,
                    journal,
                    account,
                    external,
                    trial=trial,
                    advisor=advisor,
                    resume=resume,
                )
                == "restart"
            ):
                resume = None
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
    cli.add_argument("--terra-session", help="既有 Terra 常驻会话，用于养成选本和异常复核")
    cli.add_argument(
        "--resume-login", action="store_true", help="由 Terra 复核本轮未操作的原登录窗口后继续"
    )
    cli.add_argument(
        "--resume-signin", action="store_true", help="核验保留的免费签到回执后继续，禁止重领"
    )
    args = cli.parse_args()
    if args.execute:
        run(
            args.account,
            json.loads(args.plan.read_text(encoding="utf-8-sig")) if args.plan else None,
            trial=args.trial_dove,
            terra_session=args.terra_session,
            resume_login=args.resume_login,
            resume_signin=args.resume_signin,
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
