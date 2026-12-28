"""模拟其他程序在同一张表录入新场次时单选项的变化。"""

import tempfile
import unittest
from unittest.mock import patch

from workbench.fields import Stop
from workbench.local import write_json
from workbench.tests.test_live_formula import FormulaAPI, SESSION
from workbench.tests.test_register import fixture, image


class OptionAPI(FormulaAPI):
    def __init__(self):
        super().__init__()
        self.columns[4] = ("场控", 3)
        self.account_options.append("另一个账号")
        self.control_options = ["甲", "", "乙"]
        self.host_options = ["主播甲", "主播乙"]

    def _request(self, method, path, **kwargs):
        result = super()._request(method, path, **kwargs)
        if path.endswith("/fields"):
            for index, options in ((2, self.account_options), (3, self.host_options), (4, self.control_options)):
                result["items"][index]["property"]["options"] = [{"name": name} for name in options]
        return result


class TestRegisterOptions(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.app = fixture(temp.name, connect=False)
        self.api = self.app.client = OptionAPI()
        self.key = self.api.targets()[0].key
        info = self.app.inspect({"key": self.key})
        self.app.bind({"key": self.key, "signature": info["signature"], "confirmed": True,
                       "mode": "formula", "platform_mode": "note"})

    def change_options(self):
        self.api.control_options[:] = ["甲", "、", "乙", "丙", ""]
        self.api.account_options[:] = ["另一个账号", "新增账号", SESSION["account"]]

    def use_old_binding(self):
        plan = self.api.plan(self.key)
        plan.choose_platform_mode("note")
        write_json(self.app.store.binding, {**plan.public(), "key": self.key, "mode": "formula"})

    def test_binding_details_are_private_to_the_local_check(self):
        stored = self.app.store.bound()
        public = self.app.status()["binding"]
        for key in ("structure_signature", "field_ids", "option_keys"):
            self.assertIn(key, stored)
            self.assertNotIn(key, public)
        self.assertNotIn("另一个账号", self.app.store.binding.read_text(encoding="utf-8"))
        self.assertEqual(public["name"], stored["name"])

    def test_old_binding_uses_matching_saved_control_options_once(self):
        self.use_old_binding()
        saved = tuple(self.api.control_options)
        self.change_options()
        with patch.object(self.app.store, "previous_control_options", return_value=iter([("旧",), saved])):
            plan, mode = self.app._live()
        self.assertEqual(mode, "formula")
        self.assertEqual(plan.platform_mode, "note")
        self.assertEqual(self.app.store.bound()["signature"], plan.signature)
        self.assertIn("structure_signature", self.app.store.bound())
        self.api.control_options.append("丁")
        self.app._live()
        self.assertEqual(self.api.attempts, 0)

    def test_old_binding_cannot_silently_accept_an_unverified_change(self):
        self.use_old_binding()
        saved = tuple(self.api.control_options)
        self.change_options()
        with patch.object(self.app.store, "previous_control_options", return_value=iter([])):
            self.assert_blocked()
        self.api.columns.append(("新汇总列", 2))
        with patch.object(self.app.store, "previous_control_options", return_value=iter([saved])):
            self.assert_blocked()
        self.api.columns.pop()
        self.api.control_options.remove("甲")
        with patch.object(self.app.store, "previous_control_options", return_value=iter([saved])):
            self.assert_blocked()

    def test_old_binding_still_allows_account_addition_without_control_changes(self):
        self.use_old_binding()
        self.api.account_options.append("新增账号")
        plan, _ = self.app._live()
        self.assertIn("新增账号", plan.mapped["account"].options)
        self.assertEqual(self.api.attempts, 0)

    def test_new_options_survive_restart_and_still_require_one_confirmed_append(self):
        self.change_options()
        app = fixture(self.app.store.root, connect=False)
        app.client = self.api
        draft = app.scan(image())["draft"]
        checked = app.save({**draft, "values": {**SESSION, "control": "丙", "account": "新增账号"},
                            "check": True})
        self.assertIn("ticket", checked)
        self.assertFalse(checked["new_account"])
        self.assertEqual(self.api.attempts, 0)
        result = app.confirm({**checked["draft"], "ticket": checked["ticket"], "confirmed": True})
        self.assertEqual(result["state"], "done")
        self.assertEqual(self.api.rows[result["ref"]]["场控"], "丙")
        self.assertEqual(self.api.attempts, 1)
        self.assertFalse(any(method != "GET" and "/fields" in path for method, path, *_ in self.api.calls))

    def test_new_options_do_not_allow_an_unlisted_control(self):
        self.change_options()
        draft = self.app.scan(image())["draft"]
        result = self.app.save({**draft, "values": {**SESSION, "control": "不存在"}, "check": True})
        self.assertIn("场控", result["blocked"])
        self.assertNotIn("ticket", result)
        self.assertEqual(self.api.attempts, 0)

    def test_newly_seen_options_are_checked_even_when_account_signature_is_unchanged(self):
        self.api.account_options.append("新增账号")
        self.app._live()
        self.api.account_options.remove("新增账号")
        self.assert_blocked()

    def assert_blocked(self):
        before = self.app.store.bound()
        with self.assertRaises(Stop):
            self.app._live()
        self.assertEqual(self.app.store.bound(), before)
        self.assertEqual(self.api.attempts, 0)

    def test_removing_or_renaming_a_confirmed_option_requires_review(self):
        for name in ("account_options", "control_options"):
            options = getattr(self.api, name)
            with self.subTest(column=name):
                original = options.pop(0)
                self.assert_blocked()
                options.insert(0, "改名")
                self.assert_blocked()
                options[0] = original

    def test_allowed_additions_cannot_mask_other_changes(self):
        self.change_options()
        self.api.columns.append(("新汇总列", 2))
        self.assert_blocked()
        self.api.columns.pop()
        self.api.host_options.append("新主播")
        self.assert_blocked()
        self.api.host_options.pop()
        self.api.columns[5] = ("旧时间", 5)
        self.assert_blocked()
        self.api.columns[5] = ("开始时间", 5)
        self.api.expression = self.api.expression.replace("3600", "60")
        self.assert_blocked()

    def test_removed_control_between_preview_and_confirm_cancels_write(self):
        draft = self.app.scan(image())["draft"]
        check = self.app.save({**draft, "values": {**SESSION, "control": "甲"}, "check": True})
        self.api.control_options.remove("甲")
        with self.assertRaises(Stop):
            self.app.confirm({**check["draft"], "ticket": check["ticket"], "confirmed": True})
        self.assertEqual(self.api.attempts, 0)

    def test_unrelated_new_options_do_not_expire_a_valid_preview(self):
        draft = self.app.scan(image())["draft"]
        check = self.app.save({**draft, "values": {**SESSION, "control": "甲"}, "check": True})
        self.change_options()
        done = self.app.confirm({**check["draft"], "ticket": check["ticket"], "confirmed": True})
        self.assertEqual(done["state"], "done")
        self.assertEqual(self.api.attempts, 1)
        self.assertEqual(self.api.rows[done["ref"]]["场控"], "甲")
