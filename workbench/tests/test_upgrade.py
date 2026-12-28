"""旧包占用默认端口时，新的桌面入口仍能打开新版登记，不结束旧进程。"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from workbench.__main__ import serve
from workbench.install import ARCHIVE, MARKER, install
from workbench.local import Store, home_dir
from workbench.server import Handler


class UpgradeTests(unittest.TestCase):
    def test_active_new_service_reused_from_either_launcher(self):
        for first in (None, "Livestream/0"):
            with self.subTest(first=first), patch("workbench.__main__._edition",
                    side_effect=lambda url: first if url.endswith(":12340") else Handler.server_version), patch("workbench.__main__.LocalServer") as srv, \
                    patch("workbench.__main__.webbrowser.open") as show, patch("builtins.print"):
                serve(None, "/today", True, ports=(12340,12341))
                srv.assert_not_called()
                show.assert_called_once_with("http://127.0.0.1:12341/today")

    def test_old_service_keeps_running(self):
        with tempfile.TemporaryDirectory() as d, patch("workbench.__main__._edition",
                side_effect=lambda url: "Livestream/0" if url.endswith(":12340") else None), patch("workbench.__main__.LocalServer") as srv, \
                patch("workbench.__main__.webbrowser.open") as show, patch("builtins.print"), \
                patch("workbench.__main__.Register"):
            serve(Store(d), "/today", False, ports=(12340,12341))
            self.assertEqual(srv.call_args.args[-1],12341)
            show.assert_not_called()
            srv.return_value.serve_forever.assert_called_once()

    def test_fresh_home_starts_without_credentials_or_receipts(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict("os.environ", {"LIVESTREAM_HOME": temp}):
            self.assertEqual(home_dir().resolve(), Path(temp).resolve())
            store = Store(home_dir())
            self.assertFalse(store.vault.exists())
            self.assertEqual(store.original(), "")
            self.assertIsNone(store.bound())
            self.assertEqual(store.all(), [])

    def test_package_keeps_original_and_no_local_files(self):
        with tempfile.TemporaryDirectory() as d, patch("workbench.install.home_dir",return_value=Path(d)), \
                patch("builtins.print"):
            root=Path(d)
            original=root / ARCHIVE
            original.write_bytes(b"earlier")
            install(separate=True)
            current,=(root/"releases").glob("*/"+ARCHIVE)
            launcher, = root.glob("*.cmd")
            launcher = launcher.read_bytes()
            self.assertTrue(launcher.startswith(MARKER))
            self.assertIn(str(current).encode(),launcher)
            self.assertEqual(original.read_bytes(),b"earlier")
            with ZipFile(current) as z:
                self.assertIsNone(z.testzip())
                self.assertIn("workbench/lead_names.py",z.namelist())
                self.assertIn("workbench/graphics_gemini.py",z.namelist())
                self.assertNotIn("workbench/tests/test_upgrade.py", z.namelist())
                self.assertFalse(any(p.endswith((".json", ".dpapi", ".xlsx", ".pyc", ".png", ".webp", ".csv"))
                                     for p in z.namelist()))
