"""NTE official launcher and patch compatibility, independent of Win32."""

import re

REFERENCE = "1.6.8"


def gallery_compatible(version):
    """A package identifies evidence. Actual stage and party decide compatibility."""
    return isinstance(version, str) and bool(re.fullmatch(r"[0-9]+(?:\.[0-9]+){2,3}", version))


def launcher_action(label, *, updating=False, update_only=False):
    if label == "开始更新" and not updating:
        return "update"
    if label == "开始游戏" and not update_only:
        return "start"
    return "wait"
