"""Read local menu calibration and version metadata. Never launch, capture or act."""

import json
from configparser import Error as ConfigError

from dataset_paths import DATASET


def menus(game, version, root=DATASET):
    from visual_processing.games.field_steps import Steps

    steps = Steps(root / game, game, version)
    return {action for action, _ in steps.routes}


def genshin_status(installed, root=DATASET):
    from apps.genshin.strategy import VERSION

    required = {"claim_commissions", "claim_bonus"}
    optional = {
        "open_signin",
        "claim_signin",
        "open_pass",
        "claim_battle_pass",
        "claim_pass_rewards",
    }
    matching = installed == VERSION
    reason = None
    routes = set()
    if matching:
        try:
            routes = menus("genshin", VERSION, root)
        except (KeyError, ValueError, OSError, TypeError) as exc:
            reason = type(exc).__name__
    else:
        reason = "VERSION_CHANGED"
    return {
        "game": "genshin",
        "installed": installed,
        "calibrated": VERSION,
        "scope": "legacy_local_routes",
        "supervised_route": "field_daily --execute --claude",
        "blocker": reason,
        "missing_claims": sorted(required - routes),
        "missing_optional": sorted(optional - routes),
        "claim_routes_present": matching and not reason and required <= routes,
    }


def check_genshin(installed, root=DATASET):
    """Fail closed on drift. An absent label does not prevent an already-done check."""
    from ext_intf import LaunchError

    status = genshin_status(installed, root)
    if status["blocker"] == "VERSION_CHANGED":
        raise LaunchError(
            "VERSION_CHANGED",
            f"原神已安装 {installed}，现有标定 {status['calibrated']}。请重新校准版本、委托及额外奖励。",
        )
    if status["blocker"]:
        raise LaunchError("INVALID_CALIBRATION", "原神菜单标定损坏或版本不符，需重新核对样本")
    return status


def main():
    from ext_intf import LaunchError, load_profile
    from scripts.run_field import installed

    # Presence of a field route is not proof of live readiness. In particular
    # dedicated detectors may cover some pages without a static calibration.
    try:
        status = genshin_status(installed(load_profile("genshin")))
    except (OSError, ValueError, KeyError, TypeError, ConfigError, LaunchError) as exc:
        status = {
            "game": "genshin",
            "blocker": getattr(exc, "code", type(exc).__name__),
        }
    print(json.dumps(status, ensure_ascii=False))
    for game in ("starrail", "zzz", "wuthering"):
        path = DATASET / game / "daily-v1.json"
        try:
            version = (
                json.loads(path.read_text(encoding="utf8"))["version"] if path.is_file() else None
            )
            data = {
                "menu_version": version,
                "menu_routes": sorted(menus(game, version)),
            }
        except (KeyError, ValueError, OSError, TypeError) as exc:
            data = {"menu_error": type(exc).__name__}
        print(json.dumps(dict(game=game, **data), ensure_ascii=False))
    # NTE has independently reviewed screens, not a daily-v1 route file.
    from apps.nte.agent import VERSION
    from scripts.nte_daily import check_version

    try:
        check_version(load_profile("nte"))
        error = None
    except (OSError, LaunchError) as exc:
        error = getattr(exc, "code", type(exc).__name__)
    print(
        json.dumps(
            {
                "game": "nte",
                "calibrated": VERSION,
                "blocker": error,
                "signin": "already_claimed_or_review",
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
