"""WuWa startup planning. Training goals come from the guide, not the current party."""

from contextlib import contextmanager
from datetime import datetime

from apps.field_policy import RULES
from apps.field_routine import Review
from apps.growth import PlanningJob, ProfileMonitor, atomic, read, request

from . import strategy


def day_totals(current, history):
    """Aggregate receipts for display only. Journal debits stay per attempt."""
    previous = [
        item
        for item in history
        if item.get("game") == "wuthering"
        and item.get("day") == current["day"]
        and item.get("mode") == "production"
        and item.get("run_id") != current.get("run_id")
        and item.get("spent")
        and not item.get("pending")
    ]
    if not previous:
        return current
    earlier = [record(item) for item in previous]
    out = dict(current)
    out["spent"] += sum(row["spent"] for row in earlier)
    out["budget"] = max(out["budget"], earlier[0]["budget"])
    out["rounds"] += sum(row["rounds"] for row in earlier)
    out["before"] = earlier[0]["before"]
    if not current["rounds"]:
        for key in (
            "power",
            "source",
            "stage",
            "preferred_stage",
            "fallback",
            "purpose",
            "target_check",
            "route_status",
        ):
            out[key] = earlier[-1].get(key)
        # A rewards-only restart can read a newer snapshot than the paid run.
        if earlier[-1].get("target_check"):
            out["target"] = earlier[-1]["target"]
    return out


def training_snapshot(target):
    if (
        not isinstance(target, dict)
        or target.get("source") != strategy.SOURCE
        or not (isinstance(target.get("name"), str) and target["name"].strip())
    ):
        raise Review("training_target_unverified")
    fields = (
        "name",
        "source",
        "domain",
        "fillable",
        "echo",
        "gold",
        "green_blue_purple",
    )
    training = {key: target.get(key) for key in fields}
    if target.get("guide_rows"):
        training["guide_rows"] = strategy.guide_summary(target["guide_rows"])
    return {
        "target": target["name"],
        "training": training,
        "checked_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }


class WavePlanning:
    def __init__(
        self,
        root,
        account,
        day,
        budget,
        provider=None,
        *,
        local_only=False,
        frame=None,
        available=None,
    ):
        self.store = ProfileMonitor(root, "wuthering", account, strategy.VERSION)
        self.day = day
        self.prior = self.store.view()["snapshot"]
        self.job = None
        self.next = None
        self.analysis = None
        self.provider = provider
        self.local_only = local_only
        self.routes = strategy.candidates(available)
        self.start_budget = budget
        self.started = False
        self.visible = []
        self._prepare(frame)

    def _prepare(self, frame=None):
        budget, day, routes = self.start_budget, self.day, self.routes
        # The daily monitor should also show the LA's shortlist without an advisor.
        self.candidates = strategy.shortlist(
            self.prior.get("training") or {}, {r["stage"]: r for r in routes}, budget
        )["routes"]
        self.frozen = False
        self.answer = None
        self.job = None
        self.cache_hit = False
        if not self.local_only:
            data = request(
                self.store,
                day,
                self.prior,
                budget=budget,
                # Recommendations may include routes not yet executable in this client.
                options=routes,
                screening="game_managed",
            )
            provider = self.provider
            if getattr(provider, "mode", None) == "live" and frame is None:
                provider = self._cached_proposal
            self.job = PlanningJob(self.store.folder, data, provider, frame=frame)

    def _cached_proposal(self, data):
        """Reuse a same-day proposal across process restarts, never a control decision."""
        path = self.store.folder / "wave-plan.json"
        key = {
            k: data[k]
            for k in (
                "schema",
                "game",
                "day",
                "version",
                "budget",
                "target",
                "options",
                "screening",
            )
        }
        key.update(
            training=data["snapshot"].get("training"),
            provider=getattr(self.provider, "provider_name", "live"),
            policy=RULES,
            revision=2,
        )
        cached = read(path)
        if cached.get("key") == key and isinstance(cached.get("proposal"), dict):
            if self.prior.get("target") == data["target"]:
                self.cache_hit = True
            return dict(cached["proposal"], request_id=data["request_id"])
        value = self.provider(data)
        if (
            isinstance(value, dict)
            and data["target"]
            and value.get("rules") == RULES
            and all(
                value.get(k) == data[k]
                for k in ("schema", "game", "request_id", "day", "version", "target", "screening")
            )
            and any(
                row["stage"] == value.get("stage")
                and row["executable"]
                and row["cost"] == value.get("cost")
                for row in data["options"]
            )
            and self.prior.get("target") == data["target"]
        ):
            try:
                atomic(path, dict(key=key, proposal=value))
            except OSError:
                pass  # An unavailable cache must not discard a valid reply.
        return value

    def check_target(self, target, ctx, report):
        """One pre-spend check. After payment, the plan stays frozen for the chain."""
        if (
            self.frozen
            or report.get("spent")
            or report.get("pending")
            or report.get("target_check")
        ):
            raise Review("late_training_change")
        old = self.prior.get("target")
        observed = (
            target.get("name")
            if isinstance(target, dict) and target.get("source") == strategy.SOURCE
            else None
        )
        check = report["target_check"] = dict(previous=old, observed=observed, status="unchanged")
        if not isinstance(observed, str) or not observed.strip():
            check["status"] = "unverified"
            # Never describe the last character's build as the current one.
            ctx["target"] = {}
            self.job = None
            self.cache_hit = False
            self.candidates = []
            return
        self.visible = strategy.guide_summary(target.get("guide_rows") or ())
        if observed == old:
            return
        check["status"] = "changed"
        self.prior = training_snapshot(target)
        self.store.refresh_snapshot(self.prior)
        ctx["target"] = self.prior["training"]
        self.analysis = None
        self._prepare()
        # Only a changed target gets a bounded wait. No retry on timeout.
        if self.job and self.job.future:
            from concurrent.futures import wait

            wait([self.job.future], timeout=15)

    def describe_route(self, selection):
        """Do not infer a build recommendation merely from executable coverage."""
        stage = selection["stage"]
        training = self.prior.get("training", {})
        echo = training.get("echo")
        known = echo.get("domain") if isinstance(echo, dict) else None
        if selection["kind"] == "material" and training.get("fillable") is False:
            known = training.get("domain")
        sourced = next((row for row in self.candidates if row.get("source")), None)
        preferred = sourced["stage"] if sourced else known
        if not selection["target"]:
            preferred = None
        if preferred:
            selection["preferred_stage"] = preferred
        else:
            selection.pop("preferred_stage", None)
        if preferred != stage:
            selection.update(
                purpose="daily_only",
                fallback="needs_calibration" if preferred else "unknown_target_route",
            )
        else:
            selection["purpose"] = "training"
            selection.pop("fallback", None)

    def bind_route(self, plan, selection):
        """Reconcile the advisor's preference with this visit's two identical list readings."""
        from dataclasses import replace

        self.describe_route(selection)
        if plan.kind != "echo" or not self.visible or not plan.target:
            return plan
        preferred, status = strategy.resolve_tacet(selection.get("preferred_stage"), self.visible)
        selection["route_status"] = status
        if preferred and not selection.get("preferred_stage"):
            selection["preference_source"] = "guide_badge"
        if preferred:
            selection["preferred_stage"] = preferred
            # Publish this visit's evidence without changing the advisor's original proposal.
            option = next((r for r in self.candidates if r["stage"] == preferred), {})
            current = dict(option, stage=preferred, status=status, executable=status == "direct")
            if status in ("direct", "travel"):
                current.update(kind="echo", cost=plan.cost)
            self.candidates = [current] + [r for r in self.candidates if r["stage"] != preferred]
        if status == "direct":
            selection.update(stage=preferred, purpose="training")
            selection.pop("fallback", None)
            return replace(plan, stage=preferred)
        if strategy.resolve_tacet(plan.stage, self.visible)[1] != "direct":
            raise Review("no_verified_direct_tacet")
        selection.update(purpose="daily_only", fallback=status)
        return plan

    @contextmanager
    def starting(self):
        """Show startup errors even when no game observations were possible."""
        initial = {
            "day": self.day,
            "node": "LAUNCH",
            "daily": False,
            "spent": 0,
            "rounds": 0,
            "target": self.prior.get("target"),
            "refresh": "pending",
            "planner": "pending" if self.job else "disabled",
        }
        self.startup_record = initial
        self.store.update(initial)
        try:
            yield
        except Exception as exc:
            if not self.started:
                initial.update(
                    node="D6",
                    error=getattr(exc, "code", None) or str(exc)[:180],
                    planner="unused",
                    refresh="unverified",
                )
                self.store.update(initial, finalize=True)
            raise

    def attach(self, ctx):
        if (ctx["game"], ctx["version"], ctx["account"], ctx["day"]) != (
            "wuthering",
            strategy.VERSION,
            self.store.account,
            self.day,
        ) or ctx["budget"] > self.start_budget:
            raise Review("planning_context_changed")
        ctx["target"] = self.prior.get("training", {})

    def freeze(self):
        if self.frozen:
            return self.answer
        value = self.job.freeze() if self.job else None
        if value is not None and value.get("deferred") is True and "stage" not in value:
            self.candidates = value["stage_candidates"]
            self.analysis = str(value.get("analysis", ""))[:300]
            self.job.status = "deferred"
            self.frozen = True
            return None
        if value is not None:
            if (
                value.get("rules") != RULES
                or value.get("screening") != "game_managed"
                or not any(
                    row["stage"] == value.get("stage")
                    and row["executable"]
                    and row["cost"] == value.get("cost")
                    for row in self.job.request["options"]
                )
                or type(value.get("cost")) is not int
                or not self.prior.get("target")
            ):
                self.job.status = "invalid"
                raise Review("incompatible_waveplate_plan")
            self.analysis = str(value.get("analysis", ""))[:300]
            self.answer = {
                k: value[k] for k in ("game", "version", "day", "target", "stage", "cost", "rules")
            }
            self.answer["account"] = self.store.account
            self.candidates = value.get("stage_candidates", self.candidates)
            if value.get("preferred_stage") and value["preferred_stage"] != value["stage"]:
                self.answer.update(
                    preferred_stage=value["preferred_stage"],
                    fallback=value.get("fallback", "needs_calibration"),
                )
            if value.get("next_stage") is not None:
                if value["next_stage"] not in strategy.STAGES:
                    raise Review("unknown_next_stage")
                self.answer["next_stage"] = value["next_stage"]
        self.frozen = True
        return self.answer

    def refresh(self, port, report):
        if not report["daily"] or report["pending"] or report["last"].get("scene") != "pass":
            raise Review("unsafe_training_refresh")
        report["refresh"] = "reading"
        self.publish(report)
        self.next = training_snapshot(port.training_target(report["last"]))
        if self.visible and self.next["target"] == self.prior.get("target"):
            self.next["training"]["guide_rows"] = self.visible
        report["refresh"] = "verified"
        report["next_target"] = self.next["target"]

    def publish(self, report):
        self.started = True
        planner = self.job.status if self.job else "disabled"
        run = record(report, planner, self.prior.get("target"), self.analysis)
        run["plan_cache_hit"] = self.cache_hit
        run = day_totals(run, getattr(self, "prior_runs", ()))
        if self.candidates:
            run["stage_candidates"] = self.candidates
        self.store.update(run, snapshot=self.next, finalize=report["stop"] != "running")


def record(report, planner="legacy", target=None, analysis=None):
    selection = report.get("selection") or {}
    if report.get("target_check"):
        target = report["target_check"].get("observed")
    battles = [
        e
        for e in report["events"]
        if e.get("action") == "challenge"
        and (
            e.get("verified")
            or (
                e.get("recovery_path")
                and e.get("settled")
                and e.get("batch")
                and type(e.get("payment_balance")) is int
                and type(e.get("balance_after")) is int
                and e["payment_balance"] - e["balance_after"] == e.get("cost") in (40, 60, 80, 120)
            )
        )
    ]
    final = report["stop"] != "running"
    node = (
        "A7"
        if report["stop"] == "finish"
        else "D6"
        if final
        else (
            "refresh"
            if report.get("refresh") == "reading"
            else (report.get("node") or "battle")
            if report["pending"] == "challenge"
            else "routine"
        )
    )
    return {
        "day": report["day"],
        "run_id": report.get("run_id"),
        "failure": report.get("failure"),
        "node": node,
        "daily": report["daily"],
        "activity": report.get("activity"),
        "budget": report["budget"],
        "spent": report["spent"],
        "rounds": len(battles),
        "before": battles[0].get("balance") if battles else None,
        "power": battles[-1].get("balance_after") if battles else None,
        "source": selection.get("source"),
        "stage": selection.get("stage"),
        "preferred_stage": selection.get("preferred_stage"),
        "purpose": selection.get("purpose"),
        "route_status": selection.get("route_status"),
        "target_check": report.get("target_check"),
        "fallback": selection.get("fallback"),
        "target": target or selection.get("target"),
        "rules": "game_managed",
        "planner": "unused" if final and planner == "pending" else planner,
        "external_reviews": report.get("external_reviews", []),
        "incidents": report.get("incidents", []),
        "disposition": report.get("disposition"),
        "restarts": report.get("restarts", 0),
        "analysis": analysis,
        "refresh": report.get("refresh")
        if not final or report.get("refresh") == "verified"
        else "unverified",
        "rewards": {k: report.get(k) for k in ("signin", "battle_pass", "pass_rewards")},
        "error": (", ".join(report.get("review", [])) or report["stop"]) if node == "D6" else None,
    }
