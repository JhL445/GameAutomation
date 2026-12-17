"""Synthetic labelled screens. The real control interface is never opened."""

import hashlib
import json
import tempfile
from importlib.util import find_spec
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch

from apps.field_live import LivePort
from apps.field_routine import NotSent, Review
from visual_processing.games.field_steps import Steps


class LiveChecks(TestCase):
    def test_unsafe_and_missing_evidence(self):
        port = LivePort.__new__(LivePort)
        port.game = "genshin"
        port.guard = Mock()
        port.owner = (1, 2, 3)
        port.steps = SimpleNamespace(routes={})
        before = {"scene": "world", "game": port.game}
        self.assertTrue(port.perform("open_signin", before, None, None)["unavailable"])
        with self.assertRaises(NotSent):
            port.perform("claim_bonus", before, None, None)
        with self.assertRaises(Review):
            port._check(SimpleNamespace(window=SimpleNamespace(pid=1, hwnd=3, process_started=3)))

    def test_challenge_rechecks_after_balance_lookup(self):
        port = LivePort.__new__(LivePort)
        port.game = "genshin"
        port.guard = Mock()
        port.assume_points = True
        port.start = Mock(return_value={"scene": "daily", "complete": True})
        plan = SimpleNamespace(stage=port.agent_stage, cost=40)
        with (
            patch("apps.field_single.run_one") as challenge,
            self.assertRaises(NotSent),
        ):
            port.perform("challenge", {"scene": "daily", "complete": False}, plan, 120)
        challenge.assert_not_called()


@skipUnless(find_spec("cv2"), "capture environment")
class Screens(TestCase):
    def setUp(self):
        import cv2
        import numpy as np

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.file = self.root / "daily-v1.json"
        self.box = [150, 110, 194, 140]
        self.pages = {}
        self.routes = {
            "claim_signin": [{"reviewed_free": True, "pages": ["a", "b"], "clicks": [self.box]}]
        }
        self.images = []
        log = [{"event": "begin", "game": "genshin", "version": "7.2.0"}]
        for i, kind in enumerate(("claimable", "claimed")):
            label = "ab"[i]
            im = np.zeros((1080, 1920, 3), dtype="uint8")
            im[25:65, 22:95] = 220
            im[230:270, 310 + i * 32 : 333 + i * 32] = 180
            name = f"{label}.jpg"
            self.images.append(im)
            cv2.imwrite(str(self.root / name), im)
            digest = hashlib.sha256((self.root / name).read_bytes()).hexdigest()
            log.append(
                {
                    "event": "frame",
                    "input_ready": True,
                    "file": name,
                    "sha256": digest,
                    "frame": {"client_size": [1920, 1080], "is_foreground": True},
                }
            )
            self.pages[label] = {
                "trace": ".",
                "file": name,
                "sha256": digest,
                "reviewed": True,
                "scene": "signin",
                "facts": {"signin": kind},
                "regions": [[10, 10, 50, 40], self.box],
            }
        (self.root / "events.jsonl").write_text("\n".join(map(json.dumps, log)), encoding="utf8")

    def load(self):
        self.file.write_text(
            json.dumps(
                {
                    "game": "genshin",
                    "version": "7.2.0",
                    "pages": self.pages,
                    "routes": self.routes,
                }
            ),
            encoding="utf8",
        )
        return Steps(self.root, "genshin", "7.2.0")

    def test_one_reviewed_button_and_occlusion(self):
        labels = self.load()
        self.assertEqual([labels.identify(im) for im in self.images], ["a", "b"])
        self.assertEqual(labels.routes["claim_signin", "a"][1], [(300, 220, 388, 280)])
        self.images[0][220:282, 300:390] = 0
        self.assertIsNone(labels.identify(self.images[0]))
        with self.assertRaises(ValueError):
            labels.merge("b", {"scene": "unknown", "signin": "claimable"})

    def test_signin_calibration_rejects_other_game_and_replay(self):
        self.load()
        config = json.loads(self.file.read_text(encoding="utf8"))
        path = self.root / "events.jsonl"
        rows = [json.loads(line) for line in path.read_text(encoding="utf8").splitlines()]
        for game in ("zzz", "starrail"):
            config["game"] = game
            self.file.write_text(json.dumps(config), encoding="utf8")
            rows[0].update(game=game, schema="gameplay-trace/v1")
            for row in rows[1:]:
                row["frame"].update(source="WGC", game=game)
            path.write_text("\n".join(map(json.dumps, rows)), encoding="utf8")
            steps = Steps(self.root, game, "7.2.0")
            self.assertIn(("claim_signin", "a"), steps.routes)
            for bad in ({"game": "genshin"}, {"source": "REPLAY", "game": game}):
                rows[1]["frame"].update(bad)
                path.write_text("\n".join(map(json.dumps, rows)), encoding="utf8")
                with self.assertRaises(ValueError):
                    Steps(self.root, game, "7.2.0")

    def test_unmatched_or_paid_path_blocked(self):
        path = self.routes["claim_signin"][0]
        path["reviewed_free"] = False
        with self.assertRaises(ValueError):
            self.load()
        path.update(reviewed_free=True, clicks=[[40, 40, 80, 80]])
        with self.assertRaises(ValueError):
            self.load()
        path.update(clicks=[self.box])
        self.routes["challenge"] = self.routes.pop("claim_signin")
        with self.assertRaises(ValueError):
            self.load()
