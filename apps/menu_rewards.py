"""Optional event check and ZZZ City Fund. No login, shop or spending actions.

Both hosts own their frame session. After an excursion they must throw away
the old daily decision and re-read the scene. Only reviewed transitions can
become commands. The native Star Rail honor reader remains separate.
"""

from __future__ import annotations

import time

from dataset_paths import DATASET
from ext_intf import LaunchError
from ext_intf.control import Command
from ext_intf.feedback import validate_after
from ext_intf.frame_capture import _geometry, _identity
from ext_intf.reference import is_scaled
from visual_processing.demonstration import Trace
from visual_processing.games.field_steps import Steps

ROOT = DATASET


def rewards(status):
    return status.setdefault(
        "rewards",
        {
            "signin": "unchecked",
            "battle_pass": "unchecked",
            "pass_rewards": "unchecked",
            "claims": [],
            "review": [],
            "pending": None,
        },
    )


def review(report, reason):
    if reason not in report["review"]:
        report["review"].append(reason)
    report["handoff"] = "codex"


def fund_action(facts, report):
    """Claim task XP first, then check the separately observed level tab."""
    for key in ("battle_pass", "pass_rewards"):
        if report[key] in ("claimed", "unavailable", "incomplete"):
            continue
        value = facts.get(key)
        if value == "claimable":
            return "claim_" + key
        if value == "incomplete":
            if key == "battle_pass" and facts.get("free_task_ready") is True:
                return "complete_pass_task"
            review(report, key + "_incomplete")
        elif value not in ("claimed", "unavailable"):
            if key == "pass_rewards" and report["battle_pass"] != "unchecked":
                return "open_pass_rewards"
            raise LaunchError("FUND_UNKNOWN", "城募任务页或领取状态不明确")
        report[key] = value
    return None


class MenuRewards:
    def __init__(self, game, version, status, read, ctrl, save, guard, *, root=ROOT, record=False):
        self.game, self.version = game, version
        self.report = rewards(status)
        self.steps = Steps(root / game, game, version)
        self.read, self.ctrl, self.save, self.guard = read, ctrl, save, guard
        self.record = root / game / "rewards" / status["run_id"] if record else None
        self.seen = set()
        self.previous = None
        self.hud = None
        if game == "zzz":
            from visual_processing.games.zzz_rewards import RewardHUD

            try:
                self.hud = RewardHUD(root / game, version)
            except (FileNotFoundError, ValueError):
                # An optional HUD hint never authorizes an input.
                self.hud = None

    def _check(self, anchor, frame):
        self.guard()
        w = frame.window
        if (
            frame.origin != "WGC"
            or not frame.input_ready
            or not w.is_foreground
            or w.game != self.game
            or (
                w.client_size != (1920, 1080)
                and not (
                    self.game in ("starrail", "zzz") and is_scaled(anchor) and is_scaled(frame)
                )
            )
            or w.window_mode != "fullscreen_like"
            or frame.session_id != anchor.session_id
            or _identity(w) != _identity(anchor.window)
            or _geometry(w) != _geometry(anchor.window)
            or w.display_key != anchor.window.display_key
        ):
            raise LaunchError("REWARD_WINDOW", "奖励核对时窗口、布局或焦点发生变化")

    def _wait(self, anchor, label, receipt=None, before=None):
        deadline = time.monotonic() + 12
        previous = None
        while time.monotonic() < deadline:
            self.guard()
            f = self.read()
            self._check(anchor, f)
            if f.frame_id <= anchor.frame_id or f.captured_ns <= anchor.captured_ns:
                raise LaunchError("STALE_EVIDENCE", "没有获得奖励核对后的新帧")
            if receipt:
                validate_after(receipt, before, f)
                if f.captured_ns - receipt.completed_ns < 700_000_000:
                    continue
            if self.steps.identify(f.pixels) != label:
                previous = None
                continue
            if (
                previous
                and previous.frame_id + 1 == f.frame_id
                and 0 < f.captured_ns - previous.captured_ns < 1_200_000_000
            ):
                return previous, f
            previous = f
        raise LaunchError("REWARD_UNVERIFIED", "没有连续两帧确认目标奖励页面")

    def _sample(self, name, *frames):
        if self.record:
            trace = Trace(self.record / name, self.game, source="local", version=self.version)
            for frame in frames:
                trace.record(frame)
            trace.append("needs_calibration", label=name)

    def _route(self, anchor, label, action):
        route = self.steps.routes.get((action, label))
        if not route:
            review(self.report, "needs_calibration_" + action)
            self.save()
            raise LaunchError("REWARD_CALIBRATION", "奖励转场尚未校准 " + action)
        if action in self.seen:
            raise LaunchError("REWARD_REPEAT", "同一轮禁止重复提交 " + action)
        self.seen.add(action)
        keys, moves = route
        pair = self._wait(anchor, label)
        # Only a submission (not navigation) needs a durable inter-run lock.
        if action.startswith("claim_") or action == "complete_pass_task":
            self.report["pending"] = action
        self.save()
        for i, (goal, move) in enumerate(zip(keys[1:], moves)):
            first, f = pair
            cmd = (
                Command.for_frame(f, "escape")
                if move == "escape"
                else Command.for_frame(f, "click_element", move)
            )
            trace = None
            if self.record:
                trace = Trace(
                    self.record / action / str(i),
                    self.game,
                    source="local",
                    version=self.version,
                )
                trace.record(first)
                trace.record(f)
            self._check(anchor, f)
            receipt = trace.send(self.ctrl, cmd, action) if trace else self.ctrl.perform(f, cmd)
            pair = self._wait(anchor, goal, receipt, f)
            if trace:
                for new in pair:
                    trace.record(new)
                trace.append("verified_page", label=goal)
        dest = keys[-1]
        facts = self.steps.pages[dest][1]
        if action.startswith("claim_"):
            if facts.get(action[6:]) != "claimed":
                raise LaunchError("REWARD_UNVERIFIED", "奖励结果未核实")
            self.report["claims"].append(action)
        if action == "complete_pass_task" and facts.get("battle_pass") != "claimable":
            raise LaunchError("REWARD_UNVERIFIED", "未确认任务完成")
        self.report["pending"] = None
        self.save()
        return dest

    def signin(self, frame, scene):
        """Return True when the host must discard its current frame."""
        r = self.report
        detour = (
            self.game == "starrail"
            and r.get("signin_evidence") == "phone_entry"
            and r["signin"] == "unverified"
            and scene == "TRAVEL_LOG"
            and not r.get("pending")
        )
        if (
            (not detour and r["signin"] != "unchecked")
            or not frame.window.is_foreground
            or (not detour and scene not in ("WORLD", "UNKNOWN"))
        ):
            self.previous = None
            return False
        label = self.steps.identify(frame.pixels)
        page = self.steps.pages[label][0] if label else None
        if detour and page == "signin":
            state = self.steps.pages[label][1].get("signin")
            dest = label
            if state == "claimable":
                path = self.steps.routes.get(("claim_signin", label))
                if not path:
                    return False
                dest = path[0][-1]
            if (
                state not in ("claimable", "claimed", "absent")
                or ("return_world", dest) not in self.steps.routes
            ):
                return False
        if scene != "WORLD" and page != "signin":
            self.previous = None
            return False
        self._check(frame, frame)
        prev, self.previous = self.previous, (frame, scene, label)
        if (
            not prev
            or prev[1:] != (scene, label)
            or prev[0].frame_id + 1 != frame.frame_id
            or prev[0].session_id != frame.session_id
            or not 0 < frame.captured_ns - prev[0].captured_ns < 4_000_000_000
        ):
            # With no calibrated detour the host can still count this as its
            # first WORLD observation. It independently needs a second one.
            return page == "signin" or ("open_signin", label) in self.steps.routes
        self._check(prev[0], frame)
        self.previous = None
        if self.hud and scene == "WORLD" and page != "signin":
            r["hud"] = self.hud.pair(prev[0].pixels, frame.pixels)
        if page != "signin":
            if page != "world" or ("open_signin", label) not in self.steps.routes:
                self._sample("world", prev[0], frame)
                if self.game == "zzz":
                    from apps.learning import event_outcome

                    event_outcome("signin", frame, scene, status="unverified")
                r["signin"] = "unverified"
                review(r, "needs_calibration_open_signin")
                self.save()
                return False
            label = self._route(frame, label, "open_signin")
        status = self.steps.pages[label][1].get("signin")
        if status == "claimable":
            label = self._route(frame, label, "claim_signin")
            status = self.steps.pages[label][1].get("signin")
        if status not in ("claimed", "absent"):
            raise LaunchError("SIGNIN_UNKNOWN", "活动签到状态不明")
        r["signin"] = status
        if detour:
            r["signin_evidence"] = "verified_activity"
            r["review"] = [v for v in r["review"] if v != "needs_calibration_open_signin"]
            if not r["review"]:
                r.pop("handoff", None)
        self._route(frame, label, "return_world")
        self.save()
        return True

    def city_fund(self, frame):
        """Called only after ZZZ verified 400 engagement and all four daily rewards."""
        if self.game != "zzz":
            raise ValueError("wrong pass")
        self._check(frame, frame)
        label = self.steps.identify(frame.pixels)
        if ("open_pass", label) not in self.steps.routes:
            self._sample("daily", frame)
            review(self.report, "needs_calibration_open_pass")
            self.save()
            return
        label = self._route(frame, label, "open_pass")
        for _ in range(5):
            action = fund_action(self.steps.pages[label][1], self.report)
            if not action:
                self.save()
                return
            label = self._route(frame, label, action)
        raise LaunchError("REWARD_LIMIT", "城募页超过操作预算")
