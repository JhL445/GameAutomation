"""Optional local, manually reviewed menu transitions. No input or payment API.

Two kinds of labels are kept separate: screen facts and demonstration gestures.
The live adapter checks both over two fresh frames. Never learn a click location
from OCR text alone or replay a command from a recorded frame.
"""

import json
from pathlib import Path

from visual_processing.demonstration import events, load_image

from .field import patch

FIELDS = {
    "daily": {
        "claimed_tiers",
        "claimable",
        "echo_obtained",
        "task_ready",
        "waveplate_task_remaining",
        "bonus_claimed",
        "complete",
        "commission_rewards",
        "resin_progress",
        "activity",
    },
    "signin": {"signin"},
    "pass": {"battle_pass", "pass_rewards", "free_task_ready"},
    "world": set(),
    "menu": set(),
}
ROUTES = {
    "claim_signin",
    "open_signin",
    "return_world",
    "open_pass",
    "claim_battle_pass",
    "claim_pass_rewards",
    "complete_pass_task",
    "open_pass_rewards",
}
GAME_ROUTES = {
    "starrail": set(),
    "zzz": set(),
    "genshin": {"claim_commissions", "claim_bonus"},
    "wuthering": {"claim_tiers", "claim_activity", "obtain_echo", "scan_tasks"},
}


ENDPOINTS = {
    "open_signin": ("world", "signin"),
    "return_world": ("signin", "world"),
    "claim_signin": ("signin", "signin"),
    "open_pass": ("daily", "pass"),
    "claim_battle_pass": ("pass", "pass"),
    "claim_pass_rewards": ("pass", "pass"),
    "complete_pass_task": ("pass", "pass"),
    "open_pass_rewards": ("pass", "pass"),
}


def region(rect):
    if not (
        isinstance(rect, list)
        and len(rect) == 4
        and all(type(x) is int for x in rect)
        and 0 <= rect[0] < rect[2] <= 960
        and 0 <= rect[1] < rect[3] <= 540
        and rect[2] - rect[0] >= 6
        and rect[3] - rect[1] >= 6
    ):
        raise ValueError("invalid 960x540 label")
    return tuple(rect)


class Steps:
    """Match one page and reject ambiguous labels, including similar buttons."""

    def __init__(self, root: Path, game, version):
        self.game = game
        self.waveplate_rows = {}
        self.counter = None
        self.pages = {}
        self.routes = {}
        file = root / "daily-v1.json"
        if not file.is_file():
            return
        config = json.loads(file.read_text(encoding="utf8"))
        if (config["game"], config["version"]) != (game, version):
            raise ValueError("calibration_version")
        for label, row in config["pages"].items():
            if not label or row.get("reviewed") is not True or row.get("scene") not in FIELDS:
                raise ValueError("unreviewed label")
            facts = row.get("facts", {})
            if not set(facts) <= FIELDS[row["scene"]]:
                raise ValueError("unknown fact")
            folder = (root / row["trace"]).resolve()
            if not folder.is_relative_to(root.resolve()):
                raise ValueError("unexpected sample path")
            log = events(folder)
            if (log[0].get("game"), log[0].get("version")) != (game, version):
                raise ValueError("unexpected training trace")
            item = next(e for e in log if e["event"] == "frame" and e["file"] == row["file"])
            if (
                not item["input_ready"]
                or not item["frame"]["is_foreground"]
                or item["sha256"] != row["sha256"]
            ):
                raise ValueError("sample identity")
            if game in ("starrail", "zzz") and (
                item["frame"].get("source") != "WGC"
                or item["frame"].get("game") != game
                or log[0].get("schema") != "gameplay-trace/v1"
            ):
                raise ValueError("unexpected reward capture")
            im = load_image(folder, item)
            refs = {region(box): patch(im, box).copy() for box in row["regions"]}
            if (
                im.shape[:2] != (1080, 1920)
                or len(refs) < 2
                or any(x.std(axis=(0, 1)).max() < 8 for x in refs.values())
            ):
                raise ValueError("ambiguous calibration")
            if "waveplate_row" in row:
                # The reviewed title locates the live counter. Never copy the
                # reference frame's progress onto a later challenge.
                index = row["waveplate_row"]
                if (game, version, row["scene"]) != ("wuthering", "3.8.0", "daily") or (
                    type(index) is not int
                    or index not in (1, 2, 3)
                    or "waveplate_task_remaining" in facts
                    or (225, 118 + (index - 1) * 70, 374, 134 + (index - 1) * 70) not in refs
                ):
                    raise ValueError("unverified waveplate row")
                self.waveplate_rows[label] = index
            self.pages[label] = (row["scene"], facts, refs)
        for action, variants in config["routes"].items():
            allowed = ROUTES | GAME_ROUTES[game]
            if game == "starrail":
                allowed = {"open_signin", "claim_signin", "return_world"}
            if action not in allowed:
                raise ValueError("unsupported daily operation")
            for route in variants:
                keys = route["pages"]
                clicks = route["clicks"]
                if (
                    route.get("reviewed_free") is not True
                    or not 2 <= len(keys) <= 10
                    or len(keys) != len(set(keys))
                    or len(clicks) + 1 != len(keys)
                    or not all(k in self.pages for k in keys)
                ):
                    raise ValueError("unreviewed path")
                a, b = self.pages[keys[0]], self.pages[keys[-1]]
                if (a[0], b[0]) != ENDPOINTS.get(action, ("daily", "daily")):
                    raise ValueError("unexpected menu transition")
                if action in (
                    "claim_signin",
                    "claim_battle_pass",
                    "claim_pass_rewards",
                ):
                    field = action.removeprefix("claim_")
                    if a[1].get(field) != "claimable" or b[1].get(field) != "claimed":
                        raise ValueError("unverified reward labels")
                if (
                    action == "complete_pass_task"
                    and game == "zzz"
                    and (
                        a[1].get("battle_pass") != "incomplete"
                        or a[1].get("free_task_ready") is not True
                        or b[1].get("battle_pass") != "claimable"
                    )
                ):
                    raise ValueError("unverified task labels")
                moves = []
                for key, box in zip(keys, clicks):
                    if box == "escape":
                        moves.append(box)
                        continue
                    rect = region(box)
                    if (
                        rect not in self.pages[key][2]
                        or rect[2] - rect[0] > 300
                        or rect[3] - rect[1] > 140
                    ):
                        raise ValueError("button region not independently matched")
                    moves.append(tuple(v * 2 for v in rect))
                index = (action, keys[0])
                if index in self.routes:
                    raise ValueError("ambiguous path")
                self.routes[index] = (keys, moves)

    def identify(self, im):
        if im.shape[:2] != (1080, 1920):
            return None
        import cv2

        def matches(label, rect, ref):
            tile = patch(im, rect)
            delta = cv2.absdiff(tile, ref).mean()
            if delta > 8:
                # The terminal is translucent. Keep both labels, both icons
                # and the title mandatory, with a stricter shape test on drift.
                if self.game != "wuthering" or label != "wu_terminal" or delta > 16:
                    return False
                return cv2.matchTemplate(tile, ref, cv2.TM_CCOEFF_NORMED)[0, 0] >= 0.985
            score = cv2.matchTemplate(tile, ref, cv2.TM_CCOEFF_NORMED)[0, 0]
            if score >= 0.965:
                return True
            # At UHD the 2px scrollbar track gains antialiased edges. Keep
            # every reward mark and task cue strict, test the track by shape.
            if (
                self.game == "wuthering"
                and label == "tier80_done"
                and rect == (933, 324, 939, 336)
                and score >= 0.90
            ):
                return (
                    tile[:, 5:7].mean() < 45 and min(tile[:, :3].mean(), tile[:, -3:].mean()) > 75
                )
            return False

        hits = []
        for label, (_, _, refs) in self.pages.items():
            if all(matches(label, rect, ref) for rect, ref in refs.items()):
                hits.append(label)
        # A reviewed campaign on the event list has more specific evidence
        # than the header alone. Conflicting campaign states still fail closed.
        if (
            self.game == "wuthering"
            and "wu_events" in hits
            and any(self.pages[key][0] == "signin" for key in hits)
        ):
            hits.remove("wu_events")
        if len(hits) > 1:
            raise ValueError("conflicting_page_templates")
        return hits[0] if hits else None

    def defeated(self, label, im):
        if label != "kill_gap" or (223, 224, 336, 242) not in self.pages[label][2]:
            return None
        from .resource import Counter

        if self.counter is None:
            self.counter = Counter()
        return self.counter.read(im, (220, 242, 267, 265), r"([0-9]|1[0-5])/15")

    def progress(self, label, im):
        if label not in self.waveplate_rows:
            return None
        from .resource import Counter

        if self.counter is None:
            self.counter = Counter()
        y = 203 + 70 * (self.waveplate_rows[label] - 2)
        used = self.counter.read(im, (219, y, 289, y + 24), r"(0|[1-9][0-9]{0,2})/180")
        return 180 - used if type(used) is int and 0 <= used <= 180 else None

    def merge(self, label, view):
        if label is None:
            return view
        scene, facts, _ = self.pages[label]
        if (
            view["scene"] not in (scene, "unknown")
            or (scene in ("daily", "world") and view["scene"] != scene)
            or any(view.get(k) is not None and view[k] != v for k, v in facts.items())
        ):
            raise ValueError("conflicting_observations")
        return {**view, **facts, "scene": scene, "label": label}
