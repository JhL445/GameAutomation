"""One foreground solo trial from the selected level. No resin or daily journal."""

import argparse
import time
from uuid import uuid4

from apps.domain_practice import practice_domain
from apps.field_routine import Review
from apps.genshin.domain import Practice, Rotation, paired
from apps.genshin.vision_policy import SEEK
from apps.genshin.stability import interrupted_attack
from apps.genshin.live_daily import Session, combat_scene
from apps.growth import atomic
from dataset_paths import DATASET, PROJECT
from ext_intf import FrameCapture, WindowManager, load_profile
from ext_intf.control import FIELD_COMBAT, PULSED, Command, InputController
from ext_intf.windows import launch_lock
from scripts.run_field import installed
from visual_processing.games.genshin_domain import party_health, tree_panel


def practice_click(cue, phase, box):
    """The tree's 'use' row and every unverified confirmation are unreachable."""
    return bool(
        cue
        and cue.box
        and box == cue.box
        and (phase, cue.kind)
        in {("level", "SOLO"), ("team", "TEAM"), ("load", "LEY"), ("confirm", "UNCLAIMED_EXIT")}
    )


def offscreen_setup(model, pair, state):
    """Practice fixture only. Never give the approach controller a return route."""
    from visual_processing.games.genshin_domain import view_heading, stair_lights, distant_stairs
    from visual_processing.games.genshin_tree import prompt_onset

    if not all(model.after_clear(f.pixels) for f in pair):
        return "wait"
    if any(
        prompt_onset(model, f.pixels)
        or tree_panel(f.pixels)
        or any(
            model.match(f.pixels, k, t)
            for k, t in (
                ("EXIT", 0.60),
                ("ABORT", 0.72),
                ("LOOT", 0.85),
                ("RESIN", 0.78),
                ("TREE", 0.78),
            )
        )
        for f in pair
    ):
        return "wait"
    a, b = (view_heading(f.pixels) for f in pair)
    if a is None or b is None or abs((a - b + 180) % 360 - 180) > 6:
        return "wait"
    if min(a, 360 - a, b, 360 - b) >= 130 and all(
        stair_lights(f.pixels) is None and distant_stairs(f.pixels) is None for f in pair
    ):
        state.update(start_frame=pair[-1].frame_id, start_ns=pair[-1].captured_ns, heading=b)
        return "ready"
    if state.get("turns", 0) >= 9:
        raise Review("practice_setup_limit")
    return "field_right" if b < 180 else "field_left"


def can_pullback(report, model, pair, policy):
    """Isolated setup, not a path or a distance hint to the combat policy."""
    from visual_processing.games.genshin_domain import active_hp

    n = report.get("pullback")
    if (
        type(n) is not int
        or not 1 <= n <= 5
        or report.get("mode") != "practice"
        or not report.get("track_tree")
        or report.get("steel_mode") != "macro"
        or report.get("payment_allowed") is not False
        or report.get("budget") != 0
        or report.get("spent") != 0
        or report.get("pending")
        or not policy
        or tuple(report.get("practice_domain") or ())
        not in (("weapon", "断钢", "IV"), ("artifact", "冬隙", "IV"))
        or len(pair) != 2
        or pair[0].session_id != pair[1].session_id
        or pair[0].frame_id + 1 != pair[1].frame_id
        or not 0 < pair[1].captured_ns - pair[0].captured_ns <= 450_000_000
    ):
        return False
    for f in pair:
        hp = active_hp(f.pixels)
        if not hp or hp[0] < 0.55 * hp[1] or model.slot(f.pixels) != policy.combo.battle.opener:
            return False
    return True


def idle_count(misses, origin, phase, cleared, now, moves):
    """Do not charge the first tree search for combat or the victory animation."""
    if phase != origin:
        return 0
    if phase == "seek" and not moves and cleared is not None and 0 <= now - cleared < 6_000_000_000:
        return 0
    return misses + 1


def trial(s, cam, ctrl, *, seek):
    macro = s.r.get("steel_mode") == "macro"
    from apps.tracking import TrackingController
    from apps.genshin.tree_tracking import TreeRunner

    tracker = TrackingController("genshin")
    tree = TreeRunner(s.model, tracker, s.r) if seek else None
    if macro and (
        s.r.get("mode") != "practice"
        or s.r.get("budget") != 0
        or (
            seek
            and (
                not s.r.get("track_tree")
                or s.r.get("payment_allowed") is not False
                or s.r.get("spent") != 0
                or s.r.get("pending")
            )
        )
    ):
        raise Review("invalid_steel_practice")
    kind, target, level = practice_domain(s.r)
    setup = None
    if s.r.get("tree_offscreen"):
        if not (
            macro
            and seek
            and (kind, target, level) == ("artifact", "冬隙", "IV")
            and tree.pilot is not None
        ):
            raise Review("invalid_offscreen_setup")
        setup = s.r["offscreen"] = {"turns": 0}
    first = cleared = None
    remaining = s.r.get("pullback", 0)
    began = None
    deferred = roster_reads = 0
    policy = Practice(seek=seek)
    phase = "level"
    walks = misses = 0
    rotation = None
    for _ in range(240):
        pair = tree.observe(s, cam) if tree and phase == "seek" else s.pair(cam)
        f = pair[-1]
        trace = s.trace(phase)
        s.r.update(node=phase, frame_id=f.frame_id)
        trace.record(pair[0])
        trace.record(f)
        op = box = cue = None
        delay = 0.42
        origin = phase
        staging = retreat = False
        scene = combat_scene(s.model, pair)
        if rotation and phase in ("start", "combat"):
            scene = rotation.continue_contact(scene, s.model, pair, trace)
        if phase == "seek" and scene == "UNKNOWN":
            trace.append("seek_unknown", observations=s.model.seek_diagnostics(pair))
        if scene == "DOWN":
            raise Review("practice_down")
        if scene == "PAUSED":
            raise Review("practice_interrupted")
        if phase in ("level", "team", "load"):
            from apps.genshin.domain import entry_pair

            cue = entry_pair(pair, kind)
            expected = {"level": "SOLO", "team": "TEAM", "load": "LEY"}[phase]
            if cue and cue.kind == expected:
                if phase == "level":
                    from apps.combo_library import HUMAN

                    if cue.value != (target, level) or s.r["version"] != HUMAN["steel"].version:
                        raise Review("unverified_practice_domain")
                    s.r["domain"] = list(cue.value)
                    rotation = Rotation(s.r["version"], cue.value, practice=True, macro=macro)
                op, box = "click_element", cue.box
                phase = {"level": "team", "team": "load", "load": "start"}[phase]
                delay = 0.90
        else:
            if phase == "start":
                if not rotation.combo:
                    rotation.observe(pair)
                if rotation.checked and not rotation.combo:
                    # Recheck on fresh frames before the challenge begins.
                    # Identical OCR mistakes can occur on adjacent samples.
                    roster_reads += 1
                    trace.append("party_recheck", attempt=roster_reads, observed=rotation.roster)
                    if roster_reads >= 3 or scene == "FIGHT":
                        if not policy.attempts and scene in ("START", "UNKNOWN"):
                            from apps.genshin.practice_return import enabled, leave_before_start

                            if enabled(s.r):
                                leave_before_start(s, cam, ctrl)
                        raise Review("unverified_practice_combo")
                    s.after = f.captured_ns + 260_000_000
                    continue
                if scene == "START":
                    op = rotation.prepare(s.model, pair)
                    delay = 1.32 if op else 0.52
                    if not op and macro and rotation.policy:
                        hp = party_health(s.model, pair)
                        s.r["opener_hp"] = hp
                        trace.append("party_health", **hp)
                        if hp["status"] == "low":
                            raise Review("practice_low_hp")
                        if (
                            hp["status"] != "ok"
                            or hp["active"] != rotation.policy.combo.battle.opener
                        ):
                            misses += 1
                            if misses >= 6:
                                raise Review("unverified_practice_opener")
                            s.after = f.captured_ns + 220_000_000
                            continue
                if (
                    rotation.combo
                    and scene == "UNKNOWN"
                    and walks < 3
                    and all(
                        s.model.match(i.pixels, "INSIDE", 0.60)
                        and not s.model.after_clear(i.pixels)
                        and not s.model.match(i.pixels, "TIMER", 0.60)
                        for i in pair
                    )
                ):
                    walks += 1
                    op = "field_walk"
            if phase in ("seek", "leave", "confirm", "return"):
                if all(s.model.match(i.pixels, "LOOT", 0.85) for i in pair):
                    raise Review("unexpected_payment_screen")
                if phase == "seek" and scene == "CLEAR":
                    if setup is not None and "start_frame" not in setup:
                        result = offscreen_setup(s.model, pair, setup)
                        staging = result != "ready"
                        trace.append("offscreen_setup", result=result, frame_id=f.frame_id, **setup)
                        if result in ("field_left", "field_right"):
                            op = result
                    if not staging:
                        panel, move = tree.decide(
                            pair, policy.moves - policy.scans, s.r.get("domain"), trace
                        )
                        cue = panel or move
                    if cue and cue.kind == "IN_RANGE":
                        if setup is not None:
                            setup["recovery_s"] = round(
                                (f.captured_ns - setup["start_ns"]) / 1e9, 2
                            )
                        s.r.update(
                            reward_found=True,
                            tree_moves=policy.moves,
                            tree_scans=policy.scans,
                            seek_s=round((f.captured_ns - cleared) / 1e9, 2) if cleared else None,
                        )
                else:
                    cue = paired(pair, tree_panel)
                if phase == "return" and all(s.probe.match(i.pixels, "WORLD") for i in pair):
                    scene = "WORLD"
            if not op and (phase != "start" or rotation.combo):
                op, box = policy.advance(scene, cue)
                phase = policy.phase
                if op == "rotate" and scene == "FIGHT" and remaining:
                    if (
                        macro
                        and seek
                        and can_pullback(s.r, s.model, pair, rotation.policy)
                        and (began is None or f.captured_ns - began < 3_600_000_000)
                    ):
                        began = began or f.captured_ns
                        retreat = True
                        op, delay = "field_back", 0.06
                        trace.append("pullback", frame_id=f.frame_id, remaining=remaining)
                    else:
                        trace.append("pullback_stop", frame_id=f.frame_id)
                        remaining = 0
                if op == "rotate":
                    if began is not None:
                        s.r["setup_s"] = round((f.captured_ns - began) / 1e9, 2)
                        began = None
                    op, delay = rotation.tracked(s.model, pair, trace)
                    s.r["combo"] = rotation.combo
                    if rotation.pending:
                        trace.append(
                            "rotation",
                            combo=rotation.combo,
                            step=rotation.pending.index,
                            reason=rotation.pending.reason,
                            frame_id=f.frame_id,
                            observed_slots=[s.model.slot(i.pixels) for i in pair],
                            target_slot=rotation.steps[rotation.pending.index][0],
                            operation=op,
                        )
        trace.append(
            "practice",
            scene=scene,
            cue=cue.kind if cue else None,
            next_phase=phase,
            round=s.r.get("round", 1),
        )
        if scene == "CLEAR" and first is not None and cleared is None:
            cleared = f.captured_ns
            s.r["combat_s"] = round((cleared - first) / 1e9, 2)
        if phase == "done":
            s.r.update(node="done", stop="returned_without_claim")
            return
        if not op:
            # A high-rate camera should not exhaust the old menu/cutscene
            # observation budget four times faster.
            if macro:
                s.after = f.captured_ns + (220_000_000 if phase == "combat" else 400_000_000)
            misses = idle_count(misses, origin, phase, cleared, f.captured_ns, policy.moves)
            if phase == "seek":
                trace.append("seek_wait", consecutive=misses, initial_grace=not misses)
            if misses >= (48 if phase in ("load", "return") else 14):
                raise Review("unverified_practice_" + phase)
            continue
        misses = 0
        if op == "click_element":
            if not practice_click(cue, origin, box):
                raise Review("practice_input_blocked")
        elif op == "field_back":
            if not retreat or scene != "FIGHT" or not remaining:
                raise Review("practice_pullback_blocked")
        elif op in PULSED["genshin"]:
            if not macro or scene != "FIGHT" or not rotation.policy or not rotation.pending:
                raise Review("practice_combat_blocked")
        elif op in FIELD_COMBAT:
            if not rotation.combo or (
                scene != "FIGHT"
                and not (
                    scene == "START"
                    and rotation.policy
                    and op == f"field_{rotation.policy.combo.battle.opener}"
                )
            ):
                raise Review("practice_combat_blocked")
        elif op not in (
            "escape",
            "field_interact",
            "field_walk",
            "field_left",
            "field_right",
            "field_fine_left",
            "field_fine_right",
        ):
            raise Review("practice_input_blocked")
        if op == "field_interact" and origin != "start":
            raise Review("practice_interaction_blocked")
        s.guard()
        if op in PULSED["genshin"]:
            from apps.genshin.steel import send_segment

            slot = rotation.steps[rotation.pending.index][0]
            receipt = send_segment(
                s, cam, ctrl, trace, f, rotation.pending, slot, "practice." + origin
            )
            if receipt is None:
                if interrupted_attack(rotation, op, getattr(s, "interruption", None)):
                    s.after = time.perf_counter_ns() + 300_000_000
                    continue
                deferred += 1
                if deferred >= 3:
                    rotation.single_taps = True
                    trace.append("segment_fallback", reason="fresh_slot_missing")
                continue
        else:
            receipt = trace.send(ctrl, Command.for_frame(f, op, box), "practice." + origin)
        deferred = 0
        if receipt.state != "SENT":
            raise Review("practice_input_uncertain")
        if retreat:
            remaining -= 1
            s.r["pullbacks"] = s.r.get("pullbacks", 0) + 1
        correcting = (
            scene == "FIGHT" and rotation and rotation.target and rotation.target.operation == op
        )
        if op in FIELD_COMBAT or op in PULSED["genshin"] or correcting:
            if first is None and scene == "FIGHT":
                first = trace.basis.captured_ns
            rotation.sent(receipt.completed_ns)
        if origin == "seek" and op != "escape":
            delay = tracker.settle(op)
            if staging:
                # No search budget, direction or target survives the fixture.
                setup["turns"] += 1
            else:
                tree.completed(op, receipt.completed_ns)
            s.r.update(tree_moves=policy.moves, tree_scans=policy.scans)
        s.after = receipt.completed_ns + int(delay * 1e9)
        s.save()
    raise Review("practice_observation_limit")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--execute", action="store_true", help="Control the already open foreground game"
    )
    p.add_argument(
        "--combat-only", action="store_true", help="Leave on clear without seeking the tree"
    )
    args = p.parse_args()
    if not args.execute:
        print(
            "Preview only. Selected level -> solo -> verified party -> fight ->",
            "exit" if args.combat_only else "tree approach -> exit",
            "-> unclaimed confirmation -> world",
        )
        return
    started = time.time_ns()
    deadline = time.monotonic() + 160
    marker = PROJECT / "state" / "genshin" / "STOP"

    def guard():
        if time.monotonic() > deadline or (
            marker.exists() and marker.stat().st_mtime_ns >= started
        ):
            raise Review("practice_stopped")

    with launch_lock("genshin"):
        profile = load_profile("genshin")
        window = WindowManager(profile).get_info()
        owner = (window.pid, window.hwnd, window.process_started)
        folder = DATASET / "genshin" / "practice" / uuid4().hex
        report = {
            "game": "genshin",
            "mode": "practice",
            "version": installed(profile),
            "stop": "running",
            "payment_allowed": False,
        }

        def save():
            atomic(folder / "review.json", report)

        try:
            session = Session(profile, owner, folder, None, report, guard, save)
            with (
                FrameCapture(profile, reference_1080=True, fps=SEEK.fps, realtime=True) as cam,
                InputController(profile, allow_elevation=True) as ctrl,
            ):
                trial(session, cam, ctrl, seek=not args.combat_only)
        except BaseException as exc:
            report["stop"] = str(exc)[:100] or type(exc).__name__
            raise
        finally:
            save()
            print(report["stop"])


if __name__ == "__main__":
    main()
