"""Wuthering Waves login and settlement guards. No template or input ownership."""

from apps.field_entry import FieldEntry


class Entry(FieldEntry):
    @property
    def startup(self):
        return "monthly_card" not in self.sent

    @staticmethod
    def scene(name):
        return "ENTRY" if name == "wuthering" else (name or "UNKNOWN").upper()

    @property
    def pending(self):
        return "monthly_card" in self.sent and "monthly_received" not in self.sent

    @property
    def expected(self):
        if self.pending:
            return {"MONTHLY_RECEIVED"}
        if "monthly_received" in self.sent:
            return {"WORLD"}
        return {"MONTHLY_CARD", "WORLD"} | (set() if self.sent else {"ENTRY"})

    def sent_once(self, name):
        if self.scene(name) not in self.expected:
            raise ValueError("unexpected login step")
        self.owner.record(self.review.node, self.scene(name), "submitted")
        self.sent.add(name)
        self.arm(
            {
                "wuthering": "A2.monthly",
                "monthly_card": "A2.gift",
                "monthly_received": "A2.world",
            }[name]
        )


# A paid-card receipt is a short modal transition, not a new client launch.
GIFT_REVIEW_SECONDS = 8


async def login_prompt(frame, steps, vp, *, pending=False):
    """Probe the animated +90 receipt only behind a confirmed card input."""
    from visual_processing.levels.wuthering import card_anchors

    label = steps.identify(frame.pixels)
    if label == "monthly_received":
        return label
    if pending:
        from visual_processing.games.waveplate_ocr import monthly_receipt

        if monthly_receipt(frame.pixels):
            return "monthly_received"
        # Keep observing the original card without submitting it again.
        return "monthly_card" if label == "monthly_card" else None
    if label == "monthly_card":
        return label
    if not label and card_anchors(frame.pixels, steps.pages):
        o = await vp.process(frame, level="L3")
        if o.scene == "MONTHLY_CARD" and o.confidence.scene == "high" and not o.issues:
            return "monthly_card"
    return None


def claim_scope(step, index, multiplier):
    if step == "CHEST":
        return "C4.seek", {"IN_RANGE", "CHEST"}, False
    if step == "CLAIM":
        return (
            ("C4.interact", {"REWARD"}, False),
            ("C4.cost", {"DOUBLE" if multiplier == 2 else "SINGLE"}, False),
            ("C5.result", {"SETTLED"}, True),
        )[index]
    phases = {
        "UNCLAIMED": "C6.free",
        "FREE_EXIT": "C6.free",
        "WORLD": "A2.world",
        "GUIDE": "B1.guide",
        "DAILY": "B1.daily",
        "TARGET": "A6.target",
        "SUPPORTED_TARGET": "A6.target",
        "BUDGET": "A6.target",
        "DOMAIN": "B6.domain",
        "TACET_TAB": "B1.guide",
        "TACET": "B5.tacet",
        "TACET_FIGHT": "C2.start",
        "TEAM": "team.party",
        "READY": "C2.ready",
        "START": "C2.start",
        "SETTLED": "C5.result",
        "RECHALLENGE": "C5.result",
        "BALANCE": "A6.target",
    }
    return phases[step], {step}, False
