"""ZZZ keyboard menu and reward panels in the 1920 × 1080 model view."""

import numpy as np

from .menu_ocr import for_image


def zzz_mail_entry(image):
    """The Esc menu animates behind the stationary row of labelled shortcuts."""
    reader = for_image(image)

    def matches(x, text):
        return (
            reader.read(f"inbox.nav.{x}", (x - 58, 1018, x + 58, 1070), pad=1, min_score=0.86)
            == text
        )

    if (
        matches(558, "邮件")
        and sum(
            matches(x, text)
            for x, text in ((330, "更多"), (672, "设置"), (786, "公告"), (900, "成就"))
        )
        >= 2
    ):
        return (536, 946, 578, 988)
    return None


def mail_action(image):
    """Only a matched title and the left action can yield an actionable box."""
    reader = for_image(image)

    def matches(key, box, label):
        return reader.read("mail." + key, box, pad=2, min_score=0.86) == label

    if not (
        matches("title", (170, 22, 264, 77), "邮件")
        and matches("collect", (146, 1000, 274, 1056), "全部领取")
        and matches("other", (419, 1001, 545, 1053), "删除已读")
    ):
        return None

    # The active adjacent label provides a per-image white reference.
    def brightness(x):
        return np.percentile(image[1018:1041, x : x + 99, :3].min(axis=2), 95)

    collect = brightness(157)
    if collect < 138 and brightness(429) > 202:
        return "MAIL_EMPTY", None
    if collect > 202:
        return "MAIL_ALL", (157, 1018, 255, 1041)
    return None


def received(image):
    reader = for_image(image)
    return (
        reader.read("extras.obtained", (876, 385, 1032, 465), pad=2, min_score=0.86) == "获得"
        and reader.read("extras.ack", (897, 690, 1054, 767), pad=2, min_score=0.86) == "确认"
    )
