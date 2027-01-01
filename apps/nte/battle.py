"""Closed-loop combat, then follow the souvenir marker. Never authorize payment here."""

import time
from dataclasses import dataclass, replace

from apps.combo_library import (
    HUMAN,
    NTE_ROTATIONS,
    NTE_TEAM,
    Battle,
    demonstrated,
    select,
)
from apps.human_rotation import Feedback
from apps.party import PartyState, TeamPlan
from apps.target_tracking import TargetTrackingController
from apps.tracking import rim_turn
from ext_intf import LaunchError

from .agent import VERSION
from .characters import CHARACTERS, TEAM_BUILDERS
from .city import CITY_AFTER


def direction(x, y=250):
    if x is None or not 0 <= x < 960:
        raise LaunchError("MARKER", "未确认纪念品位置")
    if y > 425:
        return "field_back"
    offset = x - 480
    if abs(offset) < 74:
        return "field_walk"
    return "field_" + ("fine_" if abs(offset) < 205 else "") + ("left" if offset < 0 else "right")


@dataclass
class SouvenirApproach:
    """The lower rim can mean behind, not necessarily close enough to back up."""

    last: tuple | None = None
    previous: str | None = None
    backed: bool = False
    sweep: str = "field_right"

    completed_ns: int | None = None

    def steer(self, marker, now_ns=None):
        if marker is None:
            # An obscured icon alone does not locate a reward behind us.
            return self.sweep
        action = direction(*marker)
        if action == "field_walk" and marker[1] >= 235:
            # Approaching a near marker, resample after 250 ms rather than
            # committing to another full 800 ms forward walk.
            return "nte_step"
        if action != "field_back":
            return action
        fresh = (now_ns is None and self.completed_ns is None) or (
            now_ns is not None
            and self.completed_ns is not None
            and 0 < now_ns - self.completed_ns <= 4_000_000_000
        )
        if (
            fresh
            and not self.backed
            and self.previous in ("field_walk", "nte_step")
            and self.last
            and abs(self.last[0] - 480) < 74
            and self.last[1] <= 350
            and abs(marker[0] - 480) <= 180
        ):
            return "field_back"
        return rim_turn(marker, self.last, self.previous, lower=426)

    def sent(self, action, marker, completed_ns=None):
        self.completed_ns = completed_ns
        self.last, self.previous = marker, action
        self.backed |= action == "field_back"
        if action in ("field_left", "field_fine_left", "field_right", "field_fine_right"):
            self.sweep = "field_left" if action.endswith("left") else "field_right"


def fitted_party(vision, pair, battle):
    """Verify both exposures. Reference IDs describe portraits, not current keys."""
    if (
        len(pair) != 2
        or battle.game != "nte"
        or battle.mode != "standard"
        or not all(vision.read(f.pixels) == "FIGHT" for f in pair)
    ):
        return None
    profiles = NTE_ROTATIONS.get(battle.slots)
    if not profiles:
        return None
    order = getattr(vision, "portrait_order", None)
    if order:
        first, last = (order(f.pixels) for f in pair)
        bank = (*battle.slots, *getattr(vision, "extra_portraits", {}))
        if (
            first is None
            or first != last
            or len(first) != len(battle.slots)
            or len(set(first)) != len(first)
            or any(not 0 <= n < len(bank) for n in first)
        ):
            return None
        battle = replace(battle, slots=tuple(bank[n] for n in first))
    elif not all(vision.team(f.pixels) for f in pair):
        return None
    spec = next((HUMAN[k] for k in profiles if HUMAN[k].stage == battle.stage), HUMAN[profiles[0]])
    source = demonstrated(spec)
    if not source:
        return None
    try:
        plan = TeamPlan.from_demo(source, CHARACTERS)
        build = TEAM_BUILDERS.get(frozenset(battle.slots))
        return (build(plan) if build else plan).bind(battle)
    except (KeyError, ValueError):
        return None


def fitted_rotation(vision, pair, battle):
    """Expose the compiled steps for the existing cross-game replay report."""
    party = fitted_party(vision, pair, battle)
    return party.combo if party else None


def reward_view(image, battle):
    """Read a reward page inside an already identified encounter, without spending."""
    from visual_processing.games.human_cues import matches
    from visual_processing.games.nte_growth import result_energy

    route = next(
        (
            key
            for key in ("gallery", "clock", "judge")
            if battle.game == "nte"
            and battle.stage == HUMAN[key].stage
            and battle.difficulty == HUMAN[key].difficulty
            and battle.mode == "standard"
            and sorted(battle.slots) == sorted(HUMAN[key].slots)
        ),
        None,
    )
    if not route:
        return None
    boss = route == "judge"
    if matches("nte", "boss_loot" if boss else "souvenir", image):
        return "BOSS_PROMPT" if boss else "LOOT", None
    if matches("nte", "boss_offer" if boss else "cassette_offer", image):
        return "BOSS_OFFER" if boss else "TAPE_OFFER", None
    if matches("nte", "again", image):
        return "RESULT", result_energy(image)


def active_pair(v, pair):
    def read(frame):
        slots = [n for n in range(1, 5) if v.active_slot(frame.pixels, n)]
        return slots[0] if len(slots) == 1 else None

    a, b = map(read, pair)
    return b if a == b else None


def paired_health(s):
    """Use only the current pair for an entry or repeat decision."""
    from visual_processing.games.nte_city import party_health

    party = getattr(s, "party_state", None)
    if (
        isinstance(party, PartyState)
        and party.health
        and party.health.get("session_id") == s.pair[-1].session_id
        and party.health.get("frames") == [f.frame_id for f in s.pair]
    ):
        return party.health
    return party_health(s.pair)


def observe_party(s, pair, *, health=None, world=False):
    """Refresh from accepted HUD pairs only. Never transfer a roster across entries."""
    from visual_processing.games.nte_city import party_health

    party = getattr(s, "party_state", None)
    if (
        not isinstance(party, PartyState)
        or (world and party.combo)
        or party.session_id not in (None, pair[-1].session_id)
    ):
        party = s.party_state = PartyState("nte", 4)
    if party.frame_id != pair[-1].frame_id:
        slot = active_pair(s.vision, pair) if hasattr(s.vision, "active_slot") else None
        if party.observe(pair[-1], slot, health if health is not None else party_health(pair)):
            s.state["party"] = party.snapshot()
    return party.active_slot


def play_fitted(s, combo, wait, *, mid_fight=False, party=None):
    """Scene changes cancel the rotation, including during a blocked swap."""
    if party is None:
        party = TeamPlan.from_demo(combo, CHARACTERS).bind(combo.battle)
    s.party_state = party
    combo = party.combo
    rotation = Feedback(combo)

    def observed_slot(_vision, pair):
        return observe_party(s, pair)

    special, swap = party.opening(s.state)
    targets = TargetTrackingController(
        "nte",
        mid_fight=mid_fight,
        entry_lane=combo.battle.stage == HUMAN["gallery"].stage,
        middle_bound=s.state.get("lock_binding", "middle") == "middle",
    )
    deadline = time.monotonic() + 85
    s.state.pop("rotation_issue", None)
    binding = combo.metadata()
    binding["source_version"] = party.source_version
    s.state.update(human_combo=combo.id, rotation_binding=binding, team_binding=binding)
    for _ in range(105):
        if time.monotonic() >= deadline:
            break
        slot = observe_party(s, s.pair)
        frame = s.pair[-1]
        move = rotation.propose(slot, frame.captured_ns)
        if not move:
            raise LaunchError("STALE_FRAME", "缺少新的战斗画面")
        eligible = (
            slot is not None
            and move.reason in ("combo", "rejoin")
            and move.operation not in ("field_1", "field_2", "field_3", "field_4")
            and (targets.started or slot == combo.battle.opener)
        )
        target = targets.paired(s.pair, scene="FIGHT", ready=eligible, planned=move.operation)
        if target.phase == "STOP":
            raise LaunchError("STALE_FRAME", "索敌帧不连续")
        s.state["combat_step"] = dict(
            index=move.index,
            slot=slot,
            reason=move.reason,
            frame=frame.frame_id,
            tracking=target.log(),
            **party.step(move.index),
        )
        if target.operation:
            intent = {"LOCK": "relock", "SEEK": "turn_target"}.get(target.phase)
            s.submit(
                intent or ("approach" if target.reason == "entry_lane" else "field_attack"),
                target.operation,
            )
            receipt = s.receipt
            if receipt is None or receipt.state != "SENT":
                raise LaunchError("SWITCH", "索敌动作回执不明")
            targets.sent(target, receipt.completed_ns)
            scene = s.observe(8)
        elif (
            eligible
            and swap
            and rotation.cursor == 0
            and slot == combo.battle.opener
            and s.guard
            and not s.state.get("pending")
            and special.ready(s.pair[-1].pixels)
        ):
            before = targets.last
            try:
                scene = special.run(s, observed_slot, deadline, targets=targets, opening=target)
                if scene == "FIGHT" and targets.last == before:
                    # No opener was sent. Resume the feedback loop on fresh
                    # evidence, without virtually consuming the first segment.
                    swap = 0
                    scene = s.observe(8)
                    if scene != "FIGHT":
                        return scene
                    continue
            except LaunchError as exc:
                if exc.code != "STALE_FRAME" or s.state.get("pending") or s.receipt:
                    raise
                # A stale prearmed burst cannot be replayed. Reacquire the HUD
                # and use the normal team rotation for the rest of this fight.
                s.state["opener_fallback"] = "STALE_FRAME"
                swap = 0
                scene = s.observe(8)
            rotation.cursor = swap
        else:
            s.submit(move.operation, move.operation)
            receipt = s.receipt
            if receipt is None or receipt.state != "SENT":
                raise LaunchError("SWITCH", "本次战斗动作回执不明")
            wait(move.delay)
            scene = s.observe(8)
            rotation.sent(move, receipt.completed_ns)
            targets.sent(target, receipt.completed_ns)
        if scene != "FIGHT":
            return scene
    raise LaunchError("COMBAT_LIMIT", "本场战斗未确认结束")


def fight(
    s,
    scene,
    stage,
    level,
    *,
    resume=False,
    retained_arena=False,
    wait=time.sleep,
    combat_only=False,
    stop_at_souvenir=False,
    on_scene=None,
):
    v = s.vision
    if not resume:
        continuing = (
            retained_arena
            and s.state.get("resumed_from")
            and s.state.get("gallery_step") == "arena"
            and s.state.get("node") == "combat"
            and not s.state.get("pending")
            and s.state.get("team_binding")
            and s.state.get("batch") == len(s.state.get("ledger", [])) + 1
        )
        if scene != "FIGHT" or (not continuing and not all(v.fresh(f.pixels) for f in s.pair)):
            raise LaunchError("NO_PARTY", "开场队伍或进度未确认")
        combo = getattr(v, "coin_trial", None) or getattr(v, "coin_combo", None)
        if combo is None:
            combo = select(
                Battle("nte", s.state.get("package") or VERSION, stage, level, NTE_TEAM, 1)
            )
        elif (stage, level) != (combo.battle.stage, combo.battle.difficulty) or (
            getattr(v, "coin_trial", None) and s.state.get("package") != combo.battle.version
        ):
            raise LaunchError("TRIAL_SCOPE", "关卡不匹配或试用连招超出授权")
        elif s.state.get("package"):
            combo = replace(combo, battle=replace(combo.battle, version=s.state["package"]))
        fitted = (
            fitted_party(v, s.pair, combo.battle)
            if getattr(s, "use_demonstrations", False) is True
            and not getattr(v, "coin_trial", None)
            else None
        )
        if (
            not fitted
            and combo.battle.slots in NTE_ROTATIONS
            and not getattr(v, "coin_trial", None)
            and getattr(s, "use_demonstrations", False) is True
        ):
            s.state.update(
                rotation_binding=None,
                human_combo=None,
                rotation_issue="unverified_party_or_profile",
            )
            raise LaunchError("NO_PARTY", "展馆双帧配队或连招未核实，需要复核，禁止套用旧一号位宏")
        if continuing and not fitted:
            raise LaunchError("NO_PARTY", "续战需双帧确认原四人编队和当前战斗")
        if fitted:
            scene = play_fitted(s, fitted.combo, wait, mid_fight=bool(continuing), party=fitted)
            steps = ()
        else:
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
    seek = SouvenirApproach()
    sweeps = 0
    reported = None
    from apps.state_watch import ActionProgress

    movement = ActionProgress()
    recoveries = 0
    from apps.executor_repair import RecoveryLane
    from apps.repair_sites import marker

    repair = RecoveryLane("nte")

    def audit(kind, **data):
        s.state.setdefault("executor_repairs", []).append(dict(kind=kind, **data))

    for step in range(23):
        if scene == "PAY" and resume and seek.previous is None:
            return scene
        # Each accepted scene came from Session.observe. Stop combat even when
        # the souvenir prompt appeared before we sampled the victory banner.
        if scene in ("VICTORY", "LOOT") and scene != reported:
            if on_scene:
                on_scene(scene)
            reported = scene
        if scene == "LOOT":
            if stage == "雕塑展馆" and hasattr(s, "state"):
                hp = paired_health(s)
                s.state.update(active_hp=hp["active"], party_hp=hp)
            if stop_at_souvenir:
                return scene
            s.submit("souvenir", "field_interact")
            return s.observe(expected=("PAY",))
        if scene != "VICTORY":
            raise LaunchError("NOT_WON", "未确认挑战成功 " + scene)
        # The VP pair already checked two distinct exposures and the 56px
        # drift limit. A fresh thumbnail-only query would lose L2 recoveries.
        bearing = None
        gate = getattr(s, "gate", None)
        if gate and gate.last and gate.last.scene == "VICTORY":
            if gate.last.frame.frame_id != s.pair[-1].frame_id or (
                gate.last.frame.session_id != s.pair[-1].session_id
            ):
                raise LaunchError("MARKER", "纪念品定位与当前画面不一致")
            if gate.last.evidence.get("search_only") is True and not gate.last.facts.get("marker"):
                if sweeps >= 10 and (recoveries >= 2 or not getattr(s, "supervisor", None)):
                    raise LaunchError("MARKER", "转动视角后仍无纪念品方向")
                sweeps += 1
            else:
                mx, my = gate.last.facts["marker"]
                bearing = mx // 2, my // 2
        else:
            x, y = [v.marker(f.pixels) for f in s.pair]
            if x is not None and y is not None and max(abs(a - b) for a, b in zip(x, y)) <= 28:
                bearing = y
            elif (
                x is None
                and y is None
                and stage != "硬币记"
                and seek.previous in ("field_walk", "nte_step")
            ):
                sweeps += 1
            else:
                raise LaunchError("MARKER", "未连续确认纪念品坐标")
        action = seek.steer(bearing, getattr(s.pair[0], "captured_ns", None))
        # Re-read the scene after a delegated move; never act on the old marker.
        if (
            getattr(s, "supervisor", None)
            and recoveries < 2
            and (movement.reversing(action) or sweeps >= 10 or step == 20)
        ):
            # Only repair a stuck camera. Never turn while fighting, on a
            # receipt, or after the souvenir prompt has already appeared.
            fix = None
            if (
                not repair.attempted
                and getattr(s.supervisor, "advisor", None)
                and not s.receipt
                and not s.state.get("pending")
                and step < 22
            ):
                xy = v.marker(s.pair[-1].pixels)
                if xy and repair.start(
                    s.supervisor.advisor,
                    s.pair[-1],
                    marker(xy, movement.actions),
                    prior=s.pair[0],
                    recent=[(op, "SENT") for op in movement.actions],
                    pending=False,
                    log=audit,
                ):
                    scene = s.observe(10, expected=CITY_AFTER["navigate"])
                    if scene != "VICTORY":
                        continue
                    fix = repair.pair(
                        s.pair,
                        [marker(v.marker(f.pixels), movement.actions) for f in s.pair],
                        pending=bool(s.receipt or s.state.get("pending")),
                        log=audit,
                    )
            recoveries += 1
            if not fix:
                scene = s.recover_stall("VICTORY", CITY_AFTER["navigate"], movement.actions)
            movement.clear()
            sweeps = 0
            seek.last = seek.previous = None
            if not fix:
                continue
            action = fix
            bearing = None  # delegated advice did not use the old pair
        s.submit("navigate", action)
        seek.sent(action, bearing, getattr(getattr(s, "receipt", None), "completed_ns", None))
        movement.sent(action, scene)
        wait(s.tracker.settle(action) if getattr(s, "tracker", None) else 0.36)
        scene = s.observe(10, expected=CITY_AFTER["navigate"])
    raise LaunchError("LIMIT", "寻找奖励超过预算")
