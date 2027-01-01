"""ZZZ training-tab adapter for the shared profile monitor."""

import json
import re
from datetime import datetime, timedelta, timezone

from apps.growth import ProfileMonitor, atomic, read
from ext_intf import LaunchError

__all__ = ["Monitor", "atomic", "check_entries", "game_day", "read"]


def game_day():
    return (datetime.now(timezone(timedelta(hours=8))) - timedelta(hours=4)).date()


def archive_prior_free_levels(root, row):
    """Retain an unresolved free level claim. Never replay the old input."""
    try:
        rid = row["run_id"]
        prior = datetime.strptime(row["campaign"]["day"], "%Y-%m-%d").date()
        claim = row["rewards"]["pending"]
        cmd, receipt = claim["command"], claim["receipt"]
        if not (
            row["game"] == "zzz"
            and row["mode"] == "production"
            and row["state"] == "review"
            and row["free_fund"] is True
            and row["daily_verified"] is True
            and row["farm_pending"] is False
            and not row.get("pending")
            and not row.get("restore_random")
            and prior < game_day()
            and re.fullmatch("[0-9a-f]{32}", rid)
            and claim["intent"] == "claim_levels"
            and claim["scene"] == "FUND_LEVELS_READY"
            and row["fund_steps"][-1] == claim
            and cmd["operation"] == "click_element"
            and receipt["action"] == "reviewed_click"
            and receipt["state"] == "SENT"
            and receipt["frame_id"] == cmd["frame_id"] == claim["frame"]
            and receipt["session_id"] == cmd["session_id"]
            and receipt["completed_ns"] > cmd["captured_ns"]
        ):
            return False
        path = root / "unverified" / f"{rid}.json"
        if not path.exists():
            atomic(path, row)
        return read(path) == row
    except (KeyError, IndexError, TypeError, ValueError, OSError):
        return False


def final_meter_review(row):
    """Escalated read-only final patrol receipt. No open slot for another run."""
    c = row.get("campaign") or {}
    observed = c.get("observed") or {}
    last = (row.get("failure") or {}).get("last_observation") or {}
    reviews = row.get("external_reviews") or []
    action = row.get("pending") or {}
    return bool(
        row.get("disposition") == "escalate"
        and row.get("state") == "review"
        and row.get("active") == "disc"
        and row.get("retained")
        and row.get("farm_pending")
        and row.get("daily_verified")
        and action.get("intent") == "opening_attack"
        and (action.get("receipt") or {}).get("state") == "SENT"
        and last.get("scene") == "DISC_RESULT"
        and last.get("reason") == "inspect_verified_drops_only"
        and reviews
        and reviews[-1].get("choice") == "escalate"
        and reviews[-1].get("scene") == "DISC_RESULT"
        and c.get("cost") == 60
        and type(observed.get("power")) is int
        and 60 <= observed["power"] < 120
        and type(observed.get("rounds")) is int
        and observed["rounds"] + 1 == c.get("planned")
    )


def capacity_review(row):
    """Only a rejected repeat, with an independent on-screen proof still required."""
    review = (row.get("external_reviews") or [{}])[-1]
    pending = row.get("pending") or {}
    c = row.get("campaign") or {}
    observed = c.get("observed") or {}
    return bool(
        row.get("disposition") == "escalate"
        and row.get("state") == "review"
        and row.get("active") == "disc"
        and row.get("retained")
        and row.get("farm_pending")
        and row.get("daily_verified")
        and pending.get("intent") == "DISC_AGAIN"
        and (pending.get("receipt") or {}).get("state") == "SENT"
        and review.get("choice") == "escalate"
        and review.get("pending") is True
        and "驱动盘" in review.get("reason", "")
        and "上限" in review.get("reason", "")
        and c.get("cost") == 60
        and observed.get("rounds")
        and not row.get("capacity_ack")
    )


def check_entries(root, *, ledger=None, retained=None, closed_navigation=None):
    """Under the daily lock, check every writer before any skip or ledger replacement.

    Return the sweep ledger for its remaining budget. A profile summary is for
    display only and can lag behind an in-flight command in any of these files.
    """

    def checked(path):
        try:
            row = json.loads(path.read_text(encoding="utf8"))
            if not isinstance(row, dict) or not isinstance(row.get("rewards", {}), dict):
                raise TypeError("invalid ledger")
        except FileNotFoundError:
            row = {}
        except (TypeError, ValueError, OSError) as exc:
            raise LaunchError("PENDING", f"{path.name} 无法核实，请检查上次执行记录") from exc
        if row.get("restore_random"):
            raise LaunchError("PENDING", "上次随机预设未确认恢复，请先复核绝区零记录")
        if (
            row.get("state") in ("running", "ACTIVE")
            or (
                row.get("farm_pending")
                and not (
                    path == ledger
                    and retained == row
                    and row.get("retained")
                    and row.get("active") == "disc"
                    and row.get("pending")
                    and (
                        row.get("disposition") == "hold"
                        or final_meter_review(row)
                        or capacity_review(row)
                    )
                )
            )
            or (
                row.get("pending")
                and not (path == ledger and retained == row and row.get("retained"))
                and not (
                    path == ledger
                    and closed_navigation == row
                    and row.get("closed") is True
                    and row.get("disposition") == "abort"
                    and (row.get("pending") or {}).get("intent") in ("go_lottery", "enter")
                )
            )
            or (
                row.get("rewards", {}).get("pending")
                and not (path == root / "live-v2.json" and archive_prior_free_levels(root, row))
            )
        ):
            raise LaunchError("PENDING", f"{path.name} 上次动作未复核，禁止重发")
        return row

    checked(ledger or root / "live-v2.json")
    checked(root / "latest.json")
    return checked(root / "sweep.json")


class Monitor(ProfileMonitor):
    def __init__(self, root, account, version):
        super().__init__(root, "zzz", account, version)
        self.history = root / "farming"

    def view(self):
        state = read(self.path)
        if state.get("schema") == "zzz-monitor/v1" and state.get("version") == self.version:
            # A scoped visit never replaces the daily interlock. Merge for display
            # only when both the profile run and the original trace are identical.
            followup = read(self.root / "mail.json")
            if (
                followup.get("mode") == "mail_only"
                and followup.get("state") == "verified"
                and followup.get("closed")
                and followup.get("extras", {}).get("mail") in ("empty", "claimed")
            ):
                source = read(self.root / "live-v2.json")
                for day in [state.get("current") or {}, *state.get("days", [])]:
                    extra = day.get("extras") or {}
                    if (
                        day.get("id")
                        and day["id"] == source.get("campaign", {}).get("id")
                        and day.get("day") == followup.get("day")
                        and extra.get("trace")
                        and extra["trace"] == source.get("extras", {}).get("trace")
                        and followup["extras"].get("trace")
                        and followup.get("source") == source.get("run_id")
                    ):
                        extra.update(
                            mail=followup["extras"]["mail"], mail_trace=followup["extras"]["trace"]
                        )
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
        # A same-day farming run must not erase verified free rewards. This
        # merge is display-only. The executor still needs a fresh DONE pair.
        prior = next((r for r in state["days"] if r.get("day") == run.get("day")), None)
        if prior and prior.get("daily") and prior.get("activity") == 400:
            run = run.copy()
            run["daily_checkpoint"] = prior.get("daily_checkpoint") or prior.get("id")
            saved = prior.get("rewards") or {}
            latest = dict(run.get("rewards") or {})
            for key in ("battle_pass", "pass_rewards", "signin"):
                if saved.get(key) == "claimed" and latest.get(key) in (
                    None,
                    "unchecked",
                    "unverified",
                ):
                    latest[key] = "claimed"
            if latest:
                run["rewards"] = latest
            if prior.get("fund") and not run.get("fund"):
                run["fund"] = prior["fund"]
            if "reward_review" not in run and "reward_review" in prior:
                run["reward_review"] = prior["reward_review"]
            if latest.get("battle_pass") == latest.get("pass_rewards") == "claimed":
                run["reward_review"] = [
                    k for k in run.get("reward_review", []) if k != "needs_calibration_open_pass"
                ]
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
