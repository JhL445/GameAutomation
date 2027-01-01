"""Live adapter for the supervised route. The game process stays owned by the sweep."""

import itertools
import os
import time

from apps.agent_recovery import source
from apps.ext_control import unchanged
from apps.field_routine import Review
from apps.genshin.daily import HEAL, Daily, number, reuse_selection
from apps.genshin.expedition import ACTIONS as EXPEDITION_ACTIONS, Expedition
from apps.genshin.stability import focus_scope, interrupted_attack
from visual_processing.games import genshin_navigation as nav
from apps.genshin.domain import (
    Rotation,
    SeekGuide,
    entry_handoff,
    entry_pair,
    near_tree_receipt,
    paired,
)
from apps.genshin.growth import TrainingStore
from apps.genshin.supervision import Entry
from apps.genshin.vision_policy import COMBAT, SEEK
from apps.tracking import TrackingController
from apps.growth import atomic
from apps.incidents import reference
from apps.recovery import Supervisor
from apps.sweep_routes import travel
from dataset_paths import DATASET
from ext_intf import FrameCapture, LaunchError, WindowManager, load_profile
from ext_intf.control import FIELD_COMBAT, PULSED, Command, InputController
from ext_intf.reference import model_view, target_matches
from visual_processing.demonstration import Trace
from visual_processing.games.genshin import Genshin
from visual_processing.games.genshin_domain import (
    domain_start,
    party_health,
    settlement,
    tree_panel,
)
from visual_processing.games.genshin_rewards import (
    agree,
    guild,
    handbook_link,
    pass_page,
)


def enabled(advisor):
    return (
        getattr(advisor, "provider_name", None) == "Claude"
        and getattr(advisor, "bound_game", None) == "genshin"
        and getattr(advisor, "mode", None) == "live"
        and getattr(getattr(advisor, "cfg", None), "tool_access", None) == "full"
    )


def matches(d, pair):
    return d.trigger_pixels is not None and all(
        d.identity == source(f) and unchanged(d.trigger_pixels, f.pixels, {"op": "escape"})
        for f in pair
    )


def guide_page(pair, target, probe, anchors):
    """Return the specific read-only guide page, never a generic Esc proposal."""
    from visual_processing.games.genshin_training import observe

    for key in ("DETAIL", "LIST", "PAIMON"):
        if key == "DETAIL" and not target:
            continue
        a, b = (observe(f.pixels, key, probe, anchors, target) for f in pair)
        if a and a == b and (key != "LIST" or not target or a["name"] == target):
            return key
    return None


def world_menu(node):
    """A recognized field HUD can reopen a menu, never settle a reward ledger."""
    return {"signin": "genshin_events", "daily": "field_guide", "pass": "genshin_pass"}.get(node)


def valid_exit(node, reply, expected):
    if reply.get("choice") != "rejoin" or reply.get("scene") not in expected:
        return False
    scene, reason = reply["scene"], reply["reason"]
    if scene == "NEED_RESIN":
        return number(reason, "进度", 120) is not None
    if scene == "TREE":
        return number(reason, "树脂", 200) is not None and number(reason, "费用", 40) in (20, 40)
    if scene == "LOOT":
        return number(reason, "树脂", 200) is not None
    if node == "plan":
        return all(
            any(k + sep in reason.replace(" ", "") for sep in ("=", "：", ":"))
            for k in ("角色", "副本")
        )
    return node != "pay"


def wait_for_combat_hud(state, misses, captured_ns, burst_until):
    """Only a sent burst extends the observation window. Never mask a known scene."""
    if state == "UNKNOWN" and captured_ns < burst_until:
        return "BURST_TRANSITION"
    if state in ("UNKNOWN", "TRANSITION") and misses < 4:
        return state


def combat_scene(model, pair):
    """A party-slot read is optional. Overlay evidence outranks the HUD behind it."""
    from visual_processing.games.genshin_menu import revive_prompt

    images = [f.pixels for f in pair]
    if any(revive_prompt(im) for im in images):
        return "DOWN" if all(revive_prompt(im) for im in images) else "TRANSITION"
    if any(model.match(im, "ABORT", 0.85) for im in images):
        return "PAUSED"
    if all(model.match(im, "CLEAR", 0.78) or model.after_clear(im) for im in images):
        return "CLEAR"
    if all(
        (model.match(im, "START") and model.match(im, "INSIDE", 0.72)) or domain_start(im, model)
        for im in images
    ):
        return "START"
    if all(model.match(im, "TIMER", 0.69) for im in images) and any(
        model.fighting(im) for im in images
    ):
        return "FIGHT"
    return "UNKNOWN"


def recovery_scene(model, probe, pair):
    """A timed-out failed domain can return to the world while the run is held."""
    state = combat_scene(model, pair)
    if state == "DOWN":
        return state
    if state == "UNKNOWN" and all(probe.match(f.pixels, "WORLD") for f in pair):
        return "WORLD"
    return None


class Session:
    def __init__(self, profile, owner, folder, supervisor, report, guard, save):
        from scripts.probe_genshin_handbook import HandbookProbe

        self.profile, self.owner, self.folder = profile, owner, folder
        self.s, self.r, self.guard, self.save = supervisor, report, guard, save
        self.model = Genshin()
        self.model.load_entry(DATASET / "genshin" / "field-calibration")
        self.probe = HandbookProbe(report["version"], self.model)
        self.anchors = None
        self.index = itertools.count()
        self.after = 0
        self.tree_offer = None
        self.domain = None
        self.calls = 0
        self.preference = None

    def trace(self, node):
        path = self.folder / f"{next(self.index):03}-{node}"
        self.r["segment"] = path.name
        return Trace(path, "genshin", source="local", version=self.r["version"])

    def login(self):
        from .practice_return import PracticeReturn, enabled

        entry = Entry(self.s, lambda: self.trace("login"))
        if enabled(self.r):
            entry.practice_return = PracticeReturn(self)
        travel(
            self.profile,
            self.owner,
            self.probe.identify,
            ("genshin", "WORLD"),
            self.guard,
            timeout=170,
            entry=entry,
        )

    def training(self, store):
        from scripts.probe_genshin_training import inspect, update_training
        from visual_processing.games.training import Training

        old = store.view().get("snapshot", {})
        r = self.r
        r.update(node="plan", target=old.get("name"), target_verified=False)
        self.save()
        directory = self.folder / "training"
        observed = {
            "owner": self.owner,
            "verified": {},
            "version": r["version"],
            "login": "world_confirmed",
        }
        try:
            self.anchors = Training()
            evidence = inspect(
                self.profile, self.owner, self.probe, self.anchors, observed, directory, self.guard
            )
            observed["node"] = "done"
            data = update_training(
                directory, observed, store, self.s.advisor, evidence, preference=self.preference
            )
            advice = data.get("advice") or {}
            from apps.gear_advice import artifacts

            suggestion = data["suggestion"]
            fallback = suggestion["stage"] if suggestion.get("kind") == "artifact" else None
            r["screening"] = dict(
                target=data["name"],
                stage=advice.get("artifact") or fallback,
                schema=artifacts(data),
                source=data["origin"],
                rules=advice.get("artifacts", {}),
            )
            r.update(
                target=data["name"],
                recommendation=data["suggestion"],
                target_verified=True,
                strategy_source=data["origin"],
            )
        except (ValueError, LaunchError) as exc:
            if isinstance(exc, LaunchError) and exc.code != "UNVERIFIED":
                raise
            r["review"].append("guide:" + str(exc)[:100])
            store.failed("指南未核实，转现场接管")
            # Do not overwrite the last verified Monitor entry with an uncertain read.
            r["target"] = observed.get("target")
            r["target_verified"] = bool(r["target"])
        finally:
            atomic(directory / "review.json", observed)
            self.save()

    def resume_focus(self, cam, ctrl):
        """Restore only the retained instance. Discard all pre-activation observations."""
        from visual_processing.games.training import Training

        trace = self.trace("resume")
        first = self.frame(cam, require_focus=False)
        trace.record(first)
        if first.window.is_foreground:
            return
        self.guard()
        try:
            ctrl.request_foreground(first, via_helper=True)
            return
        except LaunchError as exc:
            if exc.code != "NOT_FOREGROUND":
                raise
        trace.append("focus_denied", reason="NOT_FOREGROUND")
        self.anchors = Training()
        pair = [self.frame(cam, require_focus=False) for _ in range(2)]
        a, b = pair
        for item in pair:
            trace.record(item)
        if b.window.is_foreground:
            return
        if (
            source(a) != source(b)
            or a.frame_id + 1 != b.frame_id
            or not 0 < b.captured_ns - a.captured_ns < 1_300_000_000
            or not self.r.get("target_verified")
            or guide_page(pair, self.r["target"], self.probe, self.anchors)
            not in ("LIST", "DETAIL")
        ):
            raise Review("unverified_guide_focus")
        self.guard()
        ctrl.activate_genshin_guide(b)
        focused = self.frame(cam)
        trace.record(focused)
        trace.append("focus_verified", frame_id=focused.frame_id)

    def frame(self, cam, *, require_focus=True):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            self.guard()
            try:
                f = cam.read()
            except LaunchError as exc:
                if exc.code in ("FRAME_TIMEOUT", "DISPLAY_RECOVERING", "WINDOW_MOVING"):
                    continue
                raise
            w = f.window
            if (
                f.origin != "WGC"
                or w.game != "genshin"
                or w.is_minimized
                or (w.pid, w.hwnd, w.process_started) != self.owner
                or not model_view(f)
                or not target_matches(w, self.profile.monitor)
                or w.window_mode != "fullscreen_like"
            ):
                raise LaunchError("UNSAFE_WINDOW", "原神窗口或焦点变化")
            if require_focus:
                if getattr(self, "focus", None) and not self.focus.admit(f):
                    continue
                if not w.is_foreground:
                    raise LaunchError("UNSAFE_WINDOW", "原神窗口或焦点变化")
            if f.input_ready and f.captured_ns > self.after:
                return f
        raise Review("capture_timeout")

    def pair(self, cam, review=None):
        previous = None
        for _ in range(32):
            f = self.frame(cam)
            if review and not review.admit(f):
                previous = None
                continue
            if (
                previous
                and source(previous) == source(f)
                and previous.frame_id + 1 == f.frame_id
                and 0 < f.captured_ns - previous.captured_ns < 1_300_000_000
            ):
                return previous, f
            previous = f
        raise Review("missing_fresh_pair")

    def step(self, node, expected, detail):
        fighting = node == "combat"
        # A single VI source must outlive movement and the subsequent prompt.
        # A handoff to another camera would invalidate the same-session pair.
        mobile = node in ("seek", "entry") or (node == "daily" and "DAILY_DONE" in expected)
        with (
            FrameCapture(
                self.profile,
                reference_1080=True,
                shared=True,
                realtime=fighting or mobile,
                fps=COMBAT.fps if fighting else SEEK.fps if mobile else 4,
            ) as cam,
            InputController(self.profile, allow_elevation=True) as ctrl,
            focus_scope(self, ctrl, node in ("entry", "combat", "seek", "revive")),
        ):
            return self.follow(cam, ctrl, node, expected, detail)

    def follow(self, cam, ctrl, node, expected, detail):
        last = None
        misses = 0
        opened = set()
        steps = 0
        combat_deadline = None
        burst_until = 0
        if node == "entry" and not detail.get("repeat"):
            self.domain = None
            self.r.pop("domain_verified", None)
        if node == "combat":
            self.r.pop("rotation", None)
        moves = Rotation(self.r["version"], self.domain)
        roster_misses = opener_misses = 0
        grouped = False
        deferred = 0
        from apps.executor_repair import RecoveryLane
        from apps.repair_sites import commission

        repair = RecoveryLane("genshin")
        guild_route = node == "daily" and self.r.get("pending") == "commission"
        count = self.r.get("exchange_count") if guild_route else None
        waits = scans = 0
        combat_misses = 0
        starts = 0
        tree_attempts = 0
        seek_guide = SeekGuide()
        from apps.genshin.tree_tracking import TreeRunner

        tracker = TrackingController("genshin")
        tree = TreeRunner(self.model, tracker, self.r) if node == "seek" else None
        team_wait = 0
        loading_checks = healing_checks = key_back = gate_waits = 0
        crossed_key = False
        rereads = 0
        from apps.state_watch import ActionProgress

        movement = ActionProgress()
        signin_calls = 0
        expedition = Expedition(self.r) if node == "expedition" else None
        # Keep the movement allowance independent of an active external handoff.
        guided = node == "seek" and detail.get("resume_clear", False)
        near_tree = False
        limit = (
            180
            if node == "combat"
            else 60
            if node == "seek"
            else 42
            if node in ("daily", "entry")
            else 24
        )
        for tick in range(limit + (6 if node == "seek" else 0)):
            # Reserve one final bounded verification window, never another
            # spending attempt, after a delivered near-target correction.
            if tick == limit and (not near_tree or self.r.get("pending")):
                break
            if tick < limit:
                near_tree = False
            pair = tree.observe(self, cam) if tree else self.pair(cam)
            f = pair[-1]
            trace = self.trace(node)
            self.r.update(node=node, frame=reference(f, node))
            if (
                node in ("entry", "revive", "daily", "world")
                and loading_checks < 10
                and all(nav.loading(i.pixels) for i in pair)
            ):
                loading_checks += 1
                self.after = f.captured_ns + 780_000_000
                trace.record(f)
                trace.append("observe", scene="LOADING", attempt=loading_checks)
                continue
            if node == "pay" and (
                self.tree_offer is None
                or not all(
                    unchanged(self.tree_offer, item.pixels, {"op": "escape"}) for item in pair
                )
            ):
                trace.record(pair[0])
                trace.record(f)
                trace.append("blocked", node=node, reason="payment_view_changed")
                raise Review("payment_view_changed")
            world = all(self.probe.match(i.pixels, "WORLD") for i in pair)
            if node == "world" and world:
                return self.exit(trace, pair, "WORLD", "world_hud")
            op = None
            box = None
            delay = None
            basis = "WORLD" if world else node.upper()
            if world:
                op = world_menu(node)
            if (
                node in ("signin", "daily")
                and not world
                and self.r.get("target_verified")
                and not ({"genshin_events", "field_guide"} & opened)
            ):
                if self.anchors is None:
                    from visual_processing.games.training import Training

                    self.anchors = Training()
                page = guide_page(pair, self.r.get("target"), self.probe, self.anchors)
                if page:
                    op, basis = "escape", page
            if node == "daily" and not world and not op:
                facts = [self.probe.daily(i.pixels) for i in pair]
                v = facts[0]
                if v == facts[1] and not v["issues"]:
                    if (
                        v.get("commission_rewards") == 4
                        and v.get("bonus_claimed") is True
                        and "DAILY_DONE" in expected
                    ):
                        if self.r.get("pending") == "commission":
                            self.r["pending"] = None
                        return self.exit(trace, pair, "DAILY_DONE", "4/4 + 今日奖励已领取")
                    if (
                        not self.r.get("pending")
                        and v.get("claimable") is False
                        and v.get("resin_progress") == 0
                        and v.get("commission_rewards") == 0
                        and "NEED_RESIN" in expected
                    ):
                        return self.exit(trace, pair, "NEED_RESIN", "进度=0，0/4")
                link = agree(*(handbook_link(i.pixels, v) for i, v in zip(pair, facts)))
                if link and "GUILD_LINK" not in opened and not self.r.get("pending"):
                    count = link.value
                    guild_route = True
                    op, basis, box = "click_element", link.kind, link.box
                elif not any(i.get("commission_counter") for i in facts) and all(
                    self.probe.match(i.pixels, "BOOK") for i in pair
                ):
                    op, basis, box = "click_element", "BOOK", (286, 336, 294, 344)
            if node == "daily" and "DAILY_DONE" in expected and (guild_route or not op or world):
                pending = self.r.get("pending") == "commission"
                if pending and basis != "BOOK" and not world:
                    op = None
                cue = agree(
                    *(
                        guild(i.pixels, world=world, route=guild_route, submitted=pending)
                        for i in pair
                    )
                )
                if guild_route and world and not pending:
                    # Keep both name and job checks at the receptionist. A cyan
                    # label alone is not sufficient to continue following an NPC.
                    tracker.select(
                        bool(cue and cue.kind == "APPROACH" and steps < 10),
                        reason="verify_receptionist",
                    )
                    tracker.record(trace, f)
                    op = None
                if (
                    cue
                    and cue.kind == "COMMISSION_RECEIPT"
                    and pending
                    and count in (1, 2, 3, 4)
                    and cue.value == 20 + 10 * count
                ):
                    self.r.update(pending=None, commission_receipt=cue.value, exchange_count=count)
                    self.save()
                    op, basis, box = "click_element", cue.kind, cue.box
                elif pending and cue and cue.kind == "REWARD_DIALOGUE" and count in (1, 2, 3, 4):
                    # Only advance the exact post-exchange line. Keep the ledger
                    # locked until a matching receipt or the handbook proves it.
                    op, basis, box = "click_element", cue.kind, cue.box
                    delay = 0.75
                elif (
                    not pending
                    and not self.r.get("pending")
                    and not world
                    and not op
                    and ("EXCHANGE" in opened or self.r.get("commission_receipt"))
                    and not cue
                    and "REPAIR_DISMISS" not in opened
                ):
                    # A legacy recovery can leave the reward overlay on screen
                    # after settling the exchange. Navigation only, no new receipt.
                    check = [guild(i.pixels, submitted=True) for i in pair]
                    recovered = agree(*check)
                    if recovered and recovered.kind == "COMMISSION_RECEIPT":
                        rows = [commission(c, count) for c in check]
                        if (
                            count in (1, 2, 3, 4)
                            and recovered.value == self.r.get("commission_receipt")
                            and recovered.value == 20 + 10 * count
                        ):
                            op, basis, box = "click_element", "REPAIR_DISMISS", recovered.box
                        elif repair.start(
                            self.s.advisor,
                            f,
                            rows[-1],
                            pending=False,
                            log=trace.append,
                            prior=pair[0],
                            recent=[("EXCHANGE", "UNKNOWN")],
                        ):
                            trace.record(pair[0])
                            trace.record(f)
                            self.after = repair.trial.cutoff
                            continue
                        if not op and repair.pair(pair, rows, pending=False, log=trace.append):
                            op, basis, box = "click_element", "REPAIR_DISMISS", recovered.box
                elif self.r.get("commission_receipt") and world:
                    return self.exit(
                        trace, pair, "DAILY_DONE", "历练点合领确认 + 原石回执 + 返回世界"
                    )
                elif (
                    cue
                    and cue.kind == "EXCHANGE"
                    and "DAILY_OPTION" in opened
                    and not pending
                    and not self.r.get("commission_receipt")
                    and (count is None or count + cue.value == 4)
                ):
                    count = cue.value
                    op, basis, box = "click_element", cue.kind, cue.box
                elif cue and cue.kind in ("GUILD_MAP", "DAILY_OPTION"):
                    guild_route = True
                    op, basis, box = "click_element", cue.kind, cue.box
                elif cue and cue.kind == "RECEPTIONIST":
                    guild_route = True
                    op, basis = "field_interact", cue.kind
                    delay = 0.60
                elif cue and cue.kind == "APPROACH" and steps < 10:
                    steps += 1
                    basis = f"APPROACH_{steps}"
                    op = "field_walk" if cue.value == "walk" else "field_fine_" + cue.value
                    delay = tracker.settle(op)
                if (
                    guild_route
                    and not world
                    and not cue
                    and not op
                    and not pending
                    and "DAILY_OPTION" not in opened
                    and "GREETING" not in opened
                ):
                    greeting = paired(pair, nav.guild_greeting)
                    if greeting:
                        op, basis, box = "click_element", greeting.kind, greeting.box
                if pending and basis == "REWARD_DIALOGUE" and basis in opened and waits < 8:
                    # The text can persist for several frames during the fade.
                    op = None
                if (
                    guild_route
                    and op
                    and basis not in opened
                    and basis
                    in ("GUILD_MAP", "RECEPTIONIST", "DAILY_OPTION", "EXCHANGE", "REWARD_DIALOGUE")
                ):
                    waits = 0  # Each verified transition owns its own animation budget.
                if guild_route and not op and waits < 8:
                    waits += 1
                    trace.record(f)
                    self.after = max(
                        self.after, f.captured_ns + (500_000_000 if world else 300_000_000)
                    )
                    trace.append("observe", scene="GUILD", submitted=pending)
                    continue
            if expedition:
                cue = expedition.decide(pair, world)
                if cue and cue.kind == "WAIT":
                    trace.record(pair[0])
                    trace.record(f)
                    trace.append("observe", scene=cue.value, phase=expedition.log["phase"])
                    self.after = f.captured_ns + 430_000_000
                    continue
                if cue and cue.kind in expected:
                    return self.exit(trace, pair, cue.kind, "探索派遣核对后回到大世界")
                if cue and cue.value == "EXPEDITION_UNCERTAIN":
                    from apps.learning import Finding, observe

                    observe(node, f, cue.kind, Finding("coverage", "探索派遣"))
                if cue:
                    basis, box = cue.kind, cue.box
                    op = EXPEDITION_ACTIONS[basis][0]
                    delay = 0.95 if basis in ("EXPEDITION_OPTION", "EXPEDITION_CLAIM") else 0.72
                else:
                    detail = dict(detail, expedition=expedition.log)
            if node == "pass" and not world:
                page = paired(pair, pass_page)
                tasks = "PASS_TASKS_DONE" in expected
                if page:
                    basis = page.kind
                    if tasks and basis in ("LEVEL_TAB", "LEVEL_CLAIM", "LOCKED_ONLY"):
                        op, basis, box = "click_element", "TASK_TAB", (948, 34, 972, 60)
                    elif not tasks and basis == "TASK_CHECKED":
                        op, basis, box = "click_element", "LEVEL_TAB", (850, 34, 874, 60)
                    elif basis == ("TASK_CLAIM" if tasks else "LEVEL_CLAIM"):
                        op, box = "click_element", page.box
                    elif tasks and basis == "TASK_CHECKED":
                        return self.exit(trace, pair, "PASS_TASKS_DONE", "今日任务已无一键领取")
                    elif not tasks and basis == "LOCKED_ONLY":
                        from visual_processing.games.genshin_rewards import checked_pass_column

                        if "LEVEL_CLAIM" in opened:
                            return self.exit(
                                trace, pair, "PASS_REWARDS_DONE", "一键领取后按钮变为解锁，停止"
                            )
                        if "LEVEL_TAB" in opened and all(
                            checked_pass_column(i.pixels) for i in pair
                        ):
                            return self.exit(
                                trace, pair, "PASS_REWARDS_DONE", "本级奖励均已勾选，无一键领取"
                            )
                elif opened and waits < 4:
                    waits += 1
                    trace.record(f)
                    trace.append("observe", scene="PASS_TRANSITION")
                    continue
            if node == "entry":
                if all(domain_start(i.pixels, self.model) for i in pair):
                    tracker.select(False, reason="verify_start")
                    tracker.record(trace, f)
                    return self.exit(trace, pair, "START", "秘境内 F 启动")
                screen = entry_pair(pair, detail.get("kind"))
                if (
                    not screen
                    and not self.r.get("pending")
                    and not detail.get("repeat")
                    and not opened.intersection(("SOLO", "TEAM", "LEY"))
                    and self.r.get("selection", {}).get("stage") == detail.get("target")
                ):
                    edge = paired(
                        pair,
                        lambda im: nav.route(im, detail.get("kind"), detail.get("target"), world),
                    )
                    if edge:
                        op = "field_interact" if edge.kind == "GATE_F" else "click_element"
                        basis, box = edge.kind, edge.box
                    elif (
                        world
                        and "TELEPORT" in opened
                        and "GATE_F" not in opened
                        and "TO_GATE" not in opened
                    ):
                        op, basis, delay = "field_walk", "TO_GATE", 0.45
                    elif (
                        not world
                        and gate_waits < 4
                        and opened.intersection(("DOMAIN_PIN", "GATE_F"))
                    ):
                        gate_waits += 1
                        self.after = f.captured_ns + 500_000_000
                        trace.record(f)
                        trace.append("observe", scene="GATE_TRANSITION")
                        continue
                if not screen and "SOLO" in opened and "TEAM" not in opened and team_wait < 2:
                    team_wait += 1
                    trace.record(f)
                    trace.append("observe", scene="TEAM_TRANSITION")
                    continue
                if screen and screen.kind == "SOLO":
                    if screen.value[0] == detail.get("target"):
                        self.domain = screen.value
                        self.r["domain_verified"] = list(self.domain)
                        op, basis, box = "click_element", screen.kind, screen.box
                elif screen and (
                    (screen.kind == "TEAM" and "SOLO" in opened)
                    or (screen.kind == "LEY" and ("TEAM" in opened or "REPEAT" in opened))
                ):
                    op, basis, box = "click_element", screen.kind, screen.box
                elif (
                    "LEY" in opened
                    and not screen
                    and (steps < 3 or crossed_key)
                    and key_back < 5
                    and all(
                        self.model.match(i.pixels, "INSIDE", 0.60)
                        and not self.model.after_clear(i.pixels)
                        and not self.model.match(i.pixels, "TIMER", 0.60)
                        for i in pair
                    )
                ):
                    if not crossed_key and steps and all(nav.key_passed(i.pixels) for i in pair):
                        crossed_key = True
                        self.after = f.captured_ns + 450_000_000
                        trace.record(pair[0])
                        trace.record(f)
                        trace.append("observe", scene="KEY_NEAR")
                        continue
                    tracker.select(True)
                    tracker.record(trace, f)
                    if crossed_key:
                        key_back += 1
                        op, basis, delay = "field_back", f"BACK_TO_KEY_{key_back}", 0.4
                    else:
                        steps += 1
                        op, basis, delay = "field_walk", f"TO_KEY_{steps}", 0.4
                elif not screen and opened.intersection(("TEAM", "REPEAT", "LEY")) and waits < 8:
                    waits += 1
                    trace.record(f)
                    trace.append("observe", scene="DOMAIN_LOAD")
                    continue
            if node in ("entry", "world") and (detail.get("repeat") or node == "world"):
                loot = paired(pair, lambda im: settlement(im, self.model, repeat=node == "entry"))
                if loot and loot.value is not None and loot.value == self.r.get("balance_after"):
                    op, basis, box = "click_element", loot.kind, loot.box
                elif node == "world" and self.r.get("pass_rewards") and paired(pair, pass_page):
                    op, basis = "escape", "PASS_EXIT"
            if node == "combat":
                state = combat_scene(self.model, pair)
                state = moves.continue_contact(state, self.model, pair, trace)
                if (
                    state == "UNKNOWN"
                    and combat_deadline
                    and all(nav.clear_banner(i.pixels) for i in pair)
                ):
                    state = "CLEAR"
                if state in ("CLEAR", "DOWN"):
                    return self.exit(
                        trace, pair, state, "domain_exit" if state == "CLEAR" else "revive_dialog"
                    )
                # The burst cutscene can hide the entire HUD beyond four
                # samples. No inputs while blind. CLEAR and DOWN win above.
                observing = wait_for_combat_hud(state, combat_misses, f.captured_ns, burst_until)
                if observing:
                    combat_misses += 1
                    self.after = f.captured_ns + 200_000_000
                    trace.record(f)
                    trace.append("observe", scene=observing, attempts=combat_misses)
                    continue
                if state in ("START", "FIGHT") and not moves.combo:
                    moves.observe(pair)
                    trace.append(
                        "formation",
                        roster=moves.roster,
                        combo=moves.combo,
                        domain=self.domain,
                        frame_id=f.frame_id,
                    )
                    if moves.combo:
                        self.r["rotation"] = moves.combo
                        if (
                            moves.policy
                            and moves.combo == "genshin.steel.l1"
                            and os.getenv("GA_GENSHIN_TEAM_MACRO", "1") == "1"
                        ):
                            moves.group_attacks()
                            grouped = True
                        self.r["grouped_attacks"] = grouped
                    else:
                        roster_misses += 1
                        if roster_misses < 3:
                            if state == "START":
                                trace.record(pair[0])
                                trace.record(f)
                                self.after = f.captured_ns + 160_000_000
                                continue
                            op, delay, basis = "field_attack", 0.15, "COVER_ROSTER"
                        else:
                            last = {
                                "reason": "队伍或槽序未匹配连招，请核对实际队伍并处理。",
                                "roster": moves.roster,
                            }
                if state == "START" and moves.combo and starts < 3:
                    op = moves.prepare(self.model, pair)
                    if op:
                        basis, delay = "PREPARE_OPENER", 1.32
                    elif moves.policy and not all(
                        self.model.slot(i.pixels) == moves.policy.combo.battle.opener for i in pair
                    ):
                        opener_misses += 1
                        if opener_misses < 3:
                            trace.record(pair[0])
                            trace.record(f)
                            trace.append("observe", scene="VERIFY_OPENER", attempts=opener_misses)
                            self.after = f.captured_ns + 160_000_000
                            continue
                        last = {"reason": "起手位切换未核实，先核实角色状态再启动。"}
                    else:
                        ready = True
                        if "LOW_HP" in expected:
                            hp = party_health(self.model, pair, minimum=70)
                            if moves.party and hp.get("slots"):
                                levels = hp["slots"]
                                moves.party.observe(
                                    f,
                                    hp["active"],
                                    {
                                        "percentages": levels,
                                        "slots": ["low" if n < 70 else "ok" for n in levels],
                                    },
                                )
                                self.r["combat_party"] = moves.party.snapshot()
                            trace.append("party_health", minimum=70, **hp)
                            if hp["status"] == "low":
                                return self.exit(
                                    trace, pair, "LOW_HP", "开战前队员血条不足，先恢复"
                                )
                            if hp["status"] == "unknown":
                                opener_misses += 1
                                if opener_misses < 4:
                                    for item in pair:
                                        trace.record(item)
                                    self.after = f.captured_ns + 160_000_000
                                    continue
                                last = {
                                    "reason": "请核对开战前队伍血量，低血请报 LOW_HP，禁止直接启动。"
                                }
                                ready = False
                        if ready:
                            starts += 1
                            opened.discard("field_interact")
                            opened.discard(basis)
                            op = "field_interact"
                if state == "FIGHT" and moves.combo:
                    combat_misses = 0
                    burst_until = 0
                    combat_deadline = combat_deadline or (time.monotonic() + 110)
                    if time.monotonic() < combat_deadline:
                        op, delay = moves.tracked(self.model, pair, trace)
            if node == "revive":
                from visual_processing.games.genshin_menu import revive_prompt

                if all(revive_prompt(item.pixels) for item in pair):
                    op, basis = "escape", "REVIVE_MODAL"
                elif combat_scene(self.model, pair) in ("FIGHT", "START") and not self.r.get(
                    "pending"
                ):
                    # The camera captures the pointer here. Use Esc to bring up
                    # the exit UI, then verify it on a fresh pair before leaving.
                    op, basis = "escape", "EXIT_FIGHT"
                elif world:
                    hp = party_health(self.model, pair, minimum=98)
                    trace.append("party_health", phase="healing", **hp)
                    if hp["status"] == "ok" and min(hp["slots"]) >= 98:
                        return self.exit(trace, pair, "HEALED", "大世界双帧全队血条已恢复")
                    if healing_checks < 8:
                        healing_checks += 1
                        self.after = f.captured_ns + 1_500_000_000
                        trace.record(pair[0])
                        trace.record(f)
                        trace.append("observe", scene="HEALING", attempt=healing_checks)
                        continue
                elif not self.r.get("pending"):
                    leave = paired(pair, lambda im: nav.leave_for_healing(im, self.model))
                    if leave:
                        op, basis, box = "click_element", leave.kind, leave.box
            if node == "seek" and not world and "remaining" in detail:
                offer, move = tree.decide(
                    pair,
                    steps,
                    self.domain,
                    trace,
                    verify=bool(tree_attempts or self.r.get("pending")),
                )
                if (
                    offer
                    and offer.kind == "DOUBLE"
                    and offer.value >= 40
                    and detail.get("remaining", 0) >= 40
                ):
                    self.tree_offer = f.pixels.copy()
                    return self.exit(trace, pair, "TREE", f"树脂={offer.value}，费用=40")
                if guided:
                    # Never revert to the original blind scan after a handoff.
                    hint = seek_guide.next(move, pair)
                    if move and move.kind == "SCAN":
                        move = hint
                if (
                    not offer
                    and not self.r.get("pending")
                    and (
                        (move and move.kind == "IN_RANGE")
                        or (not move and waits >= 3)
                        or steps >= 18
                        or scans >= 8
                    )
                ):
                    hp = party_health(self.model, pair, minimum=70)
                    trace.append("party_health", phase="tree", **hp)
                    if hp["status"] != "unknown":
                        self.r["party_at_tree"] = dict(
                            hp, frame=f.frame_id, segment=trace.directory.name
                        )
                # Consuming the last movement step cannot disable the verified
                # prompt on arrival, even if the advisor guided the approach.
                if move and (
                    move.kind == "IN_RANGE"
                    and tree_attempts < 2
                    and not self.r.get("pending")
                    or move.kind != "IN_RANGE"
                    and steps < 18
                    and (move.kind != "SCAN" or scans < 8)
                ):
                    op, basis = move.value or "field_interact", move.kind
                    if move.kind == "IN_RANGE":
                        tree_attempts += 1
                        opened.difference_update(("IN_RANGE", "field_interact"))
                    steps += 1
                    scans = scans + 1 if move.kind == "SCAN" else 0
                    delay = tracker.settle(move.value) if move.value else 0.90
                elif not offer and not move and waits < 3:
                    trace.append("seek_unknown", observations=self.model.seek_diagnostics(pair))
                    waits += 1
                    trace.record(f)
                    trace.append("observe", scene="SEEK_SETTLING")
                    self.after = f.captured_ns + 500_000_000
                    continue
            if node == "pay" and detail.get("price") == 40 and not self.r.get("pending"):
                offer = paired(pair, tree_panel)
                if offer and offer.kind == "DOUBLE" and offer.value == detail["balance"]:
                    op, basis, box = "click_element", offer.kind, offer.box
            if node == "drops" and self.r.get("pending") == "resin" and "price" in detail:
                loot = paired(pair, lambda im: settlement(im, self.model))
                if loot and loot.value is not None:
                    return self.exit(trace, pair, "LOOT", f"树脂={loot.value}")
                if waits < 5:
                    waits += 1
                    trace.record(f)
                    trace.append("observe", scene="WAIT_LOOT")
                    continue
            stalled = node == "seek" and op and movement.reversing(op)
            if stalled:
                last = {
                    "reason": "寻找古树连续反向，接管导航，禁止领取",
                    "actions": movement.actions,
                }
                trace.append("stalled", node=node, frame_id=f.frame_id, recent=movement.actions)
                movement.clear()
                op = None
            segment = op in PULSED["genshin"]
            correcting = (
                node == "combat"
                and state == "FIGHT"
                and moves.target
                and moves.target.operation == op
            )
            repeatable = (
                correcting
                or segment
                or op in FIELD_COMBAT
                or (node == "seek" and op != "field_interact")
            )
            if (
                op
                and (basis not in opened or repeatable)
                and (op != "field_interact" or op not in opened)
            ):
                self.guard()
                rereads = 0
                opened.update((basis, op))
                trace.record(pair[0])
                trace.record(f)
                if node == "daily" and basis in ("RECEPTIONIST", "DAILY_OPTION", "EXCHANGE"):
                    self.r["guild_visit"] = True
                if expedition:
                    expedition.before_send(cue, f, trace.directory.name)
                    self.save()
                    self.guard()
                if basis in ("DOUBLE", "EXCHANGE"):
                    if basis == "EXCHANGE":
                        self.r["exchange_count"] = count
                    self.r["pending"] = "resin" if basis == "DOUBLE" else "commission"
                    self.save()
                    self.guard()
                if node == "combat" and moves.pending:
                    trace.append(
                        "rotation",
                        combo=moves.combo,
                        step=moves.pending.index,
                        party=moves.party.record(moves.pending.index) if moves.party else None,
                        reason=moves.pending.reason,
                        frame_id=f.frame_id,
                        observed_slots=[self.model.slot(i.pixels) for i in pair],
                        target_slot=moves.steps[moves.pending.index][0],
                        operation=op,
                    )
                if segment:
                    from apps.genshin.steel import send_segment

                    if (
                        not grouped
                        or node != "combat"
                        or state != "FIGHT"
                        or not moves.pending
                        or moves.pending.operation != op
                        or box is not None
                    ):
                        raise Review("unverified_combat_segment")
                    slot = moves.steps[moves.pending.index][0]
                    receipt = send_segment(self, cam, ctrl, trace, f, moves.pending, slot, op)
                    if receipt is None:
                        if interrupted_attack(moves, op, getattr(self, "interruption", None)):
                            self.after = time.perf_counter_ns() + 300_000_000
                            continue
                        # No input. Reobserve the HUD and retain the same cursor.
                        deferred += 1
                        if deferred >= 3:
                            # Use one ordinary attack on the next valid observation,
                            # never a stale click or another long hold.
                            moves.single_taps = True
                            grouped = self.r["grouped_attacks"] = False
                            trace.append("segment_fallback", reason="fresh_slot_missing")
                        continue
                else:
                    trace.append("local_action", node=node, basis=basis, frame_id=f.frame_id)
                    receipt = trace.send(ctrl, Command.for_frame(f, op, box), op)
                deferred = 0
                if receipt.state != "SENT":
                    raise Review("shortcut_unconfirmed")
                if expedition:
                    expedition.log["sent"][-1]["receipt"] = receipt.state
                    self.save()
                if node == "combat" and (op in FIELD_COMBAT or segment or correcting):
                    moves.sent(receipt.completed_ns)
                    if op == "field_burst":
                        burst_until = receipt.completed_ns + 3_500_000_000
                self.after = receipt.completed_ns + (int(delay * 1e9) if delay else 1_300_000_000)
                self.s.record(node, basis, op)
                if node == "seek":
                    movement.sent(op, basis)
                    tree.completed(op, receipt.completed_ns)
                if basis == "DOUBLE":
                    return self.exit(trace, self.pair(cam), "SUBMITTED", "已发送普通树脂双倍指令")
                continue
            # A fast movement sampler can produce several pairs while a
            # menu is still opening. Re-check locally before delegating once.
            local_retry = (
                node in ("entry", "daily", "world", "pass", "revive")
                and not self.r.get("pending")
                and not stalled
            )
            if local_retry and rereads < 2:
                rereads += 1
                self.after = f.captured_ns + 350_000_000
                trace.record(f)
                trace.append(
                    "observe",
                    scene="LOCAL_RECHECK",
                    node=node,
                    basis=basis,
                    attempt=rereads,
                    already_sent=bool(op and basis in opened),
                )
                continue
            if self.calls >= 100:
                raise Review("handover_budget")
            if node == "signin":
                signin_calls += 1
                if signin_calls > 3:
                    return self.exit(trace, pair, "SIGNIN_UNCERTAIN", "签到检查达到上限，转委托")
            self.calls += 1
            trace.append(
                "handoff_reason",
                node=node,
                basis=basis,
                rechecks=rereads,
                loading_checks=loading_checks,
                steps=steps,
                pending=self.r.get("pending"),
                last_action=last,
                already_sent=bool(op and basis in opened),
            )
            self.s.record(node, "WORLD" if world else "UNKNOWN")
            window = self.s.window(node)
            # After submission only the debit and loot can resolve the transaction.
            readonly = node == "drops" or self.r.get("pending") == "commission"
            window.enable(None if readonly else ctrl, trace=trace)
            trace.record(pair[0])
            trace.record(f)
            trace.append("objective", node=node, expected=expected, detail=detail)
            ok = window.ask(
                f,
                "exhausted" if stalled else "unknown",
                scene="WORLD" if world else "UNKNOWN",
                expected=expected,
                attempts=3,
                level="L3",
                trace=trace,
                detail={
                    **detail,
                    "last": last,
                    "step": self.calls,
                    "pending": self.r.get("pending"),
                },
            )
            result = window.gate.result or {}
            if window.gate.adaptation and window.gate.adaptation.hit:
                self.calls -= 1
            if not ok:
                if result.get("timeout_stage") == "queue":
                    raise Review("claude_queued_without_turn")
                if node == "signin" and result.get("unavailable"):
                    self.s.disposition = None
                    return self.exit(trace, pair, "SIGNIN_UNCERTAIN", "可选活动未核实，转委托")
                if result.get("unavailable") and misses < 1:
                    misses += 1
                    self.s.disposition = None
                    last = "上次读帧或回复无效，未输入，依据新图继续。"
                    continue
                raise Review("external_" + str(self.s.disposition or "unavailable"))
            misses = 0
            d = window.gate.delegation
            action = result["choice"]
            if (
                node == "signin"
                and action == "control"
                and (result["scene"] != "SIGNIN" or result["command"]["op"] != "click_element")
            ):
                return self.exit(trace, pair, "SIGNIN_UNCERTAIN", "无明确签到入口，跳过")
            if node == "drops":
                d.trigger_pixels = f.pixels.copy()
            if node == "pay" and action in ("control", "dismiss_blank"):
                if action != "control" or result["command"]["op"] != "click_element":
                    raise Review("invalid_submit")
                # Write ahead of the very first possible side effect, even if
                # the OS loses the input receipt. Never repeat uncertain debits.
                self.r["pending"] = "resin"
                self.save()
            fresh = self.pair(cam, window)
            if d.adaptive and node == "world" and "WORLD" in expected:
                for attempt in range(3):
                    if all(self.probe.match(i.pixels, "WORLD") for i in fresh):
                        return self.exit(trace, fresh, "WORLD", "world_hud")
                    if attempt < 2:
                        fresh = self.pair(cam, window)
            if action in ("control", "dismiss_blank"):
                if expedition and d.completed:
                    # Do not auto-click from stale local state after an external input.
                    expedition.log["phase"] = "external"
                    self.save()
                if node == "entry" and d.completed:
                    edge = entry_handoff(
                        opened,
                        result,
                        d.audit,
                        repeat=detail.get("repeat"),
                        verified=bool(self.r.get("domain_verified")),
                    )
                    if edge:
                        opened.add(edge)
                        trace.append("handoff", navigation=edge, next_check="fresh_pair")
                if node == "seek" and d.completed and not self.r.get("pending"):
                    guided = True
                    near_tree = near_tree_receipt(result, d.audit)
                    seek_guide.seed(result, d.audit, f.pixels)
                    tree.completed(d.audit.get("operation"), d.completed)
                    # Allow up to four evidence-based adjustments after guidance,
                    # within the original total node bound. Never reset F retries.
                    steps = min(steps, 14)
                    scans = 0
                    movement.clear()
                last = {"op": d.audit.get("operation"), "reason": result["reason"]}
                if d.completed:
                    rereads = 0
                self.s.record(node, result["scene"], last["op"])
                post = (
                    tracker.settle(d.audit.get("operation"))
                    if node == "seek" and not self.r.get("pending")
                    else 1.2
                )
                self.after = max(self.after, d.completed + int(post * 1e9))
                if node == "pay":
                    if d.completed:
                        return self.exit(trace, fresh, "SUBMITTED", result["reason"])
                    if last["op"] != "scene_changed":
                        raise Review("payment_uncertain")
                    self.r["pending"] = None
                    self.save()
                    raise Review("payment_view_changed")
                continue
            if valid_exit(node, result, expected) and matches(d, fresh):
                if expedition and not all(self.probe.match(i.pixels, "WORLD") for i in fresh):
                    last = "派遣复核需先返回大世界，再交还纪行。"
                    continue
                if self.r.get("pending") == "commission":
                    if result["scene"] != "DAILY_DONE":
                        raise Review("unconfirmed_commission")
                    self.r["pending"] = None
                if result["scene"] == "TREE":
                    self.tree_offer = fresh[-1].pixels.copy()
                return self.exit(trace, fresh, result["scene"], result["reason"])
            last = "需更新证据并核实出口或必填数字。" if action == "rejoin" else result["reason"]
            if action == "wait":
                self.after = fresh[-1].captured_ns + 2_000_000_000
        raise Review("node_budget_" + node)

    def exit(self, trace, pair, scene, reason):
        if (
            scene == "DAILY_DONE"
            and not self.r.get("guild_visit")
            and all(self.probe.match(i.pixels, "WORLD") for i in pair)
        ):
            near = agree(*(guild(i.pixels, world=True) for i in pair))
            if near and near.kind == "RECEPTIONIST":
                self.r["guild_visit"] = True
        if scene == "EXPEDITION_UNCERTAIN":
            from apps.learning import Finding, observe

            if (self.r.get("expedition") or {}).get("outcome") != scene:
                observe("expedition", pair[-1], scene, Finding("coverage", "探索派遣"))
        if scene == "SIGNIN_UNCERTAIN":
            from apps.learning import event_outcome

            event_outcome("signin", pair[-1], scene, status=scene)
        for f in pair:
            if not trace.previous or trace.previous.captured_ns < f.captured_ns:
                trace.record(f)
        trace.append("verified", scene=scene, reason=reason)
        self.r["frame"] = reference(pair[-1], scene)
        self.s.confirm(pair[-1], scene, self.r["node"])
        return {
            "scene": scene,
            "reason": reason,
            "segment": trace.directory.name,
            "frame": reference(pair[-1], scene),
        }


def stale_combat(row, account):
    """An interrupted free fight can evacuate, never retry an old input or a debit."""
    import re
    from visual_processing.demonstration import events

    failure = row.get("failure") or {}
    key, segment = row.get("run_id", ""), row.get("segment", "")
    if not (
        row.get("stop") == "STALE_FRAME"
        and row.get("node") == "combat"
        and row.get("launch_owner")
        and row.get("account") == account
        and not row.get("recovery")
        and row.get("target_verified")
        and row.get("selection")
        and not row.get("pending")
        and row.get("spent") == 0
        and re.fullmatch("[a-f0-9]{32}", key)
        and re.fullmatch(r"[0-9]+-combat", segment)
        and failure.get("action") == "combat"
        and failure.get("segment") == segment
        and failure.get("frame") == row.get("frame")
        and row.get("frame")
    ):
        return False
    tail = list(events(DATASET / "genshin" / "daily" / key / segment))[-2:]
    if len(tail) != 2:
        return False
    action, error = tail
    cmd = action.get("command") or {}
    return (
        error.get("event") == "error"
        and error.get("code") == "STALE_FRAME"
        and action.get("event") == "decision"
        and cmd.get("origin") == "WGC"
        and cmd.get("session_id") == row["frame"].get("session_id")
        and cmd.get("operation") in PULSED["genshin"]
        and not cmd.get("box_client")
    )


def held_seek(row, account):
    """Resume a cleared, unpaid first chamber only after a recorded motion."""
    import re
    from visual_processing.demonstration import events

    key, seg = row.get("run_id", ""), row.get("segment", "")
    last = (row.get("events") or [{}])[-1]
    if not (
        row.get("node") == "seek"
        and row.get("stop") == "node_budget_seek"
        and row.get("account") == account
        and row.get("launch_owner")
        and row.get("target_verified")
        and row.get("selection")
        and row.get("domain_verified")
        and row.get("spent") == 0
        and not row.get("pending")
        and not row.get("seek_origin")
        and last.get("node") == "combat"
        and last.get("scene") == "CLEAR"
        and re.fullmatch("[a-f0-9]{32}", key)
        and re.fullmatch("[0-9]+-seek", seg)
        and sum(row.get("planned_costs", ())) in range(20, 121)
        and all(v in (20, 40) for v in row["planned_costs"])
    ):
        return False
    end = list(events(DATASET / "genshin" / "daily" / key / seg))[-1]
    evidence = end.get("evidence", {})
    return (
        end.get("event") == "recovery_input"
        and evidence.get("phase") == "seek"
        and evidence.get("completed_ns")
        and not evidence.get("pending")
        and evidence.get("operation")
        in ("field_walk", "field_left", "field_right", "field_fine_left", "field_fine_right")
        and evidence.get("trigger_frame", {}).get("session_id") == row["frame"]["session_id"]
    )


def held_start(journal, day, identity, *, recovery=None):
    """Keep pre-daily resumption distinct from an explicit unpaid defeat recovery."""
    import re

    from apps.growth import read

    previous = next(reversed(journal.log.values()), {})
    key = previous.get("run_id", "")
    if recovery and previous.get("stop") == "defeat_scene_changed":
        # A failed observation-only check cannot supersede the original
        # defeat. Never rewind past an input, a different window or a debit.
        from visual_processing.demonstration import events

        entries = list(journal.log.values())
        if (
            not re.fullmatch("[0-9a-f]{32}", key)
            or len(entries) < 2
            or previous.get("resumed_from") != entries[-2].get("run_id")
            or previous.get("recovery") != recovery
            or previous.get("day") != day
            or previous.get("account") != journal.account
            or previous.get("game") != "genshin"
            or previous.get("launch_owner") != list(identity)
            or previous.get("spent") != 0
            or previous.get("events")
            or previous.get("pending")
            or previous.get("daily")
            or previous.get("node") != "revive"
            or previous.get("disposition") != "hold"
        ):
            raise Review("invalid_defeat_recheck")
        folder = DATASET / "genshin" / "daily" / key
        logs = list(folder.rglob("events.jsonl"))
        if (
            read(folder / "review.json") != previous
            or len(logs) != 1
            or not logs[0].parent.name.endswith("-verify-defeat")
            or [e["event"] for e in events(logs[0].parent)]
            != ["begin", "frame", "frame", "recheck"]
        ):
            raise Review("unverified_defeat_recheck")
        previous = entries[-2]
        key = previous["run_id"]
    if recovery is not None and not (
        recovery in ("heal", "retry") and stale_combat(previous, journal.account)
    ):
        last = (previous.get("events") or [{}])[-1]
        if (
            recovery not in ("heal", "retry")
            or previous.get("node") != "combat"
            or previous.get("stop") != "revive_limit"
            or not previous.get("launch_owner")
            or previous.get("account") != journal.account
            or last.get("node") != "combat"
            or last.get("scene") != "DOWN"
            or not last.get("frame")
            or last["frame"] != previous.get("frame")
            or previous.get("restores") != 2
        ):
            raise Review("no_held_defeat")
    if (
        not re.fullmatch("[0-9a-f]{32}", key)
        or previous.get("day") != day
        or previous.get("game") != "genshin"
        or previous.get("mode") != "production"
        or previous.get("disposition") not in ("hold", "escalate")
        or (
            recovery is None
            and previous.get("node") not in ("signin", "daily", "plan")
            and not held_seek(previous, journal.account)
        )
        or previous.get("daily")
        or previous.get("pending")
        or previous.get("spent") != 0
    ):
        raise Review("not_resumable")
    directory = DATASET / "genshin" / "daily" / key
    record = read(directory / "review.json")
    owner = record.get("launch_owner")
    if not owner and "launch_owner" not in record:
        # The first supervised build logged the owner in the training trace only.
        from visual_processing.demonstration import events

        if not (directory / "000-login" / "events.jsonl").is_file():
            raise Review("missing_owned_launch")
        if not any(
            e.get("event") == "receipt" and e.get("state") == "SENT"
            for e in events(directory / "000-login")
        ):
            raise Review("missing_owned_launch")
        owner = read(directory / "training" / "review.json").get("owner")
    if record != previous or owner != list(identity):
        raise Review("held_instance_changed")
    return previous


def run(args, journal, budget, guard, progress, ready):
    from scripts.probe_genshin_training import STATE
    from scripts.run_field import installed

    profile = load_profile("genshin")
    window = WindowManager(profile).get_info()
    identity = (window.pid, window.hwnd, window.process_started)
    if ready and getattr(args, "launch_owner", None) != identity:
        raise Review("instance_changed")
    recovery = getattr(args, "genshin_recovery", None)
    version = installed(profile)
    closeout = getattr(args, "resume_commission", False)
    if closeout:
        from apps.genshin.commission import continue_report, held_commission

        if recovery or not getattr(args, "resume_held", False) or not ready or budget:
            raise Review("invalid_commission_context")
        held = held_commission(journal, args.day, identity)
    else:
        held = (
            held_start(journal, args.day, identity, recovery=recovery)
            if getattr(args, "resume_held", False)
            else None
        )
    if recovery and (not held or held.get("version") != version):
        raise Review("invalid_recovery_context")
    supervisor = getattr(args, "supervisor", None) or Supervisor("genshin", args.advisor)
    if (
        supervisor.game != "genshin"
        or supervisor.advisor is not args.advisor
        or not enabled(args.advisor)
    ):
        raise Review("review_session_changed")
    supervisor.check = guard
    folder = DATASET / "genshin" / "daily" / journal.run_id
    previous = next(reversed(journal.log.values()), {})
    r = {
        "game": "genshin",
        "mode": "production",
        "version": version,
        "account": args.account,
        "launch_owner": list(identity) if supervisor.owned else None,
        "day": args.day,
        "budget": 0 if recovery == "heal" else budget,
        "require_points": getattr(args, "require_points", False),
        "node": "login",
        "stop": "running",
        "spent": 0,
        "pending": None,
        "events": [],
        "review": [],
        "daily": False,
        "signin": "unchecked",
        "battle_pass": "unchecked",
        "pass_rewards": "unchecked",
    }

    if closeout:
        if not supervisor.owned:
            raise Review("unowned_commission")
        guard()
        r, folder, first_segment = continue_report(journal, held, supervisor)

    def save():
        supervisor.archive(r)
        journal.save(r)
        if progress:
            progress(r)

    supervisor.on_change = save
    try:
        guard()
        store = TrainingStore(STATE, args.account)
        r["previous_target"] = store.view().get("snapshot", {}).get("name")
        save()
        session = Session(profile, identity, folder, supervisor, r, guard, save)
        if held:
            if closeout:
                session.index = itertools.count(first_segment)
            else:
                r.update(resumed_from=held["run_id"], node="signin")
            for key in (
                "target",
                "target_verified",
                "recommendation",
                "strategy_source",
                "screening",
            ):
                if key in held:
                    r[key] = held[key]
            if not window.is_foreground:
                with (
                    FrameCapture(profile, reference_1080=True) as cam,
                    InputController(profile, allow_elevation=True) as ctrl,
                ):
                    session.resume_focus(cam, ctrl)
            if not closeout and held["node"] == "seek":
                if (
                    held["version"] != version
                    or not reuse_selection(held, r)
                    or sum(held["planned_costs"]) > budget
                ):
                    raise Review("seek_plan_changed")
                with FrameCapture(profile, reference_1080=True, fps=4) as cam:
                    pair = session.pair(cam)
                    trace = session.trace("verify-seek")
                    for f in pair:
                        trace.record(f)
                    if not all(session.model.after_clear(f.pixels) for f in pair):
                        raise Review("seek_scene_changed")
                r.update(
                    node="seek",
                    signin=held["signin"],
                    seek_origin=held["run_id"],
                    seek_remaining=sum(held["planned_costs"]),
                    domain_verified=held["domain_verified"],
                    defeat_retries=held.get("defeat_retries", 0),
                    restores=held.get("restores", 0),
                )
                save()
            if recovery:
                # Recover only this instance. The archived DOWN is not an
                # instruction to dismiss a different dialog on a later frame.
                r.update(node="revive", recovery=recovery, signin=held["signin"])
                save()
                with FrameCapture(profile, reference_1080=True, fps=4) as cam:
                    pair = session.pair(cam)
                    trace = session.trace("verify-defeat")
                    for frame in pair:
                        trace.record(frame)
                    state = recovery_scene(session.model, session.probe, pair)
                    trace.append("recheck", scene=state)
                    if not state:
                        if held["stop"] != "STALE_FRAME":
                            raise Review("defeat_scene_changed")
                        state = "INTERRUPTED"
                goal = (
                    "已回到大世界。先核实四人均存活且满血，已满直接 rejoin HEALED。"
                    "仅在有缺血或阵亡证据时传送七天神像免费恢复。禁止支付或用道具。"
                    if state == "WORLD"
                    else HEAL
                )
                if state == "INTERRUPTED":
                    goal = (
                        "前次秘境攻击超时，不推测已倒地。读新帧核实所在界面，免费退出本次挑战，"
                        "核实全员存活与血量，必要时传送七天神像免费复活补满。确认在大世界且全员状态正常后报 HEALED。"
                        "禁止用道具、领取秘境奖励或支付。"
                    )
                healed = session.step(
                    "revive",
                    ["HEALED"],
                    {"goal": goal + "仅恢复并交回，禁止重进。", "resume_scene": state},
                )
                if healed["scene"] != "HEALED":
                    raise Review("unverified_heal")
                r["events"].append({"node": "revive", **healed})
                r.update(recovered_party=True, restores=1)
                if recovery == "heal":
                    supervisor.disposition = "hold"
                    r["stop"] = "healed_only"
                    return r
                # One explicit retry, no fresh allowance for another failed cycle.
                r["defeat_retries"] = 2
                save()
        else:
            from scripts.probe_genshin_training import start_preference

            session.preference = start_preference(store, supervisor.advisor, folder / "preference")
            if ready:
                session.login()
            if (
                previous.get("day") == args.day
                and previous.get("account") == args.account
                and previous.get("game") == "genshin"
                and previous.get("stop") == "user_stopped"
                and previous.get("node") == "combat"
                and not previous.get("pending")
                and previous.get("closed")
                and not previous.get("daily")
            ):
                if previous.get("signin") in ("SIGNIN_DONE", "NO_SIGNIN", "SIGNIN_UNCERTAIN"):
                    r["signin"] = previous["signin"]
                r["node"] = "revive"
                save()
                healed = session.step("revive", ["HEALED"], {"goal": HEAL})
                r["events"].append({"node": "revive", **healed})
                save()
            session.training(store)
        if not closeout:
            reuse_selection(held if recovery else previous, r)
        from apps.genshin.screening import inspect_batch

        Daily(r, save, screen=lambda: inspect_batch(session)).run(session.step)
    except Exception as exc:
        if supervisor.disposition is None:
            supervisor.disposition = "hold"
        r.update(
            stop=getattr(exc, "code", None) or str(exc)[:120] or type(exc).__name__,
            failure={
                "action": r["node"],
                "detail": str(exc)[:160],
                "frame": r.get("frame"),
                "segment": r.get("segment"),
            },
        )
        if supervisor.disposition == "restart" and not r["spent"] and not r["pending"]:
            raise
    finally:
        supervisor.on_change = None
        supervisor.finish()
        save()
        atomic(folder / "review.json", r)
    return r
