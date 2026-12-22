"""Synthetic menu and training fixtures. No files from an actual run are read."""

from dataclasses import asdict, replace
from uuid import uuid4
from apps.claude_control import Binding
from apps.claude_transport import resident
from apps.terra_context import GAMES
from apps.zzz.campaign import RULES
from apps.zzz.strategy import APPROVED, SUNBRINGER
from ext_intf import FrameBuffer
from tests.test_frame_buffer import sample
from visual_processing.levels.zzz import VERSION

CASES = {
    "starrail": (
        "D1.network",
        "LOGIN_NETWORK_ERROR",
        ["ENTRY", "LOGIN_NETWORK_ERROR", "WORLD", "NETWORK_ERROR"],
    ),
    "zzz": (
        "daily.COFFEE_REWARD",
        "COFFEE_REWARD",
        ["CAFE_COUNTER", "CAFE_DIALOG", "COFFEE_REWARD", "WORLD"],
    ),
    "wuthering": (
        "C4.fight",
        "CHALLENGE_FAILED",
        ["FIGHT", "VICTORY", "CHALLENGE_FAILED", "REWARDS"],
    ),
    "nte": ("login", "RECONNECT", ["ENTRY", "RECONNECT", "WORLD", "MONTHLY"]),
    "genshin": ("world", "BLESSING", ["ENTRY", "BLESSING", "WORLD", "REWARDS"]),
}


def replay_binding(*, channels_only):
    configs = {Binding.load(game, "replay") for game in GAMES}
    if len(configs) != 1:
        raise ValueError("Use one bound session throughout the run")
    cfg = configs.pop()
    if channels_only:
        if cfg.transport == "cli":
            raise ValueError("CLI-only configuration cannot test Channels")
        cfg = replace(cfg, transport="channels")
        resident(cfg)  # Fail before the first request if claude-ga is unavailable.
    return cfg


class NextFrame:
    def __init__(self):
        self.calls = 0

    def read(self, *, timeout):
        if self.calls or timeout <= 0:
            raise TimeoutError("No more frames")
        self.calls += 1
        return sample(2)


def disc_case():
    return (
        dict(
            schema="zzz-plan/v1",
            game="zzz",
            request_id=uuid4().hex,
            day="2026-01-01",
            version=VERSION,
            target=SUNBRINGER.target,
            budget=120,
            snapshot={"target": SUNBRINGER.target, "stage": None, "training": None},
            options=[dict(asdict(plan), rules=RULES[plan.kind]) for plan in APPROVED.values()],
        ),
        sample(1),
        {"stage": SUNBRINGER.stage},
    )


def summary(agent):
    rec = agent.records[-1]
    return dict(
        verified=rec.get("session_verified", False),
        transport=rec.get("transport"),
        frame_read=rec.get("frame_read"),
        channel_ref=rec.get("channel_ref"),
    )


def replay(request, frame, truth, advisor, reader=None, *, frames=None):
    """Use the regular IA provider. Reading the image is entirely optional."""
    decision = (
        advisor(
            request,
            frame=frame,
            read_next=reader.read if reader else None,
            frames=frames,
        )
        or {}
    )
    result = summary(advisor)
    verified = (
        result["verified"]
        and result["transport"] == "channels"
        and decision.get("request_id") == request["request_id"]
        and decision.get("target") == request["target"]
    )
    result.update(
        game="zzz",
        frame=frame.frame_id,
        fields_withheld=["training", "stage", "attributes"],
        stage_match=decision.get("stage") == truth["stage"],
    )
    # A correct stage is guessable from the options. Score tool use separately.
    result["ok"] = bool(verified and result["frame_read"] and result["stage_match"])
    if frames is not None:
        detail = advisor.records[-1] if advisor.records else {}
        result["frame_transport"] = detail.get("frame_transport")
        if detail.get("frame_transport") == "native":
            reads = result["frame_reads"] = detail.get("frame_reads", [])
            views = {row["view"]: row["frame_id"] for row in reads}
            result["ok"] = bool(
                result["ok"]
                and views.get("history") == frame.frame_id
                and views.get("latest", 0) > frame.frame_id
            )
            return result
    if reader is not None or frames is not None:
        audit = advisor.records[-1].get("recapture", {}) if advisor.records else {}
        count = reader.calls if reader else int(bool(audit.get("to_frame")))
        result.update(recapture=audit, reads_by_ia=count)
        result["ok"] = bool(
            result["ok"]
            and count == 1
            and audit.get("choice") == "recapture"
            and audit.get("frame_read")
            and audit.get("verified")
            and audit["channel_ref"] != result["channel_ref"]
        )
    return result


def stream_replay(req, first, truth, agent):
    stream = FrameBuffer("zzz", origin="REPLAY")
    try:
        for f in (first, sample(2), sample(3)):
            stream.publish(f)
        return replay(req, first, truth, agent, frames=stream.reader)
    finally:
        stream.close()
