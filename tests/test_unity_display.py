"""Exercise the exit guard without opening any real registry key or game."""

from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock, patch

from ext_intf.launch import Profile


@unittest.skipUnless(sys.platform == "win32", "Windows Unity preferences")
class PreferenceTests(unittest.TestCase):
    def setUp(self):
        from ext_intf import unity_display

        self.ud = unity_display
        self.p = Profile(
            "genshin",
            Path("YuanShen.exe"),
            "UnityWndClass",
            "secondary",
            "auto",
            30,
            restore_primary_on_exit=True,
        )

    def test_restore_only_matching_existing_dword(self):
        with patch.object(self.ud, "winreg") as reg:
            handle = reg.OpenKey.return_value.__enter__.return_value
            for value in [(0, reg.REG_DWORD), (2, reg.REG_DWORD), (1, reg.REG_SZ)]:
                reg.QueryValueEx.return_value = value
                self.assertFalse(self.ud.restore(self.p, 1))
            reg.SetValueEx.assert_not_called()
            reg.QueryValueEx.return_value = (1, reg.REG_DWORD)
            self.assertTrue(self.ud.restore(self.p, 1))
            reg.SetValueEx.assert_called_once_with(handle, self.ud.PREF, 0, reg.REG_DWORD, 0)

    def test_identity_and_replacement_checks(self):
        with (
            patch("ext_intf.load_profile", return_value=self.p),
            patch("ext_intf.windows.find_pid") as find,
            patch.object(self.ud.win32api, "OpenProcess", return_value=MagicMock()),
            patch.object(self.ud.psutil, "Process") as proc,
            patch.object(self.ud.win32event, "WaitForSingleObject", return_value=0) as wait,
            patch.object(self.ud, "restore") as restore,
        ):
            proc.return_value.exe.return_value = str(self.p.executable)
            proc.return_value.create_time.return_value = 22.0
            self.ud.wait_for_exit("genshin", 42, 11.0, 1)
            wait.assert_not_called()
            find.return_value = 43
            self.ud.wait_for_exit("genshin", 42, 22.0, 1)
            restore.assert_not_called()
            find.return_value = None
            self.ud.wait_for_exit("genshin", 42, 22.0, 1)
            restore.assert_called_once_with(self.p, 1)
