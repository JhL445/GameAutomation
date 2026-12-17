"""No live game, capture backend or production data needed."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from dataset_paths import DATASET, SETTING, dataset_path, dataset_root


class DatasetPathTests(TestCase):
    def test_local_override_and_unavailable_drive(self):
        with TemporaryDirectory() as root:
            project = Path(root).resolve()
            config = project / ".local" / "dataset.json"
            config.parent.mkdir()
            self.assertEqual(dataset_root(project, {}), project / "traces")
            target = project / "data"
            config.write_text(json.dumps({"root": str(target)}), encoding="utf8")
            with self.assertRaises(FileNotFoundError):
                dataset_root(project, {})
            target.mkdir()
            self.assertEqual(dataset_root(project, {}), target)
            self.assertEqual(dataset_root(project, {SETTING: str(config.parent)}), config.parent)
            for value in ("", "data", str(project), str(config)):
                with self.assertRaises(ValueError):
                    dataset_root(project, {SETTING: value})

    def test_only_dataset_relative_arguments_are_redirected(self):
        self.assertEqual(dataset_path("traces/zzz"), DATASET / "zzz")
        for path in (Path("work/zzz"), Path("other/traces"), Path.cwd() / "traces"):
            self.assertEqual(dataset_path(path), path)
