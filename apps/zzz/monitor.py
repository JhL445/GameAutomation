"""Local, account-scoped ZZZ snapshots. No raw frame, UID or session handle is exported."""

import json
import re
from datetime import datetime, timedelta, timezone
from uuid import uuid4


def game_day():
    return (datetime.now(timezone(timedelta(hours=8))) - timedelta(hours=4)).date()


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{uuid4().hex}.tmp")
    try:
        tmp.write_text(
            json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf8"
        )
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def read(path):
    try:
        obj = json.loads(path.read_text(encoding="utf8"))
        return obj if isinstance(obj, dict) else {}
    except (OSError, ValueError):
        return {}


class Monitor:
    """One local profile per installation/account alias, with a rolling game-day log."""

    def __init__(self, root, account, version):
        if not isinstance(account, str) or not re.fullmatch("[a-z0-9_-]{1,32}", account):
            raise ValueError("expected a lowercase local profile alias")
        self.root, self.account, self.version = root, account, version
        self.folder = root / "monitor" / ("profile-" + account)
        self.path = self.folder / "summary.json"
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
        state["current"] = run
        if finalize:
            today = datetime.fromisoformat(run["day"]).date()
            days = [
                d
                for d in state["days"]
                if 0 < (today - datetime.fromisoformat(d["day"]).date()).days <= 7
            ]
            state["days"] = [run, *days]
        atomic(self.path, state)
