"""One preselected fight. The caller owns launch, team/stage review and cleanup."""

import time
from dataclasses import asdict, is_dataclass

from apps.combo_library import Battle, select
from ext_intf import FrameCapture, LaunchError
from ext_intf.control import Command, InputController
from ext_intf.feedback import validate_after
from visual_processing.demonstration import Trace

from .build import SUNBRINGER, evaluate
from .daily import installed


def patrol_combo(plan, party, version):
    return select(Battle("zzz", version, plan.stage, "60/单波", party, 1))


def run_one(profile, owner, model, plan, folder, *, battle=True, start=0):
    version = installed(profile)
    if profile.game != "zzz" or version != "3.4.0" or plan != SUNBRINGER:
        raise LaunchError("ACTION_DENIED", "未经验证的关卡或版本。")
    if not 0 <= start < 8 or (battle and start):
        raise ValueError("无效起点")
    before = receipt = None
    seq = 0
    deadline = time.monotonic() + 110
    with (
        InputController(profile, allow_elevation=True) as ctrl,
        FrameCapture(profile, fps=3) as cam,
    ):

        def wait(label, read, timeout=9):
            nonlocal seq, receipt, before
            end = min(deadline, time.monotonic() + timeout)
            trace = Trace(folder / f"{seq:02d}", "zzz", source="local", version="3.4.0")
            seq += 1
            prior = None
            while time.monotonic() < end:
                f = cam.read()
                w = f.window
                if (
                    (w.pid, w.hwnd, w.process_started) != owner
                    or w.client_size != (1920, 1080)
                    or w.window_mode != "fullscreen_like"
                    or w.monitor != "DISPLAY2"
                    or not f.input_ready
                    or not w.is_foreground
                ):
                    raise LaunchError("UNSAFE_WINDOW", "战斗窗口状态变化")
                if receipt:
                    validate_after(receipt, before, f)
                trace.record(f)
                value = read(f.pixels)
                if value and prior == value:
                    receipt = before = None
                    trace.append(
                        "verified",
                        scene=label,
                        facts=asdict(value) if is_dataclass(value) else value,
                    )
                    print(seq, label, flush=True)
                    return f, trace, value
                prior = value
            raise LaunchError("UNVERIFIED", label)

        def act(view, intent, key=None, xy=None):
            nonlocal before, receipt
            before, trace, _ = view
            if xy:
                x, y = xy
                command = Command.for_frame(
                    before, "click_element", (2 * x - 4, 2 * y - 4, 2 * x + 4, 2 * y + 4)
                )
            else:
                command = Command.for_frame(before, key)
            receipt = trace.send(ctrl, command, intent)

        def rewards(im):
            if model.cleared(im):
                return tuple(i for i in range(8) if model.gold(im, i))

        if battle:
            opening = wait("charged", model.party, 32)
            combo = patrol_combo(plan, opening[2], version)
            opening[1].append("combo", **combo.metadata())
            act(opening, "opening_attack", combo.steps[0][1])
        result = wait("cleared", rewards, 19)
        indices = result[2]
        if indices != tuple(range(len(indices))) or len(indices) == 8:
            raise LaunchError("UNVERIFIED", "掉落列表不完整")
        for i in indices:
            if i < start:
                continue
            act(result, f"inspect_{i}", xy=(692 + 63 * (i % 4), 245 + 80 * (i // 4)))
            detail = wait("detail", model.detail)
            disc = detail[2]
            fields = model.attributes(detail[0].pixels) if disc.lines == 4 else {}
            if fields:
                check = wait("verify_main", model.detail)
                if check[2] != disc or model.attributes(check[0].pixels) != fields:
                    raise LaunchError("UNVERIFIED", "主属性复核不一致")
                detail = check
            choice = evaluate(plan, disc, **fields)
            detail[1].append("policy", index=i, choice=choice, fields=fields)
            if choice != "discard":
                raise LaunchError("NEEDS_REVIEW", f"第 {i + 1} 件需要复核")
            act(detail, "discard", xy=(328, 429))
            marked = wait("discard_verified", model.detail)
            after = marked[2]
            if (
                after.mark != "discard"
                or after.series != disc.series
                or after.lines != disc.lines
                or (int(after.fingerprint, 16) ^ int(disc.fingerprint, 16)).bit_count() > 5
            ):
                raise LaunchError("UNVERIFIED", "物品或标记发生变化")
            act(marked, "back_to_rewards", "escape")
            result = wait("rewards", rewards)
            if result[2] != indices:
                raise LaunchError("UNVERIFIED", "掉落顺序需要复核")
        return indices
