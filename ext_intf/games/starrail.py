"""Alias the original adapter path, including its module-level state."""

import sys
from visual_processing.games import starrail

sys.modules[__name__] = starrail
