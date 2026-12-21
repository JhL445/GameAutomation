"""Local field daily loop. A port supplies evidence, never a list of commands."""

from dataclasses import asdict, dataclass, field
from typing import Protocol

from apps.field_policy import GAMES, select
from apps.field_progress import ChallengeProgress, WUTHERING_NODE
from apps.genshin import controller as commissions
from apps.wuthering import controller as activity
from apps.wuthering.strategy import reward_multiplier

CONTROLLERS = {"genshin": commissions, "wuthering": activity}


class Review(Exception):
    """Recoverable uncertainty. Do not retry a possibly committed action."""


class NotSent(Review):
    """The adapter explicitly refused before the first input."""


@dataclass(frozen=True)
class Challenge:
    """The selected route keeps its unit price. Only this clearance has a multiplier."""

    stage: str
    cost: int
    multiplier: int = 1

    @property
    def payment(self):
        return self.cost * self.multiplier


class Port(Protocol):
    def start(self) -> dict: ...
    def balance(self) -> int: ...
    def perform(self, action: str, before: dict, plan, balance) -> dict: ...


def intent(game, facts, assume_points=True):
    """Propose one daily action, including the optional, free WuWa fallback."""
    if facts.get("game") != game or facts.get("scene") != "daily":
        return "inspect_daily"
    for error in ("pending", "network_error", "bag_full"):
        if facts.get(error):
            return error
    step = CONTROLLERS[game].decide(facts, assume_points=assume_points)
    if facts.get("complete") is True and step != "finish":
        return "conflicting_completion"
    if step == "finish" and facts.get("claimable") is True:
        return "conflicting_completion"
    return step


def planned_action(game, facts, assume_points, *, farm=False):
    """Sweep-only farming uses observed counters, never invents reward eligibility."""
    step = intent(game, facts, assume_points)
    if not farm or step not in ("inspect_activity", "inspect_commissions"):
        return step
    if (
        facts.get("complete")
        or facts.get("claimable") is not None
        or facts.get("task_ready")
        or facts.get("bonus_claimed") is not None
    ):
        return step
    if CONTROLLERS[game].farm_fallback(facts, assume_points=assume_points):
        return "challenge"
    return step


CLAIMS = {
    "claim_tiers": ("claimed_tiers", 5),
    "claim_activity": ("activity", None),
    "claim_commissions": ("commission_rewards", 4),
    "claim_bonus": ("bonus_claimed", True),
    "obtain_echo": ("echo_obtained", True),
}
PASS_FIELDS = ("battle_pass", "pass_rewards")


def advanced(key, old, new):
    field_name, limit = CLAIMS[key]
    a, b = old.get(field_name), new.get(field_name)
    if limit is True:
        return a is False and b is True
    return type(a) is int and type(b) is int and a < b and (limit is None or b <= limit)


def progress(game, old, new):
    key = "resin_progress" if game == "genshin" else "waveplate_task_remaining"
    a, b = old.get(key), new.get(key)
    if game == "wuthering":
        a, b = b, a
        if advanced("claim_activity", old, new) or new.get("task_ready") is True:
            return True
    return type(a) is int and type(b) is int and 0 <= a < b


@dataclass
class Routine:
    ctx: dict
    mode: str
    external: dict | None = None
    history: tuple = ()
    assume_points: bool = True
    save: object = None
    farm: bool = False
    planning: object = None
    report: dict = field(init=False)

    def __post_init__(self):
        g = self.ctx["game"]
        if (
            self.mode not in ("simulation", "replay", "production")
            or self.ctx["version"] != GAMES[g].VERSION
            or not self.ctx.get("account")
            or type(self.ctx["budget"]) is not int
            or not 0 <= self.ctx["budget"] <= 240
        ):
            raise ValueError("Invalid daily context")
        if self.planning:
            self.planning.attach(self.ctx)
        self.report = {k: self.ctx[k] for k in ("game", "day", "account", "version", "budget")}
        self.report.update(
            mode=self.mode,
            spent=0,
            daily=False,
            signin="unchecked",
            battle_pass="unchecked",
            pass_rewards="unchecked",
            pending=None,
            events=[],
            review=[],
            stop="running",
            selection=None,
        )
        self.plan = None
        self.batches = set()
        self.echo_attempted = False
        self.free_actions = set()
        self.challenge_progress = None

    def checkpoint(self):
        if self.save:
            self.save(self.report)
        if self.planning:
            self.planning.publish(self.report)

    def run(self, port: Port):
        report = self.report
        try:
            if self.planning:
                self.checkpoint()
            self._loop(port)
            if self.planning:
                self.planning.refresh(port, report)
            report["stop"] = "needs_review" if report["review"] else "finish"
        except Exception as exc:  # noqa: BLE001 - persist unresolved inputs on any adapter failure
            if isinstance(exc, NotSent):
                report["pending"] = None
            reason = (
                str(exc) if isinstance(exc, Review) else getattr(exc, "code", type(exc).__name__)
            )
            report["stop"] = reason
            menu_failure = getattr(port, "menu_failure", None)
            if (
                report["pending"]
                or getattr(exc, "code", None)
                or self.challenge_progress
                or isinstance(menu_failure, dict)
            ):
                report["failure"] = {
                    "action": report["pending"],
                    "reason": reason,
                    "detail": str(exc)[:180],
                    "next": "verify_before_retry" if report["pending"] else "reobserve",
                }
                if self.challenge_progress:
                    report["failure"].update(
                        node=report.get("node"), **self.challenge_progress.failure()
                    )
                if isinstance(menu_failure, dict):
                    report["failure"].update(menu_failure)
                    report["failure"]["node"] = menu_failure.get("node") or report.get("node")
            report["review"].append(reason)
        supervisor = vars(port).get("supervisor") if hasattr(port, "__dict__") else None
        if supervisor:
            if report.get("failure") and not any(
                i["status"] == "open" for i in supervisor.incidents
            ):
                from apps.incidents import begin

                failure = report["failure"]
                issue = begin(
                    supervisor.incidents,
                    failure.get("node") or report.get("node") or "daily",
                    None,
                    None,
                    "invariant" if report["pending"] else "unknown",
                    report["stop"],
                    reason=report["stop"],
                    pending=bool(report["pending"]),
                )
                if failure.get("session_id") and failure.get("frame_id") is not None:
                    issue["frame"] = {
                        k: failure.get(k) for k in ("session_id", "frame_id", "scene")
                    }
            supervisor.finish()
            if supervisor.advisor and report["stop"] not in {"finish", "CANCELLED", "STOPPED"}:
                supervisor.disposition = supervisor.disposition or "hold"
            supervisor.archive(report)
        if report["review"]:
            report["handoff"] = "terra" if supervisor and supervisor.reviews else "codex"
        else:
            report["handoff"] = None
        self.checkpoint()
        return report

    def _verify_context(self, t):
        r = self.report
        if (
            not isinstance(t, dict)
            or t.get("game") != r["game"]
            or any(t.get(k, r[k]) != r[k] for k in ("account", "day", "version"))
            or any(t.get(k) for k in ("pending", "bag_full", "network_error"))
        ):
            raise Review("unverified_context")

    def _challenge(self, port, event, flow):
        """Only the active evidence port can drive the task during a challenge."""
        r = self.report

        def publish(row):
            phase = row["phase"]
            if flow:
                if phase in {"matched", "cleared", "prompt", "settled"}:
                    r["node"] = flow.signal(phase)
            else:
                r["node"] = WUTHERING_NODE[phase]
            row["node"] = r["node"]
            event.setdefault("checkpoints", []).append(row)
            # The settled edge must be saved atomically with spent and pending.
            if phase != "settled":
                self.checkpoint()

        if not flow:
            r["node"] = "B6"
        return ChallengeProgress(port.folder, publish)

    def _loop(self, port):
        r = self.report
        game = r["game"]
        flow = None
        if game == "genshin":
            from apps.node_control import Workflow

            flow = Workflow(game)

        def advance(*events):
            if flow:
                for signal in events:
                    r["node"] = flow.signal(signal)

        stalls = 0
        prior = self.ctx.get("progress_guard")
        s = port.start()
        advance("ready")
        for _ in range(36):
            if s.get("game") != game or any(
                s.get(k, r[k]) != r[k] for k in ("day", "account", "version")
            ):
                raise Review("context_changed")
            for err in ("network_error", "bag_full", "pending"):
                if s.get(err):
                    raise Review(err)
            scene = s.get("scene")
            r["last"] = s
            if game == "wuthering" and scene == "daily" and type(s.get("activity")) is int:
                r["activity"] = s["activity"]
            balance = challenge = None
            if scene == "world" and r["signin"] == "unchecked":
                action = "open_signin"
            elif scene == "signin" and not r["daily"]:
                status = s.get("signin")
                if status == "claimable":
                    action = "claim_signin"
                elif status in ("claimed", "absent"):
                    r["signin"] = status
                    action = "return_world"
                else:
                    raise Review("inspect_signin")
            elif scene == "world" and not r["daily"]:
                action = "open_daily"
            elif scene == "daily" and not r["daily"]:
                if flow and flow.current == "world":
                    advance("checked")
                if r["signin"] == "unchecked":
                    # Already on the book page, e.g. a partial replay. Do not invent a login.
                    r["signin"] = "unverified"
                    r["review"].append("signin_unverified")
                action = planned_action(game, s, self.assume_points, farm=self.farm)
                if action == "finish":
                    advance("verified")
                    r["daily"] = True
                    action = "open_pass"
                elif action == "challenge":
                    advance("shortfall")
                    if not self.plan:
                        if self.planning:
                            self.external = self.planning.freeze()
                        self.plan = select(self.ctx, external=self.external, history=self.history)
                        if not self.plan:
                            raise Review("no_valid_plan")
                        r["selection"] = asdict(self.plan)
                    cost = self.plan.cost
                    if prior:
                        if progress(game, prior["view"], s):
                            stalls = 0
                            r["progress_guard"] = None
                        elif prior.get("verify_first"):
                            raise Review(
                                "verify_resin_progress"
                                if game == "genshin"
                                else "verify_waveplate_progress"
                            )
                        else:
                            stalls = prior["units"]
                        prior = None
                    if stalls >= 2:
                        raise Review("no_progress")
                    if cost + r["spent"] > r["budget"]:
                        raise Review("budget")
                    if game == "genshin" and cost > 120 - s["resin_progress"]:
                        raise Review("smaller_payment_needed")
                    if game == "genshin" and s.get("long_term_points") is None:
                        r["points_assumed"] = True
                    balance = port.balance()
                    if type(balance) is not int or balance < cost:
                        raise Review("inspect_balance")
                    multiplier = 1
                    if (
                        game == "wuthering"
                        and self.ctx.get("double_claim") is True
                        and self.plan.stage == GAMES[game].DEFAULT
                        and cost == 40
                    ):
                        multiplier = reward_multiplier(
                            s.get("waveplate_task_remaining"),
                            balance,
                            r["budget"] - r["spent"],
                            farm=self.farm,
                            stalled=stalls,
                        )
                    challenge = Challenge(self.plan.stage, cost, multiplier)
                    if challenge.payment > min(balance, r["budget"] - r["spent"]):
                        raise Review("budget")
                    advance("authorized")
                elif game == "wuthering" and action in ("scan_tasks", "free_clear"):
                    if action in self.free_actions:
                        raise Review("free_task_stalled")
                    self.free_actions.add(action)
                elif action == "obtain_echo":
                    if self.echo_attempted:
                        raise Review("echo_already_attempted")
                    self.echo_attempted = True
                elif action not in CLAIMS:
                    raise Review(action)
                elif flow:
                    advance("claimable")
            elif scene == "pass" and r["daily"]:
                if game == "wuthering" and s.get("pass_off_air") is True:
                    if (
                        s.get("label") != "radio_off_air"
                        or s.get("pass_max")
                        or s.get("claimable")
                        or any(s.get(key) != "unavailable" for key in PASS_FIELDS)
                    ):
                        raise Review("conflicting_radio_status")
                    r.update(
                        pass_off_air=True, battle_pass="unavailable", pass_rewards="unavailable"
                    )
                    return
                if game == "wuthering" and s.get("pass_max") is True:
                    r.update(battle_pass="skipped_max", pass_rewards="skipped_max")
                    return
                # Check task XP before the newly unlocked level rewards.
                action = None
                for key in PASS_FIELDS:
                    status = s.get(key)
                    if status == "claimable":
                        action = "claim_" + key
                        break
                    if status not in ("claimed", "unavailable", "incomplete"):
                        raise Review("inspect_" + key)
                    r[key] = status
                    if status == "incomplete":
                        if key not in r["review"]:
                            r["review"].append(key)
                        if key == "battle_pass" and s.get("free_task_ready") is True:
                            action = "complete_pass_task"
                            break
                if action is None:
                    advance("checked")
                    return
                if action == "complete_pass_task" and any(
                    e["action"] == action for e in r["events"]
                ):
                    raise Review("pass_task_did_not_finish")
            else:
                raise Review("unexpected_scene")
            event = {"action": action}
            if game == "wuthering":
                # B5 is the Tacet Field. The free inventory supplement belongs
                # to B1, even though it also awards an echo.
                node = (
                    "B1.events"
                    if "signin" in action
                    else "B1.pass"
                    if "pass" in action
                    else "B1.echo"
                    if action == "obtain_echo"
                    else "B5"
                    if challenge and self.plan.kind == "echo"
                    else "B6"
                    if challenge
                    else "B1.daily"
                )
                r["node"] = event["node"] = node
            r["events"].append(event)
            if action == "challenge":
                event.update(balance=balance, stage=challenge.stage, cost=challenge.payment)
                if game == "wuthering":
                    event.update(multiplier=challenge.multiplier, unit_cost=challenge.cost)
            # A failed or interrupted action remains pending across process restarts.
            if action == "challenge" and getattr(port, "reports_field_stages", False) is True:
                self.challenge_progress = self._challenge(port, event, flow)
            r["pending"] = action
            self.checkpoint()
            channel = self.challenge_progress
            options = {"progress": channel} if channel else {}
            result = port.perform(action, s, challenge or self.plan, balance, **options)
            if result.get("ack") != action:
                raise Review("unverified_action")
            read_back = (
                action == "challenge" and result.get("read_daily") is True and "view" not in result
            )
            if not read_back:
                t = result["view"]
                self._verify_context(t)
            if action == "challenge":
                batch = result.get("batch")
                end_balance = result.get("balance_after")
                paid_from = result.get("payment_balance", balance)
                regen = (
                    game == "wuthering"
                    and read_back
                    and type(result.get("passive_recovery")) is int
                    and result["passive_recovery"] == 1
                    and activity.recovered_during_payment(
                        paid_from,
                        end_balance,
                        challenge.payment,
                        s.get("waveplate_task_remaining"),
                        result.get("task_remaining_after"),
                    )
                )
                if (
                    not isinstance(batch, str)
                    or not batch
                    or batch in self.batches
                    or result.get("game") != game
                    or result.get("stage") != self.plan.stage
                    or result.get("clear") is not True
                    or result.get("settled") is not True
                    or result.get("rewards") is not True
                    or (not read_back and t.get("scene") != "daily")
                    or result.get("currency") != ("resin" if game == "genshin" else "waveplate")
                    or type(result.get("cost")) is not int
                    or result.get("cost") != challenge.payment
                    or type(result.get("multiplier", 1)) is not int
                    or result.get("multiplier", 1) != challenge.multiplier
                    or result.get("balance_before") != balance
                    or type(end_balance) is not int
                    or end_balance < 0
                    or type(paid_from) is not int
                    or (
                        paid_from != balance
                        and not (
                            game == "wuthering" and activity.payment_matches(balance, paid_from)
                        )
                    )
                    or (paid_from - end_balance != challenge.payment and not regen)
                ):
                    raise Review("unverified_settlement")
                if paid_from != balance:
                    event["payment_balance"] = paid_from
                if game == "wuthering" and "repeat_readings" in result:
                    # Log what a direct route could have done. The real route
                    # still verifies the guide and debits one battle at a time.
                    event["repeat_observation"] = {
                        "balance": result["repeat_readings"],
                        "candidate": activity.repeat_candidate(
                            paid_from=paid_from,
                            cost=challenge.payment,
                            remaining=s.get("waveplate_task_remaining"),
                            budget=r["budget"] - r["spent"],
                            readings=result["repeat_readings"],
                        ),
                        "executed": False,
                    }
                    if result.get("repeat_error"):
                        event["repeat_observation"]["error"] = result["repeat_error"]
                if regen:
                    event.update(
                        passive_recovery=1, task_remaining_after=result["task_remaining_after"]
                    )
                self.batches.add(batch)
                if channel:
                    channel.reconcile()
                else:
                    # Old atomic ports have no intermediate frame evidence.
                    # Preserve their replay contract without inventing checkpoints.
                    advance("matched", "cleared", "prompt", "settled")
                r["spent"] += challenge.payment
                event.update(batch=batch, balance_after=end_balance, combo=result.get("combo"))
                # A verified deduction and an unreadable task are different facts.
                # A restart cannot buy a second attempt before proof of progress.
                r["pending"] = None
                event["settled"] = True
                r["progress_guard"] = {"units": stalls, "view": s, "verify_first": True}
                self.checkpoint()
                if read_back:
                    for attempt in range(3):
                        t = port.start(**options)
                        self._verify_context(t)
                        if t.get("scene") != "daily":
                            raise Review("missing_daily_after_settlement")
                        if game == "genshin":
                            if progress(game, s, t) or intent(game, t, self.assume_points) in (
                                "finish",
                                "claim_bonus",
                                "claim_commissions",
                            ):
                                break
                        elif (
                            t.get("claimable")
                            or t.get("task_ready")
                            or t.get("complete")
                            or type(t.get("waveplate_task_remaining")) is int
                        ):
                            break
                        event["unreadable_pairs"] = attempt + 1
                if channel and game == "wuthering":
                    r["node"] = "B1"
                metric = "resin_progress" if game == "genshin" else "activity"
                if type(t.get(metric)) is int and t[metric] < s[metric]:
                    raise Review("progress_regressed")
                if game == "wuthering":
                    old_gap, new_gap = (v.get("waveplate_task_remaining") for v in (s, t))
                    if type(old_gap) is int and type(new_gap) is int and new_gap > old_gap:
                        raise Review("progress_regressed")
                changed = progress(game, s, t)
                if game == "wuthering":
                    missing = type(t.get("waveplate_task_remaining")) is not int
                    if not changed and missing and type(s.get("waveplate_task_remaining")) is int:
                        # Keep free actions available, but do not spend again on unknown data.
                        prior = r["progress_guard"]
                        event["progress"] = "unverified"
                    else:
                        # One comparable observation per battle. The optional blind
                        # sweep still has its independent two-share exposure limit.
                        stalls = 0 if changed else stalls + (challenge.multiplier if missing else 1)
                        r["progress_guard"] = {"units": stalls, "view": t} if stalls else None
                        prior = r["progress_guard"]
                        event["progress"] = (
                            "advanced" if changed else "unverified" if missing else "unchanged"
                        )
                else:
                    if not changed and intent(game, t, self.assume_points) not in (
                        "finish",
                        "claim_bonus",
                        "claim_commissions",
                    ):
                        raise Review("verify_resin_progress")
                    if changed:
                        r["progress_guard"] = None
                    prior = r.get("progress_guard")
                    event["progress"] = "advanced" if changed else "verify_rewards"
                if self.plan.kind == "artifact":
                    # No automatic marks until the live detector has isolated this batch.
                    event["artifacts"] = "preserved_for_review"
                elif self.plan.kind == "echo":
                    event["echo"] = "game_managed"
                self.challenge_progress = None
            elif game == "wuthering" and action in ("scan_tasks", "free_clear"):
                if t.get("scene") != "daily" or t.get("activity") != s["activity"]:
                    raise Review("unverified_" + action)
                if action == "free_clear":
                    if result.get("clear") is not True or t.get("task_ready") is not True:
                        raise Review("unverified_free_clear")
                    event.update(cost=0, combo=result.get("combo"))
                elif t.get("label") not in ("kill_gap", "echo_gap"):
                    raise Review("unverified_task_list")
            elif action in CLAIMS:
                if game == "wuthering" and s.get("label") == "wu_tasks":
                    if action == "claim_activity":
                        delta = {"liberation": 10, "waveplate": 60, "supply": 20, "echo": 20}.get(
                            s.get("ready_task")
                        )
                        if (
                            s.get("ready_task") == "waveplate"
                            and s.get("bundled_task") == "dodge"
                            and t.get("activity")
                            in (s["activity"] + 70, min(100, s["activity"] + 70))
                        ):
                            delta = 70
                        if not delta or t.get("activity") not in (
                            s["activity"] + delta,
                            min(100, s["activity"] + delta),
                        ):
                            raise Review("unverified_task_points")
                    elif action == "claim_tiers" and (
                        t.get("activity") != s.get("activity")
                        or not s.get("due")
                        or t.get("claimed_tiers") not in s["due"]
                    ):
                        raise Review("unverified_tier_result")
                if game == "genshin" and self.mode == "production":
                    for retry in range(2):
                        if t.get("scene") != "daily" or advanced(action, s, t):
                            break
                        event["claim_rechecks"] = retry + 1
                        t = port.start()
                        self._verify_context(t)
                if t.get("scene") != "daily" or not advanced(action, s, t):
                    raise Review("unverified_" + action)
                advance("changed")
            elif action.startswith("claim_"):
                key = action[6:]
                if t.get(key) != "claimed" or t.get("scene") != scene:
                    raise Review("unverified_" + action)
            elif action == "complete_pass_task":
                if t.get("scene") != "pass" or t.get("battle_pass") != "claimable":
                    raise Review("unverified_pass_task")
                r["review"].remove("battle_pass")
            elif (
                action == "open_signin" and result.get("unavailable") and t.get("scene") == "world"
            ):
                r["signin"] = "unverified"
                if game == "wuthering" and result.get("visited") is True:
                    event["navigation_verified"] = True
                    r.setdefault("notes", []).append("signin_unverified")
                else:
                    r["review"].append("signin_unverified")
            elif t.get("scene") != {
                "open_signin": "signin",
                "return_world": "world",
                "open_daily": "daily",
                "open_pass": "pass",
            }.get(action):
                raise Review("unverified_" + action)
            event["verified"] = not result.get("unavailable", False)
            r["pending"] = None
            self.checkpoint()
            s = t
        raise Review("step_limit")
