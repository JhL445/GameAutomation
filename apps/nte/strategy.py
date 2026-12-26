"""Typed NTE strategy handoff. No coordinates, commands or prices from callers."""

from copy import deepcopy
from dataclasses import asdict, dataclass, replace
from datetime import date

from apps.daily_fallback import latest_plan
from apps.farm_advice import MAINS, SUBS, label, proposals, valid_cards, valid_route
from version_manager.nte import REFERENCE as GALLERY_REFERENCE, gallery_compatible

from .agent import STAGE, VERSION, require

DOVE = ("小心鸽子", "VII")
CLOCK = ("钟表把戏", "VI")
GALLERY = ("雕塑展馆", "VI")
CURSE = "恶魔之血：诅咒"
TARGET = "曳尔沐"
RULES = "nte-1"
LIGHT = "失落光芒"
DARK = "迪亚波罗斯"
BOXER = "街头拳王"
TAPES = {GALLERY: (CURSE, BOXER), CLOCK: (LIGHT, DARK)}
BOOKS = {"gallery": GALLERY, "clock": CLOCK, "dove": DOVE, "coin": STAGE}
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
    advice: dict | None = None

    @property
    def key(self):
        return self.stage, self.level


def valid_policy(key, advice):
    if advice is None:
        return True
    return (
        isinstance(advice, dict)
        and bool(advice)
        and not set(advice) - {"route", "cards"}
        and ("route" not in advice or valid_route("nte", advice["route"]))
        and ("cards" not in advice or valid_cards(advice["cards"], TAPES.get(key, ())))
    )


def shortlist(snapshot, options, *, bag_full=False):
    """Hints from a guide name can be investigated but never authorize travel."""
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    sets = {k: list(TAPES[p.key]) for k, p in options.items() if p.key in TAPES}
    rows = [
        dict(
            stage=p.stage,
            level=p.level,
            cost=p.cost,
            executable=True,
            status="ready",
            **({"set": snapshot.get("set")} if k in sets else {}),
        )
        for k, p in options.items()
    ]
    if not sets and not bag_full and snapshot and snapshot.get("source") == SOURCE:
        family = snapshot.get("set")
        if not family and label(snapshot.get("name")):
            family = {"妮夏": CURSE, TARGET: LIGHT}.get(snapshot["name"])
        match = next((book for book, names in TAPES.items() if family in names), None)
        stage = snapshot.get("location") or (match[0] if match else None)
        if label(stage) and label(family):
            rows.insert(0, dict(stage=stage, set=family, executable=False, status="verify_in_game"))
    farm = dict(
        routes=rows,
        preferred=rows[0]["stage"] if rows else None,
        needs_research=not sets and not bag_full,
        bag_full=bag_full,
    )
    if sets:
        farm.update(sets=sets, main=sorted(MAINS), subs=sorted(SUBS))
    return farm


def choose(account, day, snapshot, *, external=None, history=(), bag_full=False):
    """Freeze one route. Empty or changed goals cannot inherit a former build."""
    today = date.fromisoformat(day)
    require(bool(account and isinstance(account, str)), "ACCOUNT")
    identified = (
        isinstance(snapshot, dict)
        and snapshot.get("source") == SOURCE
        and label(snapshot.get("name"))
        and snapshot.get("verified") is True
    )
    known = identified and snapshot["name"] == TARGET
    gallery = (
        identified
        and snapshot.get("set") in TAPES[GALLERY]
        and snapshot.get("location") == GALLERY[0]
        and snapshot.get("book_verified") is True
        and not bag_full
    )
    clock = (
        identified
        and snapshot.get("set") in TAPES[CLOCK]
        and not bag_full
        and (
            snapshot.get("location") == CLOCK[0]
            and snapshot.get("book_verified") is True
            or known
            and snapshot.get("location") in (None, CLOCK[0])
        )
    )
    target = snapshot["name"] if gallery or clock or known else None
    allowed = [GALLERY] if gallery else [STAGE]
    if known and not gallery:
        if type(snapshot.get("olive_missing")) is int and snapshot["olive_missing"] > 0:
            allowed.append(DOVE)
    if clock:
        allowed.append(CLOCK)

    # Historical captures prior to the patch lack a package in the target.
    version = snapshot.get("package", GALLERY_REFERENCE) if gallery else VERSION
    require(not gallery or gallery_compatible(version), "UNSUPPORTED_CITY_PACKAGE")

    def plan(key, source, advice=None):
        return Plan(account, day, target, *key, source, version=version, advice=deepcopy(advice))

    def valid(row):
        if not isinstance(row, dict):
            return False
        key = (row.get("stage"), row.get("level"))
        if key not in allowed or type(row.get("cost")) is not int:
            return False
        return valid_policy(key, row.get("advice")) and all(
            row.get(k) == v
            for k, v in asdict(plan(key, "")).items()
            if k not in ("source", "day", "advice")
        )

    if external is not None:
        require(valid(external) and external.get("day") == day, "PLAN_MISMATCH")
        return plan((external["stage"], external["level"]), "external", external.get("advice"))
    row = latest_plan(
        history, today, account=account, version=version, game="nte", compatible=valid
    )
    tape = next((key for key in TAPES if key in allowed), None)
    if row and (not tape or (row["stage"], row["level"]) == tape):
        return plan((row["stage"], row["level"]), "history", row.get("advice"))
    return plan(tape, "target_recommendation") if tape else plan(STAGE, "daily_only")


def supervised_plan(
    advisor, account, day, snapshot, local, *, bag_full=False, frame=None, frames=None, report=None
):
    """Select one validated route and freeze this target's per-set criteria once."""
    from ext_intf import LaunchError

    options = {}
    for key, stage in BOOKS.items():
        candidate = asdict(
            Plan(account, day, local.target, *stage, "external", version=local.version)
        )
        try:
            options[key] = choose(account, day, snapshot, external=candidate, bag_full=bag_full)
        except LaunchError as exc:
            if exc.code != "PLAN_MISMATCH":
                raise
    payload = {
        "day": day,
        "version": local.version,
        "snapshot": snapshot,
        "farm": shortlist(snapshot, options, bag_full=bag_full),
        "candidate": {
            k: {field: value for field, value in asdict(v).items() if field != "account"}
            for k, v in options.items()
        },
    }
    answer = request_plan(advisor, payload, frame, frames, report)
    if not answer or answer["choice"] == "defer":
        return local
    require(answer["choice"] in options, "PLAN_STOPPED")
    selected = options[answer["choice"]]
    advice = answer.get("advice")
    require(valid_policy(selected.key, advice), "INVALID_SCREENING")
    return replace(selected, advice=deepcopy(advice))


def request_plan(advisor, payload, frame, frames, report):
    """Also used before travel when no verified route can be offered yet."""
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
    advice = (answer or {}).get("advice")
    if report:
        report(
            stage_candidates=proposals("nte", payload["farm"], advice),
            planning_reason=(answer or {}).get("reason"),
        )
    return answer


def grade(plan, item, batch):
    """Only newly observed unmarked S cassettes in this settlement are eligible."""
    if plan.key not in TAPES:
        return "skip"
    if (
        plan.game != "nte"
        or not batch
        or not plan.target
        or (plan.key == CLOCK and plan.version != VERSION)
        or (plan.key == GALLERY and not gallery_compatible(plan.version))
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
        or item.get("set") not in TAPES[plan.key]
        or not valid_policy(plan.key, plan.advice)
    ):
        return "review"
    rule = (plan.advice or {}).get("cards", {}).get(item["set"])
    if not rule:
        return "review"
    main = item.get("main")
    subs = item.get("subs")
    if (
        not isinstance(subs, (list, tuple))
        or len(subs) != 4
        or not all(isinstance(x, str) and x in SUBS for x in subs)
        or len(set(subs)) != 4
    ):
        return "review"
    if not isinstance(main, str) or main not in MAINS:
        return "review"
    if main not in rule["main"]:
        return "discard"
    return "lock" if set(subs) <= set(rule["subs"]) else "discard"
