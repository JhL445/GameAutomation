"""Field policy v1. Pure functions. Decisions are not input commands."""

from dataclasses import asdict, dataclass
from datetime import date

from .genshin import strategy as gen
from .wuthering import strategy as wu

GAMES = {"genshin": gen, "wuthering": wu}
RULES = "field-v1"


@dataclass(frozen=True)
class Selection:
    game: str
    version: str
    account: str
    day: str
    target: str | None
    stage: str
    kind: str
    cost: int
    source: str
    rules: str = RULES


def recommendation(game, target):
    """A proposed domain still needs independent availability and price checks."""
    p = GAMES[game]
    if (
        not isinstance(target, dict)
        or target.get("source") != p.SOURCE
        or target.get("name") != p.TARGET
    ):
        return None
    stage = p.preferred(target)
    if not stage:
        return None
    kind, cost = p.STAGES[stage]
    return {
        "stage": stage,
        "kind": kind,
        "expected_cost": cost,
        "rules": RULES,
        "availability_verified": False,
    }


def select(ctx, *, external=None, history=()):
    """Freeze a validated strategy for this game day. Availability is supplied by the caller."""
    game = ctx.get("game")
    if game not in ("genshin", "wuthering"):
        return None
    policy = GAMES[game]
    try:
        today = date.fromisoformat(ctx["day"])
    except (KeyError, ValueError, TypeError):
        return None
    account = ctx.get("account")
    if not isinstance(account, str) or not account.strip() or ctx.get("version") != policy.VERSION:
        return None
    target = ctx.get("target")
    if not isinstance(target, dict):
        target = {}
    name = target.get("name") if target.get("source") == policy.SOURCE else None
    if (
        not isinstance(name, str)
        or not name.strip()
        or (
            game == "genshin" and (type(target.get("count")) is not int or target.get("count") != 1)
        )
    ):
        name = None
    available = ctx.get("available")
    if not isinstance(available, dict):
        return None

    def allowed(stage):
        return (
            isinstance(stage, str)
            and stage in policy.STAGES
            and type(available.get(stage)) is int
            and available[stage] == policy.STAGES[stage][1]
        )

    def freeze(stage, source):
        return Selection(
            game,
            policy.VERSION,
            account,
            today.isoformat(),
            name,
            stage,
            *policy.STAGES[stage],
            source,
        )

    def compatible(row):
        return (
            isinstance(row, dict)
            and name == policy.TARGET
            and allowed(row.get("stage"))
            and row.get("account") == account
            and row.get("target") == name
            and row.get("game") == game
            and row.get("rules") == RULES
            and row.get("version") == policy.VERSION
            and row.get("cost") == available[row["stage"]]
            and type(row["cost"]) is int
        )

    if external is not None:
        if compatible(external) and external.get("day") == today.isoformat():
            return freeze(external["stage"], "external")
        return None
    valid = []
    for i, row in enumerate(history):
        if (
            not compatible(row)
            or row.get("mode") != "production"
            or row.get("settled") is not True
            or row.get("pending") is not False
        ):
            continue
        try:
            recorded = date.fromisoformat(row["day"])
        except (KeyError, ValueError, TypeError):
            continue
        if 0 <= (today - recorded).days <= 7:
            valid.append((recorded, i, row["stage"]))
    if valid:
        return freeze(max(valid)[2], "history")
    preferred = policy.preferred(target) if name == policy.TARGET else None
    if allowed(preferred):
        return freeze(preferred, "local_target")
    if allowed(policy.DEFAULT):
        return freeze(policy.DEFAULT, "daily_only")
    return None


def evaluate(plan, item, *, batch):
    """Require a unique item ID, attributed to this settlement, before proposing a mark."""
    policy = GAMES[plan.game]
    if plan.game == "wuthering" and plan.kind == "echo":
        return "skip", "game_managed_echo"
    if plan.kind == "material":
        return "skip", "material"
    if (
        plan.target != policy.TARGET
        or plan.version != policy.VERSION
        or plan.rules != RULES
        or policy.STAGES.get(plan.stage) != (plan.kind, plan.cost)
    ):
        return "review", "no_matching_build"
    if not isinstance(item, dict) or item.get("verified") is not True:
        return "review", "uncertain"
    if (
        not isinstance(batch, str)
        or not batch
        or item.get("batch") != batch
        or item.get("game") != plan.game
        or not isinstance(item.get("id"), str)
        or not item["id"]
        or item.get("new") is not True
        or item.get("mark") != "none"
        or item.get("equipped") is not False
        or type(item.get("level")) is not int
        or item["level"] != 0
        or item.get("stars") != 5
    ):
        return "review", "protected_or_unknown"
    if plan.game != "genshin" or item.get("set") not in gen.SETS[plan.stage]:
        return "review", "unknown_set"
    return gen.grade(item)


def handoff(plan):
    """Minimal JSON representation shared by an external policy and successful history."""
    return {k: v for k, v in asdict(plan).items() if k not in ("source", "kind")}
