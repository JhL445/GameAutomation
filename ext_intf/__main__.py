"""JSON CLI for game lifecycle, window information and frame capture."""

import argparse
import asyncio
import ctypes
import json
import sys
import time
from dataclasses import asdict
from pathlib import Path

import pywintypes

from . import (
    FrameCapture,
    LaunchError,
    Manager,
    VisualInterface,
    WindowManager,
    load_profile,
    windows,
)
from visual_processing import Region, VisualProcessor, WindowsOCR
from visual_processing.games import ADAPTERS
from visual_processing.trace import TRACE_ROOT, record_frame, replay


def capture_frames(profile, args):
    frames = []
    previous = None
    lines = []
    ocr = WindowsOCR() if args.ocr else None
    with FrameCapture(profile, fps=args.fps) as reader:
        for _ in range(args.count):
            frame = reader.read()
            item = frame.metadata()
            if args.roi or ocr:
                try:
                    region = Region(frame, tuple(args.roi)) if args.roi else Region.full(frame)
                    observation = region.summary(previous)
                    if ocr:
                        start = time.perf_counter_ns()
                        lines = asyncio.run(
                            ocr.read(
                                region,
                                scale=args.scale,
                                invert=args.invert,
                                threshold=args.threshold,
                            )
                        )
                        observation.update(
                            ocr_ms=round((time.perf_counter_ns() - start) / 1e6, 2),
                            ocr=dict(
                                engine="Windows.Media.Ocr",
                                language="zh-CN",
                                scale=args.scale,
                                threshold=args.threshold,
                                invert=args.invert,
                            ),
                            lines=[asdict(line) for line in lines],
                        )
                except ValueError as exc:
                    raise LaunchError("INVALID_REGION", str(exc)) from exc
                item["analysis"] = observation
                previous = region
            frames.append(item)
    if args.output:
        if previous is None:
            frame.save_png(args.output)
        else:
            previous.save_preview(args.output, lines)
    result = dict(state="CAPTURED", requested_fps=args.fps, frames=frames)
    if len(frames) > 1:
        elapsed = frames[-1]["captured_ns"] - frames[0]["captured_ns"]
        result["observed_fps"] = round((len(frames) - 1) * 1e9 / elapsed, 3)
    if args.output:
        result["output"] = str(args.output.resolve())
    return result


async def observe_frames(profile, args):
    observations = []
    model = getattr(args, "relic_model", None)
    processor = VisualProcessor(model=model) if model else None
    with VisualInterface(
        profile,
        fps=args.fps,
        verbose=args.verbose,
        reference_1080=getattr(args, "reference_1080", False),
    ) as reader:
        for _ in range(args.count):
            if processor:
                data = await processor.metadata(
                    reader.capture(),
                    brief=args.brief,
                    evidence=args.evidence,
                    trace_root=TRACE_ROOT if args.verbose else None,
                )
            else:
                data = await reader.read(brief=args.brief, evidence=args.evidence)
            if args.stream:
                print(json.dumps(data, ensure_ascii=False), flush=True)
                del data
            else:
                observations.append(data)
    if args.stream:
        return None
    return dict(state="OBSERVED", observations=observations)


def main() -> int:
    parser = argparse.ArgumentParser(description="Ext. Intf. · 游戏启动与窗口信息")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("displays", help="列出显示器及物理坐标")
    version = commands.add_parser("version", help="核对本地版本、正式分支和预下载信息，不启动游戏")
    version.add_argument("game", help="游戏配置 ID，目前支持星铁国服")
    window = commands.add_parser("window", help="读取当前游戏窗口信息，不启动游戏")
    window.add_argument("game", help="游戏配置 ID，例如 starrail")
    check = commands.add_parser("control-check", help="仅读取前台状态和权限，不请求提权或发送输入")
    check.add_argument("game", help="游戏配置 ID，例如 starrail")
    vision = commands.add_parser("observe", help="将已打开的游戏画面转为结构化 JSON，只读")
    vision.add_argument("game", choices=tuple(ADAPTERS))
    vision.add_argument("--relic-model", type=Path, help="启用训练所得的本地遗器识别模型")
    vision.add_argument("--fps", type=int, choices=range(1, 6), default=1)
    vision.add_argument("--count", type=int, default=1)
    vision.add_argument(
        "--brief", action="store_true", help="只读场景锚点，跳过任务卡、菜单列表等细节"
    )
    vision.add_argument("--evidence", action="store_true", help="同时返回 OCR 原文、识别方法和区域")
    vision.add_argument(
        "--stream", action="store_true", help="每帧立即输出一行 JSON，不累计整批结果"
    )
    modes = vision.add_mutually_exclusive_group()
    modes.add_argument(
        "--verbose",
        dest="verbose",
        action="store_true",
        help="开发留样，将每帧完整 PNG 和带证据的 JSON 保存到 traces/visual",
    )
    modes.add_argument(
        "--non-verbose",
        dest="verbose",
        action="store_false",
        help="仅在内存处理，不写历史，也不删除已有样本（默认）",
    )
    vision.set_defaults(verbose=False)
    record = commands.add_parser("record", help="先录制未标注的本地图片和来源，不运行 OCR 或识别")
    record.add_argument("game", choices=tuple(ADAPTERS))
    record.add_argument("--fps", type=int, choices=range(1, 6), default=1)
    record.add_argument("--count", type=int, default=1)
    for reader in (vision, record):
        reader.add_argument(
            "--monitor", choices=("primary", "secondary"), help="仅对本次采集选择目标显示器"
        )
        reader.add_argument(
            "--reference-1080",
            action=argparse.BooleanOptionalAction,
            default=True,
            help="仅在内存中将全屏 4K 采集帧转为 1080p 模型视图，保留原生窗口",
        )
    offline = commands.add_parser("replay", help="离线重读留样 PNG 并与历史结果比较，不启动游戏")
    offline.add_argument("path", type=Path, help="留样目录下的 observation.json")
    offline.add_argument("--relic-model", type=Path, help="使用指定的本地遗器模型重读图片")
    offline.add_argument("--evidence", action="store_true", help="返回本次识别的依据")
    capture = commands.add_parser("capture", help="只读采集已打开的游戏窗口，默认不保存图像")
    capture.add_argument("game", help="游戏配置 ID，例如 starrail")
    capture.add_argument(
        "--fps", type=int, choices=range(1, 6), default=1, help="目标采样率，默认 1"
    )
    capture.add_argument("--count", type=int, default=1, help="采集帧数，默认 1")
    capture.add_argument(
        "--roi",
        nargs=4,
        type=int,
        metavar=("L", "T", "R", "B"),
        help="客户区像素区域，右、下边界不包含在内",
    )
    capture.add_argument("--ocr", action="store_true", help="对所选区域逐帧运行本地简体中文 OCR")
    capture.add_argument(
        "--scale", type=int, choices=range(1, 5), default=2, help="OCR 放大倍数，默认 2"
    )
    capture.add_argument("--threshold", type=int, help="OCR 可选灰度二值化阈值 0 到 255")
    capture.add_argument("--invert", action="store_true", help="OCR 前反转明暗")
    capture.add_argument(
        "--output", type=Path, help="另存最后一帧或选区为新 PNG，开启 OCR 时标出文本框"
    )
    close = commands.add_parser("close", help="直接结束游戏进程，未保存的进度可能丢失")
    close.add_argument("game", help="要结束的游戏 ID")
    for action in ("launch", "attach", "status"):
        sub = commands.add_parser(action)
        sub.add_argument("game", help="游戏配置 ID，例如 starrail")
        sub.add_argument(
            "--monitor",
            choices=("primary", "secondary"),
            help="本次指定主屏或唯一副屏，不改写配置文件",
        )
        if action == "launch":
            sub.add_argument("--dry-run", action="store_true", help="只显示计划")
    args = parser.parse_args()
    if args.command == "observe" and args.count < 1:
        vision.error("--count 必须为正整数。")
    if args.command == "record" and args.count < 1:
        record.error("--count 必须为正整数。")
    if args.command == "capture":
        if (args.threshold is not None or args.invert or args.scale != 2) and not args.ocr:
            capture.error("OCR 预处理参数需要 --ocr。")
        if args.count < 1:
            capture.error("--count 必须为正整数。")
        if args.output and (args.output.suffix.lower() != ".png" or args.output.exists()):
            capture.error("--output 需要一个不存在的 .png 文件名。")
    try:
        if args.command == "displays":
            result = dict(state="DISPLAYS", displays=[asdict(d) for d in windows.displays()])
        elif args.command == "replay":
            result = asyncio.run(replay(args.path, evidence=args.evidence, model=args.relic_model))
        else:
            profile = load_profile(args.game)
            monitor = getattr(args, "monitor", None)
            manager = (
                Manager.for_display(profile, monitor or "primary")
                if monitor or args.command == "launch"
                else Manager(profile)
            )
            if args.command in ("record", "observe") and monitor:
                profile = manager.p
            if args.command == "version":
                import version_manager

                result = version_manager.check(profile.game, profile.executable)
            elif args.command == "window":
                result = dict(state="WINDOW_INFO", **asdict(WindowManager(profile).get_info()))
            elif args.command == "control-check":
                from .control import permissions

                info = WindowManager(profile).get_info()
                result = dict(
                    state="CONTROL_CHECK",
                    pid=info.pid,
                    is_foreground=info.is_foreground,
                    is_minimized=info.is_minimized,
                    **permissions(info.pid),
                )
            elif args.command == "capture":
                result = capture_frames(profile, args)
            elif args.command == "record":
                with VisualInterface(
                    profile, fps=args.fps, reference_1080=args.reference_1080
                ) as reader:
                    samples = [str(record_frame(reader.capture())) for _ in range(args.count)]
                result = dict(state="RECORDED", samples=samples)
            elif args.command == "observe":
                result = asyncio.run(observe_frames(profile, args))
                if result is None:
                    return 0
            elif args.command == "launch":
                result = manager.launch(dry_run=args.dry_run)
            elif args.command == "close":
                result = manager.close()
            elif args.command == "attach":
                result = manager.attach()
            else:
                result = manager.status()
    except LaunchError as exc:
        result = {"state": exc.code, "message": str(exc)}
    except (OSError, pywintypes.error) as exc:
        result = {"state": "OS_ERROR", "message": str(exc)}
    hints = {
        "WRONG_DISPLAY": "窗口仍在其他屏幕上。请检查游戏的显示模式或权限。",
        "MINIMIZED": "窗口已最小化，请还原后再检查。",
        "OFFSCREEN": "窗口位置无法归属到唯一屏幕，请检查显示布局。",
        "TIMEOUT": "未能在等待时间内确认窗口位置。可用 status 重新检查，未终止游戏。",
    }
    if result["state"] in hints:
        result["message"] = hints[result["state"]]
    result["manager_admin"] = bool(ctypes.windll.shell32.IsUserAnAdmin())
    print(
        json.dumps(result, ensure_ascii=False, indent=None if getattr(args, "stream", False) else 2)
    )
    if args.command == "close" and result["state"] in {"CLOSED", "NOT_RUNNING"}:
        return 0
    return (
        0
        if result["state"]
        in {
            "DISPLAYS",
            "PLAN",
            "ON_TARGET",
            "WINDOW_INFO",
            "CAPTURED",
            "CONTROL_CHECK",
            "OBSERVED",
            "RECORDED",
            "REPLAYED",
            "UP_TO_DATE",
        }
        else 1
    )


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
