"""Chinese NTE seven-day login event. No intent inferred from red dots."""

from types import SimpleNamespace

from .menu_ocr import for_image
from .nte_menu import CENTERS, sign_in


async def daily_gift(im, ocr):
    """Return the one yellow sign-in action with a verified, localized label."""
    import cv2

    if im.shape[:2] != (1080, 1920):
        return None

    local = for_image(im)
    tiles = sign_in(local) if local.model else {}
    if tiles:
        day = tiles.get("signin_ready")
        if day is None:
            return None
        x, y = CENTERS[day - 1]
        return {"day": day, "button": (x // 2, y // 2), "box_client": local.box(f"event.day{day}")}

    async def lines(rect):
        x, y, r, b = rect
        region = SimpleNamespace(rect=rect, pixels=im[y:b, x:r, :3])
        return await ocr.read(region, scale=2)

    def compact(line):
        return "".join(line.text.split())

    title = await lines((1440, 125, 1896, 271))
    if len(title) != 1 or compact(title[0]).replace("贈", "赠") != "环期赠礼":
        return None
    caption = await lines((1583, 301, 1863, 365))
    if len(caption) != 1 or compact(caption[0]) != "签到领取奖励":
        return None
    active = []
    for i, (x, y) in enumerate(CENTERS, 1):
        patch = im[y - 10 : y + 10, x - 65 : x + 65, :3]
        if cv2.countNonZero(cv2.inRange(patch, (0, 154, 193), (155, 255, 255))) < 900:
            continue
        label = await lines((x - 84, y - 36, x + 84, y + 36))
        if len(label) != 1 or compact(label[0]) != "可领取":
            return None
        left, top, right, bottom = label[0].box_client
        if abs((left + right) // 2 - x) > 13 or abs((top + bottom) // 2 - y) > 12:
            return None
        active.append(
            {"day": i, "button": (x // 2, y // 2), "box_client": (left, top, right, bottom)}
        )
    return active[0] if len(active) == 1 else None


async def claimed_gift(im, ocr, day):
    """Only a checked text on the same tile confirms the result."""
    if type(day) is not int or not 1 <= day <= len(CENTERS):
        return False
    local = for_image(im)
    gift = sign_in(local) if local.model else {}
    if gift.get("signin_conflict"):
        return False
    tiles = gift.get("signin_tiles")
    if tiles:
        return tiles[day - 1] == "已领取"
    x, y = CENTERS[day - 1]
    region = SimpleNamespace(
        rect=(x - 84, y - 36, x + 84, y + 36), pixels=im[y - 36 : y + 36, x - 84 : x + 84, :3]
    )
    lines = await ocr.read(region, scale=3)
    return len(lines) == 1 and "".join(lines[0].text.split()) == "已领取"
