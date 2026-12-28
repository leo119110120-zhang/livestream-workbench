import unittest
from pathlib import Path
from unittest.mock import patch

from workbench.assistant_provider import PROVIDER_ENV, load_assistant_provider
from workbench.fields import Stop


BRIEF = {"format": "opening", "duration": 30, "brief": "示例开场"}
SCRIPT = {"title": "示例开场", "text": "大家好，欢迎来了解今天的主题。"}
PRIVATE_DIAGNOSTIC = "test-only-provider-marker"
REVIEW_BRIEF = {"date": "2015-12-13", "host": "测试主播", "text": "欢迎大家进直播间。"}
REVIEW = {"summary": "复核了欢迎话术。", "findings": [], "next_steps": []}


class FixtureProvider:
    def available(self, capability):
        return True

    def recognize(self, image, jobs):
        return {"platform": "抖音", "account": "请手填", "views": "99", "note": "不进入草稿"}, ["duration", "other"]

    def interpret_schedule(self, context, message, history):
        return {"kind": "info", "message": message, "changes": []}

    def generate_script(self, brief):
        return {"title": brief["brief"], "text": "本地替换接口生成的话术。"}

    def creative_turn(self, prompt, references=()):
        return f"{prompt}，参考图 {len(references)} 张。", None


class UnavailableProvider(FixtureProvider):
    def available(self, capability):
        return capability != "scriptwriting"


class TextReviewProvider(FixtureProvider):
    def generate_review(self, brief):
        return REVIEW


class ImageReviewProvider(TextReviewProvider):
    def generate_review_with_screenshot(self, brief, screenshot):
        if brief != REVIEW_BRIEF or screenshot != b"fixture screenshot PNG":
            raise ValueError("unexpected inputs")
        return {**REVIEW, "summary": "同时复核了话术和截图。"}


class DisabledImageReviewProvider(ImageReviewProvider):
    def available(self, capability):
        return capability != "review_image"


class KnowledgeProvider(FixtureProvider):
    def suggest_knowledge(self, brief, image):
        return {"title": brief["title"], "image": image}


class MultiImageKnowledgeProvider(KnowledgeProvider):
    def suggest_knowledge_with_images(self, brief, images):
        return {"title": brief["title"], "images": list(images)}


class FailingProvider(FixtureProvider):
    def generate_script(self, brief):
        raise RuntimeError(PRIVATE_DIAGNOSTIC)


class InvalidOutputProvider(FixtureProvider):
    def creative_turn(self, prompt, references=()):
        return {"message": prompt, "image": "不是 PNG 字节"}


class StartupFailure:
    def __init__(self):
        raise RuntimeError(PRIVATE_DIAGNOSTIC)


class IncompleteProvider:
    def available(self, capability):
        return True


class TestAssistantProvider(unittest.TestCase):
    def test_default_and_explicit_codex_delegate_to_existing_implementation(self):
        for selection in ("", "codex"):
            with self.subTest(selection=selection), \
                 patch.dict("os.environ", {PROVIDER_ENV: selection}), \
                 patch("workbench.recognition.codex_command", return_value=["fixture-cli"]), \
                 patch("workbench.scriptwriting_agent.generate_script", return_value=SCRIPT) as generate:
                provider = load_assistant_provider()
                self.assertTrue(provider.available("scriptwriting"))
                self.assertEqual(provider.generate_script(BRIEF), SCRIPT)
                generate.assert_called_once_with(BRIEF)

    def test_local_adapter_routes_each_model_capability(self):
        with patch.dict("os.environ", {PROVIDER_ENV: f"{__name__}:FixtureProvider"}):
            provider = load_assistant_provider()
        values, uncertain = provider.recognize(b"redacted fixture", Path("fixture-jobs"))
        self.assertEqual((values["platform"], values["views"], values["account"], values["note"]),
                         ("抖音", "99", "", ""))
        self.assertEqual(uncertain, ["duration"])
        self.assertEqual(provider.interpret_schedule({}, "查看排班", []),
                         {"kind": "info", "message": "查看排班", "changes": []})
        self.assertEqual(provider.generate_script(BRIEF), {"title": "示例开场", "text": "本地替换接口生成的话术。"})
        self.assertEqual(provider.creative_turn("分析配色", (b"reference",)), ("分析配色，参考图 1 张。", None))

    def test_unavailable_adapter_capability_does_not_try_codex(self):
        with patch.dict("os.environ", {PROVIDER_ENV: f"{__name__}:UnavailableProvider"}), \
             patch("workbench.scriptwriting_agent.generate_script") as default:
            provider = load_assistant_provider()
            self.assertTrue(provider.available("graphics"))
            self.assertFalse(provider.available("scriptwriting"))
            with self.assertRaisesRegex(Stop, "暂时无法提供"):
                provider.generate_script(BRIEF)
            default.assert_not_called()

    def test_review_screenshot_is_optional_for_existing_adapters(self):
        for class_name in ("TextReviewProvider", "DisabledImageReviewProvider"):
            with self.subTest(adapter=class_name), \
                 patch.dict("os.environ", {PROVIDER_ENV: f"{__name__}:{class_name}"}):
                provider = load_assistant_provider()
                self.assertTrue(provider.available("review"))
                self.assertFalse(provider.available("review_image"))
                self.assertEqual(provider.generate_review(REVIEW_BRIEF), REVIEW)
                self.assertTrue(callable(getattr(provider, "generate_review_with_screenshot", None)))
                with self.assertRaisesRegex(Stop, "暂时无法提供"):
                    provider.generate_review_with_screenshot(REVIEW_BRIEF, b"fixture screenshot PNG")

    def test_image_capable_adapter_receives_brief_and_screenshot(self):
        with patch.dict("os.environ", {PROVIDER_ENV: f"{__name__}:ImageReviewProvider"}):
            provider = load_assistant_provider()
            self.assertTrue(provider.available("review_image"))
            result = provider.generate_review_with_screenshot(REVIEW_BRIEF, b"fixture screenshot PNG")
            self.assertEqual(result["summary"], "同时复核了话术和截图。")

    def test_provider_failure_neither_exposes_diagnostics_nor_tries_codex(self):
        with patch.dict("os.environ", {PROVIDER_ENV: f"{__name__}:FailingProvider"}), \
             patch("workbench.scriptwriting_agent.generate_script") as default:
            provider = load_assistant_provider()
            with self.assertRaisesRegex(Stop, "调用失败") as error:
                provider.generate_script(BRIEF)
            self.assertNotIn(PRIVATE_DIAGNOSTIC, str(error.exception))
            default.assert_not_called()

    def test_invalid_configurations_fail_instead_of_selecting_the_default(self):
        selections = (
            "invalid/module:Provider",
            f"{__name__}:MissingClass",
            f"{__name__}:BRIEF",
            f"{__name__}:IncompleteProvider",
            f"{__name__}:StartupFailure",
        )
        for selection in selections:
            with self.subTest(selection=selection), patch.dict("os.environ", {PROVIDER_ENV: selection}):
                with self.assertRaises(Stop) as error:
                    load_assistant_provider()
                self.assertNotIn(PRIVATE_DIAGNOSTIC, str(error.exception))

    def test_adapter_output_is_validated_before_returning(self):
        with patch.dict("os.environ", {PROVIDER_ENV: f"{__name__}:InvalidOutputProvider"}):
            provider = load_assistant_provider()
        with self.assertRaisesRegex(Stop, "配图回复"):
            provider.creative_turn("分析配色")

    def test_multi_image_knowledge_is_optional_and_keeps_the_legacy_adapter(self):
        brief = {"title": "活动通知"}
        images = (b"first clean screenshot", b"second clean screenshot")
        with patch.dict("os.environ", {PROVIDER_ENV: f"{__name__}:KnowledgeProvider"}):
            provider = load_assistant_provider()
        self.assertTrue(provider.available("knowledge"))
        self.assertFalse(provider.available("knowledge_images"))
        self.assertEqual(provider.suggest_knowledge(brief, images[0]), {**brief, "image": images[0]})
        with self.assertRaisesRegex(Stop, "多张"):
            provider.suggest_knowledge_with_images(brief, images)

        with patch.dict("os.environ", {PROVIDER_ENV: f"{__name__}:MultiImageKnowledgeProvider"}):
            provider = load_assistant_provider()
        self.assertTrue(provider.available("knowledge_images"))
        self.assertEqual(provider.suggest_knowledge_with_images(brief, images), {**brief, "images": list(images)})
