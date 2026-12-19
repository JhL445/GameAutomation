"""Bind a reviewed stage and a visually checked, ordered roster before combat."""

from apps.combo_library import Battle, select

# The selected difficulty is read before entering. The activation HUD alone
# does not distinguish difficulty I from IV.
STAGES = {
    ("genshin", "SOLO"): ("逆悬的冰河", "冰蚀 I", 1),
    ("genshin", "ICE_IV"): ("逆悬的冰河", "冰蚀 IV", 1),
    ("wuthering", "DOMAIN"): ("余烬终课", "VI/90", 3),
}


def stage(model, image):
    if model.game == "wuthering":
        return "DOMAIN" if model.match(image, "DOMAIN", 0.82) else None
    if model.game == "genshin":
        low = model.match(image, "SOLO", 0.82) and model.match(image, "ICE_I", 0.86)
        high = model.match(image, "ICE_IV", 0.82)
        if low != high:
            return "SOLO" if low else "ICE_IV"
    return None


def choose(model, level, team, *, mode="standard"):
    name, difficulty, opener = STAGES.get((model.game, level), ("", "", 0))
    if mode == "main" and model.game == "wuthering":
        opener = 1
    return select(Battle(model.game, model.version, name, difficulty, team, opener, mode))


def ready(model, image, combo):
    return (
        model.read(image) == ("START", combo.battle.opener)
        and model.party(image, hud=True) == combo.battle.slots
    )
