"""Star Rail adapter for the shared planner. Only the route can authorize a challenge."""

from copy import deepcopy

from apps.screening_summary import relic_rows
from apps.growth import PlanningJob, ProfileMonitor, read, request

from .planning import choose
from .route import complete, completed_runs


def uncertain_alias(new, old):
    """A single ambiguous OCR glyph is not evidence of a target change."""
    return new in ("星神女阿哈", "星神*阿哈") and old == "星神★阿哈"


def previous(store):
    snapshot = store.view()["snapshot"]
    if snapshot or store.path.exists():
        return snapshot
    old = read(store.root / "build.json")
    if old.get("account", "starrail") != store.account:
        return {}
    return snapshot_of(old)


def snapshot_of(data):
    if data.get("build_refresh") == "unverified":
        return {}
    target = data.get("build", {}).get("target")
    if not target:
        return {}
    result = {"target": target}
    if data.get("build_verified_at"):
        result.update(
            checked_at=data["build_verified_at"],
            build=data["build"],
            character=data.get("character", {}),
            equipped=data.get("equipped", []),
        )
    return result


class RailPlanning:
    def __init__(
        self, root, account, version, task, provider, *, local_only=False, override=None, frame=None
    ):
        self.store = ProfileMonitor(root, "starrail", account, version)
        self.prior = previous(self.store)
        day = task.day.isoformat()
        self.job = None
        self.frozen = False
        self.override = override
        self.local_only = local_only
        task.snapshot["growth"] = {
            "version": version,
            "target": self.prior.get("target"),
            "planner": "disabled",
            "refresh": "pending",
        }
        if not local_only and not override:
            req = request(
                self.store,
                day,
                self.prior,
                game_day=day,
                budget=task.weekly_capacity,
                weekly_allocation=task.day.weekday() == 0
                and task.limit > 0
                and not task.refresh_only,
                rules="relic_rules",
                unit="challenges",
            )
            # Existing Python integrations receive a local alias. Never export it in the file.
            if provider:
                req["account"] = account
                original = provider

                def adapted(payload, **evidence):
                    answer = original(payload, **evidence)
                    if (
                        isinstance(answer, dict)
                        and "request_id" not in answer
                        and (answer.get("game_day") == day and answer.get("account") == account)
                    ):
                        return {**req, **answer}
                    return answer

                provider = adapted
            self.job = PlanningJob(self.store.folder, req, provider, frame=frame)
            task.snapshot["growth"]["planner"] = "pending"

    def freeze(self, task):
        if self.frozen:
            return
        ctx = task.snapshot["growth"]
        proposal = None
        if self.job:
            try:
                answer = self.job.freeze()
            finally:
                ctx["planner"] = self.job.status
            if answer is not None:
                proposal = {
                    "strategy": answer.get("strategy"),
                    "account": self.store.account,
                    "game_day": task.day.isoformat(),
                }
                analysis = answer.get("analysis")
                if isinstance(analysis, str):
                    ctx["analysis"] = analysis[:300]
        if not self.override:
            strategy, selection = choose(
                self.store.root,
                task.clock(),
                self.store.account,
                local_only=self.local_only,
                provider=lambda _: proposal,
                prior=self.prior,
                version=self.store.version,
            )
            if proposal is not None and selection["source"] != "external_plan":
                ctx["planner"] = "invalid"
                raise ValueError("invalid Star Rail stage, target or relic rules")
            task.strategy = deepcopy(strategy)
            if (
                proposal is not None
                and answer.get("allocation") == "weekly_then_cavern"
                and self.job.request.get("weekly_allocation")
                and task.day.weekday() == 0
            ):
                task.snapshot["allocation"] = "weekly_then_cavern"
                task.limit = task.weekly_capacity
            task.snapshot.update(
                strategy=task.strategy,
                selection=selection,
                revision=strategy["revision"],
            )
        self.frozen = True


def mirror(root, data):
    ctx = data["growth"]
    store = ProfileMonitor(root, "starrail", data["account"], ctx["version"])
    final = data["status"] != "RUNNING"
    current = snapshot_of(data)
    old = previous(store)
    if current and (
        current.get("checked_at")
        or (
            current["target"] != old.get("target")
            and not uncertain_alias(current["target"], old.get("target"))
        )
    ):
        snapshot = current
    else:
        snapshot = old
    store.update(record(data), snapshot=snapshot, finalize=final)


def record(data):
    ctx = data.get("growth", {})
    selection = data.get("selection", {})
    battles = data.get("battles", [])
    status = data["status"]
    final = status != "RUNNING"
    current = snapshot_of(data)
    return {
        "day": data["game_day"],
        "trace_point": data.get("trace_point"),
        "trace_error": data.get("trace_error"),
        "node": ("A7" if status == "COMPLETE" else "D6" if final else data["message"]),
        "daily": complete(data["daily"]) if data.get("daily") else False,
        "activity": (data.get("daily") or {}).get("activity", {}).get("current"),
        "planned": data.get("planned_runs"),
        "allocation": data.get("allocation"),
        "power_allocation": data.get("power_allocation"),
        "honor_unlisted": bool(data.get("honor_unlisted")),
        "rounds": completed_runs(battles),
        "spent": sum(b.get("cost", 0) for b in battles),
        "before": (battles[0].get("before") or {}).get("current") if battles else None,
        "power": (battles[-1].get("after") or {}).get("current") if battles else None,
        "target": ctx.get("target")
        if ctx
        else selection.get("selected_for") or data.get("strategy", {}).get("target"),
        "source": selection.get("source"),
        "stage": None
        if selection.get("source") in ("skip", "not_needed", "planning")
        else data.get("strategy", {}).get("stage"),
        "rules": "relic_rules" if data.get("strategy", {}).get("relic_rules") else "review",
        "planner": ctx.get("planner", "legacy"),
        "external_reviews": data.get("external_reviews", []),
        "incidents": data.get("incidents", []),
        "supply": data.get("supply"),
        "supply_check": data.get("supply_check"),
        "self_check": data.get("self_check"),
        "disposition": data.get("disposition"),
        "analysis": ctx.get("analysis") or selection.get("reason"),
        "screening_rows": relic_rows(data),
        "marks": [d for b in battles for d in b.get("marks", []) if d in ("lock", "discard")],
        "rewards": {
            k: data.get("rewards", {}).get(k) for k in ("signin", "battle_pass", "pass_rewards")
        },
        "refresh": "verified"
        if current.get("checked_at")
        else "unverified"
        if final
        else "pending",
        "error": data["message"] if final and status != "COMPLETE" else None,
    }
