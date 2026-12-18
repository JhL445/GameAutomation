"""Behavior cloning for a small set of observed ZZZ transitions. No desktop IO."""

from collections import Counter, defaultdict
from dataclasses import dataclass

from ext_intf.control import Command
from ext_intf.launch import LaunchError
from ext_intf.reference import model_view

# Reviewed action bounds (960 x 540). Keep model outputs away from other buttons.
LIMITS = {
    "ENTRY": (440, 430, 520, 460),
    "READY": (440, 430, 520, 460),
    "MONTHLY": (460, 450, 500, 478),
    "WORLD": "f2",
    "CAFE_COUNTER": "interact",
    "BOX_COUNTER": "interact",
    "STORE_COUNTER": "interact",
    "SOLD": "escape",
    "DAILY_START": (425, 422, 536, 448),
    "DAILY_200": (425, 422, 536, 448),
    "DAILY_300": (425, 422, 536, 448),
    "DAILY_FULL": (770, 137, 800, 164),
    "CAFE_DIALOG": (410, 465, 555, 503),
    "CAFE_CHOICES": (732, 280, 840, 309),
    "FREE_BOX": (652, 219, 731, 288),
    "BOX_HALF": (414, 210, 527, 270),
    "BOX_REVEAL": (418, 236, 539, 299),
    "CARD": (415, 417, 551, 450),
    "COFFEE_REWARD": (421, 355, 540, 377),
    "BOX_REWARD": (421, 355, 540, 377),
    "DAILY_REWARD": (421, 355, 540, 377),
    "STORE_DIALOG": (410, 465, 555, 503),
    "STORE_CHOICES": (727, 322, 828, 347),
    "STORE_YESTERDAY": (664, 106, 695, 128),
    "STORE_EMPTY": (424, 350, 478, 404),
    "PROMOTER": (793, 505, 899, 528),
    "NEED_TAPES": (555, 348, 635, 405),
    "TAPES": (645, 507, 764, 525),
    "READY_STORE": (778, 475, 886, 499),
    "CONFIRM_STORE": (500, 303, 612, 327),
    "OPENED": (425, 303, 542, 323),
    "DONE": "finish",
}


@dataclass(frozen=True)
class Decision:
    intent: str
    operation: str
    point: tuple | None

    def bind(self, frame):
        if frame.window.game != "zzz" or not model_view(frame):
            raise LaunchError("WRONG_GAME", "错误的游戏或布局。")
        if self.operation == "finish":
            raise LaunchError("ACTION_DENIED", "已完成，无需输入。")
        box = None
        if self.point:
            x, y = self.point
            box = (x - 4, y - 4, x + 4, y + 4)
        return Command.for_frame(frame, self.operation, box)


def valid(scene, decision):
    limit = LIMITS.get(scene)
    if isinstance(limit, str):
        return decision.operation == limit and decision.point is None
    if not limit or decision.operation != "click_element" or not decision.point:
        return False
    x, y = decision.point
    return (
        type(x) is int
        and type(y) is int
        and limit[0] * 2 <= x < limit[2] * 2
        and limit[1] * 2 <= y < limit[3] * 2
    )


class Policy:
    def __init__(self, rules):
        self.rules = rules
        self.expected = {
            "ENTRY",
            "READY",
            "MONTHLY",
            "WORLD",
            "DONE",
            "DAILY_START",
            "DAILY_200",
            "DAILY_300",
            "DAILY_FULL",
        }
        self.used = set()
        self.points = 0
        self.last = None

    @staticmethod
    def fit(demos):
        votes = defaultdict(Counter)
        transitions = defaultdict(set)
        for scene, decision, result in demos:
            if not valid(scene, decision) or (scene != "DONE" and result not in LIMITS):
                raise ValueError(f"无效示范 {scene}")
            votes[scene][decision] += 1
            if result:
                transitions[scene].add(result)
        policy = {}
        for scene, counts in votes.items():
            if len(counts) != 1:
                raise ValueError("同一状态有多种动作，需要复核")
            decision = next(iter(counts))
            policy[scene] = {
                "intent": decision.intent,
                "operation": decision.operation,
                "point": decision.point,
                "next": sorted(transitions[scene]),
                "samples": counts[decision],
            }
        return policy

    def accepts(self, scene):
        # A late monthly prompt may cover the first F2 transition. It cannot
        # interrupt an activity or reopen a previous daily submission.
        if scene == "MONTHLY" and self.last == "WORLD":
            return not self.points and "MONTHLY" not in self.used
        if scene == "DONE" and self.last in {"WORLD", "DAILY_FULL"}:
            return True
        return scene in self.expected

    def decide(self, reading):
        scene = reading.scene
        if not self.accepts(scene) or scene not in self.rules:
            return None
        rule = self.rules[scene]
        action = Decision(rule["intent"], rule["operation"], rule["point"])
        if not valid(scene, action) or (scene != "WORLD" and scene in self.used):
            return None
        points = reading.facts.get("engagement")
        if points is not None and points < self.points:
            return None
        if scene == "DONE" and not (points == 400 and reading.facts.get("rewards_claimed") is True):
            return None
        return action

    def advance(self, reading):
        self.last = reading.scene
        self.used.add(reading.scene)
        self.expected = set(self.rules[reading.scene]["next"])
        if reading.scene == "READY" and "MONTHLY" in self.rules:
            self.expected.add("MONTHLY")
        self.points = reading.facts.get("engagement", self.points)
