"""Bounded live detours for the reviewed WuWa client. No paid inputs here."""

from apps.field_routine import NotSent, Review


def bundled_score(before, after):
    """A free multi-row press clears all ready rows and lights the new tiers."""
    score, earned = before.get("activity"), after.get("activity")
    # A single free press can include further completed rows off screen.
    # The counter can exceed 100. Verify the entire remaining tier strip.
    if (
        before.get("ready_task") == "waveplate"
        and before.get("task_ready") is True
        and before.get("waveplate_task_remaining") == 0
        and before.get("bundled_task") == "echo"
        and after.get("waveplate_task_remaining") in (None, 0)
        and before.get("scene") == after.get("scene") == "daily"
        and before.get("label") == after.get("label") == "wu_tasks"
        and type(score) is int
        and type(earned) is int
        and 0 <= score < 100 <= earned <= 160
        and earned - score in range(80, 161, 10)
        and type(before.get("claimed_tiers")) is int
        and before["claimed_tiers"] == score // 20
        and before["claimed_tiers"] == after.get("claimed_tiers")
        and before.get("claimable") is False
        and after.get("claimable") is True
    ):
        return after.get("due") == list(range(before["claimed_tiers"] + 1, 6))
    login = before.get("ready_task") in ("login", "kills15")
    if (
        not login
        and before.get("ready_task") not in ("calamity", "intro")
        or before.get("task_ready") is not True
        or after.get("task_ready") is not False
        or before.get("label") != "wu_tasks"
        or after.get("label") != "wu_tasks"
        or type(score) is not int
        or type(earned) is not int
        or not score < earned <= 100
        or earned - score not in ((20, 30, 40, 50, 60) if login else (20, 30, 40))
        or earned // 20 <= score // 20
        or before.get("claimed_tiers") != after.get("claimed_tiers")
        or type(after.get("claimed_tiers")) is not int
        or after.get("claimable") is not True
        or type(after.get("waveplate_task_remaining")) is not int
        or not (
            login
            and before.get("waveplate_task_remaining") is None
            or before.get("waveplate_task_remaining") == after.get("waveplate_task_remaining")
        )
    ):
        return False
    return after.get("due") == list(range(after["claimed_tiers"] + 1, earned // 20 + 1))


def verified_task_points(before, after):
    """Verify one free press, including batches and a possible 100-point display cap."""
    score, new = before.get("activity"), after.get("activity")
    if (
        type(score) is not int
        or type(new) is not int
        or not 0 <= score < new <= 160
        or (
            type(before.get("waveplate_task_remaining")) is int
            and type(after.get("waveplate_task_remaining")) is int
            and after["waveplate_task_remaining"] != before["waveplate_task_remaining"]
        )
    ):
        return False
    task = before.get("ready_task")
    individual = {
        "liberation": 10,
        "waveplate": 60,
        "supply": 20,
        "echo": 20,
        "calamity": 20,
        "intro": 10,
        "login": 20,
        "kills15": 10,
    }
    totals = {individual[task]} if task in individual else set()
    points = before.get("ready_points", ())
    if task == "temporary" and before.get("temporary_ref"):
        if len(points) == 1 and points[0] in (10, 20, 30, 40, 60):
            totals.add(points[0])
    elif task in individual:
        totals.update(n for n in points if type(n) is int and n in range(individual[task], 161, 10))
    if task == "waveplate" and before.get("bundled_task") == "dodge":
        totals.add(70)
    if (
        task == "waveplate"
        and before.get("bundled_task") == "echo"
        and before.get("waveplate_task_remaining") == 0
        and after.get("claimable") is True
        and after.get("claimed_tiers") == before.get("claimed_tiers")
        and type(before.get("claimed_tiers")) is int
        and after.get("due") == list(range(before["claimed_tiers"] + 1, min(5, new // 20) + 1))
    ):
        totals.add(80)
    return any(new in (score + n, min(100, score + n)) for n in totals) or bundled_score(
        before, after
    )


def reconcile_free_bundle(report, root, owner, day):
    """Verify the receipt and its newer pair before releasing a held FREE claim."""
    from visual_processing.demonstration import events

    try:
        if (
            report["day"] != day
            or report["game"] != "wuthering"
            or report["mode"] != "production"
            or report["stop"] != "unverified_task_points"
            or report["pending"] != "claim_activity"
            or report["node"] != "B1.daily"
            or report["disposition"] != "hold"
            or any(not step.get("verified") for step in report["events"][:-1])
            or report["spent"]
            != sum(
                step["cost"]
                for step in report["events"][:-1]
                if step["action"] == "challenge" and step.get("settled")
            )
            or report["events"][-1]["action"] != "claim_activity"
            or not report["run_id"].isalnum()
            or len(report["run_id"]) != 32
            or tuple(report["launch_owner"]) != owner
        ):
            return False
        folder = root / report["run_id"]
        a, b = sorted(p for p in folder.glob("[0-9][0-9][0-9]-*") if p.is_dir())[-2:]
        prior, rows = list(events(a)), list(events(b))
        receipt, obs = prior[-1], rows[-1]
        pair = [e["frame"] for e in rows if e["event"] == "frame"][-2:]
        if (
            prior[-2]["intent"] != "claim_activity"
            or receipt["event"] != "receipt"
            or receipt["state"] != "SENT"
            or obs["event"] != "observation"
            or obs["basis_frame_id"] != receipt["frame_id"]
            or obs["basis_session"] != receipt["session_id"]
            or len(pair) != 2
            or not receipt["completed_ns"] < pair[0]["captured_ns"] < pair[1]["captured_ns"]
            or not all(
                (f["pid"], f["hwnd"]) == owner[:2] and f["session_id"] == receipt["session_id"]
                for f in pair
            )
            or not bundled_score(report["last"], obs["facts"])
        ):
            return False
        report["events"][-1].update(verified=True, recovery="score_and_tiers", trace=b.name)
        report.update(
            previous_stop=report["stop"],
            stop="inspect_activity",
            pending=None,
            last=obs["facts"],
            activity=obs["facts"]["activity"],
        )
        return True
    except (KeyError, IndexError, TypeError, OSError, ValueError):
        return False


def verified_balance_pause(report, root, owner, day):
    """Bind a read-only guide detour to the exact window, before any challenge."""
    from visual_processing.demonstration import events

    try:
        if (
            report["game"] != "wuthering"
            or report["day"] != day
            or report["mode"] != "production"
            or report["pending"] is not None
            or report["stop"] != "UNVERIFIED"
            or report["disposition"] != "hold"
            or report["events"]
            or report["spent"] != 0
            or report["last"]["scene"] != "daily"
            or report["failure"]["detail"] != "BALANCE"
            or not report["run_id"].isalnum()
            or len(report["run_id"]) != 32
            or tuple(report["launch_owner"]) != owner
        ):
            return False
        folder = root / report["run_id"]
        last = max(p for p in folder.glob("[0-9][0-9][0-9]-*") if p.is_dir())
        rows = list(events(last / "01"))
        return (
            last.name.endswith("-balance")
            and rows[-1]["event"] == "route_timeout"
            and rows[-1]["scene"] == "BALANCE"
            and not any(e["event"] in ("decision", "receipt") for e in rows)
            and any(e["event"] == "frame" for e in rows)
            and all(
                (e["frame"]["pid"], e["frame"]["hwnd"]) == owner[:2]
                for e in rows
                if e["event"] == "frame"
            )
        )
    except (KeyError, IndexError, TypeError, OSError, ValueError):
        return False


def reconcile_daily_navigation(report, root, owner, day):
    """Release only a read-only guide opening. The new run must read the page again."""
    from visual_processing.demonstration import events, load_image

    try:
        if (
            report["game"] != "wuthering"
            or report["day"] != day
            or report["mode"] != "production"
            or report["pending"] != "open_daily"
            or report["stop"] != "unverified_activity"
            or report["node"] != "B1.daily"
            or report["spent"] != 0
            or report["disposition"] != "hold"
            or tuple(report["launch_owner"]) != owner
            or report["events"][-1]["action"] != "open_daily"
            or any(
                not ev.get("verified") or ev["action"] == "challenge"
                for ev in report["events"][:-1]
            )
            or report["signin"] not in ("claimed", "absent", "unverified")
            or not report["run_id"].isalnum()
            or len(report["run_id"]) != 32
        ):
            return False
        folder = root / report["run_id"]
        route, view = sorted(p for p in folder.glob("[0-9][0-9][0-9]-*") if p.is_dir())[-2:]
        rows = events(view)
        sends = [
            r
            for f in sorted(route.glob("*/events.jsonl"))
            for r in events(f.parent)
            if r["event"] in ("decision", "receipt")
        ]
        pair = [r for r in rows if r["event"] == "frame"][-2:]
        a, b = [r["frame"] for r in pair]
        if (
            not route.name.endswith("-daily")
            or not view.name.endswith("-view")
            or len(sends) != 2
            or sends[0]["command"]["operation"] != "field_guide"
            or sends[1]["action"] != "field_guide"
            or sends[1]["state"] != "SENT"
            or any(r["event"] in ("decision", "receipt") for r in rows)
            or rows[-1]["event"] != "stop"
            or rows[-1]["scene"] != "DAILY"
            or rows[-1]["input_pending"] is not False
            or rows[-1]["frame_id"] != b["frame_id"]
            or not sends[1]["completed_ns"] < a["captured_ns"] < b["captured_ns"]
            or a["session_id"] != b["session_id"]
            or a["frame_id"] >= b["frame_id"]
            or not all((f["pid"], f["hwnd"]) == owner[:2] and f["is_foreground"] for f in (a, b))
        ):
            return False
        from visual_processing.games.wuthering_menu import daily_rows
        from visual_processing.games.menu_ocr import for_image

        tasks = [daily_rows(for_image(load_image(view, r)))[0] for r in pair]
        if tasks[0] != tasks[1] or tasks[0].get("button") != "领取":
            return False
        report["events"][-1].update(verified=True, recovery="daily_navigation", trace=view.name)
        report.update(previous_stop=report["stop"], stop="daily_navigation_verified", pending=None)
        return True
    except (KeyError, IndexError, TypeError, OSError, ValueError):
        return False


def verified_daily_pause(report, root, owner, day):
    """Resume a read-only stop on the same daily page after a verified free action."""
    from visual_processing.demonstration import events

    try:
        if (
            report["game"] != "wuthering"
            or report["day"] != day
            or report["mode"] != "production"
            or report["pending"] is not None
            or report["stop"] not in ("inspect_activity", "daily_changed")
            or report["disposition"] != "hold"
            or report["node"] != "B1.daily"
            or report["signin"] not in ("claimed", "absent", "unverified")
            or report["last"]["scene"] != "daily"
            or report["spent"] != 0
            or any(
                a["action"] == "challenge"
                or (
                    not a.get("verified")
                    and not (
                        a["action"] == "open_signin"
                        and report["signin"] == "unverified"
                        and a.get("navigation_verified") is True
                        and a.get("rotation", {}).get("status") == "unverified"
                    )
                )
                for a in (
                    report["events"][:-1] if report["stop"] == "daily_changed" else report["events"]
                )
            )
            or not report["run_id"].isalnum()
            or len(report["run_id"]) != 32
            or tuple(report.get("launch_owner", owner)) != owner
        ):
            return False
        folder = root / report["run_id"]
        last = max(p for p in folder.glob("[0-9][0-9][0-9]-*") if p.is_dir())
        rows = list(events(last))
        pair = [e["frame"] for e in rows if e["event"] == "frame"][-2:]
        same = rows[-1]["facts"] == report["last"]
        if report["stop"] == "daily_changed":
            same = (
                report["events"][-1]["action"] in ("claim_tiers", "claim_activity")
                and rows[-1]["facts"]["scene"] == "daily"
                and rows[-1]["facts"]["activity"] == report["last"]["activity"]
                and not any(e["event"] in ("decision", "receipt") for e in rows)
            )
        return (
            last.name.endswith("-view")
            and rows[-1]["event"] == "observation"
            and same
            and len(pair) == 2
            and pair[0]["session_id"] == pair[1]["session_id"]
            and pair[0]["frame_id"] < pair[1]["frame_id"]
            and all((f["pid"], f["hwnd"]) == owner[:2] and f["is_foreground"] for f in pair)
        )
    except (KeyError, IndexError, TypeError, OSError, ValueError):
        return False


async def release_task_ready(
    frame, ocr, number_ocr, *, title="累计释放3次共鸣解放", count_required="3/3"
):
    """Confirm this specific free task and its own claim button on one frame."""
    from visual_processing.visual import Region

    def compact(lines):
        return "".join("".join(line.text.split()) for line in lines)

    task = compact(await ocr.read(Region(frame, (435, 220, 930, 270)), scale=2))
    count = compact(await number_ocr.read(Region(frame, (440, 270, 565, 310)), scale=3))
    button = compact(await ocr.read(Region(frame, (1570, 240, 1810, 292)), scale=3))
    return task == title and count == count_required and button == "领取"


def claim_release_task(port, *, waveplate=False):
    """One verified free claim; a failed post-check must never be retried blindly."""
    import asyncio
    from ext_intf import FrameCapture
    from ext_intf.control import Command, InputController
    from visual_processing.demonstration import Trace
    from visual_processing.visual import WindowsOCR

    with (
        FrameCapture(
            port.profile,
            reference_1080=True,
            shared=getattr(port, "advisor", None) is not None,
            fps=4,
        ) as cam,
        InputController(port.profile, allow_elevation=True) as ctrl,
    ):
        trace = Trace(
            port.path("release-claim"), port.game, source="local", version=port.model.version
        )
        ocr = WindowsOCR()
        number_ocr = WindowsOCR("en-US")
        pair = []
        for _ in range(2):
            frame = cam.read()
            port._check(frame)
            kwargs = (
                {"title": "累计消耗180点结晶波片", "count_required": "180/180"} if waveplate else {}
            )
            if not asyncio.run(release_task_ready(frame, ocr, number_ocr, **kwargs)):
                raise NotSent("release_task_not_confirmed")
            trace.record(frame)
            pair.append(frame)
        a, b = pair
        if a.session_id != b.session_id or not 0 < b.captured_ns - a.captured_ns < 3_000_000_000:
            raise NotSent("release_task_pair_invalid")
        receipt = trace.send(
            ctrl,
            Command.for_frame(b, "click_element", (1570, 240, 1810, 292)),
            "claim_release_task",
        )
        view, _, _ = port._observe(cam, receipt, b)
        expected = 100 if waveplate else 40
        if (
            view.get("scene") != "daily"
            or type(view.get("activity")) is not int
            or view["activity"] < expected
        ):
            raise Review("release_claim_unverified")
        return view


async def is_recommended_events(frame, ocr):
    """Identify only the navigation page; never infer a sign-in result."""
    from visual_processing.visual import Region

    def compact(lines):
        return "".join("".join(line.text.split()) for line in lines)

    header = compact(await ocr.read(Region(frame, (70, 35, 260, 105)), scale=2))
    preview = compact(await ocr.read(Region(frame, (1720, 780, 1900, 860)), scale=2))
    return header == "推荐活动" and preview == "奖励预览"


def return_events_unknown(port):
    """Leave an independently identified events page without claiming anything."""
    import asyncio
    from ext_intf import FrameCapture
    from ext_intf.control import Command, InputController
    from visual_processing.demonstration import Trace
    from visual_processing.visual import WindowsOCR

    with (
        FrameCapture(
            port.profile,
            reference_1080=True,
            shared=getattr(port, "advisor", None) is not None,
            fps=4,
        ) as cam,
        InputController(port.profile, allow_elevation=True) as ctrl,
    ):
        trace = Trace(
            port.path("events-recovery"), port.game, source="local", version=port.model.version
        )
        pair = []
        ocr = WindowsOCR()
        for _ in range(2):
            frame = cam.read()
            port._check(frame)
            if not asyncio.run(is_recommended_events(frame, ocr)):
                raise Review("event_page_unverified")
            trace.record(frame)
            pair.append(frame)
        a, b = pair
        if (
            a.session_id != b.session_id
            or b.frame_id != a.frame_id + 1
            or not 0 < b.captured_ns - a.captured_ns < 1_000_000_000
        ):
            raise Review("event_page_pair_unverified")
        receipt = trace.send(ctrl, Command.for_frame(b, "escape"), "leave_unverified_events")
        view, frame, trace = port._observe(cam, receipt, b, "wu_terminal")
        port._check(frame)
        receipt = trace.send(ctrl, Command.for_frame(frame, "escape"), "leave_terminal")
        view, _, _ = port._observe(cam, receipt, frame)
        if view.get("scene") != "world":
            raise Review("event_return_unverified")
        return view


def navigation_delay(action, expected, scope):
    """A known destination can be checked early. Scrolling keeps the same header."""
    if action == "escape" and scope is None and expected in ("wu_terminal", "wu_world"):
        return 250_000_000
    # Control translates the LA click_element operation into a reviewed_click receipt.
    if action == "reviewed_click" and scope == "events":
        return 250_000_000
    return 750_000_000


def login_row(row):
    """Only the zero-score free login claim is interchangeable across readers."""
    if not (
        row.get("game", "wuthering") == "wuthering"
        and row.get("scene") == "daily"
        and row.get("activity") == 0
        and row.get("task_ready") is True
        and row.get("claimable") is False
        and row.get("claimed_tiers") == 0
        and type(row.get("waveplate_task_remaining")) is int
        and 0 <= row["waveplate_task_remaining"] <= 180
        and not any(
            row.get(k)
            for k in ("due", "temporary_ref", "complete", "pending", "network_error", "bag_full")
        )
    ):
        return False
    if row.get("label") == "login_ready":
        return row.get("ready_task") in (None, "login") and row.get("ready_points") in (None, [20])
    return (
        row.get("label") == "wu_tasks"
        and row.get("ready_task") == "login"
        and row.get("ready_points") == [20]
    )


def same_login_claim(before, view):
    return (
        login_row(before)
        and login_row(view)
        and before["waveplate_task_remaining"] == view["waveplate_task_remaining"]
    )


def dynamic_claim(port, action, before):
    """One verified free task or tier and its result. Never repeat on missing proof."""
    from ext_intf import FrameCapture
    from ext_intf.control import Command, InputController
    from visual_processing.games.wuthering_daily import CENTERS

    task = action == "claim_activity"
    if task:
        if before.get("label") == "login_ready":
            # An exact login template can fade between observation and send.
            # Do not transfer its identity or predicted score to another row.
            if not login_row(before):
                raise NotSent("unverified_login_row")
        elif not before.get("task_ready") or before.get("ready_task") not in (
            "liberation",
            "waveplate",
            "supply",
            "echo",
            "calamity",
            "intro",
            "login",
            "kills15",
            "temporary",
        ):
            raise NotSent("unverified_ready_task")
        if before.get("ready_task") == "temporary" and (
            not before.get("temporary_ref")
            or before["temporary_ref"] != getattr(getattr(port, "daily_repair", None), "ref", None)
        ):
            raise NotSent("unverified_temporary_task")
        rect = (1570, 240, 1810, 292)
    else:
        due = before.get("due")
        if not due or due[0] not in range(1, 6) or not before.get("claimable"):
            raise NotSent("unverified_ready_tier")
        x = CENTERS[due[0] - 1]
        rect = (x - 23, 942, x + 23, 978)
    with (
        FrameCapture(
            port.profile,
            reference_1080=True,
            shared=getattr(port, "advisor", None) is not None,
            fps=4,
        ) as cam,
        InputController(port.profile, allow_elevation=True) as ctrl,
    ):
        for _ in range(3):
            view, frame, trace = port._observe(cam)
            if view.get("activity") != before.get("activity") or view.get("scene") != "daily":
                raise NotSent("daily_changed")
            if task and same_login_claim(before, view):
                if view["label"] != before["label"]:
                    trace.append(
                        "equivalent_login_row", source=before["label"], confirmed=view["label"]
                    )
                break
            if task and (
                before.get("label") == "login_ready"
                or before.get("waveplate_task_remaining") != view.get("waveplate_task_remaining")
            ):
                continue
            if all(
                view.get(k) == before.get(k)
                for k in (
                    "label",
                    "task_ready",
                    "ready_task",
                    "claimable",
                    "claimed_tiers",
                    "due",
                    "temporary_ref",
                )
            ):
                break
        else:
            raise NotSent("daily_changed")
        port._check(frame)
        # Expire before sending. Never run a temporary branch on the receipt.
        vars(port).pop("daily_repair", None)
        receipt = trace.send(ctrl, Command.for_frame(frame, "click_element", rect), action)
        view, frame, trace = port._observe(
            cam, receipt, frame, scope=None if task else "tier_popup"
        )
        if not task and view.get("label") == "tier_popup":
            port._check(frame)
            close = Command.for_frame(frame, "click_element", (882, 942, 1036, 968))
            receipt = trace.send(ctrl, close, "dismiss_daily_reward")
            view, _, _ = port._observe(cam, receipt, frame)
        if (
            task
            and before.get("label") == "login_ready"
            and not (
                view.get("scene") == "daily"
                and view.get("activity") == 20
                and view.get("claimable") is True
                and view.get("claimed_tiers") == 0
            )
        ):
            raise Review("unverified_login_points")
        # Routine independently checks the same context and advancing counter.
        return {"ack": action, "view": view}


def calendar_index(view):
    """A single available card between claimed and future days. No missed-day purchase."""
    cards = view.get("calendar")
    if (
        view.get("label") != "events_unknown"
        or not view.get("event_name")
        or not isinstance(cards, list)
        or len(cards) != 7
        or cards.count("可领取") != 1
    ):
        return None
    i = cards.index("可领取")
    if cards == ["已领取"] * i + ["可领取"] + ["待签到"] * (6 - i):
        return i


def calendar_changed(old, new):
    index = calendar_index(old)
    if index is None or new.get("event_name") != old.get("event_name"):
        return False
    expected = old["calendar"].copy()
    expected[index] = "已领取"
    return new.get("calendar") == expected


def collect_calendar(port, cam, ctrl, view, frame, trace):
    """Called only after the advisor navigated to the matching event."""
    from ext_intf.control import Command
    from visual_processing.games.wuthering_daily import CARD_CENTERS

    old = view
    index = calendar_index(old)
    x, y = CARD_CENTERS[index]
    port._check(frame)
    rc = trace.send(
        ctrl,
        Command.for_frame(frame, "click_element", (x - 36, y - 13, x + 36, y + 13)),
        "claim_calendar",
    )
    view, frame, trace = port._observe(cam, rc, frame, scope="events")
    dismissed = False
    for _ in range(3):
        if calendar_changed(old, view):
            break
        if view.get("label") == "events_reward" and not dismissed:
            port._check(frame)
            rc = trace.send(
                ctrl,
                Command.for_frame(frame, "click_element", (882, 942, 1036, 968)),
                "dismiss_calendar",
            )
            dismissed = True
            view, frame, trace = port._observe(cam, rc, frame, scope="events")
            continue
        view, frame, trace = port._observe(cam, scope="events")
    if not calendar_changed(old, view):
        raise Review("unverified_calendar_receipt")
    trace.append("calendar_verified", day=index + 1, event_name=old["event_name"])
    return view, frame, trace


def list_scan(view):
    """One read-only scroll on a proven preview, before the online name check."""
    from visual_processing.games.wuthering_daily import calendar_names

    entries = view.get("event_entries") or []
    return bool(
        view.get("label") == "events_unknown"
        and view.get("scene") == "menu"
        and not view.get("calendar")
        and not view.get("event_name")
        and len(entries) >= 4
        and not calendar_names(entries)
    )


def inspect_rotation(port, cam, ctrl, view, frame, trace, names=(), *, pages=()):
    """Resolve an unfamiliar rotation on its own page before leaving for dailies."""
    from apps.ext_control import unchanged

    owner = getattr(port, "supervisor", None)
    summary = {"status": "unverified", "steps": [], "candidates": list(names)}
    if not owner or not owner.advisor:
        return view, frame, trace, summary
    clues = ""
    if pages:
        summary["local_pages"] = len(pages)
        clues = (
            "本地已下滚一次，双帧能读到的部分标题为"
            + " / ".join("、".join(group) or "未读清" for group in pages)
            + "。不代表已查完，勿重复同一滚动。"
        )
    exits = {
        "SIGNIN_ABSENT": "absent",
        "SIGNIN_CLAIMED": "claimed",
        "SIGNIN_UNVERIFIED": "unverified",
    }
    prior_clicks = []
    for step in range(5):
        if (
            view.get("label") not in {"wu_events", "events_unknown", "events_reward"}
            or view.get("scene") == "signin"
        ):
            break
        port._check(frame)
        window = owner.window("B1.events")
        window.enable(ctrl if step < 4 else None, trace=trace)
        ok = window.ask(
            frame,
            "unknown",
            scene=view["label"].upper(),
            attempts=3,
            expected=set(exits),
            level="L3 / events",
            trace=trace,
            detail=(clues if not step else "")
            + (
                ("当前七日卡片依次为" + str(view.get("calendar")) + "。")
                if view.get("calendar")
                else ""
            )
            + (
                "列表候选为"
                + ("、".join(names) or "未知")
                + "，仅作线索。"
                + (
                    "本次请联网核对当期国服签到名称和有效期。"
                    if not step
                    else "复用本次查询，不重复检索。"
                )
                + "可下滚、选活动、领今日免费项。获得页只用 dismiss_blank 关闭。不要购买、跳转外站、"
                "关闭活动页或重复领取。已领须看到今日勾选，确认当期无签到须有完整列表或公告证据。"
                "在活动页用 rejoin 返回 SIGNIN_CLAIMED、SIGNIN_ABSENT 或 SIGNIN_UNVERIFIED。"
                "理由写活动名、依据和来源。"
                + ("上一动作已执行，按新画面核验，禁止重发。" if step else "")
            ),
        )
        reply = window.gate.result or {}
        summary["steps"].append(
            dict(
                frame=frame.frame_id,
                choice=reply.get("choice"),
                scene=reply.get("scene"),
                reason=str(reply.get("reason", ""))[:200],
            )
        )
        if not ok:
            if owner.disposition in {"abort", "restart", "escalate"}:
                raise Review("event_review_stopped")
            if reply.get("choice") == "hold" and not reply.get("unavailable"):
                raise Review("event_review_held")
            break
        cmd = reply.get("command", {})
        if cmd.get("op") == "click_element":
            if any(
                abs(x - cmd["x"]) < 12
                and abs(y - cmd["y"]) < 12
                and unchanged(image, frame.pixels, cmd)
                for x, y, image in prior_clicks
            ):
                summary["duplicate_blocked"] = True
                break
            prior_clicks.append((cmd["x"], cmd["y"], frame.pixels.copy()))
        for _ in range(10):
            fresh = cam.read()
            port._check(fresh)
            if window.admit(fresh):
                break
        else:
            raise Review("event_control_unverified")
        original = frame
        if window.gate.delegation.completed:
            # Avoid reading the old tab during the first frames of the animation.
            import time

            time.sleep(0.5)
        view, frame, trace = port._observe(cam, scope="events", navigation=True)
        if (
            window.gate.delegation.completed
            and reply.get("choice") == "control"
            and cmd.get("op") == "click_element"
            and cmd.get("x", 1920) < 400
            and calendar_index(view) is not None
            and view["event_name"] in names
        ):
            view, frame, trace = collect_calendar(port, cam, ctrl, view, frame, trace)
            summary.update(status="claimed", source="calendar_receipt")
            owner.confirm(frame, "SIGNIN_CLAIMED", "B1.events")
            break
        if reply.get("choice") == "rejoin" and reply.get("scene") in exits:
            if (
                window.fresh(frame)
                and window.admit(frame)
                and view.get("label") in {"wu_events", "events_unknown"}
                and "可领取" not in (view.get("calendar") or ())
                and unchanged(original.pixels, frame.pixels, {"op": "observe"})
            ):
                summary["status"] = exits[reply["scene"]]
                owner.confirm(frame, reply["scene"], "B1.events")
            break
        if reply.get("choice") not in {"control", "dismiss_blank"}:
            break
    trace.append("event_rotation", summary=summary)
    return view, frame, trace, summary


def verified_event_navigation(report, folder, owner, day):
    """Resolve only a delivered menu navigation, never a reward or other input."""
    from visual_processing.demonstration import events, load_image
    from visual_processing.games.wuthering_daily import MenuEvidence
    from types import SimpleNamespace
    import re

    fault = report.get("failure") or {}
    if (
        report.get("game") != "wuthering"
        or report.get("day") != day
        or report.get("mode") != "production"
        or report.get("spent") != 0
        or report.get("pending") != "open_signin"
        or report.get("stop") != "missing_page_evidence"
        or report.get("events") != [{"action": "open_signin", "node": "B1.events"}]
        or fault.get("scope") != "events"
        or fault.get("input_pending") is not False
        or not re.fullmatch(r"[0-9]{3}-view", fault.get("trace", ""))
    ):
        return False
    after = folder / fault["trace"]
    before = folder / f"{int(after.name[:3]) - 1:03}-view"
    actions = events(before)
    later = events(after)
    if actions and actions[-1]["event"] == "recovery_input":
        # Only a click in the left-hand event list can be a navigation.
        # An unverified reward-card click must never pass this branch.
        from visual_processing.games.wuthering_daily import event_calendar

        data = actions[-1]["evidence"]
        cmd = data["decision"]["command"]
        if (
            data["phase"] != "B1.events"
            or data["intent"] != "open_signin"
            or data["delivery"] != "sent_unverified"
            or data["pending"] is not False
            or cmd["op"] != "click_element"
            or not 90 <= cmd["x"] <= 365
            or not 145 <= cmd["y"] <= 955
            or sum(e["event"] in {"receipt", "recovery_input"} for e in actions) != 1
            or any(
                e["event"] not in {"begin", "frame", "delegation", "external_review", "stop"}
                for e in later
            )
        ):
            return False
        rows = [e for e in later if e["event"] == "frame"][-2:]
        if len(rows) != 2 or rows[0]["frame"]["frame_id"] + 1 != rows[1]["frame"]["frame_id"]:
            return False
        cards = []
        for row in rows:
            f = row["frame"]
            if (
                (f["pid"], f["hwnd"]) != owner[:2]
                or f["session_id"] != data["trigger_frame"]["session_id"]
                or f["captured_ns"] <= data["completed_ns"]
                or not row["input_ready"]
            ):
                return False
            cards.append(event_calendar(load_image(after, row)))
        return bool(cards[0] and cards[0] == cards[1] and "可领取" in cards[0]["calendar"])
    if any(
        e["event"] not in {"begin", "frame", "delegation", "external_review", "stop"} for e in later
    ) or [e["event"] for e in actions if e["event"] != "frame"] != [
        "begin",
        "observation",
        "decision",
        "receipt",
    ]:
        return False
    cmd, receipt = actions[-2:]
    if (
        cmd["intent"] != "inspect_events"
        or cmd["command"]["operation"] != "click_element"
        or cmd["command"]["box_client"] != [914, 166, 992, 250]
        or receipt["state"] != "SENT"
        or receipt["action"] != "reviewed_click"
        or receipt["frame_id"] != fault["basis_frame_id"]
        or receipt["session_id"] != fault["basis_session"]
    ):
        return False
    frames = [e for e in later if e["event"] == "frame"][-2:]
    if len(frames) != 2 or frames[0]["frame"]["frame_id"] + 1 != frames[1]["frame"]["frame_id"]:
        return False
    for row in frames:
        f = row["frame"]
        if (
            (f["pid"], f["hwnd"]) != owner[:2]
            or f["session_id"] != receipt["session_id"]
            or f["captured_ns"] <= receipt["completed_ns"]
            or not row["input_ready"]
        ):
            return False
    proof = MenuEvidence(SimpleNamespace(pages={})).pair(
        *(load_image(after, x) for x in frames), "events"
    )
    return bool(proof and proof["label"] == "events_unknown")


def check_events(port, before):
    """Visit the event list on every fresh login, even without a red dot."""
    from ext_intf import FrameCapture
    from ext_intf.control import Command, InputController
    from visual_processing.games.wuthering_daily import calendar_names, signin_candidates

    pages = port.steps.pages
    button = (457, 83, 496, 125)
    if not {"wu_terminal", "wu_events"} <= pages.keys() or button not in pages["wu_terminal"][2]:
        return {"ack": "open_signin", "view": before, "unavailable": True}

    with (
        FrameCapture(
            port.profile,
            reference_1080=True,
            shared=getattr(port, "advisor", None) is not None,
            fps=4,
        ) as cam,
        InputController(port.profile, allow_elevation=True) as ctrl,
    ):
        resuming = (
            before.get("label") in {"events_unknown", "wu_events"} and before.get("scene") == "menu"
        )
        view, frame, trace = (
            port._observe(cam, scope="events", navigation=True) if resuming else port._observe(cam)
        )
        # List titles can shimmer during a resume. They are not a receipt.
        if {k: v for k, v in view.items() if k != "event_entries"} != {
            k: v for k, v in before.items() if k != "event_entries"
        }:
            raise NotSent("world_changed")

        def move(operation, box=None, expected=None):
            nonlocal view, frame, trace
            port._check(frame)
            cmd = Command.for_frame(frame, operation, box)
            receipt = trace.send(ctrl, cmd, "inspect_events")
            scope = "events" if operation in ("click_element", "wu_events_down") else None
            view, frame, trace = port._observe(
                cam, receipt, frame, expected, scope=scope, navigation=True
            )

        if not resuming:
            move("escape", expected="wu_terminal")
            move("click_element", tuple(v * 2 for v in button))
        names = []
        pages_seen = []
        for index in range(2):
            if view.get("label") not in {"wu_events", "events_unknown"}:
                raise Review("unexpected_event_tab")
            titles = view.get("event_entries") or []
            names = calendar_names(titles) if titles else signin_candidates(frame.pixels)
            if view.get("event_name") and view.get("calendar"):
                names = list(dict.fromkeys([*names, view["event_name"]]))
            if index or names or not list_scan(view):
                if index:
                    pages_seen.append(titles)
                break
            pages_seen.append(titles)
            trace.append("event_list_scan", titles=titles, frame_id=frame.frame_id)
            move("wu_events_down")
        view, frame, trace, rotation = inspect_rotation(
            port, cam, ctrl, view, frame, trace, names, pages=pages_seen
        )
        from apps.learning import event_outcome

        event_outcome(
            "B1.events",
            frame,
            view.get("label") or "EVENTS",
            status=rotation["status"],
            entries=names,
            current=view.get("event_name"),
            cards=view.get("calendar"),
        )
        if view.get("scene") == "signin":
            return {"ack": "open_signin", "view": view, "rotation": rotation}
        if view.get("label") not in {"wu_events", "events_unknown"}:
            raise Review("event_return_unverified")
        # An unseen rotation is never labelled absent from a missing red dot.
        move("escape", expected="wu_terminal")
        move("escape", expected="wu_world")
        if view["scene"] != "world":
            raise Review("event_return_unverified")
        return {
            "ack": "open_signin",
            "view": view,
            "unavailable": True,
            "visited": True,
            "rotation": rotation,
        }


def free_clear(port, before):
    """Only the enemy-count fallback. Deliberately no path to collect()."""
    from apps.field import play
    from apps.field_route import traverse
    from apps.wuthering import agent, controller

    if (
        not controller.free_clear(before, before.get("defeated"), attempted=False)
        or "leave_free" not in port.steps.pages
        or (603, 327, 657, 350) not in port.steps.pages["leave_free"][2]
        or port.start() != before
    ):
        raise NotSent("free_task_changed")
    folder = port.path("free_daily")
    p, owner, model = port.profile, port.owner, port.model
    port.guard()
    traverse(
        p,
        owner,
        model,
        (("DAILY", agent.TARGET[1][1]), ("SUPPORTED_TARGET", None)),
        folder / "target",
    )
    combo = traverse(p, owner, model, agent.DOMAIN, folder / "entry", combat=True)
    result = play(
        p,
        owner,
        model,
        combo,
        folder / "combat",
        start=True,
        timeout=75,
        correction=agent.correction,
        extend=controller.extend_combat,
    )
    if not result["verified"]:
        raise Review("free_combat_unverified")

    def leave(im, index):
        port.guard()
        if index == 0 and model.read(im) == ("CLEAR", None):
            return "CLEAR", "escape"
        if index == 1 and port.steps.identify(im) == "leave_free":
            return "LEAVE", (630, 338)
        if index == 2 and model.match(im, "WORLD", 0.82):
            return "WORLD", None
        return None

    traverse(
        p,
        owner,
        model,
        [("CLEAR", None), ("LEAVE", None), ("WORLD", None)],
        folder / "leave",
        decide=leave,
    )
    traverse(p, owner, model, agent.DAILY, folder / "return")
    return {"ack": "free_clear", "clear": True, "combo": combo.id, "view": port.start()}
