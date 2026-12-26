"""One authorized daily challenge, including verified WuWa settlement continuations.

The caller holds launch_lock, validates the daily intent and persists its pending
action across restarts. Never retry a failed call automatically. A payment could
already have happened even if the return trip or the final observation failed.
"""

from pathlib import Path
from uuid import uuid4

from apps import field_match
from apps.field_policy import GAMES
from apps.field_route import traverse
from apps.genshin import agent as genshin
from apps.wuthering import agent as wuthering
from apps.wuthering.controller import payment_matches, recovered_during_payment
from ext_intf import LaunchError
from visual_processing.games.field import patch
from visual_processing.games.resource import Counter

# Legacy 40-unit routes. The tacet field has its own entrance and settlement.
ROUTES = {
    "genshin": (genshin, "ICE_IV", "resin", 200),
    "wuthering": (wuthering, "DOMAIN", "waveplate", 240),
}


def _route(p, model):
    if p.game not in ROUTES or model.game != p.game or model.version != GAMES[p.game].VERSION:
        raise LaunchError("NO_PLAN", "游戏或适配版本不匹配")
    return ROUTES[p.game]


def tab_balance(model, image, counter):
    """Read the current currency, not weekly progress, reserves or a task total."""
    if model.game == "genshin" and model.match(image, "DOMAINS"):
        import cv2

        # White text on beige. The blue channel separates digits from the paper.
        blue = patch(image, (682, 102, 739, 119))[:, :, 0]
        enhanced = cv2.multiply(cv2.subtract(blue, 184), 5)
        region = cv2.cvtColor(enhanced, cv2.COLOR_GRAY2BGR)
        return counter.read(region, (0, 0, 57, 17), r"([0-9]{1,3})/200")
    if model.game == "wuthering" and (
        model.match(image, "LILY", 0.91)
        or (model.match(image, "RESERVE", 0.93) and model.match(image, "GUIDE", 0.90))
    ):
        value = counter.read(image, (652, 19, 727, 45), r"([0-9]{1,3})/240")
        if value is None:
            # Some clients omit /240 even below the cap. Require the two icon
            # anchors and blank prefix so an isolated denominator cannot qualify.
            import cv2

            candidate = counter.read(image, (652, 19, 727, 45), r"([0-9]{1,3})")
            left = cv2.cvtColor(patch(image, (652, 23, 680, 42)), cv2.COLOR_BGR2GRAY)
            if (
                type(candidate) is int
                and 0 <= candidate <= 240
                and not (left > 200).any()
                and model.match(image, "RESERVE", 0.93)
            ):
                value = candidate
        return value if type(value) is int and 0 <= value <= 240 else None
    return None


def read_balance(
    p,
    owner,
    model,
    folder,
    *,
    supervisor=None,
    settling=False,
    progress=None,
    from_guide=False,
    on_training=None,
    inspect_tacet=False,
):
    """Open only the reviewed tab, require stable OCR and return to the daily page."""
    agent, _, _, maximum = _route(p, model)
    counter = Counter()
    balance = None
    training = None
    inspect_tacet = (
        inspect_tacet and p.game == "wuthering" and on_training is not None and not from_guide
    )

    def check(im, index):
        nonlocal balance, training
        if from_guide:
            index += 1
        if index == 1:
            n = tab_balance(model, im, counter)
            if type(n) is int and 0 <= n <= maximum:
                balance = n
                # traverse requires the entire prediction (including n) twice.
                if on_training is not None and p.game == "wuthering":
                    training = model.target(im)
                    if inspect_tacet:
                        from visual_processing.games import wuthering_tacet as vp

                        if not vp.category(model, im):
                            return None
                        return "BALANCE", (185, 387), n, training
                    return "BALANCE", agent.DAILY[1][1], n, training
                return "BALANCE", agent.DAILY[1][1], n
        elif index == 2 and inspect_tacet:
            from visual_processing.games import wuthering_tacet as vp
            from apps.wuthering.strategy import guide_summary

            if not model.match(im, "GUIDE", 0.82) or not model.match(im, "RESERVE", 0.93):
                return None
            goal = model.target(im)
            if (goal or {}).get("name") != (training or {}).get("name"):
                return None
            rows = guide_summary(vp.catalog(im))
            if not rows or tab_balance(model, im, counter) != balance:
                return None
            if training:
                training = dict(training, guide_rows=rows)
            return "TACET", agent.DAILY[1][1], balance, rows
        elif model.match(im, "PAGE"):
            return "DAILY", agent.TARGET[1][1] if index == 0 else None, model.daily(im)
        return None

    route = [("DAILY", None), ("BALANCE", None), ("DAILY", None)]
    if inspect_tacet:
        route.insert(2, ("TACET", None))
    if from_guide:
        if p.game != "wuthering" or not supervisor:
            raise LaunchError("UNVERIFIED", "缺少行迹导航凭据")
        route = route[1:]
    kwargs = {"supervisor": supervisor, "settling": settling} if supervisor else {}
    if progress:
        kwargs["progress"] = progress
    traverse(p, owner, model, route, Path(folder), decide=check, **kwargs)
    if balance is None:
        raise LaunchError("UNVERIFIED", "未核实普通体力余额")
    if on_training is not None and p.game == "wuthering":
        on_training(training)
    return balance


def run_one(
    p,
    owner,
    model,
    folder,
    *,
    stage,
    balance,
    cost=40,
    multiplier=1,
    guard=None,
    supervisor=None,
    progress=None,
    task_remaining=None,
    read_task=None,
    repeat_budget=None,
    rejoin=None,
    previous_multiplier=None,
    tacet_rows=(),
):
    """One attempt per directory. Return only independently verified settlements."""
    agent, level, currency, maximum = _route(p, model)
    expected_stage, difficulty, opener = field_match.STAGES[p.game, level]
    from apps.wuthering import strategy as wu

    tacet = p.game == "wuthering" and wu.tacet_name(stage)
    run_trial = agent.trial
    unit = 40
    if tacet:
        from apps.combo_library import HUMAN
        from apps.wuthering.tacet_daily import trial as run_trial

        battle = HUMAN["tacet"]
        expected_stage, difficulty, opener = stage, battle.difficulty, battle.opener
        unit = wu.stage_unit(stage)
        if (
            not progress
            or wu.live_routes().get(wu.FARM) != unit
            or (
                (stage != wu.FARM or tacet_rows)
                and wu.resolve_tacet(stage, tacet_rows)[1] != "direct"
            )
        ):
            raise LaunchError("NO_PLAN", "缺少无音区战斗、识别或结算依据")
    if stage != expected_stage or type(cost) is not int or cost != unit:
        raise LaunchError("NO_PLAN", "关卡或单场费用未校准")
    if type(multiplier) is not int or multiplier not in ((1, 2) if p.game == "wuthering" else (1,)):
        raise LaunchError("NO_PLAN", "此关卡不支持该领取倍率")
    payment = cost * multiplier
    if type(balance) is not int or not payment <= balance <= maximum:
        raise LaunchError("UNVERIFIED", "普通体力余额不足或未知")

    folder = Path(folder)
    try:
        folder.mkdir(parents=True, exist_ok=False)
    except FileExistsError as exc:
        raise LaunchError("PENDING", "该场已开始，先核实上次操作") from exc

    # This independently rules out an already completed day. Only the caller's
    # task-level observations can authorize an unfinished one.
    options = {"supervisor": supervisor} if supervisor else {}
    if progress:
        options["progress"] = progress
    if repeat_budget is not None:
        if (
            p.game != "wuthering"
            or not progress
            or type(repeat_budget) is not int
            or not payment <= repeat_budget <= 240
        ):
            raise LaunchError("NO_PLAN", "连续挑战预算或来源无效")
    if rejoin is not None or previous_multiplier is not None:
        if (
            repeat_budget is None
            or rejoin is None
            or previous_multiplier not in (1, 2)
            or type(task_remaining) is not int
            or not 0 < task_remaining <= 180
        ):
            raise LaunchError("NO_PLAN", "缺少上次结算依据")
        options.update(rejoin=rejoin, previous_multiplier=previous_multiplier)
    else:
        frame = traverse(p, owner, model, (("DAILY", None),), folder / "check", **options)
        if model.daily(frame.pixels).get("complete") is True:
            raise LaunchError("DAILY_COMPLETE", "已确认当日完成，无需开本")
    if p.game == "wuthering" and rejoin is None and not tacet:
        traverse(
            p,
            owner,
            model,
            (("DAILY", agent.TARGET[1][1]), ("TARGET", None)),
            folder / "target",
            **options,
        )

    # trial checks the actual level, roster and opener before combat, and
    # the payment UI, price and ordinary balance immediately before clicking.
    if guard is not None:
        guard()
    if repeat_budget is not None:
        options.update(repeat_budget=repeat_budget, remaining=task_remaining)
    if tacet:
        options["stage"] = stage
    result = run_trial(
        p,
        owner,
        model,
        folder / "one",
        expected_balance=balance,
        guard=guard,
        **options,
        **({"multiplier": multiplier} if multiplier == 2 else {}),
    )
    if (
        result.get("rewards") is not True
        or result.get("cost") != payment
        or result.get("multiplier", 1) != multiplier
    ):
        raise LaunchError("UNVERIFIED", "未核实本场领奖，禁止自动重试")
    if result.get("at_settlement"):
        after = result["repeat_readings"][0]
    else:
        after = read_balance(
            p,
            owner,
            model,
            folder / "after_balance",
            supervisor=supervisor,
            progress=progress,
            settling=bool(supervisor or progress),
        )
    paid_from = result.get("payment_balance", balance)
    if tacet and (
        type(after) is not int
        or type(result.get("settlement_balance")) is not int
        or after - result["settlement_balance"] not in (0, 1)
    ):
        raise LaunchError("UNVERIFIED_SETTLEMENT", "无音区结算与复核余额不一致，禁止自动重试")
    if paid_from != balance and not (p.game == "wuthering" and payment_matches(balance, paid_from)):
        raise LaunchError("UNVERIFIED_SETTLEMENT", "支付前余额来源不明")
    regen = False
    if (
        p.game == "wuthering"
        and read_task
        and type(after) is int
        and type(paid_from) is int
        and paid_from - after == payment - 1
    ):
        current = read_task()
        observed = current.get("waveplate_task_remaining")
        regen = current.get("scene") == "daily" and recovered_during_payment(
            paid_from, after, payment, task_remaining, observed
        )
        if regen:
            result.update(passive_recovery=1, task_remaining_after=observed)
    if (
        type(after) is not int
        or not 0 <= after <= maximum
        or type(paid_from) is not int
        or (paid_from - after != payment and not regen)
    ):
        raise LaunchError("UNVERIFIED_SETTLEMENT", "领奖后余额变化与费用不符，禁止自动重试")
    return {
        **result,
        "game": p.game,
        "stage": stage,
        "difficulty": difficulty,
        "opener": 1
        if result.get("combo") in ("wuthering.ash.vi.main", "wuthering.ash.vi.main.400")
        else opener,
        "currency": currency,
        "clear": True,
        "settled": True,
        "batch": uuid4().hex,
        "balance_before": balance,
        "balance_after": after,
    }
