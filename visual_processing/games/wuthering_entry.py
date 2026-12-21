"""L3 login evidence in a 1920x1080 client, independent of the login artwork."""

import re

from .menu_ocr import for_image


def download_amount(text):
    match = re.fullmatch(
        r"正在下载[:：]?(\d{1,5}(?:\.\d{1,3})?)([GMK])B?/(\d{1,5}(?:\.\d{1,3})?)([GMK])B?",
        text,
    )
    if not match:
        return None
    units = {"K": 1, "M": 1024, "G": 1024**2}
    done = round(float(match[1]) * units[match[2]])
    total = round(float(match[3]) * units[match[4]])
    return (done, total) if total > 0 and done <= total else None


def progress(image):
    """A progress bar or a public notices icon alone cannot extend login."""
    lines = for_image(image)
    status = lines.read("resource", (90, 950, 460, 986), pad=0, min_score=0.92)
    shader = re.fullmatch(r"正在编译着色器[:：]?(\d{1,3})%", status)
    if shader and int(shader[1]) <= 100:
        return dict(done=int(shader[1]), total=100, label=status, phase="COMPILING_SHADERS")
    amount = download_amount(status)
    if amount is None:
        return None
    speed = lines.read("rate", (1610, 950, 1830, 986), pad=0, min_score=0.87)
    if not speed.startswith("速度"):
        return None
    return dict(done=amount[0], total=amount[1], label=status, rate=speed)


def connect(image):
    lines = for_image(image)
    text = lines.line("entry", (855, 978, 1065, 1046))
    return text in ("点击连接", "点击进入", "点击进入游戏") and (
        lines.line("settings", (1753, 666, 1870, 775), ("light", 131)) == "设置"
        or lines.line("notice", (1768, 170, 1867, 211), ("light", 151)) == "公告"
    )


def restart_prompt(image):
    """A completed resource package and the dedicated one-button restart dialog."""
    lines = for_image(image)
    title = lines.read("title", (451, 337, 507, 365), min_score=0.94)
    if title != "提示":
        return None
    message = lines.read("restart", (796, 507, 1095, 532), min_score=0.94)
    if re.sub("[，,。！! ]", "", message) != "更新完成游戏即将重启":
        return None
    rect = (1232, 664, 1289, 691)
    return rect if lines.read("confirm", rect, min_score=0.95) == "确认" else None


def maintenance_prompt(image):
    """Only the dated, single-day CN maintenance notice with a single confirm."""
    lines = for_image(image)
    title = lines.read("maintenance", (455, 336, 789, 366), min_score=0.94)
    date = re.fullmatch(r"(\d{1,2})月(\d{1,2})日停机维护公告", title)
    if not date:
        return None
    time = lines.read("hours", (868, 508, 1301, 537), min_score=0.94)
    period = re.fullmatch(
        r"(\d{1,2})月(\d{1,2})日(\d{2}):(\d{2})[~～-](\d{2}):(\d{2})\(UTC\+8\)", time
    )
    if not period or date.groups() != period.groups()[:2]:
        return None
    rect = (1232, 664, 1289, 691)
    if lines.read("accept", rect, min_score=0.95) != "确认":
        return None
    return tuple(map(int, period.groups())), rect


def notice_title(image):
    """Exclude the right-hand 公告 shortcut and all controls outside the modal."""
    lines = for_image(image)
    for ink in (("light", 185), ("dark", 74)):
        for text in lines.candidates("notice." + ink[0], (135, 65, 1550, 285), ink):
            if text in ("公告", "游戏公告", "系统公告", "版本公告", "更新公告", "活动公告"):
                return text
    return None
