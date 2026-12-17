"""Build an offline Star Rail scene index. No dev/test data or action labels."""

import argparse
from pathlib import Path
import numpy as np

from scripts.visual_dataset import samples
from visual_processing.levels.scenes import descriptor

ROOT = Path(__file__).resolve().parents[1] / "traces"


def fit(root, path):
    bank = {}
    for label, _, frame in samples(root / "visual/starrail", "train"):
        scene = label["expected"]["scene"]
        digest = label["sha256"]
        if digest in bank and bank[digest][0] != scene:
            raise ValueError("conflicting labels")
        bank[digest] = (scene, descriptor(frame.pixels))
    if not bank:
        raise ValueError("no annotated training images")
    labels, vectors = zip(*bank.values())
    with path.open("xb") as file:
        np.savez_compressed(
            file,
            schema="starrail.scenes.v1",
            labels=labels,
            vectors=np.stack(vectors),
            hashes=list(bank),
        )
    print(f"{len(bank)} images, {len(set(labels))} labels, {path.name}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    fit(args.root, args.root / "starrail-scenes-v1.npz")
