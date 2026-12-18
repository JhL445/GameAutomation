"""Run a bounded, configured-display navigation probe. No daily rewards or farming."""

import argparse
import itertools
import time
from collections import Counter
from dataclasses import asdict
from statistics import median

from apps.ia_probe import Navigator
from apps.vision_events import VisionEvents, encode
from apps.vision_review import ReviewInbox
from apps.vision_triage import Assessment, Decision, step
from apps.vision_trial import AttemptBudget
from dataset_paths import DATASET
from ext_intf import LaunchError, Manager, load_profile
from ext_intf.control import Command, InputController
from ext_intf.feedback import validate_after
from ext_intf.reference import model_view
from visual_processing.stream import ObservationStream

ROOT = DATASET / "vp-live"


def log(path, **data):
    with path.open("a", encoding="utf8") as out:
        print(encode(data), file=out)


def identity(w):
    return w.pid, w.hwnd, w.process_started, w.monitor


def guard(f, owner, game):
    w = f.window
    if (
        f.origin != "WGC"
        or w.game != game
        or identity(w) != owner
        or not model_view(f)
        or w.window_mode != "fullscreen_like"
        or w.is_minimized
    ):
        raise LaunchError("UNSAFE_WINDOW", "Game identity or geometry changed")


def metrics(rows):
    def stats(values):
        vals = sorted(values)
        return {
            "n": len(vals),
            "p50": round(median(vals), 2),
            "p95": round(vals[(95 * len(vals) - 1) // 100], 2),
        }

    return {
        "frames": len(rows),
        "levels_ms": {
            level: stats([r["vp_ms"] for r in rows if r["level"] == level])
            for level in sorted({r["level"] for r in rows})
        },
        "age_ms": stats([r["age_ms"] for r in rows]) if rows else None,
        "decisions": dict(Counter(r["decision"] for r in rows)),
        "actions": dict(Counter(r["local"] for r in rows)),
        "scenes": dict(Counter(r["scene"] for r in rows)),
        "ood": sum(bool(r["ood"]) for r in rows),
        "switches": sum(a["level"] != b["level"] for a, b in itertools.pairwise(rows)),
    }


class Trial:
    def __init__(self, profile, owner, folder, advisor=None):
        self.advisor = advisor
        self.advice = None
        self.profile = profile
        self.game = profile.game
        self.owner = owner
        self.folder = folder
        self.navigator = Navigator(self.game)
        self.policy = self.navigator.route.policy
        self.events = VisionEvents(folder / "dataset")
        self.inbox = ReviewInbox(folder / "inbox")
        self.rows = []
        self.receipt = self.before = None
        self.after = 0
        self.focused = False
        self.history = []
        self.sent = 0
        self.outcome = "stopped"
        self.case = None

    @property
    def phase(self):
        return self.navigator.phase

    def observe(self, item, local, move):
        obs = item.observation
        f = obs.frame
        d = item.decision
        row = {
            "frame": f.frame_id,
            "session": f.session_id,
            "captured_ns": f.captured_ns,
            "phase": self.phase,
            "level": obs.detail,
            "requested": obs.requested,
            "scene": obs.scene,
            "decision": d.kind,
            "location": asdict(self.navigator.location),
            "reason": d.reason,
            "issues": obs.issues,
            "ood": obs.confidence.reasons,
            "local": local,
            "attempt": self.budget.attempts,
            "vp_ms": obs.elapsed_ms,
            "age_ms": round((time.perf_counter_ns() - f.captured_ns) / 1e6, 3),
            "ready": f.input_ready,
            "fg": f.window.is_foreground,
        }
        if local == "ready":
            row["intent"] = move.intent
        self.rows.append(row)
        log(self.folder / "metrics.jsonl", **row)
        summary = (self.phase, obs.scene, obs.detail, d.kind, local, tuple(obs.issues))
        if summary != getattr(self, "last", None):
            print(
                self.phase,
                f.frame_id,
                obs.detail,
                obs.scene,
                d.kind,
                local,
                self.budget.attempts,
                obs.issues,
                flush=True,
            )
            self.last = summary
        self.history = (self.history + [dict(step(obs, d), frame_id=f.frame_id)])[-8:]

    def record(self, item, local, **extra):
        obs, d = item.observation, item.decision
        a = Assessment(obs, (step(obs, d),), d)
        handling = {
            "phase": self.phase,
            "local": local,
            "location": asdict(self.navigator.location),
            **extra,
        }
        case = None
        if local in ("exhausted", "timeout"):
            final = Decision("review", self.phase + "_" + local)
            a = Assessment(obs, tuple(self.history + [step(obs, final)]), final)
            self.case = case = self.inbox.record(a, context=handling)
        self.events.record(a, handling=handling, review_id=case)

    def navigate(self, stream, ctrl):
        start = time.perf_counter_ns()
        self.budget = None
        while self.phase != "complete":
            if (self.folder / "stop").exists():
                return "cancelled"
            if time.perf_counter_ns() - start > 360_000_000_000 or self.sent > 15:
                return "limit"
            if self.budget is None:
                plan = self.navigator.plan()
                self.budget = AttemptBudget(self.phase, plan, time.perf_counter_ns())
                stream.request(plan.request, follow_upgrades=True)
            item = stream.take(after_ns=self.after, timeout=8, max_age_ms=1050)
            obs, d = item.observation, item.decision
            f = obs.frame
            guard(f, self.owner, self.game)
            if self.receipt and f.input_ready:
                validate_after(self.receipt, self.before, f)
            move = self.navigator.inspect(obs, d)
            local = self.budget.update(item, move)
            if local == "ready" and move.operation and not f.window.is_foreground:
                if self.focused:
                    raise LaunchError("NOT_FOREGROUND", "Lost focus after foreground recovery")
                local = "focus"
            self.observe(item, local, move)
            if local in ("timeout", "exhausted"):
                self.record(item, local, attempts=self.budget.attempts, outcome="unverified")
                if self.advisor and self.advice is None:
                    self.advice = self.budget.escalate(self.advisor, f, local, obs.issues)
                    log(
                        self.folder / "actions.jsonl",
                        event="advice",
                        case=self.case,
                        result=self.advice,
                    )
                    if self.advice and self.advice["choice"] == "observe":
                        # Arm a single fresh local confirmation window. No action
                        # may reuse the initial frame or come from Terra's output.
                        self.after = time.perf_counter_ns()
                        self.budget = None
                        continue
                return "external_review"
            if self.advice and local in ("ready", "focus") and obs.scene != self.advice["scene"]:
                self.record(item, "disagreement", outcome="unverified")
                return "external_review"
            if local == "focus":
                activation = None
                try:
                    if self.game == "wuthering" and obs.scene == "ENTRY":
                        activation = ctrl.activate_wu_entry(f)
                    elif self.game == "starrail" and obs.scene == "ENTRY":
                        activation = ctrl.activate_rail_entry(f)
                    else:
                        ctrl.request_foreground(f, via_helper=True)
                except LaunchError as exc:
                    self.record(item, "error", intent="activate", error=exc.code)
                    raise
                self.after = time.perf_counter_ns()
                self.focused = True
                focus = {
                    "intent": "activate",
                    "frame": f.frame_id,
                    "session": f.session_id,
                    "receipt": asdict(activation) if activation else None,
                }
                log(self.folder / "actions.jsonl", event="focus", **focus)
                self.record(item, local, **focus)
                # A click on the uncovered top strip can itself start the login
                # animation. Re-evaluate the current phase, never replay its move.
                self.budget = AttemptBudget(self.phase, self.budget.plan, self.after)
                continue
            if local != "ready":
                request = self.budget.next_request(item, local)
                if request:
                    stream.request(request, follow_upgrades=True)
                self.record(item, local)
                continue
            if self.receipt:
                log(
                    self.folder / "actions.jsonl",
                    event="postcondition",
                    phase=self.phase,
                    receipt_frame=self.receipt.frame_id,
                    session=f.session_id,
                    after_frame=f.frame_id,
                    scene=obs.scene,
                    elapsed_ms=round((f.captured_ns - self.receipt.completed_ns) / 1e6, 2),
                )
                self.receipt = self.before = None
            action = {
                "phase": self.phase,
                "intent": move.intent,
                "destination": move.destination,
                "frame": f.frame_id,
                "session": f.session_id,
                "box": move.box,
                "operation": move.operation,
            }
            log(self.folder / "actions.jsonl", event="decision", **action)
            if move.operation:
                cmd = Command.for_frame(f, move.operation, move.box)
                try:
                    self.receipt = ctrl.perform(f, cmd)
                except LaunchError as exc:
                    self.record(
                        item,
                        "error",
                        intent=move.intent,
                        error=exc.code,
                        outcome="unverified",
                    )
                    raise
                self.sent += 1
                self.before = f
                self.after = self.receipt.completed_ns
                action["receipt"] = asdict(self.receipt)
                log(self.folder / "actions.jsonl", event="receipt", **action)
            else:
                self.after = f.captured_ns
            self.record(item, "ready", action=action)
            self.navigator.advance(move, action.get("receipt"))
            self.advice = None
            self.budget = None
        return "complete"

    def run(self):
        with (
            InputController(self.profile, allow_elevation=True) as ctrl,
            ObservationStream(self.profile, self.policy) as stream,
        ):
            try:
                self.outcome = self.navigate(stream, ctrl)
            except LaunchError as exc:
                self.outcome = exc.code
                log(
                    self.folder / "actions.jsonl",
                    event="interrupted",
                    phase=self.phase,
                    code=exc.code,
                )
                raise
            finally:
                self.events.finish()
                result = dict(
                    merged=self.events.repeated,
                    game=self.game,
                    outcome=self.outcome,
                    phase=self.phase,
                    sent=self.sent,
                    case=self.case,
                    kept=self.events.kept,
                    replaced=stream.replaced,
                    cancelled=stream.cancelled,
                    **metrics(self.rows),
                )
                (self.folder / "summary.json").write_text(encode(result), encoding="utf8")
                print(encode(result), flush=True)
        return self.outcome


def run(game, monitor=None, *, advisor=None):
    folder = ROOT / (time.strftime("%Y%m%d-%H%M%S") + "-" + game)
    folder.mkdir(parents=True, exist_ok=False)
    profile = load_profile(game)
    m = Manager.for_display(profile, monitor or profile.monitor, advance_wuthering=True)
    print(folder, flush=True)
    status = m.status()
    if status["state"] != "NOT_RUNNING" or not status.get("target"):
        raise LaunchError("UNSAFE_WINDOW", "Requires an idle game and configured display")
    result = m.launch()
    print("launch", result.get("action"), result["state"], flush=True)
    if result.get("action") != "launched" or not result.get("pid"):
        raise LaunchError("NOT_OWNED", "No new test instance")
    pid = result["pid"]
    started = None
    try:
        state = m.status(include_window=True)
        if (
            result["state"] != "ON_TARGET"
            or state["state"] != "ON_TARGET"
            or state["pid"] != pid
            or state["hwnd"] != result["hwnd"]
        ):
            raise LaunchError("UNSAFE_WINDOW", "Launch target mismatch")
        started = state["window"]["process_started"]
        trial = Trial(m.p, (pid, state["hwnd"], started, state["target"]), folder, advisor)
        return trial.run()
    finally:
        current = m.status(include_window=True)
        if current.get("pid") == pid and (
            started is None or current.get("window", {}).get("process_started") == started
        ):
            closed = m.close(expected_pid=pid)
            print("close", closed["state"], flush=True)
        final = m.status()["state"]
        log(folder / "lifecycle.jsonl", launch=result["state"], final=final)
        print("final", final, flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("game", choices=("starrail", "wuthering"))
    cli.add_argument("--live", action="store_true", required=True)
    cli.add_argument("--monitor", choices=("primary", "secondary"))
    cli.add_argument("--terra", action="store_true", help="本地复核耗尽后询问已绑定的 Terra 会话")
    options = cli.parse_args()
    advisor = None
    if options.terra:
        from apps.terra import Terra

        advisor = Terra.configured("live")
    if run(options.game, options.monitor, advisor=advisor) != "complete":
        raise SystemExit(1)
