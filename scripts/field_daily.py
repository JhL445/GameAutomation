"""Run a field daily. Default mode is offline. Live requires a pre-opened foreground game."""

import argparse
import hashlib
import json
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from apps.field_policy import GAMES
from apps.field_routine import NotSent, Review, Routine
from dataset_paths import DATASET

ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = (
    "normal",
    "no_echo",
    "waveplate_120",
    "waveplate_180",
    "tacet_180",
    "no_points",
    "already_done",
    "bad_settlement",
    "missing_pass",
    "missing_event",
    "pass_task",
)


class Offline:
    """Feedback supplied by fixtures or archived observations, never by the desktop."""

    def __init__(self, game, rows):
        self.game = game
        self.rows = iter(rows)
        self.current = None

    def start(self):
        self.current = next(self.rows)
        return self.current["view"]

    def balance(self):
        return self.current["view"].get("balance")

    def perform(self, action, before, plan, balance):
        row = next(self.rows, None)
        if row is None:
            raise NotSent("missing_evidence_" + action)
        self.current = row
        return row


def scenario(game, name):
    """Synthetic screen events. No actual claims, images, policy history or runtime files."""
    from scripts.simulate_field import fixture

    if (
        name not in SCENARIOS
        or (
            name in ("no_echo", "waveplate_120", "waveplate_180", "tacet_180")
            and game != "wuthering"
        )
        or (name == "no_points" and game != "genshin")
    ):
        raise ValueError("unsupported scenario for game")
    data = fixture(game, "complete" if name == "already_done" else "unknown")
    ctx = data["ctx"]
    policy = GAMES[game]
    ctx["available"] = {policy.DEFAULT: 40}
    rows = []

    def view(ack, scene, **facts):
        rows.append({"ack": ack, "view": dict(facts, game=game, scene=scene)})

    view(None, "world")
    if name == "missing_event":
        view("open_signin", "world")
        rows[-1]["unavailable"] = True
    else:
        view("open_signin", "signin", signin="claimable")
        view("claim_signin", "signin", signin="claimed")
        view("return_world", "world")
    if name in ("waveplate_120", "waveplate_180", "tacet_180"):
        # Explicit fixture evidence, independent of the live choice function.
        goal, payments = {
            "waveplate_120": (120, (80, 40)),
            "waveplate_180": (180, (80, 80, 40)),
            "tacet_180": (180, (120, 60)),
        }[name]
        if name == "tacet_180":
            ctx.update(prefer_echo=True, available={policy.DEFAULT: 40, policy.FARM: 60})
        ctx.update(budget=sum(payments), double_claim=True)
        initial, one, *_, activity, tiers = data["observations"]
        data["observations"] = [dict(initial, balance=240, waveplate_task_remaining=goal)]
        spent = 0
        for i, payment in enumerate(payments, 1):
            spent += payment
            data["observations"].append(
                dict(
                    one,
                    batch=f"sim-{i}",
                    balance=240 - spent,
                    waveplate_task_remaining=max(0, goal - spent),
                    task_ready=spent >= goal,
                )
            )
        data["observations"].extend(dict(row, balance=240 - spent) for row in (activity, tiers))
    previous = None
    for observation in data["observations"]:
        s = observation.copy()
        ack = s.pop("ack", "open_daily")
        if game == "wuthering":
            s.setdefault("task_ready", False)
            if name == "tacet_180" and ack == "challenge":
                s.update(stage=policy.FARM, echo_obtained=True)
        if game == "genshin":
            s["long_term_points"] = 0 if name == "no_points" else None
        elif name == "no_echo":
            s["echo_obtained"] = False
            if ack == "claim_activity":
                s.update(activity=80, claimable=False)
                view(ack, "daily", **s)
                view(
                    "obtain_echo",
                    "daily",
                    **dict(s, echo_obtained=True, task_ready=True),
                )
                s.update(activity=100, echo_obtained=True, claimable=True)
        view(ack, "daily", **s)
        if ack == "challenge":
            rows[-1].update(
                game=game,
                stage=s["stage"],
                cost=previous - s["balance"],
                batch=s["batch"],
                currency=s["currency"],
                clear=True,
                rewards=True,
                settled=name != "bad_settlement",
                balance_before=previous,
                balance_after=s["balance"],
            )
            if game == "wuthering":
                rows[-1]["multiplier"] = rows[-1]["cost"] // (60 if name == "tacet_180" else 40)
        previous = s["balance"]
    if name != "missing_pass":
        if name == "pass_task":
            view("open_pass", "pass", battle_pass="incomplete", free_task_ready=True)
        view(
            "complete_pass_task" if name == "pass_task" else "open_pass",
            "pass",
            battle_pass="claimable",
        )
        view("claim_battle_pass", "pass", battle_pass="claimed", pass_rewards="claimable")
        view("claim_pass_rewards", "pass", battle_pass="claimed", pass_rewards="claimed")
    return ctx, rows


def simulate(game, name="normal"):
    ctx, rows = scenario(game, name)
    return Routine(ctx, "simulation").run(Offline(game, rows))


def game_day(offset, now=None):
    local = (now or datetime.now(UTC)).astimezone(timezone(timedelta(hours=offset)))
    return (local - timedelta(hours=4)).date().isoformat()


class Journal:
    """Atomic per-account checkpoints. Never continue past an unresolved input."""

    def __init__(self, root, game, account):
        self.game, self.account = game, account
        path = root / game / hashlib.sha256(account.encode()).hexdigest()[:24]
        path.mkdir(parents=True, exist_ok=True)
        self.file = path / "daily.json"
        self.log = json.loads(self.file.read_text(encoding="utf8")) if self.file.exists() else {}
        self.run_id = uuid4().hex

    def prepare(self, day, limit):
        spent = 0
        history = []
        for run_id, r in self.log.items():
            if r.get("pending") or r.get("stop") == "running":
                if self.game == "wuthering" and r.get("account") == self.account:
                    from apps.wuthering.revive import prior_unpaid_defeat
                    from apps.wuthering.trial_lock import denied_before_entry

                    if (
                        r.get("day", "") < day
                        and r.get("node") == "team"
                        and denied_before_entry(r, run_id, day, DATASET / self.game / "daily")
                    ):
                        # An old, explicitly denied trial never reached combat.
                        # No new same-day allowance, no rewriting the old record.
                        continue
                    if prior_unpaid_defeat(r, run_id, day, DATASET / self.game / "daily"):
                        # Old evidence stays immutable. Never reuse this failed
                        # challenge as a successful plan or a current-day debit.
                        continue
                raise Review("previous_action_needs_review")
            if r["day"] == day:
                spent += r["spent"]
                if r["stop"] == "finish":
                    raise Review("already_verified")
            if r.get("selection") and r["stop"] == "finish" and r["spent"] > 0:
                history.append(dict(r["selection"], mode="production", pending=False, settled=True))
        return max(0, limit - spent), tuple(history)

    def progress_guard(self, day):
        """A fresh process cannot reset the same day's no-progress allowance."""
        for report in reversed(self.log.values()):
            if report.get("day") == day and report.get("spent", 0):
                return report.get("progress_guard")
        return None

    waveplate_guard = progress_guard

    def save(self, report):
        report["run_id"] = self.run_id
        self.log[self.run_id] = report
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.log, ensure_ascii=False, indent=2), encoding="utf8")
        tmp.replace(self.file)


def validate_wuthering_event_handoff(report, route, owner, request, answer):
    """Validate an interrupted navigation, not a claim or a payment."""
    from apps.terra import validate
    from visual_processing.demonstration import events, load_image

    validate(request, answer)
    if (
        report.get("game") != "wuthering"
        or report.get("mode") != "production"
        or report.get("pending") != "open_signin"
        or report.get("spent") != 0
        or report.get("daily")
        or report.get("selection") is not None
        or report.get("events") != [{"action": "open_signin"}]
        or request.get("mode") != "live"
        or request.get("kind") != "plan"
        or request.get("game") != "wuthering"
        or answer.get("choice") != "adopt"
        or request.get("identity", {}).get("day") != report.get("day")
        or request.get("identity", {}).get("version") != report.get("version")
    ):
        raise Review("event_handoff_context")
    rows = events(route / "007-view")
    decisions = [x for x in rows if x.get("event") == "decision"]
    receipts = [x for x in rows if x.get("event") == "receipt"]
    frames = [x for x in rows if x.get("event") == "frame"]
    if len(decisions) != 1 or len(receipts) != 1 or len(frames) < 2:
        raise Review("event_handoff_receipt")
    d, r, frame = decisions[0], receipts[0], frames[-1]
    meta = frame["frame"]
    load_image(route / "007-view", frame)
    if (
        d.get("intent") != "inspect_events"
        or d.get("command", {}).get("operation") != "click_element"
        or r.get("state") != "SENT"
        or r.get("action") != "reviewed_click"
        or r.get("frame_id") != meta.get("frame_id")
        or r.get("session_id") != meta.get("session_id")
        or (meta.get("pid"), meta.get("hwnd")) != owner[:2]
        or meta.get("source") != "WGC"
        or not frame.get("input_ready")
        or meta.get("ready_ns", 0) > r.get("completed_ns", 0)
    ):
        raise Review("event_handoff_identity")
    after = events(route / "008-view")
    later = [x for x in after if x.get("event") == "frame"]
    if not later or any(x.get("event") in ("decision", "receipt") for x in after):
        raise Review("event_handoff_extra_input")
    last = later[-1]
    load_image(route / "008-view", last)
    if (
        (last["frame"].get("pid"), last["frame"].get("hwnd")) != owner[:2]
        or last["frame"].get("session_id") != r.get("session_id")
        or last["frame"].get("captured_ns", 0) <= r.get("completed_ns", 0)
    ):
        raise Review("event_handoff_result")
    return r


def live(
    args,
    *,
    check=None,
    progress=None,
    ready=None,
    farm=False,
    proposal=None,
    planning=None,
    provider=None,
):
    from contextlib import nullcontext

    from apps.field_live import LivePort
    from ext_intf.windows import launch_lock

    game = args.game
    day = args.day

    def guard():
        if check:
            check()
        if game_day(args.utc_offset) != day:
            raise Review("game_day_changed")

    with launch_lock(game):
        guard()
        journal = Journal(ROOT / "state" / "field", game, args.account)
        if getattr(args, "resume_commission", False):
            from apps.genshin import live_daily

            if game != "genshin" or not live_daily.enabled(getattr(args, "advisor", None)):
                raise Review("missing_commission_session")
            return live_daily.run(args, journal, 0, guard, progress, ready)
        budget, history = journal.prepare(day, args.budget)
        if game == "genshin" and not getattr(args, "demo_default", False):
            from apps.genshin import live_daily

            if live_daily.enabled(getattr(args, "advisor", None)):
                return live_daily.run(args, journal, budget, guard, progress, ready)
        if (
            game == "genshin"
            and ready is None
            and not proposal
            and not getattr(args, "demo_default", False)
        ):
            from ext_intf import WindowManager, load_profile
            from scripts.daily_sweep import training_only

            profile = load_profile(game)
            if training_only(profile):
                from scripts.probe_genshin_training import run as refresh_training

                record = refresh_training(
                    account=args.account,
                    advisor=getattr(args, "advisor", None),
                    existing=WindowManager(profile).get_info(),
                    check=guard,
                )
                # The guide is verified separately. Do not mark commissions complete.
                return {
                    "game": game,
                    "mode": "production",
                    "stop": "training_only_version",
                    "daily": False,
                    "spent": 0,
                    "pending": None,
                    "target": record["name"],
                    "recommendation": record["suggestion"],
                    "handoff": "daily_calibration",
                }
        p = GAMES[game]
        ctx = {
            "game": game,
            "day": day,
            "account": args.account,
            "version": p.VERSION,
            "budget": budget,
            "available": p.live_routes() if game == "wuthering" else {p.DEFAULT: 40},
            "target": {},
        }
        startup = nullcontext()
        if game == "wuthering" and not proposal and not getattr(args, "demo_default", False):
            from apps.wuthering.growth import WavePlanning

            if planning is None:
                planning = WavePlanning(
                    ROOT / "state" / game,
                    args.account,
                    day,
                    budget,
                    provider,
                    local_only=getattr(args, "local_only", False),
                )
                startup = planning.starting()
        ctx.update(progress_guard=journal.progress_guard(day))
        if game == "wuthering":
            ctx.update(double_claim=not getattr(args, "single_rewards", False), prefer_echo=True)
        if proposal:
            ctx["target"] = proposal["snapshot"]
        folder = DATASET / game / "daily" / journal.run_id
        with startup:
            port = LivePort(game, folder, guard, not args.require_points, farm=farm)
            port.advisor = getattr(args, "advisor", None)
            if game in ("wuthering", "genshin"):
                from apps.recovery import Supervisor

                port.supervisor = getattr(args, "supervisor", None) or Supervisor(
                    game, port.advisor
                )
                if port.supervisor.game != game:
                    raise Review("review_game_changed")
                # Supervised continuations and the normal entry must use one
                # binding. Never silently switch to a different reviewer.
                if port.supervisor.advisor is None:
                    port.supervisor.advisor = port.advisor
                elif port.advisor is not None and port.supervisor.advisor is not port.advisor:
                    raise Review("review_session_changed")
                port.advisor = port.supervisor.advisor
                port.supervisor.check = guard
                port.supervisor.context.update(day=str(day), budget=budget)
                port.external_reviews = port.supervisor.reviews
            if ready:
                startup_report = dict(
                    ctx,
                    mode="production",
                    spent=0,
                    pending=None,
                    stop="running",
                    daily=False,
                    review=[],
                    events=[],
                    node="login",
                )
                if game == "wuthering":
                    startup_report["launch_owner"] = list(port.owner)

                def startup_changed():
                    port.supervisor.archive(startup_report)
                    journal.save(startup_report)
                    if planning and hasattr(planning, "startup_record"):
                        port.supervisor.archive(planning.startup_record)
                        planning.store.update(planning.startup_record)

                port.supervisor.on_change = startup_changed
                try:
                    ready(port, guard)
                except Exception as exc:
                    if port.supervisor.disposition != "restart":
                        port.supervisor.finish()
                    startup_report.update(stop=getattr(exc, "code", type(exc).__name__))
                    startup_changed()
                    raise
                finally:
                    port.supervisor.on_change = None

        def save(report):
            port.supervisor.archive(report)
            journal.save(report)
            if progress:
                progress(report)

        routine = Routine(
            ctx,
            "production",
            history=history,
            external=proposal["plan"] if proposal else None,
            assume_points=not args.require_points,
            save=save,
            planning=planning,
            farm=farm,
        )
        if game == "wuthering" and getattr(port, "owner", None):
            if planning:
                planning.prior_runs = tuple(journal.log.values())
            routine.report["launch_owner"] = list(port.owner)
            if getattr(port, "resume_daily", None):
                routine.report["resumed_from"], routine.report["signin"] = port.resume_daily
                if getattr(port, "resume_radio", None):
                    routine.report.update(daily=True, activity=port.resume_radio, node="B1.pass")
                    port.supervisor.context.update(phase="B1.pass", intent="inspect_radio")
        port.supervisor.on_change = routine.checkpoint
        return routine.run(port)


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("game", choices=GAMES)
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--scenario", choices=SCENARIOS)
    mode.add_argument(
        "--execute",
        action="store_true",
        help="已登录游戏前台，允许任务输入及限额内普通体力支付",
    )
    cli.add_argument("--terra-session", help="常驻 Terra 会话 ID")
    cli.add_argument("--terra", action="store_true", help="鸣潮规划和复核，原神仅复核异常")
    cli.add_argument("--claude", action="store_true", help="由 Claude 复核异常和规划鸣潮、原神养成")
    cli.add_argument("--local-only", action="store_true", help="鸣潮只使用本地历史和默认策略")
    cli.add_argument("--account", help="本机账号别名")
    cli.add_argument("--day", help="服务器游戏日 YYYY-MM-DD")
    cli.add_argument("--utc-offset", type=int, choices=range(-12, 15))
    cli.add_argument("--budget", type=int, help="本游戏日普通体力累计支出上限")
    cli.add_argument("--require-points", action="store_true", help="原神必须识别长效历练点")
    args = cli.parse_args(argv)
    if args.terra_session and not args.terra:
        cli.error("--terra-session 需要 --terra")
    if args.claude and args.terra:
        cli.error("Claude 与 Terra 不能同时接管")
    if (args.terra or args.claude) and (not args.execute or args.local_only):
        cli.error("外部监督仅用于正式每日，不与 --local-only 并用")
    if args.execute:
        limit = 120 if args.game == "genshin" else 240
        if (
            not args.account
            or not args.account.strip()
            or args.utc_offset is None
            or not args.day
            or args.budget is None
            or not 0 <= args.budget <= limit
        ):
            cli.error(f"实机需要 --account --day --utc-offset --budget (0..{limit})")
        try:
            if args.terra or args.claude:
                from apps.terra import live_advisor

                args.advisor = live_advisor(
                    args.game, claude=args.claude, session=args.terra_session
                )
            from apps.learning import standalone, after_close

            with standalone(args.game) as discoveries:
                discoveries.account = args.account
                report = live(args, provider=getattr(args, "advisor", None))
            if args.claude and report.get("stop") == "finish":
                after_close(discoveries)
        except Exception as exc:  # noqa: BLE001 - CLI boundary, never replay a failed command
            reason = (
                str(exc) if isinstance(exc, Review) else getattr(exc, "code", type(exc).__name__)
            )
            report = {
                "game": args.game,
                "mode": "production",
                "stop": reason,
                "handoff": None if reason == "already_verified" else "codex",
            }
        ok = report["stop"] in ("finish", "already_verified")
    elif (
        any(v is not None for v in (args.account, args.day, args.utc_offset, args.budget))
        or args.require_points
    ):
        cli.error("实机参数只适用于 --execute")
        ok = report["evidence"]["stop"] == "verified_segments" and all(
            report[k]["daily"]
            and report[k]["spent"] == 0
            and report[k]["stop"] == "missing_evidence_open_pass"
            for k in ("daily", "after_daily")
        )
    else:
        try:
            report = simulate(args.game, args.scenario or "normal")
        except ValueError as exc:
            cli.error(str(exc))
        ok = report["stop"] == "finish"
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
