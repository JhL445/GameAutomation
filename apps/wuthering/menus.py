"""Bounded live detours for the reviewed WuWa client. No paid inputs here."""

from apps.field_routine import NotSent, Review


def check_events(port, before):
    """Visit the event list on every fresh login, even without a red dot."""
    from ext_intf import FrameCapture
    from ext_intf.control import Command, InputController

    pages = port.steps.pages
    button = (457, 83, 496, 125)
    if not {"wu_terminal", "wu_events"} <= pages.keys() or button not in pages["wu_terminal"][2]:
        return {"ack": "open_signin", "view": before, "unavailable": True}

    with (
        FrameCapture(port.profile, reference_1080=True, fps=4) as cam,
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
            view, frame, trace = port._observe(cam, receipt, frame, expected)

        move("escape", expected="wu_terminal")
        move("click_element", tuple(v * 2 for v in button))
        for index in range(8):
            if view["scene"] == "signin":
                return {"ack": "open_signin", "view": view}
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
        return {"ack": "open_signin", "view": view, "unavailable": True}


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
