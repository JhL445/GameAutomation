"""Offline regression for the daily task panel, receipt and one-shot branch."""

from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

from apps import temporary_branch
from apps.claude_channel import validate_answer
from apps.field_live import LivePort
from apps.wuthering.menus import verified_task_points
from apps.wuthering.temporary import Repair, attempt
from visual_processing.games.field_tasks import _activity_score, _ConflictingReadings
from visual_processing.games.wuthering_daily import daily_details


class DailyEvidence(TestCase):
    def test_effect_does_not_change_numeric_activity(self):
        def score(*values):
            return _activity_score(NS(read=Mock(side_effect=values)), [], r"(0|[1-9]\d{0,2})")

        self.assertEqual(score("", "0.", "0"), 0)
        self.assertIsNone(score("", "0.", ""))
        self.assertIsNone(score("10.", "10.", ""))
        with self.assertRaises(_ConflictingReadings):
            score("0.", "10", "0")

    @patch("visual_processing.games.wuthering_daily._match", return_value=True)
    @patch("visual_processing.games.wuthering_daily.tiers", return_value=(0, []))
    @patch("visual_processing.games.wuthering_daily.daily_rows")
    def test_score_artifact_cannot_erase_wave_count(self, rows, *_):
        rows.return_value = [
            dict(title="登录游戏", ratio="1/1", button="领取"),
            dict(title="累计消耗180点结晶波片", ratio="0/180", button="前往"),
        ]
        values = {
            "bundle.0.name": "登录游戏",
            "bundle.0.count": "1/1",
            "bundle.0.points": ")+20",
            "bundle.0.button": "领取",
        }
        lines = NS(read=lambda key, box: values.get(key, ""))
        first = daily_details(None, {}, 0, lines)
        self.assertEqual((first["ready_task"], first["waveplate_task_remaining"]), ("login", 180))
        self.assertNotIn("ready_points", first)
        values["bundle.0.inner"] = "+20"
        self.assertEqual(daily_details(None, {}, 0, lines)["ready_points"], [20])

    def test_simultaneous_free_claims_are_one_receipt(self):
        before = dict(ready_task="login", activity=0, ready_points=[20, 40, 50, 60])
        self.assertTrue(verified_task_points(before, dict(activity=60)))
        self.assertFalse(verified_task_points(before, dict(activity=55)))
        before = dict(
            ready_task="waveplate",
            activity=40,
            waveplate_task_remaining=0,
            bundled_task="echo",
            claimed_tiers=2,
        )
        result = dict(activity=120, claimed_tiers=2, due=[3, 4, 5], claimable=True)
        self.assertTrue(verified_task_points(before, result))
        self.assertFalse(verified_task_points(before, dict(result, due=[5])))


class RepairFlow(TestCase):
    def setUp(self):
        self.basis = dict(title="完成新任务", button="领取", ratio="2/2", points="+10", activity=0)
        self.facts = dict(
            game="wuthering",
            scene="daily",
            label="wu_tasks",
            activity=0,
            claimed_tiers=0,
            due=[],
            claimable=False,
            task_ready=None,
        )
        self.expression = "'claim_activity' if title == '完成新任务' and button == '领取' else None"
        self.advisor = NS(
            bound_game="wuthering", mode="replay", cfg=NS(tool_access="full"), cancel=None
        )
        self.decision = {"choice": "retry", "scene": "DAILY"}
        self.owner = Mock(context={"phase": "B1.daily", "intent": "open_daily"}, preserve=False)
        self.trace = Mock()

    def test_unsupported_code_in_either_arm_is_rejected(self):
        for text in (
            "'claim_activity'",
            "f() if title == '' else None",
            "'claim_activity' if button == '领取' else title.upper()",
        ):
            with self.assertRaises(ValueError):
                temporary_branch.decide(text, self.basis)

    def test_cannot_patch_pending_or_wrong_game_or_held(self):
        for facts in (
            dict(self.facts, pending=True),
            dict(self.facts, game="genshin"),
            dict(self.facts, complete=True),
        ):
            self.assertFalse(
                attempt(NS(), self.owner, self.decision, None, None, facts, self.trace)
            )
        self.assertFalse(
            attempt(NS(), self.owner, {"choice": "hold"}, None, None, self.facts, self.trace)
        )
        for advisor in (
            NS(cfg=NS(tool_access="restricted")),
            NS(cfg=self.advisor.cfg, bound_game="zzz"),
        ):
            self.assertIsNone(
                temporary_branch.propose(
                    advisor,
                    None,
                    game="wuthering",
                    phase="B1.daily",
                    intent="open_daily",
                    source=[],
                    fields={},
                    rules="",
                    trace=self.trace,
                )
            )

    def test_branch_does_not_override_an_incomplete_task_or_stale_frame(self):
        repair = Repair("ref", self.expression, self.basis, 42)
        self.assertIsNone(repair.pair(NS(captured_ns=42), None, self.facts, {}))
        partial = dict(self.basis, ratio="1/2")
        with (
            patch("apps.wuthering.temporary.fields", return_value=partial),
            patch("apps.wuthering.temporary.for_image"),
            patch("apps.wuthering.temporary.daily_details", return_value=dict(claimable=False)),
        ):
            self.assertIsNone(repair.replay(None, self.facts, {}))
            self.assertIsNone(
                Repair("ref", self.expression, partial, 0).replay(None, self.facts, {})
            )

    def test_live_loop_replays_failed_pair_and_requires_new_pair(self):
        # Simulate only capture and the channel. Exercise the actual local reader loop.
        port = object.__new__(LivePort)
        port.game, port.advisor, port.supervisor = "wuthering", self.advisor, self.owner
        port.model = None
        port.assume_points, port.farm, port.guard, port._check = False, True, Mock(), Mock()
        port.reader = NS(scene=lambda im: "daily")
        port.steps = NS(identify=lambda im: None, pages={})
        window = self.owner.window.return_value
        window.gate.result = None
        window.gate.adaptation = window.gate.reading_receipt = None
        window.watch.check.return_value = window.interruption.observe.return_value = None
        window.watch.attempts = 0
        window.attempted, window.duration = False, 12

        def retry(*args, **kwargs):
            window.attempted, window.gate.result = True, self.decision
            return True

        window.ask.side_effect = retry

        def frame(i):
            return NS(
                captured_ns=100 + i,
                pixels=i,
                frame_id=i,
                session_id="offline",
                window=NS(game="wuthering", display_key=0),
                origin="REPLAY",
                input_ready=False,
            )

        camera = NS(read=Mock(side_effect=[frame(i) for i in range(1, 11)]))

        def answer(root, cfg, event, image, cancel):
            ref = event["ref"]
            reply = dict(ref=ref, scene="DAILY", choice="propose_patch", reason=self.expression)
            return validate_answer(event, reply), dict(
                channel_ref=ref, session_verified=True, frame_read=True
            )

        with (
            patch("apps.field_live.menu_pair", return_value=self.facts),
            patch("apps.field_live.emit"),
            patch("visual_processing.games.menu_ocr.interruption"),
            patch("apps.wuthering.temporary.fields", return_value=self.basis),
            patch("apps.wuthering.temporary.for_image"),
            patch(
                "apps.wuthering.temporary.daily_details",
                side_effect=lambda *_: dict(claimable=False),
            ),
            patch("apps.terra.preview", return_value=b"offline"),
            patch("apps.claude_transport.resident", return_value="mock"),
            patch("apps.claude_transport.send_event", side_effect=answer) as send,
        ):
            result, last, _ = port._read_menu(
                camera, self.trace, {}, None, None, None, None, False, None
            )
        self.assertEqual(
            (last.frame_id, result["ready_task"], result["ready_points"]), (10, "temporary", [10])
        )
        self.assertEqual(result["temporary_ref"], port.daily_repair.ref)
        self.assertTrue(verified_task_points(result, dict(activity=10)))
        send.assert_called_once()
        window.ask.assert_called_once()
        self.assertFalse(
            attempt(port, self.owner, self.decision, None, None, self.facts, self.trace)
        )
