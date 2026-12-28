"""Optional expedition round trip. Never grants permission to change a route or party."""

from visual_processing.games.genshin_expedition import read
from visual_processing.games.genshin_rewards import Cue, agree
from apps.field_routine import Review

GOAL = (
    "委托已核实。只在当前凯瑟琳处查看探索派遣。有可领才全部领取，奖励弹窗仅选原组合再次派遣。"
    "禁止取消、改派、另选人、支付和领取等阶。按 expedition 中的已发步骤复核，禁止重发。"
    "确认重新派遣或确实无待领，退出至大世界才分别报 EXPEDITION_DONE 或 EXPEDITION_EMPTY。"
    "不能确认就安全返回大世界报 EXPEDITION_UNCERTAIN，不为派遣另行寻路。"
)
OUTCOMES = "EXPEDITION_DONE EXPEDITION_EMPTY EXPEDITION_UNCERTAIN"
ACTIONS = {
    "RECEPTIONIST": ("field_interact", "talk"),
    "GREETING": ("click_element", "greeted"),
    "EXPEDITION_OPTION": ("click_element", "map"),
    "EXPEDITION_CLAIM": ("click_element", "claim_sent"),
    "EXPEDITION_AGAIN": ("click_element", "again_sent"),
    "EXPEDITION_CLOSE": ("escape", "return"),
}


class Expedition:
    """No inference from a click alone. Repeated observations do not reopen a sent step."""

    def __init__(self, report):
        if not report.get("daily") or report.get("pending") or report.get("closeout_only"):
            raise Review("expedition_out_of_scope")
        self.log = report.setdefault("expedition", {"phase": "near", "sent": []})
        self.repeat = 0
        self.observations = 0
        self.last = None

    def decide(self, pair, world):
        phase = self.log["phase"]
        # Once an external controller has acted the LA cannot infer what was sent.
        if phase == "external":
            return None
        cue = agree(*(read(f.pixels, phase, world) for f in pair))
        kind = cue.kind if cue else "UNKNOWN"
        self.repeat = self.repeat + 1 if kind == self.last else 1
        self.last = kind
        if kind == "WORLD":
            if phase == "return":
                return Cue(self.log["outcome"])
            if self.repeat >= 4:
                return Cue("EXPEDITION_UNCERTAIN")
        if (
            phase == "near"
            and kind == "RECEPTIONIST"
            or phase in ("near", "talk")
            and kind == "GREETING"
            or phase in ("near", "talk", "greeted")
            and kind == "EXPEDITION_OPTION"
            or phase == "map"
            and kind == "EXPEDITION_CLAIM"
            or phase == "claim_sent"
            and kind == "EXPEDITION_AGAIN"
        ):
            return cue
        if phase in ("map", "again_sent") and kind == "EXPEDITION_RUNNING" and self.repeat >= 2:
            return Cue(
                "EXPEDITION_CLOSE",
                value="EXPEDITION_EMPTY" if phase == "map" else "EXPEDITION_DONE",
            )
        if phase == "map" and kind == "EXPEDITION_MAP" and self.repeat >= 4:
            # A stable map without a legible control is safe to leave. A
            # missing control alone cannot prove all expeditions are running.
            return Cue("EXPEDITION_CLOSE", value="EXPEDITION_UNCERTAIN")
        self.observations += 1
        return Cue("WAIT", value=kind) if self.repeat < 4 and self.observations <= 5 else None

    def before_send(self, cue, frame, segment):
        phase = ACTIONS[cue.kind][1]
        if any(item["basis"] == cue.kind for item in self.log["sent"]):
            raise Review("duplicate_expedition_input")
        self.log["sent"].append(dict(basis=cue.kind, frame=frame.frame_id, segment=segment))
        self.log["phase"] = phase
        if phase == "return":
            self.log["outcome"] = cue.value
        self.last = None
        self.repeat = self.observations = 0
