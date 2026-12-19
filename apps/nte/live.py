"""One owned NTE session. Inputs use WGC evidence and the restricted controller."""

import time

from ext_intf import LaunchError
from visual_processing.games.resource import Counter

from .agent import require
from .battle import fight


class Live:
    def __init__(self, session, report):
        self.s = session
        self.report = report
        self.counter = Counter()
        self.on_battle_scene = None

    def login(self, policy):
        from .nodes import TASKS

        # A brief world HUD can appear before the reconnect overlay.
        until = time.monotonic() + TASKS["login"].recovery.timeout
        last_seen = started = None
        last = None
        seen = set()
        blocked = False
        while time.monotonic() < until:
            left = until - time.monotonic()
            # Only loading the world needs the full cold-start allowance.
            scene = self.s.observe(
                min(left, 24) if last in ("MONTHLY", "MONTHLY_RECEIPT") else left
            )
            now = time.monotonic()
            if now >= until:
                break
            if last_seen is not None and now - last_seen > 3:
                # Gaps don't prove a continuous world HUD or 60 s of reconnect.
                last = None
            last_seen = now
            if last != scene:
                last, started = scene, now
                self.report(scene=scene, observed_at=time.time())
            elapsed = min(now - started, self.s.entry_streak.seconds)
            if scene in ("WORLD", "DOOR") and elapsed >= 8:
                return "ready"
            decision = policy.decide(scene, owned=True, seconds=elapsed)
            if decision == "restart":
                return decision
            require(decision != "review", "RECONNECT_LIMIT")
            if decision == "enter":
                try:
                    self.s.submit("login", (480, 466))
                except LaunchError as exc:
                    # A covered point is refused before input. Re-read it only once.
                    if exc.code != "POINT_BLOCKED" or blocked:
                        raise
                    blocked = True
                    policy.entered = False
                    self.s.trace = None
                    time.sleep(2)
            elif scene in ("MONTHLY", "MONTHLY_RECEIPT") and scene not in seen:
                seen.add(scene)
                self.s.submit(
                    "monthly" if scene == "MONTHLY" else "dismiss",
                    (480, 487 if scene == "MONTHLY" else 475),
                )
        raise LaunchError("LOGIN_TIMEOUT", "登录画面未稳定")

    def perform(self, step):
        self.s.submit(step.name, step.move)
        return self.s.observe(
            120 if step.name in ("teleport", "enter", "repeat", "leave") else 25,
            expected=step.after,
            opening=step.name in ("enter", "repeat"),
        )

    def balance(self, scene):
        for attempt in range(3):
            value = self.s.vision.balance(self.counter, scene, [f.pixels for f in self.s.pair])
            gate = getattr(self.s, "gate", None)
            if type(value) is int and (not gate or value == gate.last.facts.get("energy")):
                return value
            if not gate or attempt == 2:
                return None
            self.report(recheck="energy", attempt=attempt + 1)
            require(self.s.observe(8, expected=(scene,)) == scene, "CHECK_BALANCE")

    def battle(self, stage, level):
        return fight(self.s, "FIGHT", stage, level, on_scene=self.on_battle_scene)

    def go(self, name, move, *after):
        from .agent import Step

        result = self.perform(Step(name, move, after))
        require(result in after, "CHECK_" + name.upper())
        return result

    def consensus(self, reader):
        a, b = [reader(f.pixels) for f in self.s.pair]
        require(a == b, "CONFLICTING_FRAMES")
        return b

    def signin(self):
        import asyncio

        from visual_processing import WindowsOCR
        from visual_processing.games.nte_event import daily_gift

        self.go("phone", "escape", "PHONE")
        scene = self.go("event", (774, 233), "GIFTS_DONE", "EVENT_UNKNOWN")
        status = "seven_claimed" if scene == "GIFTS_DONE" else "review_event"
        if scene == "EVENT_UNKNOWN":
            ocr = WindowsOCR()
            first, second = [asyncio.run(daily_gift(f.pixels, ocr)) for f in self.s.pair]
            if first and first == second:
                self.report(pending="claim_signin", gift=first)
                scene = self.go(
                    "claim_signin", first["button"], "GIFT_RECEIPT", "GIFTS_DONE", "EVENT_UNKNOWN"
                )
                return self.finish_gift(scene, first["day"])
        self.leave_event(status)

    def finish_gift(self, scene, day):
        """Never repeat the claim. Close its receipt and re-read the same tile."""
        import asyncio

        from visual_processing import WindowsOCR
        from visual_processing.games.nte_event import claimed_gift

        if scene == "GIFT_RECEIPT":
            require(all(self.s.prompt(f, scene) for f in self.s.pair), "GIFT_PROMPT")
            self.report(gift_receipt=True, pending=None)
            scene = self.go("dismiss_signin", (480, 475), "EVENT_UNKNOWN", "GIFTS_DONE")
        ocr = WindowsOCR()
        confirmed = scene == "GIFTS_DONE" or all(
            asyncio.run(claimed_gift(f.pixels, ocr, day)) for f in self.s.pair
        )
        require(confirmed or self.s.state.get("gift_receipt"), "GIFT_NOT_CONFIRMED")
        status = (
            "seven_claimed"
            if scene == "GIFTS_DONE"
            else "today_claimed"
            if confirmed
            else "review_event"
        )
        self.leave_event(status)

    def leave_event(self, status):
        self.report(signin=status, pending=None)
        self.go("close_event", "escape", "PHONE")
        self.go("close_phone", "escape", "WORLD", "DOOR")

    def verify_daily(self):
        self.go("close_pass", "escape", "WORLD", "DOOR")
        self.go("guide", "nte_guide", "INDEX", "DAILY_DONE")
        if self.s.vision.read(self.s.pair[-1].pixels) != "DAILY_DONE":
            self.go("verify", (54, 165), "DAILY_DONE")

    def read_target(self):

        first = self.go("target_tab", (54, 235), "TARGET", "TOTAL", "UNKNOWN_TARGET")
        if first == "UNKNOWN_TARGET":
            import asyncio

            from visual_processing.games.nte_growth import guide_target

            from .strategy import SOURCE

            a, b = [asyncio.run(guide_target(f.pixels)) for f in self.s.pair]
            # A name alone cannot authorize a material or equipment route.
            return {"name": a, "source": SOURCE, "verified": False} if a and a == b else {}
        if first == "TARGET":
            self.go("summary", (870, 204), "TOTAL")
        totals = self.consensus(lambda im: self.s.vision.totals(self.counter, im))
        return self.target_from_totals(totals)

    @staticmethod
    def target_from_totals(totals):
        from .strategy import LIGHT, SOURCE, TARGET

        if not totals or not totals[1]:
            return {}
        shadow, olive, seed = totals
        return {
            "source": SOURCE,
            "name": TARGET,
            "set": LIGHT,
            "verified": True,
            "materials": {"晦暗掠影": shadow, "橄榄枝": olive, "空心花籽": seed},
            "olive_missing": max(0, olive[1] - olive[0]),
        }

    def snapshot(self):
        self.go("guide", "nte_guide", "INDEX", "DAILY_DONE", "LOGIN_TASK", "DAILY20")
        result = self.read_target()
        self.go("close_target", "escape", "WORLD", "DOOR")
        return result

    def travel(self, plan):
        from .strategy import DOVE

        current = self.read_target()
        require(current.get("name") == plan.target, "TARGET_CHANGED")
        if plan.key == DOVE:
            require(current.get("olive_missing", 0) > 0, "NO_SHORTAGE")
            self.go("olive", (808, 168), "OLIVE")
            return self.go("teleport", (575, 392), "DOVE")
        self.go("tape", (705, 399), "TAPE")
        return self.go("teleport", (579, 431), "CLOCK")

    def process_drops(self, plan, batch):
        from .strategy import grade

        vision = self.s.vision
        slots = self.consensus(vision.drops)
        results = []
        for x, name in slots:
            require(slots == self.consensus(vision.drops), "REWARDS_CHANGED")
            self.go("detail", (x, 264), "DETAIL")
            item = self.consensus(vision.cassette)
            require(item and item["set"] == name, "DROP_MISMATCH")
            # Only unopened slots in a fresh settlement, never the inventory.
            record = dict(item, id=f"{batch}-{x}", new=True, batch=batch, equipped=False)
            action = grade(plan, record, batch)
            if action in ("lock", "discard"):
                self.report(pending=action, drop=record)
                self.go(action, (592 if action == "lock" else 557, 122), "MARK_CHANGED")
                updated = self.consensus(vision.cassette)
                require(updated == dict(item, mark=action), "CHECK_MARK")
                self.report(pending=None)
            results.append({"item": record, "decision": action})
            self.go("dismiss_detail", (312, 398), "DROPS")
        self.report(last_batch=batch, visible_drops=results, unseen_drops="review")
