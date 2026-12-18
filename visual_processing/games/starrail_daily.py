"""Read fully visible Daily Training cards. Never press or infer a button."""

from __future__ import annotations

from dataclasses import replace
import re

from ..observation import Reader, compact
from ..visual import Region

ACTIVITY = (305, 340, 377, 374)
TRACK_END = (1582, 337, 1646, 374)
REFRESH = (1365, 898, 1667, 955)
REFRESH_TEXT = (1371, 898, 1667, 955)
REFRESH_PATTERN = re.compile(r"刷新时间(?:([0-9]{1,2})小时)?([0-9]{1,2})分钟")


def _gray(frame, rect):
    import cv2

    return cv2.cvtColor(Region(frame, rect).pixels, cv2.COLOR_BGRA2GRAY)


def has_spinner(frame):
    """Look for bright dots on the central ring of a dimmed guide, not just a dark view."""
    gray = _gray(frame, (855, 435, 1065, 645))
    if gray.mean() > 100:
        return False
    lights = gray > 160
    if lights.mean() > 0.06:
        return False
    points = [(105, 33), (177, 105), (105, 177), (33, 105)]
    return sum(lights[y - 13 : y + 13, x - 13 : x + 13].sum() >= 20 for x, y in points) >= 3


def loading_guide(reader):
    result = reader.result
    result.scene = "LOADING"
    result.facts["visible_tab"] = "每日实训"
    result.issues.append("loading_overlay")
    reader.note("overlay", method="dimmed_center_ring", roi_client=(855, 435, 1065, 645))


def card_spans(frame):
    """Find dark card footers below a light body. Do not parse clipped edge cards."""
    import numpy as np

    footer = _gray(frame, (235, 784, 1656, 795)).mean(axis=0) < 128
    edges = np.flatnonzero(np.diff(np.r_[0, footer, 0])).reshape(-1, 2) + 235
    spans, clipped = [], False
    for left, right in edges.tolist():
        width = right - left
        if width < 15 or width > 298:
            continue
        if _gray(frame, (left, 565, right, 645)).mean() < 200:
            continue
        if left == 235 or right == 1656:
            clipped = True
        elif 278 <= width <= 298:
            spans.append((left, right))
    return spans, clipped


def _single_zero(frame):
    """OCR can omit an isolated 0. Require one centered, hollow, symmetric dark glyph."""
    import cv2
    import numpy as np

    mask = (_gray(frame, ACTIVITY) < 100).astype(np.uint8)
    _, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    marks = [box for box in stats[1:] if box[4] >= 5]
    if len(marks) != 1:
        return False
    x, y, w, h, area = map(int, marks[0])
    if not (
        10 <= w <= 17
        and 20 <= h <= 26
        and abs(x + w / 2 - 36) <= 3
        and abs(y + h / 2 - 17) <= 3
        and 0.32 < area / (w * h) < 0.7
    ):
        return False
    glyph = mask[y : y + h, x : x + w]
    holes = cv2.connectedComponentsWithStats(1 - glyph, connectivity=4)[2][1:]
    interior = [
        box for box in holes if box[0] and box[1] and box[0] + box[2] < w and box[1] + box[3] < h
    ]
    return (
        len(interior) == 1
        and interior[0][3] >= h * 0.52
        and abs(interior[0][1] + interior[0][3] / 2 - h / 2) <= 2
    )


def parse_progress(text):
    match = re.fullmatch(r"进度([0-9]{1,5})/([0-9]{1,5})", text)
    if match and 0 <= int(match[1]) <= int(match[2]) and int(match[2]) > 0:
        return dict(current=int(match[1]), target=int(match[2]))
    return None


async def _unwrap(reader, prefix, mid, title):
    """OCR may drop one-character tails. A joined line cannot supply a click box."""
    import numpy as np

    frame = reader.result.frame
    parts = [(mid - 124, y, mid + 124, y + 32) for y in (480, 512)]
    pixels = np.concatenate([Region(frame, rect).pixels for rect in parts], axis=1)
    region = Region.full(replace(frame, pixels=pixels))
    lines = await reader.ocr.read(region, scale=2)
    if len(lines) == 1:
        candidate = re.sub(r"(?<=[次或])r", "「", compact(lines[0].text))
        reader.note(prefix + "joined", method="join_wrapped_lines", parts=parts, text=candidate)
        if (
            candidate.startswith(title)
            and candidate.count("「") == candidate.count("」")
            and len(candidate) > len(title)
        ):
            return candidate
    return title


async def _card(reader: Reader, index, left, right):
    mid = (left + right) // 2
    prefix = f"tasks.{index}."
    progress = parse_progress(
        await reader.text(prefix + "progress", (mid - 140, 413, mid + 17, 455))
    )
    if not progress:
        progress = parse_progress(
            await reader.text(prefix + "progress_wide", (mid - 140, 413, mid + 68, 455))
        )
    if not progress:
        progress = parse_progress(
            await reader.text(prefix + "progress_padded", (mid - 146, 404, mid + 99, 465))
        )
    title = await reader.text(prefix + "title", (mid - 130, 467, mid + 132, 575))
    if title.endswith("开拓") or "r" in title or title.count("「") != title.count("」"):
        wider = await reader.text(prefix + "title_wide", (mid - 146, 464, mid + 148, 578))
        title = re.sub(r"(?<=[次或])r", "「", wider or title)
        if reader.guide is not None and title.count("「") != title.count("」"):
            title = await _unwrap(reader, prefix, mid, title)
        if title.count("「") != title.count("」"):
            reader.result.issues.append(prefix + "title_truncated")
    reward = await reader.text(prefix + "reward", (mid - 32, 668, mid + 70, 727))
    amount = re.fullmatch(r"\+([0-9]{1,3})", reward)
    if amount and int(amount[1]) > 500:
        retry = await reader.text(prefix + "reward_retry", (mid - 37, 671, mid + 73, 722))
        amount = re.fullmatch(r"\+([1-5]00)", retry)
    labels = {"领取", "前往", "进行中", "已领取", "已完成", "本日活跃度已满"}
    # Decorative lettering can appear below the real status as another OCR line.
    # Require one known label, and never infer it from progress or button color.
    matches = []
    for name, rect in (
        ("label", (mid - 56, 785, mid + 95, 865)),
        ("label_retry", (mid - 32, 799, mid + 58, 850)),
        ("label_full", (mid - 116, 792, mid + 116, 858)),
    ):
        lines = await reader.lines(prefix + name, rect)
        matches = [line for line in lines if compact(line.text) in labels]
        if matches:
            break
    label = compact(matches[0].text) if len(matches) == 1 else None
    values = dict(
        title=title or None,
        progress=progress,
        reward_activity=int(amount[1]) if amount else None,
        status_text=label,
    )
    for field, value in values.items():
        if value is None:
            reader.result.issues.append(prefix + field + "_unreadable")
    return dict(
        **values,
        button=label if label in ("领取", "前往") else None,
        status_box_client=matches[0].box_client if label else None,
        box_client=(left, 403, right, 884),
    )


def _milestones(reader, value, end):
    if end != 500 or value is None:
        return
    claimed, pending = [], []
    for n, x in enumerate((637, 881, 1125, 1369, 1612), 1):
        if n * 100 > value:
            break
        roi = reader.result.frame.pixels[289:334, x - 22 : x + 36]
        b, g, r = (roi[:, :, i] for i in range(3))
        red = (r > 160) & (g < 90) & (b < 90)
        gold = (r > 200) & (b < 150) & (g > 115) & (g < 200)
        dark = (r[12:34, 8:36] < 125).sum()
        if red.sum() > 140 and gold.sum() > 1050 and dark > 230:
            pending.append(n * 100)
        elif (
            not red.any()
            and 580 < gold.sum() < 925
            and gold[19:28, 14:29].mean() > 0.55
            and dark < 30
        ):
            claimed.append(n * 100)
        else:
            reader.result.issues.append("uncertain_milestone")
    reader.result.facts.update(milestones_claimable=pending, milestones_claimed=claimed)
    reader.note("milestones", method="gold_check_or_red_badge", roi_client=(615, 289, 1648, 334))


async def daily_training(reader: Reader, brief: bool, *, counters_only=False):
    result = reader.result
    if has_spinner(result.frame):
        loading_guide(reader)
        return
    spans, clipped = card_spans(result.frame)
    reader.note("cards", method="light_body_dark_footer", spans=spans)
    if not spans:
        # The title can appear several frames before any cards, or behind an overlay.
        result.scene = (
            "LOADING" if _gray(result.frame, (610, 337, 1290, 930)).mean() < 32 else "UNKNOWN"
        )
        result.facts["visible_tab"] = "每日实训"
        result.issues.append("cards_not_visible")
        return
    result.scene = "DAILY_TRAINING"
    if brief:
        return
    current = await reader.text("activity.current", ACTIVITY)
    last = await reader.text("activity.track_end", TRACK_END)
    end = int(last) if re.fullmatch(r"[1-9][0-9]{1,3}", last) else None
    value = int(current) if re.fullmatch(r"[0-9]{1,3}", current) else None
    if value is None and not current and _single_zero(result.frame):
        value = 0
        reader.note("activity.zero", method="single_hollow_digit", roi_client=ACTIVITY)
    if end is not None and value is not None and value > end:
        value = None
    if value is None or end is None:
        result.issues.append("activity_unreadable")
    if counters_only:
        _milestones(reader, value, end)
        result.facts["activity"] = dict(current=value, track_end=end)
        return
    match = REFRESH_PATTERN.fullmatch(await reader.text("refresh", REFRESH))
    if not match:
        # The clock outline can appear as a stray character before the label.
        match = REFRESH_PATTERN.fullmatch(await reader.text("refresh_retry", REFRESH_TEXT))
    if not match:
        match = REFRESH_PATTERN.fullmatch(
            await reader.text("refresh_tight", (1385, 898, 1667, 955))
        )
    minutes = None
    if match and int(match[2]) < 60 and int(match[1] or 0) < 24:
        minutes = int(match[1] or 0) * 60 + int(match[2])
    if minutes is None:
        result.issues.append("refresh_unreadable")
    tasks = [await _card(reader, n, *span) for n, span in enumerate(spans)]
    _milestones(reader, value, end)
    result.facts.update(
        activity=dict(current=value, track_end=end),
        refresh_in_minutes=minutes,
        task_scope="fully_visible_only",
        clipped_card_visible=clipped,
        tasks=tasks,
    )
