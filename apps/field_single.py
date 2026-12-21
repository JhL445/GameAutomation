"""One live, pre-authorized daily challenge, starting and ending on the daily page.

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

# Only these two routes have a reviewed solo entrance, rotation and 40-unit payment.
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
    if model.game == "wuthering" and model.match(image, "LILY", 0.91):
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


def read_balance(p, owner, model, folder, *, supervisor=None, settling=False, progress=None):
    """Open only the reviewed tab, require stable OCR and return to the daily page."""
    agent, _, _, maximum = _route(p, model)
    counter = Counter()
    balance = None

    def check(im, index):
        nonlocal balance
        if index == 1:
            n = tab_balance(model, im, counter)
            if type(n) is int and 0 <= n <= maximum:
                balance = n
                # traverse requires the entire prediction (including n) twice.
                return "BALANCE", agent.DAILY[1][1], n
        elif model.match(im, "PAGE"):
            return "DAILY", agent.TARGET[1][1] if index == 0 else None, model.daily(im)
        return None

    route = [("DAILY", None), ("BALANCE", None), ("DAILY", None)]
    kwargs = {"supervisor": supervisor, "settling": settling} if supervisor else {}
    if progress:
        kwargs["progress"] = progress
    traverse(p, owner, model, route, Path(folder), decide=check, **kwargs)
    if balance is None:
        raise LaunchError("UNVERIFIED", "未核实普通体力余额")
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
):
    """One attempt per directory. Return only independently verified settlements."""
    agent, level, currency, maximum = _route(p, model)
    expected_stage, difficulty, opener = field_match.STAGES[p.game, level]
    if stage != expected_stage or type(cost) is not int or cost != 40:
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
    frame = traverse(p, owner, model, (("DAILY", None),), folder / "check", **options)
    if model.daily(frame.pixels).get("complete") is True:
        raise LaunchError("DAILY_COMPLETE", "已确认当日完成，无需开本")
    if p.game == "wuthering":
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
    result = agent.trial(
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
    after = read_balance(
        p,
        owner,
        model,
        folder / "after_balance",
        **(dict(**options, settling=True) if options else {}),
    )
    paid_from = result.get("payment_balance", balance)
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
