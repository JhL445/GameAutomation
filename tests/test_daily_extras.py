"""In-memory UI scripts. No processes, Channels or desktop."""

from contextlib import ExitStack
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

from apps.daily_extras import Visit, classify
from apps.learning import GAMES
from ext_intf import LaunchError


def line(text, x=120, y=125):
    return NS(text=text, box_client=(x, y, x + 100, y + 30))


class ExtraTests(TestCase):
    def test_ambiguous_and_paid_controls(self):
        for labels in (["删除", "全部领取"], ["系统邮件", "确认购买", "全部领取"], ["全部领取"]):
            result = classify([line(t, y=900 if t == "全部领取" else 150) for t in labels], "mail")
            self.assertNotEqual(result[0], "MAIL_ALL")
        self.assertEqual(classify([line("邮箱"), line("暂无邮件")], "mail")[0], "MAIL_EMPTY")
        self.assertEqual(
            classify([line("邮箱"), line("全部领取", y=900)], "mail", True)[0], "UNKNOWN"
        )

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        for x in ("Trace", "atomic", "lines_on", "unchanged"):
            stack.enter_context(patch("apps.daily_extras." + x))
        stack.enter_context(patch("visual_processing.WindowsOCR"))
        self.n = 0
        self.w = NS(
            hwnd=4,
            pid=5,
            process_started=6,
            display_key="primary",
            is_foreground=True,
            is_minimized=False,
            client_size=(1920, 1080),
            game="zzz",
        )
        self.page = "WORLD"
        self.sent = []
        self.ctrl = NS(perform=self.perform)

        def send(ctrl, cmd, purpose):
            self.sent.append(purpose)
            self.page = self.flow[purpose]
            return NS(state="SENT", session_id="id", frame_id=self.n, completed_ns=0)

        self.send = send
        from apps import daily_extras

        daily_extras.Trace.return_value.send.side_effect = send

    def perform(self):
        raise AssertionError("no real input")

    def read(self):
        self.n += 1
        return NS(
            window=self.w,
            session_id="id",
            frame_id=self.n,
            captured_ns=10**18 + self.n * 500000000,
            input_ready=True,
            origin="WGC",
            pixels=None,
            reference_size=None,
        ), self.page

    def visit(self, game):
        self.w.game = game
        v = Visit(
            game, self.read, self.ctrl, Mock(), lambda: None, {}, lambda: None, self.read()[0]
        )
        v.local = lambda p: {
            "INBOX": ("MAIL_ALL", (50, 900, 100, 930)),
            "ACK": ("ACK", (30, 800, 90, 860)),
        }.get(self.page, ("UNKNOWN", None))
        return v

    def test_mail_all_then_return_every_game(self):
        self.flow = dict(
            escape="MENU", MAIL_ENTRY="INBOX", MAIL_ALL="ACK", ACK="INBOX", back="WORLD"
        )
        for game in GAMES:
            self.sent.clear()
            visitor = self.visit(game)
            visitor.advisor.review.return_value = dict(
                choice="control", scene="MAIL_ENTRY", command=dict(op="click_element", x=560, y=340)
            )
            self.assertTrue(visitor.visit("mail"))
            self.assertEqual(self.sent, ["escape", "MAIL_ENTRY", "MAIL_ALL", "ACK", "back"])
            self.assertEqual(visitor.log["mail"], "claimed")

    def test_benefits_lookup_without_signin(self):
        self.flow = dict(zzz_benefits="BENEFITS", back="WORLD")
        visitor = self.visit("zzz")
        visitor.advisor.review.return_value = dict(choice="observe", scene="NO_SIGNIN")
        visitor.visit("signin")
        self.assertEqual(visitor.log["signin"], "absent")
        self.assertEqual(visitor.advisor.review.call_args.kwargs["issues"], ["zzz_benefits_lookup"])
        self.assertEqual(self.sent, ["zzz_benefits", "back"])

    def test_zzz_mail_scope(self):
        from scripts.zzz_mail import eligible

        source = dict(
            game="zzz",
            state="verified",
            daily_verified=True,
            closed=True,
            run_id="daily",
            extras=dict(mail="unverified", day="today", events=[]),
        )
        self.assertTrue(eligible(source, {}, "today"))
        self.assertFalse(eligible(source, {}, "tomorrow"))
        self.assertFalse(eligible(source, dict(day="today", state="verified"), "today"))
        self.assertFalse(eligible(source, dict(day="today", state="running"), "today"))
        source["extras"]["events"].append(dict(step="MAIL_ALL"))
        self.assertFalse(eligible(source, {}, "today"))

    def test_unavailable_mail_returns_to_daily_without_clicking(self):
        self.flow = dict(escape="MENU", MAIL_ENTRY="INBOX", back="WORLD")
        visitor = self.visit("zzz")
        visitor.local = lambda pair: (
            ("MAIL_EMPTY", None) if self.page == "INBOX" else ("MAIL_ENTRY", (530, 945, 580, 983))
        )
        visitor.visit("mail")
        self.assertEqual(visitor.log["mail"], "empty")
        self.assertEqual(self.sent, ["escape", "MAIL_ENTRY", "back"])
        visitor.advisor.review.assert_not_called()

    def test_zzz_mail_disable_and_enabled_are_separate(self):
        import numpy as np
        from visual_processing.games.zzz_extras import mail_action

        im = np.zeros((1080, 1920, 3), np.uint8)
        with patch("visual_processing.games.zzz_extras.for_image") as reader:
            labels = {"mail.title": "邮件", "mail.collect": "全部领取", "mail.other": "删除已读"}
            reader.return_value.read.side_effect = lambda key, *args, **kw: labels[key]
            self.assertIsNone(mail_action(im))
            im[1018:1041, 429:528] = 255
            im[1018:1041, 157:256] = 105
            self.assertEqual(mail_action(im), ("MAIL_EMPTY", None))
            im[1018:1041, 157:256] = 255
            action, box = mail_action(im)
            self.assertEqual(action, "MAIL_ALL")
            self.assertLess(box[2], 300)
            labels["mail.collect"] = "删除已读"
            self.assertIsNone(mail_action(im))

    def test_zzz_opaque_overlay_never_becomes_calendar(self):
        from apps.recheck_calendar import zzz_calendar

        def labels(key, *args, **kw):
            if key.startswith("benefits.count"):
                return cards[int(key[-1])]
            return {"benefits.category": "签到活动", "benefits.event": "「新活动」"}.get(key, "")

        cards = ["已领取×01"] * 3 + ["领取×01"] + ["×03"] * 3
        with patch("visual_processing.games.menu_ocr.for_image") as reader:
            reader.return_value.read.side_effect = labels
            self.assertEqual(zzz_calendar(None).day, 4)
            cards[3] = "已领取×01"
            self.assertEqual(zzz_calendar(None).kind, "claimed")
            cards[5] = "领取×03"
            self.assertEqual(zzz_calendar(None).kind, "wait")
            cards[4] = "领取×01"
            self.assertEqual(zzz_calendar(None).kind, "wait")

    def test_deferred_monthly_interrupt_after_mail(self):
        self.flow = dict(escape="MENU", MAIL_ENTRY="INBOX", back="monthly_card")
        visitor = self.visit("wuthering")
        visitor.local = lambda pair: (
            ("MAIL_EMPTY", None) if self.page == "INBOX" else ("MAIL_ENTRY", (65, 900, 135, 952))
        )
        visitor.visit("mail")
        self.assertEqual(visitor.log["mail"], "empty")
        self.assertEqual(self.sent, ["escape", "MAIL_ENTRY", "back"])
        self.assertEqual(visitor.handoff, "monthly_card")
        self.assertEqual(visitor.log["events"][-1]["step"], "return_monthly_card")

    def test_replay_rejected(self):
        visitor = self.visit("zzz")
        source = self.read()[0]
        source.origin = "REPLAY"
        with self.assertRaises(LaunchError):
            visitor.validate(source)
