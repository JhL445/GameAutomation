"""Local fallback for explicitly requested farming, separate from free dailies."""

from dataclasses import dataclass
from datetime import date
from .build import Plan, SUNBRINGER

EXPERIENCE = Plan("通用", "调查专项", 100, "material", "仪玄")
APPROVED = {p.stage: p for p in (EXPERIENCE, SUNBRINGER)}


@dataclass(frozen=True)
class Selection:
    plan: Plan
    source: str


def resolve(*, farm, target, account, version, day, budget, available, history=(), external=None):
    """Use caller-supplied server day. Never refill, spend, or change team here."""
    if (
        farm is not True
        or not account
        or version != "3.4.0"
        or type(budget) is not int
        or budget <= 0
        or type(day) is not date
    ):
        return None

    def allowed(p):
        return (
            isinstance(p, Plan)
            and isinstance(p.stage, str)
            and APPROVED.get(p.stage) == p
            and p in available
            and p.cost <= budget
            and p.target in (target, "通用")
        )

    if external is not None:
        return Selection(external, "external") if allowed(external) else None
    candidates = []
    for index, row in enumerate(history):
        if not isinstance(row, dict) or not isinstance(row.get("stage"), str):
            continue
        plan = APPROVED.get(row["stage"])
        if not allowed(plan):
            continue
        if (
            row.get("account") != account
            or row.get("version") != version
            or row.get("target") != target
            or not target
            or row.get("mode") != "production"
            or row.get("settled") is not True
            or row.get("pending") is not False
            or row.get("cost") != plan.cost
            or row.get("leader") != plan.leader
        ):
            continue
        try:
            recorded = date.fromisoformat(row["day"])
        except (ValueError, TypeError, KeyError):
            continue
        if 0 <= (day - recorded).days <= 7:
            candidates.append((recorded, index, plan))
    if candidates:
        return Selection(max(candidates)[2], "history")
    if allowed(EXPERIENCE):
        return Selection(EXPERIENCE, "default_material")
    return None


def history_rows(directory):
    import json

    for file in sorted(directory.glob("*.json")):
        try:
            row = json.loads(file.read_text(encoding="utf8"))
        except (ValueError, OSError):
            continue
        if isinstance(row, dict) and row.get("schema") == "zzz-farm/v1":
            yield row


def record_run(directory, context, report, *, mode="experiment"):
    import json
    import time
    from uuid import uuid4

    directory.mkdir(exist_ok=True, parents=True)
    selection = report["selection"]
    plan = selection["plan"]
    complete = (
        report.get("settled") is True
        and report.get("returned") is True
        and bool(report.get("rewards"))
        and "stop" not in report
    )
    row = dict(
        schema="zzz-farm/v1",
        mode=mode,
        source=selection["source"],
        day=context["day"].isoformat(),
        account=context["account"],
        target=context["target"],
        version=report["version"],
        stage=plan["stage"],
        leader=plan["leader"],
        cost=plan["cost"],
        settled=complete,
        pending=not complete,
        rewards=report.get("rewards"),
        stop=report.get("stop"),
    )
    dest = directory / f"{time.time_ns()}-{uuid4().hex}.json"
    tmp = dest.with_suffix(".tmp")
    tmp.write_text(json.dumps(row, ensure_ascii=False, indent=2), encoding="utf8")
    tmp.replace(dest)
    return dest
