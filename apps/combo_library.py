"""Exact, offline lookup of reviewed routines. No input or mutation on a miss."""

from dataclasses import asdict, dataclass

from . import combo_data as moves


@dataclass(frozen=True)
class Battle:
    game: str
    version: str
    stage: str
    difficulty: str
    slots: tuple[str, ...]
    opener: int
    mode: str = "standard"


@dataclass(frozen=True)
class Combo:
    id: str
    battle: Battle
    steps: tuple
    evidence: str
    # Experimental variants are retained for negative replay, never for automatic selection.
    approved: bool = True
    # Optional bounded extension, gated by live combat state at every step.
    finisher: tuple = ()

    def metadata(self):
        return {"id": self.id, "battle": asdict(self.battle), "evidence": self.evidence}


ICE_TEAM = ("玛薇卡", "希诺宁", "奥黛塔", "米提亚")
ASH_TEAM = ("心", "锁暝", "莉莉")
PATROL_TEAM = ("蕾米埃尔", "菲欧妮", "维琳娜")
HIA_TEAM = ("仪玄", "橘福福", "卢西娅")

# Ordered portrait references from the reviewed NTE demo, not character names.
NTE_TEAM = tuple(f"houdini-v1-slot-{i}" for i in range(1, 5))
NTE_COIN_168 = ("coin-v168-lead", *NTE_TEAM[1:])

CATALOG = (
    Combo(
        "nte.houdini.vi.168",
        Battle("nte", "1.6.8", "硬币记", "VI", NTE_COIN_168, 1),
        moves.HOUDINI,
        "reviewed-three-clears",
    ),
    Combo(
        "nte.clock.vi.v1",
        Battle("nte", "1.5.14", "钟表把戏", "VI", NTE_TEAM, 1),
        moves.HOUDINI * 2,
        "live-verified",
    ),
    Combo(
        "nte.dove.vii.v1",
        Battle("nte", "1.5.14", "小心鸽子", "VII", NTE_TEAM, 1),
        moves.DOVE,
        "live-verified",
    ),
    Combo(
        "nte.houdini.vi.v1",
        Battle("nte", "1.5.14", "硬币记", "VI", NTE_TEAM, 1),
        moves.HOUDINI,
        "live-verified",
    ),
    Combo(
        "genshin.ice.i.v1",
        Battle("genshin", "7.2.0", "逆悬的冰河", "冰蚀 I", ICE_TEAM, 1),
        moves.ICE_I,
        "live-verified",
    ),
    Combo(
        "genshin.ice.iv.v1",
        Battle("genshin", "7.2.0", "逆悬的冰河", "冰蚀 IV", ICE_TEAM, 1),
        moves.ICE_IV,
        "live-verified",
    ),
    Combo(
        "wuthering.ash.vi.main.400",
        Battle("wuthering", "4.0.0", "余烬终课", "VI/90", ASH_TEAM, 1, "main"),
        moves.ASH_VI[10:] + moves.ASH_VI[:10],
        "3.8 baseline, requires live stage, party and opener checks",
    ),
    Combo(
        "wuthering.ash.vi.main",
        Battle("wuthering", "3.8.0", "余烬终课", "VI/90", ASH_TEAM, 1, "main"),
        moves.ASH_VI[10:] + moves.ASH_VI[:10],
        "replay-calibrated",
    ),
    Combo(
        "wuthering.ash.vi.v1",
        Battle("wuthering", "3.8.0", "余烬终课", "VI/90", ASH_TEAM, 3),
        moves.ASH_VI,
        "live-verified",
        finisher=moves.ASH_VI[-8:],
    ),
    Combo(
        "zzz.patrol.v1",
        Battle("zzz", "3.4.0", "扈从与私兵", "60/单波", PATROL_TEAM, 1),
        moves.PATROL,
        "live-verified",
    ),
    Combo(
        "zzz.hia.team.v1",
        Battle("zzz", "3.4.0", "调查专项", "50/五卡四波", HIA_TEAM, 1),
        moves.TEAM_STEPS,
        "live-verified",
    ),
    Combo(
        "zzz.hia.solo.v1",
        Battle("zzz", "3.4.0", "调查专项", "50/五卡四波", HIA_TEAM, 1, "solo"),
        moves.SOLO,
        "live-verified",
    ),
    Combo(
        "zzz.hia.hold.v1",
        Battle("zzz", "3.4.0", "调查专项", "50/五卡四波", HIA_TEAM, 1, "hold"),
        moves.HOLD,
        "experimental",
        False,
    ),
)


class Unavailable(ValueError):
    def __init__(self, code, battle):
        self.code = code
        self.battle = battle
        super().__init__(f"{code}: {battle}")


class ComboLibrary:
    """Exact lookup in a reviewed set. Different deployments may supply their own entries."""

    def __init__(self, entries):
        self._active = {}
        ids = set()
        for entry in entries:
            self._validate(entry.battle)
            if not entry.id or entry.id in ids or not entry.steps or not entry.evidence:
                raise ValueError("Invalid or duplicate routine")
            ids.add(entry.id)
            if entry.approved is not True:
                continue
            if entry.battle in self._active:
                raise ValueError("Ambiguous approved routines")
            self._active[entry.battle] = entry

    @staticmethod
    def _validate(battle):
        if (
            not isinstance(battle, Battle)
            or not isinstance(battle.slots, tuple)
            or not battle.slots
            or not all(
                isinstance(v, str) and v.strip()
                for v in (
                    battle.game,
                    battle.version,
                    battle.stage,
                    battle.difficulty,
                    battle.mode,
                    *battle.slots,
                )
            )
            or type(battle.opener) is not int
            or not 1 <= battle.opener <= len(battle.slots)
            or len(set(battle.slots)) != len(battle.slots)
        ):
            raise Unavailable("UNVERIFIED_TEAM_OR_STAGE", battle)

    def select(self, battle: Battle) -> Combo:
        """Distinguish incomplete evidence from a confirmed unsupported party."""
        self._validate(battle)
        try:
            return self._active[battle]
        except KeyError:
            raise Unavailable("NEEDS_CALIBRATION", battle) from None


DEFAULT = ComboLibrary(CATALOG)
select = DEFAULT.select


def hia(version, team, rotation):
    return select(
        Battle(
            "zzz", version, "调查专项", "50/五卡四波", team, 1, "standard" if rotation else "solo"
        )
    )
