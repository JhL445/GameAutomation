"""Bounded live detours for the reviewed WuWa client. No paid inputs here."""

from apps.field_routine import NotSent, Review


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


def dynamic_claim(port, action, before):
    """One verified free task or tier and its result. Never repeat on missing proof."""
    from ext_intf import FrameCapture
    from ext_intf.control import Command, InputController
    from visual_processing.games.wuthering_daily import CENTERS

    task = action == "claim_activity"
    if task:
        if not before.get("task_ready") or before.get("ready_task") not in (
            "liberation",
            "waveplate",
            "supply",
            "echo",
        ):
            raise NotSent("unverified_ready_task")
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
        view, frame, trace = port._observe(cam)
        if view != before:
            raise NotSent("daily_changed")
        port._check(frame)
        receipt = trace.send(ctrl, Command.for_frame(frame, "click_element", rect), action)
        view, frame, trace = port._observe(
            cam, receipt, frame, scope=None if task else "tier_popup"
        )
        if not task and view.get("label") == "tier_popup":
            port._check(frame)
            close = Command.for_frame(frame, "click_element", (882, 942, 1036, 968))
            receipt = trace.send(ctrl, close, "dismiss_daily_reward")
            view, _, _ = port._observe(cam, receipt, frame)
        # Routine independently checks the same context and advancing counter.
        return {"ack": action, "view": view}


def check_events(port, before):
    """Visit the event list on every fresh login, even without a red dot."""
    from ext_intf import FrameCapture
    from ext_intf.control import Command, InputController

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
        view, frame, trace = port._observe(cam)
        if view != before:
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

        move("escape", expected="wu_terminal")
        move("click_element", tuple(v * 2 for v in button))
        for index in range(8):
            if view["scene"] == "signin":
                return {"ack": "open_signin", "view": view}
            if view.get("label") == "events_unknown":
                break  # Confirmed list, unknown rotation. Only the reversible return is allowed.
            if view.get("label") != "wu_events":
                raise Review("unexpected_event_tab")
            if index == 7:
                break
            move("wu_events_down")
        # An unseen rotation is never labelled absent from a missing red dot.
        move("escape", expected="wu_terminal")
        move("escape")
        if view["scene"] != "world":
            raise Review("event_return_unverified")
        return {"ack": "open_signin", "view": view, "unavailable": True, "visited": True}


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
