"""End-of-round recheck requests. No desktop, model, input or daily runner here."""

import time
from contextlib import nullcontext
from uuid import UUID

from apps.growth import atomic, read
from apps.learning import GAMES


def seal(run, rows, *, cancelled=False):
    """Called by the foreground owner after the last release, never by a reviewer."""
    from apps.learning_queue import LIVE, publish

    if not rows or not set(rows) <= set(GAMES) or UUID(run).hex != run:
        raise ValueError("invalid primary round")
    folder = LIVE / run
    # A first-window block has no release worker. Still preserve the run.
    folder.mkdir(parents=True, exist_ok=True)
    statuses = {g: row["status"] for g, row in rows.items()}
    released = all(s in ("done", "review", "skipped") for s in statuses.values())
    atomic(
        folder / "primary.json",
        dict(
            run=run,
            games=statuses,
            ended=time.time(),
            not_started=[
                g
                for g, r in rows.items()
                if r.get("status") == "cancelled" and r.get("message") == "未启动"
            ],
            cancelled=bool(cancelled),
            released=released and not cancelled,
        ),
    )
    publish(folder)


def reduce_round(folder, report):
    """Pure reduction. The last returning reviewer may publish the first ticket."""
    primary = read(folder / "primary.json")
    order = primary.get("games", {})
    if primary.get("run") != folder.name or not order:
        return dict(state="await_primary")
    if not primary.get("released") or not set(report["games"]) <= set(order):
        return dict(state="stopped")
    end = read(folder / "dispatch.json").get("state")
    if end in ("cancelled", "timed_out") and report["waiting"]:
        return dict(state=end, waiting=report["waiting"])
    if report["waiting"]:
        return dict(state="await_reviews")
    jobs = {game: read(folder / ("queue-" + game) / "result.json") for game in report["games"]}
    receipts = {game: _receipt(folder / ("queue-" + game) / "recheck.json") for game in jobs}
    batch = schedule(order, jobs, receipts, replay=False, now=time.time())
    if end in ("paused", "cancelled", "timed_out"):
        batch.update(state=end, next=None)
    return batch


def _receipt(path):
    if not path.exists():
        return None
    record = read(path)
    if record.get("state") in ("verified", "already_claimed") and not record.get("proof"):
        return {"state": "interrupted"}
    return record or {"state": "interrupted"}


def schedule(order, jobs, receipts, *, replay, now):
    """Shared round barrier for inert simulations and live dispatch.

    Historical jobs can yield only a replay_only action. Never copy a replay
    ticket or decision into the live job directory.
    """
    if not order:
        return dict(state="await_primary")
    if (
        not set(order) <= set(GAMES)
        or not set(jobs) <= set(order)
        or any(s not in ("done", "review", "skipped") for s in order.values())
    ):
        return dict(state="stopped")
    for game, status in order.items():
        if status != "skipped" and not jobs.get(game, {}).get("finished"):
            return dict(state="await_reviews")
    mode = "replay" if replay else "live"
    state = "historical_only" if replay else "after_primary"
    tickets = []
    for game, status in order.items():
        if status == "skipped":
            continue
        job = jobs[game]
        if (
            job.get("game") != game
            or job.get("backlog_only")
            or job.get("replay") is not replay
            or job.get("errors")
            or not job.get("finished")
            or not job.get("binding")
            or not job.get("selected")
        ):
            continue
        for row in job["rows"]:
            review, plan = row.get("review", {}), row.get("plan", {})
            if (
                row["key"] != job["selected"]
                or row["game"] != game
                or row["mode"] != mode
                or row.get("backlog")
                or row.get("repeated")
                or not row.get("attempted")
                or row["signal"] != "missed_reward"
                or row["decision"] != "RECHECK"
                or not review.get("frame_read")
                or not review.get("request")
                or not review.get("ref")
                or plan.get("state") != state
                or plan.get("request") != review["ref"]
                or plan.get("game") != game
                or plan.get("observed_at") != row["at"]
                or plan.get("subject") != row["subject"]
                or plan.get("action") != "recheck_only"
                or plan.get("auto_start") is not False
                or plan.get("budget") != 0
                or plan.get("evidence") != row["key"]
                or plan.get("node") != row["node"]
            ):
                continue
            ticket = dict(
                game=game,
                node=row["node"],
                evidence=row["key"],
                request=review["ref"],
                subject=row["subject"],
                observed_at=row["at"],
                until=row["until"],
                initiated_by="ext_agent",
                action="replay_only" if replay else "recheck_only",
                budget=0,
            )
            if not replay and job.get("scope"):
                ticket["scope"] = job["scope"]
            receipt = receipts.get(game)
            if receipt is not None:
                outcome = receipt.get("state")
                ticket["state"] = (
                    outcome
                    if receipt.get("ticket") == ticket
                    and outcome
                    in {
                        "running",
                        "blocked",
                        "verified",
                        "already_claimed",
                        "expired",
                        "needs_review",
                    }
                    else "interrupted"
                )
            elif ticket["until"] <= now:
                ticket["state"] = "expired"
            else:
                ticket["state"] = "queued"
            tickets.append(ticket)
            break
    if any(t["state"] in ("running", "interrupted", "blocked") for t in tickets):
        return dict(state="paused", tickets=tickets)
    for ticket in tickets:
        if ticket["state"] == "queued":
            return dict(state="ready", next=ticket["game"], tickets=tickets)
    # A completed scheduling pass says nothing about rewards actually received.
    return dict(
        state="finished",
        tickets=tickets,
        verified=[t["game"] for t in tickets if t["state"] == "verified"],
        already_claimed=[t["game"] for t in tickets if t["state"] == "already_claimed"],
        unresolved=[t["game"] for t in tickets if t["state"] in ("expired", "needs_review")],
    )


def checked_result(ticket, result):
    """Validate a local adapter's evidence before reporting a positive outcome.

    The game adapter validates account, day and event in memory. Keep only
    frame references and normalized UI states here, never account details.
    """
    if not isinstance(result, dict):
        return (result if result in ("needs_review", "expired") else "needs_review"), {}
    if (
        ticket["action"] != "recheck_only"
        or result.get("state") not in ("verified", "already_claimed")
        or result.get("evidence") != ticket["evidence"]
        or result.get("game") != ticket["game"]
        or result.get("request") != ticket["request"]
        or result.get("scope_verified") is not True
        or result.get("pending") is not False
    ):
        return "needs_review", {}

    def pair(key, state):
        view = result.get(key)
        if not isinstance(view, dict) or view.get("state") != state:
            return None
        a, b = view.get("first"), view.get("last")
        if type(a) is int and type(b) is int and a >= 0 and b == a + 1:
            return [a, b]

    after = pair("after", "claimed")
    if not after:
        return "needs_review", {}
    if result["state"] == "already_claimed":
        if result.get("sent") is False:
            return "already_claimed", dict(after=after)
        return "needs_review", {}
    before = pair("before", "claimable")
    if (
        before
        and result.get("sent") is True
        and result.get("free") is True
        and result.get("receipt_frame") == before[-1]
        and before[-1] < after[0]
    ):
        return "verified", dict(before=before, after=after, receipt_frame=before[-1])
    return "needs_review", {}


def serve_next(run, runner, cancel, *, locked=False):
    """Consume at most one request through a scoped LA adapter, never a full daily.

    The adapter must recheck ownership, day, event, pending operations and
    free claim receipts on fresh frames. An interrupted dispatch is not retried.
    """
    from apps.learning_queue import LIVE, collect, publish
    from ext_intf.windows import launch_lock

    if UUID(run).hex != run:
        raise ValueError("invalid round")
    folder = LIVE / run
    with nullcontext() if locked else launch_lock("launcher.sweep"):
        batch = reduce_round(folder, collect(folder))
        if cancel.is_set() or batch["state"] != "ready":
            return None
        ticket = next(t.copy() for t in batch["tickets"] if t["state"] == "queued")
        ticket.pop("state")
        if ticket["action"] != "recheck_only":
            raise ValueError("historical tasks have no live adapter")
        path = folder / ("queue-" + ticket["game"]) / "recheck.json"
        path.touch(exist_ok=False)
        atomic(path, dict(ticket=ticket, state="running"))
        status, proof = "blocked", {}
        try:
            if not cancel.is_set() and time.time() < ticket["until"]:
                result = runner.recheck_only(ticket.copy(), cancel)
                if not cancel.is_set() and runner.released(ticket["game"]) is True:
                    status, proof = checked_result(ticket, result)
        finally:
            atomic(path, dict(ticket=ticket, state=status, proof=proof, finished=time.time()))
            from apps.learning_queue import close_case, HOME

            if status in ("verified", "already_claimed"):
                try:
                    close_case(HOME, ticket, status, proof)
                except OSError as exc:
                    # The immutable recheck receipt must still prevent another input.
                    atomic(path.with_name("archive-error.json"), dict(error=type(exc).__name__))
            publish(folder)
        return status


def finish_round(run, cancel, *, locked=False, runner=None, wait=300, update=print):
    """Only the foreground owner waits at the barrier. Never arm a late worker."""
    from apps.learning_queue import LIVE, collect, publish
    from ext_intf.windows import launch_lock

    if UUID(run).hex != run or not (LIVE / run / "primary.json").is_file():
        raise ValueError("unsealed round")
    folder = LIVE / run
    deadline = time.monotonic() + wait
    with nullcontext() if locked else launch_lock("launcher.sweep"):
        while True:
            batch = reduce_round(folder, collect(folder))
            state = batch["state"]
            if cancel.is_set():
                state = "cancelled"
                break
            if state == "await_reviews":
                left = deadline - time.monotonic()
                if left <= 0:
                    state = "timed_out"
                    break
                cancel.wait(min(0.5, left))
                continue
            if state != "ready":
                break
            if runner is None:
                from apps.recheck_live import RewardRunner

                runner = RewardRunner(folder, update)
            update(f"主轮全部结束，专项复查 {batch['next']}")
            try:
                serve_next(run, runner, cancel, locked=True)
            except Exception as exc:
                update("专项复查已暂停 " + type(exc).__name__)
                state = "paused"
                break
        atomic(folder / "dispatch.json", dict(state=state, ended=time.time()))
        return publish(folder)["rechecks"]
