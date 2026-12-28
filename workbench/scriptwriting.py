"""本机生成、校验和保存可编辑的直播话术。"""

import re
import secrets
import threading
import unicodedata
from datetime import datetime

from .assistant_provider import load_assistant_provider
from .fields import CHINA, Stop, now
from .knowledge import Knowledge
from .local import atomic_write


FORMATS = ("opening", "product", "objection", "loop", "custom")
DURATIONS = (30, 60, 180, 300)
MAX_TITLE = 72
MAX_DRAFT = 10_000
SCRIPT_ID = re.compile(r"20[0-9]{2}-[0-9]{2}-[0-9]{2}_[0-9]{6}-[\w-]{1,28}-[a-f0-9]{12}")
AMOUNT = (r"(?:[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]+)?|[0-9]+(?:\.[0-9]+)?[万千]?"
          r"|[零〇一二两三四五六七八九十百千万亿点几多]+)")
MONEY = re.compile(
    rf"[¥￥](?P<prefixed>{AMOUNT})|(?P<suffixed>{AMOUNT})(?:人民币)?(?P<unit>元|块钱|块(?=$|[，,。.!！、;；:：?？]))"
)
BARE_QUOTE = re.compile(
    rf"(?:总价|套餐价|到手价|直播间价|售价|只要|仅需|一共|共计|每位|每人)"
    rf"(?:是|为|[：:])?(?P<amount>{AMOUNT})(?=$|[，,。.!！、;；?？])"
)
CONTACT_DIGITS = re.compile(r"(?:[0-9零〇一二三四五六七八九幺][-–—]*){11,}")
CONTACT_PREFIX = re.compile(r"前(?:[2-6二三四五六]|几)位(?:数)?(?:是|为|写成|开头为|[:：])[0-9零〇一二三四五六七八九幺]{2,}")


def _clean_text(value, maximum, label, *, multiline=True):
    if not isinstance(value, str) or not value.strip():
        raise Stop(f"请填写{label}。")
    text = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(text) > maximum:
        raise Stop(f"{label}最多 {maximum} 个字符。")
    if re.search(r"[\x00-\x08\x0b-\x1f\x7f]", text) or (not multiline and "\n" in text):
        raise Stop(f"请移除{label}里的换行或无效字符。")
    digits = re.sub(r"[\s\-–—]", "", unicodedata.normalize("NFKC", text))
    if CONTACT_DIGITS.search(digits) or CONTACT_PREFIX.search(digits) or re.search(r"wxid_|客户姓名|手机号码", digits, re.I):
        raise Stop(f"请先移除{label}里的客户姓名和联系方式。")
    return text


def _check_wording(title, text, offers):
    compact = re.sub(r"\s+", "", unicodedata.normalize("NFKC", title + "\n" + text))
    if re.search(r"微信|电话|号码|私信|回拨|绿泡泡", compact):
        raise Stop("话术中有停用的联络词。讲清价值后，可请有意向的观众按当天贴片找管家核实日期和总价，再接回展示。")
    by_amount = {}
    for offer in offers:
        by_amount.setdefault(offer["amount"], []).append(offer["label"])
    amounts = [match["amount"] for match in BARE_QUOTE.finditer(compact)]
    for match in MONEY.finditer(compact):
        amount = match["prefixed"] or match["suffixed"]
        before = compact[max(0, match.start() - 8):match.start()]
        price_context = re.search(r"(?:价|只要|便宜|仅需|每人|每位|一共|共计|再加|优惠|打折)[：:]?$", before)
        if not match["prefixed"] and not price_context and (
            amount in ("多", "几") or (match["unit"] == "块" and amount == "一")
        ):
            continue
        amounts.append(amount)
    for raw_amount in amounts:
        amount = re.sub(r"\.0+$", "", raw_amount.replace(",", ""))
        if amount not in by_amount:
            raise Stop("话术中有其他报价。请查看业务知识库中生效的套餐总价。")
        price = re.escape(raw_amount)
        if re.search(rf"(?:人均|每人|每位|单人|一人|一位)(?:半个月|住|30天|一个月|一共|共|总价|只要|需要|是|为|付|约|仅|人民币|[:¥￥])*{price}"
                     rf"|{price}(?:元|块钱)?(?:/|每)(?:人|位)", compact):
            raise Stop("套餐按总价介绍，请核实人数和时长。")
        labels = by_amount[amount]
        if all(re.search(r"两[人位名]|双人|2[人位]|二人", label) for label in labels):
            if not re.search(r"两个人|两口子|双人|两[人位名]|2[人位]|二人", compact):
                raise Stop("请在话术中明确套餐按两人总价报价。")
        for phrase in (r"半个月|15天|十五天", r"30天|三十天|一个月", r"三天两晚|3天2晚"):
            if (not any(re.search(phrase, label) for label in labels)
                    and re.search(rf"(?:{phrase})[^，,。.!！、;；：:]{{0,12}}{price}(?!\d)", compact)):
                raise Stop("套餐时长与报价不符。请按知识库中适用的套餐介绍。")
    if re.search(r"今天不定就没了|再不定就涨价|错过就没了|过了今天就涨价|只剩[0-9零一二两三四五六七八九十几]+[套间个]|"
                 r"保证有房|肯定有房|随到随住|保证回电|(?:再送|多送|赠送|赠住|下单送|购买送|额外送)[0-9一二两三四五六七八九十]+[晚天顿份次]", compact):
        raise Stop("请去掉未经核实的赠送、剩余名额、涨价催促或房源与回电承诺。")
    if re.search(r"(?:超过|满)?(?:[0-9]{2}|七十[五八]|八十)(?:周)?岁(?:以上|以下)?(?:的)?(?:一律)?不接待|"
                 r"(?:不接待|拒接待)(?:超过|满)?(?:[0-9]{2}|七十[五八]|八十)(?:周)?岁|"
                 r"(?:入住|报名|预订|接待|参加).{0,5}(?:仅限|只限|须满|必须|年龄要在)[0-9零〇一二两三四五六七八九十至到~–—\-]{2,}(?:周)?岁|"
                 r"(?:必须|仅限|只限)(?:夫妻|夫妇|两口子)(?:同行|一起入住)|(?:无|有)效线索", compact):
        raise Stop("年龄、健康和同行等具体入住条件请交管家核实。避免在口播中判定线索。")
    if re.search(r"治愈.{0,8}(?:失眠|疾病|病症|高血压|焦虑症)|包治|医疗旅游|一对一护理|五星级", compact):
        raise Stop("请核对产品描述，并移除未经核实的星级、疗效或护理承诺。")


def _document(title, text, offers):
    title = _clean_text(title, MAX_TITLE, "标题", multiline=False)
    text = _clean_text(text, MAX_DRAFT, "话术正文")
    _check_wording(title, text, offers)
    return {"title": title, "text": text}


class ScriptWriting:
    def __init__(self, store, assistant=None):
        self.knowledge = Knowledge(store)
        self.directory = store.root / "scripts"
        self.assistant = assistant if assistant is not None else load_assistant_provider()
        self.generating = threading.Lock()

    def _read(self, path):
        if path.is_symlink() or not path.is_file():
            raise Stop("这份话术不存在，请刷新本机话术列表。")
        try:
            with path.open(encoding="utf-8") as file:
                content = file.read(MAX_DRAFT + MAX_TITLE + 16)
            heading, separator, text = content.partition("\n\n")
            if not heading.startswith("# ") or not separator or not text.strip():
                raise Stop("这份话术的 Markdown 格式无法读取，请查看本机文件。")
            updated = datetime.fromtimestamp(path.stat().st_mtime, CHINA).isoformat(timespec="seconds")
        except (OSError, UnicodeError):
            raise Stop("无法读取本机话术，请检查文件是否可访问。") from None
        return {"id": path.stem, "title": heading[2:], "updated": updated, "path": str(path),
                "text": text.rstrip("\n")}

    def list(self, data):
        paths = sorted(
            (path for path in self.directory.glob("*.md") if SCRIPT_ID.fullmatch(path.stem)),
            reverse=True,
        )
        items = []
        for path in paths:
            try:
                item = self._read(path)
            except Stop:
                continue
            item.pop("text")
            items.append(item)
            if len(items) == 50:
                break
        return {"items": items, "available": self.assistant.available("scriptwriting")}

    def generate(self, data):
        format_name, duration = data.get("format"), data.get("duration")
        if format_name not in FORMATS or type(duration) is not int or duration not in DURATIONS:
            raise Stop("请选择有效的稿件类型和口播时长。")
        brief = _clean_text(data.get("brief"), 1200, "本场要点")
        if not self.generating.acquire(blocking=False):
            raise Stop("正在生成上一份话术，请稍后再试。")
        try:
            rules = self.knowledge.context(now().date().isoformat())
            payload = {"format": format_name, "duration": duration, "brief": brief}
            if rules["custom"]:
                payload["knowledge"] = rules
            result = self.assistant.generate_script(payload)
            return _document(result["title"], result["text"], rules["offers"])
        finally:
            self.generating.release()

    def save(self, data):
        draft = _document(data.get("title"), data.get("text"), self.knowledge.context(now().date().isoformat())["offers"])
        slug = re.sub(r"[^\w-]+", "-", draft["title"]).strip("-_")[:28] or "直播话术"
        name = f"{now():%Y-%m-%d_%H%M%S}-{slug}-{secrets.token_hex(6)}.md"
        path = self.directory / name
        try:
            atomic_write(path, f"# {draft['title']}\n\n{draft['text']}\n".encode("utf-8"))
        except OSError:
            raise Stop("话术未能保存，请检查本机目录的写入权限。") from None
        item = self._read(path)
        item.pop("text")
        return {"item": item}

    def open(self, data):
        identifier = data.get("id")
        if not isinstance(identifier, str) or not SCRIPT_ID.fullmatch(identifier):
            raise Stop("请选择列表里的一份本机话术。")
        return {"item": self._read(self.directory / (identifier + ".md"))}
