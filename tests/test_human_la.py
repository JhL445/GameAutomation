"""Exercise the policy without recordings, network, clocks or game inputs."""

import json
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest

from apps.combo_library import HUMAN, STEEL_TEAM, Combo, demonstrated
from apps.genshin.domain import Rotation as Domain, agree_roster
from apps.human_rotation import Feedback
from apps.nte.battle import play_fitted
from apps.wuthering.controller import challenge_return
from apps.wuthering.reflex import Rotation as Reflex
from ext_intf import LaunchError


def example():
    return Combo(
        "wuthering.tacet.l1",
        HUMAN["tacet"],
        (
            ("FIGHT", 1, "field_skill", 0.16),
            ("FIGHT", 1, "field_3", 0.21),
            ("FIGHT", 3, "field_attack", 0.14),
            ("FIGHT", 3, "field_1", 0.2),
        ),
        "fixture",
        approved=False,
    )


class TestHumanLA(unittest.TestCase):
    def test_fitted_scope_and_untrusted_files(self):
        c = example()
        with TemporaryDirectory() as directory:
            out = Path(directory) / "wuthering" / "tacet.json"
            out.parent.mkdir()
            data = dict(schema=1, battle=asdict(c.battle), steps=[s[1:] for s in c.steps])

            def model():
                out.write_text(json.dumps(data), encoding="utf8")
                return demonstrated(c.battle, directory=directory)

            self.assertEqual(model().steps, c.steps)
            self.assertFalse(model().approved)
            for change in (
                dict(stage="other"),
                dict(slots=c.battle.slots[::-1]),
                dict(opener=2),
                dict(version="unknown"),
            ):
                self.assertIsNone(demonstrated(replace(c.battle, **change), directory=directory))
            for op in ("field_interact", "field_4", "escape", "click_element"):
                data["steps"][0] = (1, op, 0.1)
                self.assertIsNone(model())
            data["steps"][0] = (1, "field_skill", float("nan"))
            self.assertIsNone(model())
            data["steps"] = [(1, "field_attack", 0.12)] * 65
            self.assertIsNone(model())
            out.write_text("{", encoding="utf8")
            self.assertIsNone(demonstrated(c.battle, directory=directory))

    def test_swap_failure_rejoins_real_character(self):
        r = Feedback(example())
        first = r.propose(3, 10)
        self.assertEqual(first.operation, "field_1")
        self.assertEqual(first, r.propose(3, 11))
        self.assertEqual(r.cursor, 0)
        r.sent(first, 20)
        self.assertIsNone(r.propose(3, 20))
        cover = r.propose(3, 90_000_000)
        self.assertEqual(cover.operation, "field_attack")
        r.sent(cover, 100_000_000)
        retry = r.propose(3, 910_000_000)
        self.assertEqual(retry.reason, "retry_swap")
        r.sent(retry, 950_000_000)
        rejoin = r.propose(3, 2_000_000_000)
        self.assertEqual((rejoin.reason, rejoin.operation), ("rejoin", "field_attack"))
        r.sent(rejoin, 2_010_000_000)
        self.assertEqual(r.cursor, 3)
        with self.assertRaises(ValueError):
            r.sent(rejoin, 2_010_000_000)

    def test_in_rotation_swap_does_not_consume_wrong_skill(self):
        r = Reflex(example())
        for t, want in enumerate(["field_skill", "field_3", "field_attack"], 1):
            m = r.propose(("FIGHT", 1), t * 200_000_000)
            self.assertEqual(m.operation, want)
            r.sent(m, 1, t * 200_000_000 + 1)
        self.assertEqual(r.cursor, 2)
        self.assertEqual(r.propose(("FIGHT", 3), 710_000_000).reason, "combo")
        for scene in ("CLEAR", "RECONNECT", "PAY", "START", None):
            self.assertIsNone(r.propose((scene, 1), 800_000_000))

    def test_alternate_slot_rejoins_without_switching_back(self):
        c = replace(
            example(),
            steps=(
                *example().steps,
                ("FIGHT", 1, "field_2", 0.2),
                ("FIGHT", 2, "field_attack", 0.18),
                ("FIGHT", 2, "field_1", 0.2),
            ),
        )
        policy = Feedback(c)
        policy.sent(policy.propose(1, 1), 2)
        requested = policy.propose(1, 3)
        self.assertEqual(requested.operation, "field_3")
        policy.sent(requested, 4)
        self.assertEqual(policy.propose(None, 5).reason, "slot_unknown")
        move = policy.propose(2, 6)
        self.assertEqual((move.index, move.operation, move.reason), (5, "field_attack", "rejoin"))
        policy.sent(move, 7)
        self.assertEqual(policy.cursor, 6)

    def test_tacet_repeat_requires_balance_and_no_pending(self):
        debit = dict(paid_from=178, cost=120, remaining=180, unit=60, budget=178)

        def result(x, y, **kw):
            return challenge_return([("RESULT", x), ("RESULT", y)], debit=debit, **kw)

        self.assertEqual(result(58, 58, pending=False), "return_daily")
        self.assertIsNone(result(58, 58, pending=True))
        self.assertIsNone(result(58, 59, pending=False))
        self.assertEqual(result(59, 59, pending=False), "verify")
        debit.update(paid_from=180, budget=180)
        self.assertEqual(result(60, 60, pending=False), "rechallenge")
        left = [("LEAVE_PROMPT", None)] * 2
        low = [("LOW_PLATES", 58)] * 2
        self.assertIsNone(challenge_return(left, pending=False))
        self.assertEqual(challenge_return(left, pending=False, practice=True), "repeat_left")
        self.assertIsNone(challenge_return(low, pending=False, practice=True))
        self.assertEqual(
            challenge_return(low, pending=False, practice=True, retry_requested=True),
            "confirm_practice",
        )

    def test_steel_two_frames(self):
        noisy = (STEEL_TEAM[0], "Y" + STEEL_TEAM[1], *STEEL_TEAM[2:])
        self.assertEqual(agree_roster(STEEL_TEAM, noisy), STEEL_TEAM)
        self.assertIsNone(agree_roster(STEEL_TEAM, STEEL_TEAM[::-1]))
        r = Domain("7.3.0", ("断钢", "IV"))
        r.policy = Feedback(example())
        v = NS(slot=lambda x: x)
        self.assertIsNone(r.prepare(v, [NS(pixels=1), NS(pixels=2)]))
        self.assertEqual(
            [r.prepare(v, [NS(pixels=2)] * 2) for _ in range(3)], ["field_1", "field_1", None]
        )

    def test_gallery_opener_and_end_cutoff(self):
        c = Combo(
            "nte.gallery.l1",
            HUMAN["gallery"],
            (("FIGHT", 2, "field_attack", 0.15),),
            "fixture",
            approved=False,
        )

        def frames(t, slot):
            import numpy as np

            im = np.zeros((1080, 1920, 3), np.uint8)
            im[0, 0, 0] = slot
            return [
                NS(pixels=im, session_id="arena", captured_ns=t + i, frame_id=t + i) for i in (0, 1)
            ]

        moves = []
        obs = iter([("FIGHT", 2), ("FIGHT", 2), ("FIGHT", 2), ("FIGHT", 2), ("VICTORY", 2)])

        def submit(intent, op):
            moves.append(op)
            s.receipt = NS(state="SENT", completed_ns=s.pair[-1].captured_ns + 1)

        def observe(timeout):
            scene, slot = next(obs)
            s.pair = frames(100 * len(moves), slot)
            s.receipt = None
            return scene

        s = NS(
            vision=NS(active_slot=lambda actual, n: actual[0, 0, 0] == n),
            state={},
            pair=frames(1, 1),
            submit=submit,
            observe=observe,
        )
        self.assertEqual(play_fitted(s, c, lambda _: None), "VICTORY")
        self.assertEqual(moves, ["field_2"] + ["field_walk"] * 3 + ["field_attack"])
        s.pair = frames(1, 1)
        s.submit = lambda *args: None
        with self.assertRaises(LaunchError):
            play_fitted(s, c, lambda _: None)
