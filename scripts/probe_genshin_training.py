"""Read the current training plan. Does not enter a domain or run commissions."""

import argparse
import itertools
import json
import time
from contextlib import contextmanager, nullcontext
from pathlib import Path
from threading import Event
from uuid import uuid4

from apps.claude_control import Binding, ClaudeControl
from apps.genshin.growth import VERSION, TrainingStore
from apps.genshin.supervision import Entry
from apps.growth import atomic
from apps.recovery import Supervisor
from apps.sweep_routes import travel
from apps.terra_context import preflight
from dataset_paths import DATASET
from ext_intf import FrameCapture, LaunchError, Manager, load_profile
from ext_intf.control import Command, InputController
from ext_intf.feedback import validate_after
from ext_intf.reference import model_view, target_matches
from ext_intf.windows import launch_lock
from scripts.daily_sweep import Live
from scripts.probe_genshin_handbook import HandbookProbe
from scripts.run_field import installed
from visual_processing.demonstration import Trace
from visual_processing.games.genshin import Genshin
from visual_processing.games.genshin_training import observe, snapshot
from visual_processing.games.training import Training

ROOT = DATASET / "genshin"
STATE = Path(__file__).resolve().parents[1] / "state" / "genshin"


def detail_route(selected):
    """Reuse the initial detail pair if the guide already opened the weapon tab."""
    if selected not in ("WEAPON", "TALENT", "ARTIFACT", "LEVEL"):
        raise ValueError("unknown training tab")
    artifact = (1410, 263)
    tail = [("ARTIFACT", (1703, 263)), ("TALENT", (823, 263)), ("LEVEL", None)]
    if selected == "WEAPON":
        return artifact, tail
    return (1109, 263), [("WEAPON", artifact), *tail]


def inspect(profile, owner, probe, anchors, report, directory, guard):
    # Each command can only access a read-only menu, after two distinct frames.
    steps = [
        ("WORLD", "escape"),
        ("PAIMON", (666, 550)),
        ("LIST", (1738, 242)),
        ("DETAIL", None),
    ]
    receipt = before = None
    with (
        FrameCapture(profile, reference_1080=True, fps=2, shared=True) as camera,
        InputController(profile, allow_elevation=True) as ctrl,
    ):
        for key, action in steps:
            node = key
            report["node"] = node
            trace = Trace(directory / node, "genshin", source="local", version=report["version"])
            previous = last = None
            until = time.monotonic() + 11
            while time.monotonic() < until:
                guard()
                f = camera.read()
                w = f.window
                if (
                    not f.input_ready
                    or f.origin != "WGC"
                    or not w.is_foreground
                    or w.game != "genshin"
                    or (w.pid, w.hwnd, w.process_started) != owner
                    or not model_view(f)
                    or not target_matches(w, profile.monitor)
                    or w.window_mode != "fullscreen_like"
                ):
                    raise LaunchError("UNSAFE_WINDOW", "原神窗口发生变化")
                if receipt:
                    validate_after(receipt, before, f)
                    if f.captured_ns - receipt.completed_ns < 1_050_000_000:
                        continue
                if key == "SOURCE":
                    # This final step only records evidence for external interpretation.
                    # Reject unchanging frames where no tooltip has appeared.
                    import cv2
                    import numpy as np

                    rect = np.s_[285:990, 655:1690, :3]
                    delta = cv2.absdiff(f.pixels[rect], before.pixels[rect])
                    match = {"panel_changed": True} if np.mean(delta > 30) > 0.05 else None
                else:
                    match = observe(f.pixels, key, probe, anchors, report.get("target"))
                if (
                    not match
                    or not previous
                    or last != match
                    or previous.frame_id + 1 != f.frame_id
                    or not 0 < f.captured_ns - previous.captured_ns < 950_000_000
                ):
                    previous, last = f, match
                    continue
                trace.record(previous)
                trace.record(f)
                trace.append("verified", node=key, level="L3", facts=match)
                report["verified"][node] = match
                if key == "LIST":
                    report["target"] = match["name"]
                if key == "DETAIL":
                    action, remaining = detail_route(match["selected"])
                    steps.extend(remaining)
                if key == "LEVEL" and match.get("check_item"):
                    # Only view the shortage item's tooltip. No teleport, upgrade or claim.
                    action = (742, 491)
                    steps.append(("SOURCE", None))
                if action is None:
                    from apps.terra import decision_window

                    return f, decision_window(f)
                if action == "escape":
                    command = Command.for_frame(f, "escape")
                else:
                    x, y = action
                    command = Command.for_frame(f, "click_element", (x - 4, y - 4, x + 4, y + 4))
                guard()
                receipt = trace.send(ctrl, command, key)
                before = f
                break
            else:
                if previous:
                    trace.record(previous)
                trace.append("blocked", node=key, last=last)
                raise LaunchError("UNVERIFIED", key)


def handoff(
    binding,
    folder,
    facts,
    options,
    *,
    mode="live",
    cancel=None,
    frame=None,
    frames=None,
    supplement=False,
):
    """Ask only for preferences among observed names. No controls or account fields."""
    from apps.claude_cli import full_access, invoke
    from apps.claude_brief import research_rules
    from apps.claude_control import _public
    from apps.claude_transport import exchange
    from apps.terra_context import context

    from apps.gear_advice import artifacts
    from apps.farm_advice import instructions, valid_advice

    farm = artifacts(facts)
    brief = context("genshin", "plan", {})
    if supplement:
        if (
            not full_access(binding)
            or len(options["artifact"]) != 1
            or options["weapon"]
            or options["talent"]
        ):
            raise ValueError("expected one research-only domain")
        farm["lookup"] = True
    # Replays can measure a late model response without authorizing late live input.
    timeout = 88 if farm["stages"] else 55
    if supplement:
        timeout = 75 if mode == "replay" else 35
    req = {"id": uuid4().hex, "expires": time.time() + timeout}
    choices = {}
    for w, weapon in enumerate(options["weapon"] or [None], 1):
        prefix = f"w{w}" if weapon else ""
        for i, talent in enumerate(options["talent"] or [None], 1):
            for j, artifact in enumerate(options["artifact"] or [None], 1):
                choices[f"{prefix}t{i}a{j}"] = {
                    "weapon": weapon,
                    "talent": talent,
                    "artifact": artifact,
                }
    text = (
        "你是唯一的原神 Ext Agent。只处理培养选本，无游戏输入权限。"
        + (research_rules("training") if full_access(binding) else "不调用工具。")
        + (
            "仅补本次已核实秘境的规则。"
            if supplement
            else "仅使用本次提升指南首位目标和候选，忽略历史会话中的其他角色、游戏及旧策略。"
            "按武器 > 天赋 > 圣遗物选组合。武器和天赋都要求有材料缺口且当天确认开放，限时开放不能证明可进。"
        )
        + "只输出单行 JSON，ref 原样回显，scene 填 TRAINING_PLAN，choice 填 choices 中的键或 defer，"
        "reason 简述优先与备选的原因，不要承诺场次、开放日期或执行结果。"
    )
    payload = {
        "game": "genshin",
        "mode": mode,
        "scope": "advice_only",
        "ref": req["id"][:12],
        "limits": brief["limits"],
        "guidance": brief["guidance"],
        "facts": _public(facts),
        "choices": choices,
    }
    if farm["stages"]:
        payload["farm"] = farm
        text += instructions(farm)
    data = {
        "type": "user",
        "message": {
            "role": "user",
            "content": [{"type": "text", "text": text + json.dumps(payload, ensure_ascii=False)}],
        },
    }
    req.update(game="genshin", mode=mode, kind="training", training=payload)
    evidence = {}
    record = {}
    if frames is not None and frame is None:
        raise ValueError("Missing training trigger")
    if frame is not None:
        from base64 import b64encode
        from hashlib import sha256

        from apps.terra import decision_window, planning_preview

        image = planning_preview("genshin", mode, frame)
        req["preview_sha256"] = sha256(image).hexdigest()
        evidence["image"] = image
        if frames is not None or getattr(frame, "frames", None) is not None:
            evidence.update(recapture=(frame, decision_window(frame, frames)), record=record)
        data["message"]["content"].append(
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": "image/png",
                    "data": b64encode(image).decode("ascii"),
                },
            }
        )
    if supplement and mode == "replay":
        # Retain a correlation key even when no usable reply gets back to the LA.
        atomic(
            folder / "request.json",
            dict(
                mode=mode,
                game="genshin",
                kind="training",
                ref="GA-CH-" + req["id"][:12].upper(),
                timeout_s=timeout,
                expires=req["expires"],
            ),
        )
    answer, stats = exchange(
        binding,
        req,
        (json.dumps(data, ensure_ascii=False) + "\n").encode(),
        invoke,
        cancel=cancel,
        **evidence,
    )
    if (
        time.time() >= req["expires"]
        or (cancel and cancel.is_set())
        or answer["scene"] != "TRAINING_PLAN"
        or answer["choice"] not in choices
        or not isinstance(answer["reason"], str)
    ):
        raise ValueError("unverified plan")
    result = {
        "name": facts["name"],
        **choices[answer["choice"]],
        "reason": answer["reason"][: 1024 if supplement else 400],
    }
    if "advice" in answer:
        if not valid_advice(dict(payload, kind="training"), answer["choice"], answer["advice"]):
            raise ValueError("invalid artifact screening")
        result["artifacts"] = answer["advice"]["artifacts"]
    if "guide_revision" in stats:
        record.update(
            guide_revision=stats["guide_revision"], guide_refreshed=stats["guide_refreshed"]
        )
    atomic(
        folder / "preference.json",
        {
            **record,
            "response": result,
            "request": req["id"],
            "latency_ms": stats["cli_wall_ms"],
            "transport": stats.get("transport", "cli"),
            "session_verified": stats.get("session_verified", False),
            "channel_ref": stats.get("channel_ref"),
            "frame_read": stats.get("frame_read", False),
        },
    )
    return result


def start_preference(store, advisor, folder):
    """Read the previous verified build during login. Never share history or account IDs."""
    from concurrent.futures import ThreadPoolExecutor
    from apps.genshin.growth import candidates, signature

    if (
        not isinstance(advisor, ClaudeControl)
        or advisor.bound_game != "genshin"
        or advisor.mode != "live"
    ):
        return None
    state = store.view()
    old = state.get("snapshot", {})
    if (
        state.get("refresh", {}).get("status") != "verified"
        or old.get("source") != "training_plan"
        or old.get("selected_position") != 1
        or old.get("badge") != "培养中"
    ):
        return None
    fields = (
        "source",
        "name",
        "selected_position",
        "badge",
        "level",
        "observed",
        "weapon",
        "talent",
        "artifact",
        "ascension",
        "material",
    )
    facts = {k: old[k] for k in fields if k in old}
    try:
        options = candidates(facts)
        key = signature(facts)
    except (KeyError, TypeError, ValueError):
        return None
    if not options["artifact"]:
        return None
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        future = pool.submit(
            handoff, advisor.cfg, folder, facts, options, mode=advisor.mode, cancel=advisor.cancel
        )
        return key, options, future
    finally:
        pool.shutdown(wait=False)


def update_training(folder, report, store, advisor, evidence=None, *, preference=None):
    facts = snapshot(folder, report)
    callback = None
    if (
        isinstance(advisor, ClaudeControl)
        and advisor.bound_game == "genshin"
        and advisor.mode == "live"
    ):

        def callback(data, choices):
            if preference is not None:
                from apps.genshin.growth import signature

                key, options, future = preference
                if key == signature(data) and options == choices:
                    return future.result()
                # A new build must not accept a late answer from the old one.
                if not future.cancel():
                    from concurrent.futures import wait

                    wait([future])
            images = {"frame": evidence[0], "frames": evidence[1]} if evidence else {}
            return handoff(
                advisor.cfg,
                folder,
                data,
                choices,
                mode=advisor.mode,
                cancel=advisor.cancel,
                **images,
            )

    result = store.save(
        facts, advisor=callback, refresh=bool(callback and facts.get("artifact", {}).get("sets"))
    )
    report["recommendation"] = result["suggestion"]
    report["source"] = result["origin"]
    return result


@contextmanager
def preserve_failure(worker, supervisor):
    """Propagate an unresolved outcome before the launch owner cleans up."""
    try:
        yield
    except Exception:
        if supervisor.owned and supervisor.disposition not in ("restart", "abort"):
            worker.hold_owned = True
        raise


def run(
    *,
    account="local",
    worker=None,
    advisor=None,
    existing=None,
    check=None,
    update=print,
):
    preflight("genshin")
    worker = worker or Live(Event(), record=True)
    profile = load_profile("genshin")
    worker.manager = Manager(profile)
    if installed(profile) != VERSION or (
        not existing and worker.manager.status()["state"] != "NOT_RUNNING"
    ):
        raise ValueError("Unexpected version or existing game")
    # Consult the account-specific file before starting the client.
    store = TrainingStore(STATE, account)
    old = store.view().get("snapshot", {})
    supervisor = Supervisor("genshin", advisor, owned=existing is None, check=worker.check)
    model = Genshin()
    model.load_entry(ROOT / "field-calibration")
    if "LOGIN" not in model.templates:
        raise ValueError("Verified local login anchors are required")
    probe = HandbookProbe(VERSION, model)
    anchors = Training()
    folder = ROOT / "calibration" / ("training-" + uuid4().hex)
    folder.mkdir(parents=True)
    serial = itertools.count()

    def guard():
        worker.check()
        if check:
            check()
        if (folder / "STOP").exists() or installed(profile) != VERSION:
            worker.cancel.set()
            raise LaunchError("CANCELLED", "停止培养检查")

    def trace():
        return Trace(folder / f"entry-{next(serial)}", "genshin", source="local", version=VERSION)

    report = {
        "version": VERSION,
        "node": "launch",
        "verified": {},
        "scope": "training_only",
        "resin_budget": 0,
        "previous": old.get("name"),
    }
    start = time.monotonic()
    try:
        guard()
        with (
            nullcontext(existing) if existing is not None else worker.owned(profile, update) as w,
            preserve_failure(worker, supervisor),
        ):
            owner = (w.pid, w.hwnd, w.process_started)
            report.update(node="login", owner=owner)
            if existing is None:
                travel(
                    profile,
                    owner,
                    probe.identify,
                    ("genshin", "WORLD"),
                    guard,
                    timeout=170,
                    entry=Entry(supervisor, trace),
                )
            update("原神 · 读取提升指南首位培养目标")
            evidence = inspect(profile, owner, probe, anchors, report, folder, guard)
            report["login"] = "world_confirmed"
            report["node"] = "done"
            guard()
            result = update_training(folder, report, store, advisor, evidence)
            update(
                "原神 · " + result["name"] + " · " + (result["suggestion"]["stage"] or "选本待确认")
            )
            return result
    except Exception as exc:
        report["error"] = str(exc)
        store.failed(report["node"] + " / " + getattr(exc, "code", type(exc).__name__))
        raise
    finally:
        supervisor.archive(report)
        report["elapsed"] = round(time.monotonic() - start, 2)
        report["reviews"] = len(advisor.records) if advisor else 0
        atomic(folder / "review.json", report)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--execute", action="store_true", required=True)
    cli.add_argument("--account", default="local")
    cli.add_argument(
        "--claude",
        action="store_true",
        help="仅在策略变化或缺少方案时调用已绑定的会话选本，另可复核登录异常",
    )
    cli.add_argument("--launcher", action="store_true", help=argparse.SUPPRESS)
    args = cli.parse_args()
    cancel = Event()
    if args.launcher:
        from threading import Thread

        from apps.launcher_pipe import watch_launcher

        Thread(target=watch_launcher, args=(cancel,), daemon=True).start()
    with launch_lock("launcher.sweep"):
        advisor = None
        if args.claude:
            advisor = ClaudeControl(
                Binding.load("genshin", "live"), "live", "genshin", cancel=cancel
            )
        run(account=args.account, advisor=advisor, worker=Live(cancel, record=True))
