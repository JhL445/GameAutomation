"""WuWa startup planning. Training goals come from the guide, not the current party."""

from contextlib import contextmanager
from datetime import datetime

from apps.field_policy import RULES
from apps.field_routine import Review
from apps.growth import PlanningJob, ProfileMonitor, request

from . import strategy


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
    return {
        "target": target["name"],
        "training": {key: target.get(key) for key in fields},
        "checked_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }


class WavePlanning:
    def __init__(self, root, account, day, budget, provider=None, *, local_only=False, frame=None):
        self.store = ProfileMonitor(root, "wuthering", account, strategy.VERSION)
        self.day = day
        self.prior = self.store.view()["snapshot"]
        self.job = None
        self.next = None
        self.analysis = None
        self.start_budget = budget
        self.frozen = False
        self.started = False
        self.answer = None
        if not local_only:
            data = request(
                self.store,
                day,
                self.prior,
                budget=budget,
                options=[{"stage": strategy.DEFAULT, "cost": 40, "rules": RULES}],
                screening="game_managed",
            )
            self.job = PlanningJob(self.store.folder, data, provider, frame=frame)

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
        if value is not None:
            if (
                value.get("rules") != RULES
                or value.get("screening") != "game_managed"
                or value.get("stage") != strategy.DEFAULT
                or type(value.get("cost")) is not int
                or value["cost"] != 40
                or not self.prior.get("target")
            ):
                self.job.status = "invalid"
                raise Review("incompatible_waveplate_plan")
            self.analysis = str(value.get("analysis", ""))[:300]
            self.answer = {
                k: value[k] for k in ("game", "version", "day", "target", "stage", "cost", "rules")
            }
            self.answer["account"] = self.store.account
        self.frozen = True
        return self.answer

    def refresh(self, port, report):
        if not report["daily"] or report["pending"] or report["last"].get("scene") != "pass":
            raise Review("unsafe_training_refresh")
        report["refresh"] = "reading"
        self.publish(report)
        self.next = training_snapshot(port.training_target(report["last"]))
        report["refresh"] = "verified"
        report["next_target"] = self.next["target"]

    def publish(self, report):
        self.started = True
        planner = self.job.status if self.job else "disabled"
        run = record(report, planner, self.prior.get("target"), self.analysis)
        self.store.update(run, snapshot=self.next, finalize=report["stop"] != "running")


def record(report, planner="legacy", target=None, analysis=None):
    selection = report.get("selection") or {}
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
                and e["payment_balance"] - e["balance_after"] == e.get("cost") in (40, 80)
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
