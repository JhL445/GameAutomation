"""Run the public state machines on synthetic VP facts. No pixels, credentials or input."""

from types import SimpleNamespace

from apps.node_control import Locator
from visual_processing.levels import Perception


def decisions():
    # CLEAR alone does not tell the controller to approach the chest. Repeat the
    # same label with and without an interaction prompt to see the mode switch.
    for game, samples in {
        "starrail": [("BATTLE", {}, [])],
        "wuthering": [
            ("FIGHT", {"active_slot": 1}, []),
            (
                "CLEAR",
                {"interaction_prompt": False},
                [{"type": "reward_chest_marker", "center_client": [814, 390]}],
            ),
            ("CLEAR", {"interaction_prompt": True}, []),
        ],
        "zzz": [("WORLD", {}, []), ("DONE", {"engagement": 400, "rewards_claimed": True}, [])],
    }.items():
        locator = Locator(game)
        for i, (scene, facts, objects) in enumerate(samples, start=1):
            t = i * 1_000_000_000
            frame = SimpleNamespace(
                window=SimpleNamespace(game=game),
                origin="REPLAY",
                input_ready=False,
                session_id="synthetic",
                frame_id=i,
                captured_ns=t,
                received_ns=t,
            )
            obs = Perception(frame, scene=scene, detail="L3", facts=facts, objects=objects)
            obs.confidence.finish(obs)
            point = locator.observe(obs, locator.config.policy.decide(obs))
            yield (
                game,
                scene,
                point.node,
                point.mode.value if point.mode else point.status,
                point.request.level,
                point.request.fps,
            )


if __name__ == "__main__":
    for game, scene, node, mode, level, fps in decisions():
        print(f"{game:10} {scene:8} -> {str(node):18} {mode:12} {level} {fps:2} FPS")
