"""Challenge milestones are live evidence, never permission to retry a payment."""

from contextlib import ExitStack, redirect_stdout
from copy import deepcopy
from importlib.util import find_spec
from io import StringIO
from itertools import count
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch

from apps.combo_library import ASH_TEAM, ICE_TEAM
from apps.field_live import LivePort
from apps.field_progress import ChallengeProgress
from apps.field_routine import Challenge, Review, Routine
from scripts.field_daily import Offline, scenario


def record(progress, step, scene, count=2):
    trace = SimpleNamespace(directory=progress.root / "001-single" / "one" / step)
    progress.segment(trace, scene)
    for i in range(1, count + 1):
        progress.frame(SimpleNamespace(session_id=step, frame_id=i, captured_ns=i * 100))


class StagedPort(Offline):
    """The port uses the ordinary fixture for balances and final daily receipts."""

    reports_field_stages = True
    folder = Path("fixture")
    fail = None

    def perform(self, action, before, plan, balance, *, progress=None):
        row = super().perform(action, before, plan, balance)
        if action != "challenge":
            return row
        scenes = [
            "TEAM",
            "START",
            "FIGHT",
            "CLEAR",
            "TRUNK" if self.game == "genshin" else "CHEST",
            "IN_RANGE",
            "TREE" if self.game == "genshin" else "REWARD",
            "RESIN" if self.game == "genshin" else "SINGLE",
            "LOOT" if self.game == "genshin" else "SETTLED",
            "BALANCE",
        ]
        for index, scene in enumerate(scenes):
            if self.fail == scene:
                record(progress, str(index), scene, 1)
                raise Review("timeout")
            record(progress, str(index), scene)
            progress.pair(scene)
            progress.pair(scene)  # Duplicate recognition cannot create a second transition.
        if self.fail == "bad_delta":
            row["balance_after"] += 1
        if self.fail == "daily":
            row.pop("view")
            row["read_daily"] = True
        return row

    def start(self, *, progress=None):
        if progress is not None:
            record(progress, "recheck", "DAILY")
            raise Review("cannot_read_daily")
        return super().start()


class ChallengeCheckpoints(TestCase):
    def exercise(self, game, fail=None):
        ctx, rows = scenario(game, "normal")
        port = StagedPort(game, rows)
        port.fail = fail
        self.saved = []
        run = Routine(ctx, "production", save=lambda r: self.saved.append(deepcopy(r)))
        return run.run(port)

    def test_live_checkpoints_precede_ledger_update_and_survive_three_rounds(self):
        for game in ("genshin", "wuthering"):
            report = self.exercise(game)
            self.assertEqual((report["stop"], report["spent"]), ("finish", 120))
            batches = [r for r in report["events"] if r["action"] == "challenge"]
            self.assertEqual(len(batches), 3)
            for batch in batches:
                rows = batch["checkpoints"]
                self.assertEqual(
                    [v["phase"] for v in rows],
                    [
                        "entry",
                        "matched",
                        "combat",
                        "cleared",
                        "seek",
                        "prompt",
                        "interaction",
                        "payment",
                        "result",
                        "balance",
                        "settled",
                    ],
                )
                self.assertEqual(
                    [v["node"] for v in rows],
                    (["entry", "combat", "combat", "seek", "seek"] + ["pay"] * 5 + ["daily"])
                    if game == "genshin"
                    else ["team", "C2"] + ["C4"] * 6 + ["C5", "C5", "C6"],
                )
            staged = [
                r for r in self.saved if r["events"][-1].get("checkpoints") and r["spent"] == 0
            ]
            self.assertEqual(len(staged), 10)
            self.assertTrue(all(r["pending"] == "challenge" for r in staged))
            self.assertEqual(staged[-1]["events"][-1]["checkpoints"][-1]["phase"], "balance")

    def test_error_keeps_the_trace_and_last_confirmed_pair(self):
        for game, failed, phase, node in (
            ("genshin", "FIGHT", "matched", "combat"),
            ("genshin", "IN_RANGE", "seek", "seek"),
            ("genshin", "LOOT", "payment", "pay"),
            ("wuthering", "REWARD", "prompt", "C4"),
            ("wuthering", "BALANCE", "result", "C5"),
            ("wuthering", "bad_delta", "balance", "C5"),
        ):
            with self.subTest(game=game, failed=failed):
                report = self.exercise(game, failed)
                self.assertEqual((report["pending"], report["spent"]), ("challenge", 0))
                error = report["failure"]
                self.assertEqual((error["phase"], error["node"]), (phase, node))
                last = error["last_confirmed"]
                self.assertEqual((last["previous_frame_id"], last["frame_id"]), (1, 2))
                if failed != "bad_delta":
                    self.assertEqual((error["expected"], error["frame_id"]), (failed, 1))
                    self.assertNotIn("previous_frame_id", error)
                    self.assertNotEqual(error["session_id"], last["session_id"])
                    self.assertEqual(error["trace"], "001-single/one/" + error["session_id"])

    def test_post_payment_failure_does_not_reopen_the_transaction(self):
        for game in ("genshin", "wuthering"):
            r = self.exercise(game, "daily")
            self.assertEqual((r["pending"], r["spent"], r["daily"]), (None, 40, False))
            self.assertTrue(r["progress_guard"]["verify_first"])
            error = r["failure"]
            self.assertEqual((error["expected"], error["phase"]), ("DAILY", "settled"))
            self.assertEqual(error["session_id"], "recheck")

    def test_reject_missing_cross_session_and_out_of_order_proof(self):
        updates = []
        progress = ChallengeProgress("test", updates.append)
        record(progress, "entry", "TEAM", 1)
        with self.assertRaises(ValueError):
            progress.pair("TEAM")
        progress.frame(SimpleNamespace(session_id="other", frame_id=2, captured_ns=200))
        with self.assertRaises(ValueError):
            progress.pair("TEAM")
        record(progress, "other", "RESIN")
        with self.assertRaises(ValueError):
            progress.pair("RESIN")
        with self.assertRaises(ValueError):
            progress.reconcile()
        self.assertEqual(updates, [])

    def test_legacy_atomic_report_has_no_synthetic_frame_checkpoints(self):
        for game in ("genshin", "wuthering"):
            ctx, rows = scenario(game, "normal")
            r = Routine(ctx, "replay").run(Offline(game, rows))
            self.assertEqual(r["stop"], "finish")
            self.assertFalse(any("checkpoints" in v for v in r["events"]))


@skipUnless(find_spec("cv2"), "capture dependencies")
class LiveWiring(TestCase):
    """Exercise both real trial functions. Replace all device and perception I/O."""

    def test_single_domain_via_live_port(self):
        for game in ("genshin", "wuthering"):
            with (
                self.subTest(game=game),
                TemporaryDirectory() as tmp,
                ExitStack() as stack,
            ):
                ctx, rows = scenario(game, "normal")
                before = next(r["view"] for r in rows if r["ack"] == "open_daily")
                port = LivePort.__new__(LivePort)
                port.folder, port.serial = Path(tmp), 0
                port.game, port.owner = game, (1, 2, 3)
                port.profile = SimpleNamespace(game=game, monitor="demo")
                port.assume_points, port.farm = True, False
                port.start, port.guard = Mock(return_value=before), Mock()
                model = port.model = Mock(game=game, version=ctx["version"])
                model.match.side_effect = lambda image, label, *args: label != "SOLO"
                model.party.return_value = ICE_TEAM if game == "genshin" else ASH_TEAM
                model.daily.return_value = before
                model.read.return_value = ("CLEAR", None)
                model.resin.return_value = model.payment.return_value = 160
                model.target.return_value = {"verified": True}
                window = SimpleNamespace(
                    game=game,
                    pid=1,
                    hwnd=2,
                    process_started=3,
                    is_foreground=True,
                    window_mode="fullscreen_like",
                )
                ids = count(1)

                def frame(ids=ids, window=window):
                    number = next(ids)
                    return SimpleNamespace(
                        session_id="sample",
                        frame_id=number,
                        captured_ns=2_000_000_000 + number * 100_000_000,
                        window=window,
                        pixels=None,
                        input_ready=True,
                    )

                def segment(folder, *args, **kwargs):
                    trace = Mock(directory=folder)
                    trace.send.return_value = SimpleNamespace(completed_ns=0, action="fixture")
                    return trace

                def replace(target, **kwargs):
                    return stack.enter_context(patch(target, **kwargs))

                stack.enter_context(redirect_stdout(StringIO()))
                for module in ("apps.field", "apps.field_route"):
                    replace(module + ".Trace", side_effect=segment)
                    for key in (
                        "Command",
                        "validate_after",
                        "InputController",
                        "target_matches",
                        "model_view",
                    ):
                        replace(module + "." + key)
                replace("cv2.setNumThreads")
                replace("apps.field_match.ready", return_value=True)
                # The live seek route now reads a VP observation before steering.
                # Exercise both levels and both exposures, replacing pixels only.
                from visual_processing.levels import Perception

                reads = []

                async def prompt(f, *, level, requested):
                    reads.append((f.frame_id, level))
                    scene = "TREE" if f.window.game == "genshin" else "CLEAR"
                    o = Perception(f, scene=scene, detail=level, requested=requested)
                    o.facts["interaction_prompt"] = True
                    o.confidence.finish(o)
                    return o

                replace("apps.field_tracking.VisualProcessor").return_value.process = prompt
                replace("apps.field_route.time.sleep")
                replace("apps.field_single.Counter")
                replace("visual_processing.games.resource.Counter")
                replace(
                    "apps.field_single.tab_balance",
                    side_effect=([160, 160] if game == "wuthering" else []) + [120, 120],
                )
                cam = replace("apps.field_route.FrameCapture").return_value.__enter__.return_value
                cam.read.side_effect = frame
                stream = replace("apps.field.LatestStream").return_value.__enter__.return_value
                opener = 1
                if game == "wuthering":
                    # The activation pass verifies the opener independently of entry.
                    model.read.side_effect = (
                        [("START", 1)] * 2 + [("FIGHT", 1)] * 2 + [("CLEAR", None)] * 8
                    )
                    replace("apps.wuthering.reflex.Trace", side_effect=segment)
                    replace("apps.wuthering.reflex.InputController")
                    stream = replace(
                        "apps.wuthering.reflex.LatestStream"
                    ).return_value.__enter__.return_value
                stream.take.side_effect = [
                    (frame(), state)
                    for state in (
                        (("START", opener), ("FIGHT", opener), ("CLEAR", None))
                        if game == "genshin"
                        else (("CLEAR", None),)
                    )
                    for _ in range(2)
                ]
                replace(
                    "apps.field.PreparedGesture",
                    return_value=Mock(sent_ns=1, ready=True),
                )
                updates = []
                progress = ChallengeProgress(port.folder, updates.append)
                result = port.perform(
                    "challenge",
                    before,
                    Challenge(port.agent_stage, 40),
                    160,
                    progress=progress,
                )
                self.assertTrue(result["settled"])
                self.assertEqual([level for _, level in reads], ["L1", "L3"] * 2)
                self.assertEqual(len({n for n, _ in reads}), 2)
                self.assertEqual(
                    [r["phase"] for r in updates],
                    [
                        "entry",
                        "matched",
                        "combat",
                        "cleared",
                        "prompt",
                        "interaction",
                        "payment",
                        "result",
                        "balance",
                    ],
                )
                self.assertEqual(
                    updates[3]["trace"],
                    "001-single/one/combat/" + ("02" if game == "genshin" else "actions/cleared"),
                )
                self.assertEqual(updates[-2]["trace"], "001-single/one/claim/02")
                self.assertEqual(updates[-1]["trace"], "001-single/after_balance/01")
