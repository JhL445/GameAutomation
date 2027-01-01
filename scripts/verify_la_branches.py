"""Validate then freeze, or test immutable LA branches in a separate offline process."""

from hashlib import sha256
from time import perf_counter

from apps.adaptive_rules import AdaptiveRuleManager
from apps.claude_authoring import source_hint
from apps.growth import read
from apps.recovery import Supervisor
from dataset_paths import DATASET
from scripts.author_la_branches import TASKS
from scripts.author_la_branches import (
    events,
    identity,
    independent,
    load,
    local_exit,
    one,
)


def continue_page(game, point, scene, pair):
    """Use the existing game-specific decisions. No mock action or success receipt."""
    if game in ("starrail", "zzz", "wuthering"):
        return local_exit(game, None, pair)
    if game == "genshin":
        from apps.genshin.live_daily import world_menu
        from visual_processing.games.genshin import Genshin

        model = Genshin()
        field = all(model.match(f.pixels, "WORLD") for f in pair)
        op = world_menu(TASKS[game].node) if field else None
        return ("WORLD" if op else None), {"next": op, "world": field}
    from apps.nte.nodes import BY_SCENE
    from apps.paired_control import PairGate
    from visual_processing.games.nte_growth import GrowthVision

    case = TASKS[game]
    rows = events(one(DATASET / "nte/daily", point[0]))
    (receipt,) = [r for r in rows if r["event"] == "receipt"]
    (action,) = [r for r in rows if r["event"] == "decision"]
    original = GrowthVision(DATASET / "nte")
    states = [original.read(f.pixels) for f in pair]
    first, last = pair
    t = receipt["completed_ns"]
    meta = {"original": states, "after_leave_ms": round((last.captured_ns - t) / 1e6)}
    if (
        action["intent"] != case.intent
        or receipt["state"] != "SENT"
        or receipt["session_id"] != first.session_id
        or receipt["session_id"] != action["command"]["session_id"]
        or receipt["frame_id"] != action["command"]["frame_id"]
        or first.frame_id <= receipt["frame_id"]
        or first.captured_ns - t < 200_000_000
        or last.captured_ns - t > 120_000_000_000
        or set(states) - {"WORLD", "UNKNOWN"}
        or scene != "WORLD"
    ):
        return None, meta
    gate = PairGate(game)
    gate.locator.current = case.node
    gate.locator.after = t
    gate.expected = frozenset(case.expected)
    gate.adopt_navigation(pair, BY_SCENE[scene])
    return gate.last.scene, dict(meta, next=gate.locator.current)


def evaluate(root, game, row, training):
    case = TASKS[game]
    folder = root / game
    report = {"external_calls": 0, "mode": "validation" if training else "holdout"}
    if not row["verified"]:
        return dict(report, blocked="unverified receipt")
    frozen = row["training"]
    manager = AdaptiveRuleManager(game, replay_root=folder)
    if training:
        record = read(folder / "receipt.json")
        if (
            sha256((folder / "receipt.json").read_bytes()).hexdigest() != row["digest"]
            or record["source_sha256"] != source_hint(game)[1]
        ):
            raise ValueError("source or answer changed after dispatch")
        train = load(game, case.train)
        if identity(train) != frozen:
            raise ValueError("changed training data")
        trial = manager.authored(
            record, train[0], node=case.node, intent=case.intent, pages=case.expected, pending=False
        )
    else:
        approved = read(root / "validation.json")[game]
        if not approved.get("validation", {}).get("resumed"):
            return dict(report, blocked="no validated rule")
        trial = manager.frozen_branch(
            approved["binding"],
            node=case.node,
            intent=case.intent,
            pages=case.expected,
            digest=approved["digest"],
        )

    def verify(point, frames):
        t = perf_counter()
        owner = Supervisor(game, context={"intent": case.intent})

        def local(scene, pair):
            return continue_page(game, point, scene, pair)

        try:
            result = owner.resume_branch(
                trial,
                frames[-2:],
                local,
                node=case.node,
                expected=case.expected,
                pending=False,
                training=training,
            )
            result.update(local_ms=round((perf_counter() - t) * 1000), history=owner.recent)
            return result
        finally:
            owner.finish()

    if training:
        # Rechecking an existing report must never overwrite a frozen trial.
        if trial.path.exists():
            existing = read(root / "validation.json").get(game, {})
            if existing.get("digest") != sha256(trial.path.read_bytes()).hexdigest():
                raise ValueError("unsealed or modified trial")
            return existing
        result = verify(case.train, train)
        return dict(
            report,
            validation=result,
            binding=record["binding"],
            digest=sha256(trial.path.read_bytes()).hexdigest(),
        )
    if read(trial.path).get("status") != "validated":
        return dict(report, blocked="no validated rule")
    before = trial.path.read_bytes()
    seen = [frozen]
    tests = []
    for point in case.held:
        frames = load(game, point)
        info = identity(frames)
        if not all(independent(x, info) for x in seen):
            raise ValueError("test session or frame reused")
        seen.append(info)
        tests.append(dict(verify(point, frames), session=info["session"], hashes=info["hashes"]))
    negatives = load(game, case.negative)
    other = identity(negatives)
    if not independent(frozen, other) or any(set(other["hashes"]) & set(i["hashes"]) for i in seen):
        raise ValueError("invalid negative")
    negative = []
    for f in negatives:
        scores = trial.branch.scores(f)
        negative.append(
            {
                "frame": f.frame_id,
                "hit": trial.branch.hit(scores),
                "scores": [round(x, 1) for x in scores],
            }
        )
    if before != trial.path.read_bytes():
        raise ValueError("rule changed during test")
    return dict(report, tests=tests, negative=negative, unchanged=True)
