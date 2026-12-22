"""Offline training and cache checks. No real game or external calls."""

from contextlib import nullcontext
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from apps.genshin.growth import TrainingStore, select
from apps.growth import atomic
from apps.launcher.monitor import summary
from scripts.daily_sweep import training_only
from visual_processing.games.genshin_training import rotating_domain


def sample():
    return {
        "name": "示例甲",
        "level": "Lv.80",
        "count": 2,
        "selected_position": 1,
        "source": "training_plan",
        "badge": "培养中",
        "observed": "2026-12-22T01:02:03+00:00",
        "talent": {
            "gate": None,
            "rows": [
                {
                    "skill": "技能",
                    "amount": [2, 12],
                    "stage": "甲本",
                    "status": "限时开放",
                    "open": None,
                }
            ],
        },
        "artifact": {"sets": [{"stage": "乙本", "set": "乙套"}, {"stage": "丙本", "set": "丙套"}]},
        "ascension": {"missing": True},
    }


def weapon():
    return {
        "verified": True,
        "name": "示例武器",
        "level": "Lv.20",
        "goal": 90,
        "rows": [{"stage": "丁本", "status": "限时开放", "open": None, "amount": [0, 5]}],
    }


class TrainingTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.store = TrainingStore(self.root / "genshin")
        self.agent = Mock(
            return_value={
                "name": "示例甲",
                "talent": "甲本",
                "artifact": "丙本",
                "reason": "备选",
            }
        )
        self.facts = sample()

    def test_rotating_domains_follow_priority_and_positive_access(self):
        self.facts["weapon"] = weapon()
        for w in (None, False, True):
            for t in (None, False, True):
                with self.subTest(weapon=w, talent=t):
                    result = select(self.facts, self.agent.return_value, {"丁本": w, "甲本": t})
                    self.assertEqual(result["stage"], "丁本" if w else "甲本" if t else "丙本")
                    self.assertFalse(result["spend_authorized"])
        row = self.facts["weapon"]["rows"][0]
        self.facts["talent"]["rows"][0]["open"] = True
        for qty in (None, [5, 5], [0, 0], [True, 5]):
            row.update(open=True, amount=qty)
            self.assertEqual(select(self.facts)["kind"], "talent")
        self.facts["talent"]["rows"][0]["open"] = False
        self.facts["artifact"]["sets"] = []
        self.assertIsNone(select(self.facts)["stage"])

    def test_weapon_tab_reuse_and_explicit_route(self):
        from scripts.probe_genshin_training import detail_route

        action, steps = detail_route("WEAPON")
        self.assertEqual(action, (1410, 263))
        self.assertEqual([key for key, _ in steps], ["ARTIFACT", "TALENT", "LEVEL"])
        for tab in ("ARTIFACT", "LEVEL", "TALENT"):
            self.assertEqual(detail_route(tab), ((1109, 263), [("WEAPON", action), *steps]))
        with self.assertRaises(ValueError):
            detail_route("UNKNOWN")

    def test_domain_type_status_and_duplicate_rows(self):
        for wrong in ("60级以上怪物掉落", "精通秘境：丁本（今日开放）", "炼武秘境："):
            self.assertIsNone(rotating_domain(wrong, "WEAPON"))
        self.assertIsNone(rotating_domain("炼武秘境：丁本", "WEAPON")["open"])
        self.assertIsNone(rotating_domain("炼武秘境：丁本（限时开放）", "WEAPON")["open"])
        opened = rotating_domain("炼武秘境:丁本(今日开放)", "WEAPON")
        closed = rotating_domain("炼武秘境:丁本(未开放)", "WEAPON")
        self.assertIs(opened["open"], True)
        self.assertIs(closed["open"], False)
        self.facts["weapon"] = weapon()
        rows = self.facts["weapon"]["rows"]
        rows[0].update(opened)
        rows.append(dict(opened, amount=[7, 15]))
        self.assertEqual(select(self.facts)["open_weapon"], ["丁本"])
        rows[1].update(closed)
        self.assertEqual(select(self.facts)["kind"], "artifact")

    def test_weapon_cache_upgrade_and_monitor(self):
        self.store.save(self.facts, advisor=self.agent)
        state = self.store.view()
        state["snapshot"]["policy"] = "first-talent-artifact/v1"
        atomic(self.store.path, state)
        self.assertIn("旧策略", summary(self.root, "genshin", "default"))
        self.facts["weapon"] = weapon()
        self.agent.return_value["weapon"] = "丁本"
        self.store.save(self.facts, advisor=self.agent)
        html = summary(self.root, "genshin", "default")
        for text in ("示例武器", "0/5", "丁本", "甲本", "乙套"):
            self.assertIn(text, html)
        self.facts["observed"] = "2026-12-23T01:02:03+00:00"
        self.facts["weapon"]["rows"][0].update(open=True, amount=[1, 5])
        item = self.store.save(self.facts, advisor=self.agent)
        self.assertEqual(item["origin"], "history")
        self.assertEqual(item["suggestion"]["kind"], "weapon")
        self.assertEqual(self.agent.call_count, 2)
        self.facts["weapon"]["name"] = "新武器"
        self.store.save(self.facts, advisor=self.agent)
        self.assertEqual(self.agent.call_count, 3)
        self.facts["weapon"]["rows"][0]["amount"] = [5, 5]
        item = self.store.save(self.facts, advisor=self.agent)
        self.assertEqual(self.agent.call_count, 4)
        self.assertIsNone(item["advice"])
        self.assertEqual(item["suggestion"]["kind"], "artifact")

    def test_only_genshin_receives_weapon_priority_and_candidates(self):
        import json

        from apps.genshin.growth import candidates
        from apps.terra_context import GAMES, context
        from scripts.probe_genshin_training import handoff

        policy = "武器 > 天赋 > 圣遗物"
        for game in ("genshin", *GAMES, "genshin"):
            self.assertEqual(policy in context(game, "plan", {})["guidance"], game == "genshin")
        self.facts["weapon"] = weapon()

        def respond(_cfg, _req, data):
            content = json.loads(data)["message"]["content"][0]["text"]
            self.assertIn(policy, content)
            self.assertIn("丁本", content)
            return {"choice": "w1t1a2", "scene": "TRAINING_PLAN", "reason": "建议"}, {
                "cli_wall_ms": 1
            }

        with patch("apps.claude_cli.invoke", respond):
            out = handoff(None, self.root, self.facts, candidates(self.facts))
        self.assertEqual((out["weapon"], out["talent"], out["artifact"]), ("丁本", "甲本", "丙本"))

    def test_cache_recomputes_daily_access_without_new_call(self):
        result = self.store.save(self.facts, advisor=self.agent)
        self.assertEqual(result["suggestion"]["stage"], "丙本")
        self.facts["observed"] = "2026-12-23T02:00:00+00:00"
        self.facts["talent"]["rows"][0].update(open=True, status="今日开放", amount=[3, 12])
        result = self.store.save(self.facts, advisor=self.agent)
        self.assertEqual(result["origin"], "history")
        self.assertEqual(result["suggestion"]["stage"], "甲本")
        self.assertFalse(result["suggestion"]["spend_authorized"])
        self.assertEqual(len(self.store.view()["training_history"]), 2)
        self.agent.assert_called_once()
        self.assertEqual(select(self.facts, result["advice"], {"甲本": False})["stage"], "丙本")

    def test_changed_target_cannot_inherit_advice_or_another_profile(self):
        self.store.save(self.facts, advisor=self.agent)
        self.facts["name"] = "示例乙"
        new = self.store.save(self.facts, advisor=self.agent)
        self.assertEqual(self.agent.call_count, 2)
        self.assertIsNone(new["advice"])
        self.assertEqual(new["suggestion"]["stage"], "乙本")
        self.assertFalse(TrainingStore(self.root / "genshin", "other").view()["snapshot"])
        self.assertFalse(TrainingStore(self.root / "genshin", version="other").view()["snapshot"])

    def test_advice_does_not_override_shortage_or_domain_allowlist(self):
        self.facts["talent"]["rows"][0].update(open=True, amount=[12, 12])
        self.agent.return_value["artifact"] = "未经核验"
        result = self.store.save(self.facts, advisor=self.agent)
        self.assertEqual(result["suggestion"]["stage"], "乙本")
        self.assertIsNone(result["advice"])
        self.assertEqual(self.store.view()["refresh"]["advice_error"], "ValueError")

    def test_first_row_only_and_failed_refresh_keeps_previous(self):
        state = self.store.view()
        state["days"] = [{"day": "2026-12-20"}]
        atomic(self.store.path, state)
        last = self.store.save(self.facts)
        for modified in [
            {"selected_position": 2},
            {"badge": "出战"},
            {"source": "party"},
        ]:
            with self.assertRaises(ValueError):
                self.store.save({**self.facts, **modified})
        self.store.failed("LIST")
        self.assertEqual(self.store.view()["snapshot"], last)
        self.assertEqual(self.store.view()["days"], state["days"])
        html = summary(self.root, "genshin", "default")
        for item in ("待重新核实", "示例甲", "甲本", "乙套", "2/12"):
            self.assertIn(item, html)
        self.assertNotIn("示例甲", summary(self.root, "genshin", "other"))

    def test_moved_day_or_character_level_requires_revalidation(self):
        self.store.save(self.facts, advisor=self.agent)
        updated = deepcopy(self.facts)
        updated["level"] = "Lv.90"
        self.store.save(updated, advisor=self.agent)
        self.assertEqual(self.agent.call_count, 2)
        with self.assertRaises(ValueError):
            self.store.save({**updated, "observed": "2026-12-21T01:00:00+00:00"})

    @patch("scripts.run_field.installed")
    def test_only_reviewed_read_only_version(self, installed):
        profile = SimpleNamespace(game="genshin")
        for version in ("7.2.0", "7.3.0", "future"):
            installed.return_value = version
            self.assertEqual(training_only(profile), version == "7.3.0")

    @patch("scripts.daily_sweep.training_only", return_value=True)
    @patch("scripts.daily_sweep.Journal")
    @patch("scripts.probe_genshin_training.run")
    def test_sweep_treats_refresh_as_incomplete(self, refresh, journal, _version):
        from scripts.daily_sweep import Live

        journal.return_value.prepare.return_value = (0, ())
        refresh.return_value = {"name": "示例甲", "suggestion": {"stage": "乙本"}}
        worker = Live(Event())
        with patch("scripts.field_daily.live") as routine:
            state, message = worker.field(SimpleNamespace(game="genshin"), Mock())
        routine.assert_not_called()
        self.assertEqual(state, "review")
        self.assertIn("未执行每日", message)
        self.assertIs(refresh.call_args.kwargs["worker"], worker)

    @patch("ext_intf.windows.launch_lock", return_value=nullcontext())
    @patch("ext_intf.load_profile")
    @patch("ext_intf.WindowManager")
    @patch("scripts.field_daily.Journal")
    @patch("scripts.daily_sweep.training_only", return_value=True)
    @patch("scripts.probe_genshin_training.run")
    def test_existing_window_refresh_never_claims_or_spends(
        self, refresh, _version, journal, windows, _profile, _lock
    ):
        from scripts.field_daily import game_day, live

        journal.return_value.prepare.return_value = (120, ())
        refresh.return_value = {"name": "示例甲", "suggestion": {"stage": "乙本"}}
        args = SimpleNamespace(
            game="genshin", day=game_day(8), utc_offset=8, account="local", budget=120
        )
        with patch("apps.field_live.LivePort") as port:
            result = live(args)
        port.assert_not_called()
        self.assertIs(
            refresh.call_args.kwargs["existing"],
            windows.return_value.get_info.return_value,
        )
        self.assertEqual(result["stop"], "training_only_version")
        self.assertFalse(result["daily"])
        self.assertEqual(result["spent"], 0)

    def test_offline_preference_protocol_no_account_and_no_files(self):
        import json

        from apps.genshin.growth import candidates
        from scripts.probe_genshin_training import handoff

        def answer(_cfg, _req, data):
            content = json.loads(data)["message"]["content"]
            self.assertEqual(len(content), 1)
            self.assertNotIn("account", content[0]["text"])
            return {"choice": "t1a2", "scene": "TRAINING_PLAN", "reason": "建议"}, {
                "cli_wall_ms": 1
            }

        with patch("apps.claude_cli.invoke", answer):
            out = handoff(None, self.root, self.facts, candidates(self.facts))
        self.assertEqual(out["artifact"], "丙本")
