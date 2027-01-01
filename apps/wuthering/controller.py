"""Daily decisions for the Chinese client. Spending and claiming are separate transitions."""

from apps.tracking import rim_turn

from . import strategy


def planned_rounds(*, remaining, balance, budget, unit, double):
    """Forecast reward shares per clear. A forecast never authorizes a debit."""
    if (
        any(type(v) is not int for v in (remaining, balance, budget, unit))
        or unit not in (40, 60)
        or not 0 <= remaining <= 180
        or not 0 <= balance <= 240
        or not 0 <= budget <= 240
    ):
        return None
    shares = min((remaining + unit - 1) // unit, min(balance, budget) // unit)
    if double is not True:
        return [1] * shares
    return [2] * (shares // 2) + [1] * (shares % 2)


def repeat_candidate(*, paid_from, cost, remaining, budget, readings, unit=40):
    """Choose a route after a confirmed debit. The next payment needs new evidence."""
    if (
        not isinstance(readings, (list, tuple))
        or len(readings) != 2
        or any(type(n) is not int for n in (paid_from, cost, remaining, budget, *readings))
        or type(unit) is not int
        or unit not in (40, 60)
        or cost not in (unit, 2 * unit)
        or not cost <= paid_from <= 240
        or not cost <= budget <= 240
        or not 0 < remaining <= 180
        or not readings[0] == readings[1] == paid_from - cost
    ):
        return "verify"
    gap = remaining - cost
    if gap <= 0 or min(readings[0], budget - cost) < unit:
        return "return_daily"
    return "rechallenge"


def challenge_return(screens, *, pending, practice=False, retry_requested=False, debit=None):
    """Select the appropriate *free* transition. Never confirm a payment here."""
    if pending or len(screens) != 2 or not screens[0] or screens[0] != screens[1]:
        return None
    scene, value = screens[0]
    if practice is True:
        if scene == "LEAVE_PROMPT":
            return "repeat_left"
        if scene == "RESULT":
            return "repeat_right"
        if scene == "LOW_PLATES" and retry_requested is True:
            return "confirm_practice"
        return None
    if scene == "RESULT" and debit:
        return repeat_candidate(**debit, readings=[value, value])


def payment_matches(planned, observed):
    """One tick of passive recovery may occur during a verified fight."""
    return (
        type(planned) is int
        and type(observed) is int
        and 0 <= planned <= observed <= 240
        and observed - planned <= 1
    )


def recovered_during_payment(paid, after, cost, remaining, observed):
    """Corroborate a single regen tick with the independent 180-point task.

    A capped counter cannot prove a larger spend than the remaining task.
    In that case keep the original strict balance check.
    """
    return (
        all(type(n) is int for n in (paid, after, cost, remaining, observed))
        and cost in (40, 60, 80, 120)
        and cost <= paid <= 240
        and 0 <= after <= 240
        and paid - after == cost - 1
        and cost <= remaining <= 180
        and observed == remaining - cost
    )


def supplement(facts, available):
    """Prefer reviewed free routes that cover the actual daily gap.

    Availability means a matched task, inventory (where applicable), and a
    reviewed route with a postcondition. An unsupported route is never clicked.
    """
    score = facts.get("activity")
    if (
        type(score) is not int
        or not 0 <= score < 100
        or facts.get("game") != "wuthering"
        or facts.get("scene") != "daily"
        or facts.get("task_ready") is not False
        or facts.get("claimable") is not False
        or facts.get("waveplate_task_remaining") != 0
        or any(facts.get(k) for k in ("pending", "complete", "network_error", "bag_full"))
    ):
        return None
    for action in ("echo_box", "supply", "nightmare", "cluster"):
        if (
            action in available
            and facts.get(action + "_ready") is True
            and type(facts.get(action + "_points")) is int
            and facts[action + "_points"] >= 100 - score
        ):
            return action
    if "free_clear" in available and free_clear(facts, facts.get("defeated"), attempted=False):
        return "free_clear"
    return None


def decide(facts, *, assume_points=False):
    step = strategy.next_step(facts)
    if (
        facts.get("label") == "echo_gap"
        and facts.get("activity") == 90
        and facts.get("claimed_tiers") == 4
        and facts.get("task_ready") is False
        and facts.get("claimable") is False
        and facts.get("echo_obtained") is False
    ):
        return "obtain_echo"
    if (
        facts.get("label") == "tier80_done"
        and facts.get("activity") == 90
        and facts.get("claimed_tiers") == 4
        and facts.get("task_ready") is False
        and facts.get("claimable") is False
    ):
        return "scan_tasks"
    if facts.get("label") == "kill_gap":
        action = supplement(facts, {"free_clear"})
        if action:
            return action
    if step in ("challenge", "inspect_other_tasks") and facts.get("task_ready") is not False:
        return "inspect_activity"
    if step == "inspect_other_tasks" and facts.get("echo_obtained") is False:
        return "obtain_echo"
    return step


def farm_fallback(facts, *, assume_points=False):
    value = facts.get("activity")
    return (
        facts.get("claimed_tiers") is None
        and type(value) is int
        and 0 <= value < 100
        and facts.get("waveplate_task_remaining") is None
    )


def extend_combat(combo, state, rounds):
    """Only the reviewed last slot may continue a still-active fight."""
    if (
        combo.id == "wuthering.ash.vi.v1"
        and state == ("FIGHT", 1)
        and 0 <= rounds < 3
        and 0 < len(combo.finisher) <= 8
        and all(move[:2] == state for move in combo.finisher)
    ):
        return combo.finisher
    return ()


def last_enemy_tail(combo, model, first, second):
    """One fresh, bounded final rotation, never permission to restart a fight."""
    tail = extend_combat(combo, ("FIGHT", 1), 0)
    if (
        not tail
        or first.session_id != second.session_id
        or second.frame_id <= first.frame_id
        or not 0 < second.captured_ns - first.captured_ns < 500_000_000
    ):
        return ()
    for frame in (first, second):
        im = frame.pixels
        if (
            model.read(im) != ("FIGHT", 1)
            or model.party(im, hud=True) != combo.battle.slots
            or model.remaining_enemy(im) != 1
        ):
            return ()
    return tail


def chest_direction(marker):
    # On the lower rim the arrow points behind the camera. Rotate toward
    # its side until it enters the front arc before resuming movement.
    x, y = marker
    if y >= 365:
        return rim_turn(marker, None, None, lower=365)
    return "field_left" if x < 300 else "field_right" if x > 660 else "field_walk"


class ChestTracker:
    """Count sent moves, not frames. A failed approach needs tighter alignment."""

    def __init__(self):
        self.index = self.last = self.action = None
        self.stalled = 0
        self.align = False
        self.before = None

    def move(self, marker, index):
        same_step = self.index == index
        if not same_step:
            # traverse increments the index only after an input receipt. Reuse
            # this snapshot if frame one still shows the pre-movement bearing.
            self.before = self.last, self.action, self.stalled, self.align
            self.index = index
        last, action, stalls, align = self.before
        walked = action == "field_walk"
        stationary = walked and max(abs(a - b) for a, b in zip(marker, last)) <= 3
        self.stalled = stalls + 1 if stationary else 0
        dx = marker[0] - 480
        # A short walk can move an off-axis chest back out of the front arc.
        # Centre it on the next approach instead of tracing the same arc again.
        candidate = chest_direction(marker)
        self.align = (
            candidate != "field_walk" and abs(dx) - abs(last[0] - 480) >= 48 if walked else align
        )
        if self.stalled >= 2 or (self.align and abs(dx) > 100):
            candidate = "field_left" if dx < 0 else "field_right"
        # A lower-edge icon may cross the middle several times while still
        # behind us. Retain the submitted turn, not the previous VP pass.
        candidate = rim_turn(marker, last, action, lower=365) or candidate
        changed = same_step and candidate != self.action
        self.last, self.action = marker, candidate
        return None if changed else candidate


def free_clear(facts, defeated, *, attempted):
    """Four enemies in the reviewed domain. No reward interaction in this route."""
    return (
        not attempted
        and facts.get("game") == "wuthering"
        and facts.get("scene") == "daily"
        and facts.get("claimed_tiers") == 4
        and facts.get("activity") == 90
        and facts.get("task_ready") is False
        and facts.get("claimable") is False
        and facts.get("waveplate_task_remaining") == 0
        and not facts.get("complete")
        and not any(facts.get(k) for k in ("pending", "network_error", "bag_full"))
        and type(defeated) is int
        and 11 <= defeated < 15
    )


def wait_seconds(scene):
    # Loading can outlast the normal menu deadline. No input while waiting.
    return 75 if scene in ("WORLD", "READY", "TACET_FIGHT") else 24
