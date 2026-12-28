"""Low-risk fixes. A label is never an input, and a replay branch stays offline."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import re
import subprocess
import sys
import time

from apps.growth import atomic, read
from dataset_paths import PROJECT


def calendar_proof(frame, cards):
    """Bind the title to a full calendar, not a sidebar entry or one claim button."""
    from apps.recheck_calendar import slot, TAKEN, LATER

    if not slot(cards):
        return None
    states = [0 if x in TAKEN else 2 if x in LATER else 1 for x in cards]
    if sorted(states) != states or states.count(1) > 1 or 0 not in states:
        return None
    return dict(
        session=frame.session_id,
        frame=frame.frame_id,
        digest=sha256(frame.pixels.tobytes()).hexdigest(),
        states=states,
    )


def alias_key(game, node, name):
    return sha256(f"{game}/{node}/{name}".encode()).hexdigest()[:24]


def alias_path(home, game, node, name):
    return Path(home) / "aliases" / game / (alias_key(game, node, name) + ".json")


def matches(rule, game, node, name, proof, *, at=None):
    from apps.learning import EXCLUDE, label

    return bool(
        proof
        and name
        and name == label(name)
        and not EXCLUDE.search(name)
        and rule.get("kind") == "signin_calendar"
        and rule.get("game") == game
        and rule.get("name") == name
        and rule.get("node") == node
        and rule.get("expires", 0) > (time.time() if at is None else at)
        and len(proof.get("states", ())) == 7
        and proof["states"] == sorted(proof["states"])
        and set(proof["states"]) <= {0, 2}
        and proof["states"].count(0) >= rule.get("minimum_claimed", 1)
    )


def recognizes(home, game, node, name, proof):
    """Only suppress a repeated discovery with a fully read, already claimed calendar."""
    path = alias_path(home, game, node, name)
    rule = read(path)
    if not matches(rule, game, node, name, proof):
        return False
    count = proof["states"].count(0)
    if count > rule.get("minimum_claimed", 1):
        # Preserve the original expiry and independent proofs. A reset after
        # further progress must not hide behind yesterday's watermark.
        try:
            atomic(path, dict(rule, minimum_claimed=count))
        except OSError:
            return False
    return True


def alias(row, home):
    """Compile the literal supplied by the EA and verify unseen sessions before reuse."""
    game, node = row["game"], row["node"]
    match = re.search(r"\|别名\|([^|]{2,40})$", row["reason"])
    if (
        not match
        or match[1] != row["subject"]
        or row["signal"] != "event_candidate"
        or not row.get("review", {}).get("frame_read")
    ):
        return dict(state="rejected", cause="unverified_label")
    name = match[1]
    # Discovery memory lives longer than a daily payment or a 24 h inbox
    # item. The expiry is fixed to the original evidence, never sliding.
    rule = dict(
        kind="signin_calendar",
        game=game,
        node=node,
        name=name,
        expires=min(row["until"] + 6 * 86400, time.time() + 7 * 86400),
        source=row["review"]["ref"],
        action_authority=False,
    )
    samples = row.get("calendars", [])
    if (
        len(samples) < 2
        or len(set(p["session"] for p in samples)) != len(samples)
        or len(set(p["digest"] for p in samples)) != len(samples)
        or samples[0]["session"] != row["first"]["session_id"]
        or samples[0]["frame"] != row["first"]["frame_id"]
    ):
        return dict(state="needs_sample", cause="need_independent_calendar")
    if not all(matches(rule, game, node, name, p) for p in samples):
        return dict(state="rejected", cause="calendar_mismatch")
    negatives = [
        (game, node, name + "新", samples[-1]),
        (game, node, name, None),
        (game, "other", name, samples[-1]),
        (game, node, name, {"states": [0] * 6 + [1]}),
    ]
    if any(matches(rule, *case) for case in negatives):
        return dict(state="rejected", cause="negative_hit")
    rule["minimum_claimed"] = max(p["states"].count(0) for p in samples)
    rule["verified_sessions"] = len(samples)
    path = alias_path(home, game, node, name)
    atomic(path, rule)
    return dict(
        state="verified",
        kind="calendar_alias",
        label=name,
        held=len(samples) - 1,
        synthetic_negative=len(negatives),
        expires=rule["expires"],
        action_authority=False,
    )


def add_page_gap(journal):
    """Replay-only fixtures. Only the trigger is visible during diagnosis."""
    from apps.learning import Finding, observe
    from scripts.author_la_branches import TASKS, load

    if not journal.replay:
        raise ValueError("Fixture in production")
    case = TASKS[journal.game]
    trigger = load(journal.game, case.train)[0]
    observe(case.node, trigger, case.observed, Finding("page_gap", case.intent))
    (row,) = [r for r in journal.rows.values() if r["signal"] == "page_gap"]
    row.update(intent=case.intent, pages=list(case.expected))


def recover_reply(cfg, folder):
    """Reconcile a saved authoring response locally. Never dispatch a second request."""
    from apps.claude_authoring import attest, source_hint
    from apps.claude_channel import event_hash, validate_answer
    from apps.claude_context import transcript
    from apps.claude_transport import resident
    from ext_intf.windows import launch_lock

    path = folder / "receipt.json"
    record = read(path)
    event = record["event"]
    game = cfg.scope_game
    ref, digest = event["ref"], event_hash(event)
    if (
        event["game"] != game
        or event["mode"] != "replay"
        or record["binding"] != digest
        or event["options"] != ["propose_patch", "hold"]
        or "answer" in record
        or source_hint(game)[1] != record["source_sha256"]
    ):
        raise ValueError("unverified branch request")
    with launch_lock("channel.replay." + cfg.resume):
        root = resident(cfg)
        receipt = read(root / (ref + ".json"))
        sent = read(root / "sent.json")
        if (
            receipt.get("session") != cfg.resume
            or receipt.get("binding") != digest
            or sent.get("ref") != ref
            or sent.get("binding") != digest
            or read(root / "fetched.json").get("binding") != digest
            or event_hash(read(root / "pending.json")) != digest
            or receipt.get("rejected")
            or not event["expires"] - 88 <= sent["at"] <= receipt["at"] < event["expires"]
        ):
            raise ValueError("missing matching sent, fetched and receipt evidence")
        answer = validate_answer(event, receipt["response"]).copy()
        answer.pop("ref")
        with transcript(cfg.resume).open("rb") as log:
            log.seek(max(0, log.seek(0, 2) - 8 * 1024 * 1024))
            if log.tell():
                log.readline()
            lines = log.read().decode("utf8").splitlines()
        audit = attest(lines, cfg.resume, receipt, event)
        atomic(folder / "interrupted.json", record)
        record.update(
            answer=answer,
            audit=audit,
            transport=dict(
                transport="channels",
                channel_ref=ref,
                frame_read=True,
                session_verified=True,
                cli_wall_ms=round(1000 * (receipt["at"] - sent["at"])),
                timing_basis="sent_to_receipt",
            ),
        )
        atomic(path, record)
        return record


def author(row, cfg, job, *, restore=False):
    """An explicit BRANCH request opens a second, scoped source-and-frame call."""
    from apps.recovery import Supervisor
    from apps.terra import preview
    from scripts.author_la_branches import TASKS, load, identity
    from scripts.verify_la_branches import evaluate

    game = row["game"]
    case = TASKS[game]
    if (
        row["mode"] != "replay"
        or row["signal"] != "page_gap"
        or row["decision"] != "BRANCH"
        or not row.get("review", {}).get("frame_read")
        or cfg.scope_game != game
        or (row["node"], row["intent"], tuple(row["pages"]))
        != (case.node, case.intent, case.expected)
    ):
        raise ValueError("unbound offline repair")
    frames = load(game, case.train)
    if sha256(preview(frames[0].pixels)).hexdigest() != row["image"]:
        raise ValueError("different trigger")
    root = job / "branch"
    folder = root / game
    if restore:
        record = recover_reply(cfg, folder)
    else:
        owner = Supervisor(game, context={"intent": case.intent})
        try:
            record = owner.window(case.node).propose_branch(
                frames[0], cfg, expected=case.expected, pending=False, folder=folder
            )
        finally:
            owner.finish()
    audit = record["audit"]
    result = dict(
        kind="page_branch",
        ref=record["event"]["ref"],
        source_read=audit["source_read"],
        reads=audit["reads"],
        ms=record["transport"]["cli_wall_ms"],
    )
    if record["answer"]["choice"] != "propose_patch":
        return dict(result, state="needs_sample", cause="agent_declined")
    manifest = dict(
        training=identity(frames),
        verified=True,
        digest=sha256((folder / "receipt.json").read_bytes()).hexdigest(),
    )
    atomic(root / "manifest.json", manifest)
    learned = evaluate(root, game, manifest, True)
    atomic(root / "validation.json", {game: learned})
    if not learned.get("validation", {}).get("resumed"):
        return dict(result, state="rejected", cause="training_gate")
    # Reopen only the frozen local branch in a new process with no outer agent.
    subprocess.run(
        [
            sys.executable,
            "-B",
            "-m",
            "scripts.learning_worker",
            job.parent.name,
            game,
            "--replay",
            "--holdout",
        ],
        cwd=PROJECT,
        timeout=75,
        check=True,
    )
    proof = read(root / "holdout.json")
    held = proof.get("tests", [])
    neg = proof.get("negative", [])
    passed = sum(t.get("resumed") is True for t in held)
    hits = sum(t.get("hit") is True for t in neg)
    ok = (
        held
        and neg
        and passed == len(held)
        and not hits
        and proof.get("unchanged")
        and proof.get("external_calls") == 0
    )
    return dict(
        result,
        state="verified" if ok else "rejected",
        held=len(held),
        passed=passed,
        negative=len(neg),
        hits=hits,
        action_authority=False,
    )


def holdout(job, game):
    from scripts.verify_la_branches import evaluate

    root = job / "branch"
    if (root / "holdout.json").exists():
        raise ValueError("already evaluated")
    proof = evaluate(root, game, read(root / "manifest.json"), False)
    atomic(root / "holdout.json", proof)
