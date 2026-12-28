"""WuWa-specific conversion of horizontal HP lines and HUD arrows into movement."""

from visual_processing.games.combat_targets import sector


def bearing(bar):
    if not bar:
        return "wu_flurry"
    x, y, width = bar
    if x < 700:
        return "wu_strafe_left"
    if x > 1220:
        return "wu_strafe_right"
    if y < 400 and width < 245:
        return "wu_advance"
    return "wu_flurry"


def agrees(origin, current):
    if not origin or not current or bearing(origin) != bearing(current):
        return False
    # The selected HP bar can switch between two enemies in the same
    # frontal wave. A short forward flurry still approaches the group.
    if bearing(origin) == "wu_advance" and abs(origin[1] - current[1]) <= 40:
        return True
    return abs(origin[0] - current[0]) <= 150 and abs(origin[1] - current[1]) <= 95


def approach(pointer):
    return {
        "front": "wu_advance",
        "back": "wu_return",
        "left": "wu_strafe_left",
        "right": "wu_strafe_right",
    }[sector("wuthering", pointer)]
