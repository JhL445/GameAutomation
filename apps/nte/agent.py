"""Policy for the reviewed clean-start CN daily. Unknown progress is never zero."""

from dataclasses import dataclass

from ext_intf import LaunchError

VERSION = "1.5.14"
STAGE = ("硬币记", "VI")
COSTS = (80, 80, 40)


@dataclass
class Login:
    restarts: int = 0
    entered: bool = False
    entry_retry: bool = False

    def decide(self, scene, *, owned, pending=False, seconds=0, entry_confirmed=False):
        if scene == "RECONNECT" and seconds >= 60:
            if not owned or pending or self.restarts >= 3:
                return "review"
            self.restarts += 1
            self.entered = self.entry_retry = False
            return "restart"
        if scene == "ENTRY" and owned and not pending:
            if not self.entered:
                self.entered = True
                return "enter"
            if (entry_confirmed or seconds >= 35) and not self.entry_retry:
                self.entry_retry = True
                return "enter"
        return "wait"


@dataclass(frozen=True)
class Step:
    name: str
    move: str | tuple[int, int]
    after: tuple[str, ...]
    claim: bool = False


# Coordinates in the 960x540 reference, only selected after a two-frame match.
ROUTE = {
    "WORLD": Step("open_pass", "field_guide", ("PASS",)),
    "PASS": Step(
        "tasks",
        (54, 186),
        ("TASKS_READY", "TASKS_OPEN", "TASKS_RETURN", "TASKS_FINAL", "PASS_DONE"),
    ),
    "TASKS_READY": Step("initial_claim", (834, 444), ("TASKS_OPEN",), True),
    "TASKS_OPEN": Step("to_daily", (840, 236), ("LOGIN_TASK", "DAILY20", "TASKS_EARNED")),
    "LOGIN_TASK": Step("login_points", (229, 414), ("DAILY20",), True),
    "DAILY20": Step("find_energy", (543, 414), ("MATERIALS",)),
    "MATERIALS": Step("map", (881, 311), ("MAP",)),
    "MAP": Step("teleport", (821, 480), ("ARRIVED", "DOOR")),
    "ARRIVED": Step("approach", "field_walk", ("DOOR",)),
    "DOOR": Step("open_book", "field_interact", ("BOOK", "COIN")),
    "BOOK": Step("coins", (68, 217), ("COIN",)),
    "COIN": Step("enter", (776, 493), ("FIGHT",)),
    "TASKS_RETURN": Step("check_progress", (840, 236), ("TASKS_EARNED", "BOXES", "DAILY_DONE")),
    "TASKS_EARNED": Step("collect_points", (229, 414), ("BOXES",), True),
    "BOXES": Step("all_boxes", (823, 120), ("PRIZES",), True),
    "PRIZES": Step("dismiss", (480, 477), ("DAILY_DONE",)),
    "DAILY_DONE": Step("back", "escape", ("TASKS_FINAL", "PASS_DONE")),
    "TASKS_FINAL": Step("claim_pass", (835, 445), ("PASS_DONE",), True),
}


def require(condition, code):
    if not condition:
        raise LaunchError(code, "异环需复核 " + code)


def settlement(before, cost, scene, after):
    """Allow one natural regeneration tick, never infer a charge just from a click."""
    require(
        type(before) is int
        and type(after) is int
        and type(cost) is int
        and cost in (40, 80)
        and 360 >= before >= cost
        and after >= 0
        and scene == ("DOUBLE" if cost == 80 else "SINGLE")
        and before - after in (cost, cost - 1),
        "CHECK_RECEIPT",
    )


class Routine:
    """The port owns the screen and action receipts. No simulated progress on failure."""

    def __init__(self, port, report, stage=STAGE, *, plan=None):
        from apps.node_control import Workflow

        self.flow = Workflow("nte")
        self.port = port
        self.report = report
        self.plan = plan
        self.stage = plan.key if plan else stage

    def advance(self, event, **fields):
        self.report(node=self.flow.signal(event), **fields)

    def begin_daily(self):
        # Routine starts only after the port has handed off a stable world.
        for event in ("ready", "stable", "checked"):
            self.advance(event)

    def step(self, step):
        self.report(action=step.name, pending=step.name if step.claim else None)
        scene = self.port.perform(step)
        require(scene in step.after, "UNEXPECTED_" + scene)
        return scene

    def battle_scene(self, scene):
        """Report confirmed navigation immediately, before any movement or interaction."""
        require(scene in ("VICTORY", "LOOT"), "INVALID_BATTLE_SCENE")
        action = "navigate" if scene == "VICTORY" else "souvenir"
        if self.flow.current == "combat":
            self.advance("cleared", scene=scene, action=action)
            return
        require(self.flow.current == "seek", "INVALID_BATTLE_STATE")
        self.report(scene=scene, action=action)

    def challenge(
        self,
        book="COIN",
        *,
        costs=COSTS,
        opening_balance=None,
        first_receipt=None,
        confirmed_spend=0,
    ):
        require(costs == COSTS or (book == "DOVE" and costs == (40,)), "BAD_BUDGET")
        if first_receipt is not None:
            require(
                book == "COIN"
                and self.flow.current == "pay"
                and opening_balance is None
                and self.port.trial_active is True
                and self.stage == STAGE
                and self.plan,
                "TRIAL_SCOPE",
            )
            require(confirmed_spend in (80, 160), "TRIAL_LEDGER")
            self.advance("next_batch")
        elif self.flow.current == "A1":
            # Standalone single-stage trials have no daily or login evidence.
            self.flow.current = "entry"
        else:
            self.advance("shortfall")
            self.advance("selected")
        if first_receipt is not None:
            before = first_receipt
            costs = costs[confirmed_spend // 80 :]
            self.port.s.vision.use_stage(book)
        elif opening_balance is not None:
            require(
                book == "COIN"
                and self.stage == STAGE
                and self.plan
                and self.port.trial_active is True,
                "TRIAL_SCOPE",
            )
            before = opening_balance
            self.port.s.vision.use_stage(book)
        elif self.plan:
            from .refill import refill

            def on_supply(**changes):
                if changes.get("pending") == "refill" and self.flow.current == "entry":
                    self.advance("shortfall")
                if "stock_after" in changes and self.flow.current == "supply":
                    self.advance("reconciled")
                self.report(**changes)

            before = refill(self.port, book, sum(costs), on_supply)
            self.port.s.vision.use_stage(book)
        else:
            before = self.port.balance(book)
        require(type(before) is int and 0 <= before <= 360, "CHECK_BALANCE")
        require(before >= sum(costs), "REFILL_REVIEW")
        self.report(balance=before)
        repeat = Step("repeat", (596, 466), ("FIGHT",))
        entry = repeat if first_receipt is not None else ROUTE["COIN"]
        spent = confirmed_spend if first_receipt is not None else 0
        for batch, cost in enumerate(costs, 1):
            if batch != 1 or opening_balance is None:
                self.step(entry)
            self.advance("authorized", action="fight", scene="FIGHT")
            # Older replay ports expose only the final dialog.
            watch = hasattr(self.port, "on_battle_scene")
            if watch:
                self.port.on_battle_scene = self.battle_scene
            try:
                require(self.port.battle(*self.stage) == "PAY", "NO_REWARD_DIALOG")
            finally:
                if watch:
                    self.port.on_battle_scene = None
            if self.flow.current == "combat":
                self.advance("cleared")
            self.advance("prompt", scene="PAY")
            reward = "DOUBLE" if cost == 80 else "SINGLE"
            expected = {"COIN": reward, "DOVE": f"DOVE{cost}", "CLOCK": "DROPS"}[book]
            scene = self.step(
                Step(
                    f"claim_{cost}",
                    (632 if cost == 80 else 390, 350),
                    (expected,),
                    True,
                )
            )
            after = self.port.balance(scene)
            settlement(before, cost, reward, after)
            spent += cost
            self.report(scene=scene, pending=None, balance=after, spent=spent)
            if (
                first_receipt is None
                and batch == 1
                and batch < len(costs)
                and getattr(self.port, "trial_active", False) is True
            ):
                self.port.review_trial(scene, after, sum(costs[batch:]))
            if book == "CLOCK":
                self.advance("new_items")
                checked = self.port.process_drops(self.plan, str(batch))
                self.report(screening=checked)
            self.advance(
                "next_batch" if batch < len(costs) else "checked" if book == "CLOCK" else "settled"
            )
            before = after
            entry = repeat
        return self.step(Step("leave", (360, 465), ("WORLD", "DOOR")))

    def run(self, *, start="WORLD", opening_balance=None, first_receipt=None, confirmed_spend=0):
        from .strategy import CLOCK, DOVE

        require(
            self.stage == STAGE or self.plan and self.stage in (DOVE, CLOCK),
            "UNSUPPORTED_STAGE",
        )
        require((start == "FIGHT") == (opening_balance is not None), "UNSAFE_RESUME")
        require((start == "DOUBLE") == (first_receipt is not None), "UNSAFE_RESUME")
        after_farm = confirmed_spend == sum(COSTS)
        finish_scenes = (
            "WORLD",
            "PASS",
            "TASKS_RETURN",
            "TASKS_EARNED",
            "BOXES",
            "PRIZES",
            "DAILY_DONE",
            "TASKS_FINAL",
            "PASS_DONE",
        )
        if after_farm:
            require(start in finish_scenes, "ALREADY_FARMED")
        require(
            after_farm
            or start
            in ("WORLD", "TASKS_READY", "TASKS_OPEN", "LOGIN_TASK", "DAILY20", "FIGHT", "DOUBLE")
            or self.stage == STAGE
            and start in ("MATERIALS", "MAP", "ARRIVED", "DOOR", "BOOK", "COIN"),
            "UNSAFE_RESUME",
        )
        scene = start
        if after_farm:
            self.flow.current = (
                "boxes"
                if start in ("PRIZES", "BOXES", "TASKS_EARNED")
                else "pass"
                if start in ("TASKS_FINAL", "PASS_DONE")
                else "daily"
            )
            self.report(node=self.flow.current)
        elif start == "WORLD":
            self.begin_daily()
        else:
            self.flow.current = "pay" if start == "DOUBLE" else "daily"
        challenged = after_farm
        if first_receipt is not None:
            challenged = True
            scene = self.challenge(first_receipt=first_receipt, confirmed_spend=confirmed_spend)
            if scene == "DOOR":
                scene = "WORLD"
        daily = after_farm and start in ("TASKS_FINAL", "PASS_DONE")
        for _ in range(30):
            if challenged:
                require(scene not in ("COIN", "DOVE", "CLOCK", "FIGHT"), "BUDGET_EXHAUSTED")
                require(scene in finish_scenes, "CHECK_PROGRESS")
            if scene == "PASS_DONE":
                if not daily and self.plan:
                    self.port.verify_daily()
                    self.report(activity=100, boxes=5)
                    daily = True
                require(daily, "CHECK_DAILY_BOXES")
                if self.flow.current == "daily":
                    self.advance("verified")
                self.advance("checked")
                self.report(pass_tasks=4)
                return
            if scene == "DAILY_DONE":
                daily = True
                if self.flow.current == "boxes":
                    self.advance("changed")
                self.advance("verified")
                self.report(activity=100, boxes=5)
            if scene == "DAILY20" and self.stage != STAGE and not challenged:
                scene = self.port.travel(self.plan)
                require(
                    scene == ("DOVE" if self.stage == DOVE else "CLOCK"),
                    "STAGE_CHANGED",
                )
            if scene in ("COIN", "DOVE", "CLOCK", "FIGHT"):
                challenged = True
                scene = (
                    self.challenge("COIN", opening_balance=opening_balance)
                    if scene == "FIGHT"
                    else self.challenge(scene)
                )
                # The stage prompt may be in range on return. F2 is still the pass shortcut.
                if scene == "DOOR":
                    scene = "WORLD"
                continue
            require(scene in ROUTE, "CHECK_PROGRESS")
            if scene in ("TASKS_EARNED", "BOXES") and self.flow.current == "daily":
                self.advance("claimable")
            scene = self.step(ROUTE[scene])
            self.report(scene=scene, pending=None)
        raise LaunchError("LIMIT", "异环每日超出步骤预算")
