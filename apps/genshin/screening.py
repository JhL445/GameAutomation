"""Independent, optional post-settlement state. No currency or inventory actions."""

from copy import deepcopy
from dataclasses import asdict, replace
import re
import time
from subprocess import SubprocessError
from uuid import uuid4

from apps.farm_advice import label, public_source

from apps.field_routine import Review
from apps.gear_advice import valid_table
from apps.screening_feedback import gap, publish
from ext_intf import FrameCapture
from ext_intf.control import Command, InputController
from visual_processing.games.genshin_artifacts import detail, grid, panel_identity

from .strategy import grade


def queue(tiles):
    tasks = []
    for t in tiles:
        task = "existing" if t.mark == "lock" else "review"
        if t.title and t.mark == "unmarked":
            task = "inspect"
        tasks.append((t, task))
    return tasks


def _aligned(report):
    selected = report.get("selection") or {}
    policy = report.get("screening") or {}
    return bool(
        report.get("target_verified")
        and report.get("target")
        and policy.get("target") == report["target"]
        and policy.get("stage")
        and policy["stage"] == selected.get("stage")
        and selected.get("kind") == "artifact"
    )


def bound(report):
    policy = report.get("screening") or {}
    return _aligned(report) and valid_table(
        policy.get("schema", {}), policy.get("rules"), policy["stage"]
    )


def fill_missing(report):
    """Permit read-only inspection of missing rules, never repair corrupt ones in place."""
    if not _aligned(report):
        return False
    plan = report["screening"]
    schema = plan.get("schema")
    if not isinstance(schema, dict) or not isinstance(schema.get("stages"), dict):
        return False
    expected = schema["stages"].get(plan["stage"])
    rules = plan.get("rules")
    if (
        not isinstance(expected, list)
        or not expected
        or not all(map(label, expected))
        or not isinstance(rules, dict)
    ):
        return False
    complete = dict.fromkeys(expected, "review") | rules
    if not valid_table(schema, complete, plan["stage"]):
        return False
    plan["rules"] = complete
    return True


def _can_research(advisor, replay):
    from .live_daily import enabled

    if not replay:
        return enabled(advisor)
    from apps.claude_control import ClaudeControl

    return (
        isinstance(advisor, ClaudeControl)
        and advisor.mode == "replay"
        and advisor.bound_game == advisor.cfg.scope_game == "genshin"
        and advisor.cfg.transport == "channels"
        and advisor.cfg.tool_access == "full"
    )


def _loot_evidence(report, item):
    """Send public game labels only, never the player's rolls, frames or account data."""
    domain = report.get("domain_verified")
    events = report.get("events") or []
    if (
        not isinstance(domain, (list, tuple))
        or len(domain) != 2
        or domain[0] != report["screening"]["stage"]
        or not all(map(label, (*domain, item.get("title"), item.get("slot"))))
        or not events
        or events[-1].get("scene") != "LOOT"
        or events[-1].get("node") != "drops"
        or report.get("pending")
    ):
        return None
    return dict(
        stage=domain[0],
        difficulty=domain[1],
        title=item["title"],
        slot=item["slot"],
        set=item["set"],
        evidence="verified_domain_and_loot_pair",
    )


def supplement(session, item, *, replay=False):
    """One data-only research round per observed set and run, no party or domain change."""
    from scripts.probe_genshin_training import handoff

    report = session.r
    advisor = getattr(session.s, "advisor", None)
    if not _can_research(advisor, replay) or report.get("pending") or not bound(report):
        return False
    plan = report["screening"]
    name, stage, target = item.get("set"), plan["stage"], plan["target"]
    rules = plan["rules"]
    if (
        not all(map(label, (name, stage, target)))
        or len(rules.keys() | {name}) > 2
        or grade(item, rules=rules) != ("review", "no_criteria")
        or name in plan.get("lookups", {})
    ):
        return False

    request = uuid4().hex
    record = dict(state="requested", request=request)
    plan.setdefault("lookups", {})[name] = record
    session.save()  # also deduplicates across resume after an interrupted request
    facts = {"name": target, "artifact": {"sets": [{"stage": stage, "set": name}]}}
    evidence = _loot_evidence(report, item)
    if evidence:
        facts["verified_drop"] = evidence
    options = {"weapon": [], "talent": [], "artifact": [stage]}
    try:
        proposal = handoff(
            advisor.cfg,
            session.folder / "artifact-lookup" / request,
            facts,
            options,
            mode=advisor.mode,
            cancel=advisor.cancel,
            supplement=True,
        )
        if not isinstance(proposal, dict):
            raise ValueError("no screening reply")
        table = proposal.get("artifacts") or {}
        # The source is logged as a citation, never opened by the executor.
        source = next(
            (
                s
                for s in re.findall(r"https://[!-~]+", str(proposal.get("reason", "")))
                if public_source(s)
            ),
            None,
        )
        if (
            source
            and proposal.get("name") == target
            and proposal.get("artifact") == stage
            and not proposal.get("weapon")
            and not proposal.get("talent")
            and isinstance(table, dict)
            and table.keys() == {name}
            and isinstance(table[name], dict)
            and report.get("screening") is plan
            and (plan["target"], plan["stage"]) == (target, stage)
            and plan.get("rules") is rules
            and not report.get("pending")
            and bound(report)
            and not isinstance(rules.get(name), dict)
            and valid_table(plan["schema"], rules | table, stage)
        ):
            rules[name] = deepcopy(table[name])
            record.update(state="accepted", source=source)
        else:
            record.update(state="unresolved")
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, SubprocessError) as exc:
        record.update(state="unresolved", error=type(exc).__name__)
    # Reject any buffered samples that predate the end of the round trip.
    session.after = time.perf_counter_ns()
    session.save()
    return record["state"] == "accepted"


def decide(pair, rules):
    if len(pair) != 2 or not pair[0] or pair[0] != pair[1]:
        return "review", "unconfirmed_detail"
    item, controls = pair[0]
    action, why = grade(item, rules=rules)
    if action not in ("lock", "review"):
        return "review", "invalid_artifact_action"
    if action == "lock" and action not in controls:
        return "review", "missing_action"
    return action, why


def resolve(session, views, title, *, replay=False):
    """Return a local decision. Only a verified new item can trigger data-only research."""
    rules = session.r["screening"]["rules"]
    action, reason = decide(views, rules)
    if (
        reason == "no_criteria"
        and views[0][0].get("title") == title
        and supplement(session, views[0][0], replay=replay)
    ):
        return decide(views, rules)
    return action, reason


def verified(before, after, action):
    return bool(
        before
        and len(after) == 2
        and after[0]
        and after[0] == after[1]
        and action == "lock"
        and after[0][0] == dict(before[0], mark=action)
    )


def same_detail(views):
    return bool(views[0] and views[0] == views[1])


class _Batch:
    """One debited loot row. Navigation can recover without ever repeating a toggle."""

    def __init__(self, session, batch, rows):
        self.session, self.r = session, session.r
        self.batch, self.rows = batch, rows
        self.status = self.r.setdefault("artifact_batches", {})[batch] = {
            "state": "reading",
            "expected": None,
            "visited": 0,
            "detail_pairs": 0,
        }

    def save(self):
        self.status.update(
            visited=sum(bool(row.get("opened")) for row in self.rows),
            detail_pairs=sum("fields" in row for row in self.rows),
            remaining=sum(row["decision"] == "inspect" for row in self.rows),
        )
        self.session.save()

    def alert(self, reason, frame, index=0, *, blocked=False):
        if blocked:
            self.status.update(state="interrupted", stop=reason, stop_index=index)
        row = gap(
            self.session.s.incidents,
            "genshin",
            "drops.detail",
            self.batch,
            reason,
            frame,
            "LOOT" if not index else "ARTIFACT",
            item=index,
            expected=self.status["expected"],
        )
        publish([row])
        self.save()

    def read(self, trace):
        pair = self.session.pair(self.cam)
        for frame in pair:
            trace.record(frame)
        return pair

    def send(self, trace, frame, op, box, intent):
        self.session.guard()
        receipt = trace.send(self.ctrl, Command.for_frame(frame, op, box), intent)
        if receipt.state != "SENT":
            raise Review("unconfirmed_artifact_input")
        self.session.after = receipt.completed_ns + 450_000_000

    def listed(self, pair):
        return [grid(f.pixels, self.session.model, self.r["balance_after"]) for f in pair]

    def grid_pair(self, trace, expected=None):
        """A missing label gets one more pair. Never click through a changed list."""
        for _ in range(2):
            pair = self.read(trace)
            a, b = self.listed(pair)
            trace.append(
                "artifact_grid",
                batch=self.batch,
                frame=pair[-1].frame_id,
                tiles=[[asdict(t) for t in v] if v else None for v in (a, b)],
            )
            if a and a == b:
                return pair[-1], a if expected is None or a == expected else None
        return pair[-1], None

    def views(self, trace, tile):
        """Keep paired OCR separate from the weaker proof needed only for Esc."""
        for _ in range(2):
            pair = self.read(trace)
            proof = [{}, {}]
            views = [
                detail(f.pixels, tile.title, self.rules, evidence=evidence)
                for f, evidence in zip(pair, proof, strict=True)
            ]
            trace.append(
                "artifact_views",
                batch=self.batch,
                x=tile.x,
                frame=pair[-1].frame_id,
                views=[v[0] if v else None for v in views],
                failures=[e if v is None else None for e, v in zip(proof, views)],
            )
            if same_detail(views) and views[0][0].get("title") == tile.title:
                return pair, views
        return pair, views

    @staticmethod
    def dismissible(pair, views, tile):
        if same_detail(views):
            return views[0][0].get("title") == tile.title
        # A title OCR discrepancy cannot authorize marking. If the same +0
        # five-star card is confirmed twice after selection, it can be closed.
        a, b = (panel_identity(f.pixels) for f in pair)
        return bool(a and a == b)

    def mark(self, row, tile, action, before):
        if action != "lock" or decide(before, self.rules)[0] != "lock":
            raise Review("invalid_artifact_lock")
        index = row["index"]
        trace = self.session.trace("artifact-mark")
        pair, fresh = self.views(trace, tile)
        if fresh != before:
            row.update(decision="review", reason="detail_changed")
            self.alert("操作前圣遗物详情变化", pair[-1], index)
            return
        row.update(mark_pending=action, mark_segment=trace.directory.name)
        self.r["pending"] = "artifact"
        self.save()
        self.send(trace, pair[-1], "click_element", fresh[0][1][action], action)
        # A slow toggle may leave the old panel visible. Read again without
        # reissuing the toggle, even if the device did not report a change.
        for _ in range(2):
            pair, after = self.views(trace, tile)
            if verified(before[0], after, action):
                self.r["pending"] = None
                row.update(
                    mark_after=action,
                    receipt_frame=pair[-1].frame_id,
                    mark_pending=None,
                )
                self.tiles[index - 1] = replace(tile, mark="lock")
                self.save()
                return
            if after != before:
                break
        self.alert("圣遗物标记待核实，禁止重发", pair[-1], index, blocked=True)
        raise Review("unverified_artifact_mark")

    def close(self, row, tile):
        # A fresh, stable card suffices to dismiss, even if its substats
        # are unreadable. Never use this weaker signal to authorize a mark.
        trace = self.session.trace("artifact-close")
        pair, views = self.views(trace, tile)
        index = row["index"]
        if not self.dismissible(pair, views, tile):
            if self.listed(pair) == [self.tiles, self.tiles]:
                row["back_frame"] = pair[-1].frame_id
                return True
            self.alert("未确认原圣遗物详情，停止翻页", pair[-1], index, blocked=True)
            return False
        self.send(trace, pair[-1], "escape", None, "back_to_loot")
        frame, check = self.grid_pair(trace, self.tiles)
        if not check:
            self.alert("返回结算页复核失败", frame, index, blocked=True)
            return False
        row.update(back_frame=frame.frame_id, back_segment=trace.directory.name)
        return True

    def inspect(self, row, tile):
        index = row["index"]
        for attempt in (1, 2):
            trace = self.session.trace("artifact-select")
            frame, check = self.grid_pair(trace, self.tiles)
            if not check:
                self.alert("掉落列表已变化", frame, index, blocked=True)
                return False
            row.update(
                attempt=attempt,
                segment=trace.directory.name,
                select_frame=frame.frame_id,
            )
            self.send(trace, frame, "click_element", tile.box, "inspect_artifact")
            pair, views = self.views(trace, tile)
            if self.dismissible(pair, views, tile):
                row["opened"] = True
                break
            if self.listed(pair) != [self.tiles, self.tiles]:
                self.alert("无法确认掉落列表或原详情", pair[-1], index, blocked=True)
                return False
        else:
            row.update(decision="review", reason="select_no_effect")
            self.alert("圣遗物未打开，已确认仍在原列表", pair[-1], index)
            return True

        # mark() re-reads two fresh frames before sending anything after research.
        action, reason = resolve(self.session, views, tile.title)
        row.update(decision=action, reason=reason, frame=pair[-1].frame_id)
        if same_detail(views):
            row["fields"] = views[0][0]
            row["advice"] = grade(row["fields"], rules=self.rules)[0]
        trace.append(
            "artifact",
            decision=action,
            reason=reason,
            index=index,
            batch=self.batch,
            expected=len(self.tiles),
            x=tile.x,
        )
        self.save()
        if action == "lock":
            self.mark(row, tile, action, views)
        elif reason not in ("policy_hold", "off_main_keep", "variable_main_keep", "leave_unlocked"):
            self.alert(reason, pair[-1], index)
        return self.close(row, tile)

    def run(self, cam, ctrl):
        self.cam, self.ctrl = cam, ctrl
        trace = self.session.trace("artifact-grid")
        frame, tiles = self.grid_pair(trace)
        if not tiles:
            self.alert("金色掉落列表未核实", frame, blocked=True)
            return
        self.tiles = list(tiles)
        self.status.update(
            state="screening", expected=len(tiles), grid_segment=trace.directory.name
        )
        # Names may repeat. Preserve all positions and all remaining work even
        # if a later receipt forces us to stop.
        for index, (tile, task) in enumerate(queue(tiles), 1):
            self.rows.append(
                {
                    **asdict(tile),
                    "index": index,
                    "decision": task,
                    "mark_after": None,
                    "grid_frame": frame.frame_id,
                    "segment": trace.directory.name,
                }
            )
        self.save()
        if not fill_missing(self.r):
            self.alert("培养目标、秘境或筛选标准未对齐", frame, blocked=True)
            return
        self.rules = self.r["screening"]["rules"]
        for row, tile in zip(self.rows, self.tiles):
            if row["decision"] == "review":
                self.alert("初始标记或名称不明", frame, row["index"])
            elif row["decision"] == "inspect" and not self.inspect(row, tile):
                return
            self.save()
        self.status["state"] = "traversed"
        self.save()


def inspect_batch(session):
    """Do not replay an old debit or issue the same mark after a restart."""
    r = session.r
    if (
        r.get("pending")
        or r.get("selection", {}).get("kind") != "artifact"
        or not r.get("events")
        or r["events"][-1].get("scene") != "LOOT"
    ):
        raise Review("screen_before_debit")
    key = str(r["spent"])
    ledger = r.setdefault("artifact_audit", {})
    if key in ledger:
        return
    rows = ledger[key] = []
    batch = _Batch(session, key, rows)
    batch.save()
    with (
        FrameCapture(session.profile, reference_1080=True, shared=True, fps=4) as cam,
        InputController(session.profile, allow_elevation=True) as ctrl,
    ):
        batch.run(cam, ctrl)
