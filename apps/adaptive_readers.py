"""Read-only recovery routes. Evidence can select a reader, never a resource value or action."""

from functools import lru_cache

# Requests bind to one origin node and a destination already admitted by that game.
# Only a toolkit name and semantic anchors are persistent, never the image or account.
READERS = {
    ("starrail", "select_stage"): ("BUILD_PLAN", "guide_categories", "生存索引", "角色培养"),
    ("zzz", "daily.READY"): ("READY", "login_ready", "扳手工具栏", "点击进入游戏"),
    ("wuthering", "A6.target"): ("BALANCE", "waveplate", "素材获取", "培养目标"),
    ("nte", "pay.GALLERY_REWARD"): ("WORLD", "field_hud", "快捷键栏", "Enter 聊天"),
}


@lru_cache(maxsize=1)
def _login_model():
    from visual_processing.weights import MODELS
    from visual_processing.games.zzz import Vision

    return Vision.load(MODELS / "zzz" / "daily.npz")


def read_page(image, game, node):
    """Recognize the page even when irrelevant fields disagree. Never read stored scene labels."""
    spec = READERS.get((game, node))
    if not spec or getattr(image, "shape", ())[:2] != (1080, 1920) or not hasattr(image, "dtype"):
        return None
    from visual_processing.games.menu_ocr import for_image

    lines = for_image(image)
    if not lines.model:
        return None
    if game == "nte":
        from visual_processing.games.nte_city import field

        # Bright sky behind the shortcut strip can hide a letter in one keycap.
        # Chat and both ends of the strip, plus two independent interior keys.
        if (
            field(lines, (8, 494, 70, 522)) != "Enter"
            or field(lines, (157, 35, 182, 54)) != "F5"
            or field(lines, (911, 34, 945, 55)) != "ESC"
        ):
            return None
        labels = [
            field(lines, b)
            for b in (
                (667, 34, 690, 54),
                (710, 34, 732, 54),
                (747, 35, 773, 54),
                (789, 35, 815, 53),
            )
        ]
        return spec if sum(k == f"F{i}" for i, k in enumerate(labels, 1)) >= 2 else None
    if game == "zzz":
        from visual_processing.games.zzz_menu import login_text

        try:
            model = _login_model()
        except (OSError, ValueError, KeyError):
            return None
        return (
            spec if login_text(lines) == spec[3] and model.scores(image)["READY"] >= 0.94 else None
        )
    boxes = (
        ((97, 52, 210, 98), (731, 294, 853, 341))
        if game == "starrail"
        else ((94, 34, 252, 97), (274, 138, 436, 177))
    )
    labels = tuple(
        lines.read(f"recovery.{game}.{i}", rect, pad=3, min_score=0.85)
        for i, rect in enumerate(boxes)
    )
    return spec if labels == spec[2:] else None


def eligible(game, ctx):
    spec = READERS.get((game, ctx.get("state")))
    if (
        not spec
        or spec[0] not in ctx.get("expected", ())
        or ctx.get("observed") not in ("UNKNOWN", spec[0])
    ):
        return False
    if game == "nte" and ctx.get("last_intent") != "leave":
        return False
    return not (game == "starrail" and ctx.get("last_intent") != "FIND_ECHO")
