"""Typed NTE strategy handoff. No coordinates, commands or prices from callers."""

from dataclasses import asdict, dataclass
from datetime import date

from apps.daily_fallback import latest_plan

from .agent import STAGE, VERSION, require

DOVE = ("小心鸽子", "VII")
CLOCK = ("钟表把戏", "VI")
TARGET = "曳尔沐"
RULES = "nte-1"
LIGHT = "失落光芒"
DARK = "迪亚波罗斯"
SOURCE = "探索指南/培养目标"


@dataclass(frozen=True)
class Plan:
    account: str
    day: str
    target: str | None
    stage: str
    level: str
    source: str
    game: str = "nte"
    version: str = VERSION
    rules: str = RULES
    cost: int = 40

    @property
    def key(self):
        return self.stage, self.level


def choose(account, day, snapshot, *, external=None, history=(), bag_full=False):
    """Freeze one route. Empty or changed goals cannot inherit a former build."""
    today = date.fromisoformat(day)
    require(bool(account and isinstance(account, str)), "ACCOUNT")
    known = (
        isinstance(snapshot, dict)
        and snapshot.get("source") == SOURCE
        and snapshot.get("name") == TARGET
        and snapshot.get("verified") is True
    )
    target = TARGET if known else None
    allowed = [STAGE]
    if known:
        if type(snapshot.get("olive_missing")) is int and snapshot["olive_missing"] > 0:
            allowed.append(DOVE)
        if not bag_full and snapshot.get("set") == LIGHT:
            allowed.append(CLOCK)

    def plan(key, source):
        return Plan(account, day, target, *key, source)

    def valid(row):
        if not isinstance(row, dict):
            return False
        key = (row.get("stage"), row.get("level"))
        if key not in allowed or type(row.get("cost")) is not int:
            return False
        return all(
            row.get(k) == v for k, v in asdict(plan(key, "")).items() if k not in ("source", "day")
        )

    if external is not None:
        require(valid(external) and external.get("day") == day, "PLAN_MISMATCH")
        return plan((external["stage"], external["level"]), "external")
    row = latest_plan(
        history, today, account=account, version=VERSION, game="nte", compatible=valid
    )
    if row:
        return plan((row["stage"], row["level"]), "history")
    return plan(STAGE, "daily_only")


def supervised_plan(
    advisor, account, day, snapshot, local, *, bag_full=False, frame=None, frames=None
):
    """Terra can select a validated stage, never supply prices or inputs."""
    from ext_intf import LaunchError

    options = {}
    for key, stage in (("coin", STAGE), ("dove", DOVE), ("clock", CLOCK)):
        candidate = asdict(Plan(account, day, local.target, *stage, "external"))
        try:
            options[key] = choose(account, day, snapshot, external=candidate, bag_full=bag_full)
        except LaunchError as exc:
            if exc.code != "PLAN_MISMATCH":
                raise
    payload = {
        "day": day,
        "version": VERSION,
        "snapshot": snapshot,
        "candidate": {
            k: {field: value for field, value in asdict(v).items() if field != "account"}
            for k, v in options.items()
        },
    }
    if frames is not None and frame is None:
        raise ValueError("No target frame for the supplied evidence")
    if frame is None:
        answer = advisor._ask("nte", "plan", payload)
    else:
        from apps.terra import decision_window, planning_preview

        evidence = {}
        if getattr(advisor, "provider_name", None) == "Claude":
            evidence["recapture"] = (frame, decision_window(frame, frames))
        answer = advisor._ask(
            "nte", "plan", payload, planning_preview("nte", advisor.mode, frame), **evidence
        )
    if not answer or answer["choice"] == "defer":
        return local
    require(answer["choice"] in options, "PLAN_STOPPED")
    return options[answer["choice"]]


def grade(plan, item, batch):
    """Only newly observed unmarked S cassettes in this settlement are eligible."""
    if plan.key != CLOCK:
        return "skip"
    if (
        plan.game != "nte"
        or not batch
        or plan.target != TARGET
        or plan.version != VERSION
        or plan.rules != RULES
        or not isinstance(item, dict)
        or item.get("batch") != batch
        or not item.get("id")
        or item.get("new") is not True
        or item.get("verified") is not True
        or item.get("mark") != "none"
        or item.get("equipped") is not False
        or type(item.get("level")) is not int
        or item.get("level") != 0
        or item.get("rank") != "S"
        or item.get("set") not in (LIGHT, DARK)
    ):
        return "review"
    good = {"暴击率", "暴击伤害", "攻击力%", "伤害增加"}
    known = good | {
        "攻击力",
        "生命值",
        "生命值%",
        "防御力",
        "防御力%",
        "环合强度",
        "倾陷强度",
    }
    element = "光" if item["set"] == LIGHT else "暗"
    main = item.get("main")
    subs = item.get("subs")
    if (
        not isinstance(subs, (list, tuple))
        or len(subs) != 4
        or not all(isinstance(x, str) and x in known for x in subs)
        or len(set(subs)) != 4
    ):
        return "review"
    if main not in known | set("光暗灵咒魂相"):
        return "review"
    if main not in {element, "暴击率", "暴击伤害", "攻击力%"}:
        return "discard"
    return "lock" if set(subs) == good else "discard"
