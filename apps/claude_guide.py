"""Load the durable part of a game's instructions, without any account or run data."""

import re
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from apps.growth import atomic, read
from apps.terra_context import load_profile


ROOT = Path(__file__).resolve().parents[1]
HANDBOOK = "docs/Ext-Agent-Handbook.md"
HEADING = "## Ext Agent 常驻规则"


def _section(path, game=None):
    text = path.read_text(encoding="utf-8-sig")
    if game:
        front, sep, _ = text.removeprefix("---\n").partition("\n---\n")
        if (
            not sep
            or not text.startswith("---\n")
            or re.findall(r"^name: *(\S+)$", front, re.M) != [game]
        ):
            raise ValueError(f"wrong game in {path}")
    # Never load developer commands, sample accounts or retrospective notes.
    blocks = text.split("\n" + HEADING + "\n")
    if len(blocks) != 2:
        raise ValueError(f"{path} requires exactly one {HEADING}")
    rules, boundary, _ = blocks[1].partition("\n## ")
    if not boundary or not rules.strip() or any(x in rules for x in ("~~~", "```", "<")):
        raise ValueError(f"missing or invalid bounded instructions in {path}")
    return rules.strip()


@dataclass(frozen=True)
class Guide:
    game: str
    text: str

    @property
    def revision(self):
        return sha256(self.text.encode("utf-8")).hexdigest()[:16]

    def source(self, root, identity):
        """Use only the last successful refresh in this SessionStart generation."""
        last = read(root / "guide.json")
        if last.get("started") != identity.get("started") or not last.get("started"):
            last = identity
        if last.get("guide") == self.revision and last.get("game") == self.game:
            return last.get("source")
        return None

    def refresh(self, event):
        if event["game"] != self.game:
            raise ValueError("guide and event game differ")
        # Do not mutate the original. A recapture uses a new receipt and may
        # already have the updated guide by then.
        data = dict(event["data"], game_guide=self.text)
        data["rules"] = "用 game_guide 更新本游戏常驻规则。仅按本次许可回复。" + data["rules"]
        return dict(event, data=data)

    def acknowledge(self, root, identity):
        # A delayed reply during compaction cannot replace the new hook's stamp.
        stamp = dict(
            game=self.game, guide=self.revision, started=identity["started"], source="request"
        )
        try:
            atomic(root / "guide.json", stamp)
        except OSError:
            # Keep the verified action receipt. The next request can resend the guide.
            pass


def load_guide(game):
    profile = load_profile(game)  # validates the game before constructing paths
    path = f"skills/{game}/SKILL.md"
    terms = "、".join(f"{k}={v}" for k, v in profile["terms"].items())
    text = "\n".join(
        (
            f"GameAutomation · {profile['name']} ({game})。仅适用本游戏，当前请求的限制优先。",
            _section(ROOT / HANDBOOK),
            terms,
            profile["objective"],
            profile["plan"],
            _section(ROOT / path, game),
            f"按本次节点 guidance 恢复。允许查阅时详见 {path}、apps/{game}/ext_context.json、{HANDBOOK}。",
        )
    )
    if len(text) > 1500:
        raise ValueError(f"{game} 常驻规则过长，节点细节应写入 recovery")
    return Guide(game, text)
