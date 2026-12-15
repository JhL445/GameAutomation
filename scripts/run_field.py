"""One foreground experiment. Only explicit rehearsal may claim a domain reward."""

import argparse
import json
from datetime import datetime
from pathlib import Path

from apps.field import play
from apps.field_route import traverse
from apps.field_game import GAMES
from ext_intf import WindowManager, load_profile
from ext_intf.windows import launch_lock

TRACES = Path(__file__).resolve().parents[1] / "traces"


TASKS = ("plan", "daily", "target", "domain", "combat", "rehearsal")


def run(game, task, *, claim_cost=None, level=None):
    if task not in TASKS or claim_cost != (40 if task == "rehearsal" else None):
        raise ValueError("任务与单场预算不匹配")
    from apps import field_match

    if task == "combat" and (game, level) not in field_match.STAGES:
        raise ValueError("从机关开始时，须显式声明已核对的 --level")
    adapter = GAMES[game]
    agent = adapter.agent
    p = load_profile(game)
    root = TRACES / game
    model = agent.MODEL()
    if model.game != game or adapter.version(p.executable) != model.version:
        raise ValueError("本地版本与示范不一致，停止输入")
    folder = root / datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    folder.mkdir(parents=True, exist_ok=False)
    print(folder)
    w = WindowManager(p).get_info()
    owner = w.pid, w.hwnd, w.process_started
    if task == "rehearsal":
        return adapter.rehearse(p, owner, model, folder)
    if task in ("target", "plan"):
        target = adapter.target(p, owner, model, folder, detailed=task == "plan")
        if task == "plan":
            from apps.field_policy import recommendation

            return {"target": target, "recommendation": recommendation(game, target)}
        return target
    if task == "daily":
        f = traverse(p, owner, model, agent.DAILY, folder / "check")
        status = model.daily(f.pixels)
        return dict(status, next_action=agent.daily_plan(status))
    if task == "domain":
        route = adapter.domain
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
        cli.error("仅实机使用，需 --execute。离线请运行 scripts.simulate_field")
    with launch_lock(args.game):
        print(
            json.dumps(
                run(args.game, args.task, claim_cost=args.claim_cost, level=args.level),
                ensure_ascii=False,
            )
        )


if __name__ == "__main__":
    main()
