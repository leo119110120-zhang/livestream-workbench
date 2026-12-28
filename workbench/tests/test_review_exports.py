"""只用临时目录和合成报表，检验导入范围、字段过滤与场次隔离。"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from workbench.fields import Stop
from workbench.review_exports import ReviewExports


class ReviewExportIsolationTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.exports = ReviewExports(self.root)
        self.card = {"date": "2015-01-09", "actual_key": "demo"}
        self.session = {
            "account": "模拟账号甲", "platform": "视频号",
            "start": "09:00:00", "duration": "01:00:00", "metrics": {"场观": 100},
        }
        self.report = {
            **self.session, "date": self.card["date"],
            "metrics": {"场观": 100, "最高在线人数": 10, "备注": "测试文本甲", "毛线索": 7},
            "comments": ["测试文本乙"],
            "channels": {"推荐": "50%", "测试文本丙": "50%"},
        }

    def write_report(self, path, **changes):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({**self.report, **changes}), encoding="utf-8")

    def test_only_designated_import_directories_are_used(self):
        self.write_report(self.root / "unrelated.json")
        self.assertEqual(self.exports.scan(self.card, self.session)["items"], [])
        folder = self.root / "review-data" / "混合导入"
        with patch("workbench.review_exports.reveal_in_explorer") as reveal:
            self.exports.reveal({"desktop": True})
            reveal.assert_called_once_with(folder, select_file=False)
        self.assertTrue(folder.is_dir())
        self.write_report(folder / "模拟账号甲_20150109_0900.json")
        matched, = self.exports.scan(self.card, self.session)["items"]
        self.assertTrue(matched["desktop"])

    def test_only_approved_metrics_enter_the_summary(self):
        self.write_report(self.exports.directory / "fixture.json")
        result = self.exports.scan(self.card, self.session)
        item, = result["items"]
        self.assertEqual(item["metrics"], {"场观": 100, "最高在线人数": 10, "渠道占比_推荐": "50%"})
        self.assertNotIn("测试文本", str(result))
        self.assertNotIn("fixture.json", str(result))

    def test_selected_report_is_bound_to_session_and_file_contents(self):
        path = self.exports.directory / "fixture.json"
        self.write_report(path)
        item, = self.exports.scan(self.card, self.session)["items"]
        brief = {"session": self.session}
        with self.assertRaises(Stop):
            self.exports.apply([item["id"]], {**self.card, "actual_key": "another"}, brief)
        self.write_report(path, metrics={"场观": 100, "最高在线人数": 20})
        with self.assertRaises(Stop):
            self.exports.apply([item["id"]], self.card, brief)
        self.assertEqual(self.session["metrics"], {"场观": 100})
