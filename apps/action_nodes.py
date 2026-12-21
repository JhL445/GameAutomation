"""Construction and evidence checks shared by the two field-game profiles."""

from apps.node_control import MENU, PERIODIC, RETRY, STOP, VERIFY, task, view
from apps.vision_triage import Decision, realtime_retry, upgrade


def recovery_tasks(restart=False):
    return {
        "D1": task(
            "仅重读当前步骤",
            MENU,
            mode=PERIODIC,
            recovery=VERIFY,
            unresolved="D4",
            unsafe="D6",
            **({"network_verified": "D2"} if restart else {}),
        ),
        **(
            {"D2": task("受控重登", MENU, recovery=RETRY, ready="login", failed="D6")}
            if restart
            else {}
        ),
        "D4": task("冻结现场待复核", recovery=STOP),
        "D6": task("停止并记录", recovery=STOP),
    }


def screens(rows):
    """Resolve short scene names to unique hierarchical addresses, checking all edges."""
    names = {key.split(".")[1]: key for key in rows}
    if len(names) != len(rows):
        raise ValueError("ambiguous screen name")
    return {
        key: view(
            title,
            request,
            " ".join(names[k] for k in targets.split()),
            mode=mode,
            recovery=recovery,
        )
        for key, (title, request, targets, mode, recovery) in rows.items()
    }


def decide(obs, required, standard, detail):
    q = obs.confidence
    reason = (
        q.reasons
        or obs.issues
        or [k for k, v in q.fields.items() if v == "low"]
        or (["weak_layout"] if q.scene != "high" else [])
    )
    if reason:
        if required.level == "L1" or obs.scene == "UNKNOWN":
            return realtime_retry(obs, reason[0], required, detail)
        if obs.detail != "L3":
            return upgrade(obs, reason[0], standard if obs.detail == "L1" else detail)
        return Decision("review", reason[0])
    if obs.detail < required.level:
        return upgrade(obs, "verify_fields", required)
    return Decision("accept", "local_evidence")
