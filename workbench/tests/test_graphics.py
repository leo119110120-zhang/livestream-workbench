import base64
import io
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

from workbench.fields import Stop
from workbench.graphics import Graphics


def picture(format="PNG"):
    stream = io.BytesIO()
    Image.new("RGB", (240, 180), "#558570").save(stream, format)
    return stream.getvalue()


def reference():
    return "data:image/jpeg;base64," + base64.b64encode(picture("JPEG")).decode()


class TestGraphics(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.create = Mock(return_value=('{"message":"已生成。","point":"creative"}', picture()))
        self.gemini_create = Mock(return_value=('{"message":"Gemini 已生成。","size":null}', picture()))
        self.graphics = Graphics(
            SimpleNamespace(root=self.root),
            create=self.create,
            assistant=SimpleNamespace(available=lambda _: True),
            gemini_create=self.gemini_create,
            gemini_available=lambda: True,
        )

    def chat(self, kind="cover", **options):
        return self.graphics.chat({"kind": kind, "message": "做一张夏日活动封面", **options})

    def test_versions_preserve_original_and_load_after_restart(self):
        first_turn = self.chat()
        first = first_turn["item"]
        original = self.graphics.image(first["id"])
        second = self.chat(conversation=first_turn["conversation"], message="背景暗一点。")["item"]
        self.assertEqual(Path(first["path"]).name, f"{first['date']}-创作-v1.png")
        self.assertEqual(second["version"], 2)
        self.assertEqual(self.graphics.image(first["id"]), original)
        restarted = Graphics(SimpleNamespace(root=self.root), create=self.create,
                             assistant=self.graphics.assistant, gemini_create=self.gemini_create)
        self.assertEqual([item["version"] for item in restarted.list()["items"]], [2, 1])
        self.assertEqual(self.create.call_count, 2)
        prompt, references = self.create.call_args.args
        self.assertIn("背景暗一点。", prompt)
        self.assertIn("做一张夏日活动封面", prompt)
        self.assertEqual(references[0], original)
        with Image.open(io.BytesIO(original)) as saved:
            self.assertEqual(saved.size, (240, 180))

    def test_requested_sizes_and_revisions_are_independent_of_artwork_kind(self):
        first = self.chat(message="封面用 700×1000 像素。")
        self.assertEqual((first["item"]["width"], first["item"]["height"]), (700, 1000))
        second = self.chat(conversation=first["conversation"], message="文字加粗。")
        self.assertEqual((second["item"]["width"], second["item"]["height"]), (700, 1000))
        self.create.return_value = ('{"message":"做了横图。","point":"creative","size":"16:9"}', picture())
        wide = self.chat(message="换一张，改用 16:9。", conversation=first["conversation"])["item"]
        self.assertEqual(wide["width"] * 9, wide["height"] * 16)

    def test_overlay_preserves_the_requested_color_background(self):
        image = Image.new("RGB", (320, 240), "#00ff00")
        image.paste("#173645", (38, 26, 282, 161))
        stream = io.BytesIO()
        image.save(stream, "PNG")
        self.create.return_value = ("贴片做好了。", stream.getvalue())
        item = self.chat("overlay", message="做一张城市市集贴片，使用参考图上的亮绿实底。")["item"]
        self.assertEqual(item["selling_point"], "creative")
        with Image.open(io.BytesIO(self.graphics.image(item["id"]))) as saved:
            self.assertEqual(saved.size, (320, 240))
            self.assertEqual(saved.mode, "RGB")
            self.assertEqual(saved.getpixel((0, 0)), (0, 255, 0))

    def test_either_kind_can_preserve_a_transparent_background(self):
        image = Image.new("RGBA", (320, 240))
        image.paste("#173645", (38, 26, 282, 161))
        stream = io.BytesIO()
        image.save(stream, "PNG")
        self.create.return_value = ("透明底已做好。", stream.getvalue())
        for kind in ("cover", "overlay"):
            with self.subTest(kind=kind):
                item = self.chat(kind, message="做成透明底，保留原色。")["item"]
                with Image.open(io.BytesIO(self.graphics.image(item["id"]))) as saved:
                    self.assertEqual(saved.getchannel("A").getextrema(), (0, 255))

    def test_creative_prompt_uses_the_users_brief_and_reference_without_a_brand_brief(self):
        self.create.return_value = ("可以先按参考图讨论排版。", None)
        for kind in ("cover", "overlay"):
            with self.subTest(kind=kind):
                message = "用参考图中的示例集市作为标题，使用蓝色实底。先看排版。"
                self.chat(kind, message=message, reference=reference())
                prompt, references = self.create.call_args.args
                self.assertIn(message, prompt)
                self.assertEqual(len(references), 1)
                for preset in ("预设商家", "预设地点", "夏日活动", "此前的卖点", "安全区", "#00FF00"):
                    self.assertNotIn(preset, prompt)

    def test_reference_and_discussion_carry_across_turns(self):
        self.create.return_value = ("可以用暖白搭配海蓝。", None)
        first = self.chat("overlay", message="先看参考，不出图。", reference=reference())
        self.assertEqual(first["message"], "可以用暖白搭配海蓝。")
        self.assertNotIn("item", first)
        self.assertEqual(self.graphics.list()["items"], [])
        initial = self.create.call_args.args[1][0]
        with Image.open(io.BytesIO(initial)) as image:
            self.assertEqual(image.format, "PNG")
        self.chat("overlay", conversation=first["conversation"], message="还有其他颜色吗？")
        prompt, references = self.create.call_args.args
        self.assertIn("可以用暖白搭配海蓝。", prompt)
        self.assertEqual(references, [initial])
        self.chat("overlay", conversation=first["conversation"], message="两张结合。", reference=reference())
        prompt, references = self.create.call_args.args
        self.assertIn("参考图 2", prompt)
        self.assertEqual(len(references), 2)

    def test_reveal_resolves_only_library_ids_and_opens_folder(self):
        item = self.chat()["item"]
        with patch("workbench.graphics.reveal_in_explorer") as reveal:
            self.graphics.reveal({"id": item["id"]})
            reveal.assert_called_once_with(Path(item["path"]).resolve(), select_file=True)
            reveal.reset_mock()
            self.graphics.reveal({})
            reveal.assert_called_once_with((self.root / "covers").resolve(), select_file=False)
            reveal.reset_mock()
            for data in ({"id": "../config/feishu.dpapi"}, {"path": item["path"]}, {"id": []}):
                with self.subTest(data=data), self.assertRaises(Stop):
                    self.graphics.reveal(data)
            reveal.assert_not_called()

    def test_invalid_reference_options_and_ids_do_not_write(self):
        for options in [{"reference": "data:image/png;base64,YQ=="}, {"kind": "ipad"},
                        {"engine": "unknown"}, {"engine": 123},
                        {"conversation": "0" * 32}, {"message": ""}]:
            with self.subTest(options=options), self.assertRaises(Stop):
                self.chat(**options)
        with self.assertRaises(Stop):
            self.graphics.image("../config/feishu.dpapi")
        self.assertEqual(self.graphics.list()["items"], [])
        self.create.assert_not_called()
        self.gemini_create.assert_not_called()

    def test_gemini_engine_routing_and_mid_conversation_switch(self):
        library = self.graphics.list()
        self.assertIn("engines", library)
        self.assertTrue(library["engines"]["gemini"])
        self.assertTrue(library["available"])

        first = self.chat(engine="gemini", message="用 Gemini 做一张 9:16 封面。")
        self.assertEqual(first["engine"], "gemini")
        self.assertEqual(first["message"], "Gemini 已生成。")
        self.assertEqual(self.gemini_create.call_count, 1)
        self.assertEqual(self.create.call_count, 0)

        second = self.chat(conversation=first["conversation"], engine="codex", message="换 Codex 微调字号。")
        self.assertEqual(second["engine"], "codex")
        self.assertEqual(self.create.call_count, 1)
        prompt, references = self.create.call_args.args
        self.assertIn("Gemini 已生成。", prompt)
        self.assertEqual(references[0], self.graphics.image(first["item"]["id"]))
