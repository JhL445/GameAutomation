"""Tacet Field entry, selected interaction and payout observations, at 1080p."""

import re
import cv2

from .human_cues import matches
from .menu_ocr import for_image
from .wuthering_daily import remaining_plates


def category(model, image):
    return (
        model.match(image, "GUIDE", 0.82)
        and model.match(image, "RESERVE", 0.93)
        and for_image(image).read("tacet.category", (256, 705, 489, 766)) == "无音清剿"
    )


def _badge(image, y):
    """Compare the goal portrait and its miniature on the same menu."""
    portrait = image[165:206, 219:260, :3]
    icon = image[y - 21 : y + 6, 713:742, :3]
    return bool(
        portrait.std() > 18
        and icon.std() > 18
        and any(
            cv2.matchTemplate(
                icon,
                cv2.resize(portrait, (n, n), interpolation=cv2.INTER_AREA),
                cv2.TM_CCOEFF_NORMED,
            ).max()
            >= 0.76
            for n in (22, 20, 24)
        )
    )


def catalog(image):
    """Locate complete rows from their buttons, including a separate 前往 entry."""
    if getattr(image, "shape", ())[:2] != (1080, 1920):
        return []
    o = for_image(image)
    if o.read("tacet.filter", (711, 139, 959, 198)) != "合鸣套装筛选":
        return []
    strip = cv2.cvtColor(image[205:965, 1580:1852, :3], cv2.COLOR_BGR2GRAY)
    rows = []
    for x, top, width, height, area in cv2.connectedComponentsWithStats(
        (strip < 92).astype("uint8")
    )[2][1:]:
        if not (
            144 <= width <= 238
            and 34 <= height <= 55
            and area > 3500
            and 1810 <= 1580 + x + width <= 1848
        ):
            continue
        cy = int(205 + top + height // 2)
        y = cy - 36
        if y < 250 or y + 96 > 967:
            continue
        stage = o.read(f"tacet.label.{y}", (862, y - 27, 1173, y + 27))
        if not re.fullmatch(r"[\u4e00-\u9fff·]{2,12}无音区", stage or ""):
            continue
        action = o.read(f"tacet.go.{y}", (1612, y + 4, 1847, y + 68))
        if (
            action not in ("直接挑战", "前往")
            or o.read(f"tacet.echo.{y}", (879, y + 45, 1100, y + 96)) != "声骸套装"
        ):
            continue
        rows.append(dict(stage=stage, action=action, goal_badge=_badge(image, y), point=(1730, cy)))
    return rows


def direct_button(image, stage):
    """Re-read the exact row. No coordinate is taken from a plan or old frame."""
    matches = [row for row in catalog(image) if row["stage"] == stage]
    if len(matches) == 1 and matches[0]["action"] == "直接挑战":
        return matches[0]["point"]


def formation(model, image, slots):
    if model.party(image) != slots:
        return False
    o = for_image(image)
    return o.read("tacet.team", (177, 66, 677, 119)) == "影造圆庭·凝率" and (
        o.read("tacet.start", (1640, 956, 1820, 1018)) or ""
    ).endswith("启挑战")


def trial_block(image):
    """The refusal toast disappears well before the ordinary entry deadline."""
    if getattr(image, "shape", ())[:2] != (1080, 1920):
        return False
    line = for_image(image).read("tacet.trial", (734, 187, 1188, 242), pad=2, min_score=0.86)
    return bool(line and re.fullmatch("角色试用状态(?:下)?无法进入声之领域", line))


def fight(model, image, slots):
    return (
        model.arena(image) == "tacet"
        and model.read(image)[0] == "FIGHT"
        and model.party(image, hud=True) == slots
    )


def reward(model, image):
    # Called only after a confirmed clear. The banner fades before the
    # character reaches the reward. The F keycap and label must be on one row.
    return (
        not model.match(image, "CLOCK", 0.35)
        and not model.match(image, "WORLD", 0.82)
        and matches("wuthering", "reward", image)
    )


def stacked_reward(image):
    """The upper F prompt can be a different interaction even at zero range."""
    if not matches("wuthering", "reward", image, upper_key_only=True):
        return False
    lines = for_image(image)
    return (
        lines.read("seek.bottom", (1310, 589, 1520, 641)) == "领取奖励"
        and lines.read("seek.upper", (1310, 525, 1520, 577)) == "静静聆听"
    )


def obstructed_marker(model, image):
    """Weak icon evidence is only useful for looking away from a competing F prompt."""
    point = model._chest_marker(image, 0.45)
    if point and 743 <= point[0] <= 782 and 270 <= point[1] <= 306:
        if for_image(image).read("seek.listen", (1330, 530, 1470, 581)) == "静静聆听":
            return point
    return None


def offer(im, counter, multiplier):
    """Read the selected price and ordinary balance. A red price is not payable."""
    if (
        type(multiplier) is not int
        or multiplier not in (1, 2)
        or not matches("wuthering", "offer", im)
    ):
        return None
    lines = for_image(im)
    if (
        lines.read("tacet.single", (620, 651, 807, 711)) != "单倍领取"
        or lines.read("tacet.double", (1220, 651, 1418, 711)) != "双倍领取"
    ):
        return None
    amount = counter.read(im, (686, 19, 777, 45), r"([0-9]{1,3})/240")
    if type(amount) is not int or not 60 * multiplier <= amount <= 240:
        return None
    single = counter.read(im, (260, 326, 294, 351), r"([0-9]{1,3})")
    double = counter.read(im, (570, 326, 604, 351), r"([0-9]{1,3})")
    # An unaffordable double may be red and unreadable. A conflicting visible
    # price always blocks the operation, even if the selected price is right.
    if single != 60 or (double != 120 and not (amount < 120 and double is None)):
        return None
    return amount


def result(model, image, multiplier):
    """Return the remaining waveplates only with compatible success evidence.

    As more echoes appear, the green double badges slide vertically. Search
    separate columns, so adjacent correlation peaks cannot count twice.
    """
    if (
        type(multiplier) is not int
        or multiplier not in (1, 2)
        or not matches("wuthering", "again", image)
    ):
        return None
    ref = model.templates["DOUBLE_MARKS"][0][1]
    scores = [
        cv2.matchTemplate(image[360:780, x - 8 : x + 60, :3], ref, cv2.TM_CCOEFF_NORMED).max()
        for x in (386, 556, 725)
    ]
    if multiplier == 2 and sum(s >= 0.80 for s in scores) < 2:
        return None
    if multiplier == 1 and max(scores) >= 0.50:
        return None
    return remaining_plates(image)
