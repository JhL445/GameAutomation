"""Independent, optional post-settlement state. No currency or inventory actions."""

from dataclasses import asdict, replace

from apps.field_routine import Review
from apps.gear_advice import valid_table
from apps.screening_feedback import gap, publish
from ext_intf import FrameCapture
from ext_intf.control import Command, InputController
from visual_processing.games.genshin_artifacts import detail, grid
from .strategy import grade


def queue(tiles):
    return [(t, {"lock": "existing", "unmarked": "inspect"}.get(t.mark, "review")) for t in tiles]


def bound(report):
    selected = report.get("selection") or {}
    policy = report.get("screening") or {}
    return bool(
        report.get("target_verified")
        and report.get("target")
        and policy.get("target") == report["target"]
        and policy.get("stage")
        and policy["stage"] == selected.get("stage")
        and selected.get("kind") == "artifact"
        and policy.get("rules")
        and valid_table(policy.get("schema", {}), policy["rules"], policy["stage"])
    )


def decide(pair, rules):
    if len(pair) != 2 or not pair[0] or pair[0] != pair[1]:
        return "review", "unconfirmed_detail"
    item, controls = pair[0]
    action, why = grade(item, rules=rules)
    if action in ("lock", "discard") and action not in controls:
        return "review", "missing_action"
    return action, why


def verified(before, after, action):
    return bool(
        before
        and len(after) == 2
        and after[0]
        and after[0] == after[1]
        and action in ("lock", "discard")
        and after[0][0] == dict(before[0], mark=action)
    )


def inspect_batch(session):
    """An uncertain marker is never toggled a second time, even on a later resume."""
    r = session.r
    if (
        r.get("pending")
        or r.get("selection", {}).get("kind") != "artifact"
        or not r.get("events")
        or r["events"][-1].get("scene") != "LOOT"
    ):
        raise Review("screen_before_debit")
    batch = str(r["spent"])
    ledger = r.setdefault("artifact_audit", {})
    if batch in ledger:
        return
    rows = ledger[batch] = []
    session.save()

    def alert(reason, frame, index, count):
        row = gap(
            session.s.incidents,
            "genshin",
            "drops.detail",
            batch,
            reason,
            frame,
            "LOOT" if not index else "ARTIFACT",
            item=index,
            expected=count,
        )
        publish([row])
        session.save()

    def read(trace, reader):
        pair = session.pair(cam)
        for f in pair:
            trace.record(f)
        return pair[-1], [reader(f.pixels) for f in pair]

    def send(trace, frame, op, box, intent):
        session.guard()
        receipt = trace.send(ctrl, Command.for_frame(frame, op, box), intent)
        if receipt.state != "SENT":
            raise Review("unconfirmed_artifact_input")
        session.after = receipt.completed_ns + 450_000_000

    def listed(image):
        return grid(image, session.model, r["balance_after"])

    with (
        FrameCapture(session.profile, reference_1080=True, shared=True, fps=4) as cam,
        InputController(session.profile, allow_elevation=True) as ctrl,
    ):
        trace = session.trace("artifact-grid")
        frame, (tiles, peer) = read(trace, listed)
        if not tiles or tiles != peer:
            alert("金色掉落列表未核实", frame, 0, None)
            return
        if not bound(r):
            alert("培养目标、秘境或筛选标准未对齐", frame, 0, None)
            return
        rules = r["screening"]["rules"]
        for index, (tile, task) in enumerate(queue(tiles), 1):
            row = dict(
                **asdict(tile),
                index=index,
                decision=task,
                mark_after=None,
                grid_frame=frame.frame_id,
                segment=trace.directory.name,
            )
            rows.append(row)
            if task != "inspect":
                if task == "review":
                    alert("初始标记不明", frame, index, len(tiles))
                session.save()
                continue
            trace = session.trace("artifact-select")
            frame, check = read(trace, listed)
            if check != [tiles, tiles]:
                alert("掉落列表已变化", frame, index, len(tiles))
                return
            send(trace, frame, "click_element", tile.box, "inspect_artifact")
            row["segment"] = trace.directory.name

            def panel(image):
                return detail(image, tile.title, rules)

            frame, views = read(trace, panel)
            action, reason = decide(views, rules)
            row.update(decision=action, reason=reason, frame=frame.frame_id)
            trace.append("artifact", decision=action, reason=reason, index=index)
            session.save()
            if not views[0] or views[0] != views[1]:
                # The next regular navigation step has a recovery provider. Do not
                # guess a close button or a toggle on an unseen layout.
                alert("圣遗物详情或可逆标记未核实", frame, index, len(tiles))
                return
            item, controls = views[0]
            row["fields"] = item
            if action in ("lock", "discard"):
                mark = session.trace("artifact-mark")
                frame, fresh = read(mark, panel)
                if fresh != views:
                    alert("操作前圣遗物详情变化", frame, index, len(tiles))
                    return
                row.update(mark_pending=action, mark_segment=mark.directory.name)
                r["pending"] = "artifact"
                session.save()
                send(mark, frame, "click_element", controls[action], action)
                frame, after = read(mark, panel)
                if not verified(views[0], after, action):
                    alert("圣遗物标记待核实，禁止重发", frame, index, len(tiles))
                    raise Review("unverified_artifact_mark")
                r["pending"] = None
                row.update(mark_after=action, receipt_frame=frame.frame_id, mark_pending=None)
                if action == "lock":
                    tiles[index - 1] = replace(tile, mark="lock")
                views = after
            elif reason not in ("policy_hold", "three_initial_lines", "no_criteria"):
                alert(reason, frame, index, len(tiles))
            session.save()
            close = session.trace("artifact-close")
            frame, fresh = read(close, panel)
            if fresh != views:
                alert("详情页变化，停止翻页", frame, index, len(tiles))
                return
            send(close, frame, "escape", None, "back_to_loot")
            frame, check = read(close, listed)
            if check != [tiles, tiles]:
                alert("返回结算页复核失败", frame, index, len(tiles))
                return
        session.save()
