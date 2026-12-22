"""In-memory channel client for synthetic training cases, with a temporary mailbox."""

import time
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from apps.claude_channel import SCENE, validate_answer, validate_event
from apps.genshin.growth import PRIORITY, TrainingStore, select
from apps.growth import atomic, read
from scripts.claude_channel_host import status


def event_for(facts, choices, ref):
    # Project a narrow schema, never forward the trace, account or arbitrary text.
    target = {"name": facts["name"], "level": facts["level"]}
    for kind in ("weapon", "talent"):
        panel = facts.get(kind) or {}
        target[kind] = {
            "name": panel.get("name"),
            "rows": [
                {k: row.get(k) for k in ("stage", "amount", "open", "status", "skill")}
                for row in panel.get("rows", [])
                if row["stage"] in choices[kind]
            ],
            "confirmed_open": choices["open_" + kind],
        }
    target["artifact"] = [
        {k: row[k] for k in ("stage", "set")} for row in facts["artifact"]["sets"]
    ]
    return {
        "game": "genshin",
        "mode": "replay",
        "ref": ref,
        "scene": SCENE,
        "target": target,
        "options": list(dict.fromkeys(stage for kind in PRIORITY for stage in choices[kind])),
        "expires": time.time() + 55,
    }


class ChannelAdvisor:
    """A single outstanding request. Match the reply before passing it to the IA."""

    def __init__(self, root, cfg):
        self.root, self.cfg = root, cfg
        self.ref = "GA-CH-" + uuid4().hex[:12].upper()
        self.record = {
            "ref": self.ref,
            "transport": "channels",
            "game": "genshin",
            "mode": "replay",
            "status": "not_requested",
            "session_verified": False,
            "model_source": "claude_code",
            "effort": cfg.effort,
            "web_visible": None,
            "mobile_visible": None,
        }

    def __call__(self, facts, choices):
        if self.record["status"] != "not_requested":
            raise RuntimeError("No retransmission")
        if status(self.root, self.cfg) != "ready":
            raise RuntimeError("No matching host")
        event = event_for(facts, choices, self.ref)
        validate_event(event)
        start = time.monotonic()
        pending = self.root / "pending.json"
        self.record.update(status="waiting", requested=time.time())
        atomic(pending, event)
        try:
            while time.monotonic() - start < 55 and time.time() < event["expires"]:
                receipt = read(self.root / (self.ref + ".json"))
                if not receipt:
                    if (self.root / "ended.json").exists():
                        raise RuntimeError("Session closed")
                    time.sleep(0.04)
                    continue
                sent = read(self.root / "sent.json")
                if (
                    receipt.get("session") != self.cfg.resume
                    or sent.get("ref") != self.ref
                    or not self.record["requested"]
                    <= sent["at"]
                    <= receipt["at"]
                    <= event["expires"]
                ):
                    raise ValueError("Mismatched delivery")
                answer = validate_answer(event, receipt["response"])
                self.record.update(
                    status="received",
                    session_verified=True,
                    response=answer,
                    dispatch_ms=round(1000 * (sent["at"] - self.record["requested"])),
                    sent_to_hook_ms=round(1000 * (receipt["at"] - sent["at"])),
                )
                if answer["choice"] == "defer":
                    self.record["status"] = "deferred"
                    return None
                advice = {
                    k: answer["choice"] if answer["choice"] in choices[k] else None
                    for k in PRIORITY
                }
                # Never count a local override as a correct external answer.
                if select(facts, advice)["stage"] != answer["choice"]:
                    self.record["status"] = "rejected"
                    raise ValueError("Unconfirmed opening or wrong priority")
                return {"name": facts["name"], "reason": answer["reason"], **advice}
            self.record["status"] = "timeout"
            raise TimeoutError("No verified channel reply")
        finally:
            self.record["wall_ms"] = round(1000 * (time.monotonic() - start))
            if read(pending).get("ref") == self.ref:
                pending.unlink(missing_ok=True)


def replay(root, cfg, facts):
    advisor = ChannelAdvisor(root, cfg)
    with TemporaryDirectory(prefix="ga-channel-") as tmp:
        store = TrainingStore(Path(tmp), "replay")
        result = store.save(facts, advisor=advisor)
        # Reuse the isolated cache. No additional request on a cache miss or error.
        cached = store.save(facts) if result["origin"] == "Claude" else None
    rec = advisor.record
    local = select(facts)["stage"]
    rec.update(
        local_reference=local,
        origin=result["origin"],
        final_stage=result["suggestion"]["stage"],
        cache_origin=cached["origin"] if cached else None,
        game_input=False,
        matched=result["origin"] == "Claude" and rec["response"]["choice"] == local,
    )
    if rec["status"] in ("waiting", "not_requested"):
        rec["status"] = "unverified"
    atomic(root / (advisor.ref + ".report.json"), rec)
    return rec
