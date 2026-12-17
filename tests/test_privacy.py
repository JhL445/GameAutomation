"""Synthetic account and capture data must not cross the publication boundary."""

from unittest import TestCase
from unittest.mock import AsyncMock, Mock, patch
from io import BytesIO

from scripts.check_public import inspect
from visual_processing.games.resource import Counter


class PublicationTests(TestCase):
    def test_private_locations(self):
        for name in (
            ".local/settings.json",
            "state/day.json",
            "traces/report.txt",
            "datasets/labels.csv",
            "dataset/actions.json",
            "runs/metrics.json",
            "replay/session.json",
            "work/notes.txt",
            "reference/file.md",
            "examples/full.png",
            "docs/hsm/capture.png",
            "docs/hsm/ZZZ-05.png",
        ):
            self.assertTrue(inspect(name, b""))
        self.assertTrue(inspect("profiles/custom.yaml", b"executable: private"))
        self.assertTrue(inspect("docs/note.md", b"tester" + b"@example.invalid"))
        self.assertTrue(inspect("settings.txt", b"C:" + b"/Users/" + b"test/config"))
        self.assertIsNone(inspect("docs/note.md", b"Shared documentation"))

    def test_region_template_cannot_be_distributed(self):
        import numpy as np

        for key in ("region", "runs", "ENTRY_1", "counts_4_0"):
            buf = BytesIO()
            np.savez(buf, **{key: [0]})
            self.assertTrue(inspect("models/demo/features.npz", buf.getvalue()))

    def test_dynamic_material_counts_must_agree(self):
        reader = Counter.__new__(Counter)
        reader.ocr = Mock()
        for responses, expected in (
            (("6/9", "6/9", "", ""), [6, 9]),
            (("6/9", "6/9", "7/9", ""), None),
            (("", "", "6/9", ""), None),
            (("6/0",) * 4, None),
        ):
            reader.ocr.read = AsyncMock(side_effect=[[Mock(text=v)] for v in responses])
            with patch("visual_processing.games.resource.patch"):
                self.assertEqual(reader.ratio(None, (0, 0, 1, 1)), expected)
