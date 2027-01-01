"""Match a current free login event by name, then use only fresh local observations."""

from __future__ import annotations

import re

from ext_intf.control import Command
from .agent import Step
from . import incidents


def lookup(task, obs, advisor):
    """A lookup is guidance, never an input or a receipt. One per daily run."""
    s = task.snapshot
    report = s["rewards"]
    if (
        not advisor
        or "signin_lookup" in report
        or report.get("pending")
        or task.pending
        or s.get("pending_battle")
        or not s.get("core_verified")
    ):
        return False
    version = (s.get("version") or {}).get("installed_version")
    reply = (
        advisor.review(
            "starrail",
            "events",
            "unknown",
            1,
            1,
            obs.frame,
            issues=["check_signin_name"],
            control=dict(
                allowed=["observe", "hold"],
                observed="TRAVEL_LOG",
                level="L3",
                detail=dict(
                    game_day=s["game_day"],
                    version=version,
                    goal="联网核对本期国服免费签到活动名、日期、公告来源，和旅情事记比对",
                ),
            ),
        )
        or {}
    )
    reason = reply.get("reason", "")
    names = re.findall(r"「([^「」\n]{2,28})」", reason)
    source = re.search(r"(?<![\w.-])(?:[a-z0-9-]+\.)+[a-z]{2,12}\b", reason, re.I | re.ASCII)
    info = dict(
        reason=reason,
        choice=reply.get("choice"),
        request=reply.get("id"),
        unavailable=bool(reply.get("unavailable")),
        frame_id=obs.frame.frame_id,
        day=s["game_day"],
        version=version,
    )
    records = getattr(advisor, "records", None)
    if isinstance(records, list) and records and records[-1].get("id") == reply.get("id"):
        info["tools"] = records[-1].get("tool_names", [])
    if (
        reply.get("choice") == "observe"
        and reply.get("scene") == "TRAVEL_LOG"
        and len(names) == 1
        and source
        and not re.search("未核实|未查到|未找到|无法核实|付费|补签|充值", reason)
    ):
        info.update(name=names[0], source=source.group())
    report["signin_lookup"] = info
    s.setdefault("external_reviews", []).append(
        dict(reply, trigger="check_signin_name", phase="events", attempts=1)
    )
    return True


def _verified(task, obs, submitted):
    r = task.snapshot["rewards"]
    if submitted:
        r.setdefault("claims", []).append("claim_signin")
    r.update(
        signin="claimed",
        pending=None,
        signin_evidence="verified_detail",
        signin_receipt=incidents.reference(obs),
    )
    r["review"] = [
        v
        for v in r.get("review", ())
        if v not in ("needs_calibration_open_signin", "signin_not_observed", "pending_reward")
    ]
    if not r["review"]:
        r.pop("handoff", None)
    task.event("SIGNIN_VERIFIED", "活动签到已核实")
    return task._key(obs, "to_guide", "CLOSE_EVENTS")


def step(task, obs):
    r = task.snapshot["rewards"]
    f = obs.facts
    receipt = task.phase in ("signin_result", "signin_return")
    if receipt:
        if r.get("pending") != "claim_signin" or obs.status != "ok" or obs.issues:
            return task.stop("签到提交后未核实结果，禁止重发")
        if task.phase == "signin_result" and obs.scene == "REWARDS":
            r["signin_popup"] = incidents.reference(obs)
            return task._click(obs, "signin_return", "DISMISS_SIGNIN", "dismiss")
        if obs.scene != "TRAVEL_LOG" or f.get("activity") != r.get("signin_activity"):
            return task.stop("未返回原签到活动")
        if f.get("signin") == "claimable" or any(e["id"] == "signin_today" for e in obs.elements):
            return task.stop("签到按钮仍在，等待核账，不重复提交")
        day = r.get("signin_day")
        if day is not None:
            if f.get("signin") != "claimed" or f.get("signin_day") != day:
                return task.stop("签到卡片未在同一日变为已领取")
        elif not r.get("signin_popup") and f.get("signin") != "claimed":
            return task.stop("缺少签到奖励回执")
        return _verified(task, obs, True)
    if obs.scene in ("PHONE", "WORLD") and r.get("signin") in ("claimed", "absent"):
        task.phase = "to_guide"
        return task._step(obs)
    if (
        obs.scene != "TRAVEL_LOG"
        or obs.issues
        or r.get("pending")
        or task.pending
        or task.snapshot.get("pending_battle")
        or not task.snapshot.get("core_verified")
    ):
        return task.stop("旅情事记或签到回执不明确")
    lookup_info = r.get("signin_lookup", {})
    name = lookup_info.get("name") or "巡星之礼"
    from apps.learning import observe, rail_event

    if lookup_info.get("choice") == "hold" and not lookup_info.get("unavailable"):
        observe("events", obs.frame, obs.scene, rail_event(obs, lookup_info, "unverified"))
        r.update(signin="unverified", signin_evidence="lookup_uncertain")
        incidents.record(
            task,
            obs,
            "signin",
            "lookup_uncertain",
            reason=lookup_info.get("reason"),
            unresolved=True,
        )
        return task._key(obs, "to_guide", "CLOSE_EVENTS")
    if f.get("activity") != name and task.phase == "events":
        entries = [e for e in obs.elements if e["id"] == "travel_entry" and e["label"] == name]
        if not entries and f.get("gift_listed"):
            entries = [e for e in obs.elements if e["id"] == "gift_event" and e["label"] == name]
        if len(entries) == 1:
            observe("events", obs.frame, obs.scene, rail_event(obs, lookup_info))
            task.phase = "event_detail"
            return Step(
                "OPEN_GIFT_EVENT",
                Command.for_frame(obs.frame, "click_element", entries[0]["box_client"]),
            )
    if f.get("activity") == name and obs.status == "ok":
        r.update(signin_activity=name, signin_day=f.get("signin_day"))
        buttons = [e for e in obs.elements if e["id"] == "signin_today"]
        if f.get("signin") == "claimed" and not buttons:
            observe("events", obs.frame, obs.scene, rail_event(obs, lookup_info, "claimed"))
            return _verified(task, obs, False)
        if f.get("signin") == "claimable" and len(buttons) == 1:
            observe("events", obs.frame, obs.scene, rail_event(obs, lookup_info))
            r.update(
                pending="claim_signin", signin="claimable", signin_basis=incidents.reference(obs)
            )
            return task._click(obs, "signin_result", "CLAIM_SIGNIN", "signin_today")
    observe("events", obs.frame, obs.scene, rail_event(obs, lookup_info, "skipped"))
    detail = f.get("activity") == name
    reason = "未确认签到按钮或已领状态" if detail else "当前列表未匹配签到活动"
    r.update(signin="unverified", signin_evidence="gift_detail" if detail else "travel_log")
    incidents.record(task, obs, "signin", "no_verified_slot", reason=reason, unresolved=True)
    return task._key(obs, "to_guide", "CLOSE_EVENTS")
