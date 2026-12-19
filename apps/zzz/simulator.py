"""One HIA material run, starting at the prepared preset. No automatic retry."""

from ext_intf.reference import model_view, target_matches
from dataset_paths import DATASET
import json
import time
from contextlib import ExitStack
from dataclasses import asdict

from apps import combo_data, combo_library
from apps.combo_data import CLEANUP, ROTATION, TEAM_STEPS  # noqa: F401  (legacy imports)
from ext_intf import FrameCapture, LaunchError
from ext_intf.control import Command, InputController
from ext_intf.feedback import validate_after
from visual_processing.demonstration import Trace
from visual_processing.games.zzz_simulator import (
    SimulatorVision,
    read_rewards,
    ultimate_ready,
)

from .daily import STATE, installed
from .strategy import EXPERIENCE, history_rows, record_run, resolve


def validate(label, action):
    if label == "YIXUAN":
        return action == ["zzz_hold_attack", None]
    limits = {
        "EXP_4": (1650, 1008, 1820, 1048),
        "YIXUAN_TEAM": (1650, 1008, 1820, 1048),
        "MATERIAL_CLEAR": (1590, 1008, 1800, 1048),
    }
    if label not in limits or len(action) != 2 or action[0] != "click_element":
        return False
    box = action[1]
    if not isinstance(box, list) or len(box) != 4 or not all(type(v) is int for v in box):
        return False
    l, t, r, b = limits[label]
    return l <= box[0] < box[2] <= r and t <= box[1] < box[3] <= b


class Policy:
    def __init__(self, rules, opener=(), rotation=False):
        self.rotation = rotation
        self.delay = 0
        self.opener = tuple(opener)
        if self.opener not in ((), ("zzz_ultimate", "zzz_hold_dodge")):
            raise ValueError("unsupported opener")
        self.used_q = False
        self.rules = rules
        self.phase = "EXP_4"
        self.attacks = 0
        self.combo = None

    def bind(self, version, party):
        if self.phase != "YIXUAN_TEAM" or self.combo is not None:
            raise ValueError("expected a verified HIA team page")
        self.combo = combo_library.hia(version, party, self.rotation)
        return self.combo

    @property
    def steps(self):
        if self.combo:
            return self.combo.steps
        # Compatibility for pre-library training and isolated policy tests.
        if self.rotation:
            return combo_data.TEAM_STEPS
        return combo_data.SOLO if self.opener else combo_data.HOLD

    @property
    def limit(self):
        return len(self.steps)

    def decide(self, label):
        if label != self.phase and not (
            self.phase == "YIXUAN" and self.attacks and label == "MATERIAL_CLEAR"
        ):
            return None
        if label == "YIXUAN" and self.attacks >= self.limit:
            return None
        action = self.rules.get(label)
        return action if action and validate(label, action) else None

    def next_action(self, label, q):
        if label not in ("YIXUAN", "FUFU", "LUCIA"):
            return self.decide(label)
        if self.phase != "YIXUAN" or self.attacks >= self.limit:
            return None
        if (self.combo or self.rotation) and self.attacks < self.limit:
            role, key, _ = self.steps[self.attacks]
            if role != label:
                return None
            if not self.attacks and q is False:
                if self.combo:
                    raise LaunchError("NEEDS_CALIBRATION", "无终结技的独立打法尚未验证")
                return self.decide(label)
            if self.attacks < 2 and q is not (self.attacks == 0):
                return None
            return [key, None]
        return self.combat(q) if label == "YIXUAN" else None

    def combat(self, q):
        normal = self.decide("YIXUAN")
        if not normal or not self.opener:
            return normal
        if self.attacks == 0:
            if q is None:
                return None
            if q:
                return [self.opener[0], None]
        if self.attacks == 1 and self.used_q:
            if q is not False:
                return None
            return [self.opener[1], None]
        return normal

    def advance(self, label, operation=None):
        self.delay = next((delay for _, key, delay in combo_data.SOLO if operation == key), 0.25)
        if (
            (self.combo or self.rotation)
            and self.phase == "YIXUAN"
            and label != "MATERIAL_CLEAR"
            and self.attacks < self.limit
        ):
            if (
                not self.combo
                and not self.attacks
                and label == "YIXUAN"
                and operation == "zzz_hold_attack"
            ):
                self.rotation = False
            else:
                role, key, delay = self.steps[self.attacks]
                if (label, operation) != (role, key):
                    raise ValueError("wrong role or skill")
                self.attacks += 1
                self.used_q = True
                self.delay = delay
                return
        if not self.decide(label):
            raise ValueError("unapproved transition")
        if label == "YIXUAN":
            self.attacks += 1
            if operation == "zzz_ultimate":
                self.used_q = True
        self.phase = {
            "EXP_4": "YIXUAN_TEAM",
            "YIXUAN_TEAM": "YIXUAN",
            "YIXUAN": "YIXUAN",
            "MATERIAL_CLEAR": "EXIT",
        }[label]


def run(
    profile,
    owner,
    model,
    folder,
    *,
    context,
    mode="experiment",
    ledger=STATE / "farming",
    realtime=False,
    check=None,
    before_start=None,
):
    import cv2
    from visual_processing.weights import MODELS

    cv2.setNumThreads(1)
    version = installed(profile)
    training = json.loads(model.read_text(encoding="utf8"))
    if profile.game != "zzz" or version != training["version"]:
        raise LaunchError("VERSION_CHANGED", "实战模拟版本不匹配")
    context = dict(context)
    if "history" not in context:
        context["history"] = history_rows(ledger)
    selected = resolve(**context, version=version, available=(EXPERIENCE,))
    if not selected or selected.plan != EXPERIENCE:
        raise LaunchError("NO_PLAN", "没有可用的养成方案")
    vision = SimulatorVision.load(MODELS / "zzz" / "team.npz")
    policy = Policy(training["rules"], training.get("opener", ()), training.get("team") is True)
    if realtime and not policy.rotation:
        raise LaunchError("NO_PLAN", "实时实验需要 v3 三人模型。")
    folder.mkdir(parents=True, exist_ok=False)
    report = {
        "game": "zzz",
        "version": version,
        "selection": asdict(selected),
        "settled": False,
        "actions": [],
        "mode": mode,
        "team": policy.rotation,
        "realtime": realtime,
    }
    try:
        play(profile, owner, folder, vision, policy, report, check=check, before_start=before_start)
    except Exception as exc:
        report["stop"] = getattr(exc, "code", type(exc).__name__)
        raise
    finally:
        (folder / "summary.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False), encoding="utf8"
        )
        record_run(ledger, context, report, mode=mode)
    return report


def play(profile, owner, folder, vision, policy, report, *, check=None, before_start=None):
    before = receipt = trace = prior = None
    last_rewards = None
    reward_attempts = 0
    quiet_until = quiet_ns = 0
    entered = None
    deadline = time.monotonic() + 12
    realtime = report.get("realtime", False)
    warmed = None
    prior_time = 0

    def observe(frame):
        w = frame.window
        if (
            (w.pid, w.hwnd, w.process_started) != owner
            or not w.is_foreground
            or not target_matches(w, profile.monitor)
            or w.window_mode != "fullscreen_like"
            or not model_view(frame)
            or not frame.input_ready
        ):
            raise LaunchError("UNSAFE_WINDOW", "实时流目标已变化")
        scene = vision.read(frame.pixels)
        q = ultimate_ready(frame.pixels) if scene == "YIXUAN" else None
        report["observations"].append(
            (frame.frame_id, frame.captured_ns, time.perf_counter_ns(), scene, q)
        )
        return scene, q

    with InputController(profile, allow_elevation=True) as ctrl, ExitStack() as stack:
        if realtime:
            from ext_intf.reflex import PreparedGesture
            from ext_intf.stream import LatestStream

            report["observations"] = []
            cam = stack.enter_context(LatestStream(profile, observe))
        else:
            cam = stack.enter_context(
                FrameCapture(profile, reference_1080=True, fps=5 if policy.rotation else 4)
            )
        while time.monotonic() < deadline:
            if check:
                check()
            if realtime:
                frame, (scene, q) = cam.take(receipt.completed_ns if receipt else 0)
            else:
                frame = cam.read()
                scene = vision.read(frame.pixels)
                q = ultimate_ready(frame.pixels) if scene == "YIXUAN" else None
            w = frame.window
            if (
                (w.pid, w.hwnd, w.process_started) != owner
                or not w.is_foreground
                or not target_matches(w, profile.monitor)
                or w.window_mode != "fullscreen_like"
                or not model_view(frame)
                or not frame.input_ready
            ):
                raise LaunchError("UNSAFE_WINDOW", "实战模拟窗口发生变化")
            if receipt:
                validate_after(receipt, before, frame)
            if not trace:
                trace = Trace(
                    folder / f"{len(report['actions']):02d}",
                    "zzz",
                    source="local",
                    version=report["version"],
                )
            trace.record(frame)
            trace.append("prediction", frame_id=frame.frame_id, scene=scene, phase=policy.phase)
            if (
                realtime
                and policy.rotation
                and policy.phase == "YIXUAN"
                and policy.attacks < policy.limit
                and warmed is None
                and scene in ("YIXUAN", "FUFU", "LUCIA")
            ):
                key = policy.steps[policy.attacks][1]
                warmed = PreparedGesture(ctrl, frame, key)
                stack.callback(warmed.close)
            if not scene or (not realtime and time.monotonic() < quiet_until):
                prior = last_rewards = None
                continue
            if scene == "YIXUAN" and policy.phase == "YIXUAN" and not policy.attacks:
                if entered is None:
                    entered = time.monotonic()
                if time.monotonic() - entered < 1.25:
                    continue
            current = (scene, w.display_key, q if policy.attacks < 2 else None)
            gap = frame.captured_ns - prior_time
            prior_time = frame.captured_ns
            if current != prior or (realtime and gap > 150_000_000):
                last_rewards = None
                prior = current
                continue
            if realtime and frame.captured_ns < quiet_ns:
                continue
            if policy.phase == "EXIT" and scene in ("EXP_4", "CHECK_POWER"):
                report["returned"] = True
                report["next_ready"] = scene == "EXP_4"
                return
            if scene == "CHECK_POWER" and policy.phase != "EXIT":
                raise LaunchError("CHECK_POWER", "电量不足或未识别，停止且不补充")
            action = policy.next_action(scene, q)
            if not action:
                continue
            if scene == "MATERIAL_CLEAR":
                rewards = read_rewards(frame)
                reward_attempts += 1
                if not rewards or rewards != last_rewards:
                    last_rewards = rewards
                    if reward_attempts >= 5:
                        raise LaunchError("VERIFY_DROPS", "需核对调查员记录数量")
                    continue
                report.update(settled=True, rewards=rewards)
                trace.append("rewards", items=rewards)
            if scene == "YIXUAN_TEAM":
                combo = policy.bind(report["version"], vision.party(frame.pixels))
                report["combo"] = combo.metadata()
                trace.append("combo", **report["combo"])
            op, box = action
            command = Command.for_frame(frame, op, tuple(box) if box else None)
            if warmed and warmed.action != op:
                warmed.close()
                warmed = None
                prior = None
                continue
            if warmed and not warmed.ready:
                continue
            if scene == "YIXUAN_TEAM" and before_start:
                before_start()
            receipt = trace.send(warmed or ctrl, command, scene)
            row = {"scene": scene, "operation": op, "completed_ns": receipt.completed_ns}
            if warmed:
                row.update(
                    captured_ns=frame.captured_ns,
                    sent_ns=warmed.sent_ns,
                    previous_ns=frame.captured_ns - gap,
                    gate_ns=quiet_ns,
                )
                trace.append("timing", **row)
                warmed.close()
                warmed = None
            report["actions"].append(row)
            print(scene, op, flush=True)
            policy.advance(scene, op)
            now = time.monotonic()
            if scene in ("EXP_4", "YIXUAN_TEAM", "MATERIAL_CLEAR"):
                deadline = now + (85 if scene == "YIXUAN_TEAM" else 22)
            elif policy.attacks >= policy.limit:
                deadline = min(deadline, now + 10)
            quiet_until = now + policy.delay
            quiet_ns = time.perf_counter_ns() + int(policy.delay * 1e9)
            prior = trace = None
            before = frame
    raise LaunchError("UNVERIFIED", f"未确认 {policy.phase} 后续状态，不重试")


def main():
    import argparse
    from datetime import date
    from uuid import uuid4

    from ext_intf import WindowManager, load_profile, windows

    from .daily import STATE
    from .monitor import check_entries

    parser = argparse.ArgumentParser(
        description="从四波调查专项选卡页执行一场，消耗100电量并保留实验画面"
    )
    parser.add_argument("--execute", action="store_true", required=True)
    parser.add_argument("--game-day", type=date.fromisoformat, required=True)
    parser.add_argument("--account", required=True, help="本机账号别名")
    parser.add_argument("--target", help="已核对的特训目标，缺省只走通用方案")
    parser.add_argument("--realtime", action="store_true", help="实验性 30 FPS 流与单次预热输入")
    parser.add_argument("--solo", action="store_true", help="使用 v2，只操作仪玄")
    args = parser.parse_args()
    profile = load_profile("zzz")
    context = {
        "farm": True,
        "account": args.account,
        "target": args.target,
        "day": args.game_day,
        "budget": 100,
    }
    base = DATASET / "zzz"
    from visual_processing.weights import MODELS

    model = MODELS / "zzz" / ("solo.json" if args.solo else "team.json")
    if args.realtime and args.solo:
        parser.error("--realtime 需要三人队及 v3 模型")
    with windows.launch_lock("zzz.daily"):
        check_entries(STATE)
        info = WindowManager(profile).get_info()
        folder = base / ("simulator-" + uuid4().hex)
        print(folder, flush=True)
        report = run(
            profile,
            (info.pid, info.hwnd, info.process_started),
            model,
            folder,
            context=context,
            realtime=args.realtime,
        )
        print(
            json.dumps({k: v for k, v in report.items() if k != "observations"}, ensure_ascii=False)
        )


if __name__ == "__main__":
    main()
