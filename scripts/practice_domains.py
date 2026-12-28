"""Run a finite queue of owned solo battles. Explicit --execute required."""

import argparse
import json
import time
import traceback
from contextlib import contextmanager
from datetime import datetime
from threading import Event
from uuid import uuid4

from apps.combo_library import HUMAN, demonstrated
from apps.domain_practice import Practice
from apps.growth import atomic
from apps.recovery import Supervisor
from apps.terra import live_advisor
from apps.wuthering.tacet import DEFAULT_MODE, MODES
from dataset_paths import DATASET, PROJECT
from ext_intf import Manager, WindowManager, load_profile
from ext_intf.windows import launch_lock
from scripts.daily_sweep import Live
from scripts.nte_daily import check_version
from scripts.run_field import installed


@contextmanager
def resume_patch(manager, prior, cancel):
    """Only a verified login update may transfer ownership to a new game window."""
    import psutil

    if manager.p.game != "wuthering" or not prior.isalnum() or len(prior) != 32:
        raise ValueError("invalid_patch_run")
    path = DATASET / "wuthering" / "practice" / prior / "review.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    event = state["incidents"][-1]
    decision = state["external_reviews"][-1]
    if not (
        state["node"] == "login"
        and state["budget"] == 0
        and state["pending"] is None
        and event["phase"] == "A2.entry"
        and event["reply_valid"]
        and event["delegation"]["operation"] == "click_element"
        and decision["scene"] == "UPDATE_RESTART"
        and decision["choice"] == "control"
        and decision["frame_id"] == event["frame"]["frame_id"]
        and decision["session_id"] == event["frame"]["session_id"]
    ):
        raise ValueError("unverified_patch")
    pid = manager.status()["pid"]
    proc = psutil.Process(pid)
    born = proc.create_time()
    parent = proc.parent()
    if not (
        abs(datetime.fromisoformat(event["ended_at"]).timestamp() - born) < 8
        and proc.exe().casefold() == str(manager.p.executable).casefold()
        and parent
        and parent.name().lower() == "wuthering waves.exe"
        and parent.create_time() <= datetime.fromisoformat(event["at"]).timestamp()
    ):
        raise ValueError("unverified_patch_process")
    try:
        deadline = time.monotonic() + 150
        while time.monotonic() < deadline and not cancel.is_set():
            if not proc.is_running() or manager.status().get("pid") != pid:
                raise ValueError("changed_patch_process")
            if manager.status()["state"] == "ON_TARGET":
                w = WindowManager(manager.p).get_info()
                if (w.pid, w.process_started) != (pid, born):
                    raise ValueError("unverified_patch_window")
                yield w
                return
            time.sleep(1)
        raise TimeoutError("patch_window_timeout")
    finally:
        if (
            proc.is_running()
            and manager.status().get("pid") == pid
            and psutil.Process(pid).create_time() == born
        ):
            manager.close(expected_pid=pid)


def run(
    key,
    cancel,
    started,
    prior=None,
    *,
    restore_first=False,
    tacet_mode=DEFAULT_MODE,
    rounds=1,
    nte_restore=False,
    steel_mode="baseline",
    tacet_field=None,
    seek_goal=None,
    domain=None,
    track_tree=False,
    track_souvenir=False,
    tree_offscreen=False,
    pullback=0,
):
    battle = HUMAN[key]
    game = battle.game
    profile = load_profile(game)
    folder = DATASET / game / "practice" / uuid4().hex
    version = check_version(profile) if game == "nte" else installed(profile)
    r = dict(
        game=game,
        version=version,
        package=version,
        mode="practice",
        stage=battle.stage,
        budget=0,
        pending=None,
        node="preflight",
        events=[],
        status="review",
        restore_first=bool(game == "wuthering" and restore_first),
    )
    if pullback:
        if (
            game != "genshin"
            or steel_mode != "macro"
            or not track_tree
            or tree_offscreen
            or tuple(domain or ()) not in (("weapon", "断钢", "IV"), ("artifact", "冬隙", "IV"))
            or type(pullback) is not int
            or not 1 <= pullback <= 5
        ):
            raise ValueError("invalid_pursuit_practice")
        r["pullback"] = pullback
    if tree_offscreen:
        if not (
            track_tree
            and game == "genshin"
            and steel_mode == "macro"
            and rounds == 1
            and domain
            and tuple(domain) == ("artifact", "冬隙", "IV")
        ):
            raise ValueError("invalid_tree_offscreen")
        r["tree_offscreen"] = True
    if game == "wuthering":
        r["tacet_mode"] = tacet_mode
        r["rounds"] = rounds
    if tacet_field is not None:
        from apps.wuthering.strategy import tacet_name

        if game != "wuthering" or not tacet_name(tacet_field) or rounds != 1:
            raise ValueError("invalid_tacet_practice")
        r.update(stage=tacet_field, tacet_field=tacet_field, spent=0)
    if seek_goal is not None:
        if not tacet_field or not seek_goal.strip():
            raise ValueError("missing_practice_target")
        r.update(seek_goal=seek_goal, reward_found=False, left_arena=False)
    if game == "genshin":
        if rounds not in (1, 2, 3) or steel_mode not in ("baseline", "macro"):
            raise ValueError("invalid_steel_practice")
        r.update(steel_mode=steel_mode, rounds=rounds, track_tree=track_tree)
        if domain:
            from apps.domain_practice import practice_domain

            r["practice_domain"] = domain
            _, r["stage"], _ = practice_domain(r)
        r.update(spent=0, payment_allowed=False)
    if track_souvenir and (game != "nte" or rounds != 1 or nte_restore):
        raise ValueError("invalid_souvenir_practice")
    cycles = game == "nte" and (rounds > 1 or track_souvenir)
    if cycles:
        if nte_restore or (not track_souvenir and rounds not in (2, 3)):
            raise ValueError("invalid_gallery_rounds")
        r.update(
            gallery_practice=True,
            rounds=rounds,
            clears=[],
            spent=0,
            track_souvenir=track_souvenir,
            payment_allowed=False,
        )
    if nte_restore:
        if game != "nte":
            raise ValueError("invalid_restore_game")
        r["nte_restore"] = True
    stop = PROJECT / "state" / game / "STOP"
    launch = Live(cancel, claude=True)
    manager = launch.manager = Manager(profile, advance_wuthering=True)
    begin = time.monotonic()

    def check():
        if stop.is_file() and stop.stat().st_mtime_ns >= started:
            cancel.set()
        launch.check()
        if time.monotonic() - begin > (
            900 if cycles or (game == "genshin" and rounds > 1) else 540
        ):
            raise TimeoutError("practice_limit")

    sup = Supervisor(game, owned=True, check=check)
    last = None

    def save():
        nonlocal last
        sup.archive(r)
        r["combat_stalls"] = sup.context.get("combat_stalls", 0)
        r["elapsed_s"] = round(time.monotonic() - begin, 2)
        atomic(folder / "review.json", r)
        if nte_restore or cycles:
            row = {k: r.get(k) for k in ("node", "scene", "action", "health", "restored")}
            row.update(reviews=len(sup.reviews), slots=r.get("party_hp", {}).get("slots"))
            if cycles:
                row.update(round=r.get("round"), clears=len(r["clears"]), balance=r.get("balance"))
            if row != last:
                print(json.dumps(row, ensure_ascii=False), flush=True)
                last = row

    def update(text):
        r["launch"] = text
        save()

    sup.on_change = save
    try:
        check()
        if version != battle.version or not demonstrated(battle):
            raise ValueError("missing_practice_combo")
        if not prior and manager.status()["state"] != "NOT_RUNNING":
            raise ValueError("preexisting_client")
        try:
            sup.advisor = live_advisor(game, claude=True, cancel=cancel)
        except Exception as exc:
            r["advisor_error"] = type(exc).__name__
        if track_tree and sup.advisor is None:
            raise ValueError("missing_genshin_advisor")
        if tacet_field:
            from apps.claude_transport import resident

            cfg = getattr(sup.advisor, "cfg", None)
            if not cfg or cfg.scope_game != game or resident(cfg) is None:
                raise ValueError("missing_wuthering_channel")
        r["node"] = "launch"
        scope = resume_patch(manager, prior, cancel) if prior else launch.owned(profile, update)
        with scope as window:
            job = Practice(profile, window, folder, sup, r, check, save)
            job.stage("login")
            result = getattr(job, game)()
            if track_tree and not (
                game == "genshin"
                and result == "CLEAR_EXIT"
                and len(r["clears"]) == rounds
                and all(c["reward_found"] for c in r["clears"])
                and r.get("reward_found")
                and not r.get("pending")
                and r["spent"] == r["budget"] == 0
            ):
                raise RuntimeError("unverified_free_tree_search")
            if tree_offscreen and not r.get("offscreen", {}).get("start_frame"):
                raise RuntimeError("unverified_tree_setup")
            if seek_goal and not (
                result == "CLEAR_EXIT"
                and r["reward_found"]
                and r["left_arena"]
                and r.get("target_choice") == tacet_field
                and r["spent"] == 0
            ):
                raise RuntimeError("unverified_free_reward_search")
            expected = ("GALLERY",) if nte_restore else ("CLEAR", "CLEAR_EXIT", "VICTORY", "LOOT")
            if cycles and (result != "CLEAR_EXIT" or len(r["clears"]) != rounds or r["spent"] != 0):
                raise RuntimeError("unverified_gallery_cycles")
            if result not in expected or r.get("pending"):
                raise RuntimeError("unverified_finish")
            r.update(status="passed", result=result, scene=result, node="done")
    except KeyboardInterrupt:
        cancel.set()
        r.update(status="stopped")
    except Exception as exc:
        r.update(
            status="review",
            error=str(exc)[:260],
            code=getattr(exc, "code", type(exc).__name__),
            diagnostic=traceback.format_exc()[-2200:],
        )
    finally:
        sup.finish()
        r["client"] = manager.status()["state"]
        save()
        print(
            json.dumps(
                {
                    **{
                        k: r.get(k)
                        for k in (
                            "game",
                            "node",
                            "scene",
                            "status",
                            "result",
                            "health",
                            "restored",
                            "client",
                            "elapsed_s",
                            "code",
                            "error",
                            "advisor_error",
                            "target_choice",
                            "reward_found",
                            "left_arena",
                            "spent",
                        )
                    },
                    "reviews": len(sup.reviews),
                    "path": str(folder),
                    "clears": r.get("clears", []),
                },
                ensure_ascii=False,
            ),
            flush=True,
        )
    return r


def main():
    names = {"wuthering": "tacet", "nte": "gallery", "genshin": "steel"}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true", required=True)
    parser.add_argument("--resume-patch")
    parser.add_argument("--restore-wuthering", action="store_true")
    parser.add_argument(
        "--nte-restore",
        action="store_true",
        help="Check party recovery and return to the NTE gallery book without entering",
    )
    parser.add_argument("--rounds", type=int, choices=(1, 2, 3), default=1)
    parser.add_argument("--tacet-mode", choices=MODES, default=DEFAULT_MODE)
    parser.add_argument("--tacet-field", help="One named WuWa field, no alternate target or reward")
    parser.add_argument(
        "--seek-goal",
        help="Check the named training goal's guide marker, approach reward and leave without F",
    )
    parser.add_argument(
        "--track-souvenir",
        action="store_true",
        help="Single gallery clear, leave at the souvenir prompt",
    )
    parser.add_argument(
        "--track-tree", action="store_true", help="Approach the tree, never interact or pay"
    )
    parser.add_argument(
        "--tree-offscreen",
        action="store_true",
        help="Only in winter IV practice, turn away before starting the normal search",
    )
    parser.add_argument(
        "--pullback",
        type=int,
        choices=range(1, 6),
        default=0,
        help="Practice only. Up to N short retreats before handing the opener to LA",
    )
    parser.add_argument("--steel-mode", choices=("baseline", "macro"), default="baseline")
    parser.add_argument(
        "--genshin-domain",
        nargs=3,
        metavar=("KIND", "NAME", "LEVEL"),
        help="Single verified Genshin domain, e.g. artifact 冬隙 IV",
    )
    parser.add_argument("games", nargs="+", choices=names)
    args = parser.parse_args()
    if args.seek_goal is not None and not (args.tacet_field and args.seek_goal.strip()):
        parser.error("--seek-goal requires --tacet-field and a training goal")
    if args.tacet_field is not None and (args.games != ["wuthering"] or args.rounds != 1):
        parser.error("--tacet-field requires a single WuWa practice round")
    if args.track_souvenir and (args.games != ["nte"] or args.rounds != 1 or args.nte_restore):
        parser.error("--track-souvenir requires one NTE practice")
    if args.nte_restore and args.games != ["nte"]:
        parser.error("--nte-restore runs only NTE")
    if args.steel_mode == "macro" and args.games != ["genshin"]:
        parser.error("Steel macros require a dedicated Genshin run")
    if args.pullback and (
        not args.track_tree
        or args.tree_offscreen
        or args.genshin_domain not in (["weapon", "断钢", "IV"], ["artifact", "冬隙", "IV"])
    ):
        parser.error("--pullback requires --track-tree in a supported IV domain")
    if args.tree_offscreen and (
        args.rounds != 1 or not args.track_tree or args.genshin_domain != ["artifact", "冬隙", "IV"]
    ):
        parser.error("--tree-offscreen requires --track-tree and --genshin-domain artifact 冬隙 IV")
    if args.track_tree and (args.games != ["genshin"] or args.steel_mode != "macro"):
        parser.error("--track-tree requires zero-resin Genshin macro practice")
    if args.genshin_domain and (args.games != ["genshin"] or args.steel_mode != "macro"):
        parser.error("Named domains require Genshin solo macro practice")
    if args.rounds > 1 and (len(args.games) != 1 or args.nte_restore):
        parser.error("Multiple free rounds require one game")
    if len(set(args.games)) != len(args.games):
        parser.error("Only one practice per game")
    cancel = Event()
    started = time.time_ns()
    with launch_lock("launcher.sweep"):
        for game in args.games:
            if cancel.is_set():
                break
            r = run(
                names[game],
                cancel,
                started,
                args.resume_patch if game == "wuthering" else None,
                restore_first=args.restore_wuthering,
                tacet_mode=args.tacet_mode,
                rounds=args.rounds,
                nte_restore=args.nte_restore,
                tacet_field=args.tacet_field,
                seek_goal=args.seek_goal,
                steel_mode=args.steel_mode,
                domain=args.genshin_domain,
                track_tree=args.track_tree,
                track_souvenir=args.track_souvenir,
                tree_offscreen=args.tree_offscreen,
                pullback=args.pullback,
            )
            if r["client"] != "NOT_RUNNING":
                break


if __name__ == "__main__":
    main()
