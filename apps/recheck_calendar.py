"""One free login calendar slot. No launch, device input or model calls."""

from dataclasses import dataclass
import re

from apps.learning import EXCLUDE, SIGNIN, label

NODES = {
    "starrail": "events",
    "zzz": "signin",
    "nte": "signin",
    "wuthering": "B1.events",
    "genshin": "signin",
}
READY = ("领取", "可领取", "点击领取", "立即领取", "签到", "立即签到")
TAKEN = ("已领取", "已签到")
LATER = ("待签到", "待领取", "未解锁", "未开启")
PAID = re.compile(r"补签|付费|购买|交易|商城|兑换|充值|消耗|解锁奖励|支付|[¥￥]|通行证|大月卡")


def slot(cards):
    """A seven-day strip can only have one active day, after its claimed prefix."""
    if not cards or len(cards) != 7:
        return None
    n = sum(v in TAKEN for v in cards)
    k = sum(v in READY for v in cards)
    if (
        k > 1
        or not n + k
        or not all(v in TAKEN for v in cards[:n])
        or (k and cards[n] not in READY)
        or not all(v in LATER for v in cards[n + k :])
    ):
        return None
    return n + k, "claimable" if k else "claimed"


@dataclass(frozen=True)
class Page:
    kind: str = "wait"
    title: str = ""
    day: int = 0
    box: tuple = ()


def at(x, y):
    return x - 12, y - 8, x + 12, y + 8


def calendar(title, cards, box=None):
    name, target = label(title), slot(cards)
    if not name or EXCLUDE.search(name) or not target:
        return Page()
    day, state = target
    if state == "claimed":
        return Page(state, name, day)
    if not box or len(box) != 4:
        return Page()
    x, y, r, b = box
    if 0 < x < r < 1920 and 0 < y < b < 1080 and r - x <= 260 and b - y <= 100:
        return Page(state, name, day, tuple(box))
    return Page()


def rail_page(obs):
    if obs.scene != "TRAVEL_LOG" or obs.status != "ok" or obs.issues:
        return Page()
    cards = obs.facts.get("signin_cards")
    hits = [e["box_client"] for e in obs.elements if e["id"] == "signin_today"]
    if len(hits) != int(obs.facts.get("signin") == "claimable"):
        return Page()
    page = calendar(obs.facts.get("activity"), cards, hits[0] if hits else None)
    return page if page.day == obs.facts.get("signin_day") else Page()


def zzz_calendar(pixels):
    """Current ZZZ two-row login card, including the seventh full-height tile."""
    from visual_processing.games.menu_ocr import for_image

    lines = for_image(pixels)
    title = lines.read("benefits.title", (1440, 136, 1814, 214), pad=2, min_score=0.88)
    if title != "星途赴约":
        # On the O screen the activity name changes but the category and
        # seven counters are independent evidence of a free login calendar.
        if (
            lines.read("benefits.category", (1714, 258, 1857, 315), pad=2, min_score=0.86)
            != "签到活动"
        ):
            return Page()
        name = lines.read("benefits.event", (1411, 165, 1861, 260), pad=2, min_score=0.86)
        centers = [(x, y) for y in (650, 881) for x in (1106, 1305, 1505)] + [(1722, 881)]
        cards, ready = [], None
        for i, (x, y) in enumerate(centers):
            value = lines.read(
                f"benefits.count{i}", (x - 85, y - 23, x + 85, y + 23), pad=2, min_score=0.86
            )
            match = re.fullmatch(r"(已领取|领取)?[×xX]\d{1,3}", value or "")
            if not match:
                return Page()
            state = match[1] or "未解锁"
            if state == "领取":
                ready = at(x, y)
            cards.append(state)
        return calendar(name, cards, ready)
    centers = [(x, y) for y in (573, 841) for x in (1007, 1256, 1507)] + [(1740, 841)]
    cards = [
        lines.read(f"benefits.day{i}", (x - 74, y - 23, x + 74, y + 23))
        for i, (x, y) in enumerate(centers)
    ]
    ready = next((at(*xy) for text, xy in zip(cards, centers) if text in READY), None)
    return calendar(title, cards, ready)


def zzz_tab(pixels, title):
    """Only navigate to a named, unique item. Never use a stored row number."""
    from visual_processing.games.menu_ocr import for_image

    lines = for_image(pixels)
    if (
        not title
        or label(title) != title
        or EXCLUDE.search(title)
        or lines.read("benefits.header", (166, 20, 393, 90), pad=2, min_score=0.86) != "丽都嘉年华"
    ):
        return Page()
    hits = [
        y
        for y in (391, 468, 544, 618, 695, 771)
        if lines.read(f"benefits.tab{y}", (99, y - 30, 385, y + 30), pad=1, min_score=0.86) == title
    ]
    return Page("tab", box=at(234, hits[0])) if len(hits) == 1 else Page()


def native_page(game, pixels):
    if game == "zzz":
        return zzz_calendar(pixels)
    if game == "nte":
        from visual_processing.games.menu_ocr import for_image
        from visual_processing.games.nte_menu import CENTERS, sign_in

        data = sign_in(for_image(pixels))
        d = data.get("signin_ready")
        return calendar("环期赠礼", data.get("signin_tiles"), at(*CENTERS[d - 1]) if d else None)
    if game == "wuthering":
        from visual_processing.games.wuthering_daily import CARD_CENTERS, event_calendar

        data = event_calendar(pixels) or {}
        cards = data.get("calendar") or []
        box = at(*CARD_CENTERS[cards.index("可领取")]) if "可领取" in cards else None
        return calendar(data.get("event_name"), cards, box)
    return Page()


def text_page(game, lines):
    """ZZZ and Genshin lack a fixed calendar template. Require a named free
    sign-in page and all seven readable day states in visual order."""
    if game not in ("zzz", "genshin"):
        return Page()
    items = [("".join(line.text.split()), line.box_client) for line in lines]
    if any(PAID.search(t) or EXCLUDE.search(t) for t, _ in items):
        return Page()
    titles = {
        label(t)
        for t, (x, y, r, b) in items
        if 330 < x
        and y < 360
        and SIGNIN.search(t)
        and t not in READY + TAKEN + LATER
        and 4 <= len(t) <= 20
    }
    statuses = [(t, box) for t, box in items if t in READY + TAKEN + LATER]
    if len(titles) != 1 or len(statuses) != 7:
        return Page()
    # Separate tabs and unrelated modal buttons from the actual day row.
    statuses.sort(key=lambda pair: pair[1][0])
    y = [b[1] for _, b in statuses]
    dx = [b[1][0] - a[1][0] for a, b in zip(statuses, statuses[1:])]
    if min(y) < 400 or max(y) - min(y) > 38 or min(dx) < 65 or max(dx) > min(dx) * 1.65:
        return Page()
    return calendar(
        titles.pop(),
        [t for t, _ in statuses],
        next((box for t, box in statuses if t in READY), None),
    )


def lines_on(pixels, ocr=None):
    from types import SimpleNamespace
    import asyncio
    from visual_processing import WindowsOCR

    if pixels.shape[:2] != (1080, 1920):
        return []
    return asyncio.run(
        (ocr or WindowsOCR()).read(SimpleNamespace(rect=(0, 0, 1920, 1080), pixels=pixels), scale=1)
    )


class Claim:
    """Shared LA decisions. Live I/O and replay use the same state transitions."""

    def __init__(self, title, day):
        self.title, self.day = title, day
        self.previous = self.before = self.after = self.receipt = None

    def observe(self, frame, page):
        prev = self.previous
        self.previous = (frame.session_id, frame.frame_id, frame.captured_ns, page)
        if (
            self.after
            or not prev
            or prev[0] != frame.session_id
            or prev[1] + 1 != frame.frame_id
            or not 0 < frame.captured_ns - prev[2] <= 1_500_000_000
            or prev[3] != page
        ):
            return "wait"
        if page.kind not in ("claimed", "claimable"):
            return page.kind
        if (page.title, page.day) != (self.title, self.day):
            return "wrong_target"
        pair = dict(first=prev[1], last=frame.frame_id, state=page.kind)
        if page.kind == "claimable":
            if self.before or not page.box:
                return "wait"
            self.before = pair
            return "claim"
        if not self.before:
            self.after = pair
            return "already_claimed"
        if (
            self.receipt
            and prev[0] == self.receipt.session_id
            and prev[1] > self.receipt.frame_id
            and prev[2] > self.receipt.completed_ns
        ):
            self.after = pair
            return "verified"
        return "wait"

    def sent(self, frame, receipt):
        if (
            self.receipt
            or not self.before
            or self.before["last"] != frame.frame_id
            or receipt.state != "SENT"
            or receipt.session_id != frame.session_id
            or receipt.action != "reviewed_click"
            or receipt.frame_id != frame.frame_id
            or receipt.completed_ns < frame.captured_ns
        ):
            raise ValueError("unmatched claim receipt")
        self.receipt = receipt
        self.previous = None
