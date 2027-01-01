"""One owned NTE session. Inputs use WGC evidence and the restricted controller."""

import time

from ext_intf import LaunchError
from visual_processing.games.resource import Counter

from .agent import require
from .battle import fight


def observe_return(session, timeout, expected):
    """The LA and its paired VP see the same exit scope, even outside city mode."""
    from visual_processing.games.nte_return import confirmed_cues, exit_scope

    session.state.pop("world_return", None)
    # Legacy combat replays supply their own queued result, without an input receipt.
    if not getattr(session, "guard", None) or getattr(session, "receipt", None) is None:
        return session.observe(timeout, expected=expected)
    intent, receipt = session.intent, session.receipt

    def current():
        return (
            session.receipt is receipt
            and session.intent == intent
            and session.guard
            and not session.state.get("pending")
        )

    with exit_scope(
        intent, session.last, receipt, expected, pending=not current(), still_current=current
    ) as evidence:
        scene = session.observe(timeout, expected=expected)
        cues = confirmed_cues(evidence, session.pair)
        if (
            cues
            and scene == "WORLD"
            and session.intent == intent
            and not session.state.get("pending")
        ):
            a, b = session.pair
            session.state["world_return"] = dict(
                **cues, session=a.session_id, confirmed_pair=[a.frame_id, b.frame_id]
            )
        return scene


class Live:
    def __init__(self, session, report):
        self.s = session
        self.report = report
        self.counter = Counter()
        self.on_battle_scene = None
        self.screening_plan = None

    def login(self, policy):
        from .nodes import TASKS

        # A brief world HUD can appear before the reconnect overlay.
        until = time.monotonic() + TASKS["login"].recovery.timeout
        last_seen = started = None
        last = None
        seen = set()
        blocked = False
        supervisor = getattr(self.s, "supervisor", None)
        fault = None
        extension = None
        recovery = None
        interventions = 0
        entry_sent = None
        while time.monotonic() < until:
            left = until - time.monotonic()
            monthly = "MONTHLY" in seen and "MONTHLY_RECEIPT" not in seen
            # Only loading the world needs the full cold-start allowance.
            try:
                budget = min(left, 24) if last in ("MONTHLY", "MONTHLY_RECEIPT") else left
                if recovery:
                    scene = self.s.observe(budget, recovery=recovery)
                else:
                    scene = self.s.observe(budget)
            except LaunchError as exc:
                if not supervisor or exc.code != "UNVERIFIED" or not self.s.observed:
                    raise
                if extension:
                    # A dismissed notice may expose another one. Never renew a
                    # wait, a refused input, or an unresolved monthly transaction.
                    delegated = extension.gate.delegation
                    if (
                        interventions >= 3
                        or monthly
                        or not delegated
                        or not delegated.used
                        or not delegated.completed
                    ):
                        raise
                    self.s.review = supervisor.window("login")
                extension = self.s.review
                if not monthly:
                    supervisor.context["direct_navigation"] = ["WORLD", "DOOR"]
                    extension.enable(self.s.controller, trace=self.s.trace)
                else:
                    supervisor.context["direct_navigation"] = []
                    extension.enable(trace=self.s.trace)
                if not extension.ask(
                    self.s.observed,
                    "timeout",
                    scene="UNKNOWN",
                    expected=("MONTHLY_RECEIPT", "WORLD", "DOOR")
                    if monthly
                    else ("ENTRY", "MONTHLY", "WORLD", "DOOR"),
                    detail=(
                        "仅查看月卡回执，禁止再领。"
                        if monthly
                        else "已在大世界或门口可直接 rejoin。额外的免费活动、公告遮罩可逐步关闭。不得重领月卡。"
                    ),
                    startup=not seen,
                    pending=monthly,
                    level="L3 / login",
                ):
                    if supervisor.disposition == "restart" and not seen and policy.restarts < 3:
                        policy.restarts += 1
                        policy.entered = policy.entry_retry = False
                        return "restart"
                    raise
                until = time.monotonic() + extension.duration
                interventions += 1
                recovery = extension
                self.s.entry_streak.clear()
                last = None
                continue
            if extension and not all(extension.fresh(f) for f in self.s.pair):
                continue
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
            if supervisor and scene == "RECONNECT":
                if fault is None:
                    from apps.incidents import begin

                    fault = begin(
                        supervisor.incidents,
                        "login",
                        self.s.observed,
                        scene,
                        "login",
                        "network",
                        startup=True,
                        action="等待自动重连",
                    )
                    supervisor.changed()
                fault["observed_s"] = round(elapsed, 2)
            reply = recovery.gate.result if recovery else {}
            direct = reply.get("choice") == "rejoin" and reply.get("scene") == scene
            # Consume the grant once. A control receipt does not prove world entry.
            recovery = None
            if scene in ("WORLD", "DOOR") and (elapsed >= 8 or direct):
                if supervisor:
                    supervisor.confirm(self.s.observed, scene, "world")
                    supervisor.changed()
                return "ready"
            # Frame streaks reset during slow L3 reads. Only a fresh verified
            # entry pair can renew the single allowed non-transactional click.
            confirmed = (
                scene == "ENTRY"
                and entry_sent is not None
                and not seen
                and (direct or now - entry_sent >= 8)
                and self.s.state.get("prompt", {}).get("frame") == self.s.observed.frame_id
                and self.s.state["prompt"].get("accepted") is True
                and self.s.state["prompt"].get("scene") == "ENTRY"
            )
            decision = policy.decide(
                scene, owned=True, seconds=elapsed, pending=monthly, entry_confirmed=confirmed
            )
            if decision == "restart":
                if fault:
                    fault.update(action="登录重启", attempts=policy.restarts)
                    supervisor.changed()
                return decision
            if decision == "review" and supervisor and fault and not extension:
                extension = self.s.review
                if extension.ask(
                    self.s.observed,
                    "network",
                    scene=scene,
                    incident=fault,
                    attempts=policy.restarts,
                    startup=True,
                    pending=monthly,
                    expected=("WORLD", "DOOR"),
                    level="L3 / login",
                ):
                    until = time.monotonic() + extension.duration
                    self.s.entry_streak.clear()
                    last = None
                    continue
            require(decision != "review", "RECONNECT_LIMIT")
            if decision == "enter":
                if supervisor and policy.entry_retry:
                    from apps.incidents import begin

                    begin(
                        supervisor.incidents,
                        "login",
                        self.s.observed,
                        scene,
                        "retry",
                        "entry_stalled",
                        startup=True,
                        attempts=1,
                        action="重新确认入口",
                    )
                    supervisor.changed()
                try:
                    self.s.submit("login", (480, 466))
                    entry_sent = time.monotonic()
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
        # The four portraits are still visible at the door, before opening
        # the book or authorizing a challenge. Never learn a lead on the fly.
        if step.name == "open_book" and not self.trial_active:
            from .agent import STAGE
            from .lineup import coin_lineup
            from .session import TRACES

            s = self.s
            if tuple(s.state.get("stage") or ()) == STAGE:
                images = [f.pixels for f in s.pair]
                require(
                    len(images) == 2 and all(s.vision.read(im) == "DOOR" for im in images),
                    "CHECK_DOOR",
                )
                if not all(s.vision.team(im) for im in images):
                    binding = coin_lineup(s.vision, TRACES, images, s.state["package"], STAGE)
                    require(binding is not None, "NO_PARTY")
                    combo, portraits = binding
                    adapter = s.processor.prepare("nte")
                    for model in (s.vision, adapter.model, adapter.arena):
                        model.portraits = portraits
                    s.vision.coin_combo = combo
                    self.report(team_verified=combo.metadata())
        self.s.submit(step.name, step.move)
        if step.name == "leave":
            return observe_return(self.s, 120, step.after)
        return self.s.observe(
            120 if step.name in ("teleport", "enter", "repeat") else 25,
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

    @property
    def trial_active(self):
        return getattr(self.s.vision, "coin_trial", None) is not None

    def review_trial(self, scene, balance, remaining):
        """No further entries on the trial team without a reviewed first receipt."""
        s = self.s
        require(scene == "DOUBLE" and balance >= remaining, "TRIAL_RESULT")
        frame = s.pair[-1]
        answer = s.supervisor.advisor.review(
            "nte",
            "pay",
            "unknown",
            1,
            1,
            frame,
            control={
                "episode": frame.session_id,
                "state": "pay.DOUBLE",
                "observed": scene,
                "allowed": ["recover", "abort", "hold"],
                "targets": {"recover": [scene]},
                "detail": f"新编队试用首场已通关且扣费核实，余量{balance}。是否允许原队伍按原计划再刷80+40？",
            },
        )
        self.report(team_review=answer)
        require(
            answer and answer["choice"] == "recover" and answer["scene"] == scene, "TRIAL_REVIEW"
        )
        require(
            s.observe(10, expected=(scene,)) == scene and self.balance(scene) == balance,
            "TRIAL_CHANGED",
        )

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
            # The illustration changes each season. The title, caption and
            # all seven reward labels can still agree on the two new frames.
            from visual_processing.games.menu_ocr import for_image
            from visual_processing.games.nte_menu import sign_in

            if len(self.s.pair) == 2 and all(
                sign_in(for_image(f.pixels)).get("signin_tiles") == ["已领取"] * 7
                for f in self.s.pair
            ):
                return self.leave_event("seven_claimed")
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
        if status == "review_event" and getattr(self.s, "pair", None):
            from apps.learning import unfamiliar_gift

            unfamiliar_gift(self.s.pair[-1])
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
        from apps.terra import decision_window

        self.plan_evidence = {}
        advisor = getattr(getattr(self.s, "supervisor", None), "advisor", None)
        if result and getattr(advisor, "provider_name", None) == "Claude" and self.s.pair:
            frame = self.s.pair[-1]
            self.plan_evidence = {"frame": frame, "frames": decision_window(frame)}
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
        from dataclasses import replace
        from apps import gear_research
        from .strategy import GALLERY, TAPES, evaluate, screen_scope

        vision = self.s.vision
        require(plan.key in TAPES and batch, "NOT_CASSETTE_STAGE")
        gallery = plan.key == GALLERY
        result_scene = "GALLERY_REWARD" if gallery else "DROPS"
        advisor = getattr(getattr(self.s, "supervisor", None), "advisor", None)
        research = gear_research.enabled(advisor, "nte")
        original = plan
        cached = getattr(self, "screening_plan", None)
        if cached and cached[0] == original:
            plan = cached[1]
        policy = (plan.advice or {}).get("cards")
        if not policy and not research:
            self.report(last_batch=batch, visible_drops=[], unseen_drops="review")
            return {"status": "missing_policy", "items": []}
        if (
            not self.s.pair
            or len(self.s.pair) != 2
            or not all(vision.read(f.pixels) == result_scene for f in self.s.pair)
        ):
            self.report(last_batch=batch, visible_drops=[], unseen_drops="review")
            return {"status": "unverified_receipt", "items": []}
        a, b = (vision.drops(f.pixels) for f in self.s.pair)
        if a != b:
            self.report(last_batch=batch, visible_drops=[], unseen_drops="review")
            return {"status": "unstable_slots", "items": []}
        slots = a
        results = []
        for x, name in slots:
            if not all(slots == vision.drops(f.pixels) for f in self.s.pair):
                self.report(last_batch=batch, visible_drops=results, unseen_drops="review")
                return {"status": "changed_slots", "items": results}
            if gallery:
                from visual_processing.games.nte_cards import gallery_emblem

                emblems = [gallery_emblem(f.pixels, x) for f in self.s.pair]
                name = emblems[0] if emblems[0] == emblems[1] else None
            self.go("detail", (x, 264), "DETAIL")
            a, b = (vision.cassette(f.pixels) for f in self.s.pair)
            # For a gallery the rim only identifies a possible S cassette.
            # Both detail frames must agree on the actual set and all affixes.
            item = b if a and a == b and (gallery or b["set"] == name) else {}
            # Only unopened slots in a fresh settlement, never the inventory.
            record = dict(new=True, batch=batch, equipped=False)
            record.update(item)
            record["id"] = f"{batch}-{x}"
            conflict = gallery and item and any(vote and vote != item["set"] for vote in emblems)
            if research and item and not conflict and not self.s.state.get("pending"):
                farm = gear_research.card_offer(plan, record, batch)
                if farm:
                    rules = dict((plan.advice or {}).get("cards", {}))
                    ledger = self.s.state.setdefault("gear_lookups", {})
                    anchor = self.s.pair[-1]
                    if gear_research.lookup(
                        advisor,
                        "nte",
                        farm,
                        rules,
                        ledger,
                        lambda: self.report(gear_lookups=ledger),
                        current=lambda: (
                            not self.s.state.get("pending") and self.s.pair[-1] is anchor
                        ),
                    ):
                        cutoff = time.perf_counter_ns()
                        require(
                            self.s.observe(8, expected=("DETAIL",)) == "DETAIL"
                            and self.s.pair
                            and len(self.s.pair) == 2
                            and all(
                                f.session_id == anchor.session_id and f.captured_ns > cutoff
                                for f in self.s.pair
                            )
                            and self.consensus(vision.cassette) == item
                            and not self.s.state.get("pending"),
                            "CHECK_CASSETTE_AFTER_LOOKUP",
                        )
                        if rules:
                            plan = replace(plan, advice=dict(plan.advice or {}, cards=rules))
                            self.screening_plan = original, plan
            action, reason = evaluate(plan, record, batch)
            if conflict:
                action, reason = "review", "结算图标与详情套装冲突"
            if action == "review" and reason not in (
                "副属性达标，异主保留",
                "外部暂留条件",
                "主属性匹配且两条有效，保留",
            ):
                from apps.learning import skipped_item

                skipped_item("drops", self.s.pair[-1], "DETAIL", reason, record.get("set"))
            row = dict(
                item=record,
                decision=action,
                reason=reason,
                slot=x,
                grid_set=name,
                frames=[getattr(f, "frame_id", None) for f in self.s.pair],
                mark_after=record.get("mark"),
                mark_verified=False,
            )
            if action in ("lock", "discard"):
                row["mark_after"] = None
                self.report(
                    pending=action,
                    drop=record,
                    last_batch=batch,
                    visible_drops=list(results) + [row],
                )
                self.go(action, (592 if action == "lock" else 557, 122), "MARK_CHANGED")
                updated = self.consensus(vision.cassette)
                require(updated == dict(item, mark=action), "CHECK_MARK")
                row.update(
                    mark_after=updated["mark"],
                    mark_verified=True,
                    receipt_frames=[getattr(f, "frame_id", None) for f in self.s.pair],
                )
            results.append(row)
            self.report(pending=None, last_batch=batch, visible_drops=list(results))
            self.go("dismiss_detail", (312, 398), result_scene)
        self.report(last_batch=batch, visible_drops=results, unseen_drops="review")
        return {
            "status": "visible_only" if results else "no_verified_slots",
            "coverage": screen_scope(plan),
            "items": results,
        }
