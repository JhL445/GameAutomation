"""PP-OCRv6 anchors for the NTE city menus, in reference client pixels."""

from .menu_ocr import for_image


def field(m, box):
    return m.read(str(box), tuple(v * 2 for v in box))


def revenue(im):
    m = for_image(im)
    if field(m, (54, 15, 113, 32)) != "商铺管理" or "一咖舍" not in field(
        m, (60, 106, 145, 134)
    ).replace("舎", "舍"):
        return None
    if field(m, (152, 370, 204, 389)) != "累计营收":
        return None
    value = field(m, (205, 398, 310, 434)).replace(",", "").replace("，", "")
    if not value.isdecimal():
        value = field(m, (275, 397, 311, 434))
    return int(value) if value.isdecimal() else None


def gallery_loading(im):
    """Read-only transition cue. Black alone or a corner overlay is insufficient."""
    if im.shape[:2] != (1080, 1920):
        return False
    import cv2
    import numpy as np

    gray = cv2.cvtColor(im[:, :, :3], cv2.COLOR_BGR2GRAY)
    # Dim full-width wordmark, animated bright mascot in the lower right.
    # Exclude top overlay and bottom identification strip.
    if (gray[60:455:5, ::5] > 20).mean() > 0.01 or (gray[650:1020:5, :1520:5] > 20).mean() > 0.01:
        return False
    mascot = gray[785:1045, 1590:1860]
    if not 0.02 < (mascot > 150).mean() < 0.35:
        return False
    return all(
        0.03 < (part > 17).mean() < 0.35
        for part in np.array_split(gray[475:629, 80:1850], 5, axis=1)
    )


def income_total(im):
    m = for_image(im)
    value = field(m, (509, 354, 611, 390)).replace(",", "").replace("，", "")
    if value.isdecimal() and field(m, (461, 447, 502, 467)) == "确定":
        return int(value)


def final_tasks(m):
    return (
        field(m, (49, 17, 132, 42)) == "环期任务"
        and field(m, (205, 153, 280, 182)) == "每日任务"
        and field(m, (792, 431, 883, 460)) == "全部领取"
        and field(m, (812, 153, 863, 182)) == "领取"
        and all(
            field(m, b) == t
            for b, t in (
                ((334, 138, 476, 168), "任意消耗本性像素"),
                ((336, 207, 488, 237), "每日活跃到达100点"),
                ((331, 278, 484, 307), "本日获得10000方斯"),
                ((332, 345, 438, 378), "每日登录1次"),
                ((336, 172, 385, 193), "[1/1]"),
                ((335, 239, 409, 265), "[100/100]"),
                ((334, 307, 448, 329), "[10,000/10,000]"),
                ((334, 377, 377, 401), "[1/1]"),
            )
        )
    )


def recommended_tape(im):
    """Both fields come from the same source popup, never from the party name."""
    m = for_image(im)
    title = field(m, (460, 123, 568, 151)).replace(":", "：")
    source = field(m, (365, 422, 457, 443))
    if title.startswith("「") and title.endswith("」") and source.startswith("兔子洞·"):
        return title[1:-1], source.removeprefix("兔子洞·")


def panel(im):
    from .human_cues import matches

    if matches("nte", "pass_confirm", im):
        return "PASS_RECEIPT"
    m = for_image(im)
    if not m.model:
        return None
    if recommended_tape(im):
        return "RECOMMENDED"
    if (
        field(m, (49, 17, 132, 42)) == "历练奖赏"
        and field(m, (159, 229, 266, 259)) == "常规猎人补给"
        and field(m, (621, 430, 709, 460)) == "全部领取"
        and field(m, (774, 433, 904, 458)) == "解锁精锐猎人补给"
    ):
        return "LEVEL_REWARDS"
    if (
        field(m, (49, 17, 132, 42)) == "历练奖赏"
        and field(m, (159, 229, 266, 259)) == "常规猎人补给"
        and im[872:907, 1200:1460, :3].max() < 75
        and field(m, (774, 433, 904, 458)) == "解锁精锐猎人补给"
    ):
        return "PASS"
    if final_tasks(m):
        return "TASKS_FINAL"
    if field(m, (191, 133, 225, 148)) == "活跃度" and field(m, (49, 17, 132, 42)) == "探索指南":
        return "CITY_POINTS"
    if (
        field(m, (628, 154, 699, 177)) == "角色喜爱"
        and field(m, (726, 410, 803, 439)) == "批量赠送"
    ):
        return "PRESENTS"
    if (
        field(m, (455, 129, 502, 156)) == "获得"
        and field(m, (421, 469, 539, 491)) == "点击空白区域关闭"
    ):
        return "PASS_RECEIPT"
    if field(m, (45, 99, 112, 121)) == "角色列表" and field(m, (810, 45, 858, 69)) == "赠礼":
        return "ROSTER"
    if (
        field(m, (52, 18, 96, 44)) == "羁遇"
        and field(m, (746, 46, 793, 69)) == "赠礼"
        and field(m, (628, 411, 705, 438)) == "羁遇奖励"
    ):
        return "BOND"
    if (
        field(m, (449, 222, 511, 245)) == "获得物品"
        and field(m, (423, 468, 536, 490)) == "点击空白区域关闭"
        and field(m, (54, 15, 113, 32)) == "商铺管理"
    ):
        return "INCOME_PAID"
    if (
        field(m, (428, 73, 530, 102)) == "营收报告"
        and field(m, (443, 313, 519, 333)) == "店内总营收额"
    ):
        return "INCOME"
    if field(m, (54, 15, 113, 32)) == "商铺管理" and field(m, (152, 370, 204, 389)) == "累计营收":
        return "CAFE"
    title = m.read("heading", (114, 40, 242, 80))
    if title == "都市大亨" and "一咖舍" in m.read("store", (527, 580, 750, 690)):
        return "TYCOON"
    return None


def present(im, *, receipt=False):
    """A highlighted bag, favourite badge, ordinary daily counter and a single-send button."""
    import re

    import cv2
    import numpy as np

    m = for_image(im)
    name = field(m, (496, 77, 583, 122))
    daily = re.fullmatch(r"今日还能赠送(\d+)次礼物", field(m, (590, 365, 729, 382)))
    times = re.fullmatch(r"赠送([0-3])/3", field(m, (592, 414, 662, 436)))
    stock = field(m, (659, 277, 687, 295))
    affinity = field(m, (746, 132, 811, 147))
    if not (
        name == "妮夏"
        and daily
        and times
        and stock.isdecimal()
        and field(m, (646, 292, 691, 311)) == "400"
        and re.fullmatch(r"\d+/\d+", affinity)
    ):
        return None
    current, limit = map(int, affinity.split("/"))
    if (
        not limit
        or current > limit
        or (
            not receipt and (current == limit or min(int(times[1]), int(stock), int(daily[1])) <= 0)
        )
    ):
        return None
    icon = cv2.resize(im[509:556, 1282:1360, :3], (5, 3), interpolation=cv2.INTER_AREA).astype(
        float
    )
    badge = im[483:510, 1347:1375, :3].astype(float)
    if (
        np.mean((badge[:, :, 2] - badge[:, :, 1]) > 90) < 0.2
        or np.mean(
            abs(
                icon
                - [
                    [
                        [88, 60, 90],
                        [119, 88, 112],
                        [104, 67, 92],
                        [118, 88, 113],
                        [83, 56, 96],
                    ],
                    [
                        [97, 59, 86],
                        [125, 87, 111],
                        [117, 70, 93],
                        [132, 95, 119],
                        [101, 64, 91],
                    ],
                    [
                        [99, 54, 81],
                        [111, 67, 91],
                        [105, 54, 78],
                        [115, 73, 97],
                        [103, 58, 84],
                    ],
                ]
            )
        )
        > 12
    ):
        return None
    return dict(
        name=name,
        item="blue_bag",
        stock=int(stock),
        left=int(times[1]),
        affinity=affinity,
        daily=int(daily[1]),
    )


def points(im):
    m = for_image(im)
    raw = field(m, (177, 99, 236, 137))
    if not raw.isdecimal():
        raw = field(m, (183, 100, 235, 137))
    return (
        int(raw) if raw.isdecimal() else None,
        field(m, (166, 318, 293, 339)),
        field(m, (195, 360, 260, 383)),
        field(m, (201, 404, 252, 426)),
    )


def gallery(im):
    m = for_image(im)
    return (
        field(m, (632, 59, 755, 99)) == "雕塑展馆"
        and field(m, (743, 477, 802, 503)) == "进入"
        and field(m, (701, 446, 835, 477)).replace("x", "×") == "本性像素消耗×40"
    )


def free_entry_prompt(im):
    """Recognize the warning only, not a refill, payment or reward dialog."""
    if im.shape[:2] != (1080, 1920) or im[470:581:8, 85:215:8, :3].mean() < 201:
        return False
    m = for_image(im)
    return (
        field(m, (436, 177, 524, 206)) == "体力不足"
        and field(m, (267, 253, 692, 284)).replace("，", ",").rstrip("?？")
        == "当前「本性像素」不足无法获得全部奖励,是否仍要进入"
        and field(m, (370, 338, 414, 363)) == "取消"
        and field(m, (546, 338, 595, 363)) == "进入"
    )


def free_exit_prompt(im):
    """The unclaimed exhibition exit has two buttons. A generic confirm is insufficient."""
    if im.shape[:2] != (1080, 1920) or im[470:581:8, 300:388:8, :3].mean() < 201:
        return False
    m = for_image(im)
    return (
        field(m, (437, 169, 521, 205)) == "确认退出"
        and field(m, (395, 233, 562, 280)).rstrip("?？") == "是否退出异象空间"
        and field(m, (353, 340, 409, 373)) == "取消"
        and field(m, (554, 340, 601, 373)) == "确认"
    )


def gallery_vi(im):
    """The last difficulty button must be the only selected one."""
    import numpy as np

    if im.shape[:2] != (1080, 1920) or not gallery(im):
        return False
    buttons = [im[966:1001, x - 16 : x + 16, :3] for x in (74, 164, 254, 344, 434, 524)]
    white = [np.mean(button.min(axis=2) > 175) for button in buttons]
    return bool(white[-1] > 0.52 and max(white[:-1]) < 0.32)


def gallery_result(im):
    from .human_cues import matches

    m = for_image(im)
    return field(m, (319, 450, 421, 481)).startswith("退出") and (
        matches("nte", "again", im)
        or (
            field(m, (427, 121, 531, 155)) == "获得道具"
            and field(m, (553, 453, 632, 479)) == "再次挑战"
        )
    )


def level_receipt_close(im):
    """The new free-level overlay has two buttons. Only the right one confirms."""
    from .human_cues import matches

    if matches("nte", "pass_confirm", im):
        return (585, 399)
    if field(for_image(im), (421, 469, 539, 491)) == "点击空白区域关闭":
        return (480, 479)


def health_check(im):
    """Check the first 30% of the active health bar at the interaction prompt."""
    import numpy as np

    if im.shape[:2] != (1080, 1920):
        return "unknown"
    bar = im[1011:1019, 819:905, :3]
    strip = bar.min(axis=2).max(axis=0)
    # Below the warning threshold the game changes the fill from white to red.
    if ((bar[:, :10, 2] > 156) & (bar[:, :10, :2].max(axis=2) < 97)).sum() >= 22:
        return "low"
    if np.mean(strip > 211) > 0.94:
        return "ok"
    if np.mean(strip[:9] > 211) > 0.8 and np.mean(strip[-12:] < 125) > 0.8:
        return "low"
    return "unknown"


def _layout_arcs(im, cx):
    """Use a single shared alignment for all four slots, never a per-slot best fit."""
    import numpy as np

    theta = np.deg2rad(np.arange(177, 38, -3))
    radii = np.arange(38, 41)[:, None]
    x = np.rint(cx + radii * np.cos(theta)).astype(int)
    y = np.rint(radii * np.sin(theta)).astype(int)
    values, levels = [], []
    for cy in (250, 382, 514, 646):
        b, g, r = np.median(im[cy + y, x, :3], axis=0).T
        red = (r > 143) & (b < 117) & (g < 95)
        white = np.minimum(np.minimum(b, g), r) > 172
        dark = np.maximum(np.maximum(b, g), r) < 135
        if red[:2].all() and dark[16:].mean() > 0.76:
            values.append("low")
        elif white[:15].sum() >= 14:
            # The last bright pixel of a full arc falls one sample earlier in the city.
            values.append("full" if white[:46].sum() >= 45 and white[44] else "ok")
        elif dark.mean() > 0.93:
            values.append("empty")
        else:
            values.append("unknown")
        # 46 visible ticks and one guard. The unfilled arc is translucent:
        # count from the start to the first two missing ticks, ignoring
        # background highlights farther along the arc. Status still gates entry.
        status = values[-1]
        level = {"full": 100, "empty": 0}.get(status)
        if status in ("ok", "low"):
            fill = white if status == "ok" else red
            gaps = np.flatnonzero(~fill[:-1] & ~fill[1:])
            if gaps.size:
                count = int(gaps[0])
                if count >= (2 if status == "low" else 14) and fill[:count].sum() >= count - 1:
                    level = round(100 * count / 46)
        levels.append(level)
    # A black screen cannot establish that anyone is down.
    if sum(v in ("ok", "low", "full") for v in values) < 3 or (
        values == ["full"] * 4 and im[205:700, 1750:1850, :3].std() < 12
    ):
        return ("unknown",) * 4, (None,) * 4
    return tuple(values), tuple(levels)


def _party_reading(im):
    """The overworld shifts the whole party HUD nine pixels left of the arena HUD."""
    if im.shape[:2] != (1080, 1920) or im.ndim != 3 or im.shape[2] < 3:
        return ("unknown",) * 4, (None,) * 4
    fight = _layout_arcs(im, 1797)
    return _layout_arcs(im, 1788) if fight[0] == ("unknown",) * 4 else fight


def party_arcs(im):
    return _party_reading(im)[0]


def city_hud(im):
    """Read the player HUD on any city map. Do not infer healing or a location."""
    from .nte_hud import toolbar

    if im.shape[:2] != (1080, 1920) or health_check(im) == "unknown":
        return False
    party = sum(v in ("full", "ok", "low") for v in party_arcs(im)) >= 3
    return bool(toolbar(for_image(im), field, party=party))


def party_health(pair):
    """Only two independent exposures of the same HUD can request or clear healing."""
    require_pair = len(pair) == 2 and pair[0].session_id == pair[1].session_id
    if (
        not require_pair
        or pair[0].frame_id + 1 != pair[1].frame_id
        or not (0 < pair[1].captured_ns - pair[0].captured_ns <= 1_500_000_000)
    ):
        return {"status": "unknown", "slots": [], "active": "unknown"}
    (left, a_pct), (right, b_pct) = (_party_reading(f.pixels) for f in pair)
    active, other = (health_check(f.pixels) for f in pair)
    active = active if active == other else "unknown"
    slots = [
        a if a == b else "ok" if {a, b} == {"ok", "full"} else "unknown"
        for a, b in zip(left, right)
    ]
    if active == "low" or any(s in ("low", "empty") for s in slots):
        status = "low"
    elif "unknown" in slots:
        status = "unknown"
    elif slots == ["full"] * 4 and active == "ok":
        status = "full"
    else:
        status = "ok"
    percentages = [
        b if label != "unknown" and a is not None and b is not None and abs(a - b) <= 5 else None
        for label, a, b in zip(slots, a_pct, b_pct)
    ]
    return dict(
        status=status,
        slots=slots,
        percentages=percentages,
        active=active,
        session_id=pair[-1].session_id,
        frames=[f.frame_id for f in pair],
    )
