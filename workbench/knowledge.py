"""本机业务资料，确认后追加版本，按直播日选用。"""

import json
import re
import unicodedata
from datetime import date
from threading import Lock
from uuid import uuid4

from .fields import Stop, now
from .local import write_json
from .materials import content, read_image
from .recognition import MAX_BYTES as MAX_IMAGE_BYTES
from .schedule_voice import voice_available

CATEGORIES = ("产品资料", "价格政策", "营销活动", "接待政策", "直播规范", "常见问题")
MAX_NOTICE_IMAGES = 10
MAX_OFFERS = 100
MAX_BODY = 10000
MAX_ORIGINAL_IMAGE_BYTES = 36 * 1024 * 1024
MAX_CLEAN_IMAGE_BYTES = 96 * 1024 * 1024
# Base64 expands raw bytes by one third, with independent padding per attachment.
MAX_KNOWLEDGE_REQUEST = 4 * ((MAX_ORIGINAL_IMAGE_BYTES + 2) // 3 + MAX_NOTICE_IMAGES) + 1024 * 1024
DEFAULTS = (
    ("rooms", "产品资料", "产品信息待补充", "请补充产品名称、规格、适用场景及限制。缺少资料时请勿编造卖点。"),
    ("rates", "价格政策", "报价核对", "只使用已确认且在生效期内的报价。未登记时不报价格。"),
    ("campaign", "营销活动", "活动信息核对", "确认活动条件、开始和结束时间后再介绍优惠。"),
    ("service", "接待政策", "服务范围待核实", "介绍服务前确认提供条件。没有依据时不做承诺。"),
    ("rules", "直播规范", "内容核对", "如实说明产品，不虚构效果、评价或库存，不公开个人联系方式。"),
    ("questions", "常见问题", "问答准备", "先了解需求，再根据已确认的资料回答。待核实的内容应明确说明。"),
)
_LOCK = Lock()


def seeds():
    return [dict(id=key, category=category, title=title, body=body, version=1, start="", end="",
                 updated="", retired=False, offers=[])
            for key, category, title, body in DEFAULTS]


def day(value):
    try:
        parsed = date.fromisoformat(value)
        if parsed.year >= 2000 and parsed.isoformat() == value:
            return value
    except (TypeError, ValueError):
        pass
    raise Stop("请填写有效的日期。")


def _fields(data, *, proposal=False):
    if not isinstance(data, dict) or data.get("category") not in CATEGORIES:
        raise Stop("请核对资料分类。")
    title = content(data.get("title"), 52, "资料标题")
    body = content(data.get("body"), MAX_BODY, "业务内容")
    if "\n" in title:
        raise Stop("标题请使用单行文字。")
    start = "" if proposal and not data.get("start") else day(data.get("start"))
    end = day(data["end"]) if data.get("end") else ""
    if end and end < start:
        raise Stop("结束日不能早于生效日。")
    values = data.get("offers", [])
    if not isinstance(values, list) or len(values) > MAX_OFFERS:
        raise Stop(f"每条资料最多维护 {MAX_OFFERS} 个套餐。")
    offers = []
    for obj in values:
        if not isinstance(obj, dict) or not re.fullmatch(r"[1-9]\d{0,6}", str(obj.get("amount")), re.ASCII):
            raise Stop("请用正整数填写允许口播的总价，单位为元。")
        label = content(obj.get("label"), 80, "人数、时长及适用条件")
        if "\n" in label or any(x["label"] == label for x in offers):
            raise Stop("套餐条件请使用单行文字，同一条件只保留一个价格。")
        offers.append({"label": label, "amount": str(obj["amount"])})
    return dict(category=data["category"], title=title, body=body, start=start, end=end, offers=offers)


def _offer_key(label):
    return re.sub(r"\s", "", unicodedata.normalize("NFKC", label))


def _proposal_prices(rows, warn):
    """只整理明确的总价，冲突或不完整的一项不影响其余套餐。"""
    if not isinstance(rows, list):
        warn("未取得可核对的套餐列表，已保留正文。")
        return []
    prices = {}
    excluded = set()
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict) or not isinstance(row.get("label"), str):
            warn(f"第 {index} 条报价缺少适用条件，未列入口播。")
            continue
        label = " ".join(row["label"].split())
        if not label or len(label) > 80:
            warn(f"第 {index} 条报价的适用条件为空或过长，未列入口播。")
            continue
        label = content(label, 80, "套餐条件")
        amount = unicodedata.normalize("NFKC", str(row.get("amount", ""))).strip()
        match = re.fullmatch(r"¥?\s*([1-9](?:[0-9]{0,6}|[0-9]{0,2}(?:,[0-9]{3}){1,2}))(?:\.0{1,2})?\s*元?", amount)
        value = match[1].replace(",", "") if match else ""
        key = _offer_key(label)
        if not value or len(value) > 7:
            excluded.add(key)
            warn(f"「{label}」未读到明确的整数总价，暂不口播。")
        elif key in prices and prices[key]["amount"] != value:
            excluded.add(key)
            warn(f"「{label}」同时出现 {prices[key]['amount']} 元和 {value} 元，已从口播报价中移除。")
        else:
            prices[key] = dict(label=label, amount=value)
    result = [item for key, item in prices.items() if key not in excluded]
    if len(result) > MAX_OFFERS:
        warn(f"共 {len(result)} 项报价，超过 {MAX_OFFERS} 项。请按活动拆分整理，避免漏价。")
        return []
    return result


def _proposal(raw, reference_date):
    """先保留已识别结果，只提示确实需要判断的项目。手动保存仍走严格校验。"""
    if not isinstance(raw, dict):
        raise Stop("助手没有返回可用的资料。截图已保留，请重新整理。")
    warnings = []
    def warn(text):
        if text and text not in warnings:
            warnings.append(text)
    offers = _proposal_prices(raw.get("offers", []), warn)
    title = raw.get("title")
    title = " ".join(title.split()) if isinstance(title, str) else ""
    category = raw.get("category")
    if category not in CATEGORIES:
        category = "价格政策" if offers else "产品资料"
        warn(f"未明确分类，暂归入「{category}」。")
    body = content(raw.get("body"), MAX_BODY, "助手整理的业务内容", optional=True)
    if not body and not offers:
        raise Stop("没有读到清晰的业务内容或报价。请换清晰原图或补充一句说明后重试。")
    if not title:
        title = (body.splitlines()[0] if body else category + " · " + reference_date)
    if len(title) > 52:
        title = title[:51].strip() + "…"
    if not body:
        body = f"共 {len(offers)} 项套餐，适用条件与总价见下方报价。"
    check = raw.get("date_check", "")
    uncertain = {s for s in ("start","end") if check in (s,"both")}
    dates = {}
    for key in ("start","end"):
        value = raw.get(key)
        if value:
            try:
                value = day(value)
            except Stop:
                uncertain.add(key)
        dates[key] = value if value and key not in uncertain else ""
    start, end = dates["start"], dates["end"]
    if end and end < (start or reference_date):
        if start:
            start = end = ""
            uncertain.update(("start","end"))
        else:
            uncertain.add("start")
    supplied = raw.get("warnings", [])
    if isinstance(supplied, list):
        for message in supplied[:30]:
            if isinstance(message, str):
                warn(content(message[:560], 560, "待核实内容", optional=True))
    result = _fields(dict(title=title,category=category,body=body,offers=offers,start=start,end=end),proposal=True)
    result["warnings"] = warnings
    if uncertain:
        result["uncertain_dates"] = sorted(uncertain)
    elif not start and check == "clear":
        # 这是资料可供工作台引用的起点，不据此推断活动开始日。
        result["start"] = reference_date
        result["start_defaulted"] = True
    return result


def active(records, at):
    chosen = {}
    for item in records:
        old = chosen.get(item["id"])
        if item["start"] <= at and (not old or (item["start"], item["version"]) > (old["start"], old["version"])):
            chosen[item["id"]] = item
    return [x for x in chosen.values() if not x["retired"] and (not x["end"] or at <= x["end"])]


def context_for(records, at):
    selected = active(records, day(at))
    return {"date": at, "items": [
        {key: row[key] for key in ("category", "title", "body", "version", "start", "end", "offers","start_defaulted") if key in row}
        for row in selected],
        "offers": [offer for row in selected for offer in row["offers"]],
        "custom": any(row["updated"] and row["start"] <= at for row in records)}


def _image_inputs(data):
    image, images = data.get("image"), data.get("images")
    if image is not None and not isinstance(image, str):
        raise Stop("图片未能读取，请重新选择。")
    if images is not None and not isinstance(images, list):
        raise Stop("请以图片列表提交截图。")
    if image and images:
        raise Stop("请勿同时提交单图和多图，请重新选择截图。")
    values = images or ([image] if image else [])
    if len(values) > MAX_NOTICE_IMAGES:
        raise Stop(f"一次最多上传 {MAX_NOTICE_IMAGES} 张截图。")

    total = 0
    for index, value in enumerate(values, 1):
        if not isinstance(value, str) or not value or len(value) % 4:
            raise Stop(f"第 {index} 张图片未能读取，请重新选择。")
        padding = 2 if value.endswith("==") else int(value.endswith("="))
        size = len(value) // 4 * 3 - padding
        if size > MAX_IMAGE_BYTES:
            raise Stop(f"第 {index} 张截图超过单张 12 MiB，请缩小后再上传。")
        total += size
    if total > MAX_ORIGINAL_IMAGE_BYTES:
        raise Stop("截图原文件合计超过 36 MiB，请减少图片或缩小后再上传。")
    return values


def _clean_images(values):
    images = []
    total = 0
    for index, value in enumerate(values, 1):
        try:
            picture = read_image(value)
        except Stop as error:
            raise Stop(f"第 {index} 张截图。{error}") from None
        total += len(picture)
        if total > MAX_CLEAN_IMAGE_BYTES:
            raise Stop("处理后截图合计过大，请裁剪截图或减少图片后再试。")
        images.append(picture)
    return tuple(images)


class Knowledge:
    def __init__(self, store, assistant=None):
        self.path = store.root / "knowledge" / "versions.json"
        self.assistant = assistant
        self.extracting = Lock()

    def _read(self):
        if not self.path.exists():
            return seeds()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, list) or not data:
                raise ValueError()
            for row in data:
                if not isinstance(row, dict) or not row.keys() >= {
                    "id", "version", "category", "title", "body", "start", "end", "offers", "updated", "retired"
                }:
                    raise ValueError()
                _fields(row, proposal=not row["updated"])
            return data
        except (OSError, ValueError, TypeError, Stop):
            raise Stop("无法读取知识库，已保留原文件。请检查本机 knowledge/versions.json。") from None

    def context(self, at):
        return context_for(self._read(), at)

    def list(self, data):
        records = self._read()
        at = day(data.get("date") or now().date().isoformat())
        versions = {x["id"]: x for x in records}
        return {"entries": list(versions.values()), "versions": records, "active": active(records, at),
                "date": at, "categories": CATEGORIES, "today": now().date().isoformat(),
                "available": bool(self.assistant and self.assistant.available("knowledge")),
                "voice": voice_available()}

    def save(self, data):
        if data.get("confirmed") is not True:
            raise Stop("请先核对内容及生效日，再确认发布。")
        fields = _fields(data)
        identity = data.get("id", "")
        if not isinstance(identity, str):
            raise Stop("请选择要更新的资料。")
        with _LOCK:
            records = self._read()
            last = next((x for x in reversed(records) if x["id"] == identity), None)
            if identity and (not last or last["version"] != data.get("version")):
                raise Stop("资料版本已变化，请刷新后再编辑。")
            if any(r["id"] != identity and r["title"] == fields["title"] for r in records):
                raise Stop("同名资料已存在，请在原资料上更新版本。")
            item = {**fields, "id": identity or uuid4().hex, "version": last["version"] + 1 if last else 1,
                    "updated": now().isoformat(timespec="seconds"), "retired": data.get("retired") is True}
            if data.get("start_defaulted") is True and not item["retired"]:
                item["start_defaulted"] = True
            if item["retired"] and not last:
                raise Stop("只能停用已有资料。")
            records.append(item)
            # Also check scheduled versions which might conflict with the new rule later.
            for at in {r["start"] for r in records if r["start"] >= fields["start"]}:
                snapshot = context_for(records, at)
                amounts = {}
                for option in snapshot["offers"]:
                    name = _offer_key(option["label"])
                    if amounts.setdefault(name, option["amount"]) != option["amount"]:
                        raise Stop(f"{at} 的「{name}」有不同总价，请更新原条目或区分活动条件。")
                if len(json.dumps(snapshot, ensure_ascii=False)) > 48000:
                    raise Stop("同日生效的资料过多，请精简长文本或停用旧条目。")
            try:
                write_json(self.path, records)
            except OSError:
                raise Stop("未能保存，请检查本机知识库目录。") from None
            return {"item": item}

    def suggest(self, data):
        if data.get("privacy_checked") is not True:
            raise Stop("请先确认已移除客户信息。")
        note = content(data.get("text"), 60_000, "通知", optional=True)
        values = _image_inputs(data)
        if not note and not values:
            raise Stop("请先粘贴通知、导入文件或选择截图。")
        at = day(data.get("date") or now().date().isoformat())
        if not self.extracting.acquire(blocking=False):
            raise Stop("正在整理上一份资料，请稍候。")
        try:
            brief = {"reference_date": at, "notice": note, "current": self.context(at),
                     "editing": content(data.get("editing"), 52, "待更新标题", optional=True)}
            if len(values) > 1:
                suggest = getattr(self.assistant, "suggest_knowledge_with_images", None)
                if not callable(suggest):
                    raise Stop("所选智能助手暂不支持同时整理多张截图，请上传单张或导入文字。")
                draft = suggest(brief, _clean_images(values))
            else:
                image = _clean_images(values)[0] if values else None
                draft = self.assistant.suggest_knowledge(brief, image)
            return {"draft": _proposal(draft, at)}
        finally:
            self.extracting.release()
