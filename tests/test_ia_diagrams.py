"""Check the editable state diagrams against local policy, without launching a game."""

import json
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import TestCase

from apps.node_control import profile
from apps.zzz.agent import LIMITS

ROOT = Path(__file__).resolve().parents[1]


def chart(name):
    # A return arrow can lead to a second drawing of the same state, e.g. WORLD@coffee.
    stem = name if name.endswith("-Routes") else f"{name}-IA-States"
    tree = ET.parse(ROOT / f"docs/{stem}.drawio")
    states = {}
    arrows = set()
    for cell in tree.iter("mxCell"):
        if cell.get("edge"):
            a, b = (cell.attrib[key].split("@")[0] for key in ("source", "target"))
            arrows.add((a, b))
            if "startArrow=block" in cell.attrib["style"]:
                arrows.add((b, a))
        elif cell.get("vertex") and cell.get("parent") != "1":
            states[cell.attrib["parent"]] = cell.attrib["value"]
    return states, arrows


class DiagramTests(TestCase):
    def test_vision_states_rates_and_main_paths(self):
        for game, name in (("starrail", "StarRail"), ("wuthering", "Wuthering")):
            views = profile(game).views
            states, arrows = chart(name)
            # The exception panel also contains task-level notes without VP labels.
            labels = {k: v for k, v in states.items() if "." in k}
            self.assertEqual({k.split("@")[0] for k in labels}, views.keys())
            for key, label in labels.items():
                state = key.split("@")[0]
                request = views[state].request
                self.assertEqual(label.split(), [state, "·", request.level, "/", str(request.fps)])
            for src, dest in arrows:
                if src in views and dest in views:
                    self.assertIn(dest, views[src].edges, (game, src, dest))

    def test_zzz_daily_states(self):
        labels, _ = chart("ZZZ")
        self.assertEqual(set(labels.values()), LIMITS.keys())
        for key, label in labels.items():
            self.assertEqual(key.split("@")[0], label)

    def test_zzz_public_daily_rules(self):
        model = ROOT / "models/zzz/daily.json"
        rules = json.loads(model.read_text(encoding="utf8"))["rules"]
        expected = {(name, dest) for name, r in rules.items() for dest in r["next"]}
        # The policy adds the monthly prompt and accepts a verified, already-claimed
        # page at any time. The diagram illustrates the latter from the world HUD.
        expected.update({("READY", "MONTHLY"), ("WORLD", "DONE")})
        _, arrows = chart("ZZZ")
        self.assertEqual(arrows, expected)

    def test_hsm_maps_cover_states_and_only_use_allowed_subgraph_edges(self):
        folder = ROOT / "docs/hsm"
        for game, slug, count in (
            ("starrail", "StarRail", 6),
            ("wuthering", "Wuthering", 6),
            ("zzz", "ZZZ", 4),
            ("genshin", "Genshin", 3),
            ("nte", "NTE", 3),
        ):
            p = profile(game)
            nodes = {**p.tasks, **p.views}
            seen = set()
            main = ET.parse(folder / f"{slug}-00.svg")
            linked = {
                n.get("{http://www.w3.org/1999/xlink}href")
                for n in main.iter("{http://www.w3.org/2000/svg}a")
            }
            self.assertEqual(linked, {f"{slug}-{n:02}.svg" for n in range(1, count + 1)})
            for num in range(count + 1):
                stem = folder / f"{slug}-{num:02}"
                self.assertGreater(stem.with_suffix(".png").stat().st_size, 20000)
                xml = ET.parse(stem.with_suffix(".drawio"))
                svg = ET.parse(stem.with_suffix(".svg"))
                if not num:
                    continue
                ids = {v.get("id"): v for v in svg.iter("{http://www.w3.org/2000/svg}g")}
                for name, v in ids.items():
                    k = name.split("@")[0]
                    seen.add(k)
                    node = nodes[k]
                    label = "".join(v.itertext())
                    self.assertIn(node.title, label)
                    if node.request:
                        self.assertIn(f"{node.request.level} / {node.request.fps}", label)
                for cell in xml.iter("mxCell"):
                    if cell.get("edge"):
                        a, b = [cell.get(t) for t in ("source", "target")]
                        self.assertIn(a, ids)
                        self.assertIn(b, ids)
                        self.assertIn(b.split("@")[0], nodes[a.split("@")[0]].edges.values())
            self.assertTrue(set(p.views) <= seen)
            if game != "zzz":
                self.assertTrue(set(p.tasks) <= seen)
