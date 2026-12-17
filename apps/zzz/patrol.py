"""One preselected fight. The caller owns launch, team/stage review and cleanup."""

import time
from contextlib import ExitStack
from dataclasses import asdict, is_dataclass

from apps.combo_library import Battle, select
from ext_intf.reference import model_view, target_matches
from ext_intf import FrameCapture, LaunchError
from ext_intf.control import Command, InputController
from ext_intf.feedback import validate_after
from visual_processing.demonstration import Trace

from .build import SUNBRINGER, evaluate
from .daily import installed


def same_detail(a, b):
    from visual_processing.games.zzz_patrol import Disc

    if isinstance(a, Disc) and isinstance(b, Disc):
        return (
            a.series == b.series
            and a.mark == b.mark
            and a.lines == b.lines
            and len(a.fingerprint) == len(b.fingerprint)
            and (int(a.fingerprint, 16) ^ int(b.fingerprint, 16)).bit_count() <= 5
        )
    return a == b


def patrol_combo(plan, party, version):
    return select(Battle("zzz", version, plan.stage, "60/单波", party, 1))


def run_one(
    profile,
    owner,
    model,
    plan,
    folder,
    *,
    battle=True,
    start=0,
    check=None,
    on_clear=None,
    on_item=None,
    capture=None,
    controller=None,
    preceding=None,
):
    version = installed(profile)
    if profile.game != "zzz" or version != "3.4.0" or plan != SUNBRINGER:
        raise LaunchError("ACTION_DENIED", "未经验证的关卡或版本。")
    if not 0 <= start < 8 or (battle and start):
        raise ValueError("无效起点")
    before, receipt = preceding if preceding else (None, None)
    seq = 0
    deadline = time.monotonic() + 110
    with ExitStack() as stack:
        ctrl = (
            controller
            if controller is not None
            else stack.enter_context(InputController(profile, allow_elevation=True))
        )
        cam = (
            capture
            if capture is not None
            else stack.enter_context(FrameCapture(profile, reference_1080=True, fps=4))
        )

        def wait(label, read, timeout=9):
            nonlocal seq, receipt, before
            end = min(deadline, time.monotonic() + timeout)
            trace = Trace(folder / f"{seq:02d}", "zzz", source="local", version="3.4.0")
            seq += 1
            prior = prior_frame = None
            unclear = 0
            while time.monotonic() < end:
                if check:
                    check()
                f = cam.read()
                w = f.window
                if (
                    (w.pid, w.hwnd, w.process_started) != owner
                    or not model_view(f)
                    or w.window_mode != "fullscreen_like"
                    or not target_matches(w, profile.monitor)
                    or not f.input_ready
                    or not w.is_foreground
                ):
                    raise LaunchError("UNSAFE_WINDOW", "战斗窗口状态变化")
                if receipt:
                    validate_after(receipt, before, f)
                trace.record(f)
                value = read(f.pixels)
                if (
                    value
                    and same_detail(value, prior)
                    and f.frame_id == prior_frame.frame_id + 1
                    and f.session_id == prior_frame.session_id
                    and 0 < f.captured_ns - prior_frame.captured_ns < 1_000_000_000
                ):
                    if check:
                        check()
                    if label == "cleared" and on_clear and on_clear(prior_frame, f) is False:
                        unclear += 1
                        trace.append("power_recheck", attempt=unclear)
                        if unclear >= 3:
                            raise LaunchError("UNVERIFIED_POWER", "连续三次未确认结算电量")
                        prior = prior_frame = None
                        continue
                    receipt = before = None
                    name = {
                        "charged": "DISC_CHARGED",
                        "cleared": "DISC_RESULT",
                        "rewards": "DISC_RESULT",
                    }.get(label, "DISC_DETAIL")
                    trace.append("prediction", scene=name, facts={"step": label})
                    trace.append(
                        "verified",
                        scene=label,
                        facts=asdict(value) if is_dataclass(value) else value,
                    )
                    print(seq, label, flush=True)
                    return f, trace, value
                prior, prior_frame = value, f
            raise LaunchError("UNVERIFIED", label)

        def act(view, intent, key=None, xy=None):
            nonlocal before, receipt
            before, trace, _ = view
            if xy:
                x, y = xy
                command = Command.for_frame(
                    before,
                    "click_element",
                    (2 * x - 4, 2 * y - 4, 2 * x + 4, 2 * y + 4),
                )
            else:
                command = Command.for_frame(before, key)
            if check:
                check()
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
                verified_view = wait("verify_main", model.detail)
                if (
                    not same_detail(verified_view[2], disc)
                    or model.attributes(verified_view[0].pixels) != fields
                ):
                    raise LaunchError("UNVERIFIED", "主属性复核不一致")
                detail = verified_view
            choice = evaluate(plan, disc, **fields)
            detail[1].append("policy", index=i, choice=choice, fields=fields)
            row = {
                "index": i + 1,
                "series": disc.series,
                "lines": disc.lines,
                "choice": choice,
                "verified": False,
            }
            if choice in ("discard", "lock"):
                # The unmarked template includes both icons and the action legend.
                # Never toggle a pre-existing mark or retry an uncertain change.
                if disc.mark != "new":
                    raise LaunchError("UNVERIFIED", "驱动盘已有标记")
                act(detail, choice, xy=(328, 429) if choice == "discard" else (363, 429))
                marked = wait(choice + "_verified", model.detail)
                after = marked[2]
                if (
                    after.mark != choice
                    or after.series != disc.series
                    or after.lines != disc.lines
                    or (int(after.fingerprint, 16) ^ int(disc.fingerprint, 16)).bit_count() > 5
                ):
                    raise LaunchError("UNVERIFIED", "物品或标记发生变化")
                row["verified"] = True
            else:
                row["choice"] = "review"
                marked = detail
            marked[1].append("item_result", **row)
            if on_item:
                on_item(row)
            act(marked, "back_to_rewards", "escape")
            result = wait("rewards", rewards)
            if result[2] != indices:
                raise LaunchError("UNVERIFIED", "掉落顺序需要复核")
        return indices
