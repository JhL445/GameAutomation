"""One foreground experiment. Only explicit rehearsal may claim a domain reward."""

import argparse
import json
from configparser import ConfigParser
from datetime import datetime
from pathlib import Path

from apps.field import play
from apps.field_route import traverse
from apps.genshin import agent as genshin
from apps.wuthering import agent as wuthering
from ext_intf import WindowManager, load_profile
from ext_intf.windows import launch_lock

GAMES = {"genshin": genshin, "wuthering": wuthering}
TRACES = Path(__file__).resolve().parents[1] / "traces"


def installed(profile):
    if profile.game == "genshin":
        cfg = ConfigParser(interpolation=None)
        cfg.read(profile.executable.with_name("config.ini"), encoding="utf-8-sig")
        return cfg["General"]["game_version"]
    if profile.game == "wuthering":
        path = profile.executable.parents[3] / "launcherDownloadConfig.json"
        return json.loads(path.read_text(encoding="utf-8-sig"))["bundles"]["UHD"]["version"]
    raise ValueError("game")


TASKS = ("plan", "daily", "target", "domain", "combat", "rehearsal")


def run(game, task, *, claim_cost=None, level=None):
    if task not in TASKS or claim_cost != (40 if task == "rehearsal" else None):
        raise ValueError("任务与单场预算不匹配")
    from apps import field_match

    if task == "combat" and (game, level) not in field_match.STAGES:
        raise ValueError("从机关开始时，须显式声明已核对的 --level")
    agent = GAMES[game]
    p = load_profile(game)
    root = TRACES / game
    model = agent.MODEL(root / "field-calibration" if game == "wuthering" else None)
    if installed(p) != model.version:
        raise ValueError("本地版本与示范不一致，停止输入")
    folder = root / datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    folder.mkdir(exist_ok=False)
    print(folder)
    w = WindowManager(p).get_info()
    owner = w.pid, w.hwnd, w.process_started
    if task == "rehearsal":
        f = traverse(p, owner, model, agent.DAILY, folder / "before")
        before = model.daily(f.pixels)
        if agent.daily_plan(before) != "finish":
            return {"daily": before, "stop": "UNKNOWN_OR_UNFINISHED"}
        if game == "wuthering":
            traverse(p, owner, model, (("DAILY", (37, 164)), ("TARGET", None)), folder / "target")
        return agent.trial(p, owner, model, folder / "one")
    if task in ("target", "plan"):
        if task == "plan" and game == "genshin":
            from visual_processing.games.training import Training

            plan = Training()
            target = genshin.training(p, owner, plan, folder)
        else:
            f = traverse(p, owner, model, agent.TARGET, folder / "target")
            target = model.target(f.pixels)
        if task == "plan":
            from apps.field_policy import recommendation

            return {"target": target, "recommendation": recommendation(game, target)}
        return target
    if task == "daily":
        f = traverse(p, owner, model, agent.DAILY, folder / "check")
        status = model.daily(f.pixels)
        return dict(status, next_action=agent.daily_plan(status))
    if task == "domain":
        route = agent.ICE if game == "genshin" else agent.DOMAIN
        combo = traverse(p, owner, model, route, folder / "approach", combat=True)
    else:

        def roster(im, i):
            party = model.party(im, hud=True)
            if party and model.read(im)[0] == "START":
                return "START", None, party

        frame = traverse(p, owner, model, [("START", None)], folder / "roster", decide=roster)
        combo = field_match.choose(model, level, model.party(frame.pixels, hud=True))
    result = play(
        p,
        owner,
        model,
        combo,
        folder / "combat",
        start=True,
        timeout=72,
        correction=getattr(agent, "correction", None),
    )
    return {
        "game": game,
        "verified": result["verified"],
        "commands": len(result["actions"]),
        "claimed": False,
        "combo": combo.id,
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("game", choices=GAMES)
    cli.add_argument("task", choices=TASKS)
    cli.add_argument("--execute", action="store_true", help="允许对已打开的副屏游戏发送输入")
    cli.add_argument("--claim-cost", type=int, help="模拟日常专用，显式指定单场普通体力成本")
    cli.add_argument(
        "--level",
        choices=("SOLO", "ICE_IV", "DOMAIN"),
        help="仅 combat，从机关开始时确认冰蚀 I / 冰蚀 IV / 余烬终课 VI",
    )
    args = cli.parse_args()
    from apps.field_match import STAGES

    if (args.task == "combat" and (args.game, args.level) not in STAGES) or (
        args.task != "combat" and args.level
    ):
        cli.error("仅 combat 需指定对应的 --level")
    if args.claim_cost != (40 if args.task == "rehearsal" else None):
        cli.error("仅支持单场 --claim-cost 40，消耗普通波片或原粹树脂")
    if not args.execute:
        cli.error("仅实机使用，需 --execute。离线请运行 scripts.field_daily")
    with launch_lock(args.game):
        print(
            json.dumps(
                run(args.game, args.task, claim_cost=args.claim_cost, level=args.level),
                ensure_ascii=False,
            )
        )


if __name__ == "__main__":
    main()
