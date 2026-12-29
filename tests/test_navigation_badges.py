"""No game, private model, network or keyboard required."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import cv2
import numpy as np

from apps.starrail.live import _signature
from visual_processing.badges import annotate, scan
from visual_processing.navigation_badges import PANELS, compare, fit, support
from visual_processing.observation import Observation, Reader


def canvas():
    return np.zeros((1080, 1920, 3), np.uint8)


def exclamation(im, x, y):
    cv2.circle(im, (x, y), 12, (30, 25, 227), -1)
    cv2.rectangle(im, (x - 1, y - 6), (x + 1, y + 2), (250, 250, 250), -1)
    cv2.circle(im, (x, y + 5), 1, (250, 250, 250), -1)


class Badges(TestCase):
    def test_mail_layout_and_4k(self):
        im = canvas()
        exclamation(im, 1525, 836)
        exclamation(im, 1889, 355)
        for scale in (1, 2):
            raw = cv2.resize(im, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST)
            raw.flags.writeable = False

            def names(layout, raw=raw):
                return [b.slot for b in scan("starrail", "PHONE", raw, feedback=layout)]

            self.assertEqual(names(True), ["missions", "mail"])
            self.assertEqual(names(False), ["bag", "mail"])
            self.assertNotIn("missions", names(None))
        self.assertEqual(scan("starrail", "WORLD", im), ())
        self.assertEqual(scan("starrail", "PHONE", im[:540]), ())

    def test_diamond_dot_and_noise(self):
        im = canvas()
        red = (60, 40, 247)
        cv2.fillConvexPoly(im, np.array([[1014, 147], [1021, 154], [1014, 161], [1007, 154]]), red)
        cv2.circle(im, (1255, 154), 7, red, -1)
        cv2.circle(im, (1501, 421), 7, red, -1)
        cv2.circle(im, (1817, 434), 11, red, -1)
        self.assertEqual([b.style for b in scan("wuthering", "WU_TERMINAL", im)], ["diamond"])
        self.assertEqual([b.slot for b in scan("silverpalace", "MENU", im)], ["pass"])
        self.assertEqual(scan("nte", "PHONE", im), ())
        self.assertEqual(scan("genshin", "PAIMON", im), ())

    def test_evidence_is_not_a_target(self):
        im = canvas()
        exclamation(im, 76, 579)
        frame = SimpleNamespace(pixels=im, window=SimpleNamespace(game="genshin"))
        obs = Observation(frame, scene="PAIMON")
        annotate(Reader(obs, None))
        self.assertEqual(obs.evidence["navigation_badges"]["marks"][0]["slot"], "mail")
        self.assertEqual((obs.facts, obs.elements, obs.issues), ({}, [], []))
        self.assertEqual(scan("genshin", "DAILY", im), ())

    def test_transaction_keys_and_positions_still_matter(self):
        def screen(scene, badge, x=901, claimed=False):
            return Observation(
                None,
                scene=scene,
                facts={"claimed": claimed},
                elements=[
                    {
                        "id": "menu",
                        "red_badge": badge,
                        "box_client": [x, 100, x + 5, 105],
                        "badge_box_client": [x, int(badge)],
                    }
                ],
            )

        a = screen("PHONE", True)
        self.assertEqual(_signature(a), _signature(screen("PHONE", False)))
        self.assertTrue(a.elements[0]["red_badge"])
        self.assertNotEqual(_signature(a), _signature(screen("PHONE", False, 780)))
        self.assertNotEqual(_signature(a), _signature(screen("PHONE", False, claimed=True)))
        self.assertNotEqual(_signature(screen("HONOR", True)), _signature(screen("HONOR", False)))

    def test_filters_both_sides_but_not_underlying_navigation(self):
        rng = np.random.default_rng(43)
        im = rng.integers(0, 180, (1080, 1920, 3), dtype=np.uint8)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "bank.npz"
            self.assertIsNone(support("genshin", "PAIMON", im, path=path))
            with self.assertRaises(ValueError):
                fit({}, path)
            icon = im.copy()
            # Neutral background around a real control corner.
            icon[559:599, 56:96] = 30
            exclamation(icon, 76, 579)
            clean = icon.copy()
            clean[559:599, 56:96] = 30
            for prior, live in ((icon, clean), (clean, icon)):
                fit(dict.fromkeys(PANELS, prior), path)
                check = support("genshin", "PAIMON", live, path=path)
                self.assertTrue(check.valid)
                self.assertGreater(check.filtered, check.original)
                dim = (live * 0.5).astype(np.uint8)
                self.assertIsNone(support("genshin", "PAIMON", dim, path=path))
                conflict = live.copy()
                conflict[487:611, 138:278] = 80
                self.assertIsNone(support("genshin", "PAIMON", conflict, path=path))
                self.assertIsNone(compare("genshin", "LOOT", live, path=path))
            broken = Path(tmp) / "bad.npz"
            broken.write_bytes(b"PK\003\004malformed")
            self.assertIsNone(compare("genshin", "DAILY", live, path=broken))

    def test_cannot_confirm_commission_or_pass(self):
        from apps.silverpalace.circuit import enrich
        from visual_processing.games.field_tasks import FieldTasks

        im = canvas()
        tasks = FieldTasks.__new__(FieldTasks)
        tasks.model = SimpleNamespace(game="genshin", match=lambda *a: False)
        with patch("visual_processing.navigation_badges.support", return_value=True):
            self.assertEqual(tasks.scene(im), "daily")
            tasks.model.match = lambda *a: True
            self.assertEqual(tasks.scene(im), "unknown")
            with patch("apps.silverpalace.circuit.label", side_effect=["", "侦探行令"]):
                self.assertEqual(enrich(im, "UNKNOWN", {}, "menu"), ("MENU", {}))
            with patch("apps.silverpalace.circuit.label", return_value="其他"):
                self.assertEqual(enrich(im, "UNKNOWN", {}, "menu"), ("UNKNOWN", {}))
            with patch("apps.silverpalace.circuit.label", return_value=""):
                self.assertEqual(enrich(im, "PAY", {}, "menu"), ("PAY", {"confirm": False}))

    def test_points_conflict_needs_independent_agreement(self):
        from unittest.mock import Mock

        from visual_processing.games.field_tasks import _points_tiebreak

        digits = r"([0-9]+\.\d)"
        values = ["287.3", "281.3", "287.3"]
        reader = Mock(model=True)
        for readings, expected in [
            (["287.3", "287.3"], 287.3),
            (["287.3", "281.3"], None),
            (["281.3", "281.3"], None),
            (["", ""], None),
        ]:
            reader.line.side_effect = readings
            self.assertEqual(_points_tiebreak(reader, values, digits), expected)

    def test_training_header_cannot_authorize_paying(self):
        from visual_processing.games.zzz_disc import PatrolMenus

        menu = PatrolMenus.__new__(PatrolMenus)
        menu.pages = SimpleNamespace(accepted_score=lambda *_: -1)
        with patch(
            "visual_processing.navigation_badges.support",
            return_value=SimpleNamespace(filtered=0.97),
        ) as hit:
            self.assertEqual(menu.score(canvas(), "TRAINING"), 0.97)
            for key in ("LIST", "TRANSFER", "STAGE", "RESULT"):
                self.assertEqual(menu.score(canvas(), key), -1)
            self.assertEqual(menu.score(canvas(), "TRAINING", 0.95), -1)
            hit.assert_called_once()

    def test_close_animation_waits_despite_text(self):
        from apps.silverpalace.circuit import enrich

        with (
            patch("apps.silverpalace.circuit.label", side_effect=["待办事项", "侦探行令"]),
            patch(
                "visual_processing.navigation_badges.compare",
                return_value=SimpleNamespace(visible=False, filtered=0.38),
            ),
        ):
            self.assertEqual(enrich(canvas(), "MENU", {}, "return"), ("UNKNOWN", {}))

    def test_new_label_not_solid_yellow(self):
        im = canvas()
        im[147:161, 713:764] = (20, 214, 250)
        self.assertFalse(scan("zzz", "DAILY", im))
        # Opaque white and red overlays should never be detected as cost-free actions.
        self.assertFalse(scan("zzz", "STAGE", im))
        self.assertFalse(scan("nte", "PAY", im))

    def test_disappearance_needs_two_later_visits_without_frame_or_session_reuse(self):
        from visual_processing.badges import BadgeHistory

        history = BadgeHistory()

        def visit(n, present, session="a"):
            data = {"page": "PHONE", "marks": [{"slot": "pass"}] if present else []}
            return history.observe("starrail", session, n, n * 1000, data)

        for n, present in [
            (1, True),
            (2, False),
            (2, False),
            (1, False),
            (3, True),
            (4, False),
        ]:
            self.assertEqual(visit(n, present), ())
        self.assertEqual(visit(5, False), ("pass",))
        self.assertEqual(visit(6, False), ())
        visit(7, True)
        visit(8, False)
        self.assertEqual(visit(9, False, "b"), ())
