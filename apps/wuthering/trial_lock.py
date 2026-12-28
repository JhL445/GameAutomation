"""Recognize the short trial denial from archived evidence, without altering the source ledger."""

from datetime import date
import re


def denied_before_entry(report, run_id, today, root):
    """A team selection was sent, but the server denied access before combat.

    A missing receipt or an unobserved balance never constitutes evidence.
    The allowance is limited to the first attempt, with no combat/settlement
    directory, an explicit refusal, and no subsequent action except the same
    team start button followed by fresh formation evidence.
    """
    from visual_processing.demonstration import events, load_image
    from visual_processing.games.wuthering import Wuthering
    from visual_processing.games.wuthering_tacet import formation, trial_block

    try:
        if (
            report.get("game") != "wuthering"
            or report.get("mode") != "production"
            or report.get("pending") != "challenge"
            or report.get("spent") != 0
            or report.get("stop") not in ("UNVERIFIED", "TRIAL_LOCKED")
            or report.get("run_id") != run_id
            or not re.fullmatch("[a-f0-9]{32}", run_id)
            or date.fromisoformat(report["day"]) > date.fromisoformat(today)
        ):
            return False
        last, fault = report["events"][-1], report["failure"]
        name = re.fullmatch(r"([0-9]+-single)/one/entry/04", fault["trace"])
        if (
            not name
            or last["action"] != "challenge"
            or last.get("settled")
            or last.get("batch")
            or "balance_after" in last
            or last.get("round_index") != 1
            or last["checkpoints"] != [fault["last_confirmed"]]
            or fault["last_confirmed"]["scene"] != "TEAM"
            or fault["phase"] != "entry"
            or fault["expected"] != "TACET_FIGHT"
            or fault["action"] != "challenge"
        ):
            return False
        base = root / run_id
        folder = base / fault["trace"]
        if (
            not folder.resolve().is_relative_to(base.resolve())
            or {x.name for x in folder.parents[1].iterdir()} != {"entry"}
            or {x.name for x in folder.parent.iterdir()} != {"00", "01", "02", "03", "04"}
        ):
            return False
        team = events(folder.parent / "03")
        command, ack = team[-2]["command"], team[-1]
        if (
            team[-2]["intent"] != "TEAM"
            or command["operation"] != "click_element"
            or ack["event"] != "receipt"
            or ack["state"] != "SENT"
            or ack["session_id"] != command["session_id"]
            or ack["frame_id"] != command["frame_id"]
        ):
            return False
        rows = events(folder)
        allowed = {
            "begin",
            "frame",
            "prediction",
            "route_timeout",
            "trial_block",
            "delegation",
            "external_review",
            "recovery_intent",
            "recovery_input",
        }
        if any(r["event"] not in allowed or r.get("matched") for r in rows):
            return False
        tapped = [r["evidence"] for r in rows if r["event"] == "recovery_input"]
        if len(tapped) > 1 or len(tapped) != sum(r["event"] == "recovery_intent" for r in rows):
            return False
        after = ack["completed_ns"]
        if tapped:
            record = tapped[0]
            op = record["decision"]["command"]
            if (
                record["operation"] != "click_element"
                or record["decision"]["scene"] != "TEAM"
                or op["op"] != "click_element"
                or not (790 <= op["x"] <= 926 and 898 <= op["y"] <= 978)
                or record["pending"]
                or not record.get("completed_ns")
            ):
                return False
            after = record["completed_ns"]
        frames = [e for e in rows if e["event"] == "frame"]
        if len(frames) < 2 or frames[-1]["frame"]["frame_id"] != fault["frame_id"]:
            return False
        model = Wuthering(root.parent / "field-calibration", client_version=report["version"])
        slots = tuple(
            next(r["value"][2] for r in team if r["event"] == "prediction" and r["matched"])
        )
        if len(slots) != 3:
            return False
        for pair, start, denial in (
            (frames[:2], ack["completed_ns"], True),
            (frames[-2:], after, False),
        ):
            a, b = (r["frame"] for r in pair)
            if (
                a["frame_id"] + 1 != b["frame_id"]
                or not start < a["captured_ns"] < b["captured_ns"]
                or (tapped and not denial and a["captured_ns"] - start < 4_000_000_000)
            ):
                return False
            for rec in pair:
                f = rec["frame"]
                if (
                    [f["pid"], f["hwnd"]] != report["launch_owner"][:2]
                    or not f["is_foreground"]
                    or f["source"] != "WGC"
                    or f["session_id"] != ack["session_id"]
                ):
                    return False
                image = load_image(folder, rec)
                if not formation(model, image, slots) or (denial and not trial_block(image)):
                    return False
        return True
    except (OSError, KeyError, IndexError, TypeError, ValueError, StopIteration):
        return False
