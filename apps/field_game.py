"""Per-game adapters for the shared foreground runner.

The CLI owns authorization and the session lifetime. Adapters describe where
to read local versions and which verified route applies to a specific game.
"""

from abc import ABC, abstractmethod
from configparser import ConfigParser
import json
from pathlib import Path

from apps.field_route import traverse
from apps.genshin import agent as genshin
from apps.wuthering import agent as wuthering
from visual_processing.games.training import Training


class FieldGame(ABC):
    """Specialize only the steps that differ between compatible field agents."""

    @property
    @abstractmethod
    def agent(self):
        """Module implementing MODEL, TARGET, DAILY, daily_plan and trial."""

    @property
    @abstractmethod
    def domain(self):
        """Verified sequence of navigation steps up to the activation HUD."""

    @abstractmethod
    def version(self, executable: Path) -> str:
        """Read installed version without starting a process."""

    def target(self, profile, owner, model, folder, *, detailed):
        frame = traverse(profile, owner, model, self.agent.TARGET, folder / "target")
        return model.target(frame.pixels)

    def rehearse(self, profile, owner, model, folder):
        """Claim at most one reward, only after proving the daily is complete."""
        frame = traverse(profile, owner, model, self.agent.DAILY, folder / "before")
        before = model.daily(frame.pixels)
        if self.agent.daily_plan(before) != "finish":
            return {"daily": before, "stop": "UNKNOWN_OR_UNFINISHED"}
        self.prepare_trial(profile, owner, model, folder)
        return self.agent.trial(profile, owner, model, folder / "one")

    def prepare_trial(self, profile, owner, model, folder):
        """Override if the trial needs an intermediate screen after the daily page."""


class GenshinGame(FieldGame):
    agent = genshin
    domain = genshin.ICE

    def version(self, executable):
        cfg = ConfigParser(interpolation=None)
        cfg.read(executable.with_name("config.ini"), encoding="utf-8-sig")
        return cfg["General"]["game_version"]

    def target(self, profile, owner, model, folder, *, detailed):
        # The guide's daily materials can be empty even with a training goal.
        if detailed:
            return self.agent.training(profile, owner, Training(), folder)
        return super().target(profile, owner, model, folder, detailed=False)


class WutheringGame(FieldGame):
    agent = wuthering
    domain = wuthering.DOMAIN

    def version(self, executable):
        path = executable.parents[3] / "launcherDownloadConfig.json"
        return json.loads(path.read_text(encoding="utf-8-sig"))["bundles"]["UHD"]["version"]

    def prepare_trial(self, profile, owner, model, folder):
        route = (("DAILY", (37, 164)), ("TARGET", None))
        traverse(profile, owner, model, route, folder / "target")


GAMES = {"genshin": GenshinGame(), "wuthering": WutheringGame()}
