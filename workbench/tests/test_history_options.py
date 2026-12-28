"""复盘和直播看板共用的飞书历史读取，使用本机临时目录和模拟原表。"""

import json
import tempfile
import unittest
from unittest.mock import patch

from workbench.columns import digest
from workbench.fields import Stop
from workbench.local import write_json
from workbench.review_history import History
from workbench.tests.test_live_formula import OTHER_NAME, SESSION
from workbench.tests.test_register import fixture
from workbench.tests.test_register_options import OptionAPI


class TestHistoryOptions(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.reg = fixture(temp.name, connect=False)
        self.api = self.reg.client = OptionAPI()
        plan = self.api.plan(self.api.targets()[0].key)
        plan.choose_platform_mode("note")
        self.reg.store.bind(plan, "formula")
        self.binding = self.reg.store.bound()
        self.history = History(self.reg.store, self.reg)
        self.api.rows["recA"] = {**OTHER_NAME, "直播账号": SESSION["account"], "场控": "甲"}

    def test_refresh_reads_new_sessions_after_option_additions_and_reordering(self):
        self.history.refresh({})
        self.api.account_options.reverse()
        self.api.account_options.append("新账号")
        self.api.control_options.reverse()
        self.api.control_options.append("新场控")
        self.api.rows["recB"] = {**OTHER_NAME, "直播账号": "新账号", "场控": "新场控",
                                 "开始时间": "14:00:00", "结束时间": "15:00:17",
                                 "实际直播时长": {"type": 2, "value": [3617 / 3600]}}
        self.assertEqual(self.history.refresh({})["count"], 2)
        latest = self.history.sessions()[0]
        self.assertEqual(latest["account"], "新账号")
        self.assertEqual(latest["duration"], "01:00:17")
        self.assertEqual(self.reg.store.bound(), self.binding)
        self.assertEqual(self.api.attempts, 0)

    def test_old_binding_reads_verified_control_backup_without_rebinding(self):
        store = self.reg.store
        plan = self.api.plan(self.binding["key"])
        plan.choose_platform_mode("note")
        original = {**plan.public(), "key": plan.target.key, "mode": "formula"}
        write_json(store.binding, original)
        backup = self.api._request("GET", self.api._base(plan.target) + "/fields")["items"]
        fields = {field["field_id"]: field for field in backup}
        self.api.control_options.append("新场控")
        with self.assertRaisesRegex(Stop, "暂停读取"):
            self.history.refresh({})
        self.assertFalse(self.history.path.exists())
        folder = store.root / "config" / "schema-snapshots"
        folder.mkdir()
        (folder / (digest([plan.target.key, fields]) + ".dpapi")).write_bytes(b"fixture")
        with patch("workbench.local.windows_protect", return_value=json.dumps(fields).encode()) as decrypt:
            self.assertEqual(self.history.refresh({})["count"], 1)
        decrypt.assert_called_once_with(b"fixture", decrypt=True)
        self.assertEqual(store.bound(), original)
        self.assertEqual(self.api.attempts, 0)

    def test_unsafe_changes_stop_before_query_and_keep_snapshot(self):
        self.history.refresh({})
        saved = self.history.path.read_bytes()
        for name, changed in (("account_options", ["另一个账号"]),
                              ("control_options", ["改名", "", "乙"]),
                              ("host_options", [*self.api.host_options, "新主播"]),
                              ("expression", self.api.expression.replace("3600", "60"))):
            with self.subTest(change=name), patch.object(self.api, name, changed):
                self.api.calls.clear()
                with self.assertRaises(Stop) as error:
                    self.history.refresh({})
                self.assertIn("暂停读取", str(error.exception))
                self.assertIn("快照", str(error.exception))
                self.assertNotIn("停写", str(error.exception))
                self.assertFalse(any(path.endswith("/records/search") for _, path, *_ in self.api.calls))
                self.assertEqual(self.history.path.read_bytes(), saved)
                self.assertEqual(self.reg.store.bound(), self.binding)
                self.assertEqual(self.api.attempts, 0)
