"""One planning request per full task. The game-specific IA owns every paid transition."""

from dataclasses import asdict
from uuid import uuid4

from apps.growth import PlanningJob, request
from apps.node_control import Workflow

from . import strategy
from .disc_sweep import verify_power
from .monitor import game_day

RULES = {"disc": "perfect-v1", "material": "none"}


class Campaign:
    """Drive with verified facts only. Neither the planner nor the monitor can issue input."""

    def __init__(self, monitor, *, budget=300, clock=game_day, production=False):
        if type(budget) is not int or not 0 <= budget <= 300:
            raise ValueError("invalid local energy cap")
        self.monitor, self.clock, self.production = monitor, clock, production
        self.day = clock()
        self.cap = budget
        self.workflow = Workflow("zzz")
        self.selection = None
        self.run = {
            "id": uuid4().hex,
            "day": self.day.isoformat(),
            "node": "A1",
            "budget": budget,
            "rounds": 0,
            "spent": 0,
            "daily": False,
            "refresh": "pending",
            "marks": [],
        }
        self.future = None

    def advance(self, event):
        self.run["node"] = self.workflow.signal(event)
        self.monitor.update(self.run)

    def start(self, provider=None):
        if self.workflow.current != "A1":
            raise ValueError("planning already started")
        m = self.monitor
        snapshot = m.view()["snapshot"]
        self.target = snapshot.get("target")
        options = [
            dict(**asdict(p), rules=RULES[p.kind])
            for p in strategy.APPROVED.values()
            if p.target in (self.target, "通用")
        ]
        self.request = request(
            m,
            self.run["day"],
            snapshot,
            request_id=self.run["id"],
            budget=self.cap,
            options=options,
        )
        self.run.update(target=self.target, planner="pending")
        self.advance("full")
        self.job = PlanningJob(m.folder, self.request, provider)
        self.future = self.job.future

    def _answer(self):
        try:
            return self.job.freeze()
        finally:
            self.run["planner"] = self.job.status

    def _freeze(self):
        answer = self._answer()
        external = None
        if answer is not None:
            stage = answer.get("stage")
            external = strategy.APPROVED.get(stage) if isinstance(stage, str) else None
            reason = answer.get("analysis")
            if (
                external is None
                or answer.get("rules") != RULES[external.kind]
                or not isinstance(reason, str)
                or not 0 < len(reason.strip()) <= 300
            ):
                self.run["planner"] = "invalid"
                raise ValueError("unapproved stage, analysis or screening rules")
            self.run.update(analysis=reason, planner="ready")
        elif self.run["planner"] == "pending":
            self.run["planner"] = "absent"
        m = self.monitor
        # Pick the route before applying affordability. Never silently replace an
        # unaffordable explicit plan with a cheaper, unrelated stage.
        chosen = strategy.resolve(
            farm=True,
            account=m.account,
            version=m.version,
            day=self.day,
            target=self.target,
            budget=300,
            external=external,
            available=tuple(strategy.APPROVED.values()),
            history=strategy.history_rows(m.history),
        )
        if chosen is None:
            raise ValueError("plan incompatible with target or version")
        self.selection = chosen
        plan = chosen.plan
        self.run.update(
            stage=plan.stage,
            source=chosen.source,
            cost=plan.cost,
            rules=RULES[plan.kind],
            kind=plan.kind,
        )

    def authorize(self, *, daily, pending, power):
        if self.workflow.current != "routine" or daily is not True or pending is not False:
            raise ValueError("daily or reward verification pending")
        self.check_day()
        self.run["daily"] = True
        self.advance("daily_verified")
        if type(power) is not int or not 0 <= power <= 999:
            raise ValueError("unverified daily power")
        self.run.update(before=power, power=power)
        self._freeze()
        plan = self.selection.plan
        self.limit = min(power, self.cap) // plan.cost
        self.run["planned"] = self.limit
        self.advance(plan.kind if self.limit else "insufficient")

    def check_day(self):
        if self.clock() != self.day:
            raise ValueError("game day changed")

    def observe_patrol(self, pairs, marks):
        """Retain verified debits even when an item's second reading never arrives."""
        if self.workflow.current != "patrol" or not pairs:
            return
        previous = self.run.get("observed", {})
        if previous.get("rounds") == len(pairs) and previous.get("marks") == list(marks):
            return
        before = self.run["before"]
        if len(pairs) > self.limit:
            raise ValueError("patrol exceeded its approved batch")
        for start, end in pairs:
            verify_power(before, start, 0)
            verify_power(start, end, self.run["cost"])
            before = end
        self.run["observed"] = {
            "rounds": len(pairs),
            "power": before,
            "marks": list(marks),
        }
        self.monitor.update(self.run)

    def settle(self, pairs, *, rewards, marks=(), review=False):
        self.check_day()
        kind = self.run["kind"]
        expected = {"material": "hia", "disc": "patrol"}[kind]
        if (
            self.workflow.current != expected
            or not pairs
            or not rewards
            or review is not False
            or (kind == "material" and (len(pairs) != 1 or marks))
            or (kind == "disc" and (not marks or any(k not in {"lock", "discard"} for k in marks)))
        ):
            raise ValueError("pending settlement or drops")
        if len(pairs) + self.run["rounds"] > self.limit:
            raise ValueError("round cap exceeded")
        balance = self.run["power"]
        for before, after in pairs:
            verify_power(balance, before, 0)
            verify_power(before, after, self.run["cost"])
            balance = after
        self.run.update(
            power=balance,
            rounds=self.run["rounds"] + len(pairs),
            spent=self.run["spent"] + len(pairs) * self.run["cost"],
        )
        self.run.pop("observed", None)
        self.run["marks"].extend(marks)
        self.advance("settled")
        more = self.run["rounds"] < self.limit and balance >= self.run["cost"]
        if more and kind == "disc":
            raise ValueError("patrol stopped before approved batch completed")
        self.advance("material" if more else "finished")

    def finish(self, training):
        if self.workflow.current != "refresh" or not training:
            raise ValueError("missing F2 evidence")
        self.check_day()
        self.monitor.update(self.run, training=training)
        self.run.update(refresh="verified", next_target=training["target"])
        if self.production and self.run["rounds"]:
            strategy.record_run(
                self.monitor.history,
                {
                    "day": self.day,
                    "target": self.target,
                    "account": self.monitor.account,
                },
                {
                    "selection": asdict(self.selection),
                    "version": self.monitor.version,
                    "settled": True,
                    "returned": True,
                    "rewards": {
                        "rounds": self.run["rounds"],
                        "spent": self.run["spent"],
                    },
                },
                mode="production",
            )
        self.run["node"] = self.workflow.signal("saved")
        self.monitor.update(self.run, finalize=True)

    def stop(self, reason):
        if self.workflow.current not in {"D6", "A7"}:
            self.workflow.signal("blocked")
            self.workflow.signal("logged")
        self.run.update(error=reason, node="D6")
        if self.run["refresh"] == "pending":
            self.run["refresh"] = "unverified"
        self.monitor.update(self.run, finalize=True)
