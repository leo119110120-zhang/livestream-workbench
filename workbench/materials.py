"""直播素材进出模型时使用同一套隐私检查。"""

import re
import unicodedata
import base64

from .fields import Stop
from .recognition import image_only


PHONE = re.compile(r"(?<![0-9])(?:\+?86[ .-]?)?1[3-9](?:[ .-]?[0-9]){9}(?![0-9])")
SPOKEN_PHONE = re.compile(r"[一幺][三四五六七八九](?:[ ·-]?[零〇一二三四五六七八九幺]){9}")
CONTACT = re.compile(
    r"\bwxid_[a-z0-9_]+|(?:客户姓名|微信号|手机号码|手机号)[\t ]*(?:[:：]|是|为|叫)[\t ]*"
    r"(?!已隐去|已删除|已脱敏|已省略)"
    r"(?:[a-z0-9_+][a-z0-9_+.-]*|[\u3400-\u9fff]{2,6}(?=$|[\s，。；、,;]))", re.IGNORECASE,
)
UNSUPPORTED_TEXT = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def content(value, limit, label, *, optional=False):
    if optional and value in (None, ""):
        return ""
    if not isinstance(value, str) or (not optional and not value.strip()):
        raise Stop(f"请填写{label}。")
    text = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(text) > limit:
        raise Stop(f"{label}最多 {limit:,} 字。")
    if UNSUPPORTED_TEXT.search(text):
        raise Stop(f"请移除{label}里的无效字符。")
    normalized = unicodedata.normalize("NFKC", text)
    if PHONE.search(normalized) or SPOKEN_PHONE.search(normalized) or CONTACT.search(normalized):
        raise Stop(f"请先移除{label}里的客户姓名和联系方式。")
    return text

def read_image(value):
    if not isinstance(value, str) or len(value) > 17 * 1024 * 1024:
        raise Stop("请使用不超过 12 MB 的 PNG、JPEG 或 WebP 图片。")
    try:
        return image_only(base64.b64decode(value, validate=True))
    except ValueError:
        raise Stop("图片未能读取，请重新选择。") from None
