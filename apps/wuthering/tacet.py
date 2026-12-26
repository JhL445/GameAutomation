"""Execution policy for the demonstrated tacet team. No stamina or UI operations."""

from dataclasses import replace
from itertools import groupby

from apps.combo_library import HUMAN

DEFAULT_MODE = "hybrid"
MODES = ("cadence", "track", "relay", "adaptive", "chase", "lock", "hybrid", "macro")


def middle_bound(profile):
    """Read the local binding. Never change the player's targeting preferences."""
    try:
        ini = profile.executable.parents[2] / "Saved/Config/WindowsNoEditor/Input.ini"
        return (
            'ActionMappings=(ActionName="锁定目标",bShift=False,bCtrl=False,bAlt=False,'
            "bCmd=False,Key=MiddleMouseButton)"
        ) in ini.read_text("utf-8-sig").splitlines()
    except (OSError, UnicodeError, IndexError):
        return False


def unclaimed(model, im):
    from visual_processing.games.human_cues import matches

    # The unclaimed chest can be outside interaction range after a reload.
    # This permits opening the exit dialog only. It never proves a clear.
    return (
        model.match(im, "HUD", 0.75)
        and not model.match(im, "CLOCK", 0.5)
        and not model.match(im, "WORLD", 0.82)
        and (
            matches("wuthering", "reward", im)
            or (
                (
                    model.match(im, "HUD", 0.88)
                    or (
                        model.match(im, "HUD", 0.79)
                        and model.match(im, "START_PARTY", 0.95)
                        and not model.match(im, "WORLD", 0.38)
                        and not model.match(im, "CLOCK", 0.35)
                        and not matches("wuthering", "tacet", im)
                    )
                )
                and (model.slot(im) in (1, 2, 3) or model._chest_marker(im, 0.92) is not None)
                and model.party(im, hud=True) == HUMAN["tacet"].slots
                and not model.match(im, "START", 0.68)
                and not model.arena(im)
            )
        )
    )


def stranded_form(model, im):
    """A relog can restore slot 3 without a combat receipt. Only permit Esc."""
    from visual_processing.games.human_cues import matches

    return (
        model.read(im) == ("ECHO", None)
        and model.slot(im) == 3
        and model.match(im, "ECHO", 0.90)
        and model.match(im, "CLOCK", 0.85)
        and matches("wuthering", "tacet", im)
        and model.party(im, hud=True) == HUMAN["tacet"].slots
    )


def leave_prompt(im):
    """Only the leave dialog has Retry on the left and Confirm on the right."""
    from visual_processing.games.human_cues import matches
    from visual_processing.games.menu_ocr import for_image

    if not matches("wuthering", "leave_dialog", im):
        return False
    o = for_image(im)
    return (
        o.line("leave", (830, 474, 1080, 565), ("dark", 118)) == "确认离开"
        and o.line("retry", (529, 643, 766, 708), ("light", 165)) == "重新挑战"
        and o.line("exit", (1178, 650, 1340, 705), ("light", 160)) == "确认"
    )


def cadence(combo, *, flurry=False, adaptive=False, macro=False):
    """Reconstruct holds in the legacy doubled-heavy encoding, for this team only."""
    if combo.id != "wuthering.tacet.l1" or combo.battle != HUMAN["tacet"]:
        raise ValueError("unsupported tacet rotation")
    adaptive = adaptive or macro
    steps = []
    for (_, slot, op), group in groupby(combo.steps, key=lambda row: row[:3]):
        rows = list(group)
        if op == "field_heavy" and len(rows) == 2 and slot in (1, 3):
            # Across three demonstrations slot 1 held ~2s and slot 3 ~4.9s.
            steps.append(("FIGHT", slot, "wu_sustain" if slot == 3 else "wu_charge", 0.14))
        elif op == "field_heavy" and len(rows) == 1 and slot == 1:
            # Brief finish tap in the recording, not another long hold.
            steps.append(("FIGHT", slot, "field_attack", 0.16))
        else:
            steps.extend(rows)
    if flurry or adaptive:
        grouped = []
        for (_, slot, op), group in groupby(steps, key=lambda row: row[:3]):
            rows = list(group)
            if op == "field_attack":
                # Reobserve between four-tap gestures. In the short rotation
                # keep one gesture at each transition and recheck skills.
                count = 1 if adaptive else min(3, (len(rows) + 1) // 2)
                if adaptive and slot == 2 and grouped and grouped[-1][2] == "field_burst":
                    # Demonstration frames 193-194: R flows directly into slot 1.
                    continue
                gesture = "wu_flurry"
                if macro:
                    # L1 66..234. The original fit clipped every run at three taps.
                    # Keep the four-tap relay around slot 3's transformation.
                    prev = grouped[-1][2] if grouped else None
                    if slot == 1:
                        gesture = "wu_pair" if prev is None else "wu_series"
                    elif slot == 3 and prev in ("field_3", "field_skill"):
                        gesture = "wu_pair" if prev == "field_3" else "wu_link"
                grouped.extend([("FIGHT", slot, gesture, 0.16)] * count)
            else:
                grouped.extend(rows)
        steps = grouped
        if adaptive and steps[-1][2] == "wu_charge" and steps[1][2] == "wu_charge":
            steps.pop()  # The recording ends partway into the next opener.
    return replace(combo, steps=tuple(steps))


def skill_cue(im, slot):
    """Team-specific Q/E icon observations, not a general cooldown reader."""
    if getattr(im, "shape", ())[:2] != (1080, 1920) or slot not in (1, 2):
        return None
    q = int((im[927:994, 1778:1845, :3].min(2) > 180).sum())
    e = int((im[927:994, 1563:1630, :3].min(2) > 180).sum())
    if slot == 1 and 1150 <= q <= 1950 and 180 <= e <= 900:
        ring = im[902:1015, 1754:1867, :3].astype("int16")
        b, g, r = (ring[:, :, i] for i in range(3))
        if ((b - r > 35) & (g - r > 14) & (g > 140) & (b > 190)).sum() >= 440:
            return "blue_form"
    if slot == 2:
        if q < 40:
            return "dark_q" if 390 <= e <= 740 else "dark_q_only"
        if 410 <= q <= 760:
            return "lit_q"
    return None


def enemy_bar(im):
    """Approximate target bearing from horizontal opponent HP bars in the arena.

    The bottom player HP, portraits, minimap and timer are outside the ROI.
    Width is a weak cue for choosing among targets, never a range estimate.
    """
    import cv2

    if getattr(im, "shape", ())[:2] != (1080, 1920):
        return None
    b, g, r = cv2.split(im[165:675:2, 85:1735:2, :3])
    mask = cv2.inRange(cv2.merge((b, g, r)), (0, 34, 154), (132, 151, 255))
    mask[(cv2.subtract(r, g) < 74) | (cv2.subtract(r, b) < 72) | (cv2.absdiff(g, b) > 47)] = 0
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (32, 2))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    bars = []
    for contour in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x, y, w, h = cv2.boundingRect(contour)
        if (
            2 <= h <= 7
            and 33 <= w <= 190
            and w >= 8 * h
            and cv2.countNonZero(mask[y : y + h, x : x + w]) >= 0.62 * w * h
        ):
            bars.append((85 + 2 * x + w, 165 + 2 * y + h, 2 * w))
    return min(bars, key=lambda b: abs(b[0] - 960) - 0.45 * b[2], default=None)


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
    return bool(
        origin
        and current
        and bearing(origin) == bearing(current)
        and abs(origin[0] - current[0]) <= 150
        and abs(origin[1] - current[1]) <= 95
    )


def approach(pointer):
    x, y, _ = pointer
    if abs(x - 960) < 235:
        return "wu_advance" if y < 495 else "wu_return"
    return "wu_strafe_left" if x < 960 else "wu_strafe_right"


def pursuit(image):
    """A visible HP bar takes precedence over other opponents off camera."""
    from visual_processing.games.wuthering_targets import pointers

    if enemy_bar(image):
        return None
    found = pointers(image)
    if not found or len({approach(p) for p in found}) != 1:
        return None
    return found[0]


def absent(image):
    """The game may have already selected a target during input preparation."""
    from visual_processing.games.wuthering_targets import lock_marker

    return not enemy_bar(image) and not lock_marker(image)


def reacquire(*, marker, bar, arrow, opening, count, ready):
    """Do not switch off a visible enemy. Losing a single HP bar is inconclusive."""
    if marker or bar or not ready or count >= 2:
        return None
    if arrow:
        return "reacquire"
    if opening and not count:
        return "acquire"
    return None


def same_target(a, b):
    return bool(
        a and b and approach(a) == approach(b) and (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 < 110**2
    )


def confirmed_pointer(before, after):
    """Only a direction still present in two fresh, unlocked frames qualifies."""
    from visual_processing.games.wuthering_targets import lock_marker

    current = pursuit(after)
    if (
        current
        and same_target(current, pursuit(before))
        and not (lock_marker(after) or lock_marker(before))
    ):
        return current
    return None


def obscured_fight(model, image, state):
    """Secondary evidence only inside an already bound practice fight."""
    from visual_processing.games.human_cues import matches

    scene, slot = state
    # The victory banner can precede a legible active portrait. A complete
    # ordered roster can replace that portrait, never the banner or clear pair.
    if (
        state == (None, None)
        and not model.match(image, "CLOCK", 0.35)
        and model.match(image, "HUD", 0.90)
        and model.match(image, "START_PARTY", 0.95)
        and not model.match(image, "START", 0.79)
        and not model.match(image, "WORLD", 0.38)
        and matches("wuthering", "won", image)
        and model.party(image, hud=True) == HUMAN["tacet"].slots
    ):
        return "CLEAR", None
    if (
        scene is None
        and slot in (1, 2, 3)
        and model.match(image, "CLOCK", 0.88)
        and model.match(image, "START_PARTY", 0.90)
        and not model.match(image, "ECHO", 0.7)
        and matches("wuthering", "tacet", image)
        and enemy_bar(image)
        and model.party(image, hud=True) == HUMAN["tacet"].slots
    ):
        return "FIGHT", slot
    return state


def next_gate(move, pressed_ns, completed_ns):
    """Demonstration intervals start at button-down, not after helper teardown."""
    return max(completed_ns, pressed_ns + int(move.delay * 1e9))


def may_hold(latest, now_ns, slot):
    """Renew a bounded press only while a recent observation permits it."""
    return (
        latest is not None
        and 0 <= now_ns - latest[0] < 400_000_000
        and latest[1] == ("FIGHT", slot)
    )
