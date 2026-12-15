"""Verify distributed model files and exercise their production loaders offline."""

from hashlib import sha256
import json

from apps.field_game import GAMES
from apps.zzz.agent import Policy
from apps.zzz.simulator import Policy as SimulatorPolicy
from visual_processing.games.guide_model import GuideModel
from visual_processing.games.relic_model import Classifier
from visual_processing.games.training import Training
from visual_processing.games.zzz import Vision
from visual_processing.games.zzz_patrol import PatrolVision
from visual_processing.games.zzz_simulator import SimulatorVision
from visual_processing.weights import MODELS


def digest(path):
    """Hash portable JSON as LF and preserve every byte of binary model packs."""
    data = path.read_bytes()
    if path.suffix == ".json":
        data = data.replace(b"\r\n", b"\n")
    return sha256(data).hexdigest()


def check():
    files = json.loads((MODELS / "manifest.json").read_text(encoding="utf8"))
    paths = {p.relative_to(MODELS).as_posix(): p for p in MODELS.glob("*/*") if p.is_file()}
    if files.keys() != paths.keys():
        raise ValueError(f"Model set changed: {files.keys() ^ paths.keys()}")
    for name, path in paths.items():
        if digest(path) != files[name]:
            raise ValueError(f"Checksum mismatch: {name}")

    GuideModel.load(MODELS / "starrail/guide-v2.npz")
    Classifier.load(MODELS / "starrail/relic-v1.npz")
    Training()
    for game, adapter in GAMES.items():
        if adapter.agent.MODEL().game != game:
            raise ValueError(game)

    zzz = MODELS / "zzz"
    Vision.load(zzz / "daily.npz")
    PatrolVision()
    SimulatorVision.load(zzz / "team.npz")
    for name in ("daily", "team", "solo"):
        data = json.loads((zzz / f"{name}.json").read_text(encoding="utf8"))
        if name == "daily":
            Policy(data["rules"])
        else:
            SimulatorPolicy(data["rules"], data["opener"], data.get("team") is True)
    return len(files)


if __name__ == "__main__":
    print(f"Verified {check()} model assets for four games.")
