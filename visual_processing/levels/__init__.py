"""Levelled visual observations. V1 callers continue to use their existing adapters."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from importlib import import_module
from time import perf_counter_ns
from weakref import ref

from ext_intf.launch import LaunchError
from ext_intf.reference import reference_frame

from ..observation import Observation, Reader
from .confidence import Confidence

SCHEMA = "gameautomation.observation.v2"
GAMES = {
    game: "." + game for game in ("starrail", "wuthering", "zzz", "genshin", "nte", "silverpalace")
}


@dataclass
class Perception(Observation):
    objects: list = field(default_factory=list)
    temporal: dict | None = None
    requested: tuple = ()
    confidence: Confidence = field(default_factory=Confidence)

    def as_dict(self, *, evidence=False):
        source = self.frame.metadata()
        game = source["game"]
        data = {
            "schema": SCHEMA,
            "game_schema": f"{game}.observation.v2",
            "source": {
                **source,
                "dpi": self.frame.window.dpi,
                "window_mode": self.frame.window.window_mode,
            },
            "level": self.detail,
            "requested": list(self.requested),
            "scene": self.scene,
            "facts": self.facts,
            "elements": self.elements,
            "objects": self.objects,
            "coordinates": "image_px",
            "quality": dict(
                status=self.status,
                issues=self.issues,
                elapsed_ms=self.elapsed_ms,
                **self.confidence.metadata(),
            ),
        }
        if self.temporal is not None:
            data["temporal"] = self.temporal
        if evidence:
            data["evidence"] = self.evidence
        return data


class History:
    """Keep one thumbnail per game. Compare only adjacent frames with identical requests."""

    def __init__(self):
        self.last = {}
        self.badges = None

    def update(self, obs):
        import cv2
        import numpy as np

        f = obs.frame
        game = f.window.game
        group = (
            f.origin,
            f.session_id,
            f.window.hwnd,
            f.window.process_started,
            f.window.client_rect,
            f.window.display_key,
            obs.detail,
            obs.requested,
        )
        view = obs.evidence.get("navigation_badges")
        if view and not obs.issues:
            if self.badges is None:
                from ..badges import BadgeHistory

                self.badges = BadgeHistory()
            gone = self.badges.observe(
                game, group, f.frame_id, f.captured_ns, view, layout=obs.facts.get("menu_layout")
            )
            if gone:
                view["no_longer_visible"] = list(gone)
        thumb = cv2.resize(f.pixels, (160, 90), interpolation=cv2.INTER_LINEAR)[:, :, 1]
        prior = self.last.get(game)
        count, since = 1, f.captured_ns
        info = {"scene_changed": None, "image_change_ratio": None, "changed_fields": []}
        if prior and prior[0] == group and f.frame_id == prior[1] + 1 and f.captured_ns > prior[2]:
            _, _, _, scene, facts, prev, n, first = prior
            changed = scene != obs.scene
            if not changed:
                count, since = n + 1, first
            info.update(
                scene_changed=changed,
                image_change_ratio=round(float(np.mean(cv2.absdiff(prev, thumb) > 16)), 5),
                changed_fields=sorted(
                    k
                    for k in facts.keys() | obs.facts.keys()
                    if k not in facts or k not in obs.facts or facts[k] != obs.facts[k]
                ),
            )
        self.last[game] = (
            group,
            f.frame_id,
            f.captured_ns,
            obs.scene,
            deepcopy(obs.facts),
            thumb,
            count,
            since,
        )
        return dict(
            info,
            stable_scene_frames=count,
            scene_duration_ms=(f.captured_ns - since) / 1e6,
        )


def plan(fields, level, requested):
    if level not in (None, "L1", "L2", "L3"):
        raise ValueError("level must be L1, L2 or L3")
    if isinstance(requested, str):
        raise ValueError("requested must be a collection of field names")  # noqa: TRY004 - v2 request validation uses ValueError
    names = tuple(sorted(set(requested or ())))
    if any(k not in fields for k in names):
        raise ValueError(f"unsupported field in {names}")
    # Unscoped v2 calls start with menu detail. An explicit probe or reflex
    # request can still select the minimum depth for its named fields.
    minimum = max((fields[k] for k in names), default=3)
    depth = int(level[1]) if level else minimum
    if names and minimum > depth:
        raise ValueError("requested fields require a higher level")
    return depth, names


class Pipeline:
    def __init__(self, owner, root):
        self.owner = owner
        self.root = root
        self.games = {}
        self.history = History()
        self._upgrade = None

    def prepare(self, game):
        if game not in GAMES:
            raise LaunchError("UNSUPPORTED_GAME", f"No v2 processor for {game}")
        if game not in self.games:
            module = import_module(GAMES[game], __name__)
            self.games[game] = module.Adapter(self.root, self.owner)
        return self.games[game]

    async def run(self, frame, *, level, requested, evidence, temporal):
        start = perf_counter_ns()
        game = frame.window.game
        if game not in GAMES:
            raise LaunchError("UNSUPPORTED_GAME", f"No v2 processor for {game}")
        module = import_module(GAMES[game], __name__)
        depth, names = plan(module.FIELDS, level, requested)
        source = frame
        # Only an adjacent, deeper pass over the identical immutable acquisition
        # may reuse deterministic work. A second exposure must be independent.
        last, self._upgrade = self._upgrade, None
        reuse = (
            last
            and last[0]() is source
            and last[2] < depth
            and not source.pixels.flags.writeable
            and last[3] is self.owner._ocr
        )
        scaled = last[1]() if reuse else None
        frame = scaled if scaled is not None else reference_frame(source)
        adapter = self.prepare(game)
        result = Perception(frame, detail=f"L{depth}", requested=names)
        reader = Reader(
            result,
            self.owner.ocr if depth >= 2 else None,
            evidence=evidence,
            model=self.owner.model,
            guide=self.owner.guide,
            line_ocr=depth == 3 and self.owner.line_ocr,
        )
        if reuse:
            reader.probes = last[4]
        await adapter.extract(reader, depth, set(names))
        if depth == 3 and evidence:
            from ..badges import annotate

            annotate(reader)
        if result.scene == "UNKNOWN" and not result.issues:
            result.issues.append("scene_unresolved")
        if names:
            # Projecting away a fact must not hide a reason to wait for a new frame.
            if "transition_hint" in result.facts and "transition_hint" not in names:
                result.confidence.candidates["transition_hint"] = result.facts["transition_hint"]
            result.facts = {
                k: result.facts.get(k) for k in names if k not in ("scene", "elements", "objects")
            }
            for k, v in result.facts.items():
                if v is None:
                    result.issues.append(f"unknown:{k}")
            if "elements" not in names:
                result.elements.clear()
            if "objects" not in names:
                result.objects.clear()
        adapter.assess(result, depth, self.owner.candidates)
        result.confidence.finish(result)
        if temporal:
            result.temporal = self.history.update(result)
        if depth < 3 and not source.pixels.flags.writeable:
            self._upgrade = (
                ref(source),
                ref(frame),
                depth,
                self.owner._ocr,
                reader.probes,
            )
        result.elapsed_ms = round((perf_counter_ns() - start) / 1e6, 3)
        return result
