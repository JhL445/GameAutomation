"""Resume a cleared, unpaid final repeat. Never replay combat or a payment."""

import json
import math
import re
import time
from uuid import uuid4

from ext_intf import LaunchError, windows
from .strategy import VERSION, tacet_name
from .tacet_daily import UNIT, collect_cleared


def seek_folder(report, root, owner, day):
    """Validate both the atomic ledger and the entire seek-only input history."""
    from visual_processing.demonstration import events

    try:
        fail = report["failure"]
        prev, ev = report["events"][-2:]
        match = re.fullmatch(r"([0-9]{3}-single)/one/seek/([0-9]{2})", fail["trace"])
        if (
            not match
            or not re.fullmatch("[0-9a-f]{32}", report["run_id"])
            or report["game"] != "wuthering"
            or report["version"] != VERSION
            or report["day"] != day
            or report["mode"] != "production"
            or tuple(report["launch_owner"]) != owner
            or report["node"] != "C4"
            or report["stop"] != "UNVERIFIED"
            or report["disposition"] != "hold"
            or report["pending"] != "challenge"
            or fail["phase"] != "seek"
            or fail["expected"] != "CHEST"
            or fail["last_confirmed"] != ev["checkpoints"][-1]
            or fail["last_confirmed"]["scene"] != "CHEST"
            or not tacet_name(ev["stage"])
            or report["selection"]["stage"] != ev["stage"]
            or report["selection"]["route_status"] != "direct"
            or ev["action"] != "challenge"
            or ev.get("verified")
            or ev.get("settled")
            or ev["entry"] != "rechallenge"
            or ev["round_index"] != ev["rounds_total"]
            or ev["remaining_costs"] != [UNIT]
            or ev["cost"] != UNIT
            or ev["unit_cost"] != UNIT
            or ev["multiplier"] != 1
            or ev["waveplate_gap"] != UNIT
            or report["spent"] + UNIT > report["budget"]
            or prev["stage"] != ev["stage"]
            or not prev["verified"]
            or not prev["settled"]
            or not prev["repeat_observation"]["executed"]
            or prev["balance_after"] != ev["balance"]
            or not UNIT <= ev["balance"] <= 240
        ):
            return None
        base = root / report["run_id"] / match[1] / "one"
        if {p.name for p in base.iterdir()} != {"combat", "entry", "seek"}:
            return None
        clear = list(events(base / "combat" / "cleared"))
        if clear[-1].get("scene") != "CLEAR" or clear[-1]["event"] != "result":
            return None
        steps = sorted((base / "seek").iterdir())
        if len(steps) != int(match[2]) + 1 or len(steps) > 15:
            return None
        for i, path in enumerate(steps):
            rows = list(events(path))
            frame = next(r["frame"] for r in reversed(rows) if r["event"] == "frame")
            cmd, ack = rows[-2]["command"], rows[-1]
            if (
                path.name != f"{i:02}"
                or (frame["pid"], frame["hwnd"]) != owner[:2]
                or frame["source"] != "WGC"
                or not frame["is_foreground"]
                or any(
                    r["event"] in ("decision", "receipt", "recovery_input", "recovery_intent")
                    for r in rows[:-2]
                )
                or rows[-2]["event"] != "decision"
                or ack["event"] != "receipt"
                or ack["state"] != "SENT"
                or cmd["operation"] not in ("field_left", "field_right", "field_walk")
                or cmd["operation"] != ack["action"]
                or any(cmd[k] != frame[k] or ack[k] != frame[k] for k in ("frame_id", "session_id"))
            ):
                return None
        if all(frame[k] == fail[k] for k in ("session_id", "frame_id", "captured_ns")):
            return base
    except (KeyError, TypeError, OSError, IndexError, ValueError, StopIteration):
        return None


def finish_seek(log, report, root, owner, day, check, cancel, update, offset):
    from apps.combo_library import HUMAN, demonstrated
    from apps.field_live import LivePort
    from apps.field_progress import ChallengeProgress, WUTHERING_NODE
    from apps.field_single import read_balance
    from apps.recovery import Supervisor
    from apps.terra import live_advisor
    from scripts.field_daily import game_day

    def guard():
        check()
        if game_day(offset) != day:
            raise LaunchError("DAY_CHANGED", "跨日停止寻箱续接")

    with windows.launch_lock("wuthering"):
        guard()
        base = seek_folder(report, root, owner, day)
        if (
            not base
            or report["account"] != log.account
            or report["run_id"] != next(reversed(log.log))
            or json.loads(log.file.read_text(encoding="utf8")) != log.log
        ):
            raise LaunchError("UNVERIFIED", "未核实原场次的未领取记录")
        ev = report["events"][-1]
        elapsed = (time.perf_counter_ns() - ev["checkpoints"][0]["captured_ns"]) / 1e9
        if not 0 < elapsed < 3600:
            raise LaunchError("UNVERIFIED", "原场次已过期")
        out = base / "resume"
        port = LivePort("wuthering", out, guard, farm=True)
        if port.owner != owner:
            raise LaunchError("INSTANCE_CHANGED", "原窗口已更换")
        advisor = live_advisor("wuthering", claude=True, cancel=cancel)
        sup = Supervisor(
            "wuthering",
            advisor,
            owned=True,
            check=guard,
            context=dict(
                day=day,
                mode="production",
                budget=UNIT,
                stage=ev["stage"],
                intent="最后一场已通关，恢复寻箱，只能由本地核价后单领一次。",
            ),
        )
        log.run_id = report["run_id"]
        detail = report["seek_resume"] = dict(status="checking")

        def save():
            sup.archive(detail)
            log.save(report)

        def publish(point):
            ev["checkpoints"].append(dict(point, node=WUTHERING_NODE[point["phase"]]))
            save()

        progress = ChallengeProgress(root / log.run_id, publish)
        progress.phase, progress.confirmed = "seek", ev["checkpoints"][-1].copy()
        sup.on_change = save
        out.mkdir(exist_ok=False)
        save()
        update("原窗口与通关记录一致，交接寻箱，仅核销最后一场单倍奖励")
        try:
            combo = demonstrated(HUMAN["tacet"])
            result = collect_cleared(
                port.profile,
                owner,
                port.model,
                out,
                combo,
                ev["balance"],
                1,
                dict(guard=guard, supervisor=sup, progress=progress),
                ev["stage"],
                progress,
                resume_ticks=math.ceil((elapsed + 90) / 360),
                prior_moves=int(report["failure"]["trace"].split("/")[-1]) + 1,
            )
            paid, settled = result["payment_balance"], result["settlement_balance"]
            detail.update(payment_balance=paid, settlement_balance=settled)
            save()
            after = read_balance(
                port.profile,
                owner,
                port.model,
                out / "after_balance",
                supervisor=sup,
                settling=True,
                progress=progress,
            )
            if paid - settled != UNIT or after - settled not in (0, 1):
                raise LaunchError("UNVERIFIED_SETTLEMENT", "结算差额需复核，禁止再领")
            progress.reconcile()
            ev.update(
                payment_balance=paid,
                balance_after=after,
                verified=True,
                settled=True,
                batch=uuid4().hex,
                echo="game_managed",
                recovery="seek_resume",
                combo=combo.id,
                progress="advanced",
            )
            report.update(
                spent=report["spent"] + UNIT,
                pending=None,
                stop="settlement_verified",
                recovered_failure=report.pop("failure"),
                node="C6",
                progress_guard=None,
            )
            report.pop("disposition", None)
            detail.update(status="verified", balance_after=after)
            update(f"已核对单倍奖励 {paid} → {settled}，回到行迹收尾")
        except Exception as exc:
            detail.update(
                status="hold",
                reason=getattr(exc, "code", type(exc).__name__),
                failure=progress.failure(),
            )
            raise
        finally:
            save()
