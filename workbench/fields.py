"""登记白名单和业务校验。不把飞书表内的任意列交给模型。"""

import re
import unicodedata
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP

CHINA = timezone(timedelta(hours=8))
MANUAL_ACCOUNT_PLATFORMS = ("抖音", "快手")
PLATFORMS = ("视频号", *MANUAL_ACCOUNT_PLATFORMS)


def platform_name(text):
    if text == "微信视频号":
        return "视频号"
    return text if text in PLATFORMS else ""


class Stop(Exception):
    """可以直接展示给运营的提示。不要把外部响应或异常原文传给它。"""


def now():
    return datetime.now(CHINA)


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    aliases: tuple[str, ...] = ()
    kind: str = "text"
    required: bool = False


# 只允许登记单场的原始数据。刻意没有「有效线索」、转化率、月汇总等派生列。
FIELDS = (
    Field("platform", "直播平台", ("平台", "开播平台", "来源平台"), "platform", True),
    Field("date", "直播日期", ("日期", "开播日期"), "date", True),
    Field("account", "直播账号", ("账号", "账号名称", "直播账号名称", "视频号名称"), required=True),
    Field("host", "主播", ("主播姓名", "直播主播"), required=True),
    Field("control", "场控", ("场控人员",)),
    Field("start", "开始时间", ("开始", "开播时间", "直播开始时间"), "clock", True),
    Field("end", "结束时间", ("结束", "下播时间", "直播结束时间"), "clock"),
    Field("duration", "实际直播时长", ("实际时长", "实际直播时长(小时)"), "duration", True),
    Field("views", "场观", ("观看人数", "场观人数", "累计观看人数", "累计看播人数", "看播人数",
                        "直播间观看人数", "直播观看人数"), "count"),
    Field("peak", "最高在线人数", ("最高在线", "在线峰值", "峰值在线人数", "最高同时在线人数", "在线人数峰值"), "count"),
    Field("followers", "新增关注数", ("新增关注", "新增粉丝数", "新增粉丝", "新增关注人数"), "count"),
    Field("average", "平均在线人数", ("平均在线",), "count"),
    Field("comments", "评论次数", ("评论条数", "评论总次数"), "count"),
    Field("shares", "分享直播间人数", ("分享人数",), "count"),
    Field("watch", "人均观看时长", ("人均观看时长(秒)", "平均观看时长(秒)", "平均观看时长"), "count"),
    Field("commenters", "评论人数", ("直播评论人数",), "count"),
    Field("net_followers", "净增关注", ("净增关注数", "净增粉丝数", "净增粉丝", "粉丝净增"), "delta"),
    Field("impressions", "直播曝光次数", ("曝光次数", "直播间曝光次数"), "count"),
    Field("reach", "直播曝光人数", ("曝光人数", "直播间曝光人数"), "count"),
    Field("view_events", "观看人次", ("观看次数", "累计观看人次", "直播间观看人次", "看播人次"), "count"),
    Field("share_events", "分享次数", ("分享直播间次数",), "count"),
    Field("booked", "预约人数", (), "count"),
    Field("attended", "预约观看人数", (), "count"),
    Field("leads", "毛线索", ("毛线索数", "总线索数"), "count"),
    Field("note", "备注", ("直播备注",)),
    Field("weekday", "星期", ("星期几",), "derived"),
)
BY_KEY = {field.key: field for field in FIELDS}
EDITABLE = [field for field in FIELDS if field.key != "weekday"]
OCR_KEYS = [field.key for field in EDITABLE if field.key not in ("note", "end")]
METRICS = {field.key: field for field in FIELDS if field.kind in ("count", "delta")}
ABBREVIATED_COUNTS = {"views", "impressions", "reach"}
WAN_COUNT = re.compile(r"([0-9]{1,5}(?:\.([0-9]{1,4}))?)万(?:人|次)?")
HOURS = {
    "tenth": "小时 · 四舍五入到 1 位（历史导出格式）",
    "precise": "小时 · 最多 6 位小数（保留秒级精度）",
    "clock": "文本 · 时:分:秒",
}


def field_specs():
    return [asdict(field) for field in EDITABLE]


def clean_text(key, value):
    if value is None:
        return ""
    if not isinstance(value, (str, int)) or isinstance(value, bool):
        raise Stop("请检查「" + BY_KEY[key].label + "」的内容。")
    text = str(value).strip()
    if len(text) > (160 if key == "note" else 64):
        raise Stop("「" + BY_KEY[key].label + "」过长，请只填本场数据。")
    normalized = unicodedata.normalize("NFKC", text)
    if key == "platform" and text:
        if not platform_name(text):
            raise Stop("请选择视频号、抖音或快手。")
        return platform_name(text)
    if BY_KEY[key].kind == "delta" and re.fullmatch(r"[+-]?[0-9]{1,9}", normalized):
        return str(int(normalized))
    if re.search(r"[\x00-\x1f\x7f]|^[=+\-@]", normalized):
        raise Stop("不接受公式、控制符或多行输入，请只填直播数据。")
    compact = re.sub(r"[\s()\-]", "", normalized)
    if re.search(r"1[3-9][0-9]{9}|微信[号:]|wxid_|客户姓名|手机号码", compact, re.I):
        raise Stop("请移除客户姓名和联系方式，只保留场次数据。")
    return normalized if BY_KEY[key].kind != "text" else text


def clean_draft(values, *, preserve_end=False):
    if not isinstance(values, dict) or values.keys() - BY_KEY.keys():
        raise Stop("表单字段不正确，请刷新页面。")
    row = {f.key: clean_text(f.key, values.get(f.key)) for f in EDITABLE
           if f.key != "end" or preserve_end}
    if not preserve_end:
        row["end"] = ""
        try:
            hour, minute, second = map(int, clock(row["start"]).split(":"))
            start = datetime(2000, 1, 1, hour, minute, second)
            end = start + timedelta(seconds=duration_seconds(row["duration"]))
            row["end"] = end.strftime("%H:%M:%S")
        except Stop:
            # 草稿可暂存，完整性和格式在预检时提示。
            pass
    return row


def clock(text):
    match = re.fullmatch(r"(\d{1,2}):([0-5]\d)(?::([0-5]\d))?", text)
    if not match or int(match[1]) > 23:
        raise Stop("起止时间用 24 小时制，例如 09:00 或 09:00:10。")
    return f"{int(match[1]):02}:{int(match[2]):02}:{int(match[3] or 0):02}"


def abbreviated_count(key, text):
    if key not in ABBREVIATED_COUNTS:
        return None
    value = re.sub(r"\s", "", unicodedata.normalize("NFKC", text))
    match = WAN_COUNT.fullmatch(value)
    if not match:
        return None
    digits = len(match[2] or "")
    return match[1] + "万", int(Decimal(match[1]) * 10000), 10 ** (4 - digits)


def duration_seconds(text):
    """时长没有隐含单位。纯数字一律是小时，绝不从开播和下播钟点补算。"""
    text = text.strip()
    match = re.fullmatch(r"(\d{1,2}):([0-5]\d)(?::([0-5]\d))?", text)
    if match:
        seconds = int(match[1]) * 3600 + int(match[2]) * 60 + int(match[3] or 0)
    elif re.fullmatch(r"\d{1,2}(?:\.\d{1,6})?(?:小时|h)?", text):
        seconds = round(Decimal(text.removesuffix("小时").removesuffix("h")) * 3600)
    else:
        parts = re.fullmatch(r"(?:(\d{1,2})小?时)?(?:(\d{1,3})分(?:钟)?)?(?:(\d{1,5})秒)?", text)
        if not parts or not text:
            raise Stop("实际直播时长请填时:分:秒（如 03:52:06）或小时数（如 3.5）。")
        seconds = int(parts[1] or 0) * 3600 + int(parts[2] or 0) * 60 + int(parts[3] or 0)
    if not 0 < seconds <= 86400:
        raise Stop("实际直播时长需要大于 0 且不超过 24 小时。")
    return seconds


def duration_value(text, mode):
    seconds = duration_seconds(text)
    if mode == "clock":
        return f"{seconds // 3600:02}:{seconds // 60 % 60:02}:{seconds % 60:02}"
    if mode not in HOURS:
        raise Stop("请先确认原表的实际直播时长格式。")
    precision = Decimal("0.1" if mode == "tenth" else "0.000001")
    hours = (Decimal(seconds) / 3600).quantize(precision, rounding=ROUND_HALF_UP)
    if not hours:
        raise Stop("按当前精度会把本场时长记为 0，请在飞书设置中调整精度。")
    return str(hours) if mode == "tenth" else format(hours.normalize(), "f")


def times(row):
    start = datetime.fromisoformat(row["date"] + "T" + row["start"]).replace(tzinfo=CHINA)
    end = datetime.fromisoformat(row["date"] + "T" + row["end"]).replace(tzinfo=CHINA)
    if end < start or (end == start and row["duration"] == "24:00:00"):
        end += timedelta(days=1)
    return start, end


def _require_complete(row):
    missing = [f.label for f in EDITABLE if f.required and not row[f.key]]
    if missing:
        raise Stop("请补齐：" + "、".join(missing) + "。")


def lookup_row(values, *, preserve_end=False):
    """只用于查重。截图没显示主播和下播时刻，也可以先发现已有场次。"""
    row = clean_draft(values, preserve_end=preserve_end)
    if not all(row[k] for k in ("platform", "date", "account", "start")):
        _require_complete(row)
    try:
        day = date.fromisoformat(row["date"])
    except ValueError:
        raise Stop("日期请填完整的年、月、日。") from None
    if not date(2000, 1, 1) <= day <= now().date():
        raise Stop("请核对开播日期，不能登记未来的场次。")
    row["date"] = day.isoformat()
    row["weekday"] = "星期" + "一二三四五六日"[day.weekday()]
    row["start"] = clock(row["start"])
    return row


def normalize(values, *, preserve_end=False):
    row = lookup_row(values, preserve_end=preserve_end)
    _require_complete(row)
    row["duration"] = duration_value(row["duration"], "clock")
    row["end"] = clock(row["end"])
    start, end = times(row)
    if end > now() + timedelta(minutes=2):
        raise Stop("下播时间晚于现在，请核对开播日期、时间和直播时长。")
    for key, field in METRICS.items():
        value = row[key]
        if not value:
            continue
        abbreviation = abbreviated_count(key, value)
        if abbreviation:
            row[key] = str(abbreviation[1])
            continue
        if field.kind == "delta" and re.fullmatch(r"-?[0-9]{1,9}", value):
            continue
        if not re.fullmatch(r"(?:[0-9]{1,9}|[0-9]{1,3}(?:,[0-9]{3}){1,2})", value):
            raise Stop(f"「{field.label}」请填准确的整数，不确定可留空。")
        row[key] = str(int(value.replace(",", "")))
    return row


def excluded_reason(row):
    if "【不计工时】" in (row.get("note") or ""):
        return "已标记不计工时"
    return ""


def identity(day, account, start):
    # 一人多场、多号切播都允许。平台起始时间通常只展示到分钟。
    account = re.sub(r"\s", "", unicodedata.normalize("NFKC", account)).casefold()
    return day, account, start[:5]
