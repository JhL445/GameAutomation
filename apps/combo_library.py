"""Exact, offline lookup of reviewed routines. No input or mutation on a miss."""

from dataclasses import asdict, dataclass, replace

from . import combo_data as moves


@dataclass(frozen=True)
class HeatRoutine:
    """Resource-driven rehearsal for a verified heat HUD, independent of stage."""

    id: str = "silverpalace.heat.v1"
    full: float = 0.90
    empty: float = 0.12
    e_limit: float = 6.6
    heavy_seconds: float = 1.75
    tap_interval: float = 0.17
    approved: bool = False


# Separate from executable CATALOG. Never interpret inferred holds as live input.
def resource_combo(game, kit):
    if (game, kit) == ("silverpalace", "heat_swords"):
        return HeatRoutine()
    return None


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
STEEL_TEAM = ("玛薇卡", "希诺宁", "安娜丝塔夏", "米提亚")
ASH_TEAM = ("心", "锁暝", "莉莉")
PATROL_TEAM = ("蕾米埃尔", "菲欧妮", "维琳娜")
HIA_TEAM = ("仪玄", "橘福福", "卢西娅")

# Ordered portrait references from the reviewed NTE demo, not character names.
NTE_TEAM = tuple(f"houdini-v1-slot-{i}" for i in range(1, 5))
NTE_COIN_168 = ("coin-v168-lead", *NTE_TEAM[1:])

# Local, separately fitted profiles. A match is scoped to the observed order
# and stage. A newly fitted profile never changes the approved live catalog.
HUMAN = {
    "steel": Battle("genshin", "7.3.0", "断钢", "IV", STEEL_TEAM, 1),
    "tacet": Battle("wuthering", "4.0.0", "沉心域无音区", "无音区", ASH_TEAM, 1),
    "keto": Battle("wuthering", "4.0.0", "迷惘之兽·刻托", "90", ASH_TEAM, 3),
    "gallery": Battle("nte", "1.6.9", "雕塑展馆", "VI", NTE_COIN_168, 2),
    "clock": Battle("nte", "1.6.9", "钟表把戏", "VI", NTE_COIN_168, 1),
    "judge": Battle("nte", "1.6.9", "审判官", "VII", NTE_COIN_168, 1),
}


# First entry is the team default. A stage may prefer another demonstrated
# rotation, but never authorizes a different party, route or reward.
NTE_ROTATIONS = {NTE_COIN_168: ("gallery", "clock", "judge")}


def demonstrated(battle, *, directory=None):
    """Look up a locally trained profile after the caller verifies team and stage."""
    from apps.human_rotation import read_combo

    for key, observed in HUMAN.items():
        if observed == battle:
            return read_combo(key, observed, directory)
    return None


def valid_client_version(version):
    # A client update alone does not invalidate a verified character rotation.
    import re

    return isinstance(version, str) and bool(re.fullmatch(r"[0-9]+(?:\.[0-9]+){2,3}", version))


def formation_combo(game, version, slots):
    """Pick the training source from the ordered HUD roster, even after assisted entry.

    The returned battle is provenance only. Never use it to infer the current
    domain, its availability, difficulty, drops or payment.
    """
    source = {"wuthering": "tacet", "genshin": "steel"}.get(game)
    if source:
        ref = HUMAN[source]
        if slots == ref.slots and valid_client_version(version):
            return demonstrated(ref)


def party_rotation(battle, *, macro=True):
    """Bind combat only. The caller retains its own navigation and reward contract.

    The profile describes where we learned the moves. Its stage is never
    substituted for the stage that the executor is actually playing.
    """
    if (
        type(battle.opener) is not int
        or not isinstance(battle.slots, tuple)
        or not 1 <= battle.opener <= len(battle.slots)
        or battle.mode not in ("main", "standard")
        or not all(isinstance(v, str) and v.strip() for v in (battle.stage, battle.difficulty))
    ):
        return None
    base = formation_combo(battle.game, battle.version, battle.slots)
    if not base:
        return None
    try:
        return bind_combat(base, battle, style="macro" if macro else "raw", as_party=True).combo
    except (KeyError, ValueError):
        return None


def bind_combat(source, battle, *, style="raw", as_party=False):
    """Share one compiler between the library, practice, and daily executors."""
    start = battle.opener if as_party else None
    if battle.game == "genshin":
        from .genshin.characters import steel_party

        if style not in ("raw", "macro"):
            raise ValueError("unsupported Genshin style")
        party = steel_party(source, battle, macro=style == "macro", start_slot=start)
    elif battle.game == "wuthering":
        from .wuthering.characters import resonator_party

        party = resonator_party(source, battle, style=style, start_slot=start)
    else:
        raise ValueError("unsupported team")
    if as_party:
        party.combo = replace(
            party.combo,
            id=f"{battle.game}.party.l1",
            evidence=f"combat only, source={source.id}, macro={style == 'macro'}",
        )
    return party


CATALOG = (
    Combo(
        "nte.gallery.vi.168",
        Battle("nte", "1.6.8", "雕塑展馆", "VI", NTE_COIN_168, 1),
        moves.HOUDINI * 4,
        "live-verified",
    ),
    Combo(
        "nte.houdini.vi.168",
        Battle("nte", "1.6.8", "硬币记", "VI", NTE_COIN_168, 1),
        moves.HOUDINI,
        "live-verified",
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
        "genshin.steel.iv.human",
        Battle("genshin", "7.3.0", "断钢", "IV", STEEL_TEAM, 1),
        moves.STEEL_IV,
        "genshin/human 7.3, two paid and three practice rotations, offline only",
        approved=False,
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
        "replay-calibrated",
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
        "live-verified",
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
        if battle in self._active:
            return self._active[battle]
        if battle.game == "nte" and battle.mode == "standard":
            from version_manager.nte import gallery_compatible

            if gallery_compatible(battle.version):
                matches = [
                    entry
                    for key, entry in self._active.items()
                    if replace(key, version=battle.version) == battle
                ]
                if len(matches) == 1:
                    reference = matches[0]
                    return replace(
                        reference,
                        battle=battle,
                        evidence=f"{reference.battle.version} reference: {reference.evidence}",
                    )
        raise Unavailable("NEEDS_CALIBRATION", battle)


DEFAULT = ComboLibrary(CATALOG)
select = DEFAULT.select


def hia(version, team, rotation):
    return select(
        Battle(
            "zzz", version, "调查专项", "50/五卡四波", team, 1, "standard" if rotation else "solo"
        )
    )
