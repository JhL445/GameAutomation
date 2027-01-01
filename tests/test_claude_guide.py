"""Exercise SessionStart's actual JSON output without Claude, network or game access."""

import io
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from apps import claude_channel as channel
from apps import claude_guide as guides
from apps.growth import atomic, read
from apps.terra_context import GAMES, load_profile


class GuideTests(TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = base / uuid4().hex
        self.sid = str(uuid4())
        self.enterContext(patch.object(channel, "BASE", base))
        # In-memory stdin has no native launcher. Process ancestry is covered
        # separately in test_claude_owner, including hooks from inherited settings.
        self.enterContext(patch("apps.claude_owner.verified_owner", return_value=object()))

    def start(self, game, source, **changes):
        atomic(self.root / "host.json", {"game": game, "session": self.sid})
        event = dict(session_id=self.sid, hook_event_name="SessionStart", source=source)
        event.update(changes)
        stdin = SimpleNamespace(buffer=io.BytesIO(json.dumps(event).encode()))
        with (
            patch("sys.argv", ["channel", "hook", self.root.name]),
            patch("sys.stdin", stdin),
            patch("sys.stdout", new_callable=io.StringIO) as output,
        ):
            channel.main()
        return output.getvalue()

    def test_silverpalace_draft_isolated_on_start_and_resume(self):
        guide = guides.load_guide("silverpalace")
        for source in ("startup", "resume", "compact"):
            result = json.loads(self.start("silverpalace", source))
            self.assertEqual(result["hookSpecificOutput"]["additionalContext"], guide.text)
            self.assertIn("城中漫游", guide.text)
            self.assertNotIn("凯瑟琳", guide.text)

    def test_all_games_reload_on_start_resume_and_compaction(self):
        specific = {
            "starrail": "历战余响",
            "zzz": "吼吼先生",
            "nte": "一咖舍",
            "wuthering": "中枢信标",
            "genshin": "凯瑟琳",
        }
        self.assertEqual(set(specific), set(GAMES))
        for game in GAMES:
            for trigger in ("startup", "resume", "compact"):
                with self.subTest(game=game, trigger=trigger):
                    guide = guides.load_guide(game)
                    output = json.loads(self.start(game, trigger))
                    self.assertEqual(
                        output,
                        {
                            "hookSpecificOutput": {
                                "hookEventName": "SessionStart",
                                "additionalContext": guide.text,
                            }
                        },
                    )
                    identity = read(self.root / "identity.json")
                    self.assertEqual(guide.source(self.root, identity), trigger)
                    self.assertIn(load_profile(game)["plan"], guide.text)
                    self.assertIn("回放只分析", guide.text)
                    self.assertNotIn(self.sid, guide.text)
                    self.assertNotIn("python -B", guide.text)
                    for other, marker in specific.items():
                        self.assertEqual(marker in guide.text, other == game)
                        self.assertEqual(f"skills/{other}/" in guide.text, other == game)

    def test_shared_and_unrelated_hooks_cannot_inherit_game_rules(self):
        self.assertEqual(self.start(None, "resume"), "")
        self.assertEqual(self.start("zzz", "resume", session_id="wrong"), "")
        self.assertEqual(self.start("zzz", "startup", agent_id="side"), "")
        self.assertFalse((self.root / "identity.json").exists())
        with self.assertRaises(ValueError):
            self.start("../zzz", "startup")

    def test_compaction_invalidates_old_refresh_even_if_receipt_arrives_late(self):
        self.start("nte", "startup")
        before = read(self.root / "identity.json")
        self.start("nte", "compact")
        after = read(self.root / "identity.json")
        old = guides.Guide("nte", "earlier rules")
        old.acknowledge(self.root, before)
        self.assertIsNone(old.source(self.root, after))
        self.assertEqual(guides.load_guide("nte").source(self.root, after), "compact")

    def test_only_selected_sections_are_loaded_and_edits_change_revision(self):
        file = self.root / "skills/zzz/SKILL.md"
        file.parent.mkdir(parents=True)
        common = self.root / guides.HANDBOOK
        common.parent.mkdir()
        common.write_text(f"# Handbook\n{guides.HEADING}\nshared\n## End\n", encoding="utf8")
        main = f"---\nname: zzz\n---\n{guides.HEADING}\ncoffee\n"
        with patch.object(guides, "ROOT", self.root):
            file.write_text(main + "## Local notes\nprivate", encoding="utf8")
            old = guides.load_guide("zzz")
            self.assertNotIn("private", old.text)
            file.write_text(main + "## Local notes\nnew", encoding="utf8")
            self.assertEqual(old, guides.load_guide("zzz"))
            file.write_text(main + "another rule\n## End\n", encoding="utf8")
            self.assertNotEqual(old.revision, guides.load_guide("zzz").revision)
            for invalid in (
                main,
                main.replace("zzz", "nte") + "## End\n",
                main + guides.HEADING + "\n## End\n",
                main + "<tag>\n## End\n",
            ):
                file.write_text(invalid, encoding="utf8")
                with self.assertRaises(ValueError):
                    guides.load_guide("zzz")
