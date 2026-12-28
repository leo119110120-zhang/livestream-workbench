import base64
import io
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image, PngImagePlugin

from workbench.fields import Stop
from workbench.local import Store
from workbench.scriptwriting import ScriptWriting
from workbench.knowledge import Knowledge


def notice_image(color):
    info = PngImagePlugin.PngInfo()
    info.add_text("fixture", "private image metadata")
    stream = io.BytesIO()
    Image.new("RGB", (2, 2), color).save(stream, format="PNG", pnginfo=info)
    return base64.b64encode(stream.getvalue()).decode("ascii")


NOTICE_DRAFT = {"title": "活动", "category": "营销活动", "body": "样例活动需预约。",
                "start": "", "end": "", "offers": [], "warnings": ["截图中的日期需核实"]}


class TestKnowledge(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(tmp.name)
        self.kb = Knowledge(self.store)
        self.update = dict(category="价格政策", title="模拟活动", body="仅供自动化测试。",
                           offers=[{"label": "样例方案", "amount": "100"}],
                           start="2015-11-20", end="2015-12-31", confirmed=True)

    def prices(self, day):
        return [x["amount"] for x in Knowledge(self.store).context(day)["offers"]]

    def test_empty_store_has_no_enabled_quotes(self):
        self.assertEqual(self.prices("2015-12-01"), [])

    def test_version_selection_uses_stream_day_and_never_revives_replaced_policy(self):
        saved = self.kb.save(self.update)["item"]
        self.assertNotIn("100", self.prices("2015-11-19"))
        self.assertIn("100", self.prices("2015-11-20"))
        version = self.kb.save({**saved, "confirmed": True, "start": "2015-12-01", "end": "2015-12-05",
                                "offers": [{"label": "样例方案", "amount": "200"}]})["item"]
        self.assertIn("100", self.prices("2015-11-30"))
        self.assertNotIn("100", self.prices("2015-12-01"))
        self.assertIn("200", self.prices("2015-12-05"))
        self.assertNotIn("100", self.prices("2015-12-06"))
        self.assertNotIn("200", self.prices("2015-12-06"))
        with self.assertRaises(Stop):
            self.kb.save({**saved, "confirmed": True})
        self.assertEqual(version["version"], 2)

    def test_no_implicit_publish_and_no_contact_leak(self):
        for change in ({"confirmed": False}, {"start": ""}, {"end": "2014-01-01"},
                       {"body": "客户姓名：样例"}, {"offers": [{"label":"停售","amount":"-1"}]}):
            with self.assertRaises(Stop):
                self.kb.save({**self.update, **change})
        self.assertNotIn("100", self.prices("2015-12-13"))

    def test_same_date_update_and_offline_script_validation(self):
        doc = self.kb.save({**self.update, "start": "2014-01-01", "end": ""})["item"]
        assistant = SimpleNamespace(generate_script=lambda data: {
            "title":"体验", "text": "样例方案总价100元。" if "100" in str(data["knowledge"]) else "暂无"})
        scripts = ScriptWriting(self.store, assistant)
        draft = scripts.generate({"brief": "样例活动", "duration": 30, "format": "product"})
        self.assertIn("100", draft["text"])
        scripts.save(draft)
        self.kb.save({**doc, "confirmed":True, "retired":True})
        with self.assertRaises(Stop):
            scripts.save(draft)
        self.assertNotIn("100", self.prices("2015-12-13"))

    def test_assistant_proposal_needs_review_and_date(self):
        assistant = SimpleNamespace(available=lambda _: True, suggest_knowledge=lambda brief, image: {
            "title": "活动", "category": "营销活动", "body":"样例活动需预约。", "start":"", "end":"",
            "offers":[], "warnings":["缺少生效日"]})
        kb = Knowledge(self.store, assistant)
        with self.assertRaises(Stop):
            kb.suggest({"text":"活动公告"})
        proposal = kb.suggest({"text":"活动公告","privacy_checked":True})
        self.assertIn("缺少生效日",proposal["draft"]["warnings"])
        self.assertFalse(any(i["title"]=="活动" for i in kb.list({})["entries"]))

    def test_multi_image_draft_passes_all_cleaned_pngs_in_order_once(self):
        captured = []

        def suggest(brief, images):
            self.assertEqual(brief["notice"], "补充说明")
            captured.append(images)
            return NOTICE_DRAFT

        kb = Knowledge(self.store, SimpleNamespace(suggest_knowledge_with_images=suggest))
        draft = kb.suggest({"text": "补充说明", "privacy_checked": True,
                            "images": [notice_image("blue"), notice_image("red")]})["draft"]
        self.assertEqual(draft["warnings"], NOTICE_DRAFT["warnings"])
        self.assertEqual(len(captured), 1)
        colors = []
        for picture in captured[0]:
            with Image.open(io.BytesIO(picture)) as source:
                self.assertEqual(source.format, "PNG")
                self.assertNotIn("fixture", source.info)
                colors.append(source.getpixel((0, 0)))
        self.assertEqual(colors, [(0, 0, 255), (255, 0, 0)])
        self.assertFalse(kb.path.exists())

    def test_single_new_attachment_and_empty_array_use_existing_assistant_contract(self):
        captured = []
        kb = Knowledge(self.store, SimpleNamespace(suggest_knowledge=lambda brief, image:
                       captured.append(image) or NOTICE_DRAFT))
        picture = notice_image("red")
        kb.suggest({"privacy_checked": True, "image": picture, "images": []})
        kb.suggest({"privacy_checked": True, "images": [picture]})
        kb.suggest({"privacy_checked": True, "images": [], "text": "活动通知"})
        self.assertGreater(len(captured[0]), 0)
        self.assertEqual(captured[0], captured[1])
        self.assertIsNone(captured[2])
        with self.assertRaisesRegex(Stop, "多张"):
            kb.suggest({"privacy_checked": True, "images": [picture, picture]})
        self.assertEqual(len(captured), 3)

    def test_invalid_batches_never_call_the_assistant(self):
        picture = notice_image("red")
        kb = Knowledge(self.store, SimpleNamespace(
            suggest_knowledge_with_images=lambda *_: self.fail("invalid batch reached assistant")))
        invalid = [
            ({"images": [picture, picture]}, "移除客户信息"),
            ({"privacy_checked": True, "image": picture, "images": [picture]}, "同时"),
            ({"privacy_checked": True, "images": "raw"}, "列表"),
            ({"privacy_checked": True, "images": [picture] * 11}, "10"),
            ({"privacy_checked": True, "images": [picture, "data:image/png;base64," + picture]}, "第 2 张"),
            ({"privacy_checked": True, "images": [picture, "AAAA"]}, "第 2 张"),
        ]
        for request, message in invalid:
            with self.subTest(message=message), self.assertRaisesRegex(Stop, message):
                kb.suggest(request)

    def test_preflights_original_sizes_and_caps_processed_images(self):
        picture = notice_image("red")
        size = len(base64.b64decode(picture))
        kb = Knowledge(self.store, SimpleNamespace(suggest_knowledge_with_images=lambda *_: NOTICE_DRAFT))
        request = {"privacy_checked": True, "images": [picture, picture]}
        with patch("workbench.knowledge.MAX_IMAGE_BYTES", size - 1):
            with self.assertRaisesRegex(Stop, "单张|第 1 张"):
                kb.suggest(request)
        with patch("workbench.knowledge.MAX_ORIGINAL_IMAGE_BYTES", size * 2 - 1):
            with self.assertRaisesRegex(Stop, "合计"):
                kb.suggest(request)
        with patch("workbench.knowledge.MAX_ORIGINAL_IMAGE_BYTES", size * 2):
            self.assertEqual(kb.suggest(request)["draft"]["title"], "活动")
        with patch("workbench.knowledge.MAX_CLEAN_IMAGE_BYTES", 20):
            with self.assertRaisesRegex(Stop, "处理后"):
                kb.suggest(request)

    def test_price_sheet_over_20_and_four_images_survives_save_and_reload(self):
        offers = [{"label":f"模拟选项 {i}", "amount":str(1000+i)} for i in range(1,25)]
        raw = dict(NOTICE_DRAFT, offers=offers, warnings=[], date_check="clear")
        kb = Knowledge(self.store, SimpleNamespace(suggest_knowledge_with_images=lambda *_:raw))
        draft = kb.suggest({"privacy_checked":True, "images":[notice_image("blue")]*4, "date":"2015-12-19"})["draft"]
        self.assertTrue(draft["start_defaulted"])
        self.assertEqual(draft["start"],"2015-12-19")
        self.assertEqual(draft["offers"],offers)
        self.assertFalse(kb.path.exists())
        with self.assertRaises(Stop):
            kb.save(draft)
        kb.save({**draft, "confirmed":True})
        self.assertEqual(kb.context("2015-12-19")["items"][-1]["offers"],offers)
        self.assertNotIn(offers[0],kb.context("2015-12-18")["offers"])

    def test_bad_rows_are_kept_out_of_speech_without_losing_good_prices(self):
        offers = [{"label":"项目甲","amount":"￥ 1,000.00 元"},
                  {"label":"项目 甲","amount":"1000"},
                  {"label":"项目乙","amount":"200"},
                  {"label":"项目乙","amount":"300"},
                  {"label":"项目丙","amount":"10起"},
                  {"label":"项目丁","amount":"3000-4000"}]
        raw = dict(NOTICE_DRAFT,offers=offers,start="2015-12-21",end="2016-01-01",date_check="clear",warnings=[])
        kb = Knowledge(self.store, SimpleNamespace(suggest_knowledge=lambda *_:raw))
        draft = kb.suggest({"privacy_checked":True,"text":"整理一下"})["draft"]
        self.assertEqual(draft["offers"],[{"label":"项目 甲","amount":"1000"}])
        self.assertIn("200 元和 300 元"," ".join(draft["warnings"]))
        self.assertEqual(draft["start"],"2015-12-21")
        self.assertEqual(draft["end"],"2016-01-01")
        self.assertEqual(draft["body"],raw["body"])

    def test_date_conflicts_never_silently_default_to_today(self):
        for dates in (dict(start="2015-12-29",date_check="start"),
                      dict(start="2015-12-32",date_check="clear"),
                      dict(start="2015-12-23",end="2015-12-22",date_check="clear"),
                      dict(end="2015-02-01",date_check="clear")):
            raw = dict(NOTICE_DRAFT,**dates)
            kb = Knowledge(self.store,SimpleNamespace(suggest_knowledge=lambda *_:raw))
            draft=kb.suggest({"text":"整理一下","privacy_checked":True,"date":"2015-12-19"})["draft"]
            self.assertFalse(draft["start"])
            self.assertIn("start",draft["uncertain_dates"])
            self.assertNotIn("start_defaulted",draft)
            self.assertEqual(draft["body"],raw["body"])

    def test_schedule_overlap_preserves_future_and_old_version(self):
        promo = self.kb.save({**self.update,"start":"2015-12-20"})["item"]
        with self.assertRaisesRegex(Stop,"不同总价"):
            self.kb.save({**self.update,"title":"同档活动","start":"2015-12-14",
                          "offers":[{"label":"样例 方案", "amount":"300"}]})
        self.assertEqual(self.prices("2015-12-20").count("100"),1)
        self.kb.save({**promo,"confirmed":True,"retired":True,"start":"2015-12-21"})
        self.assertIn("100",self.prices("2015-12-20"))
        self.assertNotIn("100",self.prices("2015-12-21"))
