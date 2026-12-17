"""Wait for game state changes without resending the previous command."""


def animation_pending(obs, last_intent, old):
    if obs.scene == "DAILY_TRAINING":
        if "uncertain_milestone" in obs.issues:
            return True
        # A task can slide while the total and milestone icons are still stale.
        return bool(
            last_intent == "CLAIM_TASK"
            and old
            and old[0] == obs.scene
            and obs.facts.get("activity") == old[1].get("activity")
        )
    return bool(
        obs.scene == "STAGE"
        and last_intent != "EXIT_STAGE"
        and {
            "runs_unreadable",
            "unknown_refill_source",
            "cost_unreadable",
        }.intersection(obs.issues)
    )
