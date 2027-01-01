"""Typed transitions shared by the channel validator and no-claim practice SM."""

SCOPE = "sp_practice_v1"
DAILY_SCOPE = "sp_daily_review_v1"
SETTLE = {"resume_unpaid": "UNPAID", "replan": "DEBIT_VERIFIED"}
FINISH = {"return_menu": "MENU", "finish_checked": "CHECKED", "recheck": "RECHECK"}
STAGES = {"wolf": "狼王的狩猎", "inspector": "督察的管制", "riot": "乱党的骚动"}
PLAN = {"inspector": "TRIALS", "riot": "TRIALS", "need_team": "TRIALS"}
PATCH = {"resume_seek": "SEEK", "learn_branch": "SEEK"}
HOLD = {"hold": "UNKNOWN"}


def authorized(mode, request):
    c = request.get("control") or {}
    daily = c.get("scope") == DAILY_SCOPE
    if (
        (not daily and c.get("scope") != SCOPE)
        or request.get("pending") is not False
        or mode not in ("live", "replay")
        or c.get("simulation_only") is not (mode == "replay")
    ):
        return False
    targets = c.get("targets")
    options = request.get("allowed", c.get("allowed"))
    if (
        not isinstance(targets, dict)
        or not isinstance(options, list)
        or not all(isinstance(item, str) for item in options)
        or len(options) != len(targets)
        or set(targets) != set(options)
        or targets.get("hold") != "UNKNOWN"
        or not set(targets) - {"hold"}
    ):
        return False
    if daily:
        phase = request.get("phase")
        if phase not in ("settle", "extras") or not isinstance(c.get("detail"), dict):
            return False
        pool = SETTLE if phase == "settle" else FINISH
    elif request.get("phase") == "plan":
        pool = PLAN
    elif request.get("phase") == "seek":
        pool = PATCH
    else:
        return False
    return all(k in pool and pool[k] == v for k, v in targets.items() if k != "hold")


def consult(advisor, trace, frame, phase, choices, detail, prior=None):
    from ext_intf.frame_buffer import FrameReader, FrameWindow

    window = FrameWindow(
        FrameReader._snapshot(frame),
        FrameReader._snapshot(prior) if prior is not None else None,
    )
    scope = DAILY_SCOPE if phase in ("settle", "extras") else SCOPE
    targets = {**choices, **HOLD}
    control = {
        "scope": scope,
        "allowed": list(targets),
        "targets": targets,
        "detail": detail,
        "episode": prior.frame_id if prior is not None else frame.frame_id,
        "simulation_only": advisor.mode == "replay",
    }
    answer = advisor.review(
        "silverpalace",
        phase,
        "unknown",
        1,
        1,
        frame,
        issues=[scope],
        control=control,
        frames=window,
    )
    record = advisor.records[-1] if advisor.records else {}
    trace.append(
        "advisor",
        phase=phase,
        frame_id=frame.frame_id,
        options=list(targets),
        answer=answer,
        provider=record.get("provider"),
        status=record.get("status"),
        transport=record.get("transport"),
        read=record.get("frame_read"),
        views=[
            item.get("view") for item in record.get("frame_reads", ()) if isinstance(item, dict)
        ],
        ms=record.get("cli_ms"),
    )
    fallback = (
        phase in ("seek", "settle", "extras")
        and advisor.mode == "live"
        and record.get("provider") == "Codex L1"
        and record.get("status") == "received"
        and (answer or {}).get("id") == record.get("id")
    )
    if (
        not answer
        or answer.get("unavailable")
        or answer.get("choice") not in targets
        or answer.get("scene") != targets[answer["choice"]]
        or (
            not fallback and (record.get("transport") != "channels" or not record.get("frame_read"))
        )
    ):
        return "hold"
    return answer["choice"]


def plan(advisor, trace, frame, facts, team, target_frame):
    options = {
        k: v for k, v in facts.get("alternatives", {}).items() if k in PLAN and v == STAGES.get(k)
    }
    if not options or not facts.get("target_label"):
        return "hold"
    detail = {
        "target": facts["target_label"],
        "candidates": options,
        "budget": 0,
        "intent": "根据目标给出养成建议。为测试另一个行装本选一个非狼王候选。缺掉落依据时可只选试跑，注明需补的证据。不会领物。",
    }
    choices = {k: PLAN[k] for k in options}
    if (
        team is not None
        and team.session_id == frame.session_id
        and team.captured_ns < frame.captured_ns
    ):
        choices["need_team"] = PLAN["need_team"]
        detail["need_team"] = "可请求同轮大世界队伍头像，没有面板数值。"
    if target_frame is not None:
        detail["history"] = "培养目标及材料缺口，配合 latest 行装列表看。"
    selection = consult(advisor, trace, frame, "plan", choices, detail, target_frame)
    if selection == "need_team":
        detail.pop("need_team", None)
        detail["history"] = "本轮进入历练前的队伍头像，使用 pair。按 latest 候选选练习本。"
        selection = consult(
            advisor, trace, frame, "plan", {k: "TRIALS" for k in options}, detail, team
        )
    return selection if selection in options else "hold"
