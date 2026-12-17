"""Read one dated, local Codex proposal. The caller still validates live evidence."""

import hashlib
import json

from apps.sweep import STATE


def proposal(game, day, path=STATE / "codex-demo.json"):
    try:
        file = json.loads(path.read_text(encoding="utf8"))
        if (
            not isinstance(file, dict)
            or file.get("schema") != "demo-plans/v1"
            or file.get("author") != "Codex"
            or file.get("day") != day
            or not isinstance(file.get("games"), dict)
        ):
            return None
        entry = file["games"].get(game)
        if not isinstance(entry, dict):
            return None
        if game == "starrail":
            from apps.starrail.planning import DEFAULT, valid

            raw = DEFAULT.read_bytes()
            if hashlib.sha256(raw).hexdigest() != entry.get("sha256"):
                return None
            plan = json.loads(raw)
            if (
                not valid(plan)
                or entry.get("account") != "starrail"
                or any(plan[k] != entry.get(k) for k in ("stage", "target", "revision"))
            ):
                return None
            return {
                "game_day": day,
                "account": "starrail",
                "strategy": plan,
                "reason": entry.get("reason"),
            }
        if entry.get("account") != "local" or type(entry.get("cost")) is not int:
            return None
        if game == "zzz":
            from apps.zzz.strategy import EXPERIENCE

            if (entry.get("version"), entry.get("stage"), entry["cost"]) != (
                "3.4.0",
                EXPERIENCE.stage,
                EXPERIENCE.cost,
            ):
                return None
            return {
                "stage": EXPERIENCE.stage,
                "reason": entry.get("reason"),
                "temporary_preset": entry.get("temporary_preset") is True,
            }
        from apps.field_policy import GAMES, RULES

        if game not in GAMES:
            return None
        policy = GAMES[game]
        snapshot = entry.get("snapshot")
        if (
            not isinstance(snapshot, dict)
            or snapshot.get("source") != policy.SOURCE
            or snapshot.get("name") != policy.TARGET
            or (game == "genshin" and snapshot.get("count") != 1)
            or entry.get("rules") != RULES
            or entry.get("target") != policy.TARGET
            or entry.get("version") != policy.VERSION
            or entry.get("stage") != policy.DEFAULT
            or entry["cost"] != 40
        ):
            return None
        return {"snapshot": snapshot, "plan": {**entry, "day": day, "game": game}}
    except (ValueError, OSError):
        return None
