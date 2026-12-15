"""Offline release and launch tests. Neither a game nor a public endpoint is used."""

from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import Mock, patch

from ext_intf.launch import LaunchError, Manager, Profile
from tests.test_launch import MAIN, LEFT
import version_manager as vm
from version_manager import starrail


def response(version="4.7.0", pre=None):
    game = dict(id=starrail.GAME_ID, biz=starrail.BIZ)
    row = dict(game=game, main=dict(branch="main", tag=version), pre_download=pre)
    return dict(retcode=0, data=dict(game_branches=[row]))


class VersionTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.exe = self.root / "StarRail.exe"
        self.exe.touch()
        self.config = self.root / "config.ini"
        self.install()
        fetch = patch.object(starrail, "fetch", return_value=response())
        self.fetch = fetch.start()
        self.addCleanup(fetch.stop)
        self.profile = Profile("starrail", self.exe, "UnityWndClass", "secondary", "auto", 30)
        self.backend = Mock()
        self.backend.launch_lock.return_value = nullcontext()
        self.backend.displays.return_value = [MAIN, LEFT]
        self.backend.find_pid.return_value = None
        self.manager = Manager(self.profile, self.backend)
        self.manager._wait = Mock(return_value=dict(state="ON_TARGET", action="launched"))

    def install(self, tag="4.7.0", biz="hkrpg_cn"):
        self.config.write_text(
            f"[General]\ngame_version={tag}\nchannel=1\nsub_channel=1\ncps=mihoyo\nuapc={biz}\n",
            encoding="utf-8-sig",
        )

    def check(self):
        return vm.check("starrail", self.exe, root=self.root)

    def launch(self, **kwargs):
        # Redirect even an unexpected version write to a disposable directory.
        check = vm.check
        with patch.object(vm, "check", side_effect=lambda g, p: check(g, p, root=self.root)):
            return self.manager.launch(**kwargs)

    def test_current_and_pre_download_are_distinct(self):
        result = self.check()
        self.assertEqual(result["state"], "UP_TO_DATE")
        self.assertIs(result["pre_download_available"], False)
        self.fetch.return_value = response(pre=dict(tag="4.8.0"))
        report = self.launch()["version"]
        self.assertIs(report["update_required"], False)
        self.assertEqual(report["pre_download_version"], "4.8.0")
        self.backend.start.assert_called_once()
        self.assertEqual(len(vm.latest_check("starrail", self.root)["history"]), 1)

    def test_confirmed_new_release_prevents_start_even_with_bad_pre_download(self):
        self.install("4.9.0")
        self.fetch.return_value = response("4.10.0", pre={"tag": "broken"})
        with self.assertRaises(LaunchError) as raised:
            self.launch()
        self.assertEqual(raised.exception.code, "UPDATE_REQUIRED")
        self.backend.start.assert_not_called()
        self.assertTrue(vm.latest_check("starrail", self.root)["update_required"])
        self.install("4.10.0")
        self.assertEqual(self.launch()["state"], "ON_TARGET")
        history = vm.latest_check("starrail", self.root)["history"]
        self.assertEqual([row["version"] for row in history], ["4.9.0", "4.10.0"])

    def test_missing_config_or_wrong_channel_does_not_contact_server(self):
        self.config.unlink()
        self.assertIsNone(self.check()["update_required"])
        self.install(biz="hkrpg_global")
        self.assertEqual(self.check()["state"], "VERSION_UNKNOWN")
        self.install("4.x.0")
        self.assertIsNone(self.check()["installed_version"])
        self.assertEqual(vm.check("zzz", self.exe, root=self.root)["state"], "UNSUPPORTED")
        self.fetch.assert_not_called()

    def test_stale_branch_and_invalid_responses_do_not_certify_current(self):
        wrong = response("9.0.0")
        wrong["data"]["game_branches"][0]["game"]["biz"] = "hkrpg_global"
        ambiguous = response("9.0.0")
        ambiguous["data"]["game_branches"] *= 2
        for data in [
            response("4.4.0"),
            response("v4.7"),
            wrong,
            ambiguous,
            dict(retcode=1),
            {},
            None,
            dict(retcode=0, data=None),
        ]:
            self.fetch.return_value = data
            result = self.check()
            self.assertEqual(result["state"], "VERSION_UNKNOWN")
            self.assertIsNone(result["update_required"])

    def test_timeout_surfaces_warning_without_changing_normal_launch(self):
        self.fetch.side_effect = TimeoutError()
        result = self.launch()
        self.assertEqual(result["version"]["state"], "VERSION_UNKNOWN")
        self.assertIsNone(result["version"]["latest_version"])
        self.backend.start.assert_called_once()

    def test_no_fetch_for_plan_status_or_running_game(self):
        self.launch(dry_run=True)
        self.manager.status()
        self.backend.find_pid.return_value = 8
        self.launch()
        self.fetch.assert_not_called()
        self.backend.start.assert_not_called()

    def test_process_appeared_during_check(self):
        self.backend.find_pid.side_effect = [None, 123]
        self.launch()
        self.assertEqual(self.manager._wait.call_args.args[3], "attached")
        self.backend.start.assert_not_called()

    def test_cancel_during_check(self):
        cancel = Event()
        self.fetch.side_effect = lambda: cancel.set() or response()
        self.assertEqual(self.launch(cancel=cancel)["state"], "WAIT_CANCELLED")
        self.backend.start.assert_not_called()

    def test_record_failure_cannot_bypass_an_update(self):
        self.fetch.return_value = response("4.8.0")
        with patch.object(vm, "_record", side_effect=OSError()):
            with self.assertRaises(LaunchError) as raised:
                self.launch()
        self.assertEqual(raised.exception.code, "UPDATE_REQUIRED")
        self.backend.start.assert_not_called()
