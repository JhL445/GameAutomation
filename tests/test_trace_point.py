"""Offline fixture and journal checks. No profile or real input required."""

import json
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from apps.launcher.monitor import diagnostic_rows
from ext_intf import LaunchError
from scripts.check_daily import check_genshin, genshin_status
from scripts.curate_traces import pin
from scripts.trace_point import locate


class TracePoint(TestCase):
    def setUp(self):
        d = TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)

    def write(self, relative, obj):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(obj, list):
            text = "".join(json.dumps(x) + "\n" for x in obj)
        else:
            text = json.dumps(obj)
        path.write_text(text, encoding="utf8")
        return path

    def segment(self, game, folder):
        img = b"pixels"
        source = {"game": game, "session_id": "capture", "frame_id": 6}
        log = self.write(
            folder + "/events.jsonl",
            [
                {"event": "begin", "game": game},
                {
                    "event": "frame",
                    "file": "test.jpg",
                    "frame": source,
                    "sha256": sha256(img).hexdigest(),
                },
                {
                    "event": "stop",
                    "session_id": "capture",
                    "frame_id": 6,
                    "node": "seek",
                    "code": "UNVERIFIED",
                },
            ],
        )
        (log.parent / "test.jpg").write_bytes(img)
        return log

    def test_unexpected_page_and_digest(self):
        path = self.segment("nte", "nte/test")
        frames = locate(path.parent, frame=6, session="capture", verify=True)
        self.assertEqual(frames[-1]["node"], "seek")
        latest = self.write(
            "latest.json",
            {
                "game": "nte",
                "trace": str(path.parent.parent),
                "trace_point": {
                    "trace": "test",
                    "session_id": "capture",
                    "frame_id": 6,
                    "event": "stop",
                },
            },
        )
        self.assertEqual(locate(latest, root=self.root, verify=True)[0]["image_check"], "verified")
        (path.parent / "test.jpg").write_bytes(b"other")
        with self.assertRaises(ValueError):
            locate(path, verify=True)

    def test_duplicate_numbers_require_session(self):
        path = self.write(
            "supervision/route-example.jsonl",
            [
                {
                    "event": "STOP",
                    "frame": {"session_id": s, "frame_id": 7},
                    "expected": ["WORLD"],
                    "dispatch": "SENT",
                    "requested_phase": "world",
                    "reason": "UNVERIFIED",
                }
                for s in ("a", "b")
            ],
        )
        with self.assertRaisesRegex(ValueError, "--session"):
            locate(path, frame=7)
        self.assertEqual(locate(path, frame=7, session="a")[0]["dispatch"], "SENT")

    def test_challenge_and_no_later_sample(self):
        self.segment("genshin", "genshin/daily/id/one/entry")
        data = {
            "game": "genshin",
            "run_id": "id",
            "pending": "challenge",
            "events": [
                {
                    "checkpoints": [
                        {
                            "phase": "matched",
                            "trace": "one/entry",
                            "session_id": "capture",
                            "frame_id": 6,
                        }
                    ]
                }
            ],
            "failure": {
                "phase": "matched",
                "expected": "CLEAR",
                "reason": "timeout",
                "last_confirmed": {
                    "phase": "matched",
                    "frame_id": 6,
                    "session_id": "capture",
                },
            },
        }
        path = self.write("daily.json", {"id": data, "earlier": dict(data, run_id="earlier")})
        with self.assertRaisesRegex(ValueError, "--run"):
            locate(path)
        first, last = locate(path, run="id", verify=True, root=self.root)
        self.assertEqual(first["image_check"], "verified")
        self.assertEqual(last["image_check"], "no_frame")
        self.assertIsNone(last["frame_id"])
        self.assertEqual(last["last_confirmed"]["frame_id"], 6)
        self.assertEqual(last["pending"], "challenge")

    def test_merged_last_zzz_observation_is_not_the_last_saved_image(self):
        failure = {
            "phase": "routine",
            "code": "UNVERIFIED",
            "last_observation": {"node": "daily.DONE", "session": "s", "frame": 15},
            "last_kept": {
                "events": "daily/events.jsonl",
                "line": 1,
                "session": "s",
                "frame": 9,
            },
        }
        path = self.write("summary.json", {"game": "zzz", "failure": failure})
        self.write(
            "daily/events.jsonl",
            [
                {
                    "schema": "vision-event.v1",
                    "game": "zzz",
                    "session": "s",
                    "source": {"frame": 9, "sample": "images/observation.json"},
                    "scene": "DONE",
                }
            ],
        )
        doc = self.write(
            "daily/images/observation.json",
            {
                "source": {"game": "zzz", "frame_id": 9, "session_id": "s"},
                "trace": {"sha256": sha256(b"pixels").hexdigest()},
            },
        )
        doc.with_name("frame.png").write_bytes(b"pixels")
        kept, stop = locate(path, verify=True)
        self.assertEqual((kept["frame_id"], kept["image_check"]), (9, "verified"))
        self.assertEqual((stop["frame_id"], stop["image_check"]), (15, "no_reference"))
        self.assertIn("daily.DONE", str(diagnostic_rows({"failure": failure})))
        events = path.parent / "daily" / "events.jsonl"
        events.write_text(
            events.read_text(encoding="utf8").replace("zzz", "other"), encoding="utf8"
        )
        with self.assertRaisesRegex(ValueError, "留存行"):
            locate(path, verify=True)

    def test_first_rejected_pair_survives_curation(self):
        rows = [
            {
                "event": "frame",
                "frame": {"session_id": "s", "frame_id": i},
                "sha256": "a",
            }
            for i in range(1, 13)
        ]
        rows.append(
            {
                "event": "stop",
                "session_id": "s",
                "first_frames": [[6, "OTHER"], [7, "OTHER"]],
            }
        )
        self.assertTrue({5, 6} <= pin(rows, set())[1])

    def test_no_actions_for_stale_version_or_missing_claims(self):
        from apps.genshin.strategy import VERSION

        with patch("scripts.check_daily.menus") as menus:
            with self.assertRaises(LaunchError):
                check_genshin("future", self.root)
            menus.assert_not_called()
        self.assertEqual(
            genshin_status(VERSION, self.root)["missing_claims"],
            ["claim_bonus", "claim_commissions"],
        )
        with patch(
            "scripts.check_daily.menus",
            return_value={"claim_bonus", "claim_commissions"},
        ):
            self.assertTrue(check_genshin(VERSION, self.root)["claim_routes_present"])
