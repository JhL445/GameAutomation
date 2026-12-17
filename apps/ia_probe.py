"""Bind the two existing navigation routes to inferred nodes, without any input backend."""

from dataclasses import replace
from importlib import import_module

from apps.node_control import Locator


class Navigator:
    def __init__(self, game):
        self.tracker = Locator(game, phase_budget=True)
        self.route = import_module(f"apps.{game}.vision_route")
        self.phase = "entry"
        self.location = None
        self.proposal = None

    def plan(self):
        plan = self.route.PLANS[self.phase]
        # A scoped read (e.g. the active tab only) takes precedence over full detail.
        target = self.route.VIEW_REQUESTS.get(self.phase)
        if target and not plan.request.fields:
            return replace(plan, request=self.tracker.config.views[target].request)
        return plan

    def inspect(self, obs, d):
        self.location = self.tracker.observe(obs, d)
        self.proposal = None
        if self.location.node is not None and self.location.status != "watch":
            self.proposal = self.route.decide(self.phase, obs, d)
        return self.proposal

    def advance(self, move, receipt=None):
        """Only the owner of the feedback gate can commit its most recent proposal."""
        if move is None or move is not self.proposal:
            raise ValueError("invalid or consumed proposal")
        if move.operation:
            if not receipt:
                raise ValueError("missing receipt")
            self.tracker.after_input(receipt)
        elif receipt is not None:
            raise ValueError("unexpected receipt for observation")
        self.phase = move.destination
        self.proposal = None
