"""Welkin and the login door are separate, non-repeatable UI prompts."""

from apps.field_entry import FieldEntry


def claim_scope(scene, index):
    if scene == "CLAIM":
        return (
            ("seek", {"TREE"}, False),
            ("pay", {"RESIN"}, False),
            ("pay", {"LOOT"}, True),
        )[index]
    if scene == "SEEK":
        return "seek", {"IN_RANGE", "SCAN", "TRUNK"}, False
    node = {
        "WORLD": "world",
        "BOOK": "daily.BOOK",
        "DAILY": "daily.DAILY",
        "BALANCE": "plan",
        "LOOT": "pay",
        "TARGET": "plan",
    }.get(scene, "entry")
    return node, {scene}, scene == "LOOT"


class Entry(FieldEntry):
    initial = "login"
    world_seconds = 2

    @staticmethod
    def scene(name):
        return "ENTRY" if name == "genshin" else (name or "UNKNOWN").upper()

    @property
    def pending(self):
        return "blessing" in self.sent and "welkin_receipt" not in self.sent

    @property
    def startup(self):
        return "blessing" not in self.sent

    @property
    def expected(self):
        if "welkin_receipt" in self.sent:
            return {"WORLD"}
        if self.pending:
            return {"WORLD", "WELKIN_RECEIPT"}
        return {"WORLD", "BLESSING", "WELKIN_RECEIPT"} | (set() if self.sent else {"ENTRY"})

    def recover(self, frame, name, trigger):
        # A free login overlay has no outstanding resin transaction. Keep the
        # original input in sent, but let the reviewer navigate to the world.
        if not frame or not frame.input_ready or not frame.window.is_foreground:
            return False
        if getattr(self, "calls", 0) >= 8 or self.owner.disposition:
            return False
        if self.review.attempted:
            previous = self.review
            self.review = self.owner.window(previous.node)
            self.review.enable(previous.gate.delegation.controller, trace=self.trace)
        self.calls = getattr(self, "calls", 0) + 1
        self.run.clear()
        self.capture(frame, self.scene(name))
        goal = "自主处理登录、公告、空月祝福和回执直到大世界。出现空白继续可直接操作。已进入大世界可 rejoin WORLD。"
        context = getattr(self.owner, "context", {})
        if context.get("mode") == "practice" and context.get("budget") == 0:
            goal += (
                "若重登后仍在未开战的秘境内，地脉异常说明先关。看到红色启动钥匙且没有战斗时，"
                "游戏锁定鼠标，使用 escape 退出秘境，勿点左上角。确认仅离开未领秘境后返回大世界。"
                "禁止启动挑战、领取、付费或使用道具。"
            )
        ok = self.review.ask(
            frame,
            trigger,
            scene=self.scene(name),
            expected=self.expected,
            startup=self.startup,
            attempts=3,
            trace=self.trace,
            level="L3",
            detail={
                "goal": goal,
                "submitted": sorted(self.sent),
                "rule": "不重复领取。禁止购买或补充树脂。",
            },
        )
        # A timed out read submitted no input. Retry once from a fresh frame,
        # never replay an instruction or override an explicit hold.
        reply = self.review.gate.result or {}
        if (
            not ok
            and reply.get("unavailable")
            and reply.get("timeout_stage") != "queue"
            and not getattr(self, "retried", False)
        ):
            self.retried = True
            self.owner.disposition = None
            self.arm(self.review.node)
            self.review.duration = 5
            return True
        return ok

    def resolve(self, frame, name):
        """Accept a verified hand-back on an unfamiliar HUD without replaying a click."""
        gate = self.review.gate
        result = gate.result or {}
        if not name and gate.accepted and gate.fresh(frame) and result.get("choice") == "rejoin":
            from apps.ext_control import unchanged
            from apps.agent_recovery import source

            d = gate.delegation
            if (
                d
                and d.identity == source(frame)
                and d.trigger_pixels is not None
                and unchanged(d.trigger_pixels, frame.pixels, {"op": "escape"})
            ):
                return {"WORLD": "WORLD", "WELKIN_RECEIPT": "welkin_receipt"}.get(result["scene"])
        return name

    def sent_once(self, name):
        if (
            name not in ("genshin", "blessing", "welkin_receipt")
            or self.scene(name) not in self.expected
        ):
            raise ValueError("unexpected admission input")
        self.owner.record(self.review.node, self.scene(name), "submitted")
        self.sent.add(name)
        self.arm("world")
