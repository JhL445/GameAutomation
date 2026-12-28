"""Offline foreground handoff. Fixture adapter never opens a game."""

from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import time
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from apps import learning_queue as queue, learning_rechecks as checks
from apps.growth import atomic, read
from apps.learning import GAMES


class Rechecks(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        live = patch.object(queue, "LIVE", root)
        live.start()
        self.addCleanup(live.stop)
        inbox = patch.object(queue, "design_inbox", return_value={})
        inbox.start()
        self.addCleanup(inbox.stop)
        self.run = uuid4().hex
        self.folder = root / self.run
        self.cancel = Event()
        self.runner = Mock()
        self.runner.released.return_value = True

    def add(self, game, *, decision="RECHECK", replay=False, waiting=False, **data):
        job = self.folder / ("queue-" + game)
        key = uuid4().hex[:24]
        row = dict(
            key=key,
            game=game,
            node="signin",
            at="today",
            subject="签到",
            signal="missed_reward",
            attempted=True,
            first={"frame_id": 22},
            reason="check",
            mode="replay" if replay else "live",
            decision=decision,
            until=time() + 3600,
            review=dict(ref="ch", frame_read=True, request="request", ms=1),
        )
        row.update(data)
        queue.disposition(row)
        payload = dict(
            game=game,
            replay=replay,
            errors=[],
            selected=key,
            released_at=time(),
            rows=[row],
            binding="dedicated",
        )
        atomic(job / "job.json", payload)
        if not waiting:
            queue.finish(job, payload)
        return job

    def serve(self):
        return checks.serve_next(self.run, self.runner, self.cancel)

    def test_last_worker_opens_serial_batch_once(self):
        jobs = [self.add(game, waiting=game == "nte") for game in GAMES]
        self.assertIsNone(self.serve())
        checks.seal(self.run, {g: {"status": "done"} for g in reversed(GAMES)})
        self.assertIsNone(self.serve())
        self.runner.recheck_only.assert_not_called()
        queue.finish(jobs[-1], read(jobs[-1] / "job.json"))
        self.assertEqual(read(self.folder / "design.json")["rechecks"]["next"], "nte")
        self.runner.recheck_only.side_effect = lambda ticket, cancel: dict(
            state="already_claimed",
            game=ticket["game"],
            request=ticket["request"],
            evidence=ticket["evidence"],
            pending=False,
            sent=False,
            scope_verified=True,
            after=dict(first=50, last=51, state="claimed"),
        )
        for g in reversed(GAMES):
            self.assertEqual(self.serve(), "already_claimed")
            t = self.runner.recheck_only.call_args.args[0]
            self.assertEqual((t["game"], t["action"], t["budget"]), (g, "recheck_only", 0))
        self.assertIsNone(self.serve())
        self.assertEqual(self.runner.recheck_only.call_count, 5)
        report = read(self.folder / "design.json")
        self.assertEqual(report["rechecks"]["state"], "finished")
        self.assertFalse(report["design"] or report["plans"])
        self.assertTrue(
            all(
                stats["closed_rechecks"] == 1 and stats["design"] == 0
                for stats in report["games"].values()
            )
        )

    def test_round_drains_five_only_after_last_release(self):
        from apps.sweep import run_queue

        timeline = []
        primary = Mock()
        primary.execute.return_value = ("done", "ok")
        primary.released.return_value = True
        jobs = {}

        def released(game, run):
            self.assertEqual(run, self.run)
            timeline.append(("primary", game))
            jobs[game] = self.add(game, waiting=game == "nte")

        def dispatch(ticket, cancel):
            timeline.append(("reopen", ticket["game"]))
            return "needs_review"

        self.runner.recheck_only.side_effect = dispatch

        def finish(run, rows):
            checks.seal(run, rows)
            self.assertEqual(
                read(self.folder / "design.json")["rechecks"]["state"], "await_reviews"
            )
            self.runner.recheck_only.assert_not_called()
            queue.finish(jobs["nte"], read(jobs["nte"] / "job.json"))
            outcome = checks.finish_round(
                run, self.cancel, runner=self.runner, wait=0, update=lambda s: None
            )
            self.assertEqual(outcome["unresolved"], list(GAMES))
            checks.finish_round(run, self.cancel, runner=self.runner, wait=0)

        run_queue(
            primary,
            self.cancel,
            lambda s: None,
            games=GAMES,
            run_id=self.run,
            folder=self.folder,
            on_release=released,
            on_finish=finish,
        )
        self.assertEqual(timeline, [(kind, g) for kind in ("primary", "reopen") for g in GAMES])

    def test_review_after_deadline_cannot_start_an_old_game(self):
        job = self.add("nte", waiting=True)
        checks.seal(self.run, {"nte": {"status": "done"}})
        report = checks.finish_round(self.run, self.cancel, runner=self.runner, wait=0)
        self.assertEqual(report["state"], "timed_out")
        queue.finish(job, read(job / "job.json"))
        self.assertIsNone(self.serve())
        self.runner.recheck_only.assert_not_called()

    def test_same_proof_contract_for_each_game(self):
        for game in GAMES:
            with self.subTest(game=game):
                ticket = dict(
                    action="recheck_only",
                    game=game,
                    evidence=game + "-item",
                    request=game + "-review",
                )
                answer = dict(
                    game=game,
                    evidence=ticket["evidence"],
                    request=ticket["request"],
                    state="verified",
                    scope_verified=True,
                    free=True,
                    sent=True,
                    pending=False,
                    before=dict(first=10, last=11, state="claimable"),
                    receipt_frame=11,
                    after=dict(first=15, last=16, state="claimed"),
                )
                state, proof = checks.checked_result(ticket, answer)
                self.assertEqual((state, proof["after"]), ("verified", [15, 16]))
                for override in (
                    dict(request="stale"),
                    dict(game="wrong"),
                    dict(evidence="missing"),
                    dict(scope_verified=False),
                    dict(pending=True),
                    dict(receipt_frame=10),
                    dict(after=dict(first=10, last=11, state="claimed")),
                    dict(free=False),
                    dict(after=None),
                    dict(sent=False),
                ):
                    self.assertEqual(
                        checks.checked_result(ticket, dict(answer, **override))[0], "needs_review"
                    )
                self.assertEqual(
                    checks.checked_result(dict(ticket, action="replay_only"), answer)[0],
                    "needs_review",
                )

    def test_completion_cannot_imply_paid_or_unconfirmed_reward(self):
        for game in GAMES:
            self.add(game)
        checks.seal(self.run, {game: {"status": "done"} for game in GAMES})

        def claim(ticket, cancel):
            game = ticket["game"]
            if game == "nte":
                return "verified"
            return dict(
                state="verified",
                game=game,
                request=ticket["request"],
                sent=True,
                evidence=ticket["evidence"],
                scope_verified=True,
                before=dict(first=40, last=41, state="claimable"),
                receipt_frame=41,
                after=dict(
                    first=40 if game == "zzz" else 51,
                    last=41 if game == "zzz" else 52,
                    state="claimed",
                ),
                free=game != "wuthering",
                pending=game == "genshin",
            )

        self.runner.recheck_only.side_effect = claim
        for _ in GAMES:
            self.serve()
        summary = read(self.folder / "design.json")["rechecks"]
        self.assertEqual(summary["state"], "finished")
        self.assertEqual(summary["verified"], ["starrail"])
        self.assertEqual(summary["unresolved"], list(GAMES[1:]))
        self.assertIsNone(self.serve())

    def test_missing_job_or_damaged_receipt_blocks_dispatch(self):
        job = self.add("nte")
        checks.seal(self.run, {"nte": {"status": "review"}, "zzz": {"status": "done"}})
        self.assertIsNone(self.serve())
        self.add("zzz")
        atomic(job / "recheck.json", {"state": "verified"})
        self.assertIsNone(self.serve())
        self.runner.recheck_only.assert_not_called()

    def test_held_and_history_cannot_dispatch(self):
        self.add("nte", replay=True)
        self.add("zzz", decision="TRANSITION")
        self.add("starrail", repeated=True)
        self.add("genshin", backlog=True)
        self.add("wuthering", until=1)
        checks.seal(self.run, {g: {"status": "review"} for g in GAMES})
        self.assertIsNone(self.serve())
        self.runner.recheck_only.assert_not_called()

    def test_cancel_prevents_handoff(self):
        self.add("nte")
        checks.seal(self.run, {"nte": {"status": "done"}}, cancelled=True)
        self.assertIsNone(self.serve())
        self.runner.recheck_only.assert_not_called()

    def test_unreleased_recheck_stops_following_game(self):
        for game in ("nte", "starrail"):
            self.add(game)
        checks.seal(self.run, {"nte": {"status": "review"}, "starrail": {"status": "done"}})
        self.runner.released.return_value = False
        self.assertEqual(self.serve(), "blocked")
        self.assertIsNone(self.serve())
        self.runner.recheck_only.assert_called_once()

    def test_unreleased_game_stops_every_recheck(self):
        self.add("nte")
        checks.seal(self.run, {"nte": {"status": "done"}, "zzz": {"status": "blocked"}})
        self.assertIsNone(self.serve())
        self.runner.recheck_only.assert_not_called()

    def test_interruption_cannot_reissue(self):
        self.add("nte")
        self.add("genshin")
        checks.seal(self.run, {"nte": {"status": "review"}, "genshin": {"status": "done"}})
        self.runner.recheck_only.side_effect = RuntimeError("interrupted")
        with self.assertRaises(RuntimeError):
            self.serve()
        self.assertIsNone(self.serve())
        self.runner.recheck_only.assert_called_once()
        self.assertEqual(read(self.folder / "design.json")["rechecks"]["state"], "paused")
