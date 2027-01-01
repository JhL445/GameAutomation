"""Small data-only screening contract. Never let advice change the route or price."""

from copy import deepcopy

from .policy import _KNOWN_MAINS, _SUBSTATS

SLOTS = {"头部", "手部", "躯干", "脚部"}


def offer(strategy):
    """Offer primary preferences per slot. An off-main can still be worth keeping."""
    table = {}
    for family, slots in strategy["relic_rules"].items():
        table[family] = {
            slot: {
                main: (
                    {"core": list(row["core"]), "good": list(row["effective"])}
                    if row.get("core")
                    else [row["lock_min"], *row["effective"]]
                )
                for main, row in mains.items()
                if isinstance(row, dict)
            }
            for slot, mains in slots.items()
        }
    return {
        "relics": table,
        "subs": sorted(_SUBSTATS),
        "main": {slot: sorted(_KNOWN_MAINS[slot]) for slot in sorted(SLOTS)},
    }


def _valid_slot(slot, mains, *, legacy=False):
    if not isinstance(mains, dict) or not mains or not mains.keys() <= _KNOWN_MAINS[slot]:
        return False
    for main, value in mains.items():
        if isinstance(value, dict):
            from apps.gear_advice import _names

            if (
                set(value) != {"good", "core"}
                or not _names(value["good"], _SUBSTATS - {main}, 2)
                or not _names(value["core"], value["good"], 1, 3)
            ):
                return False
            continue
        if not legacy or not isinstance(value, list) or not 3 <= len(value) <= 1 + len(_SUBSTATS):
            return False
        lock, *stats = value
        if (
            type(lock) is not int
            or not 2 <= lock <= min(4, len(stats))
            or not all(isinstance(k, str) and k in _SUBSTATS and k != main for k in stats)
            or len(set(stats)) != len(stats)
        ):
            return False
    return True


def valid_table(table, offered, *, legacy=False):
    return (
        isinstance(table, dict)
        and bool(table)
        and isinstance(offered, dict)
        and table.keys() == offered.keys()
        and all(
            rule in ("preset", "review", "lookup")
            or (
                isinstance(rule, dict)
                and rule.keys() == SLOTS
                and all(_valid_slot(slot, mains, legacy=legacy) for slot, mains in rule.items())
            )
            for rule in table.values()
        )
    )


def freeze(strategy, advice):
    """Retain the distinction between an external route and external grading."""
    plan = deepcopy(strategy)
    rules = plan["relic_rules"]
    table = (advice or {}).get("relics")
    if table is None:
        # Legacy route-only replies retain the exact local strategy and revision.
        return plan
    if not valid_table(table, rules, legacy=True):
        raise ValueError("invalid relic advice")
    sources = {}
    for family, choice in table.items():
        if choice == "preset":
            sources[family] = "confirmed_preset"
        elif choice in ("review", "lookup"):
            sources[family] = choice
            rules[family] = {}
        else:
            sources[family] = "custom"
            rules[family] = {
                slot: {
                    main: (
                        dict(
                            lock_min=2,
                            effective=list(value["good"]),
                            core=list(value["core"]),
                            include_preview=False,
                        )
                        if isinstance(value, dict)
                        else dict(lock_min=value[0], effective=value[1:], include_preview=False)
                    )
                    for main, value in mains.items()
                }
                for slot, mains in choice.items()
            }
    plan["screening"] = dict(source="external", sets=sources)
    return plan
