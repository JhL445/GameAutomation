"""Production adapter for an already open foreground game. No login or launcher."""

import time
from pathlib import Path

from apps.field_routine import NotSent, Review, planned_action
from ext_intf.reference import model_view, target_matches
from visual_processing.inspection import emit


class LivePort:
    def __init__(self, game, folder: Path, guard, assume_points=True, *, farm=False):
        from ext_intf import WindowManager, load_profile
        from scripts.run_field import GAMES, TRACES, installed
        from visual_processing.games.field_steps import Steps
        from visual_processing.games.field_tasks import FieldTasks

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

    def _observe(self, cam, receipt=None, before=None, expected=None):
        from ext_intf.feedback import validate_after
        from visual_processing.demonstration import Trace

        trace = Trace(self.path("view"), self.game, source="local", version=self.model.version)
        until = time.monotonic() + 12
        uncertain_pairs = 0
        previous = None
        while time.monotonic() < until:
            frame = cam.read()
            self._check(frame)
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
            if (expected and label != expected) or (not label and name == "unknown"):
                previous = None
                continue
            if previous:
                a, page, scene = previous
                if (
                    (page, scene) == (label, name)
                    and a.window.display_key == frame.window.display_key
                    and (0 < frame.captured_ns - a.captured_ns < 1_000_000_000)
                ):
                    facts = self.reader.pair(a.pixels, frame.pixels)
                    facts = self.steps.merge(label, facts)
                    if self.game == "wuthering" and label == "kill_gap":
                        count = self.steps.defeated(label, a.pixels)
                        if count is None or count != self.steps.defeated(label, frame.pixels):
                            previous = None
                            continue
                        facts["defeated"] = count
                    if label in self.steps.waveplate_rows:
                        left = self.steps.progress(label, a.pixels)
                        if left is None or left != self.steps.progress(label, frame.pixels):
                            previous = None
                            continue
                        facts["waveplate_task_remaining"] = left
                    if facts["scene"] != "unknown":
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
        raise Review("missing_page_evidence")

    def start(self):
        from ext_intf import FrameCapture

        with FrameCapture(self.profile, reference_1080=True, fps=4) as cam:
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
            view, frame, trace = self._observe(cam)
            if view != last:
                raise Review("pass_changed_before_refresh")
            self._check(frame)
            receipt = trace.send(ctrl, Command.for_frame(frame, "escape"), "leave_pass")
            world, _, _ = self._observe(cam, receipt, frame)
            if world.get("scene") != "world":
                raise Review("pass_exit_unverified")
        self.guard()
        final = traverse(
            self.profile,
            self.owner,
            self.model,
            self.agent.TARGET,
            self.path("exit-target"),
            guard=self.guard,
        )
        self._check(final)
        return self.model.target(final.pixels)

    def balance(self):
        from apps.field_single import read_balance

        self.guard()
        return read_balance(self.profile, self.owner, self.model, self.path("balance"))

    def perform(self, action, before, plan, balance):
        self.guard()
        if self.game == "wuthering":
            from apps.wuthering import menus

            if action == "open_signin" and before.get("label") in (None, "wu_world"):
                return menus.check_events(self, before)
            if action == "free_clear":
                return menus.free_clear(self, before)
        if action == "open_daily":
            from apps.field_route import traverse

            traverse(
                self.profile,
                self.owner,
                self.model,
                self.agent.DAILY,
                self.path("daily"),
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
            )
            return dict(**result, ack=action, view=self.start())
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
                view, f, trace = self._observe(cam, receipt, f, expected)
            return {"ack": action, "view": view}
