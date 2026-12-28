"""封面和直播贴片的创作对话与本地 PNG 版本。"""

import base64
import binascii
import io
import json
import os
import re
import tempfile
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import date
from fractions import Fraction
from pathlib import Path
from threading import Lock
from uuid import uuid4

from PIL import Image, ImageOps

from . import graphics_gemini
from .assistant_provider import load_assistant_provider
from .fields import Stop, now
from .local import reveal_in_explorer
from .recognition import MAX_PIXELS

MAX_REQUEST = 3 * 1024 * 1024
MAX_REFERENCE = 2 * 1024 * 1024
MAX_PNG = MAX_PIXELS * 4 + 1024 * 1024
SUFFIXES = {"cover": "", "overlay": "-贴片", "ipad": "-iPad"}
ARCHIVE_LABELS = {
    "suite": "产品", "service": "服务", "activities": "活动", "meals": "场景", "creative": "创作",
}
ARCHIVE_KEYS = {label: key for key, label in ARCHIVE_LABELS.items()}
SUFFIX_KEYS = {suffix: kind for kind, suffix in SUFFIXES.items()}
DATE_PATTERN = r"\d{4}-\d{2}-\d{2}"
VERSION_PATTERN = r"[1-9][0-9]{0,8}"
FILE_PATTERN = re.compile(
    rf"({DATE_PATTERN})-({'|'.join(ARCHIVE_KEYS)})(-贴片|-iPad)?-v({VERSION_PATTERN})\.png", re.ASCII,
)
ID_PATTERN = re.compile(
    rf"({DATE_PATTERN})-({'|'.join(SUFFIXES)})-({'|'.join(ARCHIVE_LABELS)})-v({VERSION_PATTERN})", re.ASCII,
)
REFERENCE_PREFIX = re.compile(r"data:image/(?:jpeg|png|webp);base64,")
CONVERSATION_ID = re.compile(r"[0-9a-f]{32}")
PIXEL_SIZE = re.compile(r"(?<![0-9.])([1-9][0-9]{0,4})\s*[xX×＊*]\s*([1-9][0-9]{0,4})(?![0-9.])")
ASPECT_RATIO = re.compile(r"([0-9]{1,4}(?:\.[0-9]{1,3})?)\s*[:：∶]\s*([0-9]{1,4}(?:\.[0-9]{1,3})?)")
MAX_CONVERSATIONS = 12
MAX_MESSAGE = 1500
CHAT_INSTRUCTIONS = """根据用户的对话和参考图确定本次素材的内容、文案、风格、构图、尺寸和背景。参考图和上一版成图按本轮要求使用。修改时结合对话里的已有约定，以最新要求为准。
最后用 JSON 返回 message 和 size。message 写本轮回复。size 用用户确定的像素尺寸（如 "1080×1920"）或比例（如 "9:16"）。用户希望重新自由确定尺寸时填 "auto"，其余填 null。"""
ARTWORK_TYPES = {"cover": "直播封面", "overlay": "直播贴片"}
ENGINES = ("codex", "gemini")
DEFAULT_ENGINE = "codex"


@dataclass
class Conversation:
    kind: str
    history: list = field(default_factory=list)
    references: list[bytes] = field(default_factory=list)
    last_image: str | None = None
    size: tuple[int, int] | None = None


def _decode(raw):
    try:
        with Image.open(io.BytesIO(raw), formats=["PNG", "JPEG", "WEBP"]) as source:
            if source.width * source.height > MAX_PIXELS or getattr(source, "is_animated", False):
                raise Stop("请使用一张静态图片，像素总数不超过 1800 万。")
            has_alpha = "A" in source.getbands() or "transparency" in source.info
            photo = ImageOps.exif_transpose(source).convert("RGBA" if has_alpha else "RGB")
            photo.info.clear()
            return photo
    except (Image.DecompressionBombError, OSError, ValueError, SyntaxError):
        raise Stop("图片无法解码，请使用清晰的 JPG、PNG 或 WebP。") from None


def _reference(value):
    if not isinstance(value, str) or len(value) > MAX_REQUEST:
        raise Stop("参考照片太大，请换一张较小的图片。")
    prefix = REFERENCE_PREFIX.match(value)
    if not prefix:
        raise Stop("请上传 JPG、PNG 或 WebP 照片。")
    try:
        raw = base64.b64decode(value[prefix.end():], validate=True)
    except (binascii.Error, ValueError):
        raise Stop("参考照片上传不完整，请重新选择。") from None
    if len(raw) > MAX_REFERENCE:
        raise Stop("参考照片太大，请换一张较小的图片。")
    photo = _decode(raw)
    photo.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
    while True:
        buffer = io.BytesIO()
        photo.save(buffer, "PNG")
        if buffer.tell() <= MAX_REFERENCE:
            return buffer.getvalue()
        photo.thumbnail((max(1, photo.width * 4 // 5), max(1, photo.height * 4 // 5)), Image.Resampling.LANCZOS)


def _prompt(conversation, message, image_roles, pixels):
    context = {
        "用户选择的素材类型": ARTWORK_TYPES[conversation.kind],
        "对话记录": conversation.history,
        "随本轮发送的图片顺序": image_roles,
        "上一版实际像素尺寸": conversation.size,
        "本轮唯一明确像素尺寸候选": pixels,
        "用户本轮构思": message,
    }
    return CHAT_INSTRUCTIONS + "\n\n" + json.dumps(context, ensure_ascii=False)


def _answer(reply):
    reply = reply.strip()
    if reply.startswith("```json\n") and reply.endswith("```"):
        reply = reply.removeprefix("```json\n").removesuffix("```").strip()
    try:
        data = json.loads(reply)
    except ValueError:
        return reply[:1600], None
    if isinstance(data, dict) and isinstance(data.get("message"), str):
        return data["message"].strip()[:1600], data.get("size")
    return reply[:1600], None


def _requested_size(photo, layout, pixels, previous):
    if pixels:
        width, height = pixels
    elif isinstance(layout, str) and layout.strip().lower() == "auto":
        return photo.size
    elif isinstance(layout, str) and (match := PIXEL_SIZE.fullmatch(layout.strip())):
        width, height = map(int, match.groups())
    elif isinstance(layout, str) and (match := ASPECT_RATIO.fullmatch(layout.strip())):
        horizontal, vertical = map(Fraction, match.groups())
        if not horizontal or not vertical:
            raise Stop("宽高比的两边都要大于零。")
        ratio = horizontal / vertical
        multiple = max(1, min(photo.width // ratio.numerator, photo.height // ratio.denominator))
        width, height = ratio.numerator * multiple, ratio.denominator * multiple
    else:
        return previous or photo.size
    if width * height > MAX_PIXELS:
        raise Stop("所需尺寸超过单张图片 1800 万像素的处理上限，请使用同样比例的较小尺寸。")
    return width, height


def _artwork(raw, layout, pixels, previous):
    photo = _decode(raw)
    size = _requested_size(photo, layout, pixels, previous)
    if photo.size == size:
        return photo
    if photo.mode == "RGBA" and photo.getchannel("A").getextrema()[0] < 255:
        return ImageOps.pad(photo, size, method=Image.Resampling.LANCZOS, color=(0, 0, 0, 0))
    return ImageOps.fit(photo, size, method=Image.Resampling.LANCZOS)


def _file_name(day, kind, point, version):
    return f"{day}-{ARCHIVE_LABELS[point]}{SUFFIXES[kind]}-v{version}.png"


def _item(path, key, size):
    day, kind, point, version = key
    return {"id": f"{day}-{kind}-{point}-v{version}", "kind": kind, "selling_point": point,
            "date": day, "version": int(version), "width": size[0], "height": size[1], "path": str(path)}


class Graphics:
    def __init__(self, store, create=None, assistant=None, *, gemini_create=None, gemini_available=None):
        self.directory = store.root / "covers"
        self.assistant = assistant if assistant is not None else load_assistant_provider()
        self.create = create if create is not None else self.assistant.creative_turn
        self.gemini_create = gemini_create if gemini_create is not None else graphics_gemini.creative_turn
        self._gemini_available = (
            gemini_available if gemini_available is not None
            else ((lambda: True) if gemini_create is not None else graphics_gemini.available)
        )
        self.lock = Lock()
        self.conversations = OrderedDict()

    def _engine_status(self):
        return {
            "codex": bool(self.assistant.available("graphics")),
            "gemini": bool(self._gemini_available()),
        }

    def list(self):
        items = []
        for path in self._covers_path().glob("*.png"):
            match = FILE_PATTERN.fullmatch(path.name)
            if not match or path.is_symlink():
                continue
            day, label, suffix, version = match.groups()
            if not self._valid_day(day):
                continue
            try:
                info = path.stat()
                if info.st_size > MAX_PNG:
                    continue
                with Image.open(path, formats=["PNG"]) as image:
                    size = image.size
            except (Image.DecompressionBombError, OSError, ValueError, SyntaxError):
                continue
            item = _item(path, (day, SUFFIX_KEYS[suffix or ""], ARCHIVE_KEYS[label], version), size)
            items.append((info.st_mtime_ns, item))
        items.sort(key=lambda entry: (entry[0], entry[1]["version"], entry[1]["id"]), reverse=True)
        engines = self._engine_status()
        return {"available": any(engines.values()), "engines": engines, "items": [item for _, item in items]}

    def _covers_path(self):
        path = self.directory.parent.resolve() / self.directory.name
        if path.resolve() != path:
            raise Stop("素材目录位置无效。")
        return path

    def _image_path(self, identifier):
        match = ID_PATTERN.fullmatch(identifier) if isinstance(identifier, str) else None
        if not match or not self._valid_day(match[1]):
            raise Stop("素材编号无效。")
        path = self._covers_path() / _file_name(*match.groups())
        if path.resolve() != path or not path.is_file():
            raise Stop("找不到这张素材，请刷新素材版本。")
        return path

    def image(self, identifier):
        try:
            with self._image_path(identifier).open("rb") as source:
                payload = source.read(MAX_PNG + 1)
            if not payload.startswith(b"\x89PNG\r\n\x1a\n") or len(payload) > MAX_PNG:
                raise Stop("这张素材已损坏或超过图片大小限制。")
            return payload
        except OSError:
            raise Stop("当前无法读取这张素材，请检查本机文件。") from None

    def reveal(self, data):
        if set(data) - {"id"}:
            raise Stop("只能打开本机素材库中的文件或文件夹。")
        select_file = "id" in data
        try:
            if select_file:
                path = self._image_path(data["id"])
            else:
                path = self._covers_path()
                path.mkdir(parents=True, exist_ok=True)
            reveal_in_explorer(path, select_file=select_file)
        except OSError:
            raise Stop("无法打开本机素材目录，请检查文件位置。") from None
        return {"opened": True}

    @staticmethod
    def _valid_day(day):
        try:
            date.fromisoformat(day)
        except ValueError:
            return False
        return True

    def chat(self, data):
        kind = data.get("kind")
        engine = data.get("engine")
        if engine is None:
            engine = DEFAULT_ENGINE
        message = data.get("message")
        identifier = data.get("conversation")
        if not isinstance(kind, str) or kind not in ARTWORK_TYPES:
            raise Stop("请选择直播封面或直播贴片。")
        if not isinstance(engine, str) or engine not in ENGINES:
            raise Stop("请选择 Codex 或 Gemini 生图引擎。")
        if not isinstance(message, str) or not 0 < len(message.strip()) <= MAX_MESSAGE:
            raise Stop("请写一句构思或修改意见，最多 1500 字。")
        if identifier is not None and (not isinstance(identifier, str) or not CONVERSATION_ID.fullmatch(identifier)):
            raise Stop("对话编号无效，请新建对话。")
        supplied = data.get("reference")
        if not self.lock.acquire(blocking=False):
            raise Stop("智能助手正在处理另一条消息，完成后可继续。")
        try:
            return self._chat(kind, engine, identifier, message.strip(), supplied)
        finally:
            self.lock.release()

    def _chat(self, kind, engine, identifier, message, supplied):
        if identifier is None:
            identifier = uuid4().hex
            conversation = Conversation(kind)
        else:
            conversation = self.conversations.get(identifier)
            if conversation is None or conversation.kind != kind:
                raise Stop("这段对话已结束，请点「新对话」后重试。")
        references = conversation.references
        if supplied is not None:
            references = [*references, _reference(supplied)][-2:]
        photos = []
        roles = []
        if conversation.last_image:
            photos.append(self.image(conversation.last_image))
            roles.append("本对话上一版成图，可按意见修改")
        for index, reference in enumerate(references, 1):
            photos.append(reference)
            origin = "本轮上传" if supplied is not None and index == len(references) else "之前上传"
            roles.append(f"参考图 {index}（{origin}）")
        candidates = {tuple(map(int, match.groups())) for match in PIXEL_SIZE.finditer(message)}
        pixels = next(iter(candidates)) if len(candidates) == 1 else None
        creator = self.gemini_create if engine == "gemini" else self.create
        reply, raw = creator(_prompt(conversation, message, roles, pixels), photos)
        reply, layout = _answer(reply)
        result = {"conversation": identifier, "engine": engine, "message": reply or "已生成一版，可在预览中查看。"}
        if raw is not None:
            artwork = _artwork(raw, layout, pixels if layout != "auto" else None, conversation.size)
            item = self._save(artwork, kind)
            result["item"] = item
            conversation.last_image = item["id"]
            conversation.size = artwork.size
        elif not reply:
            raise Stop("智能助手没有返回文字或图片，请重试。")
        conversation.references = references
        conversation.history = [*conversation.history, {"用户": message, "Agent": result["message"]}][-6:]
        self.conversations[identifier] = conversation
        self.conversations.move_to_end(identifier)
        if len(self.conversations) > MAX_CONVERSATIONS:
            self.conversations.popitem(last=False)
        return result

    def _save(self, image, kind):
        day = now().date().isoformat()
        point = "creative"
        try:
            directory = self._covers_path()
            directory.mkdir(parents=True, exist_ok=True)
            prefix = _file_name(day, kind, point, "").removesuffix(".png")
            previous = [int(match[4]) for path in directory.glob(prefix + "*.png")
                        if (match := FILE_PATTERN.fullmatch(path.name))]
            version = max(previous, default=0) + 1
            handle, name = tempfile.mkstemp(dir=directory)
            temp = Path(name)
            try:
                with os.fdopen(handle, "wb") as target:
                    image.save(target, format="PNG")
                    target.flush()
                    os.fsync(target.fileno())
                while version <= 999_999_999:
                    path = directory / _file_name(day, kind, point, version)
                    try:
                        # Windows rename 和 POSIX link 都只发布到空闲文件名。
                        if os.name == "nt":
                            temp.rename(path)
                        else:
                            os.link(temp, path)
                    except FileExistsError:
                        version += 1
                        continue
                    return _item(path, (day, kind, point, version), image.size)
                raise Stop("当天的版本编号已用完。")
            finally:
                temp.unlink(missing_ok=True)
        except OSError:
            raise Stop("无法保存素材，请检查 covers 文件夹和剩余磁盘空间。") from None
