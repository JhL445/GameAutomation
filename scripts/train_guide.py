"""Train a separate model on guide, character and equipped-item annotations only."""

import argparse
from collections import Counter

from visual_processing.games.guide_model import GuideModel
from visual_processing.trace import TRACE_ROOT
from .visual_dataset import _run_key, samples


def train(path, root=TRACE_ROOT / "starrail"):
    hashes, runs, counts = set(), set(), Counter()

    def examples():
        for label, item, frame in samples(root, "train"):
            expected = label["expected"]
            scene, facts = expected["scene"], expected.get("facts", {})
            if (
                (scene in ("RELIC", "EQUIPPED_RELIC") and "hits" in facts and "name" in facts)
                or (scene == "CHARACTER" and "stats" in facts)
                or scene in ("NAMELESS_HONOR", "DAILY_TRAINING", "BUILD_PLAN")
            ):
                hashes.add(label["sha256"])
                runs.add(_run_key(item["source"]))
                counts[scene] += 1
                yield frame.pixels, scene, facts

    model = GuideModel.fit(examples())
    model.save(path, hashes, runs)
    return dict(counts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="使用已标注的训练组拟合指南页签、角色属性和已装备遗器模型"
    )
    parser.add_argument("path")
    print(train(parser.parse_args().path))
