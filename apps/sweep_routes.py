"""Reviewed transitions between the launch, daily and farming entry points."""

from __future__ import annotations

import time

from ext_intf.reference import model_view, target_matches
from ext_intf import FrameCapture, LaunchError
from ext_intf.control import Command, InputController
from ext_intf.feedback import validate_after
from visual_processing.games.field import SampleTemplates as Templates
from visual_processing.inspection import emit, enabled

# All rectangles refer to 960x540; buttons use client pixels at 1920x1080.
LOGIN = {
    "genshin": ("b03", (449, 500, 512, 520), (898, 17, 935, 53), (896, 414, 930, 464)),
    "wuthering": (
        "b06",
        (444, 499, 516, 518),
        (389, 398, 571, 431),
        (890, 194, 930, 246),
    ),
}
MOVES = {
    "genshin": (960, 1022),
    "blessing": (958, 855),
    "welkin_receipt": (960, 946),
    "wuthering": (960, 1012),
    "monthly_card": (960, 958),
    "monthly_received": (960, 956),
    "DONE": (1168, 180),
    "TRAINING": (306, 488),
    "MATERIAL": (1472, 478),
    "RANDOM_3": (550, 1026),
    "FIXED_4": (550, 1030),
}
TRAINING = {
    "DONE": ("b04", (453, 69, 535, 107), (552, 66, 616, 107), (330, 123, 819, 167)),
    "TRAINING": (
        "b05",
        (549, 66, 620, 108),
        (113, 162, 260, 218),
        (126, 223, 237, 262),
    ),
    "MATERIAL": (
        "b06",
        (85, 219, 213, 275),
        (262, 177, 354, 213),
        (670, 222, 797, 251),
    ),
}


PRESETS = {
    "RANDOM_3": (
        "b11",
        (242, 23, 315, 54),
        (46, 366, 179, 405),
        (65, 89, 172, 287),
        (245, 89, 353, 287),
        (410, 89, 514, 287),
        (615, 185, 680, 240),
        (774, 185, 836, 240),
        (235, 498, 313, 531),
    ),
    "FIXED_4": (
        "b70",
        (46, 366, 179, 405),
        (65, 89, 172, 287),
        (245, 89, 353, 287),
        (410, 89, 514, 287),
        (589, 100, 689, 280),
        (762, 101, 857, 287),
        (235, 498, 313, 531),
    ),
}


def _waiting_for_login(game, entry, receipt):
    """Only the submitted enter-world click may wait through a capture stall."""
    return bool(
        game in ("genshin", "wuthering")
        and entry
        and receipt
        and entry.sent == {game}
        and receipt.state == "SENT"
    )


def travel(profile, owner, identify, route, check, *, timeout=120, toggled=None, entry=None):
    """Never click through a transition, or click the same step twice."""
    game = profile.game
    seen = set()
    frame = name = None
    previous = receipt = before = None
    focused = False
    focus_retries = 0
    post_login_timeouts = 0
    until = time.monotonic() + timeout
    update_gate = None
    if game == "wuthering" and entry:
        from apps.wuthering.supervision import GIFT_REVIEW_SECONDS
        from apps.wuthering.update import UpdateGate

        update_gate = UpdateGate(entry)
        if entry.pending:
            until = min(until, time.monotonic() + GIFT_REVIEW_SECONDS)
    with (
        FrameCapture(profile, reference_1080=True, shared=entry is not None, fps=4) as cam,
        InputController(profile, allow_elevation=True) as ctrl,
    ):
        while True:
            check()
            if entry and not entry.review.attempted:
                entry.review.enable(ctrl, trace=entry.trace)
            if time.monotonic() >= until:
                if entry and entry.recover(frame, name, "timeout"):
                    until = time.monotonic() + entry.review.duration
                    previous = None
                    continue
                if entry:
                    entry.review.unresolved()
                break
            try:
                frame = cam.read()
            except LaunchError as exc:
                if (
                    exc.code == "DISPLAY_RECOVERING"
                    and post_login_timeouts
                    and _waiting_for_login(game, entry, receipt)
                ):
                    # A timed-out capture starts DisplaySafety's cooldown. Keep
                    # the login receipt, and wait for fresh, validated frames.
                    previous = frame = name = None
                    entry.run.clear()
                    time.sleep(0.15)
                    continue
                if (
                    exc.code == "FRAME_TIMEOUT"
                    and post_login_timeouts < 4
                    and _waiting_for_login(game, entry, receipt)
                ):
                    # Shader loading can stop WGC after successful login.
                    # Keep the receipt barrier, break any partial pair and
                    # never use a pre-stall frame for recovery or a new click.
                    post_login_timeouts += 1
                    previous = frame = name = None
                    entry.run.clear()
                    if entry.trace:
                        entry.trace.append(
                            "login_capture_wait",
                            count=post_login_timeouts,
                            basis_frame_id=receipt.frame_id,
                        )
                    continue
                if (
                    exc.code not in ("FRAME_TIMEOUT", "DISPLAY_RECOVERING", "WINDOW_MOVING")
                    or receipt
                ):
                    raise
                previous = None
                continue
            if not frame.input_ready and not receipt:
                previous = None
                continue
            if (
                not frame.input_ready
                and post_login_timeouts
                and _waiting_for_login(game, entry, receipt)
            ):
                previous = frame = name = None
                entry.run.clear()
                continue
            w = frame.window
            if (
                not frame.input_ready
                or frame.origin != "WGC"
                or w.game != game
                or (w.pid, w.hwnd, w.process_started) != owner
                or not model_view(frame)
                or not target_matches(w, profile.monitor)
                or w.window_mode != "fullscreen_like"
            ):
                raise LaunchError("UNSAFE_WINDOW", "窗口、焦点或显示器发生变化")
            if receipt:
                validate_after(receipt, before, frame)
                # A2.gift can start looking earlier. Two fresh matching frames
                # are still mandatory, and this never shortens login loading.
                settle = 250_000_000 if update_gate and entry.pending else 750_000_000
                if frame.captured_ns - receipt.completed_ns < settle:
                    continue
            if update_gate and entry.sent == {"wuthering"} and w.is_foreground:
                from apps.wuthering.update import SERVER, confirm_maintenance, maintenance_window
                from datetime import datetime
                from visual_processing.games.wuthering_entry import maintenance_prompt

                notice = maintenance_prompt(frame.pixels)
                if notice and maintenance_window(notice[0], datetime.now(SERVER)):
                    if not entry.trace or not entry.owner.advisor:
                        raise LaunchError("MAINTENANCE", "鸣潮正在维护，暂停连接")
                    end = confirm_maintenance(cam, ctrl, entry.owner, entry.trace, owner, check)
                    raise LaunchError("MAINTENANCE", f"公告已关闭，维护预计至 {end.isoformat()}")
            if update_gate and not receipt and not entry.sent:
                waiting = update_gate.check(frame, ctrl, check)
                if waiting:
                    previous = name = None
                    if waiting == "extend":
                        until = time.monotonic() + 185
                    elif waiting == "stalled":
                        entry.recover(frame, None, "timeout")
                        entry.review.unresolved()
                        raise LaunchError("ENTRY_REVIEW", "资源下载进度长时间未增长")
                    if update_gate.active:
                        time.sleep(0.75)
                    continue
            name = identify(frame) if entry else identify(frame.pixels)
            if update_gate and name in (
                "PRACTICE_FIGHT",
                "PRACTICE_DEFEAT",
                "PRACTICE_REVIVE",
                "PRACTICE_CHEST",
                "UNCLAIMED",
            ):
                if not w.is_foreground or not entry.review.admit(frame):
                    previous = None
                    continue
                entry.capture(frame, name)
                if (
                    previous
                    and previous[0] == name
                    and previous[1] + 1 == frame.frame_id
                    and 0 < frame.captured_ns - previous[2] < 1_300_000_000
                ):
                    return name
                previous = name, frame.frame_id, frame.captured_ns
                continue
            if (
                game == "genshin"
                and entry
                and not name
                and w.is_foreground
                and "welkin_receipt" not in entry.sent
            ):
                from visual_processing.games.genshin_menu import welkin_receipt
                from visual_processing.games.menu_ocr import for_image

                if welkin_receipt(for_image(frame.pixels)):
                    name = "welkin_receipt"
            if game == "genshin" and entry and hasattr(entry, "resolve"):
                name = entry.resolve(frame, name)
            if entry and w.is_foreground:
                if not entry.review.fresh(frame):
                    continue
                from visual_processing.games.menu_ocr import interruption

                signal = interruption(frame.pixels)
                pause = entry.review.interruption.observe(
                    frame,
                    signal,
                    startup=entry.startup,
                    pending=entry.pending,
                    expected=entry.expected,
                    trace=entry.trace,
                )
                if pause:
                    entry.run.clear()
                    if pause == "stop":
                        raise LaunchError("ENTRY_REVIEW", signal)
                    if pause == "extend":
                        until = time.monotonic() + entry.review.duration
                    if entry.review.interruption.sequence.count in (1, 2) or pause == "extend":
                        entry.capture(frame, signal)
                    continue
                # Only a zero-budget solo practice session can install
                # this state handler. A new receipt resets the frame barrier.
                arena = getattr(entry, "practice_return", None) if game == "genshin" else None
                if arena and not name and not entry.pending and not entry.review.attempted:
                    sent = arena.offer(frame, ctrl)
                    if sent == "pair":
                        continue
                    if sent:
                        receipt, before, previous = sent, frame, None
                        entry.arm("world")
                        until = time.monotonic() + 35
                        continue
                outcome = entry.observe(frame, name)
                if outcome == "finish":
                    entry.capture(frame, "WORLD")
                    from apps.learning import CURRENT

                    journal = CURRENT.get()
                    if (
                        journal
                        and journal.game == game
                        and not journal.replay
                        and entry.owner.owned
                        and not getattr(journal, "inbox_started", False)
                    ):
                        from apps.daily_extras import Visit

                        journal.inbox_started = True

                        def inbox_frame():
                            current = cam.read()
                            return current, identify(current)

                        details = entry.owner.context.setdefault("daily_inbox", {})
                        inbox = Visit(
                            game,
                            inbox_frame,
                            ctrl,
                            entry.owner.advisor,
                            check,
                            details,
                            lambda: None,
                            frame,
                        )
                        inbox.visit("mail")
                        if inbox.handoff:
                            # A deferred monthly panel may arrive after leaving the mailbox.
                            # Only the login SM can verify and acknowledge it, on new frames.
                            entry.arm("A2.monthly")
                            until = time.monotonic() + entry.review.duration
                            previous = receipt = before = None
                            continue
                    return
                if outcome == "wait":
                    continue
                if outcome != "send":
                    if (outcome == "conflict" or game == "genshin") and entry.recover(
                        frame, name, outcome
                    ):
                        until = time.monotonic() + entry.review.duration
                        continue
                    entry.review.unresolved()
                    raise LaunchError("ENTRY_REVIEW", outcome)
            if not name or name in seen:
                previous = None
                continue
            if not w.is_foreground:
                if focused or receipt:
                    raise LaunchError("NOT_FOREGROUND", "游戏失去焦点")
                if game in ("wuthering", "genshin") and name == game:
                    if (
                        not previous
                        or previous[0] != name
                        or previous[1] + 1 != frame.frame_id
                        or not 0 < frame.captured_ns - previous[2] < 1_000_000_000
                    ):
                        previous = name, frame.frame_id, frame.captured_ns
                        continue
                try:
                    if name == game and game == "genshin":
                        ctrl.activate_genshin_entry(frame)
                    elif name == game and game == "wuthering":
                        ctrl.activate_wu_entry(frame)
                    else:
                        ctrl.request_foreground(frame, via_helper=True)
                except LaunchError as exc:
                    if (
                        exc.code != "NOT_FOREGROUND"
                        or game not in ("genshin", "wuthering")
                        or focus_retries >= 3
                        or seen
                    ):
                        raise
                    focus_retries += 1
                    previous = None
                    time.sleep(0.4)
                    continue
                focused = True
                previous = None
                continue
            if not entry and (
                not previous
                or previous[0] != name
                or previous[1] + 1 != frame.frame_id
                or not 0 < frame.captured_ns - previous[2] < 1_000_000_000
            ):
                previous = name, frame.frame_id, frame.captured_ns
                continue
            if enabled():
                emit("bridge", frame, scene=name)
            if name == route[-1]:
                return
            optional_gift = game == "genshin" and name == "blessing" and (focused or game in seen)
            if (
                not entry
                and not optional_gift
                and (len(seen) >= len(route) or name != route[len(seen)])
            ):
                raise LaunchError("UNEXPECTED_PAGE", "未核实页面顺序")
            x, y = MOVES[name]
            check()
            cmd = Command.for_frame(frame, "click_element", (x - 4, y - 4, x + 4, y + 4))
            emit("step", frame, info={"intent": name}, command=cmd)
            if entry:
                entry.capture(frame, entry.scene(name))
            receipt = (
                entry.trace.send(ctrl, cmd, name)
                if entry and entry.trace
                else ctrl.perform(frame, cmd)
            )
            if enabled():
                from dataclasses import asdict

                emit("receipt", data=asdict(receipt))
            if name == "RANDOM_3" and toggled:
                toggled()
            if entry:
                entry.sent_once(name)
                delay = timeout if entry.startup else 24
                if update_gate and entry.pending:
                    delay = GIFT_REVIEW_SECONDS
                until = time.monotonic() + delay
            seen.add(name)
            previous = None
            before = frame
    if entry:
        raise LaunchError("ROUTE_TIMEOUT", entry.review.node)
    raise LaunchError("ROUTE_TIMEOUT", f"未确认页面 {route[len(seen)]}")


def login(port, check):
    game = port.game
    from scripts.run_field import TRACES

    model = Templates(
        TRACES / game / "field-calibration",
        game,
        getattr(port.model, "calibration_version", port.model.version),
        {game: LOGIN[game]},
    )
    if game == "genshin":
        from visual_processing import WindowsOCR
        from visual_processing.games.genshin import blessing_prompt, entry_prompt

        ocr = WindowsOCR()

    def identify(source):
        im = source.pixels
        if game == "wuthering":
            label = asyncio.run(login_prompt(source, port.steps, vp, pending=entry.pending))
            if label:
                return label
            if check_practice and not entry.pending and unclaimed(port.model, im):
                return "UNCLAIMED"
            if getattr(port, "practice", False) is True:
                # A client restarted inside an instance can bypass the city.
                # This route only admits observations, never an action.
                from visual_processing.games.wuthering_menu import defeat, revive_prompt
                from visual_processing.games.menu_ocr import for_image
                from apps.wuthering.tacet import stranded_form

                if unclaimed(port.model, im):
                    return "PRACTICE_CHEST"
                if stranded_form(port.model, im) or (
                    port.model.arena(im) == "tacet" and port.model.read(im)[0] == "FIGHT"
                ):
                    return "PRACTICE_FIGHT"
                if defeat(for_image(im)):
                    return "PRACTICE_DEFEAT"
                if revive_prompt(im):
                    return "PRACTICE_REVIVE"
        if port.reader.scene(im) == "world":
            return "WORLD"
        if model.match(im, game, 0.83):
            return game
        if game == "wuthering":
            from visual_processing.games.wuthering_entry import connect

            if connect(im):
                return game
        if game == "genshin":
            if entry_prompt(im, ocr, model.templates[game]):
                return game
            if blessing_prompt(im, ocr):
                return "blessing"
        return None

    from apps.recovery import Supervisor
    from visual_processing.demonstration import Trace

    if game == "wuthering":
        import asyncio
        from apps.wuthering.supervision import Entry, login_prompt
        from visual_processing import VisualProcessor

        vp = VisualProcessor()
    else:
        from apps.genshin.supervision import Entry

    def evidence():
        return Trace(port.path("entry"), game, source="local", version=port.model.version)

    supervisor = getattr(port, "supervisor", None) or Supervisor(game, check=check)
    entry = Entry(supervisor, evidence)
    if game == "wuthering":
        from apps.wuthering.tacet import unclaimed
        from apps.wuthering.tacet_daily import unfinished_practice, leave_practice

        if getattr(port, "resume_gift", False) is True:
            port.resume_gift = False
            entry.sent.update(("wuthering", "monthly_card"))
            entry.arm("A2.gift")
        check_practice = (
            supervisor.owned
            and getattr(port, "practice", False) is not True
            and unfinished_practice()
        )
    result = travel(
        port.profile,
        port.owner,
        identify,
        (game, "WORLD"),
        check,
        timeout=120 if game == "wuthering" else 180,
        entry=entry,
    )
    if game == "wuthering" and result == "UNCLAIMED":
        leave_practice(port, supervisor, check)
        return "WORLD"
    return result


def training(profile, owner, root, version, check, *, toggled=None):
    from visual_processing.weights import MODELS

    from visual_processing.games.zzz_simulator import SimulatorVision

    regions = TRAINING | PRESETS if toggled else TRAINING
    menus = Templates(root / "hia-calibration", "zzz", version, regions)
    model = SimulatorVision.load(MODELS / "zzz/team.npz")

    def identify(im):
        matches = [k for k in TRAINING if menus.match(im, k)]
        if len(matches) == 1:
            return matches[0]
        if toggled and menus.match(im, "RANDOM_3", 0.92):
            return "RANDOM_3"
        scene = model.read(im)
        if scene == "CHECK_POWER":
            raise LaunchError("CHECK_POWER", "电量不足或未核实")
        return scene if scene == "EXP_4" else None

    sequence = (*TRAINING, "RANDOM_3", "EXP_4") if toggled else (*TRAINING, "EXP_4")
    travel(profile, owner, identify, sequence, check, timeout=50, toggled=toggled)


def restore_preset(profile, owner, root, version, check):
    """Restore only a verified prior random mode, never edit cards or spend energy."""
    menus = Templates(root / "hia-calibration", "zzz", version, PRESETS)

    def identify(im):
        matches = [key for key in PRESETS if menus.match(im, key, 0.9)]
        return matches[0] if len(matches) == 1 else None

    travel(profile, owner, identify, ("FIXED_4", "RANDOM_3"), check, timeout=6)
