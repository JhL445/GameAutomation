"""Exercise the same public entry points as a fresh checkout."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from apps.combo_library import CATALOG, ComboLibrary, Unavailable
from apps.field_game import GAMES
from examples.demo import decisions, lookup
from ext_intf import launch


class DistributionTests(TestCase):
    def test_local_profiles_do_not_modify_examples(self):
        template = launch.TEMPLATES / "starrail.yaml"
        original = template.read_bytes()
        with TemporaryDirectory() as tmp, patch.object(launch, "PROFILES", Path(tmp) / "empty"):
            self.assertEqual(
                launch.profile_ids(),
                ["genshin", "nte", "silverpalace", "starrail", "wuthering", "zzz"],
            )
            for key in launch.profile_ids():
                self.assertEqual(launch.load_profile(key).game, key)
            changed = replace(launch.load_profile("starrail"), name="Custom")
            launch.save_profile(changed)
            self.assertEqual(launch.load_profile("starrail"), changed)
            self.assertEqual(launch.profile_ids().count("starrail"), 1)
            self.assertEqual(template.read_bytes(), original)

    def test_manifest_normalizes_only_json_line_endings(self):
        from scripts.check_models import digest

        with TemporaryDirectory() as tmp:
            for suffix in (".json", ".npz"):
                path = Path(tmp) / ("asset" + suffix)
                path.write_bytes(b"{}\n")
                expected = digest(path)
                path.write_bytes(b"{}\r\n")
                self.assertEqual(digest(path) == expected, suffix == ".json")
                path.write_bytes(b"[]\n")
                self.assertNotEqual(digest(path), expected)

    def test_examples(self):
        hsr, zzz, gen, wu = decisions()
        self.assertEqual(hsr["decision"], "RUN_ECHO_ONCE")
        self.assertEqual(zzz["proposed"]["operation"], "click_element")
        self.assertEqual([gen["simulation"], wu["simulation"]], ["finish", "finish"])
        self.assertEqual(list(lookup())[-1]["stop"], "NEEDS_CALIBRATION")

    def test_ambiguous_catalog_is_rejected_before_execution(self):
        combo = CATALOG[0]
        with self.assertRaises(ValueError):
            ComboLibrary([combo, replace(combo, id="duplicate")])
        with self.assertRaises(Unavailable):
            ComboLibrary([]).select(combo.battle)

    def test_versions_are_read_from_fixture_not_installed_games(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "config.ini").write_text("[General]\ngame_version=1.2.3")
            self.assertEqual(GAMES["genshin"].version(base / "game.exe"), "1.2.3")
            (base / "launcherDownloadConfig.json").write_text(
                '{"bundles":{"UHD":{"version":"2.3"}}}'
            )
            self.assertEqual(GAMES["wuthering"].version(base / "a/b/c/game.exe"), "2.3")

    def test_observation_demo_switches_on_evidence(self):
        from examples.nodes import decisions as nodes

        self.assertEqual(
            [row[2:] for row in nodes()],
            [
                ("C4.auto", "periodic", "L3", 2),
                ("C4.fight", "continuous", "L1", 24),
                ("C4.seek", "continuous", "L1", 18),
                ("C4.interact", "event", "L3", 2),
                ("daily.WORLD", "event", "L3", 2),
                ("daily.DONE", "event", "L3", 2),
            ],
        )


class OptionalTextModelTests(TestCase):
    @patch("visual_processing.l3_ocr.recognizer", return_value=None)
    def test_missing_ocr_never_confirms_a_balance_tab_or_reward(self, _):
        import numpy as np

        from apps.silverpalace.practice import label
        from apps.zzz.closing import training_header
        from visual_processing.games.genshin_training import _ratio
        from visual_processing.games.silverpalace_hud import _read
        from visual_processing.games.zzz_energy import daily_ratio

        image = np.zeros((1080, 1920, 4), dtype=np.uint8)
        image[153:205, 1120:1220, :3] = (0, 200, 255)
        self.assertFalse(training_header(image))
        self.assertIsNone(daily_ratio(image))
        box = (0, 0, 32, 32)
        self.assertIsNone(_ratio(image, box))
        self.assertEqual(label(image, box), "")
        crop = image[:32, :32, :3]
        self.assertEqual(_read(crop.shape, crop.tobytes()), "")
