"""登记测试全程使用合成表头、图片和内存中的数据源。"""

import io
import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from workbench.assistant_provider import CodexAssistantProvider
from workbench.columns import Column, Plan, Target, conflicts
from workbench.feishu import Feishu, PermissionDenied
from workbench.fields import CHINA, Stop, duration_value, excluded_reason, normalize
from workbench.local import Store
from workbench.recognition import extract_result, image_only
from workbench.register import Register


ROW = {
    "platform": "视频号",
    "date": "2015-01-09", "account": "演示场", "host": "主播甲", "control": "",
    "start": "09:10", "end": "13:00", "duration": "03:15:36",
    "views": "1,000", "followers": "0", "peak": "10",
}
COLUMNS = [
    ("直播日期", 5), ("星期", 20), ("直播账号", 1), ("主播", 3), ("场控", 1),
    ("开始时间", 5), ("结束时间", 5), ("实际直播时长", 1), ("场观", 2),
    ("最高在线人数", 2), ("新增关注数", 1), ("毛线索", 2), ("有效线索", 2),
    ("备注", 1), ("季度汇总", 2),
]


def image(color="navy"):
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), color).save(buf, "PNG")
    return buf.getvalue()


class MemoryAPI(Feishu):
    """仅测试进程内模拟飞书返回；禁止真实网络请求。"""

    def __init__(self, kind="bitable"):
        self.wiki = "fixture"
        self.kind = kind
        self.columns = list(COLUMNS)
        self.rows = {}
        self.attempts = 0
        self.fault = ""
        self.calls = []
        self.delayed = False
        self.account_options = [ROW["account"]]

    def _request(self, method, path, *, params=None, data=None, auth=True):
        self.calls.append((method, path, params, data))
        if path.endswith("/get_node"):
            return {"node": {"obj_type": self.kind, "obj_token": "book"}}
        if path.endswith("/tables"):
            return {"items": [{"name": "直播数据登记", "table_id": "tbl"}], "has_more": False}
        if path.endswith("/fields"):
            return {"items": [
                {"field_name": name, "type": kind, "field_id": f"fld{i}",
                 "property": {"options": [{"name": option} for option in
                                          (self.account_options if name == "直播账号" else ("主播甲", "主播乙"))]}
                 if kind == 3 else {}}
                for i, (name, kind) in enumerate(self.columns)
            ], "has_more": False}
        if path.endswith("/records/search"):
            if self.fault == "incomplete":
                return {"items": [], "has_more": True}
            if self.delayed and not params.get("page_token"):
                return {"items": [], "has_more": True, "page_token": "another"}
            return {"items": [{"record_id": ref, "fields": row} for ref, row in self.rows.items()],
                    "has_more": False}
        if path.endswith("/sheets/query"):
            return {"sheets": [{"sheet_id": "tbl", "title": "直播数据登记",
                                "grid_properties": {"row_count": 55, "column_count": len(self.columns)}}]}
        if "/values/" in path:
            cells = path.split("!")[-1]
            if cells.startswith("A1:"):
                rows = [[name for name, _ in self.columns]]
            elif cells.endswith("55"):
                rows = list(self.rows.values())
            else:
                rows = [self.rows[cells.split(":")[0][1:]]]
            return {"valueRange": {"values": rows}}
        if method == "POST" and path.endswith("/values_append"):
            self.attempts += 1
            assert params == {"insertDataOption": "INSERT_ROWS"}
            self.rows["2"] = data["valueRange"]["values"][0]
            return {"updates": {"updatedRows": 1, "updatedRange": "tbl!A2:K2"}}
        if method == "POST" and path.endswith("/records"):
            self.attempts += 1
            assert uuid.UUID(params["client_token"]).version == 4
            if self.fault == "denied":
                raise PermissionDenied("拒绝编辑")
            if self.fault == "offline":
                raise Stop("中断")
            account = data["fields"]["直播账号"]
            if ("直播账号", 3) in self.columns and account not in self.account_options:
                self.account_options.append(account)
            self.rows["rec1"] = {
                k: [{"text": v, "type": "text"}] if k == "直播账号" else v
                for k, v in data["fields"].items()
            }
            if self.fault == "timeout":
                raise TimeoutError()
            return {"record": {"record_id": "rec1"}}
        if method == "GET" and "/records/" in path:
            ref = path.split("/")[-1]
            fields = self.rows[ref].copy()
            if self.fault == "changed":
                fields["实际直播时长"] = "4.0"
            return {"record": {"record_id": ref, "fields": fields}}
        raise AssertionError(path)


def fixture(root, kind="bitable", connect=True):
    store = Store(root)
    service = Register(store, reader=lambda *_: (ROW, []), assistant=CodexAssistantProvider())
    service.client = MemoryAPI(kind)
    if connect:
        key = service.api.targets()[0].key
        current = service.inspect({"key": key})
        service.bind({"key": key, "mode": "tenth", "platform_mode": "local",
                      "confirmed": True, "signature": current["signature"]})
    return service


class TestRules(unittest.TestCase):
    def test_actual_not_clock_span(self):
        row = normalize(ROW)
        self.assertEqual(row["weekday"], "星期五")
        self.assertEqual(row["end"], "12:25:36")
        self.assertEqual(duration_value(row["duration"], "tenth"), "3.3")
        self.assertEqual(duration_value(row["duration"], "precise"), "3.26")
        self.assertEqual(duration_value("3小时15分36秒", "clock"), "03:15:36")
        self.assertEqual(row["views"], "1000")
        self.assertEqual(row["followers"], "0")
        self.assertEqual(row["leads"], "")
        with self.assertRaises(Stop):
            normalize({**ROW, "duration": ""})

    def test_no_invented_leads_or_customer_details(self):
        with self.assertRaises(Stop):
            normalize({**ROW, "有效线索": "3"})
        with self.assertRaises(Stop):
            normalize({**ROW, "note": "客户姓名：示例"})
        with self.assertRaises(Stop):
            normalize({**ROW, "account": "=SUM(A:A)"})
        row, _ = extract_result({"one_session": True, **ROW, "note": "不要识别备注", "success": 52})
        self.assertNotIn("success", row)
        self.assertEqual("", row["note"])
        with self.assertRaises(Stop):
            extract_result({"one_session": False})
        with self.assertRaises(Stop):
            image_only(b"not an image")

    def test_exclusions(self):
        self.assertTrue(excluded_reason({**ROW, "note": "【不计工时】演练"}))
        self.assertFalse(excluded_reason(ROW))

    def test_schema_is_not_inferred(self):
        target = Target("bitable", "doc", "table", "直播数据登记")
        plan = Plan(target, [Column("日期", "date", "1"), Column("直播日期", "date", "2")])
        self.assertTrue(plan.problems)
        with self.assertRaises(Stop):
            plan.encode(normalize(ROW), "tenth")


class TestRegister(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.service = fixture(self.root)
        self.draft = self.service.scan(image())["draft"]

    def preview(self, **changes):
        values = {**self.draft["values"], **changes}
        result = self.service.save({**self.draft, "values": values, "check": True})
        self.draft = result["draft"]
        return result

    def commit(self, result, **args):
        return self.service.confirm({**self.draft, "ticket": result["ticket"], "confirmed": True, **args})

    def test_offline_and_resume(self):
        self.service.store.binding.unlink()
        self.assertIn("连接飞书", self.preview(host="主播乙")["blocked"])
        duplicate = self.service.scan(image())
        self.assertTrue(duplicate["reused"])
        self.assertEqual(duplicate["draft"]["values"]["host"], "主播乙")
        self.assertFalse(self.service.api.rows)
        self.service.discard(self.draft)
        self.assertFalse(self.service.store.all())

    def test_confirmation_is_required(self):
        with self.assertRaises(Stop):
            self.service.confirm({**self.draft, "confirmed": True})
        with self.assertRaises(Stop):
            self.commit(self.preview(), confirmed=False)
        check = self.preview()
        self.preview(host="主播乙")
        with self.assertRaises(Stop):
            self.commit(check)
        self.assertEqual(self.service.api.attempts, 0)

    def test_append_read_and_keep_confirmed_review_material(self):
        result = self.preview(note="【不计工时】")
        self.assertTrue(result["excluded"])
        self.assertFalse(self.service.api.rows)
        done = self.commit(result)
        self.assertEqual("done", done["state"])
        written = self.service.api.rows[done["ref"]]
        self.assertEqual(written["实际直播时长"], "3.3")
        self.assertEqual(written["新增关注数"], "0")
        self.assertEqual(written["场观"], 1000)
        for name in ("星期", "有效线索", "毛线索", "季度汇总"):
            self.assertNotIn(name, written)
        receipt = self.service.store.one(done["id"])
        self.assertNotIn("values", receipt)
        self.assertNotIn("note", receipt["review"])
        self.assertEqual(receipt["review"]["metrics"], {"views": 1000, "followers": 0, "peak": 10})
        self.assertEqual(self.service.store.review_image(receipt), image_only(image()))
        self.assertEqual(self.service.scan(image())["draft"]["state"], "done")
        self.assertEqual(self.service.api.attempts, 1)

    def test_identical_reimport_can_restore_a_legacy_receipt_image_without_writing(self):
        done = self.commit(self.preview())
        receipt = self.service.store.one(done["id"])
        receipt.pop("review", None)
        self.service.store.save(receipt)
        self.assertFalse(self.service.store.has_review_image(receipt))
        reused = self.service.scan(image())
        self.assertTrue(reused["reused"])
        self.assertEqual(reused["draft"]["id"], done["id"])
        recovered = self.service.store.one(done["id"])
        self.assertEqual(self.service.store.review_image(recovered), image_only(image()))
        self.assertEqual(self.service.api.attempts, 1)

    def test_stops_on_unsupported_optional_and_unknown_option(self):
        self.assertIn("可写", self.preview(comments="25")["blocked"])
        self.assertIn("选项", self.preview(comments="", host="其他")["blocked"])
        self.assertEqual(self.service.api.attempts, 0)

    def test_new_account_is_added_only_by_confirmed_write_and_can_be_reconciled(self):
        api = self.service.api
        api.columns[2] = ("直播账号", 3)
        plan = api.plan(api.targets()[0].key)
        signature = plan.signature
        plan.signature = plan.legacy_signature
        plan.choose_platform_mode("local")
        self.service.store.bind(plan, "tenth")
        account = "新手填账号"
        self.assertTrue(self.preview(account=account, platform="视频号")["new_account"])
        self.assertTrue(self.preview(account=account, platform="抖音")["new_account"])
        check = self.preview(account=account, platform="快手")
        self.assertTrue(check.get("new_account"))
        self.assertEqual(self.service.store.bound()["signature"], signature)
        self.assertNotIn(account, api.account_options)
        self.assertEqual(api.attempts, 0)
        api.fault = "timeout"
        pending = self.commit(check)
        self.assertEqual(pending["state"], "pending")
        self.assertIn(account, api.account_options)
        self.assertEqual(self.service.reconcile(pending)["draft"]["state"], "done")
        self.assertEqual(api.attempts, 1)

    def test_video_account_creation_reuses_options_and_blocks_duplicate(self):
        api = self.service.api
        api.columns[2] = ("直播账号", 3)
        plan = api.plan(api.targets()[0].key)
        plan.choose_platform_mode("note")
        self.service.store.bind(plan, "tenth")
        previous = list(api.account_options)
        name = "示例新视频号"
        self.assertFalse(self.preview(platform="视频号")["new_account"])
        check = self.preview(account=name, platform="视频号")
        self.assertTrue(check["new_account"])
        self.assertEqual(api.account_options, previous)
        self.assertFalse(api.rows)
        self.assertEqual(self.commit(check)["state"], "done")
        self.assertEqual(api.account_options, [*previous, name])
        self.assertFalse(any(method == "PUT" for method, *_ in api.calls))
        self.draft = self.service.scan(image("orange"))["draft"]
        self.assertIn("duplicate", self.preview(account=name))
        self.assertFalse(self.preview(account=name, start="14:10")["new_account"])
        self.assertEqual(api.attempts, 1)

    def test_option_added_during_confirmation_requires_new_preview(self):
        api = self.service.api
        api.columns[2] = ("直播账号", 3)
        plan = api.plan(api.targets()[0].key)
        plan.choose_platform_mode("local")
        self.service.store.bind(plan, "tenth")
        check = self.preview(account="新账号", platform="视频号")
        api.account_options.append("新账号")
        with self.assertRaisesRegex(Stop, "重新查重"):
            self.commit(check)
        self.assertFalse(self.preview()["new_account"])
        self.assertEqual(api.attempts, 0)

    def test_video_only_column_never_accepts_other_platforms(self):
        api = self.service.api
        api.columns[2] = ("视频号名称", 3)
        plan = api.plan(api.targets()[0].key)
        plan.choose_platform_mode("local")
        self.service.store.bind(plan, "tenth")
        self.assertTrue(self.preview(account="新账号", platform="视频号")["new_account"])
        for platform in ("快手", "抖音"):
            self.assertIn("视频号名称", self.preview(platform=platform)["blocked"])
        self.assertEqual(api.attempts, 0)

    def test_cross_midnight(self):
        result = self.preview(start="22:00", end="", duration="03:00")
        self.assertTrue(result["overnight"])
        self.assertEqual(result["draft"]["values"]["end"], "01:00:00")
        done = self.commit(result)
        end = self.service.api.rows[done["ref"]]["结束时间"]
        self.assertEqual(datetime.fromtimestamp(end / 1000, CHINA).isoformat(), "2015-01-10T01:00:00+08:00")

    def test_full_day_ends_at_the_same_clock_on_the_next_date(self):
        result = self.preview(start="22:00:05", duration="24:00:00")
        self.assertTrue(result["overnight"])
        done = self.commit(result)
        end = self.service.api.rows[done["ref"]]["结束时间"]
        self.assertEqual(datetime.fromtimestamp(end / 1000, CHINA).isoformat(), "2015-01-10T22:00:05+08:00")

    def test_existing_draft_displays_calculated_end_and_clears_it_for_invalid_duration(self):
        stored = self.service.store.one(self.draft["id"])
        stored["values"]["end"] = "13:00"
        stored["uncertain"] = ["end"]
        self.service.store.save(stored)
        opened = self.service.open(self.draft)
        self.assertEqual(opened["values"]["end"], "12:25:36")
        self.assertNotIn("end", opened["uncertain"])
        result = self.preview(duration="03:5")
        self.assertEqual(result["draft"]["values"]["end"], "")
        self.assertNotIn("ticket", result)

    def test_legacy_pending_readback_uses_the_original_submitted_end(self):
        self.service.api.fault = "timeout"
        pending = self.commit(self.preview())
        legacy_end = datetime(2015, 1, 9, 13, tzinfo=CHINA)
        self.service.api.rows["rec1"]["结束时间"] = int(legacy_end.timestamp() * 1000)
        stored = self.service.store.one(pending["id"])
        stored["values"]["end"] = "13:00"
        self.service.store.save(stored)
        self.assertEqual(self.service.reconcile(pending)["draft"]["state"], "done")
        self.assertEqual(self.service.api.attempts, 1)

    def test_ordinary_sheet_inserts_row_even_for_reordered_header(self):
        self.service = fixture(self.root, kind="sheet")
        self.service.api.columns.reverse()
        target = self.service.api.targets()[0]
        plan = self.service.api.plan(target.key)
        plan.choose_platform_mode("local")
        self.service.store.bind(plan, "precise")
        done = self.commit(self.preview())
        self.assertEqual("done", done["state"])
        self.assertEqual(3.26, self.service.api.rows["2"][7])
        duplicates, _ = conflicts(plan, normalize(ROW), self.service.api.records(plan))
        self.assertEqual(1, len(duplicates))

    def test_record_arrived_between_preview_and_commit(self):
        result = self.preview()
        self.service.api.delayed = True
        self.service.api.rows["other"] = {
            "直播日期": "2015/1/9", "直播账号": [{"text": "演示场"}], "开始时间": "09:10:12",
        }
        with self.assertRaises(Stop):
            self.commit(result)
        self.assertTrue(self.preview()["duplicate"])
        self.assertEqual(self.service.api.attempts, 0)
        self.assertTrue(self.preview(start="14:00", end="18:00")["ticket"])

    def test_header_changed_or_incomplete_pagination(self):
        result = self.preview()
        self.service.api.columns[0] = ("日期", 5)
        with self.assertRaises(Stop):
            self.commit(result)
        self.service.api.columns = list(COLUMNS)
        self.service.api.fault = "incomplete"
        self.assertIn("全部记录", self.preview()["blocked"])
        self.assertEqual(self.service.api.attempts, 0)

    def test_possible_match_needs_acknowledgement(self):
        self.service.api.rows["other"] = {
            "直播日期": ROW["date"], "直播账号": "演示场", "开始时间": "09:12",
        }
        result = self.preview()
        self.assertTrue(result["similar"])
        with self.assertRaises(Stop):
            self.commit(result)
        self.assertEqual("done", self.commit(self.preview(), distinct=True)["state"])

    def test_click_twice_one_append(self):
        check = self.preview()

        def submit():
            try:
                return self.commit(check)["state"]
            except Stop:
                return "blocked"

        with ThreadPoolExecutor(max_workers=2) as executor:
            states = list(executor.map(lambda _: submit(), range(2)))
        self.assertCountEqual(states, ["done", "blocked"])
        self.assertEqual(self.service.api.attempts, 1)

    def test_timeout_then_restart_only_reads(self):
        client = self.service.api
        client.fault = "timeout"
        pending = self.commit(self.preview())
        self.assertEqual("pending", pending["state"])
        with self.assertRaises(Stop):
            self.service.discard(pending)
        other = self.service.scan(image("green"))["draft"]
        self.assertIn("待核实", self.service.save({**other, "check": True})["blocked"])
        restarted = Register(Store(self.root), assistant=CodexAssistantProvider())
        restarted.client = client
        completed = restarted.reconcile(pending)["draft"]
        self.assertEqual("done", completed["state"])
        self.assertEqual(restarted.store.review_image(restarted.store.one(completed["id"])), image_only(image()))
        self.assertEqual(client.attempts, 1)

    def test_reconcile_missing_no_automatic_write(self):
        self.service.api.fault = "offline"
        pending = self.commit(self.preview())
        self.assertEqual({"absent": True}, self.service.reconcile(pending))
        restored = self.service.reconcile({**pending, "absent_confirmed": True})
        self.assertEqual(restored["draft"]["state"], "draft")
        self.assertEqual(self.service.api.attempts, 1)

    def test_mismatch_and_permission_denied(self):
        self.service.api.fault = "denied"
        with self.assertRaises(PermissionDenied):
            self.commit(self.preview())
        self.service.api.fault = "changed"
        pending = self.commit(self.preview())
        self.assertEqual("pending", pending["state"])
        with self.assertRaises(Stop):
            self.service.reconcile({**pending, "absent_confirmed": True})
