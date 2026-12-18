"""ZZZ training-tab adapter for the shared profile monitor."""

from datetime import datetime, timedelta, timezone

from apps.growth import ProfileMonitor, atomic, read

__all__ = ["Monitor", "atomic", "game_day", "read"]


def game_day():
    return (datetime.now(timezone(timedelta(hours=8))) - timedelta(hours=4)).date()


class Monitor(ProfileMonitor):
    def __init__(self, root, account, version):
        super().__init__(root, "zzz", account, version)
        self.history = root / "farming"

    def view(self):
        state = read(self.path)
        if state.get("schema") == "zzz-monitor/v1" and state.get("version") == self.version:
            return state
        # Pre-profile development records belong exclusively to the local default profile.
        old = (
            read(self.root / "build.json")
            if self.account == "default" and not self.path.exists()
            else {}
        )
        snapshot = {}
        if (
            old.get("schema") == "zzz-build/v1"
            and old.get("version") == self.version
            and old.get("source") == "codex-reviewed"
            and isinstance(old.get("goal"), dict)
        ):
            goal = old["goal"]
            if isinstance(goal.get("name"), str) and goal["name"]:
                fields = (
                    "level",
                    "mindscape",
                    "engine_level",
                    "hp",
                    "def",
                    "cr",
                    "cd",
                    "effective",
                    "score",
                    "gear_level",
                    "gear",
                )
                snapshot = {
                    "target": goal["name"],
                    "training": goal.get("training"),
                    "attributes": {k: goal[k] for k in fields if k in goal},
                    "attributes_at": old.get("date"),
                    "checked_at": old.get("date"),
                    "source": "reviewed",
                }
        return {
            "schema": "zzz-monitor/v1",
            "version": self.version,
            "snapshot": snapshot,
            "days": [],
        }

    def update(self, run, *, training=None, finalize=False):
        state = self.view()
        if training is not None:
            if not (
                isinstance(training.get("target"), str)
                and training["target"].strip()
                and type(training.get("completed")) is bool
                and training.get("stage")
            ):
                raise ValueError("unverified training page")
            # Never carry panel/gear fields across a target change.
            old = state["snapshot"]
            current = old.copy() if old.get("target") == training["target"] else {}
            current.update(
                target=training["target"],
                stage=training["stage"],
                training="complete" if training["completed"] else "active",
                source="F2",
                checked_at=datetime.now().astimezone().isoformat(timespec="seconds"),
            )
            state["snapshot"] = current
        super().update(
            run,
            snapshot=state["snapshot"] if training is not None else None,
            finalize=finalize,
        )
