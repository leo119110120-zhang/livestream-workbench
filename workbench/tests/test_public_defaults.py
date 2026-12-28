"""Privacy and startup checks for an unconfigured checkout."""

import errno
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from workbench.__main__ import serve
from workbench.fields import Stop, excluded_reason
from workbench.knowledge import seeds
from workbench.lead_rules import LIVE_CARDS
from workbench.local import Store, home_dir
from workbench.schedule import output_dir
from workbench.schedule_rules import host_labels


class PublicDefaultsTests(unittest.TestCase):
    def test_no_default_prices_or_channel_ids(self):
        self.assertTrue(seeds())
        self.assertFalse(any(item["offers"] for item in seeds()))
        self.assertFalse(LIVE_CARDS)

    def test_local_workbook_uses_selected_data_directory(self):
        with tempfile.TemporaryDirectory() as data, patch.dict("os.environ", {"LIVESTREAM_HOME": data}):
            self.assertEqual(output_dir(Store(home_dir())), Path(data).resolve() / "schedule")
        with patch.dict("os.environ", {"LIVESTREAM_HOME": "workbench"}):
            with self.assertRaises(Stop):
                home_dir()

    def test_labels_are_separate_safe_excel_values(self):
        self.assertEqual(host_labels("A，B,C,D"), ("A", "B", "C", "D"))
        for value in ("A,B,C", "A,a,C,D", "A,B,C,=TODAY()", "A,B,C,"):
            with self.assertRaises(ValueError):
                host_labels(value)

    def test_exclusion_is_explicit(self):
        self.assertFalse(excluded_reason({"host": "主播甲", "account": "示例号"}))
        self.assertTrue(excluded_reason({"note": "测试场【不计工时】"}))

    def test_busy_port_falls_back_without_interrupting_other_programs(self):
        server = MagicMock()
        server.__enter__.return_value = server
        server.url = "http://127.0.0.1:12341"
        with patch("workbench.__main__._edition", return_value=None), \
                patch("workbench.__main__.Register"), \
                patch("workbench.__main__.LocalServer",
                      side_effect=[OSError(errno.EADDRINUSE, "busy"), server]), \
                patch("workbench.__main__.webbrowser.open") as show, patch("builtins.print"):
            serve(None, "/today", True, ports=(12340, 12341))
            show.assert_called_once_with(server.url + "/today")
            server.serve_forever.assert_called_once()
