"""Star Rail policies for admission to the daily route and bounded recovery."""

from dataclasses import replace
import time

from apps.state_watch import Streak

WORLD_SECONDS = 5
SUPPLY_TIMEOUT = 30
ATTACH_TIMEOUT = 30
LOGIN_TIMEOUT = 120

# During a validated, non-transactional menu transition it is safe to localize
# again. No re-entry from a battle, a drop, a payment or an unresolved receipt.
NAVIGATION = frozenset(("entry", "world", "daily", "daily_tab", "phone", "to_phone"))
RISK = frozenset(
    (
        "START_BATTLE",
        "MARK_LOCK",
        "MARK_DISCARD",
        "SWAP_FRIEND",
        "VACATE_LAST",
        "CONFIRM_SWAP",
        "PICK_FRIEND",
        "CLAIM_SUPPLY",
        "CONFIRM_SUPPLY",
        "CLAIM_TASK",
        "CLAIM_MILESTONES",
        "CLAIM_HONOR",
    )
)


def pending(task, intent):
    s = task.snapshot
    return bool(
        task.pending
        or s.get("pending_battle")
        or s.get("rewards", {}).get("pending")
        or intent in RISK
        or task.phase in ("battle", "drops", "supply_result", "after_supply")
        or s.get("resume_only")
    )


def recovery_options(task, intent, *, owned):
    choices = ["hold", "escalate"]
    if pending(task, intent):
        return choices
    choices.extend(("wait", "observe"))
    if owned:
        choices.append("abort")
        if task.snapshot["restarts"] < 3 and not task.closing_build:
            choices.append("restart")
    if task.phase in NAVIGATION and not task.closing_build:
        choices.extend(("recover", "relocate", "advance"))
        if intent == "OPEN_GUIDE":
            choices.append("retry")
    return choices


def world_evidence(obs):
    return (
        obs.scene == "WORLD"
        and (obs.facts.get("area") or obs.facts.get("world_hud") is True)
        and not set(obs.issues) - {"latency_unreadable"}
    )


def alternate_world(obs, advice):
    """Require fresh HUD geometry even when the chat OCR failed on the original path."""
    if (
        advice
        and advice.get("choice") in ("advance", "relocate")
        and advice.get("scene") == "WORLD"
        and obs.scene == "UNKNOWN"
        and obs.facts.get("world_hint") == "four_hud_icons"
        and obs.issues == ["insufficient_anchors"]
    ):
        return replace(
            obs,
            scene="WORLD",
            facts={"world_hud": True, "latency_ms": None},
            issues=["latency_unreadable"],
        )
    return obs


class SupplyCheck:
    """A required check, an optional claim. No click originates here."""

    def __init__(self):
        self.frames = Streak()
        self.started = False
        self.passed = False

    def reset(self):
        self.frames.clear()
        self.started = self.passed = False

    def observe(self, task, obs, note):
        """Return whether a new timer starts and whether this sample can reach the IA."""
        if task.phase == "after_supply" and world_evidence(obs):
            self.passed = True
        first = not self.started
        outcome = self.check(obs)
        entering = first and self.started
        if entering:
            note("CHECK_SUPPLY", obs, branch=outcome)
        if outcome == "ready" and "supply_check" not in task.snapshot:
            task.snapshot["supply_check"] = dict(
                result="reward_shown" if task.phase == "after_supply" else "world_stable",
                duration_s=round(self.frames.seconds, 3),
                frames=self.frames.count,
            )
            note("SUPPLY_CHECKED", obs, **task.snapshot["supply_check"])
        return entering, obs.scene != "WORLD" or outcome == "ready"

    def check(self, obs):
        f = obs.frame
        if not (f.input_ready and f.window.is_foreground):
            self.frames.clear()
            return "wait"
        if obs.scene == "TRAIN_SUPPLY":
            self.passed = False
            self.started = True
            self.frames.clear()
            return "card"
        if not world_evidence(obs):
            self.frames.clear()
            return "wait"
        if self.passed:
            return "ready"
        self.started = True
        self.passed = self.frames.push(f, "WORLD") >= WORLD_SECONDS
        return "ready" if self.passed else "checking"


def transition_hint(obs, phase):
    """Confirmed loading/combat is not a failed attempt to read a menu."""
    if obs.scene == "LOADING":
        return True
    if obs.scene != "UNKNOWN":
        return False
    hint = obs.facts.get("transition_hint")
    return (phase == "battle" and hint == "battle_hud") or (
        phase in ("entry", "world", "battle", "to_stage", "exited") and hint == "dark_frame"
    )


def phase_bound(timer, task, now):
    s = task.snapshot
    # Advance on verified progress only. The receipt counter, OCR jitter and the
    # frame index must not buy a stalled action more time.
    progress = (
        task.phase,
        len(s["claims"]),
        len(s["battles"]),
        len((s.get("pending_battle") or {}).get("decisions", ())),
        len(s.get("equipped", ())),
    )
    seconds = {
        "entry": LOGIN_TIMEOUT,
        "world": LOGIN_TIMEOUT,
        "battle": 240,
        "daily": 60,
        "daily_tab": 60,
        "to_stage": 60,
        "stage": 60,
        "exited": 60,
        "drops": 60,
    }.get(task.phase, 30)
    return timer.bound(progress, now, seconds)


def contradicts(task, obs, admission, intent, expected, old):
    # Seeing the old page just after sending an input is common. Do not
    # classify its fade-out as a contradictory destination.
    scene = obs.scene
    if scene in ("UNKNOWN", "LOADING"):
        return False
    if scene == "ENTRY" and (task.phase != "entry" or admission.started) and intent != "ENTER":
        return True
    if scene == "TRAIN_SUPPLY" and task.phase not in (
        "entry",
        "world",
        "supply_result",
        "after_supply",
    ):
        return True
    return bool(expected and scene not in expected and scene != (old or [None])[0])


class RecoverySession:
    """Bound navigation repairs and provide recent, private, game-local context."""

    def __init__(self):
        self.recent = []
        self.recoveries = set()

    def submitted(self, intent, scene, phase):
        self.recent.append(dict(scene=scene, intent=intent, next_phase=phase))
        self.recent = self.recent[-5:]

    def consult(
        self,
        task,
        obs,
        recheck,
        *,
        trigger,
        attempts,
        intent,
        expected,
        started,
        deadline,
        owned,
        inspecting,
        admission,
        check_stop,
        note,
    ):
        """Return False to stop, True to re-observe, or a constrained target scene."""
        options = recovery_options(task, intent, owned=owned)
        # A navigation repair may not bounce forever between two nodes.
        key = (task.phase, intent)
        if key in self.recoveries:
            options = [v for v in options if v in ("hold", "abort", "escalate")]
        context = dict(
            episode=f"{obs.frame.session_id}:{obs.frame.frame_id}",
            allowed=options,
            state=task.phase,
            last_intent=intent,
            expected=sorted(expected or ()),
            observed=obs.scene,
            elapsed_s=round(time.monotonic() - started, 2),
            entry_check=inspecting,
            owned=owned,
            checking_supply=inspecting and admission.started and not admission.passed,
            recent=list(self.recent),
            runtime="daily/full",
            day=task.snapshot.get("game_day"),
            target=task.strategy.get("target"),
            remaining_runs=max(0, task.limit - task.runs),
            restarts=task.snapshot["restarts"],
            timeout_s=round(deadline - started, 2),
        )
        retry = recheck.ask(
            obs.frame,
            task.phase,
            trigger,
            attempts,
            pending=pending(task, intent),
            issues=obs.issues,
            control=context,
        )
        if check_stop:
            check_stop()
        result = recheck.result
        if not result:
            return False
        choice = result["choice"]
        task.snapshot.setdefault("external_reviews", []).append(
            dict(result, trigger=trigger, phase=task.phase, attempts=attempts)
        )
        note(
            "TERRA_DECISION",
            obs,
            choice=choice,
            scene=result["scene"],
            reason=result.get("reason", ""),
            trigger=trigger,
        )
        if choice in ("abort", "restart", "hold", "escalate"):
            task.snapshot["disposition"] = choice
        if not retry:
            return False
        if choice in ("retry", "advance", "recover", "relocate"):
            self.recoveries.add(key)
            return result["scene"]
        return True
