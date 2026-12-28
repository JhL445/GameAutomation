"""Immutable per-game handoffs. No controller, window access or CLI fallback."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from uuid import UUID, uuid4

from apps.growth import atomic, read
from apps.learning import GAMES, HOME, Journal
from dataset_paths import PROJECT

LIVE = PROJECT / ".local" / "learning-runs"
REPORT = PROJECT / ".local" / "reports" / "learning"


def location(run, game, replay):
    if game not in GAMES or UUID(run).hex != run:
        raise ValueError("invalid learning job")
    return (REPORT if replay else LIVE) / run / ("queue-" + game)


def verdict(home, row):
    """Merge the worker's decision only into the exact captured generation."""
    if row.get("game") not in GAMES or not re.fullmatch("[a-f0-9]{24}", row.get("key", "")):
        return row
    decision = read(home / row["game"] / row["key"] / "decision.json")
    if decision and all(
        row.get(k) == decision.get(k) for k in ("mode", "game", "node", "key", "image", "at")
    ):
        return dict(
            row,
            **{
                k: decision[k]
                for k in (
                    "owner",
                    "attempted",
                    "decision",
                    "reason",
                    "status",
                    "review",
                    "proposal",
                    "repair",
                    "plan",
                    "completion",
                )
                if k in decision
            },
        )
    return row


def snapshot(journal, job):
    """Freeze independent evidence. Only the highest eligible current claim can launch a revisit."""
    rows = [verdict(journal.home, row) for row in journal.rows.values()]
    if not journal.replay:
        # A lower priority case can use a later budget without being seen again.
        current = {r["key"] for r in rows}
        for file in (journal.home / journal.game).glob("*/report.json"):
            prior = read(file)
            if (
                prior.get("mode") == "live"
                and prior.get("game") == journal.game
                and prior.get("key") == file.parent.name
                and prior["key"] not in current
                and re.fullmatch("[a-f0-9]{24}", prior["key"])
                and re.fullmatch("[a-f0-9]{64}", prior.get("image", ""))
                and prior.get("until", 0) > time.time()
            ):
                previous = verdict(journal.home, prior)
                if not previous.get("attempted"):
                    rows.append(dict(previous, backlog=True))
    # A new independent observation can complete yesterday's verification
    # locally. Do not ask the model to author the same label a second time.
    for row in rows:
        if (
            row.get("decision") == "EVENT_ALIAS"
            and row.get("review", {}).get("frame_read")
            and row.get("repair", {}).get("state") == "needs_sample"
            and len(row.get("calendars", ())) >= 2
        ):
            from apps.learning_repairs import alias

            row["repair"] = alias(row, journal.home)
            row["proposal"]["state"] = row["repair"]["state"]
            disposition(row)
            atomic(journal.home / journal.game / row["key"] / "decision.json", row)
    # One serialized batch per host. Backlog is for learning only and must
    # not take the only recheck slot away from a current claim.
    eligible = sorted(
        (
            r
            for r in rows
            if not r.get("attempted")
            and r["decision"] == "unreviewed"
            and r["until"] > time.time()
            and (r["priority"] >= 2 or r["node"] == "signin")
        ),
        key=lambda r: (bool(r.get("backlog")), bool(r.get("repeated")), -r["priority"], r["at"]),
    )
    selected = eligible[0] if eligible else None
    for candidate in eligible:
        leaf = Path(journal.game) / candidate["key"] / (candidate["image"] + ".png")
        target = job / leaf
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            target.hardlink_to(journal.home / leaf)
        except OSError:
            shutil.copyfile(journal.home / leaf, target)
    return dict(
        schema="ga.learning.job/v1",
        game=journal.game,
        replay=journal.replay,
        input_enabled=False,
        released_at=time.time(),
        rows=rows,
        filtered=journal.filtered,
        review_order=[r["key"] for r in eligible],
        selected=selected["key"] if selected else None,
        errors=sorted(journal.errors),
    )


def enqueue(journal, run=None, *, backlog_only=False):
    """Return immediately. Only the offline experiment waits for the child handles."""
    if backlog_only and (journal.replay or journal.rows or run is None):
        raise ValueError("only saved, unsubmitted observations")
    standalone = run is None and not journal.replay
    run = run or uuid4().hex
    job = location(run, journal.game, journal.replay)
    home = job.parent if journal.replay else HOME
    if home.resolve() != journal.home.resolve():
        raise ValueError("inbox outside the run")
    job.mkdir(parents=True, exist_ok=False)
    payload = snapshot(journal, job)
    if backlog_only:
        if any(not r.get("backlog") for r in payload["rows"]):
            raise ValueError("unexpected foreground evidence")
        payload["backlog_only"] = True
    if not backlog_only and not journal.replay and payload["selected"]:
        selected = next(r for r in payload["rows"] if r["key"] == payload["selected"])
        if selected["signal"] == "missed_reward":
            from apps.recheck_scope import bind

            try:
                payload["scope"] = bind(selected, getattr(journal, "account", None))
            except Exception as exc:
                # An incomplete binding must not prevent the offline review.
                payload["scope_error"] = type(exc).__name__
    atomic(job / "job.json", payload)
    if standalone:
        from apps.learning_rechecks import seal

        seal(run, {journal.game: {"status": "review"}})
    if not payload["selected"]:
        finish(job, payload)
        return None
    try:
        args = [
            sys.executable,
            "-B",
            "-X",
            "utf8",
            "-m",
            "scripts.learning_worker",
            run,
            journal.game,
        ]
        if journal.replay:
            args.append("--replay")
        with (job / "worker.log").open("wb") as log:
            return subprocess.Popen(
                args,
                cwd=PROJECT,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                close_fds=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
    except OSError as exc:
        payload["errors"].append(type(exc).__name__)
        finish(job, payload)
        return None


def close_case(home, ticket, state, proof):
    """Close only the matching review generation, never an unseen reward."""
    if (
        state not in ("verified", "already_claimed")
        or ticket.get("action") != "recheck_only"
        or ticket.get("game") not in GAMES
        or not re.fullmatch("[a-f0-9]{24}", ticket.get("evidence", ""))
        or len(proof.get("after", ())) != 2
        or proof["after"][1] != proof["after"][0] + 1
    ):
        return False
    path = home / ticket["game"] / ticket["evidence"] / "decision.json"
    decision = read(path)
    if (
        decision.get("mode") != "live"
        or decision.get("game") != ticket["game"]
        or decision.get("node") != ticket["node"]
        or decision.get("key") != ticket["evidence"]
        or decision.get("decision") != "RECHECK"
        or decision.get("at") != ticket["observed_at"]
        or decision.get("review", {}).get("ref") != ticket["request"]
        or decision.get("plan", {}).get("initiated_by") != "ext_agent"
    ):
        return False
    decision.update(status="archived", owner="archive", completion=dict(state=state, proof=proof))
    atomic(path, decision)
    return True


def disposition(row):
    """Classify the EA response without converting any proposal to a game command."""
    decision = row["decision"]
    row.pop("plan", None)
    fix = row.get("repair", {})
    if decision == "EXPECTED":
        row.update(owner="archive", status="archived")
    elif fix.get("state") == "verified":
        row.update(
            owner="local", status="replay_verified" if row["mode"] == "replay" else "localized"
        )
    elif decision == "NEED_SAMPLE" or fix.get("state") == "needs_sample":
        row.update(owner="learning", status="need_sample")
    elif decision in ("unavailable", "unreviewed"):
        row.update(owner="learning", status="deferred")
    else:
        row.update(owner="design", status="pending")
    if row["signal"] == "missed_reward" and decision in ("RECHECK", "TRANSITION"):
        row.update(owner="design", status="pending")
        row["plan"] = dict(
            game=row["game"],
            node=row["node"],
            subject=row["subject"],
            evidence=row["key"],
            observed_at=row["at"],
            request=row["review"]["ref"],
            state=(
                "historical_only"
                if row["mode"] == "replay"
                else "after_primary"
                if decision == "RECHECK"
                else "diagnosis_only"
            ),
            initiated_by="ext_agent" if decision == "RECHECK" else None,
            executor="LA+Ext",
            action="recheck_only",
            auto_start=False,
            budget=0,
            guards=[
                "same_account_day_and_event",
                "fresh_pair",
                "no_pending_input",
                "skip_if_claimed_or_expired",
                "verify_free_claim_receipt",
            ],
        )


def review_one(job, home, cfg, agent, row, *, replay, primary):
    """Use the same resident channel for every distinct observation, once."""
    game = row["game"]
    journal = Journal(game, home=job, replay=replay)
    journal.rows[row["key"]] = row
    journal.review(agent, include_coverage=True)
    if not row.get("review"):
        raise ValueError("no validated channel receipt")
    if row["decision"] == "EVENT_ALIAS":
        from apps.learning_repairs import alias

        row["repair"] = alias(row, home)
    elif row["decision"] == "BRANCH" and replay and primary:
        from apps.learning_repairs import author

        row["repair"] = author(row, cfg, job)


def commit_case(job, home, row, primary):
    disposition(row)
    if row.get("plan"):
        row["plan"]["run"] = job.parent.name
        if not primary or row.get("backlog") or row.get("repeated"):
            row["plan"].update(state="diagnosis_only", initiated_by=None)
    if row.get("proposal") and row.get("repair"):
        row["proposal"]["state"] = row["repair"]["state"]
    if row.get("attempted") and re.fullmatch("[a-f0-9]{24}", row["key"]):
        atomic(home / row["game"] / row["key"] / "decision.json", row)


def process(job, game, replay):
    """One immutable claim. An interrupted request is not reissued on restart."""
    from ext_intf.windows import launch_lock
    from apps.claude_control import Binding, ClaudeControl
    from apps.claude_transport import resident

    payload = read(job / "job.json")
    if (
        payload.get("schema") != "ga.learning.job/v1"
        or payload["game"] != game
        or payload["replay"] is not replay
        or payload["input_enabled"] is not False
        or not payload["selected"]
        or (job / "result.json").exists()
    ):
        raise ValueError("invalid or finished job")
    (job / "claimed").touch(exist_ok=False)
    payload["started"] = time.time()
    home = job.parent if replay else HOME
    (row,) = [r for r in payload["rows"] if r["key"] == payload["selected"]]
    try:
        if (
            row["game"] != game
            or row["mode"] != ("replay" if replay else "live")
            or not re.fullmatch("[a-f0-9]{24}", row["key"])
            or not re.fullmatch("[a-f0-9]{64}", row["image"])
            or row["until"] < time.time()
        ):
            raise ValueError("unbound or expired job")
        with launch_lock("learning.worker." + game):
            if verdict(home, row).get("attempted"):
                raise BlockingIOError("duplicate")
            cfg = Binding.load(game, "replay")
            if cfg.scope_game != game or cfg.transport != "channels" or not resident(cfg):
                raise ConnectionError("dedicated Channels required")
            payload["binding"] = sha256(cfg.resume.encode()).hexdigest()[:16]
            agent = ClaudeControl(cfg, "replay", game, root=job / "calls", timeout=55)
            order = payload.get("review_order", [payload["selected"]])
            if not order or order[0] != payload["selected"] or len(order) != len(set(order)):
                raise ValueError("invalid evidence order")
            for index, key in enumerate(order):
                # Leave time for the final reduction. Never send again after
                # an uncertain reply. The untouched tail remains reviewable.
                if time.time() - payload["started"] > 220:
                    payload["review_limit"] = True
                    break
                (item,) = [r for r in payload["rows"] if r["key"] == key]
                if (
                    item["game"] != game
                    or item["mode"] != ("replay" if replay else "live")
                    or not re.fullmatch("[a-f0-9]{24}", key)
                    or not re.fullmatch("[a-f0-9]{64}", item["image"])
                    or item["until"] <= time.time()
                ):
                    raise ValueError("unbound evidence")
                if verdict(home, item).get("attempted"):
                    continue
                try:
                    review_one(job, home, cfg, agent, item, replay=replay, primary=index == 0)
                    payload["review_done"] = time.time()
                except Exception as exc:
                    if item.get("proposal"):
                        item["repair"] = dict(state="rejected", cause=type(exc).__name__)
                    if index == 0:
                        raise
                    payload["tail_error"] = type(exc).__name__
                    break
                finally:
                    commit_case(job, home, item, index == 0)
    except Exception as exc:
        payload["errors"].append(type(exc).__name__)
        import traceback

        traceback.print_exc()
    finally:
        for item in payload["rows"]:
            if item["decision"] in ("unreviewed", "unavailable"):
                disposition(item)
        finish(job, payload)


def reconcile(job, game):
    """Only finish a verified, interrupted historical branch. No sending or retrying."""
    from apps.claude_control import Binding
    from apps.learning_repairs import author

    payload = read(job / "result.json")
    cfg = Binding.load(game, "replay")
    if (
        not payload["replay"]
        or payload["game"] != game
        or payload["errors"] != ["PermissionError"]
        or payload["binding"] != sha256(cfg.resume.encode()).hexdigest()[:16]
    ):
        raise ValueError("not an interrupted replay")
    (row,) = [r for r in payload["rows"] if r["key"] == payload["selected"]]
    atomic(job / "interrupted.json", payload)
    row["repair"] = author(row, cfg, job, restore=True)
    row["proposal"]["state"] = row["repair"]["state"]
    disposition(row)
    payload.update(errors=[], reconciled=True, first_finished=payload["finished"])
    atomic(job.parent / game / row["key"] / "decision.json", row)
    finish(job, payload)
    audit = read(job.parent / "audit.json")
    if audit:
        audit["games"][game].update(cases=payload["rows"], errors=[], reconciled=True)
        atomic(job.parent / "audit.json", audit)


def finish(job, payload):
    payload["finished"] = time.time()
    atomic(job / "result.json", payload)
    publish(job.parent)


def collect(folder):
    """Rebuild the handoff from per-game receipts, including interrupted workers."""
    result = dict(run=folder.name, games={}, design=[], plans=[], waiting=[], input_enabled=False)
    for game in GAMES:
        job = folder / ("queue-" + game)
        payload = read(job / "result.json") or read(job / "job.json")
        if not payload:
            continue
        done = bool(payload.get("finished"))
        rows = payload["rows"]
        entry = dict(
            status="finished" if done else "processing",
            count=len(rows),
            design=0,
            warnings=0,
            discoveries=0,
            verified=0,
            archived=0,
            deferred=0,
            errors=payload["errors"],
            binding=payload.get("binding"),
            filtered=payload.get("filtered", 0),
            tail_error=payload.get("tail_error"),
            review_limit=bool(payload.get("review_limit")),
            outcomes={},
        )
        if not done:
            result["waiting"].append(game)
            if time.time() - payload["released_at"] > 300:
                entry["status"] = "interrupted"
        result["games"][game] = entry
        for row in rows:
            status = row.get("status")
            outcome = (
                "RECHECK"
                if row.get("plan", {}).get("initiated_by") == "ext_agent"
                else "IGNORE"
                if status == "archived"
                else "LOCALIZED"
                if status in ("replay_verified", "localized")
                else "NEED_SAMPLE"
                if status == "need_sample"
                else "ESCALATE"
                if row.get("review")
                else "UNREVIEWED"
            )
            entry["outcomes"][outcome] = entry["outcomes"].get(outcome, 0) + 1
            entry[
                "warnings"
                if row["signal"] in ("missed_reward", "name_mismatch", "unknown_item", "page_gap")
                else "discoveries"
            ] += 1
            if row.get("plan"):
                result["plans"].append(row["plan"])
            if row.get("repair", {}).get("state") == "verified":
                entry["verified"] += 1
            elif row["status"] == "archived":
                entry["archived"] += 1
            elif row.get("review") and row["owner"] == "design":
                entry["design"] += 1
                result["design"].append(row)
            else:
                entry["deferred"] += 1
    return result


def repair_note(job, game, fix):
    if fix.get("kind") == "page_branch":
        validation = read(job / "branch" / "validation.json").get(game, {}).get("validation", {})
        holdout = read(job / "branch" / "holdout.json")
        failed = [t.get("frames", []) for t in holdout.get("tests", []) if not t.get("resumed")]
        # Some non-matches have scores but no action proposal or frame ids.
        if failed and not any(failed):
            from scripts.author_la_branches import TASKS

            failed = [
                list(p[1][-2:])
                for p, t in zip(TASKS[game].held, holdout["tests"])
                if not t.get("resumed")
            ]
        text = (
            f"训练双帧 {validation.get('frames', [])}，独立录像通过 {fix['passed']}/{fix['held']}，"
            f"负例误命中 {fix['hits']}/{fix['negative']}。"
        )
        return text + (f"未恢复的双帧 {failed}，禁止发布。" if failed else "")
    if fix.get("kind") == "calendar_alias":
        return f"「{fix['label']}」独立日历通过 {fix['held']} 组，模拟负例 {fix['synthetic_negative']} 组。"
    return fix.get("cause", "")


def execution_summary(primary, batch):
    """Queue history is diagnostic only. Only reduce_round may authorize a recheck."""
    games = dict(primary.get("games", {}))
    before_block = True
    not_started = []
    for game, status in games.items():
        if status == "cancelled" and (
            game in primary.get("not_started", ())
            or ("not_started" not in primary and not before_block)
        ):
            not_started.append(game)
        if status == "blocked":
            before_block = False
    return dict(
        run=primary.get("run"),
        ended=primary.get("ended"),
        games=games,
        interrupted=[g for g, v in games.items() if v in ("blocked", "failed")],
        not_started=not_started,
        review_state=batch.get("state", "unknown"),
        tickets=len(batch.get("tickets", ())),
        input_enabled=False,
    )


def recent_executions(root, limit=32):
    """Keep separate retries distinct. Never infer completion from a later skipped day."""
    paths = sorted(root.glob("*/primary.json"), key=lambda p: p.stat().st_mtime_ns, reverse=True)
    result = []
    for file in paths[:limit]:
        row = read(file)
        if (
            row.get("run") == file.parent.name
            and re.fullmatch("[a-f0-9]{32}", file.parent.name)
            and isinstance(row.get("games"), dict)
            and set(row["games"]) <= set(GAMES)
        ):
            result.append(
                execution_summary(row, read(file.parent / "design.json").get("rechecks", {}))
            )
    return result


def design_inbox(home=HOME):
    """One pending view across independent launches, including the separate NTE entry."""
    from apps.learning import pending

    items = list(pending(home))
    unresolved = [
        r for r in items if r["owner"] == "design" and r.get("review", {}).get("frame_read")
    ]
    # Do not silently lose low-priority observations from an interrupted run
    # or treat them as a decision by the Ext Agent.
    unreviewed = [
        {k: r.get(k) for k in ("game", "node", "signal", "subject", "key", "at", "last")}
        for r in items
        if r.get("decision") in ("unreviewed", "unavailable") and r.get("until", 0) > time.time()
    ]
    plans = []
    for row in unresolved:
        if not row.get("plan"):
            continue
        plan = dict(row["plan"])
        run = plan.get("run", "")
        if re.fullmatch("[0-9a-f]{32}", run):
            batch = read(LIVE / run / "design.json").get("rechecks", {})
            for ticket in batch.get("tickets", []):
                if (
                    ticket["game"] == row["game"]
                    and ticket["evidence"] == row["key"]
                    and ticket["request"] == plan["request"]
                    and ticket["observed_at"] == row["at"]
                ):
                    plan["recheck"] = ticket["state"]
                    break
        plans.append(plan)
    waiting = [
        r
        for r in items
        if r.get("status") == "need_sample" and r.get("until", 0) + 6 * 86400 > time.time()
    ]
    return dict(
        input_enabled=False,
        design=unresolved,
        plans=plans,
        unreviewed=unreviewed,
        need_sample=[
            {k: r.get(k) for k in ("game", "node", "subject", "decision")} for r in waiting
        ],
    )


def resolved_rechecks(report):
    """Retain ticket history, but stop listing closed cases as new design work."""
    for t in report["rechecks"].get("tickets", ()):
        if t["state"] not in ("verified", "already_claimed"):
            continue

        def same(plan):
            return (
                plan.get("game") == t["game"]
                and plan.get("node") == t["node"]
                and plan.get("evidence") == t["evidence"]
                and plan.get("request") == t["request"]
                and plan.get("observed_at") == t["observed_at"]
            )

        for row in list(report["design"]):
            if not same(row.get("plan", {})):
                continue
            report["design"].remove(row)
            stats = report["games"][t["game"]]
            stats["design"] -= 1
            stats["archived"] += 1
            stats["closed_rechecks"] = stats.get("closed_rechecks", 0) + 1
        report["plans"] = [p for p in report["plans"] if not same(p)]


def publish(folder):
    # Lock only the brief local reduction. No game or model call under this lock.
    from ext_intf.windows import launch_lock
    from ext_intf import LaunchError

    for _ in range(60):
        try:
            live = folder.parent == LIVE
            with launch_lock("learning.report." + ("inbox" if live else folder.name)):
                result = collect(folder)
                if live:
                    from apps.learning_rechecks import reduce_round

                    result["rechecks"] = (
                        dict(state="diagnosis_only", tickets=[])
                        if (folder / "background-only").exists()
                        else reduce_round(folder, result)
                    )
                    resolved_rechecks(result)
                    primary = read(folder / "primary.json")
                    if primary.get("run") == folder.name:
                        result["execution"] = execution_summary(primary, result["rechecks"])
                    for ticket in result["rechecks"].get("tickets", []):
                        job = folder / ("queue-" + ticket["game"])
                        route = read(job / "route.json")
                        if route and route.get("evidence") == ticket["evidence"]:
                            outcome = read(job / "recheck.json")
                            result["games"][ticket["game"]]["recheck"] = dict(
                                state=ticket["state"],
                                reason=route.get("reason"),
                                pending=bool(route.get("pending")),
                                proof=outcome.get("proof", {}),
                            )
                atomic(folder / "design.json", result)
                lines = [
                    "# 每日复盘交接",
                    "",
                    "后台复盘只读。补领结果单独看前台专项回执。",
                    "",
                    "| 游戏 | 状态 | Warning | Discovery | 验证通过 | 归档 | 留样 | 上报 |",
                    "|---|---|---:|---:|---:|---:|---:|---:|",
                ]
                if "execution" in result:
                    execution = result["execution"]
                    lines[4:4] = [
                        "## 主轮执行",
                        "",
                        *[
                            f"- {g} · {status}"
                            + (" · 未启动" if g in execution["not_started"] else "")
                            for g, status in execution["games"].items()
                        ],
                        f"专项补做单 {execution['tickets']} 张。阻塞、未启动和学习留样均不自动补做。",
                        "",
                        "## 后台复盘",
                        "",
                    ]
                for game, e in result["games"].items():
                    state = "待排查" if e["errors"] else e["status"]
                    lines.append(
                        f"| {game} | {state} | {e['warnings']} | {e['discoveries']} | "
                        f"{e['verified']} | {e['archived']} | {e['deferred']} | {e['design']} |"
                    )
                lines += ["", "## 分类与去重", ""]
                for game, entry in result["games"].items():
                    labels = " · ".join(
                        f"{key} {count}" for key, count in entry["outcomes"].items()
                    )
                    lines.append(f"- {game} · 已过滤 {entry['filtered']} · {labels or '无新事项'}")
                lines += ["", "## 复核与验证", ""]
                for game in result["games"]:
                    job = folder / ("queue-" + game)
                    record = read(job / "result.json")
                    for row in record.get("rows", []):
                        info = row.get("review")
                        if not info:
                            continue
                        fix = row.get("repair", {})
                        outcome = repair_note(job, game, fix)
                        elapsed = f"{info['ms'] / 1000:.2f} 秒"
                        if fix.get("ms"):
                            elapsed += f"，补丁另用 {fix['ms'] / 1000:.2f} 秒"
                        lines.append(
                            f"- {game} · {row['node']} · {row['decision']} · {elapsed}。{outcome}"
                        )
                    if record.get("reconciled"):
                        lines.append(
                            "  清理文件时中断，已核实原会话回执。补丁耗时按送达至回复计算，未重复请求。"
                        )
                lines += ["", "## 交给 Design Agent", ""]
                for r in result["design"]:
                    lines.append(
                        f"- {r['game']} · {r['node']} · 帧 {r['first']['frame_id']} · "
                        f"{r['decision']}  {r['reason']}  {r.get('repair', {}).get('cause', '')}"
                    )
                lines += ["", "## 重测与补做", ""]
                if live:
                    batch = result["rechecks"]
                    lines.append(f"主轮交接 {batch['state']}，下一款 {batch.get('next', '无')}。")
                    if batch["state"] == "finished":
                        lines.append(
                            f"已核实补领 {len(batch['verified'])} 项，原本已领 "
                            f"{len(batch['already_claimed'])} 项，未核实 {len(batch['unresolved'])} 项。"
                        )
                    for t in batch.get("tickets", []):
                        info = result["games"][t["game"]].get("recheck", {})
                        extra = info.get("reason") or ""
                        if info.get("pending"):
                            extra += " · 已进入领取环节，回执未核实，禁止重发"
                        if info.get("proof"):
                            extra += f" · 复核帧 {info['proof'].get('after')}"
                        lines.append(
                            f"- Ext Agent 发起 · {t['game']} · {t['node']} · {t['state']} {extra}"
                        )
                for p in result["plans"]:
                    lines.append(
                        f"- {p['game']} · {p['node']} · {p['subject']} · {p['state']}。"
                        "只复查原节点，先核对账号、游戏日、活动与未决操作，已领或过期即跳过。"
                    )
                (folder / "design.md").write_text("\n".join(lines) + "\n", "utf8")
                if live:
                    atomic(
                        LIVE / "design.json",
                        dict(design_inbox(), executions=recent_executions(LIVE)),
                    )
                return result
        except LaunchError:
            time.sleep(0.02)
    raise TimeoutError("design handoff busy")
