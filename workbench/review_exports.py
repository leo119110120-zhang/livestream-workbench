"""仅解析本机视频号导出。复盘使用选中场次的白名单统计，原始文件不进报告。"""

import csv
import hashlib
import io
import json
import re
import threading
import unicodedata
from collections import Counter, OrderedDict
from copy import deepcopy
from datetime import datetime

from .columns import digest
from .fields import METRICS, Stop, clock, duration_seconds
from .local import reveal_in_explorer
from .lead_rules import WINDOW_SECONDS
from .review_insights import band_label
from . import review_details
from .transcripts import hms, seconds

MAX_SIZE = 4 * 1024 * 1024
# 混合导入目录可放汇总、三种明细与其他文件。先按文件名缩小范围，再核对文件内容。
MIXED_EXPORT = re.compile(
    r"(?P<account>.+)_(?P<day>20\d{6})_(?P<time>\d{4})"
    r"(?:_(?P<detail>分时趋势|引流短视频明细|引流短视频|观众画像))?"
    r"(?:\s*\(\d+\))?\.(?P<ext>csv|json)", re.I)
TIMESTAMP = re.compile(r"(20\d\d)[年/-](\d{1,2})[月/-](\d{1,2})日?[ T]+(\d{1,2}:\d\d(?::\d\d)?)")
COUNTS = {name: field.label for key, field in METRICS.items() if key != "leads"
          for name in (field.label, *field.aliases)}
COUNTS.update({"观众总数":"场观", "观众人数":"场观", "平均观看":"人均观看时长"})
for name in ("点赞次数", "点赞人数", "进房人数", "离开人数", "预约进房", "短视频引流人数", "短视频引流人次", "引流短视频数", "新增粉丝团"):
    COUNTS[name] = name
COUNTS.update({"引流短视频人数":"短视频引流人数", "引流短视频人次":"短视频引流人次"})
RATES = {"直播有效进房率", "评论率", "点赞率", "粉丝占比", "分享率"}
BASELINES = {"较近7天中位数_" + k for k in ("直播有效进房率","人均观看时长","评论率","点赞率")}
SEGMENTS = {
    "channels": ("渠道", set("推荐 直播推荐 关注 朋友 朋友推荐 分享 其他 搜索 微信搜一搜 搜一搜 公众号 视频号主页 个人主页 短视频 引流短视频 直播预约 预约 公域 私域 直播广场 附近 微信群 聊天 朋友圈 自然流量 广告流量 加热流量".split())),
    "audience": ("画像", set(("男 女 粉丝 非粉丝 未知 其他 北京 天津 上海 重庆 河北 山西 辽宁 吉林 黑龙江 江苏 浙江 安徽 福建 江西 山东 "
                        "河南 湖北 湖南 广东 海南 四川 贵州 云南 陕西 甘肃 青海 内蒙古 广西 西藏 宁夏 新疆 香港 澳门 台湾 海外").split())),
}


def _text(value):
    return unicodedata.normalize("NFKC", str(value)).strip()


def _rate(v):
    text = _text(v)
    if re.fullmatch(r"\d{1,3}(?:\.\d{1,4})?%", text) and float(text[:-1]) <= 100:
        return text


def _number(name, value):
    v = _text(value)
    if name == "人均观看时长" and re.search("[时分秒:]", v):
        if v in ("0秒", "0分0秒", "00:00:00"):
            return 0
        try:
            if re.fullmatch(r"\d{1,2}:\d{2}", v):
                return None  # 分秒与时分无法区分
            return duration_seconds(v)
        except Stop:
            return None
    if name == "净增关注" and re.fullmatch(r"[+-]?\d{1,9}", v):
        return int(v)
    if re.fullmatch(r"(?:\d{1,9}|\d{1,3}(?:,\d{3}){1,2})", v):
        n = int(v.replace(",", ""))
        if name != "人均观看时长" or n <= 86400:
            return n


def _metrics(fields, source):
    if not isinstance(fields, dict):
        raise ValueError
    out = {}
    for key, value in fields.items():
        key = _text(key)
        if key == "有效进房率":
            key = "直播有效进房率"
        name = COUNTS.get(key)
        if name:
            number = _number(name, value)
        elif key in RATES:
            name, number = key, _rate(value)
        elif key in BASELINES and re.fullmatch(r"[+-]?\d{1,6}(?:\.\d{1,4})?%", _text(value)):
            name, number = key, _text(value)
        else:
            continue
        if number is not None:
            if name in out and out[name] != number:
                raise ValueError
            out[name] = number
    for key, (group, allowed) in SEGMENTS.items():
        prefix = group + "占比_"
        values = {k[len(prefix):]:v for k,v in fields.items() if k.startswith(prefix)}
        if isinstance(source.get(key), dict):
            values.update(source[key])
        for name, value in values.items():
            if name in allowed or (key == "audience" and re.fullmatch(r"\d{1,2}(?:-\d{1,2})?岁(?:以上|以下|\+)?",name)):
                ratio = _rate(value)
                if ratio and len(out) < 90:
                    out[prefix + name] = ratio
    return out


def _csv_rows(text):
    rows = csv.reader(io.StringIO(text, newline=""), strict=True)
    header = next(rows, [])
    if header and header[0].strip() == "视频号直播历史数据":
        header = next(rows, [])
    rename = {"开播时间":"直播开始时间","实际直播时长":"直播时长","开播时长":"直播时长",
              "场观":"观看人数","累计观看人数":"观看人数","观众总数":"观看人数",
              "账号":"直播账号","视频号名称":"直播账号","平台":"直播平台"}
    header = [rename.get(_text(col), _text(col)) for col in header]
    if not {"直播开始时间", "直播时长", "观看人数"} <= set(header) or len(header) != len(set(header)):
        raise ValueError
    for row in rows:
        if not any(row):
            continue
        if len(row) != len(header):
            raise ValueError
        values = dict(zip(header, row))
        timestr = _text(values["直播开始时间"])
        if "直播日期" in values and re.fullmatch(r"\d{1,2}:\d{2}(?::\d{2})?", timestr):
            timestr = _text(values["直播日期"]) + " " + timestr
        stamp = TIMESTAMP.fullmatch(timestr)
        if not stamp:
            raise ValueError
        day = datetime(*map(int,stamp.groups()[:3])).date().isoformat()
        yield {"account":values.get("直播账号",""), "date":day,
               "start":stamp[4], "duration":values["直播时长"], "metrics":values,
               "platform":values.get("直播平台","视频号").strip()}


def _rows(raw, kind):
    if kind == "CSV":
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeError:
            text = raw.decode("gb18030")
        yield from _csv_rows(text)
    else:
        parsed = json.loads(raw.decode("utf-8-sig"))
        for row in parsed if isinstance(parsed, list) else [parsed]:
            if not isinstance(row,dict) or not isinstance(row.get("account"),str) or not row["account"].strip():
                raise ValueError
            yield row


# 只从带时钟的反馈中保留固定分类，任何原句、账号、昵称和联系方式都不进模型。
TOPICS = {
    "费用": r"钱|价格|价位|报价|收费|费用|优惠|便宜|太贵|押金|房价|月租|预算|[0-9一二三四五六七八九十百千]+[元块]",
    "住宿餐饮": r"住|房间|包吃|房型|床|早餐|吃饭|伙食|餐|一居|两居|套房",
    "同行人数": r"[几一二三四五两俩1-9]个?人|双人|单人|同行|夫妻|老两口",
    "住期": r"(?:半|一|二|三|四|两|几|\d+)个?月|[几一二三四五六七八九十两0-9]+[天晚周]|短住|长住|住多久",
    "交通接送": r"车辆|发车|车费|接送|接站|交通|路线|出发|接人|大巴|班车|火车|高铁|坐车",
    "位置": r"位置|地址|在哪|哪里|哪儿|海边|多远|具体地方",
    "咨询报名": r"联系|报名|电话|咨询|预订|预定|预约|微信|私信",
}
COMMENT = re.compile(r"((?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d)?)\s+(.+)")


def _comments(value, tagged=False):
    for part in re.split(r"[|\r\n]+", _text(value)):
        if not part.strip():
            continue
        match = COMMENT.fullmatch(part.strip())
        if not match:
            yield "", []
            continue
        if tagged:
            labels = [k for k in TOPICS if k in match[2].split("、")]
        else:
            labels = [k for k,pattern in TOPICS.items() if re.search(pattern,match[2])]
        yield match[1], labels


def comment_tags(value):
    """导入已有文件的脱敏副本。同分钟重复评论逐条计数，格式异常只留下缺失标记。"""
    return "｜".join(stamp+" "+("、".join(labels) or "其他") if stamp else "缺时间"
                    for stamp,labels in _comments(value))


def discussion(fields, start, length, local_minutes=None, local_topics=None):
    raw = fields.get("评论原文")
    content = raw or fields.get("评论标签")
    if not isinstance(content,str) or not content.strip():
        return
    origin = seconds(clock(start))
    bins, totals = {}, Counter()
    count = timed = 0
    for stamp,labels in _comments(content, tagged=not raw):
        count += 1
        if not stamp:
            continue
        offset = (seconds(clock(stamp))-origin) % 86400
        if offset >= length:
            continue
        # 只有分钟没有秒时，跨统计段的分钟不强行分段。
        index = offset // WINDOW_SECONDS
        if len(stamp.split(":")) == 2 and (offset+59)//WINDOW_SECONDS != index:
            continue
        timed += 1
        if local_minutes is not None:
            wall = ("次日" if origin+offset>=86400 else "")+clock(stamp)[:5]
            local_minutes[wall] += 1
            if local_topics is not None:
                local_topics.setdefault(wall, Counter()).update(labels)
        entry = bins.setdefault(index, {"index":index,"count":0,"topics":Counter()})
        entry["count"] += 1
        entry["topics"].update(labels)
        totals.update(labels)
    if not count:
        return
    windows = [bins[i] for i in sorted(bins)]
    for item in windows:
        item["time"] = band_label(origin,item["index"],length)
        item["topics"] = dict(item["topics"].most_common())
    return {"count":count, "timed":timed, "topics":dict(totals.most_common()), "windows":windows}


def _match(row, day, session):
    if row.get("platform","视频号") != "视频号" or row.get("date") != day:
        return
    account = _text(row.get("account",""))
    if account and account != _text(session["account"]):
        return
    start = clock(_text(row["start"]))
    actual = clock(session["start"])
    if start[:5] != actual[:5] or (start[-2:] != "00" and actual[-2:] != "00" and start != actual):
        return
    duration = _text(row["duration"])
    if not re.search("[时分秒:]", duration) or re.fullmatch(r"\d{1,2}:\d{2}", duration):
        return
    seconds = duration_seconds(duration)
    registered = duration_seconds(session["duration"])
    metrics = _metrics(row["metrics"],row)
    views = session["metrics"].get("场观")
    same_views = views is not None and metrics.get("场观") == views
    if not metrics or (not account and ("场观" not in metrics or (views is not None and not same_views))):
        return
    # 早期飞书时长只有整分钟，仅允许同场观、同一分钟内的尾秒差。
    if seconds != registered and not (same_views and registered % 60 == 0 and 0 < seconds-registered < 60):
        return
    item = {"named":bool(account), "duration":hms(seconds), "metrics":metrics}
    excluded = review_details.legacy_fields(row["metrics"],metrics)
    if excluded:
        item["excluded"] = excluded
    # 按登记时钟与进电、逐字稿对齐，报表多出的尾秒不归入上一个时段。
    minutes = Counter()
    topics = {}
    stats = discussion(row["metrics"],actual,registered,minutes,topics)
    if stats:
        item["discussion"] = stats
        item["comment_minutes"] = dict(minutes)
        item["minute_topics"] = {k:dict(v) for k,v in topics.items() if v}
        # 只纠正旧登记把评论人数抄进次数的特定情况，其他差异保留登记值。
        people = metrics.get("评论人数")
        recorded = session["metrics"]
        item["count_verified"] = bool(
            account and same_views and people and recorded.get("评论次数")==people
            and recorded.get("评论人数",people)==people
            and stats["count"]==stats["timed"]==metrics.get("评论次数") and stats["count"]>people)
    return item


class ReviewExports:
    def __init__(self, root):
        self.directory = root / "review-data" / "视频号报表"
        self.details = self.directory.with_name("视频号明细")
        self.desktop = self.directory.with_name("混合导入")
        # 暂存手动匹配后的统计和分时数字，不留评论原文、视频或画像明细。
        self._matched = OrderedDict()
        self._match_lock = threading.Lock()

    @staticmethod
    def _readable(folder):
        return bool(folder and folder.is_dir() and not folder.is_symlink()
                    and not getattr(folder, "is_junction", lambda: False)())

    def reveal(self, data):
        folder = self.details if data.get("details") is True else self.directory
        if data.get("desktop") is True:
            folder = self.desktop
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            raise Stop("请检查工作台目录的写入权限。") from None
        if not self._readable(folder):
            raise Stop("请确认导入目录有效且不是链接。")
        reveal_in_explorer(folder, select_file=False)
        return {"ok":True}

    def _files(self):
        for root in (self.directory, self.details, self.desktop):
            if not self._readable(root):
                continue
            try:
                paths = []
                for path in root.iterdir():
                    if root == self.details and path.suffix.lower() != ".csv":
                        continue
                    if root == self.desktop:
                        label = MIXED_EXPORT.fullmatch(path.name)
                        if not label or (label["detail"] and label["ext"].lower() != "csv"):
                            continue
                    if path.suffix.lower() not in (".csv",".json") or path.is_symlink() or not path.is_file():
                        continue
                    st = path.stat()
                    paths.append((st.st_mtime_ns, path, st.st_size))
                yield from sorted(paths, reverse=True)[:300 if root in (self.details, self.desktop) else 100]
            except OSError:
                continue

    @staticmethod
    def _stamp(files):
        return digest([(mtime,str(path),size) for mtime,path,size in files])

    def changes(self, data):
        return {"revision":self._stamp(self._files())}

    @staticmethod
    def _session_key(card, session):
        return digest([card.get("session_id") or card.get("actual_key"), card["date"], session])

    def scan(self, card, session):
        result = {"items":[], "skipped":0, "preferred":[]}
        if session.get("platform") != "视频号" or not all(session.get(k) for k in ("start","account","duration")):
            return result
        seen = set()
        matched = {}
        remaining = {True:24 * 1024 * 1024, False:24 * 1024 * 1024}
        files = list(self._files())
        result["revision"] = self._stamp(files)
        result["desktop"] = self._readable(self.desktop)
        for modified, path, size in files:
            kind = path.suffix[1:].upper()
            detail = path.parent == self.details
            label = MIXED_EXPORT.fullmatch(path.name) if path.parent == self.desktop else None
            if label:
                if (_text(label["account"]) != _text(session["account"])
                        or label["day"] != card["date"].replace("-", "")
                        or label["time"] != clock(session["start"])[:5].replace(":", "")):
                    continue
                detail = bool(label["detail"])
            try:
                if detail and session.get("ambiguous_minute"):
                    result["detail_error"] = "同一账号在同一分钟有多场实播，明细无法唯一匹配。"
                    continue
                if size > min(MAX_SIZE,remaining[detail]):
                    raise ValueError
                with path.open("rb") as f:
                    raw = f.read(MAX_SIZE+1)
                remaining[detail] -= len(raw)
                if len(raw)>MAX_SIZE or remaining[detail]<0:
                    raise ValueError
                if detail:
                    item = review_details.parse(raw,session,card["date"])
                    if not item:
                        continue
                    kind = item.pop("kind")
                    if label and label["detail"].removesuffix("明细") != kind:
                        raise ValueError
                else:
                    item = None
                    for index, row in enumerate(_rows(raw,kind)):
                        if index>=10000:
                            raise ValueError
                        match = _match(row,card["date"],session)
                        if match:
                            if item:
                                raise ValueError
                            item = match
                    if item is None:
                        continue
                    if label and not item["named"]:
                        raise ValueError
                key = digest([kind,item])
                if key in seen:
                    continue
                seen.add(key)
                fingerprint = hashlib.sha256(raw).hexdigest()
                token = digest([card.get("session_id") or card.get("actual_key"), session, card["date"], fingerprint, key])
                summary = {k:v for k,v in item.items() if k not in ("preview", "comment_minutes", "minute_topics")}
                # 仅在正式生成时用这些本机数字定位异动。它们不进入助手或预览的汇总。
                if item.get("key") == "trend":
                    summary["_series"] = item["preview"]
                if "comment_minutes" in item:
                    summary["_minutes"] = item["comment_minutes"]
                    summary["_topics"] = item.pop("minute_topics")
                matched[token] = (path, fingerprint, deepcopy(dict(summary,kind=kind)))
                result["items"].append(dict(item,id=token,file_id=fingerprint,kind=kind,
                                            desktop=bool(label),
                                            filename="",
                                            updated=datetime.fromtimestamp(modified/1e9).strftime("%m-%d %H:%M")))
            except (OSError, ValueError, KeyError, TypeError, csv.Error, RecursionError, OverflowError, Stop):
                result["skipped"] += 1
        # 无账号的历史导出只作备选，不能挡住同场唯一带账号的报表。
        for kind in ("CSV","JSON",*review_details.KINDS.values()):
            named = [i for i in result["items"] if i["kind"] == kind and i["named"]]
            if len(named)==1:
                result["preferred"].append(named[0]["id"])
        key = self._session_key(card, session)
        with self._match_lock:
            self._matched[key] = matched
            self._matched.move_to_end(key)
            while len(self._matched) > 8:
                self._matched.popitem(last=False)
        return result

    def apply(self, ids, card, brief, *, preview=False):
        if ids is None or ids == []:
            return
        if not isinstance(ids,list) or len(ids)>2+len(review_details.KINDS) or not all(isinstance(x,str) for x in ids):
            raise Stop("请重新选择视频号报表。")
        session = brief.get("session",{})
        key = self._session_key(card,session)
        with self._match_lock:
            matched = self._matched.get(key, {})
        chosen = []
        # 输入逐字稿、关联线索等动作不访问文件夹。生成时仅校验已选文件。
        try:
            for token in ids:
                path, fingerprint, item = matched[token]
                if not preview:
                    if not self._readable(path.parent) or path.is_symlink() or not path.is_file():
                        raise ValueError
                    with path.open("rb") as f:
                        if hashlib.sha256(f.read(MAX_SIZE+1)).hexdigest() != fingerprint:
                            raise ValueError
                chosen.append(deepcopy(item))
            if len({x["kind"] for x in chosen}) != len(ids):
                raise ValueError
        except (KeyError, OSError, ValueError):
            raise Stop("本次匹配已失效，或报表、场次有变化，请重新匹配本机报表。") from None
        # 同一份导出可能同时在混合导入与明细目录，保持核对说明和复盘缓存顺序一致。
        chosen.sort(key=lambda item: item["kind"])
        metrics = session["metrics"]
        found = {}
        for item in chosen:
            for k,v in item["metrics"].items():
                found.setdefault(k,{})[item["kind"]] = v
        added, conflicts = {}, []
        stats = [x for x in chosen if x.get("discussion")]
        export = {"sources":sorted(item["kind"] for item in chosen), "added":added, "conflicts":conflicts}
        notices = [message for item in chosen for message in item.get("excluded",[])]
        for item in chosen:
            if "detail" in item:
                export[item["key"]] = item["detail"]
                notices.extend(item["detail"]["notes"])
        if len(stats)==1 or (stats and all(x["discussion"]==stats[0]["discussion"] for x in stats)):
            export["discussion"] = stats[0]["discussion"]
        elif stats:
            conflicts.append("两份报表的评论明细不同，本场不合并分时评论。")
        for key, values in found.items():
            registered = key in metrics
            if (key == "评论次数" and export.get("discussion") and any(x["count_verified"] for x in stats)
                    and len(set(values.values())) == 1 and len(set(found["评论人数"].values())) == 1):
                verified = export["discussion"]["count"]
                export["original_comments"] = metrics[key]
                conflicts.append(f"登记的评论次数 {metrics[key]} 与报表评论人数相同，"
                                 f"报表共 {verified} 条带时间的评论。本次复盘按 {verified} 次分析，原登记未改。")
                added[key] = verified
                continue
            if registered:
                values["登记"] = metrics[key]
            if len(set(values.values())) > 1:
                diffs = "、".join(f"{label} {v}" for label,v in values.items())
                conflicts.append(f"{key}（{diffs}）" + ("采用登记值" if registered else "待核对，未使用"))
            elif not registered:
                added[key] = next(iter(values.values()))
        videos = export.get("videos")
        if videos:
            for k,v in (("引流短视频数",videos["rows"]),("短视频引流人次",videos["visits"])):
                if k in found and any(value!=v for value in found[k].values()):
                    conflicts.append(f"{k}与明细合计不一致，排行及占比仅限本份明细。")
                    added.pop(k,None)
                elif k not in metrics:
                    added[k] = v
            if added.get("短视频引流人数")==videos["visits"]:
                added.pop("短视频引流人数")
                notices.append("明细没有去重人数，仅使用短视频引流人次。")
        audience = export.get("audience")
        if audience:
            if added.get("场观",audience["views"])!=audience["views"]:
                raise Stop("观众画像的样本量与所选报表场观不符，请核对版本。")
            for k in list(added):
                if k.startswith("画像占比_"):
                    added.pop(k)
        if notices:
            export["notes"] = list(dict.fromkeys(notices))
        metrics.update(added)
        brief["export_data"] = export
        if not preview:
            from .review_events import detect
            trend = next((dict(detail=x["detail"], preview=x["_series"]) for x in chosen if "_series" in x), None)
            if trend:
                brief["_coach_samples"] = trend["preview"]
            comments = None
            if export.get("discussion") and all(x["_minutes"] == stats[0]["_minutes"] for x in stats):
                comments = stats[0]["_minutes"]
            brief["_events"] = detect(trend, comments, start=session["start"], duration=session["duration"])
            if comments and all(x["_topics"] == stats[0]["_topics"] for x in stats):
                for event in brief["_events"]:
                    if event["kind"] != "评论集中":
                        continue
                    first = seconds(clock(event["time"].removeprefix("次日")))
                    tags = Counter()
                    for wall, labels in stats[0]["_topics"].items():
                        if (seconds(clock(wall.removeprefix("次日")))-first) % 86400 < event["span"]*60:
                            tags.update(labels)
                    if tags:
                        event["facts"] += "后段已标注" + "、".join(f"{k} {n} 条" for k,n in tags.most_common(3)) + "，标签可重叠。"
