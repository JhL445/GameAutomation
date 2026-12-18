"""Production adapter for an already open foreground game. No login or launcher."""

import time
from pathlib import Path

from apps.field_routine import NotSent, Review, planned_action
from ext_intf.reference import model_view, target_matches
from visual_processing.inspection import emit


def menu_pair(reader, steps, evidence, a, b, label, scope=None):
    """Read secondary cues only in the current menu, after temporal validation."""
    facts = steps.merge(label, reader.pair(a, b))
    if label in steps.waveplate_rows:
        left, right = steps.progress(label, a), steps.progress(label, b)
        if None in (left, right) and evidence is not None:
            # A compressed frame may lose a digit in the narrow template crop.
            # Re-read the title and ratio on both images, rejecting conflicts.
            alt = evidence.pair(a, b, "daily", facts.get("activity")) or {}
            value = alt.get("waveplate_task_remaining")
            if value is not None and all(v is None or v == value for v in (left, right)):
                left = right = value
        if left is None or left != right:
            return None
        facts["waveplate_task_remaining"] = left
    if evidence is None:
        return facts
    extra = None
    if facts["scene"] == "daily" and not label and not facts.get("complete"):
        extra = evidence.pair(a, b, "daily", facts.get("activity"))
    elif scope and facts["scene"] in ("unknown", "menu", "pass"):
        extra = evidence.pair(a, b, scope)
    return {**facts, **extra} if extra else facts


class LivePort:
    def __init__(self, game, folder: Path, guard, assume_points=True, *, farm=False):
        from ext_intf import WindowManager, load_profile
        from scripts.run_field import GAMES, TRACES, installed
        from visual_processing.games.field_steps import Steps
        from visual_processing.games.field_tasks import FieldTasks

        self.advisor = None
        self.external_reviews = []
        self.game = game
        self.farm = farm
        self.folder = folder
        self.guard = guard
        self.assume_points = assume_points
        self.serial = 0
        self.agent = GAMES[game]
        self.profile = load_profile(game)
        root = TRACES / game
        self.model = self.agent.MODEL(root / "field-calibration" if game == "wuthering" else None)
        if installed(self.profile) != self.model.version:
            raise Review("version_changed")
        self.reader = FieldTasks(self.model)
        self.steps = Steps(root, game, self.model.version)
        if game == "genshin":
            from visual_processing.processor import VisualProcessor

            self.processor = VisualProcessor()
            self.processor.prepare(game)
        if game == "wuthering":
            from visual_processing.games.wuthering_daily import MenuEvidence

            self.menu_evidence = MenuEvidence(self.steps)
        w = WindowManager(self.profile).get_info()
        self.owner = (w.pid, w.hwnd, w.process_started)

    def path(self, name):
        self.serial += 1
        return self.folder / f"{self.serial:03}-{name}"

    def _check(self, f):
        self.guard()
        w = f.window
        if (
            (w.pid, w.hwnd, w.process_started) != self.owner
            or w.game != self.game
            or not target_matches(w, self.profile.monitor)
            or not f.input_ready
            or not w.is_foreground
            or w.window_mode != "fullscreen_like"
            or not model_view(f)
        ):
            raise Review("unsafe_window")

    def _observe(
        self, cam, receipt=None, before=None, expected=None, *, scope=None, navigation=False
    ):
        from apps.recovery import Supervisor
        from ext_intf.feedback import validate_after
        from visual_processing.demonstration import Trace

        trace = Trace(self.path("view"), self.game, source="local", version=self.model.version)
        until = time.monotonic() + 12
        uncertain_pairs = 0
        owner = vars(self).get("supervisor") or Supervisor(
            self.game, self.advisor, reviews=self.external_reviews, check=self.guard
        )
        phase = owner.context.get("phase", "B1.daily")
        gate = None
        if self.game == "genshin":
            from apps.paired_control import PairGate

            gate = PairGate("genshin")
            phase = "daily.DAILY"
        window = owner.window(phase)
        previous = frame = None
        scene_hint = "UNKNOWN"

        def escalate(trigger):
            return window.ask(
                frame,
                trigger,
                scene=scene_hint,
                expected=[expected or phase],
                targets={"retry": ["DAILY"]} if scene_hint == "DAILY" else {},
                pending=bool(receipt) and not navigation,
                level="L3 / menu pair",
                trace=trace,
                attempts=max(uncertain_pairs, window.watch.attempts),
            )

        while True:
            if time.monotonic() >= until:
                if self.advisor and not window.attempted and escalate("timeout"):
                    until = time.monotonic() + window.duration
                    previous = None
                    continue
                break
            frame = cam.read()
            self._check(frame)
            if not window.fresh(frame):
                continue
            if receipt:
                validate_after(receipt, before, frame)
                if frame.captured_ns - receipt.completed_ns < 750_000_000:
                    continue
            trace.record(frame)
            label = self.steps.identify(frame.pixels)
            name = self.reader.scene(frame.pixels)
            if (
                expected == "wu_world"
                and self.game == "wuthering"
                and name == "world"
                and not label
                and "wu_world" in self.steps.pages
            ):
                # Match the world by its stable HUD even if the background changes.
                label = expected
            scene_hint = (label if label in ("monthly_card", "monthly_received") else name).upper()
            if self.game == "wuthering":
                unexpected = label in ("monthly_card", "monthly_received") and label != expected
                trigger = window.watch.check(
                    frame,
                    scene_hint,
                    conflict=unexpected,
                    waiting=bool(label and not unexpected),
                )
                if unexpected and not trigger:
                    previous = None
                    continue
                if trigger:
                    if self.advisor and escalate(trigger):
                        until = time.monotonic() + window.duration
                        previous = None
                        continue
                    break
            if not scope and (
                (expected and label != expected) or (not label and name == "unknown")
            ):
                previous = None
                continue
            if previous:
                a, page, scene = previous
                if (
                    (page, scene) == (label, name)
                    and a.session_id == frame.session_id
                    and a.frame_id + 1 == frame.frame_id
                    and a.window.display_key == frame.window.display_key
                    and (0 < frame.captured_ns - a.captured_ns < 1_000_000_000)
                ):
                    if gate:
                        import asyncio

                        status = asyncio.run(gate.inspect(self.processor, (a, frame)))
                        trace.append("node", node=gate.locator.current, status=status)
                        if status in ("external_review", "blocked", "stop"):
                            raise Review("unverified_genshin_page")
                        if status != "verified":
                            previous = None
                            continue
                        seen = gate.last.scene.lower()
                        if seen in ("door", "interact"):
                            seen = "world"
                        facts = self.steps.merge(
                            label, dict(self.reader._empty(seen), **gate.last.facts)
                        )
                    else:
                        facts = menu_pair(
                            self.reader,
                            self.steps,
                            getattr(self, "menu_evidence", None),
                            a.pixels,
                            frame.pixels,
                            label,
                            scope,
                        )
                    if not facts or (
                        expected
                        and label != expected
                        and not (scope == "radio" and facts.get("pass_max") is True)
                    ):
                        previous = None
                        continue
                    if self.game == "wuthering" and label == "kill_gap":
                        count = self.steps.defeated(label, a.pixels)
                        if count is None or count != self.steps.defeated(label, frame.pixels):
                            previous = None
                            continue
                        facts["defeated"] = count
                    if facts["scene"] != "unknown":
                        if not window.agrees(facts["scene"]):
                            window.unresolved()
                            raise Review("external_review_disagreement")
                        # Re-observe ambiguous counters, never retry the input.
                        # The original deadline also bounds loading or animation.
                        if facts["scene"] == "daily" and not expected:
                            action = planned_action(
                                self.game, facts, self.assume_points, farm=self.farm
                            )
                            if action in (
                                "inspect_activity",
                                "inspect_commissions",
                                "inspect_points",
                            ):
                                uncertain_pairs += 1
                                trace.append(
                                    "recheck", reason=action, attempt=uncertain_pairs, limit=3
                                )
                                emit(
                                    "recheck",
                                    frame,
                                    attempt=uncertain_pairs,
                                    limit=3,
                                    scene="DAILY",
                                    reason=action,
                                    intent="observe",
                                )
                                if uncertain_pairs < 3:
                                    previous = None
                                    continue
                                if self.advisor:
                                    if not window.attempted and escalate("exhausted"):
                                        until = time.monotonic() + window.duration
                                        previous = None
                                        continue
                                    window.unresolved()
                                    raise Review("unverified_activity")
                        owner.record(phase, facts["scene"].upper())
                        trace.append("observation", facts=facts)
                        emit(
                            "field",
                            frame,
                            model=self.model,
                            scene=facts["scene"].upper(),
                            facts=facts,
                        )
                        return facts, frame, trace
            previous = (frame, label, name)
        window.unresolved()
        raise Review("missing_page_evidence")

    def start(self):
        from ext_intf import FrameCapture

        with FrameCapture(
            self.profile, reference_1080=True, fps=3 if self.game == "genshin" else 4
        ) as cam:
            return self._observe(cam)[0]

    def training_target(self, last):
        """Leave only the independently verified pass page, then read the guide twice."""
        from ext_intf import FrameCapture
        from ext_intf.control import Command, InputController
        from apps.field_route import traverse

        if self.game != "wuthering" or last.get("scene") != "pass":
            raise Review("wrong_refresh_origin")
        with (
            FrameCapture(self.profile, reference_1080=True, fps=4) as cam,
            InputController(self.profile, allow_elevation=True) as ctrl,
        ):
            view, frame, trace = self._observe(cam, scope="radio" if last.get("pass_max") else None)
            if view != last:
                raise Review("pass_changed_before_refresh")
            self._check(frame)
            receipt = trace.send(ctrl, Command.for_frame(frame, "escape"), "leave_pass")
            world, frame, trace = self._observe(cam, receipt, frame, navigation=True)
            if world.get("label") == "wu_terminal":
                self._check(frame)
                receipt = trace.send(ctrl, Command.for_frame(frame, "escape"), "leave_terminal")
                world, _, _ = self._observe(cam, receipt, frame, navigation=True)
            if world.get("scene") != "world":
                raise Review("pass_exit_unverified")
        self.guard()
        final = traverse(
            self.profile,
            self.owner,
            self.model,
            self.agent.TARGET,
            self.path("exit-target"),
            supervisor=vars(self).get("supervisor"),
            guard=self.guard,
        )
        self._check(final)
        return self.model.target(final.pixels)

    def balance(self):
        from apps.field_single import read_balance

        self.guard()
        return read_balance(
            self.profile,
            self.owner,
            self.model,
            self.path("balance"),
            supervisor=vars(self).get("supervisor"),
        )

    def perform(self, action, before, plan, balance):
        self.guard()
        if self.game == "wuthering":
            from apps.wuthering import menus

            if vars(self).get("supervisor"):
                phase = (
                    "B1.events"
                    if "signin" in action
                    else "B1.pass"
                    if "pass" in action
                    else "B6.domain"
                    if action == "challenge"
                    else "B1.daily"
                )
                self.supervisor.context.update(phase=phase, intent=action)
                self.supervisor.record(phase, before.get("scene"), action)
            if action == "open_signin" and before.get("label") in (None, "wu_world"):
                return menus.check_events(self, before)
            if action == "free_clear":
                return menus.free_clear(self, before)
            if before.get("label") == "wu_tasks" and action in ("claim_activity", "claim_tiers"):
                return menus.dynamic_claim(self, action, before)
        if action == "open_daily":
            from apps.field_route import traverse

            traverse(
                self.profile,
                self.owner,
                self.model,
                self.agent.DAILY,
                self.path("daily"),
                supervisor=vars(self).get("supervisor"),
            )
            return {"ack": action, "view": self.start()}
        if action == "challenge":
            from apps.field_single import run_one

            if (plan.stage, plan.cost) != (self.agent_stage, 40):
                raise NotSent("needs_calibration")
            check = self.start()
            if (
                check != before
                or planned_action(self.game, check, self.assume_points, farm=self.farm)
                != "challenge"
            ):
                raise NotSent("daily_changed")
            self.guard()
            result = run_one(
                self.profile,
                self.owner,
                self.model,
                self.path("single"),
                stage=plan.stage,
                balance=balance,
                cost=plan.cost,
                multiplier=plan.multiplier,
                guard=self.guard,
                supervisor=vars(self).get("supervisor"),
            )
            if self.game == "wuthering" and vars(self).get("supervisor"):
                self.supervisor.context.update(phase="B1.daily", intent="verify_after_payment")
            # Persist a reconciled payment even if the daily tab is still animating.
            return dict(**result, ack=action, read_daily=True)
        route = self.steps.routes.get((action, before.get("label")))
        if not route:
            if action == "open_signin":
                return {"ack": action, "view": before, "unavailable": True}
            raise NotSent("needs_calibration_" + action)
        return self._menu(action, before, *route)

    @property
    def agent_stage(self):
        from apps.field_policy import GAMES

        return GAMES[self.game].DEFAULT

    def _menu(self, action, before, keys, moves):
        from ext_intf import FrameCapture
        from ext_intf.control import Command, InputController

        with (
            FrameCapture(self.profile, reference_1080=True, fps=4) as cam,
            InputController(self.profile, allow_elevation=True) as ctrl,
        ):
            view, f, trace = self._observe(cam, expected=keys[0])
            if view != before:
                raise NotSent("menu_changed")
            for expected, move in zip(keys[1:], moves):
                self._check(f)
                cmd = (
                    Command.for_frame(f, "escape")
                    if move == "escape"
                    else Command.for_frame(f, "click_element", move)
                )
                receipt = trace.send(ctrl, cmd, action)
                if self.game == "wuthering" and action == "open_pass":
                    scope = (
                        "radio"
                        if expected == "wu_max" or expected.startswith("wu_radio_")
                        else None
                    )
                    view, f, trace = self._observe(
                        cam, receipt, f, expected, scope=scope, navigation=True
                    )
                    if view.get("pass_max") is True:
                        break
                else:
                    view, f, trace = self._observe(cam, receipt, f, expected)
            return {"ack": action, "view": view}
