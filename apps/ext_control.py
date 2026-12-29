"""Typed hand-off to the existing foreground game controller, never a shell command."""

from ext_intf.control import FIELD_KEYS, GENSHIN_KEYS, _ZZZ_KEYS, Command


def command_mode(mode, control):
    """A replay proposal is data only. A live request must never carry that marker."""
    return (mode == "live" and "simulation_only" not in control) or (
        mode == "replay" and control.get("simulation_only") is True
    )


def operations(game):
    keys = {
        "starrail": ("f4", "guide_down", "guide_up"),
        "zzz": _ZZZ_KEYS,
        "wuthering": ("wu_events_down", "wu_bag_tabs_down", "wu_reward_down"),
        "genshin": (),
        "nte": (),
    }[game]
    if game in ("wuthering", "genshin", "nte"):
        omit = (
            {"nte_guide", "field_4", "field_back", "field_fine_left", "field_fine_right"}
            if game == "wuthering"
            else {"field_echo"}
        )
        if game != "nte":
            omit.update(("nte_guide", "nte_step"))
        if game != "genshin":
            omit.update(GENSHIN_KEYS)
        keys += tuple(key for key in FIELD_KEYS if key not in omit)
    return ["click_element", "escape", *keys]


def valid_command(game, action, offered):
    if not isinstance(action, dict) or not isinstance(offered, list):
        return False
    op = action.get("op")
    if not isinstance(op, str) or op not in offered or op not in operations(game):
        return False
    if op == "click_element":
        return set(action) == {"op", "x", "y"} and all(
            type(action[k]) is int and 0 < action[k] < 1000 for k in ("x", "y")
        )
    return set(action) == {"op"}


def command_for(frame, action):
    op = action["op"]
    if op != "click_element":
        return Command.for_frame(frame, op)
    width, height = frame.reference_size or frame.window.client_size
    # The VI projection removes the UID strip before resizing the preview.
    x, y = (action["x"] * width // 1000, action["y"] * int(height * 0.962) // 1000)
    return Command.for_frame(frame, op, (x, y, x + 1, y + 1))


def _same_signin_button(a, b):
    """ZZZ pulses the button fill. Keep the label, position and surrounding card."""
    import cv2

    # Preserve the original strokes. Downsampling blends text with the pulsing fill.
    def masks(im):
        blue, green, red = cv2.split(im)
        fill = (blue < 40) & (green >= 155) & (red >= 115)
        h, w = im.shape[:2]
        ink = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)[h // 4 : 3 * h // 4, w // 4 : 3 * w // 4] < 70
        return fill, ink

    f, u = masks(a)
    g, v = masks(b)
    if f.mean() < 0.35 or u.mean() < 0.065:
        return None  # Not a highlighted text button. Apply the ordinary check.
    if g.mean() < 0.35 or v.mean() < 0.065:
        return False
    if (f ^ g).mean() > 0.06 or (u & v).sum() < 0.93 * (u | v).sum():
        return False
    # Changes outside the pulsing colour, e.g. a new modal, still veto input.
    return cv2.absdiff(a, b)[~(f & g)].mean() < 12


def unchanged(before, current, action, *, zzz_signin=False):
    """Reject an old button on a changed page. The client crop excludes desktop UI."""
    import cv2
    import numpy as np

    if before.shape != current.shape:
        return False
    if action["op"] == "wu_reward_down":
        from visual_processing.games.wuthering_tacet import stacked_reward

        return stacked_reward(current) and stacked_reward(before)
    h, w = before.shape[:2]
    crops = [(0, 0, w, h, 26)]
    if action["op"] == "click_element":
        x, y = action["x"] * w // 1000, action["y"] * int(h * 0.962) // 1000
        crops.append((max(0, x - w // 22), max(0, y - h // 32), x + w // 22, y + h // 32, 12))
    for index, (l, t, r, b, threshold) in enumerate(crops):
        a, z = [
            cv2.resize(im[t:b, l:r, :3], (80, 45), interpolation=cv2.INTER_AREA)
            for im in (before, current)
        ]
        delta = np.mean(cv2.absdiff(a, z))
        if index == 0:
            page_delta = delta
        elif zzz_signin:
            match = _same_signin_button(before[t:b, l:r, :3], current[t:b, l:r, :3])
            if match is not None:
                return bool(match and page_delta < 14)
        if delta > threshold:
            return False
    return True
