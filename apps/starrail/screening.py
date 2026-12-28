"""Small data-only screening contract. Never let advice change the route or price."""

from copy import deepcopy

from .policy import _KNOWN_MAINS, _SUBSTATS

SLOTS = {"头部", "手部", "躯干", "脚部"}


def offer(strategy):
    """Only export accepted mains. Every other known main is excluded."""
    table = {}
    for family, slots in strategy["relic_rules"].items():
        table[family] = {
            slot: {
                main: [row["lock_min"], *row["effective"]]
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


def _valid_slot(slot, mains):
    if not isinstance(mains, dict) or not mains or not mains.keys() <= _KNOWN_MAINS[slot]:
        return False
    for main, value in mains.items():
        if not isinstance(value, list) or not 3 <= len(value) <= 1 + len(_SUBSTATS):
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


def valid_table(table, offered):
    return (
        isinstance(table, dict)
        and bool(table)
        and isinstance(offered, dict)
        and table.keys() == offered.keys()
        and all(
            rule in ("preset", "review")
            or (
                isinstance(rule, dict)
                and rule.keys() == SLOTS
                and all(_valid_slot(slot, mains) for slot, mains in rule.items())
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
    if not valid_table(table, rules):
        raise ValueError("invalid relic advice")
    sources = {}
    for family, choice in table.items():
        if choice == "preset":
            sources[family] = "confirmed_preset"
        elif choice == "review":
            sources[family] = "review"
            rules[family] = {}
        else:
            sources[family] = "custom"
            rules[family] = {
                slot: {
                    main: dict(lock_min=value[0], effective=value[1:], include_preview=True)
                    for main, value in mains.items()
                }
                for slot, mains in choice.items()
            }
    plan["screening"] = dict(source="external", sets=sources)
    return plan
