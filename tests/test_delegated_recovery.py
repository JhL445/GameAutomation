"""No client, network or native control. Exercise the actual escalation seam."""

from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from apps.agent_recovery import GAMES, Delegation
from apps.nte.city import city_memory, give_presents
from apps.nte.session import Session
from apps.recovery import Supervisor
from apps.terra import allowed_review
from ext_intf import LaunchError
from tests.test_observation import sample


class DelegationTests(TestCase):
    def test_pending_can_only_reconcile_declared_targets(self):
        for game in GAMES:
            f = sample(game=game)
            supervisor = Supervisor(game, Mock(), owned=True)
            w = supervisor.window("daily")
            w.enable()
            supervisor.advisor.review.return_value = {
                "choice": "hold",
                "scene": "SETTLING",
            }
            self.assertTrue(
                w.ask(f, "timeout", scene="UNKNOWN", expected=("REWARD",), pending=True)
            )
            ctrl = supervisor.advisor.review.call_args.kwargs["control"]
            self.assertEqual(set(ctrl["allowed"]), {"hold", "escalate"})
            self.assertTrue(w.agrees("REWARD"))
            self.assertFalse(w.agrees("WORLD"))
            for choice, scene in (
                ("dismiss_blank", "BLANK_PROMPT"),
                ("reconcile", "WORLD"),
                ("rejoin", "REWARD"),
                ("rescan", "UNKNOWN"),
            ):
                self.assertFalse(
                    allowed_review({"game": game, "pending": True, "control": ctrl}, choice, scene)
                )
            self.assertFalse(w.fresh(f))
            self.assertFalse(w.admit(replace(sample(2, game=game), session_id="different")))

    @patch(
        "apps.agent_recovery.blank_prompt",
        return_value=("点击空白区域关闭", (842, 938, 1078, 982)),
    )
    def test_one_shot_blank_requires_two_new_matching_exposures(self, read):
        for game in GAMES:
            controller = Mock()
            controller.perform.side_effect = lambda f, cmd: SimpleNamespace(
                completed_ns=f.captured_ns + 1,
                session_id=f.session_id,
                frame_id=f.frame_id,
                state="SENT",
            )
            supervisor = Supervisor(game, Mock())
            supervisor.advisor.review.return_value = {
                "choice": "dismiss_blank",
                "scene": "BLANK_PROMPT",
            }
            w = supervisor.window("daily")
            w.enable(controller)
            self.assertTrue(
                w.ask(sample(game=game), "timeout", scene="UNKNOWN", expected=("WORLD",))
            )
            self.assertFalse(w.admit(sample(2, game=game, is_foreground=False)))
            self.assertFalse(w.admit(sample(3, game=game)))
            self.assertFalse(w.admit(sample(5, game=game)))
            controller.perform.assert_not_called()
            self.assertFalse(w.admit(sample(6, game=game)))
            self.assertTrue(w.admit(sample(7, game=game)))
            controller.perform.assert_called_once()
            self.assertEqual(controller.perform.call_args.args[1].operation, "click_element")
            self.assertEqual(len(supervisor.incidents[-1]["delegation"]["proof"]), 2)

    def test_unknown_never_widens_network_or_update_scope(self):
        for game in GAMES:
            for scene in ("UPDATE_REQUIRED", "NETWORK_ERROR", "RECONNECT", "FULL"):
                ctrl = {
                    "allowed": ["hold", "escalate", "wait"],
                    "expected": ["WORLD"],
                    "observed": scene,
                }
                Delegation(Mock()).offer(sample(game=game), ctrl, False, "timeout")
                self.assertNotIn("scope", ctrl)

    def test_nte_recovers_before_stack_unwinds_keeps_business_ledger(self):
        s = Session(Mock(), Mock(), Mock(), None, state={"node": "pay", "pending": "claim_80"})
        s.guard = Mock()
        s.supervisor = Supervisor("nte", Mock())
        s.supervisor.advisor.review.return_value = {
            "choice": "hold",
            "scene": "GALLERY_REWARD",
        }
        s.intent = "claim_80"

        def tick(timeout, expected, active, opening, evidence):
            if not s.observed:
                s.observed = sample(game="nte")
                evidence.tail.append((s.observed, "UNKNOWN"))
                raise LaunchError("UNVERIFIED", "timeout")
            self.assertEqual(tuple(expected), ("GALLERY_REWARD",))
            self.assertTrue(s.review.agrees("GALLERY_REWARD"))
            return "GALLERY_REWARD"

        s._observe = tick
        self.assertEqual(s.observe(expected=("GALLERY_REWARD",)), "GALLERY_REWARD")
        self.assertEqual(s.state["pending"], "claim_80")
        s.controller.perform.assert_not_called()
        s.supervisor.advisor.review.assert_called_once()

    def test_nte_bounded_misses_and_safety_stop(self):
        for code, count in (
            ("UNVERIFIED", 2),
            ("INSTANCE_CHANGED", 0),
            ("BAG_FULL", 0),
        ):
            s = Session(Mock(), Mock(), Mock(), None, state={"node": "world"})
            s.guard = Mock()
            s.supervisor = Supervisor("nte", Mock())
            s.supervisor.advisor.review.return_value = {
                "choice": "rescan",
                "scene": "UNKNOWN",
            }

            def tick(timeout, expected, active, opening, evidence, s=s, code=code):
                s.observed = sample(1 if not s.observed else s.observed.frame_id + 1, game="nte")
                evidence.tail.append((s.observed, "UNKNOWN"))
                raise LaunchError(code, "stop")

            s._observe = tick
            with self.assertRaises(LaunchError):
                s.observe(expected=("CAFE",))
            self.assertEqual(s.supervisor.advisor.review.call_count, count)
            s.controller.perform.assert_not_called()

    def test_hold_without_a_receipt_label_still_stops(self):
        owner = Supervisor("nte", Mock())
        owner.advisor.review.return_value = {"choice": "hold", "scene": "UNKNOWN"}
        review = owner.window("pay")
        review.enable()
        self.assertFalse(
            review.ask(
                sample(game="nte"),
                "timeout",
                scene="PAY",
                expected=("GALLERY_REWARD",),
                pending=True,
            )
        )
        self.assertFalse(review.fresh(sample(2, game="nte")))

    def test_refine_pass_only_with_two_local_proofs(self):
        from apps.nte.session import paired_agreement
        from apps.terra import Recheck

        gate = Recheck(None)
        gate.after = 1
        gate.result = {"choice": "rejoin", "scene": "TASKS_READY"}
        gate.delegation = Delegation(audit={"pending": False, "expected": ["TASKS_FINAL"]})
        pair = [sample(i, game="nte") for i in (1, 2)]
        with patch(
            "visual_processing.games.nte_city.panel",
            side_effect=["TASKS_FINAL", "TASKS_READY"],
        ):
            self.assertFalse(
                paired_agreement(gate, "pass_tasks", "TASKS_FINAL", pair, verified=True)
            )
        with patch("visual_processing.games.nte_city.panel", return_value="TASKS_FINAL"):
            self.assertTrue(
                paired_agreement(gate, "pass_tasks", "TASKS_FINAL", pair, verified=True)
            )
            self.assertFalse(
                paired_agreement(gate, "pass_tasks", "TASKS_FINAL", pair, verified=False)
            )
            self.assertFalse(
                paired_agreement(gate, "initial_claim", "TASKS_FINAL", pair, verified=True)
            )
            self.assertFalse(paired_agreement(gate, "pass_tasks", "PASS_DONE", pair, verified=True))

    def test_only_confirmed_same_pending_entry_is_reconciled(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from scripts.nte_daily import Journal

        with TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp))
            row = {
                "status": "open",
                "pending": True,
                "delegation": {
                    "verified_pair": [{"frame_id": 5}],
                    "awaiting_ledger": "claim_80",
                },
            }
            journal.data.update(incidents=[row], pending="claim_80")
            journal(scene="GALLERY_REWARD")
            self.assertEqual(row["status"], "open")
            journal(pending=None, balance=280)
            self.assertEqual(row["status"], "recovered")
            self.assertEqual(row["result"]["frame_id"], 5)


class GiftTests(TestCase):
    def setup_port(self, stock=69, left=3, count=0):
        target = {"name": "妮夏"}
        item = dict(target, item="blue_bag")
        self.values = dict(item, stock=stock, daily=10, left=left, affinity="705/2000")
        self.state = {
            "bond_target": "妮夏",
            "approved_present": item,
            "present_count": count,
        }
        self.s = Mock(state=self.state, pair=(sample(1), sample(2)))
        self.s.observe.return_value = "PRESENTS"
        self.port = Mock(s=self.s)
        self.port.report.side_effect = self.state.update

        def read(fn):
            if (
                fn.__name__ == "present"
                and min(self.values["left"], self.values["stock"], self.values["daily"]) <= 0
            ):
                return None
            return self.values.copy()

        self.port.consensus.side_effect = read

        def submit(name, move):
            self.assertEqual(self.state.get("pending"), "send_present")
            self.assertEqual((name, move), ("send_present", (628, 426)))
            for key in ("left", "daily", "stock"):
                self.values[key] -= 1
            self.values["affinity"] = str(705 + 420 * (3 - self.values["left"])) + "/2000"

        self.s.submit.side_effect = submit
        return target

    @patch("time.sleep")
    def test_three_singles_or_less_no_duplicate(self, sleep):
        for stock, left, count, n in (
            (69, 3, 0, 3),
            (1, 3, 0, 1),
            (5, 3, 2, 1),
            (5, 1, 0, 1),
            (0, 3, 0, 0),
        ):
            target = self.setup_port(stock, left, count)
            give_presents(self.port, "PRESENTS", target)
            self.assertEqual(self.state["present_count"], count + n)
            self.assertEqual(self.s.submit.call_count, n)
            self.assertIsNone(self.state.get("pending"))
            self.assertEqual(len(self.state.get("present_log", [])), n)

    @patch("time.sleep")
    def test_unverified_send_blocks_and_never_repeats(self, sleep):
        target = self.setup_port()
        self.s.submit.side_effect = None
        for _ in range(2):
            with self.assertRaises(LaunchError):
                give_presents(self.port, "PRESENTS", target)
        self.s.submit.assert_called_once()
        self.assertEqual(self.state["pending"], "send_present")

    @patch("time.sleep")
    def test_other_target_and_restart(self, sleep):
        self.setup_port()
        give_presents(self.port, "PRESENTS", {"name": "other"})
        self.s.submit.assert_not_called()
        old = {
            "game": "nte",
            "day": "d",
            "account": "a",
            "package": "1",
            "present_count": 3,
        }
        self.assertEqual(city_memory(old, "a", "d", "1")["present_count"], 3)
        self.assertNotIn("present_count", city_memory(old, "a", "e", "1"))

    @patch("time.sleep")
    def test_resume_second_receipt_then_one_more_gift(self, sleep):
        target = self.setup_port(stock=67, left=1, count=1)
        self.values.update(affinity="1545/2000", daily=8)
        self.state.update(
            pending="send_present",
            present_before=dict(self.values, stock=68, left=2, daily=9, affinity="1125/2000"),
        )
        give_presents(self.port, "PRESENTS", target)
        self.assertEqual(self.state["present_count"], 3)
        self.s.submit.assert_called_once()
