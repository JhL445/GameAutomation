import unittest

from apps.silverpalace.circuit import TIERS, Circuit
from apps.silverpalace.practice import Practice


class SilverRunTests(unittest.TestCase):
    def setUp(self):
        self.la = Circuit({}, 180)
        self.t = 0

    def pair(self, scene, **facts):
        self.t += 2.4
        first = self.la.decide(self.t, scene, facts)
        if first:
            return first.name
        action = self.la.decide(self.t + 0.35, scene, facts)
        return action and action.name

    def test_no_retry_when_claim_pending(self):
        self.la.phase = "pay"
        self.la.expected = 240
        self.la.planned = 3
        fields = {
            "confirm": True,
            "multiplier": 2,
            "costs": [30, 60],
            "vitality": {"value": 240},
        }
        self.assertEqual(self.pair("PAY", **fields), "claim")
        self.assertIsNone(self.pair("PAY", **fields))
        self.assertIsNone(self.pair("SETTLEMENT", again=True, double=False, exit=True, repeat=True))
        self.assertEqual(self.la.reserved, 240)
        self.assertFalse(self.la.pairs)

    def test_moving_through_prompt(self):
        a = self.la
        a.phase = "seek"
        a.armed = a.battled = a.entered = True
        a.planned = 2
        a.until = 1.95
        for t in (1.68, 1.76):
            self.assertIsNone(a.decide(t, "PICKUP", {"f_visible": True}))
        self.assertEqual(self.pair("PICKUP", f_visible=True), "pickup")
        self.pair("SEEK", marker_x=1111)
        self.assertEqual(a.phase, "seek")
        self.assertEqual(self.pair("PICKUP", f_visible=True), "pickup")
        self.pair("PAY", confirm=False)
        self.pair("SEEK", marker_x=1111)
        self.assertEqual(a.phase, "pay")

    def test_resolution_needs_both_sources(self):
        from apps.silverpalace.audit import verdict

        p = {"before": 88, "cost": 60, "spent": 60}
        self.assertEqual(verdict(p, 89, 60), "resume_unpaid")
        self.assertEqual(verdict(p, 29, 120), "replan")
        self.assertIsNone(verdict(p, 89, 120))
        self.assertIsNone(verdict(p, 29, 60))

    def test_recovery_scope_separate(self):
        from apps.silverpalace.delegation import DAILY_SCOPE, HOLD, SETTLE, authorized

        targets = {**SETTLE, **HOLD}
        c = {
            "scope": DAILY_SCOPE,
            "targets": targets,
            "allowed": list(targets),
            "detail": {},
            "simulation_only": False,
        }
        r = {"phase": "settle", "control": c, "pending": False}
        self.assertTrue(authorized("live", r))
        self.assertFalse(authorized("live", dict(r, pending=True)))
        self.assertFalse(authorized("live", dict(r, phase="seek")))
        self.assertFalse(authorized("live", dict(r, control=dict(c, scope="sp_practice_v1"))))
        self.assertFalse(authorized("replay", r))

    def test_receipts(self):
        self.la.expected = 240
        self.la.planned = 3
        for i in range(3):
            self.la.phase = "pay"
            self.assertEqual(
                self.pair(
                    "PAY",
                    confirm=True,
                    multiplier=2,
                    costs=[30, 60],
                    vitality={"value": 240 - i * 60},
                ),
                "claim",
            )
            self.assertEqual(
                self.pair("SETTLEMENT", again=True, double=True, exit=True, repeat=True),
                "again" if i < 2 else "leave",
            )
        self.assertEqual(self.la.pairs, [(240, 180), (180, 120), (120, 60)])

    def test_stale_balance_and_wrong_multiplier(self):
        self.la.phase = "pay"
        self.la.expected = 180
        self.la.planned = 3
        fields = {
            "confirm": True,
            "multiplier": 2,
            "costs": [30, 60],
            "vitality": {"value": 240},
        }
        self.assertIsNone(self.pair("PAY", **fields))
        fields.update(vitality={"value": 180}, multiplier=None)
        self.assertIsNone(self.pair("PAY", **fields))
        fields["multiplier"] = 1
        self.assertEqual(self.pair("PAY", **fields), "double")
        self.assertIsNone(self.la.reserved)

    def test_daily_already_complete(self):
        self.la.phase = "schedule"
        self.assertEqual(
            self.pair(
                "DAILY",
                steps={"value": 110},
                checked=TIERS,
                claim_first=True,
                tasks=[{"claim": True}],
            ),
            "back",
        )
        self.assertIn("verified", self.la.flags)
        self.assertEqual(self.la.planned, 0)

    def test_no_practice_claim_or_stale_pickup(self):
        for a in (Practice({}), self.la):
            a.entered = True
            a.phase = "seek"
            a.decide(1, "PICKUP", {"f_visible": True})
            self.assertEqual(a.decide(1.3, "PICKUP", {"f_visible": True}).name, "stop")

    def test_new_win_requires_two_prompts(self):
        self.la.armed = self.la.battled = self.la.entered = True
        self.la.planned = 3
        self.la.phase = "seek"
        self.assertIsNone(self.la.decide(1, "PICKUP", {"f_visible": True}))
        self.assertEqual(self.la.decide(1.6, "PICKUP", {"f_visible": True}).name, "pickup")

    def test_single_needs_balance_after_exit(self):
        la = self.la
        la.phase = "list"
        la.gap = 150
        self.pair("TRIALS", gear=True, vitality={"value": 155}, target_label="a")
        self.assertTrue(la.finish_single)
        self.assertEqual(la.planned, 3)
        la.phase = "pay"
        la.expected = 35
        la.pairs = [(155, 95), (95, 35)]
        self.assertEqual(
            self.pair(
                "PAY",
                confirm=True,
                multiplier=1,
                costs=[30, 60],
                vitality={"value": 35},
            ),
            "claim",
        )
        self.assertEqual(self.pair("SETTLEMENT", again=True, exit=True, double=False), "leave")
        self.assertEqual(la.reserved, 35)
        self.assertEqual(len(la.pairs), 2)
        self.assertEqual(self.pair("TRIALS", vitality={"value": 6}), "tasks")
        self.assertIsNone(la.reserved)
        self.assertEqual(len(la.pairs), 3)

    def test_same_run_audit_then_replan(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch

        from apps.silverpalace.audit import Audit

        la = self.la
        la.reserved = 88
        la.pairs = [(148, 88)]
        la.phase = "result"
        la.since = 0
        la.gap = 150
        la.charge_cost = 60
        la.target = "test"
        la.battled = True
        runner = SimpleNamespace(
            la=la, trace=Mock(), advisor=Mock(), retain=Mock(), check_stop=Mock()
        )
        audit = Audit(None)

        def check(i, s, **facts):
            return audit.check(runner, SimpleNamespace(frame_id=i, captured_ns=i * 10**9), s, facts)

        self.assertFalse(check(5, "PICKUP", f_visible=True))
        self.assertTrue(check(6, "PICKUP", f_visible=True))
        self.assertEqual(la.phase, "schedule")
        self.assertTrue(la.auditing)
        self.assertEqual(la.reserved, 88)
        for i in (7, 8):
            check(i, "TRIALS", vitality={"value": 29})
        task = {"name": "累计消耗精力", "progress": {"limit": 150, "value": 120}}
        with patch("apps.silverpalace.audit.consult", return_value="replan") as consult:
            for i in (9, 10):
                self.assertTrue(check(i, "DAILY", tasks=[task]))
            consult.assert_called_once()
        self.assertFalse(la.auditing)
        self.assertEqual(la.prior_pairs, [(148, 88), (88, 28)])
        self.assertIsNone(la.reserved)
        self.assertEqual(la.gap, 30)
        self.assertEqual(la.budget.ceiling, 60)

    def test_silver_guard_only_restores_on_two_bound_frames(self):
        from apps.repair_sites import allow_silver, silver_state

        la = self.la
        la.battled = True
        la.phase = "seek"
        la.planned = 2
        row = silver_state(la, "PICKUP", {"f_visible": True})
        self.assertIsNone(allow_silver("PICKUP", "reacquire", [row, dict(row, prompt=0)]))
        self.assertIsNone(allow_silver("PICKUP", "claim", [row, row]))
        op = allow_silver("PICKUP", "reacquire", [row, row])
        self.assertEqual(op, "reacquire")
        la.reserved = 88
        self.assertFalse(la.restore(5, op))
        la.reserved = None
        self.assertTrue(la.restore(5, op))
        self.assertEqual(la.phase, "seek")
        self.assertEqual(la.counts, {})

    def test_ceiling(self):
        with self.assertRaises(ValueError):
            Circuit({}, 240)
        self.assertEqual(self.la.budget.rounds(150, 30, 240), 3)
        self.assertEqual(self.la.budget.rounds(90, 30, 120), 2)
        self.assertEqual(self.la.budget.rounds(90, 30, 40), 0)
