"""Synthetic rotations exercise gestures and feedback without user recordings."""

from dataclasses import asdict
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from apps.combo_library import HUMAN


def synthetic_rotations(test):
    folder = TemporaryDirectory()
    test.addCleanup(folder.cleanup)
    root = Path(folder.name)
    # Each symbol describes a skill category or a switch, using uniform test delays.
    keys = dict(a="attack", h="heavy", s="skill", e="echo", b="burst")
    for name, pattern in (("tacet", "ahhae3asahhea2aeab1"), ("steel", "sa2sa4sa3sa1bhhs")):
        battle = HUMAN[name]
        slot = battle.opener
        steps = []
        for key in pattern:
            steps.append((slot, "field_" + keys.get(key, key), 0.2))
            if key.isdigit():
                slot = int(key)
        target = root / battle.game / (name + ".json")
        target.parent.mkdir()
        target.write_text(
            json.dumps(dict(schema=1, battle=asdict(battle), steps=steps)), encoding="utf8"
        )
    override = patch("apps.human_rotation.MODELS", root)
    override.start()
    test.addCleanup(override.stop)
