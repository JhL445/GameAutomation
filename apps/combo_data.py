"""Reviewed combat actions. Field rows are (scene, slot, operation, wait seconds).
ZZZ rows use the active portrait label, operation and minimum wait after receipt.
Only combat keys belong here. No navigation, spending, or reward clicks.
"""

ICE_I = tuple(
    ("FIGHT", slot, "field_" + action, delay)
    for slot, action, delay in (
        (1, "skill", 0.45),
        (1, "2", 0.24),
        (2, "skill", 0.35),
        (2, "attack", 0.12),
        (2, "attack", 0.38),
        (2, "3", 0.25),
        (3, "skill", 0.65),
        (3, "4", 0.25),
        (4, "skill", 0.7),
        (4, "1", 0.25),
        (1, "attack", 0.25),
        (1, "attack", 0.25),
    )
)
# Human demonstration. The heavy hold is split into bounded gestures so that
# a clear or interruption can stop output at the next observation.
STEEL_IV = tuple(
    ("FIGHT", slot, "field_" + op, delay)
    for slot, op, delay in (
        (1, "skill", 0.18),
        (1, "attack", 0.12),
        (1, "2", 0.24),
        (2, "skill", 0.20),
        (2, "attack", 0.12),
        (2, "attack", 0.12),
        (2, "4", 0.24),
        (4, "skill", 0.20),
        (4, "attack", 0.12),
        (4, "3", 0.24),
        (3, "skill", 0.18),
        (3, "burst", 0.50),
        (3, "1", 0.24),
        (1, "burst", 0.65),
        (1, "heavy", 0.12),
        (1, "heavy", 0.12),
        (1, "skill", 0.22),
    )
)

ICE_IV = ICE_I[:7] + tuple(
    ("FIGHT", slot, "field_" + a, t)
    for slot, a, t in [
        (3, "1", 0.23),
        (1, "burst", 1.45),
        (1, "heavy", 0.12),
        (1, "heavy", 0.12),
        (1, "heavy", 0.12),
        (1, "skill", 0.22),
    ]
    + [
        (1, a, 0.13)
        for a in (
            "attack",
            "attack",
            "heavy",
            "heavy",
            "attack",
            "attack",
            "skill",
            "burst",
            "heavy",
            "heavy",
            "attack",
            "attack",
            "skill",
            "heavy",
        )
    ]
    * 2
)


ASH_VI = tuple(
    ("FIGHT", slot, "field_" + action, delay)
    for slot, action, delay in (
        (3, "skill", 0.32),
        (3, "heavy", 0.1),
        (3, "echo", 0.28),
        (3, "burst", 2.4),
        (3, "2", 0.24),
        (2, "burst", 1),
        (2, "skill", 0.26),
        (2, "attack", 0.12),
        (2, "attack", 0.16),
        (2, "1", 0.2),
        (1, "skill", 0.25),
        (1, "attack", 0.15),
        (1, "attack", 0.1),
        (1, "heavy", 0.15),
        (1, "burst", 1.2),
        (1, "skill", 0.2),
        (1, "heavy", 0.1),
        (1, "attack", 0.1),
        (1, "attack", 0.1),
        (1, "heavy", 0.1),
        (1, "echo", 0.4),
        (1, "attack", 0.15),
        (1, "attack", 0.15),
        (1, "skill", 0.2),
        (1, "heavy", 0.1),
        (1, "burst", 0.6),
        (1, "2", 0.3),
        (2, "burst", 0.6),
        (2, "skill", 0.2),
        (2, "echo", 0.65),
        (2, "attack", 0.1),
        (2, "attack", 0.1),
        (2, "heavy", 0.12),
        (2, "skill", 0.2),
        (2, "1", 0.25),
        (1, "skill", 0.1),
        (1, "heavy", 0.2),
        (1, "burst", 0.7),
        (1, "attack", 0.13),
        (1, "attack", 0.1),
        (1, "heavy", 0.1),
        (1, "skill", 0.1),
        (1, "heavy", 0.1),
    )
)


# Each entry requires two fresh observations of the active character.
# Durations are minimum waits after the preceding receipt, not cast times.
ROTATION = (
    ("YIXUAN", "zzz_ultimate", 4.4),
    ("YIXUAN", "zzz_hold_dodge", 1.70),
    ("YIXUAN", "zzz_tap_attack", 1.40),
    ("YIXUAN", "zzz_next", 0.45),
    ("FUFU", "zzz_special", 0.45),
    ("FUFU", "zzz_next", 0.45),
    ("LUCIA", "zzz_special", 0.15),
    ("LUCIA", "zzz_tap_attack", 0.50),
    ("LUCIA", "zzz_next", 0.65),
)


# Separate follow-up budget. Confirm the active portrait before every hit.
CLEANUP = (
    ("YIXUAN", "zzz_hold_attack", 1.6),
    ("YIXUAN", "zzz_special", 0.1),
    ("YIXUAN", "zzz_special", 0.1),
    ("YIXUAN", "zzz_special", 1.1),
) * 2
TEAM_STEPS = ROTATION + CLEANUP


PATROL = (("CHARGED", "zzz_hold_attack", 0.0),)
HOLD = (("YIXUAN", "zzz_hold_attack", 3.1),) * 12
SOLO = (("YIXUAN", "zzz_ultimate", 5.5), ("YIXUAN", "zzz_hold_dodge", 3.4)) + HOLD[:10]


# Houdini VI. Movement and loot navigation require separate feedback.
HOUDINI = (
    ("field_skill", 0.4),
    ("field_burst", 1.5),
    ("field_heavy", 0.3),
    ("field_skill", 0.3),
    ("field_2", 0.35),
    ("field_skill", 0.4),
    ("field_burst", 1.4),
    ("field_heavy", 0.3),
)

# Two waves. Reassess orientation after the second cycle.
DOVE = (
    HOUDINI * 2
    + (("field_skill", 0.3), ("field_burst", 1.4), ("field_heavy", 0.25), ("field_1", 0.35))
    + HOUDINI
    + (("field_skill", 0.4), ("field_heavy", 0.4)) * 3
)
