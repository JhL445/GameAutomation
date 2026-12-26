"""A single paid clearance per trial. A verified settlement can open the next trial."""

from apps.combo_data import ASH_VI as ROTATION  # noqa: F401  (legacy import)
from apps.wuthering.strategy import reward_multiplier
from apps.wuthering.controller import ChestTracker, chest_direction, extend_combat, payment_matches
from visual_processing.games.wuthering import REWARD_PROMPT, Wuthering

MODEL = Wuthering
DAILY = (("WORLD", "field_guide"), ("GUIDE", (36, 96)), ("DAILY", None))
TARGET = (("WORLD", "field_guide"), ("GUIDE", (37, 164)), ("TARGET", None))
DOMAIN = (
    ("SUPPORTED_TARGET", (856, 140)),
    ("DOMAIN", (856, 491)),
    ("TEAM", (826, 496)),
    ("READY", "field_1"),
    ("READY", "field_walk"),
    ("START", None),
)


def correction(game, last, state, elapsed):
    if game != "wuthering" or not last or last.get("correction"):
        return None
    op = last["operation"]
    if op == "field_echo" and last["slot"] == 3 and state == ("ECHO", None) and elapsed >= 1.6:
        return "field_echo"
    if (
        op in {"field_1", "field_2", "field_3"}
        and elapsed >= 2.0
        and state == ("FIGHT", last["slot"])
        and op != f"field_{last['slot']}"
    ):
        return op
    return None


def daily_plan(status):
    """Use live milestones when known. Recheck all five tiers after each claim."""
    if status.get("game") != "wuthering":
        return "review"
    if status.get("complete") is True and status.get("claimed_tiers") == 5:
        return "finish"
    active = status.get("activity")
    if type(active) is not int or active < 0:
        return "inspect_activity"
    if active >= 100:
        return "check_rewards"
    remaining = status.get("waveplate_task_remaining")
    available = status.get("waveplates")
    if type(remaining) is not int or remaining <= 0:
        return "inspect_other_tasks"
    if type(available) is not int or available < 40:
        return "inspect_balance"
    target = status.get("target") or {}
    if target.get("source") == "training_target":
        from apps.field_policy import recommendation

        candidate = recommendation("wuthering", target)
        if not candidate:
            return "review_target"
        cost = candidate["expected_cost"]
        if available < cost:
            return "inspect_balance"
        cost *= reward_multiplier(remaining, available, status.get("budget", available), unit=cost)
        return {"domain": candidate["stage"], "cost": cost, "then": "inspect_activity"}
    gold = target.get("gold")
    if not (
        target.get("name") == "莉莉"
        and isinstance(gold, list)
        and len(gold) == 2
        and all(type(n) is int for n in gold)
        and 0 <= gold[0] < gold[1]
    ):
        return "review_target"
    cost = 40 * reward_multiplier(remaining, available, status.get("budget", available))
    return {"domain": "余烬终课", "cost": cost, "then": "inspect_activity"}


def steer(model, im, index, tracker=None):
    if model.match(im, "REWARD", REWARD_PROMPT) and model.read(im)[0] == "CLEAR":
        return "IN_RANGE", None
    marker = model.chest(im)
    if marker is None:
        return None
    return chest_move(marker, index, tracker)


def chest_move(marker, index, tracker):
    action = tracker.move(marker, index) if tracker else chest_direction(marker)
    return ("CHEST", action) if action else None


def collect(
    p,
    owner,
    model,
    folder,
    *,
    expected_balance=None,
    guard=None,
    multiplier=1,
    cleared=False,
    supervisor=None,
    progress=None,
):
    from apps.field_route import traverse
    from apps.field_tracking import SeekReader
    from ext_intf import LaunchError
    from visual_processing.games.resource import Counter

    if type(multiplier) is not int or multiplier not in (1, 2):
        raise LaunchError("NO_PLAN", "未核实领取倍率")
    if multiplier == 2 and (type(expected_balance) is not int or not 80 <= expected_balance <= 240):
        raise LaunchError("UNVERIFIED", "双倍领取须核实普通波片余额")
    ocr = Counter()
    tracker = ChestTracker()
    supervision = (
        {"guard": guard, "supervisor": supervisor, "multiplier": multiplier} if supervisor else {}
    )
    if progress:
        supervision.update(progress=progress, multiplier=multiplier)
    traverse(
        p,
        owner,
        model,
        [("CHEST", None)] * 15,
        folder / "seek",
        **supervision,
        decide=SeekReader("wuthering", lambda marker, i: chest_move(marker, i, tracker)),
    )

    payment_balance = None

    def purchase(im, i):
        nonlocal payment_balance
        if i == 0:
            if model.match(im, "REWARD", REWARD_PROMPT) and model.read(im)[0] == "CLEAR":
                return "REWARD", "field_interact"
        elif i == 1:
            balance = model.payment(im, ocr, multiplier=multiplier)
            if balance is not None:
                if (
                    expected_balance is not None
                    and balance != expected_balance
                    and not (cleared and payment_matches(expected_balance, balance))
                ):
                    raise LaunchError("BALANCE_CHANGED", "支付前余额与计划不符，未确认支付")
                payment_balance = balance
                if guard is not None:
                    guard()
                if multiplier == 2:
                    return "DOUBLE", (644, 341), balance
                return "SINGLE", (334, 339), balance
        elif i == 2 and model.settlement(im, multiplier):
            return "SETTLED", None
        return None

    traverse(
        p, owner, model, [("CLAIM", None)] * 3, folder / "claim", decide=purchase, **supervision
    )
    return payment_balance


def reenter(p, owner, model, combo, folder, balance, previous_multiplier, guard, options):
    """Only a new pair on the same success page can submit one free re-entry."""
    from apps.combo_library import select
    from apps.field_route import traverse
    from ext_intf import LaunchError
    from visual_processing.games.wuthering_daily import repeat_balance

    if (
        combo is not select(combo.battle)
        or combo.battle.version != model.version
        or combo.id not in ("wuthering.ash.vi.main", "wuthering.ash.vi.main.400")
    ):
        raise LaunchError("NO_PLAN", "无法核实原队伍与连招")

    def decide(im, i):
        if i == 0:
            left = repeat_balance(model, im, previous_multiplier)
            if left == balance:
                return "RECHALLENGE", (610, 460), left
        elif i in (1, 2) and model.match(im, "READY", 0.82):
            return "READY", f"field_{combo.battle.opener}" if i == 1 else "field_walk"
        elif i == 3:
            scene, slot = model.read(im)
            if (
                scene == "START"
                and slot in (1, 2, 3)
                and model.party(im, hud=True) == combo.battle.slots
            ):
                return "START", None, slot
        return None

    route = [(scene, None) for scene in ("RECHALLENGE", "READY", "READY", "START")]
    traverse(p, owner, model, route, folder, decide=decide, guard=guard, **options)
    return combo


def repeat_offer(p, owner, model, folder, paid, multiplier, remaining, budget, guard, options):
    """Observe the balance before deciding which of the two buttons to press."""
    from apps.field_route import traverse
    from apps.wuthering.controller import challenge_return
    from visual_processing.games.wuthering_daily import repeat_balance

    cost = 40 * multiplier
    if (
        type(remaining) is not int
        or remaining <= cost
        or type(budget) is not int
        or min(budget, paid) < cost + 40
        or not options.get("progress")
    ):
        return None
    readings = []

    def decide(im, i):
        if not model.settlement(im, multiplier):
            return None
        value = repeat_balance(model, im, multiplier)
        readings.append(value)
        return "SETTLED", None, value

    traverse(
        p,
        owner,
        model,
        [("SETTLED", None)],
        folder,
        decide=decide,
        guard=guard,
        settling=True,
        **options,
    )
    pair = readings[-2:]
    decision = challenge_return(
        [("RESULT", v) for v in pair],
        pending=False,
        debit=dict(paid_from=paid, cost=cost, remaining=remaining, budget=budget),
    )
    if decision == "rechallenge":
        options["progress"].pair("BALANCE")
        return pair
    return None


def trial(
    p,
    owner,
    model,
    folder,
    *,
    expected_balance=None,
    guard=None,
    multiplier=1,
    supervisor=None,
    progress=None,
    repeat_budget=None,
    remaining=None,
    rejoin=None,
    previous_multiplier=None,
):
    """Collect once, then stay on a verified result or return to the daily page."""
    from apps.field import play
    from apps.field_route import traverse
    from ext_intf import LaunchError
    from visual_processing.games.resource import Counter

    if type(multiplier) is not int or multiplier not in (1, 2):
        raise LaunchError("NO_PLAN", "无效的领奖倍率")
    cost = 40 * multiplier
    if multiplier == 2 and (
        type(expected_balance) is not int or not cost <= expected_balance <= 240
    ):
        raise LaunchError("UNVERIFIED", "双倍领取须核实普通波片余额")
    counter = Counter()

    restoring = False

    def budget(im, i):
        if model.match(im, "SUPPORTED_TARGET"):
            from apps.field_single import tab_balance

            n = tab_balance(model, im, counter)
            if n is not None and cost <= n <= 240:
                if (
                    expected_balance is not None
                    and n != expected_balance
                    and not (restoring and payment_matches(expected_balance, n))
                ):
                    raise LaunchError("BALANCE_CHANGED", "入场前波片变化，暂停复核")
                return "BUDGET", None, n
        return None

    folder.mkdir(exist_ok=False, parents=True)
    options = {"supervisor": supervisor} if supervisor else {}
    if progress:
        options["progress"] = progress
    if rejoin is None:
        traverse(p, owner, model, [("BUDGET", None)], folder / "pre", decide=budget, **options)
        combo = traverse(p, owner, model, DOMAIN, folder / "entry", combat=True, **options)
    else:
        combo = reenter(
            p,
            owner,
            model,
            rejoin,
            folder / "reenter",
            expected_balance,
            previous_multiplier,
            guard,
            options,
        )

    def fight(path):
        return play(
            p,
            owner,
            model,
            combo,
            path,
            start=True,
            timeout=75,
            correction=correction,
            extend=extend_combat,
            **options,
        )

    try:
        result = fight(folder / "combat")
    except LaunchError as exc:
        # Only the unpaid fight may detour. Restore once, then require a full new
        # budget, domain, team and opener verification before replaying this fight.
        if exc.code != "REVIVE_REQUIRED" or type(expected_balance) is not int:
            raise
        from apps.wuthering.revive import restore

        restoring = True
        path = folder / "revive"
        restore(p, owner, model, path, supervisor, guard, progress)
        traverse(p, owner, model, TARGET, path / "target", guard=guard, **options)
        traverse(
            p,
            owner,
            model,
            [("BUDGET", None)],
            path / "budget",
            decide=budget,
            guard=guard,
            **options,
        )
        recovered = traverse(
            p, owner, model, DOMAIN, path / "entry", combat=True, guard=guard, **options
        )
        if recovered.battle != combo.battle:
            raise LaunchError("NO_PLAN", "复苏后副本或队伍已变化")
        result = fight(path / "combat")
    if not result["verified"]:
        raise LaunchError("UNVERIFIED", "未确认战斗结束")
    paid_from = collect(
        p,
        owner,
        model,
        folder,
        expected_balance=expected_balance,
        guard=guard,
        multiplier=multiplier,
        cleared=True,
        **options,
    )
    if repeat_budget is not None and combo.id in (
        "wuthering.ash.vi.main",
        "wuthering.ash.vi.main.400",
    ):
        readings = repeat_offer(
            p,
            owner,
            model,
            folder / "balance",
            paid_from,
            multiplier,
            remaining,
            repeat_budget,
            guard,
            options,
        )
        if readings:
            return dict(
                payment_balance=paid_from,
                cost=cost,
                multiplier=multiplier,
                rewards=True,
                combo=combo.id,
                repeat_readings=readings,
                at_settlement=True,
                repeat_combo=combo,
            )
    f = traverse(
        p,
        owner,
        model,
        (("SETTLED", (350, 460)),) + DAILY,
        folder / "after",
        **(dict(**options, settling=True) if options else {}),
    )
    result = {
        "payment_balance": paid_from,
        "cost": cost,
        "multiplier": multiplier,
        "rewards": True,
        "daily": model.daily(f.pixels),
        "combo": combo.id,
    }
    if progress:
        # Run optional OCR after leaving the result page. Never delay the
        # actual click or hold an already paid trial open for diagnostics.
        try:
            result["repeat_readings"] = repeat_readings(folder / "after" / "00", model, multiplier)
        except Exception as exc:
            result["repeat_readings"] = None
            result["repeat_error"] = type(exc).__name__
    return result


def repeat_readings(path, model, multiplier):
    from visual_processing.demonstration import events, load_image
    from visual_processing.games.wuthering_daily import repeat_balance

    frames = [row for row in events(path) if row["event"] == "frame"][-2:]
    if len(frames) != 2:
        return None
    a, b = (row["frame"] for row in frames)
    if (
        a["game"] != "wuthering"
        or b["game"] != a["game"]
        or a["session_id"] != b["session_id"]
        or b["frame_id"] != a["frame_id"] + 1
        or not 0 < b["captured_ns"] - a["captured_ns"] < 1_000_000_000
    ):
        return None
    return [repeat_balance(model, load_image(path, row), multiplier) for row in frames]
