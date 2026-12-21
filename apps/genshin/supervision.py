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
        return "blessing" in self.sent

    @property
    def startup(self):
        return not self.pending

    @property
    def expected(self):
        return (
            {"WORLD"} | (set() if "welkin_receipt" in self.sent else {"WELKIN_RECEIPT"})
            if self.pending
            else {"WORLD", "BLESSING"} | (set() if self.sent else {"ENTRY"})
        )

    def sent_once(self, name):
        if (
            name not in ("genshin", "blessing", "welkin_receipt")
            or self.scene(name) not in self.expected
        ):
            raise ValueError("unexpected admission input")
        self.owner.record(self.review.node, self.scene(name), "submitted")
        self.sent.add(name)
        self.arm("world")
