"""One foreground solo trial from the selected level. No resin or daily journal."""

import argparse
import time
from uuid import uuid4

from apps.domain_practice import practice_domain
from apps.field_routine import Review
from apps.genshin.domain import Practice, Rotation, approach, paired
from apps.genshin.live_daily import Session, combat_scene
from apps.growth import atomic
from dataset_paths import DATASET, PROJECT
from ext_intf import FrameCapture, WindowManager, load_profile
from ext_intf.control import FIELD_COMBAT, PULSED, Command, InputController
from ext_intf.windows import launch_lock
from scripts.run_field import installed
from visual_processing.games.genshin_domain import entry_screen, party_health, tree_panel


def practice_click(cue, phase, box):
    """The tree's 'use' row and every unverified confirmation are unreachable."""
    return bool(
        cue
        and cue.box
        and box == cue.box
        and (phase, cue.kind)
        in {("level", "SOLO"), ("team", "TEAM"), ("load", "LEY"), ("confirm", "UNCLAIMED_EXIT")}
    )


def trial(s, cam, ctrl, *, seek):
    macro = s.r.get("steel_mode") == "macro"
    if macro and (seek or s.r.get("mode") != "practice" or s.r.get("budget") != 0):
        raise Review("invalid_steel_practice")
    kind, target, level = practice_domain(s.r)
    first = cleared = None
    deferred = 0
    policy = Practice(seek=seek)
    phase = "level"
    walks = misses = 0
    rotation = None
    for _ in range(240):
        pair = s.pair(cam)
        f = pair[-1]
        trace = s.trace(phase)
        s.r.update(node=phase, frame_id=f.frame_id)
        trace.record(pair[0])
        trace.record(f)
        op = box = cue = None
        delay = 0.42
        origin = phase
        scene = combat_scene(s.model, pair)
        if scene == "DOWN":
            raise Review("practice_down")
        if scene == "PAUSED":
            raise Review("practice_interrupted")
        if phase in ("level", "team", "load"):
            cue = paired(pair, lambda im: entry_screen(im, kind))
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
                if not rotation.checked:
                    rotation.observe(pair)
                if rotation.checked and not rotation.combo:
                    raise Review("unverified_practice_combo")
                if scene == "START":
                    op = rotation.prepare(s.model, pair)
                    delay = 0.52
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
                cue = paired(pair, tree_panel)
                if phase == "return" and all(s.probe.match(i.pixels, "WORLD") for i in pair):
                    scene = "WORLD"
                if phase == "seek" and scene == "CLEAR" and not cue:
                    cue = approach(s.model, pair, policy.moves)
            if not op and (phase != "start" or rotation.combo):
                op, box = policy.advance(scene, cue)
                phase = policy.phase
                if op == "rotate":
                    op, delay = rotation.propose(s.model, pair)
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
            misses += 1
            if misses >= (48 if phase in ("load", "return") else 14):
                raise Review("unverified_practice_" + phase)
            continue
        misses = 0
        if op == "click_element":
            if not practice_click(cue, origin, box):
                raise Review("practice_input_blocked")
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
        s.guard()
        if op in PULSED["genshin"]:
            from apps.genshin.steel import send_segment

            slot = rotation.steps[rotation.pending.index][0]
            receipt = send_segment(
                s, cam, ctrl, trace, f, rotation.pending, slot, "practice." + origin
            )
            if receipt is None:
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
        if op in FIELD_COMBAT or op in PULSED["genshin"]:
            if first is None and scene == "FIGHT":
                first = trace.basis.captured_ns
            rotation.sent(receipt.completed_ns)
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
                FrameCapture(profile, reference_1080=True, fps=4) as cam,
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
