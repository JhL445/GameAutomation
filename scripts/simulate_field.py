"""Dry run only. No live capture, input or Monitor writes."""

import argparse
import json
from pathlib import Path

from apps.field_daily import run
from apps.field_policy import GAMES, RULES

SCENARIOS = (
    "local",
    "external",
    "history",
    "expired",
    "unknown",
    "material",
    "complete",
    "no_points",
    "pending",
    "bag_full",
    "no_progress",
    "bad_mark",
    "bad_settlement",
)


def fixture(game, scenario="local", target=None):
    """Synthetic progress is supplied separately from expected decisions."""
    p = GAMES[game]
    wu = game == "wuthering"
    if target is None:
        target = {"name": p.TARGET, "source": p.SOURCE}
        if wu:
            target.update(fillable=True, echo={"domain": p.FARM, "set": p.TARGET_SET})
        else:
            target.update(count=1, materials=[[30, 15], [12, 6], [8, 3]])
    base = {"game": game, "account": "example", "day": "2026-12-15"}
    ctx = dict(
        **base,
        version=p.VERSION,
        budget=120,
        target=target,
        available={k: v[1] for k, v in p.STAGES.items()},
    )
    if scenario == "unknown":
        ctx["target"] = {}
    stage = p.DEFAULT if scenario in ("history", "unknown", "material") else p.FARM
    kind, cost = p.STAGES[stage]
    context = dict(**base, version=p.VERSION, rules=RULES, target=p.TARGET, stage=stage, cost=cost)
    data = {"ctx": ctx, "observations": []}
    if scenario in ("external", "material"):
        data["external"] = context
    if scenario in ("history", "expired"):
        data["history"] = [
            dict(
                context,
                stage=p.DEFAULT,
                cost=40,
                day="2026-11-01" if scenario == "expired" else "2026-12-12",
                mode="production",
                pending=False,
                settled=True,
            )
        ]
    if wu:
        status = {"activity": 20, "waveplate_task_remaining": 120, "claimed_tiers": 1}
    else:
        status = {
            "commission_rewards": 0,
            "bonus_claimed": False,
            "resin_progress": 0,
            "long_term_points": 0 if scenario == "no_points" else 4,
        }
    state = dict(**base, **status, balance=160, claimable=False, pending=False, complete=False)
    obs = data["observations"]
    if scenario == "complete":
        obs.append(
            dict(
                state,
                complete=True,
                **(
                    {"claimed_tiers": 5, "activity": 120}
                    if wu
                    else {"commission_rewards": 4, "bonus_claimed": True}
                ),
            )
        )
        return data
    obs.append(state.copy())
    for n in range(1, 120 // cost + 1):
        batch = f"sim-{n}"
        spent = n * cost
        state["balance"] -= cost
        if wu:
            if scenario != "no_progress":
                state.update(waveplate_task_remaining=120 - spent, task_ready=spent == 120)
        else:
            if scenario != "no_progress":
                state.update(resin_progress=spent, claimable=spent == 120)

        def drop(id, series, mark, *, batch=batch, **attrs):
            return dict(
                id=id,
                game=game,
                batch=batch,
                verified=True,
                new=True,
                mark="none",
                equipped=False,
                stars=5,
                level=0,
                set=series,
                observed_mark=mark,
                **attrs,
            )

        drops = []
        if kind == "artifact":
            primary, other = p.SETS[stage]
            drops = [
                drop(
                    "a",
                    primary,
                    "lock",
                    slot="生之花",
                    main="hp",
                    subs=["cr", "cd", "em", "atk%"],
                    preview=None,
                ),
                drop("b", primary, "discard", slot="时之沙", main="def%"),
                drop(
                    "c",
                    other,
                    "lock",
                    slot="死之羽",
                    main="atk",
                    subs=["cr", "er", "em", "atk%"]
                    if stage == p.FARM
                    else ["cr", "cd", "er", "em"],
                    preview=None,
                ),
                drop("d", "unknown", None),
            ]
        if scenario == "bad_mark":
            drops[0]["observed_mark"] = None
        obs.append(
            dict(
                state,
                batch=batch,
                ack="challenge",
                stage=stage,
                clear=True,
                settled=scenario != "bad_settlement",
                currency="waveplate" if wu else "resin",
                **(
                    {"drops": drops}
                    if kind == "artifact"
                    else {"materials_verified": True}
                    if kind == "material"
                    else {}
                ),
            )
        )
    if scenario in ("pending", "bag_full"):
        obs[1][scenario] = True
    if wu:
        state.update(activity=100, task_ready=False, claimable=True)
        obs.append(dict(state, ack="claim_activity"))
        obs.append(dict(state, ack="claim_tiers", claimed_tiers=5, complete=True, claimable=False))
    else:
        state.update(commission_rewards=4, claimable=False)
        obs.append(dict(state, ack="claim_commissions"))
        obs.append(dict(state, ack="claim_bonus", bonus_claimed=True, complete=True))
    return data


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("game", choices=GAMES)
    cli.add_argument("--scenario", choices=SCENARIOS, default="local")
    cli.add_argument("--input", type=Path)
    cli.add_argument("--example", action="store_true")
    args = cli.parse_args()
    if args.input and args.scenario != "local":
        cli.error("input already contains observations")
    if (
        args.game == "genshin"
        and args.scenario in ("material", "bad_settlement")
        or args.game == "wuthering"
        and args.scenario in ("no_points", "bad_mark")
    ):
        cli.error("scenario unavailable for this game")
    data = (
        json.loads(args.input.read_text(encoding="utf-8-sig"))
        if args.input
        else fixture(args.game, args.scenario)
    )
    if data["ctx"]["game"] != args.game:
        cli.error("wrong game")
    result = data if args.example else run(**data)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
