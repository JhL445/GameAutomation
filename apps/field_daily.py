"""Offline field daily reducer. Every transition needs an independent observation."""

from dataclasses import asdict

from .field_policy import GAMES, evaluate, select


def run(ctx, observations, *, external=None, history=()):
    game = ctx["game"]
    policy = GAMES[game]
    if ctx.get("version") != policy.VERSION or not ctx.get("account") or not ctx.get("day"):
        return {
            "mode": "simulation",
            "game": game,
            "stop": "context_changed",
            "spent": 0,
            "selection": None,
            "events": [],
        }
    rows = iter(observations)
    events = []
    seen = set()
    plan = None
    spent = stalls = 0
    state = None

    def end(reason):
        return {
            "mode": "simulation",
            "game": game,
            "stop": reason,
            "spent": spent,
            "selection": asdict(plan) if plan else None,
            "events": events,
            "last_daily": {
                k: state[k]
                for k in (
                    "activity",
                    "claimed_tiers",
                    "resin_progress",
                    "commission_rewards",
                    "bonus_claimed",
                    "complete",
                )
                if isinstance(state, dict) and k in state
            },
        }

    def step(s):
        if (
            not isinstance(s, dict)
            or s.get("game") != game
            or s.get("day") != ctx["day"]
            or s.get("account") != ctx["account"]
        ):
            return "context_changed"
        if s.get("pending") is not False:
            return "pending"
        if s.get("bag_full") is True:
            return "bag_full"
        if s.get("network_error") is True:
            return "network_error"
        return policy.next_step(s)

    state = next(rows, None)
    for _ in range(24):
        action = step(state)
        if action == "finish":
            return end("finish")
        if action not in (
            "challenge",
            "claim_tiers",
            "claim_bonus",
            "claim_commissions",
            "claim_activity",
        ):
            return end(action)
        if action == "challenge":
            if plan is None:
                plan = select(ctx, external=external, history=history)
                if not plan:
                    return end("no_valid_plan")
            if type(ctx.get("budget")) is not int or spent + plan.cost > ctx["budget"]:
                return end("budget")
            if type(state.get("balance")) is not int or state["balance"] < plan.cost:
                return end("inspect_balance")
            if game == "genshin" and 120 - state["resin_progress"] < plan.cost:
                return end("smaller_payment_needed")
            events.append({"action": action, "stage": plan.stage, "cost": plan.cost})
        else:
            events.append({"action": action})
        after = next(rows, None)
        if not after:
            return end("await_observation")
        next_action = step(after)
        if next_action in ("context_changed", "pending", "network_error", "bag_full"):
            return end(next_action)
        if after.get("ack") != action:
            return end("unverified_action")
        if action != "challenge":
            field = {
                "claim_activity": "activity",
                "claim_tiers": "claimed_tiers",
                "claim_bonus": "bonus_claimed",
                "claim_commissions": "commission_rewards",
            }[action]
            if field == "bonus_claimed":
                if after.get(field) is not True:
                    return end("unverified_claim")
            elif type(after.get(field)) is not int or after[field] <= state[field]:
                return end("unverified_claim")
        else:
            batch = after.get("batch")
            if (
                not isinstance(batch, str)
                or not batch
                or batch in seen
                or after.get("stage") != plan.stage
                or after.get("clear") is not True
                or after.get("settled") is not True
                or after.get("currency") != ("resin" if game == "genshin" else "waveplate")
                or type(after.get("balance")) is not int
                or state["balance"] - after["balance"] != plan.cost
            ):
                return end("unverified_settlement")
            seen.add(batch)
            spent += plan.cost
            if plan.kind == "echo":
                events.append({"action": "skip", "reason": "game_managed_echo", "batch": batch})
            elif plan.kind == "artifact":
                drops = after.get("drops")
                if not isinstance(drops, list) or not drops:
                    return end("inspect_drops")
                ids = [it.get("id") if isinstance(it, dict) else None for it in drops]
                if not all(isinstance(i, str) and i for i in ids) or len(ids) != len(set(ids)):
                    return end("ambiguous_drops")
                for item in drops:
                    mark, reason = evaluate(plan, item, batch=batch)
                    events.append(
                        {"action": mark, "reason": reason, "batch": batch, "item": item["id"]}
                    )
                    if mark in ("lock", "discard") and item.get("observed_mark") != mark:
                        return end("unverified_mark")
            else:
                if after.get("materials_verified") is not True:
                    return end("inspect_materials")
                events.append({"action": "skip", "reason": "material"})
            metric = "resin_progress" if game == "genshin" else "activity"
            progress = after.get(metric)
            if type(progress) is not int or progress < state[metric]:
                return end("inspect_progress")
            improved = progress > state[metric]
            if game == "wuthering" and type(after.get("waveplate_task_remaining")) is int:
                improved |= (
                    0 <= after["waveplate_task_remaining"] < state["waveplate_task_remaining"]
                )
            stalls = 0 if improved else stalls + 1
            if stalls >= 2 and next_action == "challenge":
                return end("no_progress")
        state = after
    return end("step_limit")
