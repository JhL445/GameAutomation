"""NTE's roster registry. A policy is attached to a portrait, not a number key."""

from collections.abc import Callable

from apps.combo_library import NTE_COIN_168
from apps.party import Character, TeamPlan

from . import canhong


class Canhong(Character):
    name = "残虹"

    def opener(self, key, state):
        # This variant has the 13-tap demonstration and icon calibration.
        # Other variants retain their own recorded attacks and skill timings.
        if key == "nte.gallery.l1:0" and canhong.authorized(state):
            return self

    @staticmethod
    def ready(image):
        return canhong.cue(image) in ("blade", *canhong.SPECIAL)

    def run(self, session, active_pair, deadline, **kwargs):
        return canhong.run(session, active_pair, deadline, slot=self.slot, **kwargs)


CHARACTERS = {NTE_COIN_168[1]: Canhong}

# A new profile supplies one reviewed portrait and a builder that edits a
# previously learned rotation with TeamPlan.with_member. A portrait alone
# never grants permission to use a different team's skills.
EXTRA_PORTRAITS: dict[str, Callable] = {}
TEAM_BUILDERS: dict[frozenset[str], Callable[[TeamPlan], TeamPlan]] = {}
