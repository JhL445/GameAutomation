"""Account-local Training Guide history. Recommendations grant no input or spend."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta, timezone
from subprocess import SubprocessError

from apps.growth import ProfileMonitor, atomic

VERSION = "7.3.0"
POLICY = "first-weapon-talent-artifact/v2"
ROTATING = ("weapon", "talent")
PRIORITY = (*ROTATING, "artifact")


def day_of(utc):
    return (
        (datetime.fromisoformat(utc).astimezone(timezone(timedelta(hours=8))) - timedelta(hours=4))
        .date()
        .isoformat()
    )


def signature(facts):
    """Stocks change frequently. Replan only when a shortage or build changes."""
    if not facts:
        return None
    weapon = facts.get("weapon") or {}
    talents = facts["talent"]
    return (
        POLICY,
        facts["name"],
        facts["level"],
        weapon.get("name"),
        weapon.get("level"),
        weapon.get("goal"),
        [(r["stage"], shortage(r)) for r in weapon.get("rows", ())],
        [(r["stage"], r["skill"], shortage(r)) for r in talents["rows"]],
        talents.get("gate"),
        facts["artifact"],
        facts["ascension"]["missing"],
        facts.get("material"),
    )


def shortage(row):
    qty = row.get("amount")
    if (
        not isinstance(qty, list)
        or len(qty) != 2
        or not all(type(x) is int and x >= 0 for x in qty)
    ):
        return None
    return qty[0] < qty[1]


def candidates(facts, availability=None):
    """Keep shortages for planning. Require separate, current evidence of access."""
    choices = {}
    for kind in ROTATING:
        rows = (facts.get(kind) or {}).get("rows", ())
        stages = list(dict.fromkeys(r["stage"] for r in rows if r.get("stage") and shortage(r)))
        choices[kind] = stages
        available = []
        for stage in stages:
            matching = [r for r in rows if r.get("stage") == stage]
            verified = all(r.get("open") is True for r in matching)
            if (availability or {}).get(stage, verified) is True:
                available.append(stage)
        choices["open_" + kind] = available
    choices["artifact"] = list(
        dict.fromkeys(item["stage"] for item in facts["artifact"]["sets"] if item.get("stage"))
    )
    return choices


def select(facts, preferences=None, availability=None):
    choices = candidates(facts, availability)
    kind = stage = None
    for group in PRIORITY:
        pool = choices["open_" + group] if group in ROTATING else choices[group]
        if pool:
            kind = group
            preferred = (preferences or {}).get(group)
            stage = preferred if preferred in pool else pool[0]
            break
    return {
        **choices,
        "kind": kind if stage else None,
        "stage": stage,
        "spend_authorized": False,
    }


class TrainingStore(ProfileMonitor):
    def __init__(self, root, account="local", version=VERSION):
        super().__init__(root, "genshin", account, version)

    def failed(self, reason):
        state = self.view()
        state["refresh"] = {
            "status": "unverified",
            "reason": reason,
            "at": datetime.now(UTC).isoformat(),
        }
        atomic(self.path, state)

    def save(self, facts, *, advisor=None, refresh=False):
        if (
            facts.get("source") != "training_plan"
            or facts.get("selected_position") != 1
            or facts.get("badge") != "培养中"
            or not facts["name"]
        ):
            raise ValueError("unconfirmed training target")
        state = self.view()
        old = state.get("snapshot", {})
        if old and facts["observed"] < old["observed"]:
            raise ValueError("older snapshot")
        same = old.get("policy") == POLICY and signature(old) == signature(facts)
        advice = old.get("advice") if same else None
        source = "history" if advice else "local"
        issue = None
        available = candidates(facts)
        if (refresh or not advice) and advisor and any(available[k] for k in PRIORITY):
            try:
                proposal = advisor(deepcopy(facts), deepcopy(available))
                if not isinstance(proposal, dict) or proposal.get("name") != facts["name"]:
                    raise ValueError("unverified advisory")
                for key in PRIORITY:
                    if proposal.get(key) is not None and proposal[key] not in available[key]:
                        raise ValueError("not a candidate")
                if not any(proposal.get(key) for key in PRIORITY):
                    raise ValueError("empty advisory")
                criteria = proposal.get("artifacts")
                if criteria is not None:
                    from apps.gear_advice import artifacts, valid_table

                    if not valid_table(artifacts(facts), criteria, proposal.get("artifact")):
                        raise ValueError("unverified screening table")
                advice = {k: proposal.get(k) for k in (*PRIORITY, "reason")}
                if criteria:
                    advice["artifacts"] = deepcopy(criteria)
                source = "Claude"
            except (
                OSError,
                RuntimeError,
                ValueError,
                KeyError,
                TypeError,
                SubprocessError,
            ) as exc:
                # Network or invalid answers must never destroy the verified read.
                issue = type(exc).__name__
        chosen = select(facts, advice)
        snapshot = {
            **facts,
            "day": day_of(facts["observed"]),
            "policy": POLICY,
            "advice": advice,
            "origin": source,
            "suggestion": chosen,
        }
        state["snapshot"] = snapshot
        state["refresh"] = {
            "status": "verified",
            "at": facts["observed"],
            "advice_error": issue,
        }
        history = state.get("training_history", [])
        row = {
            "observed": facts["observed"],
            "day": snapshot["day"],
            "name": facts["name"],
            "level": facts["level"],
            "stage": chosen["stage"],
            "source": source,
        }
        if history and all(row[k] == history[0].get(k) for k in ("day", "name", "level", "stage")):
            history = history[1:]
        state["training_history"] = [row, *history][:8]
        atomic(self.path, state)
        return snapshot
