"""A closed fixture of the five-game primary handoff, never a Windows input."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch, MagicMock

from apps.growth import atomic, read
from apps.learning import GAMES
from apps.recheck_calendar import Claim, Page, at, calendar, text_page, NODES
from apps.recheck_live import RewardRunner
from apps.recheck_scope import bind, valid, game_day
from apps.learning_rechecks import checked_result
from ext_intf.control import Receipt


def frame(i, window=None):
    return NS(
        frame_id=i,
        session_id="sample",
        captured_ns=i * 500_000_000,
        origin="WGC",
        input_ready=True,
        window=window,
    )


class Specific(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.now = datetime(2026, 1, 1, 15, tzinfo=timezone.utc)

    def test_profile_binding_pending_and_reset(self):
        for game in GAMES:
            with self.subTest(game=game):
                event = dict(
                    game=game,
                    node=NODES[game],
                    mode="live",
                    subject="七日登录礼",
                    calendar_day=3,
                    at=self.now.isoformat(),
                )
                row = dict(day="2026-01-01", game=game, account="local")
                root = self.root / game
                if game == "starrail":
                    path = root / "daily.json"
                    row["game_day"] = row.pop("day")
                elif game == "nte":
                    path = root / "latest.json"
                elif game == "zzz":
                    path = root / "live-v2.json"
                    atomic(root / "monitor/profile-default/summary.json", dict(current=row))
                else:
                    path = (
                        self.root
                        / "field"
                        / game
                        / sha256(b"local").hexdigest()[:24]
                        / "daily.json"
                    )

                def write():
                    atomic(path, {"run": row} if game in ("genshin", "wuthering") else row)

                write()
                ticket = dict(
                    action="recheck_only",
                    game=game,
                    node=event["node"],
                    budget=0,
                    until=self.now.timestamp() + 86400,
                    observed_at=event["at"],
                    initiated_by="ext_agent",
                    scope=bind(event, root=self.root),
                )
                self.assertTrue(valid(ticket, root=self.root, now=self.now))
                self.assertFalse(valid(ticket, root=self.root, now=self.now + timedelta(hours=8)))
                self.assertFalse(valid(dict(ticket, budget=1), root=self.root, now=self.now))
                self.assertFalse(bind(dict(event, mode="replay"), root=self.root))
                row.update(pending="claim_signin")
                write()
                self.assertFalse(valid(ticket, root=self.root, now=self.now))
                self.assertIsNone(bind(event, root=self.root))
                row.update(pending=None, account="changed")
                write()
                self.assertFalse(valid(ticket, root=self.root, now=self.now))
        near = datetime(2026, 1, 1, 20, 30, tzinfo=timezone.utc)
        self.assertNotEqual(game_day("nte", near), game_day("wuthering", near))

    def test_dynamic_layout_negative_controls(self):
        def line(text, x=500, y=715):
            return NS(text=text, box_client=(x, y, x + 78, y + 25))

        rows = [line("每日登录礼", y=220)]
        rows += [line(v, 460 + i * 170) for i, v in enumerate(["已签到", "领取"] + ["未解锁"] * 5)]
        for game in ("zzz", "genshin"):
            self.assertEqual(
                text_page(game, rows), Page("claimable", "每日登录礼", 2, rows[2].box_client)
            )
            for bad in (
                rows[1:],
                rows[:6],
                rows + [line("购买")],
                rows + [line("领取")],
                rows + [line("补签")],
                rows[:2] + [line("领取", y=155)] + rows[3:],
            ):
                self.assertEqual(text_page(game, bad), Page())
        for cards in (
            ["领取"] * 7,
            ["可领取"] + [None] * 6,
            ["已领取", "未解锁", "领取"] + ["未解锁"] * 4,
        ):
            self.assertEqual(calendar("签到", cards, at(800, 600)), Page())

    def test_every_full_driver_with_fake_desktop(self):
        # Real queue proof protocol + command encoding. Cameras, controllers
        # and trace sinks are replaced before any adapter is instantiated.
        for game in GAMES:
            with self.subTest(game=game):
                win = NS(
                    monitor="screen",
                    client_size=(1920, 1080),
                    client_rect=(0, 0, 1920, 1080),
                    display_layout=(("screen", True, (0, 0, 1920, 1080)),),
                    game=game,
                    is_minimized=False,
                    is_foreground=True,
                    pid=1,
                    hwnd=2,
                    process_started=3,
                )
                ticket = dict(
                    game=game,
                    action="recheck_only",
                    subject="每日登录礼",
                    evidence="item",
                    request="req",
                    scope={"slot": 2},
                )
                first = {"zzz": "zzz_benefits", "genshin": "genshin_events"}.get(game, "escape")
                pages = [Page(first)]
                if first == "escape":
                    pages.append(Page("events", box=at(800, 400)))
                pages += [
                    Page("claimable", ticket["subject"], 2, at(1000, 690)),
                    Page("dismiss", box=at(800, 900)),
                    Page("claimed", ticket["subject"], 2),
                ]
                reader = MagicMock()
                reader.page.side_effect = [p for page in pages for p in (page, page)]
                log = dict(steps=[])
                with (
                    patch("ext_intf.FrameCapture") as camera,
                    patch("ext_intf.control.InputController") as ctrl,
                    patch("visual_processing.demonstration.Trace"),
                ):
                    camera.return_value.__enter__.return_value.read.side_effect = [
                        frame(i, win) for i in range(1, 40)
                    ]
                    out = ctrl.return_value.__enter__.return_value

                    def issued(f, cmd):
                        cmd.point(f)
                        return Receipt(
                            f.session_id, f.frame_id, "reviewed_click", f.captured_ns + 1000, False
                        )

                    out.perform.side_effect = issued
                    proof = RewardRunner.drive(
                        ticket,
                        Event(),
                        NS(game=game, monitor="primary"),
                        win,
                        reader,
                        lambda: None,
                        log,
                        self.root,
                        self.root,
                    )
                self.assertEqual(checked_result(ticket, proof)[0], "verified")
                self.assertEqual(sum(s["action"] == "claim" for s in log["steps"]), 1)
                self.assertEqual(out.perform.call_count, len(pages) - 1)

    def test_reopen_boundary_rejects_foreign_window_and_stale_journal(self):
        from contextlib import contextmanager
        from apps import recheck_scope

        now = datetime.now(timezone.utc)
        events = []
        game = "nte"
        row = dict(
            game=game,
            key="item",
            node="signin",
            signal="missed_reward",
            mode="live",
            at=now.isoformat(),
            calendar_day=5,
            subject="环期赠礼",
        )
        path = self.root / "state" / game / "latest.json"
        atomic(path, dict(day=game_day(game, now), account="local"))
        scope = bind(row, root=self.root / "state")
        ticket = dict(
            action="recheck_only",
            game=game,
            node=row["node"],
            evidence=row["key"],
            initiated_by="ext_agent",
            request="req",
            budget=0,
            observed_at=row["at"],
            until=now.timestamp() + 60,
            scope=scope,
            subject=row["subject"],
        )
        job = self.root / "queue-nte"
        atomic(job / "job.json", dict(scope=scope, selected=row["key"], replay=False, rows=[row]))

        @contextmanager
        def owned(profile, update):
            events.append("open")
            try:
                yield NS()
            finally:
                events.append("close")

        def validate(t):
            return recheck_scope.valid(t, root=self.root / "state")

        with (
            patch("apps.recheck_live.DATASET", self.root / "historical-fixture"),
            patch("apps.recheck_live.valid", side_effect=validate),
            patch("ext_intf.load_profile", return_value=NS(game=game)),
            patch("ext_intf.Manager") as manager,
            patch("scripts.daily_sweep.Live") as owner,
            patch("apps.recheck_live.Reader"),
            patch.object(RewardRunner, "drive") as drive,
        ):
            run = RewardRunner(self.root, lambda s: None)
            manager.return_value.status.return_value = {"state": "ON_TARGET"}
            owner.return_value.owned.side_effect = owned
            self.assertEqual(run.recheck_only(ticket, Event()), "needs_review")
            owner.return_value.owned.assert_not_called()
            manager.return_value.status.return_value = {"state": "NOT_RUNNING"}
            drive.side_effect = lambda *args: events.append("scoped") or "needs_review"
            run.recheck_only(ticket, Event())
            self.assertEqual(events, ["open", "scoped", "close"])
            self.assertTrue(run.released(game))
            atomic(path, dict(day=game_day(game, now), account="other"))
            run.recheck_only(ticket, Event())
            self.assertEqual(read(job / "route.json")["reason"], "no_matching_scope")
            self.assertEqual(owner.return_value.owned.call_count, 1)
            owner.return_value.execute.assert_not_called()

    def test_wrong_day_and_no_repeat_without_ack(self):
        c = Claim("七日签到", 4)
        p = Page("claimable", "七日签到", 3, at(800, 600))
        self.assertEqual([c.observe(frame(i), p) for i in (1, 2)], ["wait", "wrong_target"])
        c = Claim("七日签到", 3)
        c.observe(frame(1), p)
        self.assertEqual(c.observe(frame(2), p), "claim")
        self.assertEqual([c.observe(frame(i), p) for i in (3, 4)], ["wait", "wait"])
        for i in (5, 6):
            self.assertEqual(c.observe(frame(i), Page("claimed", p.title, p.day)), "wait")
        self.assertIsNone(c.after)
        with self.assertRaises(ValueError):
            c.sent(frame(2), Receipt("wrong", 2, "reviewed_click", 1_500_000_000, False))
