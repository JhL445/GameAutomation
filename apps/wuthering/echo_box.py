"""Free WuWa activity supplement. A selection is never permission to use an item."""

import time

from apps.field_routine import Review
from ext_intf import FrameCapture
from ext_intf.control import Command, InputController
from ext_intf.feedback import validate_after
from visual_processing.demonstration import Trace
from visual_processing.games.menu_ocr import for_image
from visual_processing.games.wuthering_daily import echo_objective, tiers


def echo_gap(im, port):
    if not port.model.match(im, "PAGE") or port.reader.read(im).get("activity") != 90:
        return False
    if tiers(im, port.steps.pages["tier100_done"][2], 90) != (4, []):
        return False
    return echo_objective(im, for_image(im)) is not None


def terminal(im):
    lines = for_image(im)
    if lines.line("menu", (85, 24, 241, 99), ("light", 150)) != "终端":
        return None
    if lines.line("bag", (1622, 279, 1733, 366), ("light", 150)) == "背包":
        return "bag"
    # White double chevron on the terminal's first page.
    import cv2

    tile = im[495:550, 1803:1853, :3]
    return (
        "next"
        if cv2.countNonZero(cv2.inRange(tile, (175, 175, 175), (255, 255, 255))) > 175
        else None
    )


def category(im):
    lines = for_image(im)
    return lines.line("category", (93, 25, 169, 106), ("light", 150))


def inspect_card(im):
    """Selecting an inventory tile is read-only. Never infer use from its icon."""
    lines = for_image(im)
    return lines.line("item", (1314, 98, 1852, 176), ("light", 147)), lines.line(
        "type", (1316, 182, 1731, 246), ("light", 152)
    )


def last_tab(im):
    # The exclamation mark and the triangular tab below it must both be visible.
    import cv2

    for top in range(765, 815):
        crop = im[top : top + 61, 46:107, :3]
        icons = cv2.inRange(crop, (161, 151, 141), (255, 255, 255))
        if (
            cv2.countNonZero(icons) > 1550
            and icons[14:34, 28:32].mean() < 88
            and icons[14:34, 14:21].mean() > 190
        ):
            y = top + 30 + 135
            lower = im[y - 28 : y + 29, 45:108, :3]
            pixels = cv2.inRange(lower, (177, 165, 155), (255, 255, 255))
            if 600 < cv2.countNonZero(pixels) < 1950:
                return (38, y // 2)


def crate(im):
    # A silver lid, dark right face, gold left face and no set badge.
    # Only enables *inspecting* an item in the grid, never a Use command.
    hits = []
    for y in (134, 346, 558):
        for x in (176, 353, 530, 707, 884, 1061):
            tile = im[y : y + 140, x : x + 140, :3]
            left = tile[49:121, 6:48]
            if (
                (tile[14:62, 21:90].min(axis=2) > 213).sum() > 375
                and 85 < tile[66:91, 103:122].mean() < 145
                and (tile[91:136, 7:58].min(axis=2) > 180).sum() < 45
                and (left[:, :, 2] > left[:, :, 0] * 1.5).sum() > 550
            ):
                hits.append(((x + 73) // 2, (y + 85) // 2))
    return hits[0] if len(hits) == 1 else None


def stock(im):
    import re

    if category(im) != "特殊" or inspect_card(im) != ("未完型的声骸", "随机声骸道具"):
        return None
    lines = for_image(im)
    count = lines.line("num", (1320, 347, 1522, 410), ("light", 135))
    if (
        re.fullmatch("拥有[1-9][0-9]{0,3}", count)
        and lines.line("use", (1610, 961, 1761, 1023), ("dark", 95)) == "使用"
    ):
        return int(count[2:])


def single(im, n):
    lines = for_image(im)
    values = [
        lines.line(key, rect, ink, score=0.92)
        for key, rect, ink in (
            ("heading", (344, 181, 531, 239), ("dark", 112)),
            ("title", (839, 282, 1076, 343), ("dark", 147)),
            ("one", (842, 578, 1057, 627), ("dark", 120)),
            ("available", (1405, 621, 1452, 666), ("dark", 105)),
            ("action", (1269, 750, 1400, 812), ("light", 158)),
            ("cancel", (504, 750, 642, 812), ("light", 158)),
        )
    ]
    if type(n) is not int or n < 1:
        return False
    values[2] = values[2].replace("：", ":")
    return values == ["开启数量", "未完型的声骸", "使用数目:1", str(n), "确认", "取消"]


def decide(port, im, state, memory):
    if state == "task" and echo_gap(im, port):
        return "world", "escape", "echo_0/1_20"
    if state == "world" and port.model.match(im, "WORLD", 0.82):
        return "terminal", "escape", "world"
    if state in ("terminal", "bag"):
        prompt = terminal(im)
        if prompt == "next" and state == "terminal":
            return "bag", (906, 262), prompt
        if prompt == "bag":
            return "inventory", (837, 101), prompt
    if state == "inventory":
        title = category(im)
        if title in ("武器", "补给"):
            return "sidebar", "wu_bag_tabs_down", title
    if (
        state == "sidebar"
        and category(im) in ("资源", "素材", "武器", "补给")
        and (tab := last_tab(im))
    ):
        return "special", tab, "below_quest"
    if state == "special" and category(im) == "特殊" and (point := crate(im)):
        return "details", point, "inspect_unmarked_box"
    if state == "details" and not memory.get("before") and (n := stock(im)) and n > 1:
        return "quantity", (841, 495), n
    if state == "quantity" and not memory.get("used") and single(im, memory.get("before")):
        return "obtained", (665, 391), "one_random_echo"
    if state == "obtained" and memory.get("used"):
        lines = for_image(im)
        if (
            lines.line("title", (885, 237, 1031, 309), ("light", 157)) == "获得"
            and lines.line("dismiss", (845, 920, 1077, 994), ("light", 163)) == "点击空白处继续"
        ):
            return "debit", (479, 476), "one_echo_received"
    if state == "debit" and memory.get("used") and single(im, memory["before"] - 1):
        return "stock", (288, 391), "cancel_repeat"
    if state in ("debit", "stock") and memory.get("used") and stock(im) == memory["before"] - 1:
        return "leave", "escape", memory["before"] - 1
    if state == "leave" and terminal(im):
        return "outside", "escape", "terminal"
    if state in ("leave", "outside") and port.model.match(im, "WORLD", 0.82):
        return "book", None, "world"
    return None


def route(port, memory, save):
    """Each edge is enabled by fresh matching frames and has its own input trace."""
    with (
        FrameCapture(
            port.profile,
            reference_1080=True,
            shared=getattr(port, "advisor", None) is not None,
            fps=4,
        ) as cam,
        InputController(port.profile, allow_elevation=True) as ctrl,
    ):
        receipt = before = None
        for _ in range(21):
            state = memory["state"]
            path = port.path("echo_" + state)
            trace = Trace(path, "wuthering", source="local", version=port.model.version)
            node = "B1.echo." + state
            port.supervisor.context.update(
                phase=node,
                intent="obtain_echo",
                used=bool(memory.get("used")),
                before=memory.get("before"),
            )
            window = port.supervisor.window(node)
            last = None
            deadline = time.monotonic() + 7
            while True:
                f = cam.read()
                port._check(f)
                if not window.fresh(f):
                    continue
                if receipt:
                    validate_after(receipt, before, f)
                answer = decide(port, f.pixels, state, memory)
                if last is None or answer or time.monotonic() >= deadline:
                    trace.record(f)
                    port.menu_failure = dict(
                        trace=path.relative_to(port.folder).as_posix(),
                        node=node,
                        session_id=f.session_id,
                        frame_id=f.frame_id,
                        captured_ns=f.captured_ns,
                        previous_frame_id=last[1] if last and last[0] else None,
                    )
                    trace.append("prediction", decision=answer, **port.menu_failure)
                if (
                    answer
                    and last
                    and answer == last[0]
                    and last[1] + 1 == f.frame_id
                    and 0 < f.captured_ns - last[2] < 1_000_000_000
                ):
                    break
                last = (answer, f.frame_id, f.captured_ns)
                if time.monotonic() >= deadline:
                    if window.ask(
                        f,
                        "timeout",
                        scene="UNKNOWN",
                        expected={"DAILY"} if state == "task" else {"MENU"},
                        pending=bool(memory.get("used") and "after" not in memory),
                        targets={},
                        level="鸣潮每日补分，声骸任务。仅允许一个随机声骸盒，禁止自选、兑换或购买。当前节点 "
                        + state,
                        trace=trace,
                    ):
                        deadline = time.monotonic() + window.duration
                        last = None
                        continue
                    window.unresolved()
                    raise Review("echo_unverified_" + state)
            dest, move, evidence = answer
            print("echo", state, dest, evidence, flush=True)
            if move is None:
                return dest
            if isinstance(move, tuple):
                x, y = move
                cmd = Command.for_frame(
                    f, "click_element", (2 * x - 4, 2 * y - 4, 2 * x + 4, 2 * y + 4)
                )
            else:
                cmd = Command.for_frame(f, move)
            port._check(f)
            memory.update(sending=state)
            if state == "details":
                memory["before"] = evidence
            if state == "quantity":
                memory["used"] = True
            if dest == "leave":
                memory["after"] = evidence
            save()
            receipt = trace.send(ctrl, cmd, "echo_" + state)
            before = f
            memory.pop("sending")
            memory.update(state=dest)
            save()
            time.sleep(0.8)
    raise Review("echo_step_limit")


def obtain(port, memory, save):
    """Return to the guide after one inventory debit. Never retry an item action."""
    from apps.field_route import traverse

    from .agent import DAILY

    if (
        route(port, memory, save) != "book"
        or not memory.get("used")
        or memory.get("after") != memory["before"] - 1
    ):
        raise Review("echo_debit")
    port.menu_failure = None
    port.supervisor.context.update(phase="B1.daily", intent="verify_echo")
    traverse(
        port.profile,
        port.owner,
        port.model,
        DAILY,
        port.path("book"),
        guard=port.guard,
        supervisor=port.supervisor,
    )
    memory["state"] = "book"
    save()
    facts = port.start()
    if not (
        facts.get("scene") == "daily"
        and facts.get("activity") == 90
        and facts.get("claimed_tiers") == 4
        and facts.get("task_ready") is True
        and facts.get("ready_task") == "echo"
        and facts.get("echo_obtained") is True
    ):
        raise Review("echo_not_ready")
    return facts
