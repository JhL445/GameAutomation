"""Run four local decisions without a window, account, network or input device."""

from dataclasses import asdict, replace
from datetime import datetime
import json
from pathlib import Path

from apps.combo_library import CATALOG, DEFAULT, Unavailable
from apps.field_daily import run
from apps.starrail import decide
from apps.zzz.agent import Policy
from scripts.simulate_field import fixture
from visual_processing.games.zzz import Reading
from visual_processing.weights import MODELS


def decisions():
    # Freeze the clock so a weekly example works on every day of the week.
    path = Path(__file__).resolve().parents[1] / "docs/examples/starrail-policy.json"
    request = json.loads(path.read_text(encoding="utf8"))
    monday = datetime.fromisoformat("2026-12-14T12:00:00+08:00")
    yield {"game": "starrail", **decide(request, now=monday, feedback_dir=None)}

    # An intent has no input authority. The frame and controller live elsewhere.
    rules = json.loads((MODELS / "zzz/daily.json").read_text(encoding="utf8"))["rules"]
    policy = Policy(rules)
    observation = Reading("DAILY_START", 1.0, {"engagement": 100})
    yield {"game": "zzz", "proposed": asdict(policy.decide(observation))}

    for game in ("genshin", "wuthering"):
        result = run(**fixture(game))
        yield {
            "game": game,
            "suggested": result["selection"]["stage"],
            "simulation": result["stop"],
            "simulated_cost": result["spent"],
        }


def lookup():
    # This is a separate combat example. A suggested route may have no routine.
    known = next(c.battle for c in CATALOG if c.id == "genshin.ice.iv.v1")
    yield {"lineup": "known", "routine": DEFAULT.select(known).id}
    try:
        DEFAULT.select(replace(known, slots=known.slots[::-1]))
    except Unavailable as exc:
        yield {"lineup": "reversed", "stop": exc.code}


if __name__ == "__main__":
    for row in (*decisions(), *lookup()):
        print(json.dumps(row, ensure_ascii=False))
