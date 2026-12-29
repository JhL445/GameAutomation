"""Only in-memory observations and fake ports. Never open a capture or input helper."""

import asyncio
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from apps.field_live import LivePort, menu_pair
from apps.field_routine import NotSent, Review
from apps.wuthering import menus
from apps.wuthering.supervision import Entry, login_prompt
from tests.test_observation import sample
from visual_processing.games.waveplate_ocr import monthly_receipt


def frame(n):
    return sample(n, game="wuthering", pixels=np.zeros((1080, 1920, 3), np.uint8))


TEMPLATE = {
    "game": "wuthering",
    "scene": "daily",
    "activity": 0,
    "label": "login_ready",
    "claimed_tiers": 0,
    "claimable": False,
    "task_ready": True,
    "waveplate_task_remaining": 180,
}
LOGIN = {
    **TEMPLATE,
    "label": "wu_tasks",
    "ready_task": "login",
    "ready_points": [20],
    "due": [],
}
RECEIVED = {
    **TEMPLATE,
    "activity": 20,
    "label": "tier20_ready",
    "claimable": True,
    "task_ready": None,
}
LIST = {
    "game": "wuthering",
    "scene": "menu",
    "label": "events_unknown",
    "event_entries": ["远方来客", "旧日故事", "全息战略", "回归邀约"],
}
WORLD = {"game": "wuthering", "scene": "world", "label": "wu_world"}
TERMINAL = {"game": "wuthering", "scene": "menu", "label": "wu_terminal"}


class WuMenuTests(TestCase):
    def test_missing_model_does_not_accept_receipt(self):
        with patch("visual_processing.l3_ocr.recognizer", return_value=None):
            self.assertFalse(monthly_receipt(frame(1).pixels))

    def test_confirmed_card_only_and_no_second_claim(self):
        steps = Mock(pages={})
        steps.identify.return_value = None
        owner = Mock()
        owner.window.return_value.watch.check.return_value = None
        guard = Entry(owner)
        with patch(
            "visual_processing.games.waveplate_ocr.monthly_receipt", return_value=True
        ) as detect:
            self.assertIsNone(asyncio.run(login_prompt(frame(1), steps, None)))
            detect.assert_not_called()
            guard.sent_once("monthly_card")
            name = asyncio.run(login_prompt(frame(2), steps, None, pending=guard.pending))
            self.assertEqual(name, "monthly_received")
            self.assertEqual(guard.observe(frame(2), name), "wait")
            self.assertEqual(guard.observe(frame(4), name), "wait")
            self.assertEqual(guard.observe(frame(5), name), "send")
            guard.sent_once(name)
            self.assertFalse(guard.pending)
            self.assertEqual(guard.expected, {"WORLD"})

    def test_login_semantics_are_symmetric_and_strict(self):
        self.assertTrue(menus.same_login_claim(TEMPLATE, LOGIN))
        self.assertTrue(menus.same_login_claim(LOGIN, TEMPLATE))
        for changes in (
            {"waveplate_task_remaining": None},
            {"waveplate_task_remaining": 120},
            {"ready_points": [20, 30]},
            {"ready_task": "echo"},
            {"activity": 20},
            {"pending": True},
            {"due": [1]},
            {"game": "genshin"},
        ):
            self.assertFalse(menus.same_login_claim(TEMPLATE, {**LOGIN, **changes}))

    @patch("ext_intf.control.InputController")
    @patch("ext_intf.FrameCapture")
    def test_switch_reader_at_claim_only_sends_once(self, *_):
        for first, second in [(TEMPLATE, LOGIN), (LOGIN, TEMPLATE)]:
            trace = Mock()
            port = Mock()
            port._observe.side_effect = [
                (second, frame(1), trace),
                (RECEIVED, frame(2), trace),
            ]
            self.assertEqual(menus.dynamic_claim(port, "claim_activity", first)["view"], RECEIVED)
            trace.send.assert_called_once()
            self.assertEqual(port._observe.call_count, 2)

    @patch("ext_intf.control.InputController")
    @patch("ext_intf.FrameCapture")
    def test_unchanged_or_ambiguous_is_not_a_second_press(self, *_):
        port, trace = Mock(), Mock()
        port._observe.return_value = ({**LOGIN, "ready_task": "echo"}, frame(1), trace)
        with self.assertRaises(NotSent):
            menus.dynamic_claim(port, "claim_activity", TEMPLATE)
        trace.send.assert_not_called()
        port._observe.side_effect = [
            (LOGIN, frame(1), trace),
            (TEMPLATE, frame(2), trace),
        ]
        with self.assertRaises(Review):
            menus.dynamic_claim(port, "claim_activity", TEMPLATE)
        trace.send.assert_called_once()

    def test_previous_campaign_badge_is_not_a_receipt(self):
        reader, steps, evidence = Mock(), Mock(waveplate_rows={}), Mock()
        reader.pair.return_value = {"game": "wuthering", "scene": "unknown"}
        evidence.pair.return_value = None
        view = menu_pair(reader, steps, evidence, None, None, "wu_checked", "events")
        self.assertEqual(view["scene"], "menu")
        self.assertIsNone(view["signin"])
        steps.merge.assert_not_called()

    def test_no_scroll_on_calendar_overlay_or_readable_candidate(self):
        self.assertTrue(menus.list_scan(LIST))
        for changes in (
            {"label": "events_reward"},
            {"calendar": ["待签到"] * 7},
            {"event_entries": ["活动预告"]},
            {"event_name": "签到"},
            {"event_entries": [*LIST["event_entries"], "旷野赠礼"]},
        ):
            self.assertFalse(menus.list_scan({**LIST, **changes}))

    @patch("ext_intf.control.InputController")
    @patch("ext_intf.FrameCapture")
    def test_one_local_scroll_and_one_review_before_world(self, *_):
        port, trace = Mock(), Mock()
        port.steps.pages = {
            "wu_terminal": (None, None, {(457, 83, 496, 125): None}),
            "wu_events": (),
        }
        bottom = {**LIST, "event_entries": [*LIST["event_entries"], "新版本内容专题"]}
        views = [WORLD, TERMINAL, LIST, bottom, TERMINAL, WORLD]
        port._observe.side_effect = [(v, frame(i + 1), trace) for i, v in enumerate(views)]

        def review(p, cam, ctrl, view, f, t, names, *, pages):
            self.assertEqual(pages, [LIST["event_entries"], bottom["event_entries"]])
            self.assertEqual(names, [])
            return view, f, t, {"status": "unverified"}

        with patch.object(menus, "inspect_rotation", side_effect=review) as handoff:
            result = menus.check_events(port, WORLD)
        self.assertEqual(result["rotation"]["status"], "unverified")
        self.assertEqual(result["view"], WORLD)
        handoff.assert_called_once()
        self.assertEqual(
            [c.args[1].operation for c in trace.send.call_args_list],
            ["escape", "click_element", "wu_events_down", "escape", "escape"],
        )

    def test_partial_template_requests_fresh_pair_l3(self):
        port = object.__new__(LivePort)
        port.game, port.advisor, port.model = "wuthering", None, None
        port.assume_points, port.farm, port._check = True, False, Mock()
        port.supervisor = Mock(context={"phase": "B1.daily"})
        window = port.supervisor.window.return_value
        window.gate.result = None
        window.watch.check.return_value = window.interruption.observe.return_value = None
        port.reader, port.steps, cam = Mock(), Mock(), Mock()
        port.reader.scene.return_value = "daily"
        port.steps.identify.side_effect = [None, "login_ready"]
        cam.read.side_effect = [frame(1), frame(2)]
        with (
            patch("apps.field_live.menu_pair", return_value=LOGIN) as read,
            patch("apps.field_live.emit"),
        ):
            result, final, _ = port._read_menu(cam, Mock(), {}, None, None, None, None, False, None)
        self.assertEqual(result, LOGIN)
        self.assertIsNone(read.call_args.args[5])
        self.assertEqual(final.frame_id, 2)
        window.ask.assert_not_called()

    def test_claimable_card_cannot_be_reported_as_already_claimed(self):
        owner = Mock()
        window = owner.window.return_value
        window.gate.result = {"choice": "rejoin", "scene": "SIGNIN_CLAIMED"}
        window.gate.delegation.completed = False
        cam = Mock()
        cam.read.return_value = frame(2)
        view = {
            **LIST,
            "calendar": ["已领取", "可领取"] + ["待签到"] * 5,
            "event_name": "限时赠礼",
        }
        port = Mock(supervisor=owner)
        port._observe.return_value = (view, frame(3), Mock())
        summary = menus.inspect_rotation(port, cam, Mock(), view, frame(1), Mock())[3]
        self.assertEqual(summary["status"], "unverified")
        owner.confirm.assert_not_called()

    def test_only_named_navigation_can_settle_early(self):
        delay = menus.navigation_delay
        self.assertEqual(delay("escape", "wu_world", None), 250_000_000)
        self.assertEqual(delay("reviewed_click", None, "events"), 250_000_000)
        self.assertEqual(delay("wu_events_down", None, "events"), 750_000_000)
        self.assertEqual(delay("reviewed_click", None, "tier_popup"), 750_000_000)
        self.assertEqual(delay("escape", None, None), 750_000_000)
