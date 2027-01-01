from unittest import TestCase
from apps.wuthering.menus import same_login_claim
from apps.zzz.supervision import pending


class ReviewTests(TestCase):
    def test_badged_training_tab_is_reviewable(self):
        cmd = dict(
            operation="click_element",
            session_id="a",
            frame_id=2,
            box_client=[1162, 174, 1170, 182],
        )
        receipt = dict(action="reviewed_click", state="SENT", session_id="a", frame_id=2)
        nav = dict(scene="DONE", intent="DISC_DAILY", command=cmd, receipt=receipt, frame=2)
        self.assertFalse(pending({"pending": nav}))
        self.assertTrue(pending({"pending": nav, "farm_pending": True}))
        self.assertTrue(pending({"pending": nav, "rewards": {"pending": "claim"}}))
        self.assertTrue(pending({"pending": dict(nav, receipt=dict(receipt, state="UNKNOWN"))}))
        self.assertTrue(pending({"pending": dict(nav, command=dict(cmd, frame_id=1))}))
        self.assertTrue(pending({"pending": dict(nav, scene="DISC_STAGE")}))

    def test_template_vs_l3(self):
        fields = dict(
            scene="daily",
            activity=0,
            claimed_tiers=0,
            task_ready=True,
            claimable=False,
            waveplate_task_remaining=180,
        )
        r = dict(fields, label="wu_tasks", ready_task="login", ready_points=[20], due=[])
        t = dict(fields, label="login_ready")
        self.assertTrue(same_login_claim(r, t))
        for change in (
            dict(claimable=True),
            dict(activity=20),
            dict(temporary_ref="test"),
            dict(label="claim"),
            dict(waveplate_task_remaining=120),
            dict(task_ready=False),
        ):
            self.assertFalse(same_login_claim(r, dict(t, **change)))
        self.assertFalse(same_login_claim(dict(r, ready_task="echo"), t))
