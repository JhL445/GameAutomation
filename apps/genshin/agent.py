"""Experimental training route. Solo only. Only trial collects once. No refills."""

from apps.combo_data import ICE_I as ROTATION  # noqa: F401  (legacy imports)
from apps.combo_data import ICE_IV as FIRE  # noqa: F401  (legacy imports)
from visual_processing.games.genshin import Genshin

MODEL = Genshin
DAILY = (("WORLD", "field_guide"), ("BOOK", (145, 170)), ("DAILY", None))
TARGET = (("WORLD", "field_guide"), ("BOOK", (145, 220)), ("DOMAINS", (256, 121)), ("TARGET", None))
ICE = (
    ("ICE", (774, 167)),
    ("MAP", (847, 502)),
    ("DOOR", "field_walk"),
    ("INTERACT", "field_interact"),
    ("LEVELS", (120, 96)),
    ("SOLO", (862, 506)),
    ("TEAM", (852, 509)),
    ("LEY", (479, 348)),
    ("INSIDE", "field_walk"),
    ("INSIDE", "field_walk"),
    ("START", None),
)
EXIT = (("INSIDE", "escape"), ("EXIT", (578, 380)))


def daily_plan(status):
    """Proposal only. A full resin counter cannot certify a claimed bonus."""
    if status.get("game") != "genshin":
        return "review"
    if (
        status.get("complete") is True
        and status.get("commission_rewards") == 4
        and status.get("bonus_claimed") is True
    ):
        return "finish"
    progress = status.get("resin_progress")
    if type(progress) is not int or not 0 <= progress <= 120:
        return "inspect_commissions"
    if progress == 120 or status.get("commission_rewards") == 4:
        return "check_rewards"
    points = status.get("long_term_points")
    if type(points) not in (int, float) or not points >= (120 - progress) / 30:
        return "inspect_points"
    if not status.get("material_domain"):
        return "review_target"
    return {
        "domain": status["material_domain"],
        "remaining_resin": 120 - progress,
        "then": "check_rewards",
    }


# Higher difficulty uses the same party, switching back to slot one for sustained damage.
ICE_IV = (
    (("DAILY", (145, 220)), ("DOMAINS", (256, 121)), ("GUIDE_ACTIVE", (255, 175)))
    + ICE[:4]
    + (("LEVELS", (94, 265)), ("ICE_IV", (862, 506)))
    + ICE[6:]
)


def fight(p, owner, model, folder, combo, *, progress=None, supervisor=None):
    from apps.field import play
    from apps.field_route import traverse
    from ext_intf import LaunchError

    try:
        return play(
            p,
            owner,
            model,
            combo,
            folder,
            start=True,
            timeout=68,
            progress=progress,
            supervisor=supervisor,
        )
    except LaunchError as e:
        if e.code == "UNVERIFIED" and not (supervisor and supervisor.disposition):

            def pause(im, index):
                if index == 0 and model.fighting(im):
                    return "CHALLENGE", "escape"
                if index == 1 and model.match(im, "ABORT"):
                    return "PAUSED", None
                return None

            traverse(p, owner, model, [("PAUSE", None)] * 2, folder / "pause", decide=pause)
        raise


def steer(model, im, index):
    if not model.after_clear(im):
        return None
    if model.match(im, "TREE", 0.82):
        return "IN_RANGE", None
    return tree_direction(model.trunk(im), index)


def tree_direction(x, index):
    if x is None:
        return "SCAN", "field_right"
    if abs(x - 480) < 100:
        return "TRUNK", "field_walk"
    direction = "left" if x < 480 else "right"
    return "TRUNK", ("field_fine_" if abs(x - 480) < 270 else "field_") + direction


def collect(
    p, owner, model, folder, *, expected_balance=None, guard=None, progress=None, supervisor=None
):
    from apps.field_route import traverse
    from apps.field_tracking import SeekReader
    from ext_intf import LaunchError
    from visual_processing.games.resource import Counter

    counter = Counter()

    def purchase(im, i):
        if i == 0 and model.match(im, "TREE", 0.82) and model.after_clear(im):
            return "TREE", "field_interact"
        if i == 1:
            n = model.resin(im, counter)
            if n is not None:
                if expected_balance is not None and n != expected_balance:
                    raise LaunchError("BALANCE_CHANGED", "支付前余额与计划不符，未确认支付")
                if guard is not None:
                    guard()
                return "RESIN", (633, 248), n
        if i == 2 and model.match(im, "LOOT", 0.91):
            return "LOOT", None
        return None

    options = {"progress": progress} if progress else {}
    if supervisor:
        options["supervisor"] = supervisor
    traverse(
        p,
        owner,
        model,
        [("SEEK", None)] * 28,
        folder / "seek",
        decide=SeekReader("genshin", tree_direction),
        **options,
    )
    traverse(p, owner, model, [("CLAIM", None)] * 3, folder / "claim", decide=purchase, **options)


def trial(
    p, owner, model, folder, *, expected_balance=None, guard=None, progress=None, supervisor=None
):
    from apps.field_route import traverse
    from ext_intf import LaunchError

    folder.mkdir(exist_ok=False, parents=True)
    options = {"progress": progress} if progress else {}
    if supervisor:
        options["supervisor"] = supervisor
    combo = traverse(p, owner, model, ICE_IV, folder / "entry", combat=True, **options)
    result = fight(p, owner, model, folder / "combat", combo, **options)
    if not result["verified"]:
        raise LaunchError("UNVERIFIED", "未确认战斗结束")
    collect(p, owner, model, folder, expected_balance=expected_balance, guard=guard, **options)
    f = traverse(
        p, owner, model, (("LOOT", (375, 497)),) + DAILY, folder / "after", settling=True, **options
    )
    return {"cost": 40, "rewards": True, "daily": model.daily(f.pixels), "combo": combo.id}


def training(p, owner, plan, folder):
    """Read the assigned character and the suggested talent. Stop before upgrade."""
    from apps.field_route import traverse

    f = traverse(
        p,
        owner,
        plan,
        (("WORLD", "escape"), ("PAIMON", (333, 275)), ("TARGET", None)),
        folder / "training",
    )
    target = plan.target(f.pixels)

    def details(im, i):
        if i == 0 and plan.target(im) == target and target:
            return "MITYA", (869, 118)
        if i == 1 and plan.match(im, "TALENT", 0.94):
            return "TALENT", (897, 205)
        if i == 2 and plan.talent(im):
            return "LEVEL", None
        return None

    last = traverse(p, owner, plan, [("DETAILS", None)] * 3, folder / "talent", decide=details)
    return {**target, **plan.talent(last.pixels)}
