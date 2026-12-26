"""Small declarative recovery rules. A match proposes a local handler, never a state exit."""

import json
import re
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from apps.adaptive_readers import READERS, eligible, read_page
from apps.agent_recovery import BLOCKED, GAMES, PROMPTS, SCOPE, source
from apps.growth import atomic, read
from apps.incidents import reference, stamp
from dataset_paths import PROJECT

CHOICES = ("learn_alias", "learn_branch", "learn_reader")
SCHEMA = "game-adaptation/v1"
LIVE = PROJECT / ".local" / "adaptive-rules"
# Alias learning can expand the original caption LUT only within this grammar.
CAPTION = re.compile(
    r"(?:点击|轻触|点按)(?:空白(?:处|区域|位置)|任意(?:处|区域|位置))(?:以)?(?:关闭|继续)"
)
HEADERS = {
    "starrail": ("获得物品", "获得奖励", "列车补给凭证"),
    "zzz": ("获得道具", "获得奖励", "获得物品"),
    "wuthering": ("获得奖励", "获得物品", "奖励获得"),
    "genshin": ("获得", "获得奖励"),
    "nte": ("获得奖励", "获得物品", "获得道具"),
}
DENY = BLOCKED | {"UNKNOWN", "LOADING", "SETTLING", "BLANK_PROMPT", "REVIVE_PROMPT"}


@dataclass(frozen=True)
class Pattern:
    game: str
    node: str
    expected: tuple
    title: str
    caption: str
    operation: str

    @property
    def reader(self):
        return self.operation == "learn_reader"

    @property
    def scene(self):
        return READERS[self.game, self.node][0] if self.reader else "OVERLAY"

    @property
    def handler(self):
        return READERS[self.game, self.node][1] if self.reader else "dismiss_blank"

    @property
    def key(self):
        return sha256(json.dumps(self.definition(), sort_keys=True).encode()).hexdigest()[:24]

    def definition(self):
        return {
            **asdict(self),
            "expected": list(self.expected),
            "schema": SCHEMA,
            "handler": self.handler,
        }

    def offer(self):
        return {
            "operation": self.operation,
            "title": self.title,
            "caption": self.caption,
            "handler": self.handler,
            "scene": self.scene,
            "return_to": "local",
        }


def valid_proposal(req, choice, scene):
    """The model selects a bound patch, never an arbitrary expression or coordinate."""
    ctx = req.get("control") or {}
    patch = ctx.get("adaptive")
    if not isinstance(patch, dict) or req.get("game") not in GAMES:
        return False
    if choice == "learn_reader":
        game = req["game"]
        if not eligible(game, ctx):
            return False
        target, _, title, caption = READERS[game, ctx["state"]]
        bound = Pattern(game, ctx["state"], tuple(ctx["expected"]), title, caption, choice)
        return bool(
            not req.get("pending", True)
            and ctx.get("scope") == SCOPE
            and not ctx.get("receipt_views")
            and choice in ctx.get("allowed", ())
            and scene == target
            and patch == bound.offer()
            and ctx.get("targets", {}).get(choice) == [target]
        )
    caption = patch.get("caption")
    return bool(
        choice in CHOICES
        and choice in ctx.get("allowed", ())
        and not req.get("pending", True)
        and ctx.get("scope") == SCOPE
        and ctx.get("observed") not in BLOCKED
        and ctx.get("expected")
        and scene == "OVERLAY"
        and patch.get("operation") == choice
        and patch.get("handler") == "dismiss_blank"
        and patch.get("return_to") == "local"
        and patch.get("title") in HEADERS[req["game"]]
        and isinstance(caption, str)
        and CAPTION.fullmatch(caption)
        and choice == ("learn_branch" if caption in PROMPTS else "learn_alias")
    )


def read_overlay(image, game):
    """Search by visible text, including overlays higher than the original footer."""
    if (
        game not in GAMES
        or getattr(image, "shape", ())[:2] != (1080, 1920)
        or not hasattr(image, "dtype")
    ):
        return None
    from visual_processing.games.menu_ocr import for_image

    lines = for_image(image)
    if not lines.model:
        return None
    texts = list(lines.centered("overlay", (590, 627, 1330, 1055), ("light", 158)))
    if len(texts) != 1 or not CAPTION.fullmatch(texts[0]):
        return None
    boxes = [
        tuple(map(int, item["box"]))
        for k, item in lines.lines.items()
        if k.startswith("overlay.") and item["accepted"] and item["text"] == texts[0]
    ]
    if len(boxes) != 1:
        return None
    bottom = 525 if game == "nte" else 480
    heads = list(lines.centered("header", (590, 100, 1330, bottom), ("light", 167)))
    if len(heads) != 1 or heads[0] not in HEADERS[game]:
        return None
    return heads[0], texts[0], boxes[0]


class AdaptiveRuleManager:
    """A private rule store per game. Replay proposals cannot enter the live store."""

    def __init__(self, game, *, replay_root=None):
        if game not in GAMES:
            raise ValueError("unknown game")
        self.game = game
        self.mode = "live" if replay_root is None else "replay"
        root = LIVE if replay_root is None else Path(replay_root) / "replay-rules"
        self.directory = root / game
        if replay_root is not None and self.directory.resolve().is_relative_to(LIVE.resolve()):
            raise ValueError("replay cannot write live rules")

    def has_rules(self):
        return any(self.directory.glob("*.json"))

    def authored(self, record, trigger, *, node, intent, pages, pending):
        """Bind an externally written visual branch without consulting the reader catalog."""
        from apps.authored_branches import BranchTrial

        return BranchTrial(
            self, record, trigger, node=node, intent=intent, pages=pages, pending=pending
        )

    def frozen_branch(self, binding, *, node, intent, pages, digest):
        """Load the validated per-game branch without any provider or original screenshots."""
        from apps.authored_branches import BranchTrial

        return BranchTrial.restore(
            self, binding, node=node, intent=intent, pages=pages, digest=digest
        )

    def entry(self, pattern):
        """A missing file permits a proposal. A disabled or malformed file never does."""
        path = self.path(pattern.key)
        if not path.exists():
            return {}
        row = read(path)
        count = row.get("verified_runs")
        if (
            row.get("status") not in ("learned", "stable")
            or row.get("mode") != self.mode
            or row.get("rule") != pattern.definition()
            or type(count) is not int
            or count < 1
        ):
            return None
        return row

    def path(self, key):
        if not re.fullmatch("[a-f0-9]{24}", key):
            raise ValueError("invalid rule id")
        return self.directory / (key + ".json")

    def rollback(self, key, reason):
        path = self.path(key)
        row = read(path)
        if not row or row.get("mode") != self.mode:
            return False
        row.update(status="disabled", reason=str(reason)[:160], updated=stamp())
        atomic(path, row)
        return True

    def promote(self, key, *, regression):
        """Explicit maintainer operation, never offered as a model decision."""
        row = read(self.path(key))
        if (
            self.mode != "live"
            or row.get("mode") != "live"
            or row.get("status") != "learned"
            or row.get("verified_runs", 0) < 2
            or not isinstance(regression, str)
            or not regression.strip()
        ):
            raise ValueError("requires live evidence and a regression reference")
        row.update(status="stable", regression=regression[:160], updated=stamp())
        atomic(self.path(key), row)

    def prepare(self, frame, ctx, delegation, *, pending, trigger):
        if (
            pending
            or trigger not in ("unknown", "timeout", "exhausted", "conflict")
            or ctx.get("scope") != SCOPE
            or "rescan" not in ctx.get("allowed", ())
            or ctx.get("observed") in BLOCKED | {"REVIVE_PROMPT", "EXIT", "ABORT"}
            or ctx.get("receipt_views")
            or (isinstance(ctx.get("detail"), dict) and ctx["detail"].get("pending"))
        ):
            return None
        if (
            not ctx.get("state")
            or not ctx.get("expected")
            or not delegation
            or delegation.identity != source(frame)
            or delegation.prompt
            or frame.window.game != self.game
            or frame.window.is_minimized
            or (
                self.mode == "live"
                and (
                    frame.origin != "WGC" or not frame.input_ready or not frame.window.is_foreground
                )
            )
            or (self.mode == "replay" and (frame.origin != "REPLAY" or frame.input_ready))
        ):
            return None
        if self.game == "genshin" and ctx["state"] in ("pay", "drops", "plan", "combat"):
            return None
        expected = tuple(sorted(set(ctx["expected"]) - DENY))
        if not expected:
            return None
        result = read_overlay(frame.pixels, self.game)
        if result:
            if self.mode == "live" and not delegation.controller:
                return None
            title, caption, box = result
            op = "learn_branch" if caption in PROMPTS else "learn_alias"
        elif eligible(self.game, ctx):
            spec = read_page(frame.pixels, self.game, ctx["state"])
            if not spec:
                return None
            _, _, title, caption = spec
            op, box = "learn_reader", None
        else:
            return None
        pattern = Pattern(self.game, ctx["state"], expected, title, caption, op)
        row = self.entry(pattern)
        if row is None:
            return None
        ctx["adaptive"] = pattern.offer()
        ctx["allowed"].append(op)
        ctx["targets"][op] = [pattern.scene]
        return Trial(self, pattern, frame, box, delegation, row)


class Trial:
    """One temporary rule, tied to its triggering frame and existing recovery window."""

    def __init__(self, manager, pattern, trigger, box, delegation, row):
        self.manager, self.pattern, self.delegation = manager, pattern, delegation
        self.identity = source(trigger)
        self.trigger_ns = trigger.captured_ns
        self.trigger_id = trigger.frame_id
        self.hit = bool(row)
        self.box = box
        self.audit = {
            "id": pattern.key,
            "mode": manager.mode,
            "rule": pattern.definition(),
            "trigger": reference(trigger, pattern.scene),
            "source": "local" if row else "external",
            "status": "candidate",
        }
        self.fresh = []
        self.closed = False

    def lookup(self):
        if self.hit:
            return {
                "choice": self.pattern.operation,
                "scene": self.pattern.scene,
                "reason": "已验证的本地规则",
            }

    def accept(self, reply):
        if (
            self.closed
            or self.audit["status"] != "candidate"
            or reply.get("choice") != self.pattern.operation
            or reply.get("scene") != self.pattern.scene
            or reply.get("unavailable")
            or (not self.hit and not reply.get("id"))
        ):
            raise ValueError("unbound rule proposal")
        d = self.delegation
        if not self.pattern.reader:
            d.prompt = (self.pattern.caption, self.box)
        else:
            d.audit["operation"] = "read_only"
        d.adaptive = self
        self.audit.update(status="temporary", proposal=reply.copy())
        d.audit["adaptive"] = self.audit
        self._write()
        if self.pattern.reader:
            return dict(reply, choice="observe", scene=self.pattern.scene)
        # Retain the original patch in the audit. The executor only sees
        # the existing one-shot action and still requires two new frames.
        return dict(reply, choice="dismiss_blank", scene="BLANK_PROMPT")

    def match(self, frame):
        if (
            frame.captured_ns <= self.trigger_ns
            or frame.frame_id <= self.trigger_id
            or source(frame) != self.identity
            or frame.window.is_minimized
        ):
            return None
        if not self.delegation.used:
            row = self.manager.entry(self.pattern)
            if self.closed or row is None or self.hit != bool(row):
                return None
        seen = read_overlay(frame.pixels, self.pattern.game)
        if not seen or seen[:2] != (self.pattern.title, self.pattern.caption):
            return None
        if max(abs(a - b) for a, b in zip(self.box, seen[2])) > 8:
            return None
        return self.pattern.caption, self.box

    def observe(self, frame):
        d = self.delegation
        if (
            not self.closed
            and d.completed
            and frame.captured_ns > d.completed
            and not frame.window.is_minimized
            and source(frame) == self.identity
            and frame.frame_id > d.audit["proof"][-1]["frame_id"]
        ):
            self.fresh = (self.fresh + [frame])[-2:]

    def admit_reader(self, frame):
        """Local readback after the proposal. Never permit input or inherit a verdict."""
        if (
            self.closed
            or not self.pattern.reader
            or source(frame) != self.identity
            or frame.window.is_minimized
            or frame.frame_id <= self.trigger_id
            or frame.captured_ns <= self.trigger_ns
        ):
            return False
        row = self.manager.entry(self.pattern)
        if row is None or bool(row) != self.hit:
            self.stop("rule_changed")
            return False
        if self.fresh and (
            frame.frame_id <= self.fresh[-1].frame_id
            or frame.captured_ns <= self.fresh[-1].captured_ns
        ):
            return False
        if (
            read_page(frame.pixels, self.pattern.game, self.pattern.node)
            != READERS[self.pattern.game, self.pattern.node]
        ):
            self.fresh.clear()
            return False
        self.fresh = (self.fresh + [frame])[-2:]
        return True

    def read_scene(self, frame):
        if not self.closed and self.pattern.reader and self.fresh and self.fresh[-1] is frame:
            return self.pattern.scene

    def confirm(self, frame, scene):
        """Called only after the original LA has independently accepted its destination."""
        d = self.delegation
        if (
            self.closed
            or (not self.pattern.reader and (not d.used or not d.completed))
            or (self.pattern.reader and scene != self.pattern.scene)
            or not frame
            or len(self.fresh) != 2
            or scene not in self.pattern.expected
            or source(frame) != self.identity
            or self.fresh[-1].frame_id != frame.frame_id
            or self.fresh[-1].captured_ns != frame.captured_ns
        ):
            return False
        a, b = self.fresh
        if (
            a.frame_id + 1 != b.frame_id
            or not 0 < b.captured_ns - a.captured_ns < 1_500_000_000
            or (not self.pattern.reader and any(self.match(i) for i in self.fresh))
        ):
            return False
        if self.pattern.reader:
            d.audit["proof"] = [reference(i, scene) for i in self.fresh]
        path = self.manager.path(self.pattern.key)
        row = self.manager.entry(self.pattern)
        if row is None or bool(row) != self.hit:
            self.stop("rule_changed")
            return False
        self.audit.update(
            status=row.get("status", "learned"), outcome=[reference(i, scene) for i in self.fresh]
        )
        self._write()
        session = b.session_id
        atomic(
            path,
            dict(
                row,
                mode=self.manager.mode,
                status=self.audit["status"],
                rule=self.pattern.definition(),
                updated=stamp(),
                last_session=session,
                source=self.audit.get("record"),
                verified_runs=row.get("verified_runs", 0) + int(row.get("last_session") != session),
            ),
        )
        self._release()
        return True

    def stop(self, reason):
        if self.closed:
            return
        if (
            self.hit
            and (self.pattern.reader or (self.delegation.used and self.delegation.completed))
            and self.manager.entry(self.pattern)
        ):
            self.manager.rollback(self.pattern.key, reason)
        self.audit.update(status="discarded", reason=reason)
        self._write()
        self._release()

    def _release(self):
        self.closed = True
        self.fresh.clear()
        self.delegation.previous = None
        self.delegation.trigger_pixels = None

    def _write(self):
        name = self.audit.setdefault("record", uuid4().hex)
        d = self.delegation
        self.audit.update(
            updated=stamp(),
            proof=d.audit.get("proof", []),
            operation=d.audit.get("operation"),
            completed_ns=d.completed,
        )
        atomic(self.manager.directory / "history" / (name + ".json"), self.audit)
