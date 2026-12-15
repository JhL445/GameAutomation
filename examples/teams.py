"""Inspect example teams and compare local strategy decisions without desktop access."""

import argparse
import json
from pathlib import Path

from apps.combo_library import CATALOG, DEFAULT
from apps.field_policy import GAMES, recommendation
from apps.starrail.policy import relic_step
from apps.zzz.build import SUNBRINGER, choose
from apps.zzz.strategy import EXPERIENCE
from scripts.simulate_field import fixture


def rail_case():
    """Only the sample policy is read. Local user strategies stay out of the example."""
    path = Path(__file__).resolve().parents[1] / "docs/examples/starrail-policy.json"
    plan = json.loads(path.read_text(encoding="utf8"))["strategy"]
    slots = ("绯英", "爻光", "星神★阿哈", "真珠")
    # Two synthetic head pieces differ only in the fourth line.
    results = {}
    for fourth in ("速度2", "效果抵抗4.3%"):
        relic = {
            "mark": "none",
            "set": "戏梦点星的伶人",
            "level": 0,
            "stars": 5,
            "slot": "头部",
            "main": "生命值112",
            "active_lines": 4,
            "substats": ["暴击率2.5%", "暴击伤害6.4%", "防御力19", fourth],
        }
        view = dict(
            origin="侵蚀隧洞", new_drop=True, set_verified=True, target=plan["target"], relic=relic
        )
        results[fourth] = relic_step(plan, view)["decision"]
    return dict(
        game="starrail",
        target=plan["target"],
        slots=slots,
        support_slot=3,
        stage=plan["stage"],
        difficulty=plan["difficulty"],
        synthetic_drops=results,
    )


def routines(game):
    """Read approved entries and verify that the public resolver selects each one."""
    for entry in CATALOG:
        battle = entry.battle
        if battle.game == game and entry.approved:
            combo = DEFAULT.select(battle)
            yield dict(
                id=combo.id,
                slots=battle.slots,
                opener=battle.opener,
                stage=battle.stage,
                difficulty=battle.difficulty,
                mode=battle.mode,
            )


def case(game):
    if game == "starrail":
        return rail_case()
    entries = list(routines(game))
    if game == "zzz":
        patrol = choose(
            SUNBRINGER.target,
            SUNBRINGER.stage,
            SUNBRINGER.cost,
            SUNBRINGER.leader,
            completed=True,
            refine=True,
        )
        return dict(
            game=game,
            target=patrol.target,
            refine=patrol.stage,
            materials=EXPERIENCE.stage,
            routines=entries,
        )
    # A suggestion and an executable battle are independent. Do not invent
    # difficulty or team evidence to dispatch a suggested but untested stage.
    target = fixture(game)["ctx"]["target"]
    plan = recommendation(game, target)
    return dict(
        game=game,
        target=target["name"],
        suggested=plan["stage"],
        has_stage_entry=any(r["stage"] == plan["stage"] for r in entries),
        routines=entries,
    )


def main():
    games = ("starrail", "zzz", *GAMES)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("game", nargs="?", choices=games)
    selected = parser.parse_args().game
    for game in (selected,) if selected else games:
        print(json.dumps(case(game), ensure_ascii=False))


if __name__ == "__main__":
    main()
