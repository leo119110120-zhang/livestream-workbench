"""长逐字稿按原文顺序切段。时间戳只提供可核对的定位，不能据此推算发言占比。"""

import re
import unicodedata
from bisect import bisect_right

from .fields import Stop, duration_seconds

MAX_SOURCE = 1_000_000
PART_SIZE = 32_000
# 只容忍字幕尾部的少量录制误差，不整体平移字幕或延长实播。
TAIL_TOLERANCE_SECONDS = 15
# SRT/VTT、行首 [hh:mm:ss-hh:mm:ss]、单点时间、转写常用的「主播 01:23:45」及分秒格式。
_STAMP = r"(?:\d{1,2}:[0-5]\d:[0-5]\d|[0-5]?\d:[0-5]\d)(?:[.,]\d{1,3})?"
CUE = re.compile(rf"(?m)^[ \t]*(?:(?:说话人|主播|发言人)[ \t]*\d*[：: \t]*|[\u4e00-\u9fff]{{1,8}}[ \t]+)?"
                 rf"[\[【（(]?(?P<start>{_STAMP})(?![\d:])"
                 rf"(?:[ \t]*(?:-->|[-–—])[ \t]*(?P<end>{_STAMP})(?![\d:]))?[\]】）)]?[ \t]*")


def hms(seconds):
    return f"{seconds // 3600:02}:{seconds // 60 % 60:02}:{seconds % 60:02}"


def seconds(value):
    total = 0
    for part in re.split(r"[.,]", value)[0].split(":"):
        total = total * 60 + int(part)
    return total


def cues(text):
    return [(m.start(), seconds(m["start"]), seconds(m["end"] or m["start"])) for m in CUE.finditer(text)]


def timeline(text, duration="", offset=None):
    marks = cues(text)
    if not marks:
        return "未找到行首时间戳，无法核对覆盖时长或与曲线逐段对齐。"
    start, end = marks[0][1], max(m[2] for m in marks)
    items = [f"时间戳 {hms(start)} 至 {hms(end)}（{len(marks):,} 处）"]
    if any(a > b for _, a, b in marks) or any(x[1] > y[1] for x, y in zip(marks, marks[1:])):
        return " · ".join(items + ["时间倒退或重新计时，请检查文件顺序，无法对齐整场曲线。"])
    gaps = [(x[2], y[1]) for x, y in zip(marks, marks[1:]) if y[1] - x[2] >= 300]
    if gaps:
        left, right = max(gaps, key=lambda pair: pair[1] - pair[0])
        items.append(f"{len(gaps)} 处时间戳间隔至少 5 分钟，最长 {hms(left)} 至 {hms(right)}，请核查有无缺段")
    try:
        length = duration_seconds(duration) if duration else 0
    except Stop:
        length = 0
    last = end + (offset or 0)
    if length:
        items.append("实播 " + hms(length))
        if last > length + TAIL_TOLERANCE_SECONDS or start + (offset or 0) >= length:
            items.append("时间戳超过实播时长，请核对时间起点，无法对齐曲线")
        else:
            if start + (offset or 0) > 60:
                items.append("开头可能未覆盖")
            if last + 60 < length:
                items.append("按相对时间估算，尾段可能未覆盖 " + hms(length-last))
    if offset is None:
        items.append("未确认计时起点，仅作原稿定位")
    else:
        items.append("零点对应开播后 " + hms(offset))
    return " · ".join(items) + "。"


def split_text(text):
    if len(text) <= PART_SIZE:
        return [text]
    points = [x[0] for x in cues(text)]
    pieces = []
    pos = 0
    while len(text) - pos > PART_SIZE:
        limit = pos + PART_SIZE
        low = pos + PART_SIZE // 2
        index = bisect_right(points, limit)
        if index and points[index - 1] >= low:
            end = points[index - 1]
        else:
            end = text.rfind("\n", low, limit) + 1
            if not end:
                end = max(text.rfind(ch, low, limit) for ch in "。！？") + 1 or limit
        pieces.append(text[pos:end])
        pos = end
    pieces.append(text[pos:])
    return pieces


def compact(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))


class Evidence:
    """一次建索引，逐句从原稿校验和定位。重复原话不假定唯一时间。"""

    def __init__(self, text):
        marks = cues(text)
        self.parts = []
        self.offsets = []
        self.timestamps = []
        previous = total = 0
        for pos, start, _ in marks:
            piece = compact(text[previous:pos])
            self.parts.append(piece)
            total += len(piece)
            self.offsets.append(total)
            self.timestamps.append(start)
            previous = pos
        self.body = "".join(self.parts) + compact(text[previous:])

    def locate(self, quote):
        wanted = compact(quote)
        index = self.body.find(wanted)
        if not wanted or index < 0:
            return None
        which = bisect_right(self.offsets, index)-1
        if which < 0:
            return ""
        first = "首次 " if self.body.find(wanted, index + len(wanted)) >= 0 else ""
        return first + hms(self.timestamps[which])
