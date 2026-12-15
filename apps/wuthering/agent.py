"""Solo field rotation for the reviewed 3.8 party. Only trial collects once, without automatic retry."""

from apps.combo_data import ASH_VI as ROTATION  # noqa: F401  (legacy import)
from visual_processing.games.wuthering import Wuthering

MODEL = Wuthering
DAILY = (("WORLD", "field_guide"), ("GUIDE", (36, 96)), ("DAILY", None))
TARGET = (("WORLD", "field_guide"), ("GUIDE", (37, 164)), ("TARGET", None))
DOMAIN = (
    ("SUPPORTED_TARGET", (856, 140)),
    ("DOMAIN", (856, 491)),
    ("TEAM", (826, 496)),
    ("READY", "field_3"),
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
    cost = 80 if remaining > 40 and available >= 80 else 40
    return {"domain": "余烬终课", "cost": cost, "then": "inspect_activity"}


def steer(model, im, index):
    if model.match(im, "REWARD", 0.83) and model.read(im)[0] == "CLEAR":
        return "IN_RANGE", None
    marker = model.chest(im)
    if marker is None:
        return None
    x, _ = marker
    action = "field_left" if x < 300 else "field_right" if x > 660 else "field_walk"
    return "CHEST", action


def collect(p, owner, model, folder):
    from apps.field_route import traverse
    from visual_processing.games.resource import Counter

    ocr = Counter()
    traverse(
        p,
        owner,
        model,
        [("CHEST", None)] * 15,
        folder / "seek",
        decide=lambda im, i: steer(model, im, i),
    )

    def purchase(im, i):
        if i == 0:
            if model.match(im, "REWARD", 0.83) and model.read(im)[0] == "CLEAR":
                return "REWARD", "field_interact"
        elif i == 1:
            balance = model.payment(im, ocr)
            if balance is not None:
                return "SINGLE", (334, 339), balance
        elif i == 2 and model.match(im, "SETTLED", 0.90):
            return "SETTLED", None
        return None

    traverse(p, owner, model, [("CLAIM", None)] * 3, folder / "claim", decide=purchase)


def trial(p, owner, model, folder):
    """Start on Lily's materials, run one 40-waveplate challenge, then return to daily."""
    from apps.field import play
    from apps.field_route import traverse
    from ext_intf import LaunchError
    from visual_processing.games.resource import Counter

    counter = Counter()

    def budget(im, i):
        if model.match(im, "SUPPORTED_TARGET"):
            n = counter.read(im, (652, 19, 727, 45), r"([0-9]{1,3})/240")
            if n is not None and 40 <= n <= 240:
                return "BUDGET", None, n
        return None

    folder.mkdir(exist_ok=False, parents=True)
    traverse(p, owner, model, [("BUDGET", None)], folder / "pre", decide=budget)
    combo = traverse(p, owner, model, DOMAIN, folder / "entry", combat=True)
    result = play(
        p, owner, model, combo, folder / "combat", start=True, timeout=75, correction=correction
    )
    if not result["verified"]:
        raise LaunchError("UNVERIFIED", "未确认战斗结束")
    collect(p, owner, model, folder)
    f = traverse(p, owner, model, (("SETTLED", (350, 460)),) + DAILY, folder / "after")
    return {"cost": 40, "rewards": True, "daily": model.daily(f.pixels), "combo": combo.id}
