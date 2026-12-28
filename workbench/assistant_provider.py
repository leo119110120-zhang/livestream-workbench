"""工作台模型接口。默认使用本机 Codex，也可加载受信任的本地适配器。"""

import os
from collections.abc import Sequence
from importlib import import_module
from pathlib import Path
from typing import Literal, Protocol

from . import graphics_agent, recognition, review_agent, schedule_agent, scriptwriting_agent
from .fields import OCR_KEYS, Stop, clean_draft


PROVIDER_ENV = "WORKBENCH_ASSISTANT_PROVIDER"
Capability = Literal["recognition", "schedule", "scriptwriting", "graphics", "review", "review_image", "review_chat",
                     "knowledge", "knowledge_images"]
NO_MULTI_IMAGE_KNOWLEDGE = "所选智能助手暂不支持同时整理多张截图，请上传单张或导入文字。"
_OPERATIONS = {
    "recognition": "recognize",
    "schedule": "interpret_schedule",
    "scriptwriting": "generate_script",
    "graphics": "creative_turn",
    "review": "generate_review",
    "review_image": "generate_review_with_screenshot",
    "review_chat": "review_chat",
    "knowledge": "suggest_knowledge",
    "knowledge_images": "suggest_knowledge_with_images",
}


class AssistantProvider(Protocol):
    """本地适配器约定。凭据和连接由适配器在服务器进程中管理。"""

    def available(self, capability: Capability) -> bool:
        """只检查本机配置，状态页调用时无需请求模型。"""
        ...

    def recognize(self, image: bytes, jobs: Path) -> tuple[dict[str, str], list[str]]:
        """接收脱敏 PNG，返回工作台字段及需要人工复核的字段键。"""
        ...

    def interpret_schedule(self, context: dict, message: str, history: list[dict]) -> dict:
        """返回 kind、message、changes，由工作台校验并保存排班。"""
        ...

    def generate_script(self, brief: dict) -> dict[str, str]:
        """接收 format、duration、brief，返回 title、text。"""
        ...

    def creative_turn(self, prompt: str, references: Sequence[bytes] = ()) -> tuple[str, bytes | None]:
        """接收文字及参考 PNG，返回回复文字和可选的静态 PNG。"""
        ...

    def generate_review(self, brief: dict) -> dict:
        """接收脱敏直播材料，返回 summary、findings 和 next_steps。"""
        ...

    def generate_review_with_screenshot(self, brief: dict, screenshot: bytes) -> dict:
        """可选能力。接收同场的脱敏直播材料和处理后的 PNG，返回相同格式的复盘。"""
        ...

    def review_chat(self, brief: dict) -> dict:
        """可选能力。根据当前报告和最近六轮对话回答问题，返回 reply。"""
        ...

    def suggest_knowledge(self, brief: dict, image: bytes | None) -> dict:
        """可选能力，整理待确认的业务资料。"""
        ...

    def suggest_knowledge_with_images(self, brief: dict, images: Sequence[bytes]) -> dict:
        """可选能力，按顺序读取全部脱敏 PNG，一次整理为同格式草稿。冲突或不清楚的日期与报价记入 warnings。"""
        ...


class CodexAssistantProvider:
    """使用工作台现有的 Codex 登录和各能力的调用流程。"""

    def available(self, capability: Capability) -> bool:
        return capability in _OPERATIONS and bool(recognition.codex_command())

    def recognize(self, image, jobs):
        return recognition.recognize(image, jobs)

    def interpret_schedule(self, context, message, history):
        return schedule_agent.interpret_schedule(context, message, history)

    def generate_script(self, brief):
        return scriptwriting_agent.generate_script(brief)

    def creative_turn(self, prompt, references=()):
        return graphics_agent.creative_turn(prompt, references)

    def generate_review(self, brief):
        return review_agent.generate_review(brief)

    def generate_review_with_screenshot(self, brief, screenshot):
        return review_agent.generate_review(brief, screenshot=screenshot)

    def review_chat(self, brief):
        return review_agent.review_chat(brief)

    def suggest_knowledge(self, brief, image):
        return review_agent.suggest_knowledge(brief, image)

    def suggest_knowledge_with_images(self, brief, images):
        return review_agent.suggest_knowledge_with_images(brief, images)


class _LocalAssistantProvider:
    """统一处理替换接口的可用性、错误和返回值。"""

    def __init__(self, provider: AssistantProvider):
        self._provider = provider

    def available(self, capability: Capability) -> bool:
        try:
            method = _OPERATIONS.get(capability)
            return bool(method and callable(getattr(self._provider, method, None))
                        and self._provider.available(capability) is True)
        except Exception:
            return False

    def _call(self, capability, *args, unavailable="所选模型接口暂时无法提供此能力，请检查本机配置。"):
        if not self.available(capability):
            raise Stop(unavailable)
        try:
            return getattr(self._provider, _OPERATIONS[capability])(*args)
        except Exception:
            raise Stop("所选模型接口调用失败，请检查本机配置或稍后重试。") from None

    def recognize(self, image, jobs):
        result = self._call("recognition", image, jobs)
        if not isinstance(result, tuple) or len(result) != 2:
            raise Stop("模型接口未返回可用的识别结果。")
        values, uncertain = result
        if not isinstance(values, dict) or not isinstance(uncertain, list):
            raise Stop("模型接口未返回可用的识别结果。")
        row = clean_draft({key: values[key] for key in OCR_KEYS if key in values})
        needs_review = [key for key in OCR_KEYS if key in uncertain]
        if row["platform"] != "视频号":
            row["account"] = ""
            needs_review = [key for key in needs_review if key != "account"]
        if not any(row[key] for key in OCR_KEYS if key != "platform"):
            raise Stop("没有读出有效数据，请换一张更清晰的单场截图。")
        return row, needs_review

    def interpret_schedule(self, context, message, history):
        proposal = self._call("schedule", context, message, history)
        return schedule_agent._validate_result(context, proposal)

    def generate_script(self, brief):
        draft = self._call("scriptwriting", brief)
        if not isinstance(draft, dict) or draft.keys() != {"title", "text"}:
            raise Stop("模型接口未返回可用的话术。")
        if any(not isinstance(value, str) or not value.strip() for value in draft.values()):
            raise Stop("模型接口未返回可用的话术。")
        return draft

    def creative_turn(self, prompt, references=()):
        result = self._call("graphics", prompt, references)
        if not isinstance(result, tuple) or len(result) != 2:
            raise Stop("模型接口未返回可用的配图回复。")
        reply, png = result
        if not isinstance(reply, str) or (png is not None and not isinstance(png, bytes)):
            raise Stop("模型接口未返回可用的配图回复。")
        return reply, png

    def generate_review(self, brief):
        return self._call("review", brief)

    def generate_review_with_screenshot(self, brief, screenshot):
        return self._call("review_image", brief, screenshot)

    def review_chat(self, brief):
        return self._call("review_chat", brief)

    def suggest_knowledge(self, brief, image):
        return self._call("knowledge", brief, image)

    def suggest_knowledge_with_images(self, brief, images):
        return self._call("knowledge_images", brief, images, unavailable=NO_MULTI_IMAGE_KNOWLEDGE)


def load_assistant_provider() -> AssistantProvider:
    """选择默认实现，或加载环境变量指定的无参数 Python 适配器类。"""
    selection = os.environ.get(PROVIDER_ENV, "").strip()
    if selection in ("", "codex"):
        return CodexAssistantProvider()

    module_name, sep, class_name = selection.partition(":")
    if not sep or not class_name.isidentifier() or not all(part.isidentifier() for part in module_name.split(".")):
        raise Stop(f"请在本机用 {PROVIDER_ENV} 指定模型接口，格式为 Python模块:类名。")
    try:
        provider_class = getattr(import_module(module_name), class_name)
        if not isinstance(provider_class, type):
            raise TypeError("provider must be a class")
        provider = provider_class()
        methods = ("available", *(operation for capability, operation in _OPERATIONS.items()
                                  if capability not in ("review", "review_image", "review_chat", "knowledge", "knowledge_images")))
        if not all(callable(getattr(provider, method, None)) for method in methods):
            raise TypeError("missing provider methods")
    except Exception:
        raise Stop("无法加载所选模型接口，请检查本机模块、适配器方法和启动配置。") from None
    return _LocalAssistantProvider(provider)
