"""Practice-only staged recovery tests. No window, channel or input."""

from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

from apps.genshin.practice_return import enabled, inspect, PracticeReturn

PRACTICE = dict(game="genshin", mode="practice", spent=0, budget=0, payment_allowed=False)


class ReturnTests(TestCase):
    def test_scope(self):
        self.assertTrue(enabled(PRACTICE))
        for k, v in (
            ("mode", "daily"),
            ("game", "nte"),
            ("spent", 20),
            ("pending", "pay"),
            ("payment_allowed", True),
            ("budget", 40),
        ):
            self.assertFalse(enabled({**PRACTICE, k: v}))

    def test_requires_own_exit_then_exact_modal(self):
        m = NS(match=lambda im, k, t: k in ("INSIDE", "ABORT"))
        with patch("apps.genshin.practice_return.for_image") as read:
            self.assertIsNone(inspect(m, None, "DOMAIN"))
            for body in ("确认购买", "消耗20树脂", "退出挑战", "确认", "是否退出秘境"):
                read.return_value.line.side_effect = ["提示", body, "确认"]
                self.assertIsNone(inspect(m, None, "CONFIRM"))
            read.return_value.line.side_effect = ["提示", "退出秘境", "确认"]
            read.return_value.box.return_value = (1110, 724, 1200, 765)
            self.assertEqual(inspect(m, None, "CONFIRM")[1], "click_element")

    def test_no_redispatch_and_no_unfocused_click(self):
        s = Mock(r=PRACTICE.copy())
        gate = PracticeReturn(s)

        def f(i, focused=True):
            return NS(
                session_id="one",
                frame_id=i,
                captured_ns=i * 100_000_000,
                origin="WGC",
                input_ready=True,
                pixels=None,
                window=NS(is_foreground=focused),
            )

        receipt = NS(state="SENT", completed_ns=500_000_000)
        s.trace.return_value.send.return_value = receipt
        with patch(
            "apps.genshin.practice_return.inspect",
            return_value=("LEY", "click_element", (1, 2, 3, 4)),
        ):
            self.assertEqual(gate.offer(f(1), None), "pair")
            self.assertIsNone(gate.offer(f(2, False), None))
            self.assertEqual(gate.offer(f(3), None), "pair")
            self.assertIs(gate.offer(f(4), None), receipt)
            self.assertEqual(gate.offer(f(5), None), "pair")
            self.assertEqual(gate.stage, "DOMAIN")
            s.trace.return_value.send.assert_called_once()
