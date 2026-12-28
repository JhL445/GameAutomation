"""Foreground-only end-of-round adapter. No daily runner, battle or spending route."""

from __future__ import annotations

import asyncio
from collections import Counter
from datetime import datetime, timezone
import time

from apps.growth import atomic, read
from apps.learning import EXCLUDE, label
from apps.recheck_calendar import Claim, Page, PAID, at, lines_on, native_page, rail_page, text_page
from apps.recheck_scope import game_day, valid
from dataset_paths import DATASET, PROJECT


def button(obs, key, kind, name=None):
    hits = [e for e in obs.elements if e["id"] == key and (not name or e.get("label") == name)]
    return Page(kind, box=tuple(hits[0]["box_client"])) if len(hits) == 1 else Page()


def event_tab(game, title, lines, pending):
    """OCR navigates only the exact left-hand activity entry. No generic confirm."""
    text = [("".join(line.text.split()), line.box_client) for line in lines]
    if any(PAID.search(t) for t, _ in text):
        return Page()
    if pending:
        receipt = any(t in ("获得奖励", "获得物品", "获得道具", "恭喜获得") for t, _ in text)
        close = [
            b
            for t, b in text
            if t in ("点击空白处关闭", "点击空白区域关闭", "点击空白处继续") and b[1] > 680
        ]
        return Page("dismiss", box=tuple(close[0])) if receipt and len(close) == 1 else Page()
    if game not in ("zzz", "genshin", "wuthering") or not any(
        t
        in (
            "活动",
            "活动一览",
            "活动总览",
            "活动详情",
            "推荐活动",
            "活动面板",
            "福利",
            "福利中心",
            "福利活动",
            "丽都嘉年华",
        )
        for t, _ in text
    ):
        return Page()
    hits = [b for t, b in text if label(t) == title and b[2] < 650 and b[1] > 105]
    return Page("tab", box=tuple(hits[0])) if len(hits) == 1 else Page()


class Reader:
    """Use each game's existing login and menu recognition; bypass daily plans."""

    def __init__(self, profile, window, folder, guard):
        from visual_processing import VisualProcessor, WindowsOCR

        self.game = game = profile.game
        self.ocr = WindowsOCR()
        self.vp = (
            VisualProcessor(model=PROJECT / "models/starrail/relic-v1.npz")
            if game == "starrail"
            else None
        )
        owner = (window.pid, window.hwnd, window.process_started)
        if game == "wuthering":
            from apps.field_live import LivePort
            from apps.sweep_routes import login

            self.port = LivePort(game, folder, guard)
            if self.port.owner != owner or login(self.port, guard) not in (None, "WORLD"):
                raise RuntimeError("field_login")
        if game == "genshin":
            from apps.genshin.live_daily import Session
            from apps.recovery import Supervisor
            from scripts.run_field import installed

            session = Session(
                profile,
                owner,
                folder,
                Supervisor(game, check=guard),
                {"version": installed(profile)},
                guard,
                lambda: None,
            )
            session.login()
            self.probe = session.probe
        if game in ("zzz", "nte"):
            self.vp = VisualProcessor()
            adapter = self.vp.prepare(game)
            if game == "nte":
                adapter.model.city = True
                self.vision = adapter.model

    def page(self, f, title, pending, opened):
        game, im = self.game, f.pixels
        if game == "starrail":
            obs = asyncio.run(self.vp.process(f))
            if obs.status != "ok" or obs.issues:
                return Page()
            if obs.scene == "TRAVEL_LOG":
                page = rail_page(obs)
                if page.title == title or pending:
                    return page
                return button(obs, "travel_entry", "tab", title)
            if obs.scene == "REWARDS" and pending:
                return button(obs, "dismiss", "dismiss")
            if not opened:
                if obs.scene == "ENTRY":
                    return button(obs, "enter", "enter")
                if obs.scene == "WORLD":
                    return Page("escape")
                if obs.scene == "PHONE":
                    return button(obs, "events", "events", "旅情事记")
            return Page()
        if game == "nte":
            from visual_processing.games.menu_ocr import for_image
            from visual_processing.games.nte_menu import free_prompt

            calendar = native_page(game, im)
            if calendar.kind != "wait":
                return calendar
            scene = self.vision.read(im)
            if scene == "GIFT_RECEIPT" and pending and free_prompt(for_image(im), scene):
                return Page("dismiss", box=at(960, 950))
            if not opened:
                if scene == "ENTRY" and free_prompt(for_image(im), scene):
                    return Page("enter", box=at(960, 932))
                if scene in ("WORLD", "DOOR"):
                    return Page("escape")
                if scene == "PHONE":
                    return Page("events", box=at(1548, 466))
            return Page()
        if game == "wuthering":
            page = native_page(game, im)
            if page.title == title:
                return page
            if not opened:
                if self.port.steps.identify(im) == "wu_terminal":
                    box = (457, 83, 496, 125)
                    if box in self.port.steps.pages["wu_terminal"][2]:
                        return Page("events", box=tuple(2 * x for x in box))
                if self.port.reader.scene(im) == "world":
                    return Page("escape")
        if game == "genshin" and not opened and self.probe.match(im, "WORLD"):
            return Page("genshin_events")
        if game == "zzz":
            from apps.recheck_calendar import zzz_tab
            from visual_processing.games.zzz_extras import received

            if pending and received(im):
                return Page("dismiss", box=(912, 710, 1016, 749))
            calendar = native_page(game, im)
            if calendar.title == title:
                return calendar
            if opened and not pending:
                tab = zzz_tab(im, title)
                if tab.kind == "tab":
                    return tab
        if game == "zzz" and not opened:
            obs = asyncio.run(self.vp.process(f, level="L3"))
            if obs.facts.get("dialog"):
                return Page()
            if obs.scene in ("ENTRY", "READY") and not obs.issues:
                from apps.zzz.agent import LIMITS

                return Page("enter", box=tuple(2 * x for x in LIMITS[obs.scene]))
            if obs.scene == "WORLD" and not obs.issues:
                return Page("zzz_benefits")
        lines = lines_on(im, self.ocr)
        page = text_page(game, lines)
        if page.title == title:
            return page
        return event_tab(game, title, lines, pending) if opened else Page()


class RewardRunner:
    def __init__(self, folder, update):
        self.folder, self.update = folder, update
        self.manager = None

    def released(self, game):
        return self.manager is None or self.manager.status()["state"] == "NOT_RUNNING"

    def recheck_only(self, ticket, cancel):
        from ext_intf import Manager, load_profile
        from scripts.daily_sweep import Live

        game, title = ticket["game"], ticket["subject"]
        job = self.folder / ("queue-" + game)
        trace = DATASET / game / "rechecks" / self.folder.name
        self.manager = None
        log = dict(game=game, evidence=ticket["evidence"], pending=False, steps=[])
        outcome = "needs_review"

        def guard():
            if cancel.is_set() or time.monotonic() >= deadline:
                raise TimeoutError("cancelled_or_timeout")
            if not valid(ticket):
                raise ValueError("scope_changed")

        try:
            if time.time() >= ticket["until"] or game_day(
                game, datetime.now(timezone.utc)
            ) != game_day(game, datetime.fromisoformat(ticket["observed_at"])):
                log["reason"] = "expired"
                return "expired"
            original = read(job / "job.json")
            source = next(
                (r for r in original.get("rows", []) if r.get("key") == ticket["evidence"]), {}
            )
            if (
                original.get("replay") is not False
                or original.get("selected") != ticket["evidence"]
                or source.get("mode") != "live"
                or source.get("signal") != "missed_reward"
                or source.get("subject") != title
                or source.get("at") != ticket["observed_at"]
                or source.get("node") != ticket["node"]
                or source.get("game") != game
                or source.get("calendar_day") != (ticket.get("scope") or {}).get("slot")
                or not valid(ticket)
                or not title
                or label(title) != title
                or EXCLUDE.search(title)
                or original.get("scope") != ticket["scope"]
            ):
                log["reason"] = "no_matching_scope"
                return outcome
            deadline = time.monotonic() + 240
            profile = load_profile(game)
            owner = Live(cancel)
            owner.manager = self.manager = Manager(profile, advance_wuthering=True)
            if not self.released(game):
                log["reason"] = "existing_window"
                return outcome
            guard()
            trace.mkdir(parents=True, exist_ok=False)
            with owner.owned(profile, self.update) as w:
                guard()
                reader = Reader(profile, w, trace, guard)
                outcome = self.drive(ticket, cancel, profile, w, reader, guard, log, job, trace)
            return outcome
        except Exception as exc:
            log["reason"] = getattr(exc, "code", None) or type(exc).__name__
            return "needs_review"
        finally:
            atomic(job / "route.json", log)

    @staticmethod
    def drive(ticket, cancel, profile, window, reader, guard, log, job, trace):
        from ext_intf import FrameCapture
        from ext_intf.control import Command, InputController
        from ext_intf.reference import model_view, target_matches
        from visual_processing.demonstration import Trace
        from dataclasses import asdict

        def segment(action, *frames):
            proof = Trace(trace / f"{len(log['steps']):03}-{action}", profile.game, source="local")
            for item in frames:
                proof.record(item)
            return proof

        def persist():
            atomic(job / "route.json", log)

        claim = Claim(ticket["subject"], ticket["scope"]["slot"])
        owner = (window.pid, window.hwnd, window.process_started)
        tries = Counter()
        opened = focus = False
        session = last = None
        reasons = Counter()
        after = 0
        deadline = time.monotonic() + 165
        with (
            FrameCapture(profile, reference_1080=True, fps=3) as camera,
            InputController(profile, allow_elevation=True) as ctrl,
        ):
            while time.monotonic() < deadline and not cancel.is_set():
                guard()
                f = camera.read()
                w = f.window
                if (
                    (w.pid, w.hwnd, w.process_started) != owner
                    or w.game != profile.game
                    or not target_matches(w, profile.monitor)
                    or w.is_minimized
                    or f.origin != "WGC"
                    or (session and session != f.session_id)
                ):
                    raise ValueError("window_changed")
                session = f.session_id
                if not w.is_foreground:
                    if focus or tries:
                        break
                    ctrl.request_foreground(f)
                    focus = True
                    continue
                if f.captured_ns <= after or not f.input_ready or not model_view(f):
                    claim.previous = None
                    continue
                page = reader.page(f, claim.title, bool(claim.receipt), opened)
                reasons[page.kind] += 1
                action = claim.observe(f, page)
                if action == "wait":
                    last = f
                    continue
                guard()
                step = dict(action=action, session=session, frame=f.frame_id, day=page.day)
                log["steps"].append(step)
                if action in ("verified", "already_claimed"):
                    log.update(pending=False, result=action)
                    segment(action, last, f)
                    return dict(
                        state=action,
                        game=profile.game,
                        request=ticket["request"],
                        evidence=ticket["evidence"],
                        scope_verified=True,
                        pending=False,
                        free=True,
                        sent=bool(claim.receipt),
                        before=claim.before,
                        receipt_frame=claim.receipt.frame_id if claim.receipt else None,
                        after=claim.after,
                    )
                if (
                    action == "wrong_target"
                    or tries[action] >= (3 if action == "enter" else 1)
                    or (claim.receipt and action != "dismiss")
                ):
                    break
                if action not in (
                    "escape",
                    "zzz_benefits",
                    "genshin_events",
                    "events",
                    "enter",
                    "tab",
                    "claim",
                    "dismiss",
                ):
                    break
                tries[action] += 1
                opened |= action in ("zzz_benefits", "genshin_events", "events", "tab", "claim")
                cmd = Command.for_frame(
                    f, "click_element" if page.box else action, page.box or None
                )
                if action == "claim":
                    log["pending"] = True
                    step["before"] = claim.before
                persist()
                guard()
                receipt = ctrl.perform(f, cmd)
                if (
                    receipt.state != "SENT"
                    or receipt.session_id != session
                    or receipt.frame_id != f.frame_id
                ):
                    raise ValueError("unmatched_input")
                step.update(sent=True, completed_ns=receipt.completed_ns)
                if action == "claim":
                    claim.sent(f, receipt)
                    persist()
                proof = segment(action, last, f)
                proof.append("decision", intent=action, command=asdict(cmd))
                proof.append("receipt", **asdict(receipt))
                if opened:
                    deadline = min(deadline, time.monotonic() + 30)
                after = receipt.completed_ns + int((2.0 if action == "enter" else 0.55) * 1e9)
                claim.previous = None
                last = None
            log["reason"] = "cancelled" if cancel.is_set() else "no_verified_pair"
            log["observations"] = dict(reasons)
            if last is not None:
                segment("unresolved", last)
            return "needs_review"
