"""Star Rail policies for admission to the daily route and bounded recovery."""

from dataclasses import replace
import time

from apps.state_watch import Streak
from . import incidents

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
        "REPEAT_ECHO",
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
        "CLAIM_SIGNIN",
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


def selected_support(task, obs):
    """A matched swap has no outstanding debit. Never offer another swap."""
    friend = getattr(task, "friend", None)
    s, f = task.snapshot, obs.facts
    slot = f.get("support_slot")
    return bool(
        task.phase == "friend"
        and friend
        and friend.phase == "confirm"
        and friend.verified_swap_row
        and not friend.fallback
        and s.get("pending_action") == "SWAP_FRIEND"
        and (s.get("last_receipt") or {}).get("state") == "SENT"
        and not task.pending
        and not s.get("rewards", {}).get("pending")
        and obs.scene == "SUPPORT"
        and f.get("support") is True
        and f.get("members") == friend.members
        and type(slot) is int
        and 1 <= slot <= 4
        and friend.selected_slot in (None, slot)
        and f.get("support_name") == friend.members[slot - 1]
        and f.get("selected_row") in (None, friend.verified_swap_row)
        and f.get("message") != "队伍角色已满"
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


def guide_recovery(task, obs, intent):
    """Only offer navigation while the weekly branch has no debit to reconcile."""
    if (
        task.phase not in ("select_stage", "echo_list")
        or task.day.weekday() != 0
        or task.trial
        or task.refresh_only
        or task.closing_build
        or task.defer_weekly
        or pending(task, intent)
        or task.echo_expected is not None
        or task.echo_remaining == 0
        or task.strategy.get("needs_echo") is None
        or not task.strategy.get("stage")
        or obs.scene not in ("BUILD_PLAN", "GUIDE_CATEGORIES", "ECHO_LIST")
        or intent not in ("FIND_ECHO", "ECHO_LIST", "OPEN_BUILD")
        or sum(e.get("id") == "category_list" for e in obs.elements) != 1
    ):
        return {}
    targets = {"use_cavern": [obs.scene]}
    if (
        intent == "FIND_ECHO"
        and obs.scene != "ECHO_LIST"
        and not task.guide_extension
        and not any(e.get("id") == "echo_tab" for e in obs.elements)
    ):
        targets["scroll_guide"] = [obs.scene]
    return targets


def reauth_dialog(obs):
    return (
        obs.scene == "NETWORK_ERROR"
        and obs.status == "ok"
        and not obs.issues
        and obs.facts.get("network_verified") is True
        and obs.facts.get("reauth_prompt") is True
        and sum(e.get("id") == "network_ack" and e.get("label") == "确认" for e in obs.elements)
        == 1
    )


def blocked_relogin(task, obs, intent):
    """The legacy resume path proves that a blocked honor click was never sent."""
    gate = getattr(task, "blocked_honor", None)
    proof = task.snapshot.get("blocked_input_recheck", {})
    return (
        intent is None
        and task.phase == "network_relogin"
        and bool(gate)
        and proof.get("code") == "POINT_BLOCKED"
        and proof.get("state") == "awaiting_honor"
        and bool(gate.get("sha256"))
        and proof.get("source_sha256") == gate["sha256"]
        and not task.pending
        and not task.snapshot.get("pending_battle")
        and task.snapshot.get("rewards", {}).get("pending") == "claim_battle_pass"
        and reauth_dialog(obs)
    )


def can_reconnect(task, obs, intent):
    """Allow one externally approved re-login after a previous local disconnect."""
    return (
        reauth_dialog(obs)
        and not pending(task, intent)
        and not task.snapshot.get("external_relogin")
        and not task.closing_build
        and not task.trial
        and not task.refresh_only
    )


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
        and advice.get("choice") in ("advance", "relocate", "rejoin")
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
        if task.phase == "entry" and outcome in ("checking", "ready"):
            # The map is loaded. The independent supply check can still
            # intercept a delayed card, but must never send another login.
            task.phase = "world"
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
    if phase in ("entry", "world") and hint in (
        "loading_backdrop",
        "startup_warning",
        "welcome_banner",
    ):
        # A matching background buys no extra time and cannot authorize input.
        # Only use it after the stronger dialog detectors found no other signal.
        return obs.issues == ["insufficient_anchors"] and not obs.elements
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
        support = trigger in ("timeout", "exhausted") and selected_support(task, obs)
        if support:
            expected = {"SUPPORT", "TEAM"}
            options.extend(("wait", "observe"))
        guide = guide_recovery(task, obs, intent) if trigger in ("exhausted", "timeout") else {}
        if guide:
            options = [v for v in options if v != "restart"] + list(guide)
        incident = incidents.record(
            task,
            obs,
            incidents.category(task, obs, trigger),
            trigger,
            attempts=attempts,
            action=intent,
        )
        if (
            not expected
            and task.phase == "select_stage"
            and intent == "FIND_ECHO"
            and not pending(task, intent)
            and trigger in ("timeout", "exhausted")
        ):
            # Scrolling is reversible. Only the original guide views may resume this search.
            expected = {"BUILD_PLAN", "GUIDE_CATEGORIES", "ECHO_LIST"}
        if trigger == "network":
            options = [v for v in options if v in ("wait", "abort", "hold", "escalate", "restart")]
            if can_reconnect(task, obs, intent):
                options.append("reconnect")
        if obs.facts.get("resource_retry") and trigger == "exhausted":
            options = [v for v in options if v in ("wait", "abort", "hold", "escalate")]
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
            incident=incident["kind"],
            relogin_verified="reconnect" in options,
            local_relogin=bool(task.snapshot.get("local_relogin")),
            login_retries=task.snapshot.get("login_retries", 0),
            resource_retries=task.snapshot.get("resource_retries", 0),
            day=task.snapshot.get("game_day"),
            target=task.strategy.get("target"),
            remaining_runs=max(
                0, task.limit - sum(b.get("runs", 1) for b in task.snapshot.get("battles", ()))
            ),
            restarts=task.snapshot["restarts"],
            timeout_s=round(deadline - started, 2),
        )
        if guide:
            context.update(
                weekly_search=True,
                targets=guide,
                guide=task.snapshot.get("guide_search"),
                visible=[name for name, _ in obs.facts.get("categories", [])],
            )
        if support:
            context.update(
                detail=f"已发出第{task.friend.row}行好友互换，原四人及同名支援已核实。"
                "若仍在支援页且选择正确，可 control 点击确认一次，交回 TEAM。不要重选或开战。"
            )
        called = time.monotonic()
        retry = recheck.ask(
            obs.frame,
            task.phase,
            trigger,
            attempts,
            pending=pending(task, intent) and not support,
            issues=obs.issues,
            control=context,
        )
        if check_stop:
            check_stop()
        result = recheck.result
        if not result:
            return False
        choice = result["choice"]
        if support and retry and choice == "control":
            # A proposal alone proves nothing. Only a fresh TEAM pair with
            # the same team, members and support slot may authorize battle.
            task.friend.slot = obs.facts["support_slot"]
            task.friend.phase = "verify"
        trial = recheck.adaptation
        local = bool(trial and trial.hit)
        if trial:
            incident.update(rule_id=trial.pattern.key, rule_source=trial.audit["source"])
        incident.update(
            reply_valid=recheck.accepted,
            elapsed_s=round(time.monotonic() - called, 3),
            reason=result.get("reason", ""),
        )
        if recheck.delegation and recheck.delegation.audit:
            incident["delegation"] = recheck.delegation.audit
        if not local:
            decision = trial.audit["proposal"] if trial else result
            incident["external"] = decision["choice"]
            task.snapshot.setdefault("external_reviews", []).append(
                dict(decision, trigger=trigger, phase=task.phase, attempts=attempts)
            )
        tag = (
            "CLAUDE_DECISION"
            if getattr(recheck.advisor, "provider_name", None) == "Claude"
            else "TERRA_DECISION"
        )
        if local:
            tag = "LOCAL_RULE"
        note(
            tag,
            obs,
            choice=choice,
            scene=result["scene"],
            reason=result.get("reason", ""),
            trigger=trigger,
        )
        if choice in ("abort", "restart", "hold", "escalate") and not retry:
            task.snapshot["disposition"] = choice
        if not retry:
            return False
        if choice in guide:
            return result["scene"]
        if choice in ("retry", "advance", "recover", "relocate"):
            self.recoveries.add(key)
            return result["scene"]
        return True
