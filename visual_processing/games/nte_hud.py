"""Read persistent keyboard labels independently of party identities or scenery."""

KEYS = (
    ("Enter", (8, 494, 70, 522)),
    ("F5", (157, 35, 182, 54)),
    ("ESC", (911, 34, 945, 55)),
    ("F1", (667, 34, 690, 54)),
    ("F2", (710, 34, 732, 54)),
    ("F3", (747, 35, 773, 54)),
    ("F4", (789, 35, 815, 53)),
)


def toolbar(lines, field, *, party, exit_only=False):
    """The party HUD alone is also present in combat and while seeking loot."""
    if exit_only and not party:
        return ()
    hits = []
    for label, box in KEYS:
        text = field(lines, box)
        if label == "Enter" and text != label:
            # The chat bubble can add an ellipsis or a Chinese glyph.
            text = field(lines, (30, 494, 70, 522))
        if label == "F4" and text != label:
            text = field(lines, (786, 33, 820, 54))
        if text == label:
            hits.append(label)
        elif label in ("Enter", "ESC") or (label == "F5" and exit_only):
            return ()
    shortcuts = sum(key in hits for key in ("F1", "F2", "F3", "F4"))
    if exit_only:
        return tuple(hits) if shortcuts >= 2 else ()
    if "F5" not in hits:
        # Some older city layouts have no readable upper-left shortcut.
        return tuple(hits) if party and shortcuts >= 3 else ()
    if not shortcuts:
        return ()
    if not party:
        # Portraits can fade in late. Require the independent bag shortcut.
        if field(lines, (825, 33, 858, 55)) != "B":
            return ()
        hits.append("B")
    return tuple(hits)
