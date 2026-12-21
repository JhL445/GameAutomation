"""Closed-loop combat, then follow the souvenir marker. Never authorize payment here."""

import time

from apps.combo_library import NTE_TEAM, Battle, select
from ext_intf import LaunchError

from .agent import VERSION


def direction(x, y=250):
    if x is None or not 0 <= x < 960:
        raise LaunchError("MARKER", "未确认纪念品位置")
    if y > 425:
        return "field_back"
    offset = x - 480
    if abs(offset) < 74:
        return "field_walk"
    return "field_" + ("fine_" if abs(offset) < 205 else "") + ("left" if offset < 0 else "right")


def fight(
    s,
    scene,
    stage,
    level,
    *,
    resume=False,
    wait=time.sleep,
    combat_only=False,
    on_scene=None,
):
    v = s.vision
    if not resume:
        if scene != "FIGHT" or not all(v.fresh(f.pixels) for f in s.pair):
            raise LaunchError("NO_PARTY", "开场队伍或进度未确认")
        combo = getattr(v, "coin_trial", None) or getattr(v, "coin_combo", None)
        if combo is None:
            combo = select(Battle("nte", VERSION, stage, level, NTE_TEAM, 1))
        elif (stage, level, s.state.get("package")) != (
            combo.battle.stage,
            combo.battle.difficulty,
            combo.battle.version,
        ):
            raise LaunchError("TRIAL_SCOPE", "试用连招仅限原关卡和版本")
        s.submit("opener", "field_1")
        scene = s.observe(10, active=1)
        if scene != "FIGHT" or not all(
            v.team(f.pixels) and v.active_slot(f.pixels, 1) for f in s.pair
        ):
            raise LaunchError("NO_PARTY", "开场编队变化")
        steps = [("field_walk", 0.12)] * 4 + list(combo.steps) * (2 if stage == "硬币记" else 1)
        for index, (action, delay) in enumerate(steps):
            if (
                scene == "FIGHT"
                and stage == "小心鸽子"
                and index == 20
                and all(v.facing_curtain(f.pixels) for f in s.pair)
            ):
                for turn in ["field_right"] * 6 + ["field_walk"] * 2:
                    if scene != "FIGHT":
                        break
                    s.submit("reorient", turn)
                    wait(0.2)
                    scene = s.observe(10)
            if scene != "FIGHT":
                break
            s.submit(action, action)
            wait(delay)
            scene = s.observe(10, active=2 if action == "field_2" else None)
            if (
                action == "field_2"
                and scene == "FIGHT"
                and not all(v.active_slot(f.pixels, 2) for f in s.pair)
            ):
                raise LaunchError("SWITCH", "未确认二号位上场")
    if combat_only:
        return scene
    backed = False
    previous = None
    reported = None
    for _ in range(23):
        if scene == "PAY" and resume and previous is None:
            return scene
        # Each accepted scene came from Session.observe. Stop combat even when
        # the souvenir prompt appeared before we sampled the victory banner.
        if scene in ("VICTORY", "LOOT") and scene != reported:
            if on_scene:
                on_scene(scene)
            reported = scene
        if scene == "LOOT":
            s.submit("souvenir", "field_interact")
            return s.observe(expected=("PAY",))
        if scene != "VICTORY":
            raise LaunchError("NOT_WON", "未确认挑战成功 " + scene)
        # The VP pair already checked two distinct exposures and the 56px
        # drift limit. A fresh thumbnail-only query would lose L2 recoveries.
        gate = getattr(s, "gate", None)
        if gate and gate.last and gate.last.scene == "VICTORY":
            if gate.last.frame.frame_id != s.pair[-1].frame_id or (
                gate.last.frame.session_id != s.pair[-1].session_id
            ):
                raise LaunchError("MARKER", "纪念品定位与当前画面不一致")
            mx, my = gate.last.facts["marker"]
            action = direction(mx // 2, my // 2)
        else:
            x, y = [v.marker(f.pixels) for f in s.pair]
            if x is not None and y is not None and max(abs(a - b) for a, b in zip(x, y)) <= 28:
                action = direction(*y)
            elif (
                not backed
                and previous == "field_walk"
                and stage != "硬币记"
                and x is None
                and y is None
            ):
                backed = True
                action = "field_back"
            else:
                raise LaunchError("MARKER", "未连续确认纪念品坐标")
        previous = action
        s.submit("navigate", action)
        wait(0.36)
        scene = s.observe(10)
    raise LaunchError("LIMIT", "寻找奖励超过预算")
