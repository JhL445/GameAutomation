"""Per-game VP inputs and independent edge guards for temporary LA code."""


def selector(obs, target, expected):
    f = obs.facts
    return {
        "scene": obs.scene,
        "runs": f.get("runs"),
        "cost": f.get("cost"),
        "expected": expected,
        "target": target,
        "balance": (f.get("power") or {}).get("current"),
        "unit": 40,
        "origin": f.get("origin"),
        "stage": f.get("stage"),
        "difficulty": f.get("difficulty"),
    }


def allow_selector(scene, op, pair):
    a, b = pair
    if (
        scene == "STAGE"
        and op == "reconcile_selector"
        and a == b
        and a["scene"] == scene
        and a["origin"] == "侵蚀隧洞"
        and a["stage"]
        and a["difficulty"]
        and all(type(a[k]) is int for k in ("target", "runs", "cost", "balance", "expected"))
        and 1 <= a["runs"] == a["target"] <= 5
        and abs(a["runs"] - a["expected"]) == 1
        and a["balance"] >= a["cost"] == 40 * a["runs"]
    ):
        return op


def cafe(image, vision, clicks):
    import cv2

    from visual_processing.games.zzz import CUES, crop, preview

    b = crop(cv2.cvtColor(preview(image), cv2.COLOR_BGR2GRAY), CUES["CAFE_DIALOG"][0], 3)
    speaker = max(
        (
            cv2.matchTemplate(b, t, cv2.TM_CCOEFF_NORMED).max()
            for t in vision.data.get("CAFE_DIALOG_0", ())
        ),
        default=0,
    )
    dark = (image[953:1002, 959:1040, :3].max(axis=2) < 70).mean()
    mask = (image[975:1007, 1463:1508, :3].min(axis=2) > 220).astype("uint8")
    arrow = any(
        5 <= x <= 23 and 5 <= y <= 10 and 9 <= w <= 14 and 17 <= h <= 22 and 90 <= n <= 185
        for x, y, w, h, n in cv2.connectedComponentsWithStats(mask)[2][1:]
    )
    return {
        "speaker": int(1000 * speaker),
        "dark": int(1000 * dark),
        "continue_arrow": int(arrow),
        "clicks": clicks,
    }


def allow_cafe(scene, op, pair):
    if (
        scene == "CAFE_DIALOG"
        and op == "next_dialog"
        and all(
            r["speaker"] >= 900 and r["dark"] >= 825 and r["continue_arrow"] and 0 < r["clicks"] < 3
            for r in pair
        )
    ):
        return op


def terminal(image, steps):
    import cv2

    from visual_processing.games.field_steps import patch

    regions = steps.pages["wu_terminal"][2]
    tiles = [(patch(image, rect), ref) for rect, ref in regions.items()]
    return {
        "terminal_anchors": len(tiles),
        "terminal_min_corr": int(
            min(cv2.matchTemplate(t, r, cv2.TM_CCOEFF_NORMED)[0, 0] for t, r in tiles) * 1000
        ),
        "terminal_max_delta": int(max(cv2.absdiff(t, r).mean() for t, r in tiles) + 0.999),
    }


def terminal_visible(r):
    return (
        r["terminal_anchors"] >= 5
        and r["terminal_min_corr"] >= 960
        and r["terminal_max_delta"] <= 22
    )


def allow_terminal(scene, op, pair):
    if scene == "WU_TERMINAL" and op == "wu_terminal" and all(map(terminal_visible, pair)):
        return op


def marker(xy, actions):
    x, y = xy if xy is not None else (None, None)
    last = actions[-1] if actions else ""
    repeats = 0
    for previous in reversed(actions[-4:]):
        if previous != last:
            break
        repeats += 1
    return {
        "marker_x": int(x) if x is not None else None,
        "marker_y": int(y) if y is not None else None,
        "previous": last,
        "repeats": repeats,
    }


def allow_marker(scene, op, pair):
    from apps.nte.battle import direction

    if scene != "VICTORY" or not op.startswith("field_"):
        return None
    if not all(type(r[k]) is int for r in pair for k in ("marker_x", "marker_y")):
        return None
    if any(abs(pair[0][k] - pair[1][k]) > 28 for k in ("marker_x", "marker_y")):
        return None
    for r in pair:
        x, y = r["marker_x"], r["marker_y"]
        if not 0 <= x < 960 or not 0 <= y < 540:
            return None
        native = direction(x, y)
        if op != native and not (
            native in ("field_left", "field_right") and op == native.replace("_", "_fine_")
        ):
            return None
        if op == r["previous"] and r["repeats"] >= 3:
            return None
    return op


def commission(cue, count):
    return {
        "cue": cue.kind if cue else "UNKNOWN",
        "amount": cue.value if cue else None,
        "dismiss_box": int(bool(cue and cue.box)),
        "exchange_count": count,
    }


def allow_commission(scene, op, pair):
    a, b = pair
    if (
        scene == "COMMISSION_RECEIPT"
        and op == "dismiss_receipt"
        and a == b
        and a["cue"] == scene
        and a["dismiss_box"]
        and a["amount"] in (30, 40, 50, 60)
        and (
            a["exchange_count"] is None
            or (
                a["exchange_count"] in (1, 2, 3, 4) and a["amount"] == 20 + 10 * a["exchange_count"]
            )
        )
    ):
        return op


def silver_state(la, scene, f):
    return {
        "phase": la.phase,
        "page": scene,
        "marker": int("marker_x" in f),
        "prompt": int(bool(f.get("f_visible"))),
        "verified_tiers": int(la.tiers == [20, 40, 60, 80, 100]),
        "won": int(la.battled or la.carry),
        "unsettled": int(la.reserved is not None or la.auditing),
        "payment_seen": int(la.payment_seen),
        "attempts": la.attempts,
        "planned": la.planned - len(la.pairs),
        "steps": (f.get("steps") or {}).get("value"),
    }


def allow_silver(scene, op, pair):
    """An accepted condition may only return to an existing observation state."""
    for f in pair:
        if f["page"] != scene or f["unsettled"]:
            return None
        phase = f["phase"]
        if op == "reacquire":
            if not (
                phase in ("pay", "seek")
                and f["won"]
                and 0 < f["planned"] <= 3
                and not f["payment_seen"]
                and f["attempts"] < 3
                and (scene == "PICKUP" and f["prompt"] or scene == "SEEK" and f["marker"])
            ):
                return None
        elif op == "resume_schedule":
            if not (
                phase in ("post", "return", "menu", "balance", "schedule")
                and scene == "DAILY"
                and f["steps"] is not None
            ):
                return None
        elif op == "reopen_pass":
            if not (
                phase in ("menu", "pass", "pass_tasks", "pass_levels", "return")
                and scene in ("PASS", "PASS_REWARDS")
                and f["verified_tiers"]
            ):
                return None
        elif op == "resume_menu":
            if not (
                phase in ("return", "menu", "pass", "mail", "events", "city", "income")
                and scene in ("MENU", "WORLD")
            ):
                return None
        else:
            return None
    if len(pair) == 2 and pair[0]["phase"] == pair[1]["phase"]:
        return op


def capacity_fields(image, patrol, slots):
    from visual_processing.games.menu_ocr import for_image

    lines = for_image(image)

    def label(key, rect):
        return lines.line("capacity." + key, rect, ("light", 165), score=0.93) or ""

    return {
        "body": label("body", (750, 502, 1170, 550)),
        "left": label("left", (750, 605, 902, 652)),
        "right": label("right", (1083, 602, 1180, 653)),
        "phase": patrol.phase,
        "runs": patrol.runs,
        "power": patrol.power,
        "slots": slots,
    }


def allow_capacity(scene, op, pair):
    """Never let a branch repurpose the left button or accept a paid prompt."""
    a, b = pair
    if (
        scene == "CAPACITY"
        and op == "ack_capacity"
        and a == b
        and a["phase"] == "CHARGED"
        and a["runs"] > 0
        and 0 < a["slots"] < 8
        and a["left"] == "前往拆解"
        and a["right"] == "确定"
        and a["body"]
        in {"驱动盘数量已达到可拥有上限", "驱动盘数量已达上限", "驱动盘数量已达到上限"}
    ):
        return op


GUARDS = {
    "silverpalace": allow_silver,
    "starrail": allow_selector,
    "zzz": allow_cafe,
    "wuthering": allow_terminal,
    "nte": allow_marker,
    "genshin": allow_commission,
}
