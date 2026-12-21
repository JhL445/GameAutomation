"""Read visible guide categories and weekly rows, never guess a row from an index."""

import re

from ..observation import compact
from .starrail_panels import _element


def remaining(text):
    match = re.search(
        r"(?:本周)?(?:剩余(?:可领取奖励|奖励领取|挑战|领奖|奖励|领取)?次数|剩余可领取奖励次数)[:：]?([0-3])/3(?!\d)",
        text,
    )
    return int(match[1]) if match else None


async def guide_categories(reader):
    result = reader.result
    rect = (269, 286, 669, 889)
    labels = await reader.lines("categories", rect)
    categories = []
    for line in labels:
        label = compact(line.text)
        if label.startswith(
            ("培养目标", "饰品提取", "拟造花萼", "凝滞虚影", "侵蚀隧洞", "历战余响", "遗器合成")
        ):
            categories.append((label, line.box_client))
            if label in ("历战余响", "培养目标"):
                _element(
                    result,
                    "echo_tab" if label == "历战余响" else "back_build",
                    label,
                    line.box_client,
                )
    if len(categories) >= 2:
        result.facts["categories"] = categories
        _element(result, "category_list", "生存索引分类", rect)
    if result.scene == "BUILD_PLAN":
        return True
    panel = await reader.lines("echo_rows", (691, 275, 1667, 919))
    rows = [(compact(l.text), l.box_client) for l in panel]
    if (
        any(t == "历战余响" for t, _ in categories)
        and any(t.rstrip(":：") == "本周可领取奖励次数" and b[1] < 350 for t, b in rows)
        and any(t == "历战余响合计次数上限" and 390 < b[1] < 440 for t, b in rows)
    ):
        # The limit sits above the list. Require the first row to be fully
        # aligned with the banner, along with its own price and Enter button.
        meter = await reader.text(
            "echo_count", (886, 349, 1000, 403), scale=3, invert=True, threshold=214
        )
        if re.fullmatch(r"[0-3]/3", meter):
            result.scene = "ECHO_LIST"
            result.facts.update(remaining=int(meter[0]), at_top=False)
            for i, top in enumerate((465, 663)):
                names = [
                    t
                    for t, b in rows
                    if 876 <= b[0] <= 912
                    and abs(b[1] - top) <= 8
                    and re.fullmatch(r"[\u4e00-\u9fff·]{2,18}", t)
                ]
                buttons = [
                    b
                    for t, b in rows
                    if t == "进入" and b[0] >= 1520 and abs(b[1] - top - 100) <= 10
                ]
                prices = [t for t, b in rows if b[0] >= 1510 and abs(b[1] - top - 22) <= 10]
                if len(names) != 1 or len(buttons) != 1 or prices != ["30"]:
                    continue
                stage = names[0] + "·历战余响"
                _element(result, "echo:" + stage, stage, buttons[0])
                if i == 0:
                    result.facts.update(at_top=True, first_row=stage)
            return True
    counts = [n for t, _ in rows if (n := remaining(t)) is not None]
    if len(counts) != 1 or not any(t == "历战余响" for t, _ in categories):
        if len(categories) >= 2:
            result.scene = "GUIDE_CATEGORIES"
            return True
        return False
    result.scene = "ECHO_LIST"
    result.facts.update(remaining=counts[0], at_top=False)
    names = [
        (t.replace(".", "·"), b)
        for t, b in rows
        if b[0] < 1300 and re.fullmatch(r"[\u4e00-\u9fff·.]{2,22}[·.]历战余响", t)
    ]
    names.sort(key=lambda pair: pair[1][1])
    for i, (stage, box) in enumerate(names):
        end = names[i + 1][1][1] if i + 1 < len(names) else 919
        buttons = [
            b
            for t, b in rows
            if t.strip("》>") in ("传送", "进入", "前往")
            and b[0] > 1350
            and box[1] - 15 <= b[1] < min(end, box[1] + 145)
        ]
        if len(buttons) == 1:
            _element(result, "echo:" + stage, stage, buttons[0])
    # The top selection requires positive evidence of a scrollbar thumb at the top.
    if (
        names
        and names[0][1][1] <= 414
        and await reader.text("echo_top", (694, 275, 1030, 341)) == "历战余响"
    ):
        import numpy as np

        bar = result.frame.pixels[344:850, 1662:1686, :3].mean(axis=2)
        dark = bar < 140
        if np.any((dark[:12].sum(axis=0) >= 10) & (dark[12:].sum(axis=0) < 440)):
            result.facts.update(at_top=True, first_row=names[0][0])
    return True
