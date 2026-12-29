"""Run one frozen NTE cassette plan. Reconcile every souvenir before another entry."""

from apps.combo_library import NTE_COIN_168, Battle, select

from .agent import Routine, Step, require, settlement
from .city import CITY_AFTER
from .lineup import reviewed_portraits
from .session import TRACES
from .strategy import GALLERY, GALLERY_REFERENCE, gallery_compatible


def batches(balance):
    require(type(balance) is int and 40 <= balance <= 360, "CHECK_BALANCE")
    return [80] * (balance // 80) + [40] * ((balance % 80) // 40)


def can_return_to_book(d):
    """One retry of the interrupted first batch, with no payment ever submitted."""
    return (
        d.get("gallery_step") == "arena"
        and d.get("batch") == 1
        and d.get("spent") == 0
        and d.get("ledger") == []
        and not d.get("pending")
        and not d.get("claim_evidence")
        and not d.get("book_reentry")
        and d.get("active_hp") != "low"
        and d.get("target", {}).get("book_verified") is True
    )


class Gallery(Routine):
    def restore_before_repeat(self, scene):
        """A settled batch stays in the ledger across the free trip to the phone booth."""
        from .city import advance, check_party, locate_gallery
        from visual_processing.games.nte_city import gallery_vi

        d = self.port.s.state
        i = len(d["ledger"])
        require(
            not d.get("pending")
            and 0 < i < len(d["costs"])
            and d["ledger"][-1].get("screening") is not None
            and d["ledger"][-1]["after"] == d["balance"]
            and d["spent"] == sum(d["costs"][:i]),
            "GALLERY_LEDGER",
        )
        if scene == "GALLERY_REWARD":
            require(self.port.balance(scene) in (d["balance"], d["balance"] + 1), "CHECK_RECEIPT")
            scene = self.port.go("leave", (360, 465), "WORLD", "DOOR")
        if scene in ("WORLD", "DOOR"):
            scene = check_party(self.port, scene, recovery=True)
            self.report(gallery_step="return", restored_batch=i)
            scene = advance(
                self.port, "check_guide", "nte_guide", *CITY_AFTER["check_guide"], "TASKS_EARNED"
            )
        require(
            d.get("restored_batch") == i and d.get("party_hp", {}).get("status") == "full",
            "HEAL_UNCONFIRMED",
        )
        scene = locate_gallery(self.port, scene, d["target"], returning=True)
        require(scene == "GALLERY" and self.port.consensus(gallery_vi), "GALLERY_SCOPE")
        balance = self.port.balance(scene)
        require(
            type(balance) is int
            and balance in (d["balance"], d["balance"] + 1)
            and balance >= sum(d["costs"][i:]),
            "CHECK_RECEIPT",
        )
        self.advance("restored", balance=balance, scene=scene, gallery_step="return")

    def return_to_book(self, d):
        """The original plan and budget survive an arena timeout. Never infer a reward."""
        require(can_return_to_book(d), "GALLERY_LEDGER")
        balance = self.port.balance("GALLERY")
        require(
            type(balance) is int and balance == d["balance"] and batches(balance) == d["costs"],
            "CHECK_RECEIPT",
        )
        self.advance(
            "returned_to_book",
            gallery_step="book",
            scene="GALLERY",
            book_reentry={"batch": 1, "balance": balance},
        )

    def run_city(self):
        s = self.port.s
        d = s.state
        require(
            self.stage == GALLERY
            and self.plan.target
            and self.plan.target == d.get("target", {}).get("name")
            and gallery_compatible(d.get("package"))
            and self.plan.version == d["package"],
            "GALLERY_SCOPE",
        )
        require(
            type(d.get("activity")) is int
            and 0 <= d["activity"] <= 100
            and d.get("target", {}).get("book_verified"),
            "CHECK_GUIDE",
        )
        adapter = s.processor.prepare("nte")
        # Only the reference crops are shared. Each live lineup still has to match.
        portraits = reviewed_portraits(s.vision, TRACES, GALLERY_REFERENCE)
        require(portraits, "NO_PARTY")
        from .characters import EXTRA_PORTRAITS

        extras = {name: load() for name, load in EXTRA_PORTRAITS.items()}
        for v in (s.vision, adapter.model, adapter.arena):
            v.portraits = portraits
            v.extra_portraits = extras
            v.city = True
        from .lineup import bind_gallery_hud

        require(bind_gallery_hud((s.vision, adapter.model, adapter.arena), TRACES), "GALLERY_HUD")
        combo = select(Battle("nte", d["package"], *GALLERY, NTE_COIN_168, 1))
        s.vision.coin_combo = combo
        step = d.get("gallery_step", "book")
        # Only the first observation of a retained arena can be mid-fight.
        # resumed_from remains in the journal even after a fresh repeat.
        retained_arena = step == "arena" and bool(d.get("resumed_from"))
        if step == "book":
            self.begin_daily()
            self.advance("shortfall")
            self.advance("selected")
            if d.get("pending") == "refill":
                from .refill import reconcile_gallery

                self.advance("shortfall")
                reconcile_gallery(self.port, d, self.report)
                self.advance("reconciled")
            elif d.get("resumed_from") and not d.get("pending") and not d.get("spent"):
                # The old balance may have regenerated during a review. Close
                # an uncommitted selector and recount before planning any use.
                if s.observe(10, expected=("GALLERY", "RESERVE", "VIAL")) in ("RESERVE", "VIAL"):
                    self.port.go("cancel_supply", (324, 461), "GALLERY")
            else:
                s.observe(8, expected=("GALLERY",))
            before = self.port.balance("GALLERY")
            if type(before) is int and before < 200 and d["activity"] < 100:
                from .refill import refill

                self.advance("shortfall", gallery_step="book")
                before = refill(self.port, "GALLERY", 200, self.report)
                self.advance("reconciled")
            costs = batches(before)
            self.report(
                balance=before,
                costs=costs,
                team_binding=combo.metadata(),
                ledger=[],
                gallery_step=step,
            )
        else:
            require(
                step in ("arena", "pay", "receipt", "settled", "heal", "return", "daily"),
                "GALLERY_STEP",
            )
            if step == "daily":
                return self.finish_city()
            expected = {
                "arena": ("FIGHT", "VICTORY", "LOOT", "PAY"),
                "pay": ("PAY",),
                "receipt": ("GALLERY_REWARD",),
                "settled": ("GALLERY_REWARD",),
                "heal": ("WORLD", "DOOR", "GALLERY_REWARD"),
                "return": (
                    "WORLD",
                    "DOOR",
                    "GALLERY",
                    "INDEX",
                    "CITY_POINTS",
                    "TASKS_EARNED",
                    "DAILY_DONE",
                    "UNKNOWN_TARGET",
                    "RECOMMENDED",
                ),
            }
            self.flow.current = {
                "arena": "combat",
                "pay": "pay",
                "receipt": "pay",
                "settled": "drops",
                "heal": "heal",
                "return": "heal",
            }[step]
            self.report(node=self.flow.current)
            destinations = expected[step]
            if can_return_to_book(d):
                destinations += ("GALLERY",)
            if step == "settled" and d.get("ledger") and not d.get("pending"):
                destinations += ("DETAIL",)
            scene = s.observe(10, expected=destinations)
            if scene == "GALLERY" and step == "arena":
                self.return_to_book(d)
                step = "book"
            if step == "settled":
                if scene == "DETAIL":
                    # Never assign a card to a slot opened by a different controller.
                    # Return to the verified receipt and match each new slot afresh.
                    scene = self.port.go("dismiss_detail", (312, 398), "GALLERY_REWARD")
                observed = self.port.balance(scene)
                require(observed in (d["balance"], d["balance"] + 1), "CHECK_RECEIPT")
        costs = d["costs"]
        require(
            costs
            and all(type(x) is int and x in (40, 80) for x in costs)
            and (
                len(d["ledger"]) < len(costs)
                or (step == "settled" and len(d["ledger"]) == len(costs))
            )
            and [item["cost"] for item in d["ledger"]] == costs[: len(d["ledger"])]
            and d["spent"] == sum(costs[: len(d["ledger"])])
            and sum(costs) <= 360,
            "GALLERY_LEDGER",
        )
        while True:
            i = len(d["ledger"])
            if step in ("settled", "book", "heal", "return"):
                repeat = step == "settled"
                if step == "settled":
                    require(not d.get("pending") and i > 0, "CHECK_RECEIPT")
                    last = d["ledger"][-1]
                    if "screening" not in last:
                        batch = f"{last['trace']}#{last['frame']}"
                        checked = self.port.process_drops(self.plan, batch)
                        self.report(ledger=[*d["ledger"][:-1], dict(last, screening=checked)])
                        require(not d.get("pending"), "CHECK_MARK")
                        if checked["items"]:
                            # Recheck the same settlement after returning from the detail panel.
                            require(
                                self.port.balance("GALLERY_REWARD")
                                in (d["balance"], d["balance"] + 1),
                                "CHECK_RECEIPT",
                            )
                    if i == len(costs):
                        self.advance("checked", gallery_step="daily")
                        scene = self.port.go("leave", (360, 465), "WORLD", "DOOR")
                        return self.finish_city(scene)
                    if d.get("active_hp") == "low" or d.get("party_hp", {}).get("status") not in (
                        "ok",
                        "full",
                    ):
                        self.advance("low_health", gallery_step="heal")
                        step = "heal"
                    else:
                        self.advance("next_batch")
                if step in ("heal", "return"):
                    if (
                        step == "heal"
                        and d["spent"] >= 180
                        and not getattr(s.supervisor, "advisor", None)
                    ):
                        require(not d.get("pending"), "CHECK_RECEIPT")
                        self.advance(
                            "daily_only",
                            gallery_step="daily",
                            remaining_costs=costs[i:],
                            health_review="无外部恢复通道，停止续战，优先核实每日",
                        )
                        if scene == "GALLERY_REWARD":
                            scene = self.port.go("leave", (360, 465), "WORLD", "DOOR")
                        return self.finish_city(scene)
                    self.restore_before_repeat(scene)
                    repeat = False  # Back at the book, not on a receipt's repeat button.
                require(not d.get("pending") and d["balance"] >= costs[i], "GALLERY_LEDGER")
                self.report(
                    gallery_step="arena",
                    batch=i + 1,
                    party_hp={},
                    active_hp="unknown",
                    rotation_binding=None,
                    human_combo=None,
                )
                retained_arena = False
                scene = self.step(
                    Step(
                        "repeat" if repeat else "enter",
                        (596, 466) if repeat else (776, 493),
                        CITY_AFTER["enter"],
                    )
                )
                self.advance("authorized", action="fight", scene=scene)
                step = "arena"
            if step == "arena":
                from .battle import fight

                scene = fight(
                    s,
                    scene,
                    *self.stage,
                    resume=scene != "FIGHT",
                    on_scene=self.battle_scene,
                    retained_arena=retained_arena,
                )
                require(scene == "PAY", "NO_REWARD_DIALOG")
                if self.flow.current == "combat":
                    self.advance("cleared")
                self.advance("prompt", scene=scene, gallery_step="pay")
                step = "pay"
            cost = costs[i]
            if step == "pay":
                require(not d.get("pending") and d["balance"] >= cost, "GALLERY_LEDGER")
                self.report(
                    gallery_step="receipt",
                    claim_evidence=dict(trace=d["trace"], frame=s.pair[-1].frame_id),
                )
                scene = self.step(
                    Step(
                        f"claim_{cost}",
                        (632 if cost == 80 else 390, 350),
                        CITY_AFTER[f"claim_{cost}"],
                        True,
                    )
                )
            require(
                scene == "GALLERY_REWARD" and d.get("pending") == f"claim_{cost}", "CHECK_RECEIPT"
            )
            after = self.port.balance(scene)
            settlement(d["balance"], cost, "DOUBLE" if cost == 80 else "SINGLE", after)
            entry = dict(
                before=d["balance"],
                cost=cost,
                after=after,
                trace=d["trace"],
                frame=s.pair[-1].frame_id,
                health=d.get("active_hp", "unknown"),
                party_hp=d.get("party_hp", {}),
                rotation=d.get("rotation_binding"),
                decision=d.get("claim_evidence"),
            )
            self.advance(
                "new_items",
                ledger=d["ledger"] + [entry],
                balance=after,
                spent=d["spent"] + cost,
                gallery_step="settled",
                pending=None,
                scene=scene,
                unseen_drops="review",
            )
            step = "settled"

    def finish_city(self, scene=None):
        s = self.port.s
        self.flow.current = "daily"
        self.report(node="daily")
        from visual_processing.games.nte_city import field, for_image

        from .city import advance, pair

        if not scene:
            scene = s.observe(
                9,
                expected=(
                    "WORLD",
                    "DOOR",
                    "CITY_POINTS",
                    "BOXES",
                    "PRIZES",
                    "DAILY_DONE",
                    "PASS",
                    "TASKS_EARNED",
                    "TASKS_FINAL",
                    "PASS_DONE",
                    "PASS_RECEIPT",
                    "LEVEL_REWARDS",
                ),
            )
        if scene in ("WORLD", "DOOR") and s.state.get("boxes") == 5:
            scene = advance(self.port, "open_pass", "field_guide", "PASS", "LEVEL_REWARDS")
        if scene in ("WORLD", "DOOR"):
            scene = advance(
                self.port,
                "recheck",
                "nte_guide",
                "CITY_POINTS",
                "BOXES",
                "DAILY_DONE",
                "TASKS_EARNED",
            )
        if scene in ("CITY_POINTS", "TASKS_EARNED"):

            def earned(im):
                m = for_image(im)
                return (
                    field(m, (152, 315, 302, 345)) == "累计消耗180点本性像素"
                    and field(m, (182, 352, 273, 385)) == "180/180"
                    and field(m, (201, 404, 252, 426)) == "领取"
                )

            require(not s.state.get("pending") and pair(self.port, earned), "CHECK_CITY_POINTS")
            self.report(pending="collect_points")
            scene = advance(self.port, "collect_points", (229, 414), "BOXES", "DAILY_DONE")
        if scene in ("PRIZES", "BOXES"):
            self.advance("claimable")
        if scene == "BOXES":
            require(s.state.get("pending") in (None, "collect_points"), "CHECK_CITY_POINTS")
            self.report(pending="all_boxes", activity=100)
            scene = advance(self.port, "all_boxes", (823, 120), "PRIZES", "DAILY_DONE")
        if scene == "PRIZES":
            scene = advance(self.port, "dismiss", (480, 477), "DAILY_DONE")
        if scene == "DAILY_DONE":
            self.report(activity=100, boxes=5, pending=None, scene=scene)
            if self.flow.current == "boxes":
                self.advance("changed")
            self.advance("verified")
            scene = advance(self.port, "exit_guide", "escape", "WORLD", "DOOR")
            scene = advance(self.port, "open_pass", "field_guide", "PASS", "LEVEL_REWARDS")
        if scene in ("PASS", "LEVEL_REWARDS") and not s.state.get("pass_tasks"):
            require(s.state.get("boxes") == 5, "CHECK_CITY_POINTS")
            scene = advance(self.port, "pass_tasks", (54, 186), *CITY_AFTER["pass_tasks"])
        require(s.state.get("boxes") == 5 and s.state.get("activity") == 100, "CHECK_CITY_POINTS")
        self.flow.current = "pass"
        self.report(node="pass")
        if scene == "TASKS_FINAL":
            require(not s.state.get("pending"), "CHECK_CITY_PASS")
            rank = pair(self.port, lambda im: field(for_image(im), (178, 77, 227, 116)))
            require(rank and rank.isdecimal(), "CHECK_CITY_PASS")
            self.report(pending="claim_pass", pass_before=rank)
            scene = advance(self.port, "claim_pass", (835, 445), "PASS_DONE", "PASS_RECEIPT")
        if scene == "PASS_DONE" and s.state.get("pending") in (None, "claim_pass"):
            rank = pair(self.port, lambda im: field(for_image(im), (178, 77, 227, 116)))
            require(
                rank.isdigit() and int(rank) >= int(s.state.get("pass_before") or 0),
                "CHECK_CITY_PASS",
            )
            self.report(pending=None, pass_tasks=4, pass_after=rank)
            scene = advance(self.port, "pass_levels", (56, 124), "PASS", "LEVEL_REWARDS")
        if scene == "LEVEL_REWARDS":
            require(
                s.state.get("pass_tasks") == 4
                and not s.state.get("pending")
                and pair(self.port, lambda im: field(for_image(im), (178, 77, 227, 116)))
                == s.state.get("pass_after"),
                "CHECK_CITY_PASS",
            )
            self.report(pending="free_levels")
            scene = advance(self.port, "free_levels", (664, 445), *CITY_AFTER["free_levels"])
        if scene == "PASS_RECEIPT" and s.state.get("pending") == "claim_pass":
            scene = advance(self.port, "close_pass_receipt", (480, 479), "PASS_DONE")
            return self.finish_city(scene)
        if scene == "PASS_RECEIPT" and s.state.get("pending") == "free_levels":
            from visual_processing.games.nte_city import level_receipt_close

            button = pair(self.port, level_receipt_close)
            require(button, "CHECK_CITY_PASS")
            self.report(pass_receipt={"trace": s.state["trace"], "frame": s.pair[-1].frame_id})
            scene = advance(self.port, "close_levels", button, "PASS")
        require(scene == "PASS" and s.state.get("pass_tasks") == 4, "CHECK_CITY_PASS")

        def clear(im):
            m = for_image(im)
            return (
                field(m, (49, 17, 132, 42)) == "历练奖赏"
                and field(m, (159, 229, 266, 259)) == "常规猎人补给"
                and field(m, (774, 433, 904, 458)) == "解锁精锐猎人补给"
                and im[872:907, 1200:1460, :3].max() < 75
                and field(m, (178, 77, 227, 116)) == s.state.get("pass_after")
            )

        require(
            pair(self.port, clear) and (not s.state.get("pending") or s.state.get("pass_receipt")),
            "CHECK_CITY_PASS",
        )
        self.advance(
            "checked",
            scene=scene,
            pending=None,
            pass_rewards="verified",
            gallery_step="done",
            city_error=None,
            disposition="complete",
            city_phase="done",
        )
