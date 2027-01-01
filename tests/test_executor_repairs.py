"""No credentials, fixtures, game, input interface or model calls."""

from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from apps.claude_channel import event_hash, validate_event
from apps.executor_repair import (
    SITES,
    RecoveryLane,
    Repair,
    compile_guard,
    dispatch,
    repair_event,
)
from apps.repair_sites import (
    GUARDS,
    allow_commission,
    allow_marker,
    allow_selector,
    marker,
)
from apps.temporary_branch import decide
from tests.test_authored_branches import frame


class GrammarTests(TestCase):
    def test_no_unscoped_or_constant_branch(self):
        for code in (
            "'demo'",
            "'demo' if 1==1 else None",
            "'other' if x>1 else None",
            "'demo' if x==5 else 'demo'",
            "'demo' if f() else None",
            "'demo' if x==5 or obj.bad else None",
            "'demo' if x else None",
            "'demo' if x==5 else __import__('os')",
        ):
            with self.subTest(code=code), self.assertRaises(ValueError):
                compile_guard(code, {"x": 5}, ("demo",))

    def test_bounds_and_nullable_observations(self):
        self.assertEqual(decide("2 if x>=1 and y<3 else None", {"x": 1, "y": 2}), 2)
        self.assertIsNone(decide("2 if x!=None and x<=3 else None", {"x": None}))
        with self.assertRaises(ValueError):
            decide("1 if " + " or ".join(["x==1"] * 20) + " else None", {"x": 1})
        with self.assertRaises(ValueError):
            decide("1 if x>3 else None", {"x": "4"})
        # Repeated tuple membership creates Load markers, not extra evaluations.
        values = tuple((n, 2 * n) for n in range(11))
        self.assertEqual(decide(f"1 if (a,b) in {values} else None", {"a": 1, "b": 2}), 1)


class SafetyTests(TestCase):
    def test_body_is_bound_to_each_game(self):
        self.assertEqual(set(SITES), set(GUARDS))
        from apps.claude_sessions import CHANNEL_TITLES

        self.assertEqual(set(SITES), set(CHANNEL_TITLES))
        for g, site in SITES.items():
            f = frame(1)
            f.window.game = g
            event, _, digest = repair_event(
                g,
                site.node,
                site.intent,
                site.pages,
                f,
                mode="replay",
                fields={"test": 1},
            )
            self.assertTrue(validate_event(event))
            self.assertEqual(64, len(digest))
            self.assertEqual(event["data"]["source"]["file_path"], site.entry[0])
            self.assertNotIn("answer", event["data"])
            self.assertNotIn("candidates", event["data"])
            f.input_ready = True
            with self.assertRaises(ValueError):
                repair_event(
                    g,
                    site.node,
                    site.intent,
                    site.pages,
                    f,
                    mode="replay",
                    fields={"test": 1},
                )

    def test_wrong_binding_or_live_authority_never_calls(self):
        for scope, transport in (("genshin", "channels"), ("nte", "cli")):
            with patch("apps.executor_repair.request") as ask:
                cfg = SimpleNamespace(scope_game=scope, transport=transport)
                with self.assertRaises(ValueError):
                    dispatch(cfg, frame(1), {}, None, mode="replay")
                ask.assert_not_called()
        lane = RecoveryLane("nte")
        advisor = SimpleNamespace(mode="live", bound_game="nte", cfg=object())
        with patch("apps.executor_repair.dispatch") as call:
            self.assertFalse(lane.start(advisor, frame(1), {}, pending=False, log=None))
            self.assertFalse(lane.start(advisor, frame(1), {}, pending=True, log=None))
            call.assert_not_called()

    def record(self):
        site = SITES["nte"]
        f = frame(1)
        fields = {"feature": 1}
        event, _, digest = repair_event(
            "nte", site.node, site.intent, site.pages, f, mode="replay", fields=fields
        )
        event["data"]["frame_source"] = {
            "frame_id": f.frame_id,
            "captured_ns": f.captured_ns,
            "latest_id": f.frame_id,
            "latest_ns": f.captured_ns,
        }
        return (
            f,
            fields,
            {
                "event": event,
                "frame_reads": [
                    {
                        "view": "latest",
                        "sha256": event["preview"],
                        "frame_id": f.frame_id,
                        "captured_ns": f.captured_ns,
                    }
                ],
                "frame_id": 1,
                "binding": event_hash(event),
                "source_sha256": digest,
                "transport": {
                    "channel_ref": event["ref"],
                    "transport": "channels",
                    "session_verified": True,
                    "frame_read": True,
                },
                "audit": {"source_read": True, "game": "nte", "errors": 0},
                "answer": {
                    "scene": "VICTORY",
                    "choice": "propose_patch",
                    "reason": "'field_walk' if feature==1 else None",
                },
            },
        )

    def test_must_have_read_source_and_trigger(self):
        f, fields, r = self.record()
        for key, value in [
            ("audit", "source_read"),
            ("transport", "frame_read"),
            ("transport", "session_verified"),
        ]:
            bad = deepcopy(r)
            bad[key][value] = False
            with self.assertRaises(ValueError):
                Repair.verify(bad, f, fields, "replay")
        with self.assertRaises(ValueError):
            Repair.verify(r, frame(1, seed=8), fields, "replay")
        with self.assertRaises(ValueError):
            Repair.verify(r, f, {"feature": 2}, "replay")

    def apply(self, trial, pair, **kw):
        values = [dict(feature=1, **marker((480, 240), [])) for _ in pair]
        opts = {"node": SITES["nte"].node, "pending": False, "authorize": allow_marker}
        return trial.apply(pair, values, **{**opts, **kw})

    def test_active_only_once_and_in_the_same_window(self):
        f, fields, r = self.record()
        a, b = frame(2), frame(3)
        other = frame(3)
        other.window.hwnd = 12
        for pair, kw in [
            ((a, other), {}),
            ((a, b), {"node": "wrong"}),
            ((a, b), {"pending": True}),
            ((f, a), {}),
            ((a, frame(4)), {}),
            ((a, frame(3, session="new")), {}),
            ((a, b), {"authorize": lambda *_: "other"}),
        ]:
            trial = Repair.verify(r, f, fields, "replay")
            self.assertIsNone(self.apply(trial, pair, **kw))
            self.assertIsNone(self.apply(trial, (a, b)))
        trial = Repair.verify(r, f, fields, "replay")
        self.assertEqual(self.apply(trial, (a, b)), "field_walk")
        self.assertIsNone(self.apply(trial, (a, b)))

    def test_no_inferred_amount_or_repeated_movement(self):
        fields = {
            "cue": "COMMISSION_RECEIPT",
            "dismiss_box": 1,
            "amount": 40,
            "exchange_count": 4,
        }
        self.assertIsNone(allow_commission("COMMISSION_RECEIPT", "dismiss_receipt", [fields] * 2))
        bad = {
            "scene": "STAGE",
            "origin": "侵蚀隧洞",
            "stage": "test",
            "difficulty": "test",
            "balance": 50,
            "cost": 80,
            "target": 2,
            "runs": 2,
            "expected": 1,
        }
        self.assertIsNone(allow_selector("STAGE", "reconcile_selector", [bad] * 2))
        loop = marker((400, 240), ["field_fine_left"] * 4)
        self.assertIsNone(allow_marker("VICTORY", "field_fine_left", [loop] * 2))
        self.assertEqual(marker(None, ["x", "y", "x"])["repeats"], 1)
