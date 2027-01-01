"""Offline handback and delivery proofs; no model, controller, or game process."""

from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from apps.claude_channel import deliver, event_hash, validate_event
from apps.claude_transport import check_delivery
from apps.executor_repair import SITES, RecoveryLane, Repair, repair_event
from apps.growth import atomic, read
from apps.repair_context import handoff, offer, verified_reads
from apps.repair_sites import allow_cafe
from tests.test_frame_buffer import sample


def dialog():
    frame = sample(2)
    site = SITES["zzz"]
    fields = {"clicks": 1, "speaker": 942, "dark": 906, "continue_arrow": 1}
    event, _, digest = repair_event(
        "zzz",
        site.node,
        site.intent,
        site.pages,
        frame,
        fields=fields,
        mode="replay",
        recent=[["next_dialog", "SENT"]],
    )
    return event, frame, digest, fields


class WindowTests(TestCase):
    def test_resolve_game_nodes_and_keep_last_four(self):
        for game, site in SITES.items():
            recent = [(f"op{i}", "SENT") for i in range(6)]
            out = handoff(game, site, {"phase": "pay"}, recent)
            self.assertTrue(out["node"]["edges"])
            self.assertTrue(out["node"]["level"])
            self.assertEqual("op2", out["recent"][0]["op"])
            if game == "silverpalace":
                self.assertEqual("settle.PAY", out["state"])
                self.assertEqual("seek.SEEK", handoff(game, site, {"phase": "seek"})["state"])
            with self.assertRaises(ValueError):
                handoff(game, site, {}, [("untrusted label", "SUCCESS")])

    def test_both_views_bound_latest_required(self):
        e, t, *_ = dialog()
        r = {}
        e, b = offer(r, e, t, sample(1))
        validate_event(e)
        r["event"] = e
        self.assertFalse(b.reader.trigger.pixels.flags.writeable)
        for view in ("history", "latest"):
            item = b._view(view, e, None)
            item.pop("data")
            r["frame_reads"].append(item)
            self.assertEqual(view == "latest", verified_reads(r, t))
        self.assertFalse(verified_reads(r, sample(3)))
        for i in (0, 1):
            changed = deepcopy(r)
            changed["frame_reads"][i]["sha256"] = "invalid"
            self.assertFalse(verified_reads(changed, t))
        del r["event"]["data"]["frame_source"]
        self.assertFalse(verified_reads(r, t))

    def test_never_offer_other_owner_or_future_images(self):
        e, t, *_ = dialog()
        for prior in (t, sample(3), replace(sample(1), session_id="other")):
            with self.assertRaises(ValueError):
                offer({}, e, t, prior)
        one, bridge = offer({}, e, t)
        validate_event(one)
        with self.assertRaises(ValueError):
            bridge._view("history", one, None)

    def test_ledger_change_and_pending_disarm(self):
        e, t, digest, f = dialog()

        def trial():
            return Repair(
                "zzz",
                "replay",
                t,
                t.captured_ns,
                e["ref"],
                "CAFE_DIALOG",
                "'next_dialog' if clicks > 0 else None",
                "next_dialog",
                digest,
                basis=(("clicks", 1),),
            )

        logs = []
        lane = RecoveryLane("zzz")
        lane.trial = trial()

        def log(kind, **data):
            logs.append((kind, data))

        self.assertIsNone(
            lane.pair([sample(3), sample(4)], [f, dict(f, clicks=2)], pending=False, log=log)
        )
        self.assertEqual(logs[-1][1]["reason"], "controller_changed")
        lane.trial = trial()
        lane.observe(sample(3), f, pending=True, authorize=allow_cafe, log=log)
        self.assertIsNone(lane.trial)
        self.assertEqual(logs[-1][0], "repair_expired")
        lane.trial = trial()
        self.assertEqual(
            "next_dialog",
            lane.pair([sample(3), sample(4)], [f, f], pending=False, log=log),
        )
        self.assertIsNone(lane.trial)


class DispatchTests(TestCase):
    def test_distinguish_missing_delivery_rejection_and_slow_response(self):
        e, *_ = dialog()
        with TemporaryDirectory() as d:
            root = Path(d)
            for name in ("host", "identity"):
                atomic(root / (name + ".json"), {"game": "zzz", "session": "sid"})
            key = event_hash(e)
            self.assertFalse(check_delivery(root, e["ref"], key, 1))
            with self.assertRaises(TimeoutError):
                check_delivery(root, e["ref"], key, 12)
            sent = []
            bad = {**e, "preview": None}
            atomic(root / "pending.json", bad)
            deliver(root, "sid", sent.append)
            self.assertFalse(sent)
            self.assertEqual(read(root / "delivery-error.json")["error"], "ValueError")
            with self.assertRaises(ConnectionError):
                check_delivery(root, e["ref"], event_hash(bad), 1)
            other, *_ = dialog()
            atomic(root / "pending.json", other)
            deliver(root, "sid", sent.append)
            deliver(root, "sid", sent.append)
            self.assertEqual(len(sent), 1)
            self.assertTrue(check_delivery(root, other["ref"], event_hash(other), 20))
