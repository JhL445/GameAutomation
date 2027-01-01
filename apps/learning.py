"""Observe a missing interpretation without taking over the live state machine.

Only accepted game evidence is retained. A learning case is neither an input
receipt nor a recovery request. Review starts once this game releases its window.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path
import json
import re
import time
import unicodedata

from apps.growth import atomic, read
from apps.incidents import reference, stamp
from dataset_paths import PROJECT

HOME = PROJECT / ".local" / "learning"
CURRENT = ContextVar("game_learning", default=None)
GAMES = ("starrail", "zzz", "wuthering", "genshin", "nte")
CODES = {
    "page_gap": (3, "原状态定位失败，已归档原帧和其他会话的验证样本"),
    "missed_reward": (5, "可领取证据与跳过结果矛盾"),
    "name_mismatch": (4, "查到的签到名称与界面不符"),
    "event_candidate": (3, "未覆盖的活动或签到名称"),
    "unknown_item": (3, "新物品或关键属性未覆盖"),
    "reward_variant": (3, "奖励弹层采用新样式"),
    "unreadable": (2, "反复读不到关键字段"),
    "coverage": (1, "检查步骤缺少有效证据"),
}
ACTIONS = {
    "observe": ("EXPECTED",),
    "escalate": ("EVENT_ALIAS", "VP", "RULE", "TRANSITION", "RECHECK", "BRANCH"),
    "hold": ("NEED_SAMPLE",),
}
SIGNIN = re.compile(
    r"签到|登录礼|登录赠|累计登录|累登|七日|七天|每日登录|每日赠|每日福利|赠礼|之礼"
)
EXCLUDE = re.compile("购买|补签|付费|充值|商店|兑换|礼包|累计消费|通行证")
FIELDS = {
    "activity_conflict",
    "activity_unreadable",
    "fund_claim_unverified",
    "menu_layout_mismatch",
    "unhandled_modal",
    "unsupported_guide_tab",
    "unknown_mark",
    "menu_labels_incomplete",
    "unknown_item",
    "unrecognized_item",
    "unsupported_relic_layout",
    "unverified_disc_identity",
    "unknown_reward",
    "unknown_event",
    "unverified_modal",
    "unreadable_reward",
    "conflicting_signin_buttons",
    "unverified_set",
    "disc_attributes_unreadable",
}


def label(text):
    """Only short UI labels, never account numbers, file paths or raw event logs."""
    if not isinstance(text, str):
        return ""
    value = "".join(unicodedata.normalize("NFKC", text).split())
    if re.search(r"\d{5}|UID", value, re.I):
        return ""
    return value if re.fullmatch(r"[\w·「」()★\-!?:【】《》、]{2,40}", value) else ""


@dataclass(frozen=True)
class Finding:
    code: str
    subject: str = ""
    expected: str = ""
    calendar: tuple = ()


def event_gap(
    *,
    expected="",
    current="",
    entries=(),
    known=(),
    cards=(),
    button=False,
    outcome="",
    confirmed=False,
    conflict=False,
):
    """A missing template, a red dot or a generic claim button alone is insufficient."""
    if outcome in ("pending", "loading", "unchecked"):
        return None
    title, expected = label(current), label(expected)
    tabs = list(dict.fromkeys(x for x in map(label, entries or ()) if x))
    known = {label(x) for x in known if label(x)}
    grid = (
        isinstance(cards, (tuple, list))
        and len(cards) == 7
        and sum(
            x in ("已领取", "领取", "可领取", "待签到", "待领取", "未解锁", "已签到") for x in cards
        )
        >= 5
    )
    if EXCLUDE.search(title):
        return None
    clue = grid or (title and SIGNIN.search(title))
    if (
        button
        and (clue or title in known or (expected and expected == title))
        and outcome
        in (
            "absent",
            "unverified",
            "skipped",
            "claimed",
            "review_event",
            "SIGNIN_UNCERTAIN",
            "today_claimed",
            "seven_claimed",
            "SIGNIN_DONE",
        )
    ):
        # Never substitute a lookup name for a missing title when authorizing a later claim.
        return Finding(
            "missed_reward", title or expected, expected, tuple(cards or ()) if title else ()
        )
    if conflict:
        return Finding("name_mismatch", title, expected)
    if grid and not title:
        return Finding("unreadable", "七日卡片", expected)
    if expected and expected != title and (grid or (expected not in tabs and (tabs or clue))):
        other = next((x for x in tabs if SIGNIN.search(x) and not EXCLUDE.search(x)), "")
        return Finding("name_mismatch", title if clue else other, expected)
    for name in ([title] if title else []) + tabs:
        if name in known or EXCLUDE.search(name):
            continue
        if (name == title and grid) or SIGNIN.search(name) or (confirmed and name == expected):
            return Finding("event_candidate", name, expected)
    return None


def observe(node, frame, scene, finding, *, trusted=True, handled=None):
    """Nothing here may change a receipt, block execution or cause a repeated action."""
    journal = CURRENT.get()
    if journal is None or not finding:
        return
    try:
        journal.add(node, frame, scene, finding, trusted=trusted, handled=handled)
    except Exception as exc:
        journal.errors.add(type(exc).__name__)


def observe_vp(node, obs):
    journal = CURRENT.get()
    if journal is None or obs is None:
        return
    issues = set(getattr(obs, "issues", ()) or ()) & FIELDS
    if obs.scene in ("UNKNOWN", "LOADING", "BLANK", "COMBAT"):
        issues = set()
    for key, last in list(journal.streak.items()):
        if last[3] != obs.scene or last[4] != node or last[5] not in issues:
            journal.streak.pop(key)
    for issue in sorted(issues):
        code = (
            "unknown_item"
            if "item" in issue or "disc" in issue or "relic" in issue
            else "reward_variant"
            if issue in ("unverified_modal", "unhandled_modal", "unknown_reward")
            else "unreadable"
        )
        observe(node, obs.frame, obs.scene, Finding(code, issue), trusted=False)


@contextmanager
def capture(journal):
    token = CURRENT.set(journal)
    try:
        yield journal
    finally:
        CURRENT.reset(token)


def key_of(game, node, finding):
    scope = (game, node, finding.code, label(finding.subject), label(finding.expected))
    return sha256(json.dumps(scope, ensure_ascii=False).encode()).hexdigest()[:24]


class Journal:
    """High-confidence outcomes emit once. Raw VP hints require independent frames."""

    def __init__(self, game, *, home=HOME, replay=False):
        if game not in GAMES:
            raise ValueError("unknown game")
        self.home, self.game, self.replay = Path(home), game, replay
        if replay and self.home.resolve() == HOME.resolve():
            raise ValueError("use a separate replay inbox")
        self.streak, self.rows, self.errors = {}, {}, set()
        self.submitted = False
        self.filtered = 0

    def add(self, node, frame, scene, finding, *, trusted, handled):
        from apps.terra import preview

        if (
            not frame
            or frame.window.game != self.game
            or finding.code not in CODES
            or not re.fullmatch(r"[\w.-]{1,70}", node)
            or not re.fullmatch(r"[\w.-]{1,70}", scene)
        ):
            return
        if self.replay:
            if frame.origin != "REPLAY" or frame.input_ready:
                return
        elif (
            frame.origin != "WGC"
            or not frame.input_ready
            or not frame.window.is_foreground
            or frame.window.is_minimized
        ):
            return
        key = key_of(self.game, node, finding)
        ref = reference(frame, scene)
        vote = None
        if finding.code == "event_candidate" and finding.calendar:
            from apps.learning_repairs import calendar_proof, recognizes

            vote = calendar_proof(frame, finding.calendar)
            if (
                vote
                and (not finding.expected or label(finding.expected) == label(finding.subject))
                and recognizes(self.home, self.game, node, finding.subject, vote)
            ):
                self.filtered += 1
                return
        if not trusted:
            prior = self.streak.get(key)
            self.streak[key] = (
                frame.session_id,
                frame.frame_id,
                frame.captured_ns,
                scene,
                node,
                finding.subject,
            )
            if (
                not prior
                or prior[0] != frame.session_id
                or frame.frame_id <= prior[1]
                or not 0 < frame.captured_ns - prior[2] <= 4_000_000_000
                or prior[3] != scene
            ):
                return
        if key in self.rows:
            row = self.rows[key]
            if ref != row["last"]:
                row.update(last=ref, occurrences=row["occurrences"] + 1)
            self._evidence(row, vote)
            return
        if len(self.rows) >= 16:
            weakest = min(self.rows, key=lambda k: self.rows[k]["priority"])
            if self.rows[weakest]["priority"] >= CODES[finding.code][0]:
                return
            self.rows.pop(weakest)
        folder = self.home / self.game / key
        old = read(folder / "report.json")
        now = time.time()
        row = dict(
            schema="ga.learning/v1",
            game=self.game,
            node=node,
            key=key,
            signal=finding.code,
            subject=label(finding.subject),
            expected=label(finding.expected),
            priority=CODES[finding.code][0],
            first=ref,
            last=ref,
            occurrences=1,
            at=stamp(),
            mode="replay" if self.replay else "live",
            owner="design",
            status="pending",
            decision="unreviewed",
        )
        if finding.code == "missed_reward":
            from apps.recheck_calendar import slot

            day = slot(finding.calendar)
            if day and day[1] == "claimable":
                row["calendar_day"] = day[0]
        # Carry forward only a verified label proposal, never yesterday's claim.
        if old and old.get("mode") == row["mode"] and old.get("key") == key:
            from apps.learning_queue import verdict

            prior = verdict(self.home, old)
            if finding.code == "missed_reward":
                from apps.recheck_scope import game_day
                from datetime import datetime

                if row.get("calendar_day") != old.get("calendar_day") or game_day(
                    self.game, datetime.fromisoformat(row["at"])
                ) != game_day(self.game, datetime.fromisoformat(old["at"])):
                    old = {}
            elif (
                vote
                and 1 not in vote["states"]
                and prior.get("decision") == "EVENT_ALIAS"
                and prior.get("repair", {}).get("state") == "needs_sample"
                and prior.get("until", 0) + 6 * 86400 > now
                and prior.get("review", {}).get("frame_read")
                and prior.get("calendars")
                and prior["calendars"][0]["states"].count(0) <= vote["states"].count(0)
            ):
                self._evidence(prior, vote)
                if (
                    len(prior["calendars"]) > len(old.get("calendars", []))
                    or len(prior["calendars"]) >= 2
                ):
                    prior.update(last=ref, occurrences=prior["occurrences"] + 1)
                    self.rows[key] = prior
                    return
                self.filtered += 1
                return
            elif (
                prior.get("status") == "archived"
                and prior.get("decision") == "EXPECTED"
                and prior.get("review", {}).get("frame_read")
                and prior.get("until", 0) + 6 * 86400 > now
                and finding.code
                not in ("event_candidate", "name_mismatch", "coverage", "unknown_item", "page_gap")
                and prior.get("image") == sha256(preview(frame.pixels)).hexdigest()
            ):
                self.filtered += 1
                return
            elif (
                finding.code
                in (
                    "coverage",
                    "unreadable",
                    "unknown_item",
                    "name_mismatch",
                    "reward_variant",
                    "page_gap",
                )
                and old.get("image") != sha256(preview(frame.pixels)).hexdigest()
            ):
                # Keep materially different evidence even with the same generic label.
                old = {}
            elif vote and prior.get("repair", {}).get("state") == "verified":
                # An expired label, a calendar reset or a new claim must be visible.
                old = {}
        # Suppress repeat calls across runs, never suppress the original hard recovery.
        if (
            old.get("key") == key
            and old.get("mode") == row["mode"]
            and old.get("until", 0) > now
            and old.get("game") == self.game
            and old.get("node") == node
            and re.fullmatch("[a-f0-9]{64}", old.get("image", ""))
            and (folder / (old["image"] + ".png")).is_file()
        ):
            old.update(last=ref, occurrences=old["occurrences"] + 1, repeated=True)
            self._evidence(old, vote)
            self.rows[key] = old
            return
        if handled and handled.get("id") and not handled.get("unavailable"):
            row["previous"] = dict(
                request=handled["id"],
                scene=handled.get("scene"),
                reason=str(handled.get("reason", ""))[:240],
            )
        self._evidence(row, vote)
        image = preview(frame.pixels)
        folder.mkdir(parents=True, exist_ok=True)
        digest = sha256(image).hexdigest()
        row.update(image=digest, until=now + 86400)
        target = folder / (digest + ".png")
        if not target.exists():
            target.write_bytes(image)
        atomic(folder / "report.json", row)
        self.rows[key] = row
        if (
            old.get("image")
            and re.fullmatch("[a-f0-9]{64}", old["image"])
            and old["image"] != digest
        ):
            (folder / (old["image"] + ".png")).unlink(missing_ok=True)

    @staticmethod
    def _evidence(row, vote):
        if vote:
            proofs = row.setdefault("calendars", [])
            if len(proofs) < 4 and not any(
                p["session"] == vote["session"] or p["digest"] == vote["digest"] for p in proofs
            ):
                proofs.append(vote)

    def save(self):
        for row in self.rows.values():
            try:
                atomic(self.home / self.game / row["key"] / "report.json", row)
            except (OSError, TypeError, ValueError) as exc:
                self.errors.add(type(exc).__name__)

    def review(self, agent, *, include_coverage=False):
        """Route one representative, after live work. Reply is a proposal, never an exit."""
        if agent.mode != "replay" or agent.bound_game != self.game:
            raise ValueError("wrong review binding")
        if self.submitted:
            return
        pool = [
            r
            for r in self.rows.values()
            if not r.get("attempted")
            and r["decision"] == "unreviewed"
            and (include_coverage or r["priority"] >= 2)
        ]
        if not pool:
            return
        row = max(pool, key=lambda r: r["priority"])
        image = (self.home / self.game / row["key"] / (row["image"] + ".png")).read_bytes()
        if sha256(image).hexdigest() != row["image"]:
            raise ValueError("learning evidence changed")
        self.submitted = True
        row.update(attempted=True, decision="unavailable")
        try:
            result = agent.assess_discovery(self.game, row, image)
            record = agent.records[-1]
            if (
                result
                and record.get("session_verified")
                and record.get("frame_read")
                and record.get("transport") == "channels"
                and record.get("id") == result.get("id")
                and record.get("channel_ref")
                and result.get("reason")
                and result.get("scene") in ACTIONS.get(result.get("choice"), ())
                and (result["scene"] != "BRANCH" or row["signal"] == "page_gap")
                and (result["scene"] != "RECHECK" or row["signal"] == "missed_reward")
                and (
                    result["scene"] != "EVENT_ALIAS"
                    or (
                        row["signal"] in ("event_candidate", "name_mismatch", "missed_reward")
                        and row["subject"]
                        and not EXCLUDE.search(row["subject"])
                    )
                )
            ):
                row.update(
                    decision=result["scene"],
                    reason=result["reason"],
                    status="archived" if result["choice"] == "observe" else "pending",
                    review=dict(
                        ref=record["channel_ref"],
                        request=result["id"],
                        context="resident_unverified",
                        zero_shot_verified=False,
                        ms=record.get("cli_ms"),
                        frame_read=True,
                    ),
                )
                if result["choice"] == "escalate":
                    row["proposal"] = dict(
                        component=result["scene"],
                        node=row["node"],
                        label=row["subject"],
                        state="needs_replay",
                    )
        finally:
            self.save()


def review_queue(journals, cancel):
    """Schedule after confirmed release. Never wait for a previous game."""
    from apps.learning_queue import enqueue

    for journal in journals:
        if cancel.is_set():
            break
        try:
            enqueue(journal)
        except Exception as exc:
            journal.errors.add(type(exc).__name__)


@contextmanager
def standalone(game):
    """Collect standalone daily runs as well as the multi-game launcher queue."""
    journal = Journal(game)
    with capture(journal):
        try:
            yield journal
        finally:
            journal.save()


def after_close(journal, *, manager=None, outcome="review"):
    from threading import Event

    try:
        if manager is None or manager.status()["state"] == "NOT_RUNNING":
            from uuid import uuid4
            from apps.learning_queue import enqueue
            from apps.learning_rechecks import seal, finish_round

            run = uuid4().hex
            enqueue(journal, run)
            seal(run, {journal.game: {"status": outcome}})
            finish_round(run, Event())
    except Exception as exc:
        journal.errors.add(type(exc).__name__)


def pending(home=HOME):
    for file in sorted(home.glob("*/*/report.json")):
        row = read(file)
        if (
            row.get("schema") == "ga.learning/v1"
            and row.get("status") in ("pending", "need_sample", "deferred")
            and row.get("mode") == "live"
            and row.get("signal") in CODES
            and row.get("game") == file.parent.parent.name
            and row.get("game") in GAMES
            and row.get("key") == file.parent.name
            and isinstance(row.get("first"), dict)
        ):
            from apps.learning_queue import verdict

            current = verdict(home, row)
            if current["status"] not in ("archived", "localized"):
                yield current


def rail_event(obs, lookup, outcome=""):
    """Compare the actual tab, the verified lookup and the LA's proposed outcome."""
    facts = obs.facts
    entries = [
        e.get("label") for e in obs.elements if e.get("id") in ("travel_entry", "gift_event")
    ]
    finding = event_gap(
        expected=lookup.get("name"),
        current=facts.get("activity"),
        entries=entries,
        known=("巡星之礼",),
        cards=facts.get("signin_cards") or facts.get("unidentified_calendar"),
        button=any(e.get("id") == "signin_today" for e in obs.elements)
        or "领取" in (facts.get("unidentified_calendar") or []),
        outcome=outcome,
        confirmed=bool(lookup.get("source")),
        conflict="conflicting_signin_buttons" in obs.issues,
    )
    if (
        finding
        and finding.code == "event_candidate"
        and finding.subject == label(facts.get("activity"))
        and outcome not in ("skipped", "unverified")
    ):
        return replace(finding, calendar=tuple(facts.get("signin_cards") or ()))
    return finding


def event_outcome(node, frame, scene, *, status, entries=(), current="", cards=(), handled=None):
    if CURRENT.get() is None:
        return
    if (
        not cards
        and status in ("SIGNIN_UNCERTAIN", "unverified")
        and CURRENT.get().game in ("zzz", "genshin")
        and frame
        and scene != "WORLD"
    ):
        if calendar_gap(frame, scene):
            return
    finding = event_gap(
        entries=entries,
        current=current,
        cards=cards,
        outcome=status,
        button=any(x in ("领取", "可领取") for x in (cards or ())),
    )
    if (
        finding
        and finding.code == "event_candidate"
        and finding.subject == label(current)
        and status in ("claimed", "today_claimed", "seven_claimed", "SIGNIN_DONE")
    ):
        finding = replace(finding, calendar=tuple(cards or ()))
    if not finding and status in ("review_event", "SIGNIN_UNCERTAIN", "unverified"):
        finding = Finding("unreadable" if cards or entries else "coverage", "活动状态未核实")
    observe(node, frame, scene, finding, handled=handled)


def fund_variant(scene):
    if scene in ("DAILY_REWARD", "BOX_REWARD"):
        return Finding("reward_variant", scene)


def skipped_item(node, frame, scene, reason, name=None):
    if CURRENT.get() is not None and reason in (
        "未核实本批新掉落、详情或策略范围",
        "该套装缺规则",
        "主属性未识别",
        "副属性不完整或冲突",
    ):
        observe(node, frame, scene, Finding("unknown_item", name or reason))


def nte_gift(lines):
    """Title may drift independently of the stable login-reward caption."""
    title = lines.line("event.title", (1557, 157, 1846, 245), ("light", 207), max_height=80)
    caption = lines.line("event.caption", (1622, 305, 1860, 363), ("light", 154))
    name = label(title.replace("贈", "赠"))
    if caption == "签到领取奖励" and name and name != "环期赠礼":
        return Finding("event_candidate", name, "环期赠礼")
    if caption == "签到领取奖励":
        return Finding("unreadable", "签到卡片")
    return Finding("coverage", "活动状态未核实")


def calendar_gap(frame, scene):
    """A recognizable missed slot is actionable. A generic reward icon is not."""
    journal = CURRENT.get()
    if journal is None:
        return False
    try:
        from apps.recheck_calendar import lines_on, text_page, native_page

        page = native_page(journal.game, frame.pixels) if journal.game in ("nte", "zzz") else None
        if not page or (journal.game == "zzz" and page.kind == "wait"):
            page = text_page(journal.game, lines_on(frame.pixels))
        if page.kind == "claimable":
            cards = ("已领取",) * (page.day - 1) + ("可领取",) + ("未解锁",) * (7 - page.day)
            observe("signin", frame, scene, Finding("missed_reward", page.title, calendar=cards))
            return True
    except Exception as exc:
        journal.errors.add(type(exc).__name__)
    return False


def unfamiliar_gift(frame):
    journal = CURRENT.get()
    if journal is None:
        return
    try:
        from visual_processing.games.menu_ocr import for_image

        if not calendar_gap(frame, "EVENT_UNKNOWN"):
            observe("signin", frame, "EVENT_UNKNOWN", nte_gift(for_image(frame.pixels)))
    except Exception as exc:
        journal.errors.add(type(exc).__name__)
