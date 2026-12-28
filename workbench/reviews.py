"""按原话生成可编辑的直播复盘卡，并保存在本机。"""

import re
import threading
import json
from uuid import uuid4
from collections import OrderedDict
from datetime import date

from .columns import digest
from .materials import content as _content, read_image
from .knowledge import Knowledge
from .review_history import History
from .review_exports import ReviewExports
from .review_details import text as normalized_label
from .lead_sync import ReviewLeads
from .review_report import render, part_summary, MAX_MARKDOWN
from .transcripts import MAX_SOURCE, split_text
from .review_insights import align, quality, archive_blocks
from .review_moments import prepare_moments
from . import review_trials
from .fields import METRICS, Stop, clock, now
from .local import DRAFT_ID, atomic_write
from .reconciliation import RECONCILIATION_KEY


MAX_REVIEW_REQUEST = 40 * 1024 * 1024
MAX_COMPARISON = 40_000
SOURCE_TYPES = {"transcript": "直播逐字稿", "notes": "场次说明"}
SOURCE_KEYS = {label: key for key, label in SOURCE_TYPES.items()}
PICTURES = ("数据大屏", "渠道流量", "观众画像", "引流短视频", "评论记录")
HOST_NAME = r"[\u3400-\u9fffA-Za-z0-9][\u3400-\u9fffA-Za-z0-9· _-]{0,23}"
REVIEW_ID = re.compile(rf"(20[0-9]{{2}}-[0-9]{{2}}-[0-9]{{2}})-({HOST_NAME})-复盘卡(?:-v([2-9]|[1-9][0-9]+))?")


def _session(data):
    raw_day, host, source = data.get("date"), data.get("host"), data.get("source_type")
    try:
        day = date.fromisoformat(raw_day)
    except (TypeError, ValueError):
        raise Stop("请选择这场直播的日期。") from None
    if raw_day != day.isoformat() or day.year < 2000 or day > now().date():
        raise Stop("请选择今天或之前的直播日期。")
    if not isinstance(host, str) or not re.fullmatch(HOST_NAME, host.strip()):
        raise Stop("请填写正确的主播名，最多 24 字。")
    if not isinstance(source, str) or source not in SOURCE_TYPES:
        raise Stop("请选择直播逐字稿或场次说明。")
    host = host.strip()
    return {"date": raw_day, "host": host, "source_type": source, "title": f"{raw_day} · {host}直播复盘"}


def _registered_context(receipt):
    details = receipt.get("review", {})
    metrics = details.get("metrics", {})
    return {
        "platform": receipt["platform"], "start": receipt["start"],
        "account": details.get("account", ""), "duration": details.get("duration", ""),
        "metrics": {field.label: metrics[key] for key, field in METRICS.items() if key in metrics},
    }


def _actual_binding(data):
    key = data.get("actual_key")
    if key in (None, ""):
        return {}
    if not isinstance(key, str) or not RECONCILIATION_KEY.fullmatch(key):
        raise Stop("请从今日工作台或直播排班打开对应实播。")
    binding = {"actual_key": key}
    start = data.get("actual_start")
    if start:
        if not isinstance(start, str):
            raise Stop("请核对本场实播的开播时间。")
        binding["actual_start"] = clock(start)
    return binding


def _read_binding(binding):
    if binding.startswith("登记场次编号 "):
        session_id = binding.removeprefix("登记场次编号 ")
        if DRAFT_ID.fullmatch(session_id):
            return {"session_id": session_id}
    if binding.startswith("实播场次编号 "):
        key, _, start = binding.removeprefix("实播场次编号 ").partition(" ")
        if key:
            return _actual_binding({"actual_key": key, "actual_start": start})
    raise ValueError("invalid session binding")


def _synthesis(parts):
    """Reserve room for policy, comments and images even with dozens of segments."""
    per_part = 64_000 // len(parts)
    summaries = []
    for part in parts:
        row = {key:part[key] for key in ("segment","summary")}
        row["summary"] = row["summary"][:min(800,per_part // 2)]
        # Alternate findings and strengths. Never cut a quotation to meet the limit.
        for i in range(3):
            for group in ("findings","highlights"):
                if i >= len(part[group]):
                    continue
                sub = part[group][i]
                row.setdefault(group,[]).append(sub)
                if len(json.dumps(row, ensure_ascii=False)) > per_part:
                    row[group].pop()
        summaries.append(row)
    return json.dumps(summaries, ensure_ascii=False)


class Reviews:
    def __init__(self, store, assistant, register=None):
        self.store = store
        self.directory = store.root / "reviews"
        self.assistant = assistant
        self.generating = threading.Lock()
        self.saving = threading.Lock()
        self.knowledge = Knowledge(store, assistant)
        self.history = History(store, register)
        self.exports = ReviewExports(store.root)
        self.leads = ReviewLeads(store, self.history)
        self.jobs = OrderedDict()
        self.cache = OrderedDict()
        self.jobs_lock = threading.Lock()

    def _receipt(self, identifier):
        receipt = self.store.one(identifier)
        if receipt["state"] != "done":
            raise Stop("请先核实这场的飞书登记，再开始复盘。")
        return receipt

    def _card(self, data):
        identifier = data.get("session_id")
        if identifier in (None, ""):
            return {**_session(data), **_actual_binding(data)}, None
        receipt = self._receipt(identifier)
        card = _session({**data, "date": receipt["date"], "host": receipt["host"]})
        return {**card, "session_id": receipt["id"]}, receipt

    def screenshot(self, identifier):
        return self.store.review_image(self._receipt(identifier))

    @staticmethod
    def _match(receipt, rows):
        ref = receipt.get("ref", "")
        identity = receipt.get("session") if ref.isdecimal() else ref
        if not identity:
            return None
        target = digest(identity)
        exact = [x for x in rows if x.get("identity") == target
                 and x["date"] == receipt["date"] and x["host"] == receipt["host"]
                 and x["start"][:5] == receipt["start"][:5]
                 and (not x["platform"] or x["platform"] == receipt["platform"])]
        return exact[0] if len(exact)==1 else None

    def _resolve_session(self, data):
        card, receipt = self._card(data)
        brief = {key: card[key] for key in ("date", "host", "source_type")}
        rows = self.history.sessions()
        row = None
        if receipt:
            row = self._match(receipt, rows)
            session = _registered_context(receipt)
            if row:
                session["metrics"] = {**row["metrics"], **session["metrics"]}
                for key in ("account","duration","platform"):
                    session[key] = session[key] or row[key]
            brief["session"] = session
        elif "actual_key" in card:
            row = next((x for x in rows if x["actual_key"] == card["actual_key"]), None)
            if row:
                if row["date"] != card["date"] or row["host"] != card["host"]:
                    raise Stop("所选实播与主播或日期不符，请重新选择场次。")
                card["actual_start"] = row["start"]
                brief["session"] = {k:row[k] for k in ("account","duration","platform","start","metrics")}
            if "actual_start" in card:
                brief["actual_start"] = card["actual_start"]
        session = brief.get("session", {})
        brief["supplied"] = []
        if session:
            session["metrics"] = dict(session["metrics"])
            if session["platform"]=="视频号" and sum(
                other.get("date")==card["date"] and other.get("platform")=="视频号"
                and other.get("start","")[:5]==session["start"][:5]
                and normalized_label(other.get("account",""))==normalized_label(session["account"])
                for other in rows
            )>1:
                session["ambiguous_minute"] = True
        return card, receipt, brief, rows, row

    def find_exports(self, data):
        card, _, brief, _, _ = self._resolve_session(data)
        session = brief.get("session", {})
        result = self.exports.scan(card, session)
        result["registered"] = session.get("metrics", {})
        return result

    def _context(self, data, *, preview=False):
        card, receipt, brief, rows, row = self._resolve_session(data)
        session = brief.get("session", {})
        brief["knowledge"] = self.knowledge.context(card["date"])
        self.exports.apply(data.get("export_ids"), card, brief, preview=preview)
        counts = None
        use_leads = data.get("use_leads") is True
        if use_leads or (preview and data.get("lead_batch")):
            if use_leads and not row:
                raise Stop("请先选择可核对的飞书实播场次。")
            if row:
                counts, summary = self.leads.lookup(row["actual_key"], rows, data.get("lead_batch"))
                metrics = session["metrics"]
                prior = [f"{k} {metrics[k]} 条" for k in ("毛线索","有效线索") if k in metrics]
                if preview:
                    brief["lead_preview"] = summary
                    brief["lead_pending_names"] = self.leads.pending_names(row["actual_key"], data.get("lead_batch"))
                    if prior:
                        brief["lead_preview"] += "\n原登记另有" + "、".join(prior) + "。选用公司汇总后不与原登记相加。"
                    brief["lead_matched"] = bool(counts)
                    if counts:
                        brief["lead_counts"] = {k:counts[k] for k in ("gross","yes","pending")}
                if use_leads:
                    if not counts:
                        raise Stop("本场没有可选用的线索汇总，请重新核对。")
                    if any(data.get(k) not in (None,"") for k in ("leads","valid_leads")):
                        raise Stop("请只选用一种线索来源，不要同时填写手工汇总。")
                    metrics["毛线索"] = counts["gross"]
                    metrics.pop("有效线索",None)
                    if not counts["pending"]:
                        metrics["有效线索"] = counts["yes"]
                    brief["company_leads"] = summary
                    brief["quality"] = quality(counts,metrics.get("场观"))
        for key, label in (("leads","毛线索"),("valid_leads","有效线索")):
            value = data.get(key)
            if value is None or value == "":
                continue
            if type(value) not in (str,int) or not re.fullmatch(r"[0-9]{1,8}", str(value)):
                raise Stop(f"{label}请填非负整数，不确定可留空。")
            if not session:
                brief["session"] = session = dict(platform="",account="",start="",duration="",metrics={})
            metrics = session["metrics"]
            if label in metrics:
                if metrics[label] != int(value):
                    raise Stop(f"{label}和登记数据不一致，请清空补充数或核对原表。")
            else:
                metrics[label] = int(value)
                brief["supplied"].append(label)
        metrics = session.get("metrics",{})
        if brief["supplied"] and metrics.get("有效线索",0) > metrics.get("毛线索",10**10):
            raise Stop("有效线索不能超过毛线索，请核对同一场次的汇总数。")
        brief["history"] = self.history.compare({**session, "date":card["date"], "host":card["host"],
                                                  "inferred":bool(row and row["inferred"])})
        selected = counts if use_leads else None
        brief["measures"] = review_trials.measurements(brief, selected)
        brief["previous"], trial = review_trials.previous(self,card,session,rows)
        if not preview:
            brief["outcome"] = review_trials.compare(trial, brief, data)
        # 进电分组基于飞书实播的起点，无法确认时钟一致时不配对。
        if selected and clock(row["start"]) != clock(session["start"]):
            selected = None
        return card, receipt, brief, selected, trial

    def check(self, data):
        card, _, brief, counts, trial = self._context(data, preview=True)
        text = _content(data.get("text"),MAX_SOURCE,"本场材料",optional=True)
        continuous = align(brief,data,text,counts)
        archive = ""
        if data.get("archive") and counts:
            saved = self.open({"id":data["archive"]})["card"]
            if any(card.get(k) and card[k]==saved.get(k) for k in ("session_id","actual_key")):
                archive = archive_blocks(brief,saved["markdown"])
        return {"history":brief["history"],"session":brief.get("session",{}),
                "export_data":brief.get("export_data"),
                "lead_preview":brief.get("lead_preview",""),"lead_matched":brief.get("lead_matched",False),
                "lead_counts":brief.get("lead_counts"),
                "lead_pending_names":brief.get("lead_pending_names",0),
                "knowledge":brief["knowledge"]["items"], "supplied":brief["supplied"], "parts":len(split_text(text)) if text else 0,
                "coverage":brief["coverage"] if text else "", "continuous":continuous, "trial":trial,
                "archive":archive}

    def _can_chat(self):
        return callable(getattr(self.assistant, "review_chat", None)) and self.assistant.available("review_chat") is True

    def chat(self, data):
        """追问只使用页面上打开的报告与对话，不加载原始材料或线索。"""
        if not self._can_chat():
            raise Stop("当前智能助手不支持复盘对话。")
        session = _session(data)
        history = data.get("history", [])
        if not isinstance(history, list) or len(history) > 6 or any(not isinstance(turn, dict) for turn in history):
            raise Stop("请清空对话后重试。")
        brief = {
            "date": session["date"], "host": _content(session["host"], 24, "主播名"),
            "source_type": session["source_type"],
            "markdown": _content(data.get("markdown"), MAX_MARKDOWN, "复盘报告"),
            "question": _content(data.get("question"), 2000, "问题"),
            "history": [{"question": _content(turn.get("question"), 2000, "历史问题"),
                         "reply": _content(turn.get("reply"), 4000, "历史回答")} for turn in history],
        }
        answer = self.assistant.review_chat(brief)
        if not isinstance(answer, dict) or not isinstance(answer.get("reply"), str) or not answer["reply"].strip():
            raise Stop("助手没有返回回答，请重试。")
        return {"reply": _content(answer["reply"], 4000, "助手回答")}

    def _prepare(self, data):
        if data.get("privacy_checked") is not True:
            raise Stop("请先确认文字和截图均已移除客户个人信息。")
        card, receipt, brief, counts, _ = self._context(data)
        brief["text"] = _content(data.get("text"), MAX_SOURCE, "本场直播材料")
        brief["comparison"] = _content(data.get("comparison"), MAX_COMPARISON, "其他主播对照稿", optional=True)
        brief["comments"] = _content(data.get("comments"), MAX_COMPARISON, "评论记录", optional=True)
        brief["goal"] = _content(data.get("goal"), 3000, "本场重点", optional=True)
        brief["continuous"] = align(brief,data,brief["text"],counts)
        prepare_moments(brief, counts)
        brief["image_labels"] = []
        images = []
        pictures = data.get("pictures", {})
        if not isinstance(pictures,dict) or any(x not in PICTURES for x in pictures):
            raise Stop("请核对补充截图的类型。")
        if self.assistant.available("review_image") is True:
            if receipt and self.store.has_review_image(receipt):
                images.append(self.store.review_image(receipt))
                brief["image_labels"].append("登记大屏")
            for label, encoded in pictures.items():
                images.append(read_image(encoded))
                brief["image_labels"].append(label)
        elif pictures:
            raise Stop("当前助手不支持附图，请移除补充截图后重试。")
        return card, brief, split_text(brief["text"]), images

    def _run(self, prepared, report):
        card, brief, pieces, images = prepared
        parts = []
        final = {**brief, "stage":"full"}
        if len(pieces)>1:
            total = len(pieces)
            for number,piece in enumerate(pieces,1):
                fragment = {k:brief[k] for k in ("date","host","source_type","comparison","goal","knowledge","coverage")}
                fragment.update(stage="part", text=piece, segment=f"{number}/{total}")
                token = digest([card.get("session_id") or card.get("actual_key"), fragment])
                report(number-1, f"核对第 {number} / {total} 段原文")
                if token not in self.cache:
                    result = self.assistant.generate_review(fragment)
                    self.cache[token] = part_summary(piece, result, brief["comparison"], number, total)
                    while len(self.cache)>100:
                        self.cache.popitem(last=False)
                self.cache.move_to_end(token)
                parts.append(self.cache[token])
            final["stage"] = "synthesis"
            final["text"] = _synthesis(parts)
            final["comparison"] = "已逐段核对" if brief["comparison"] else ""
        report(len(parts), "核对关键时刻、主播原话与来电质量，整理下场话术")
        if images:
            if len(images)>1:
                final["_pictures"] = images[1:]
            result = self.assistant.generate_review_with_screenshot(final, images[0])
        else:
            result = self.assistant.generate_review(final)
        card["markdown"] = render(brief, result, parts)
        return {"card": card}

    def _acquire(self):
        if not self.generating.acquire(blocking=False):
            raise Stop("正在生成上一场复盘，请稍后再试。")

    def generate(self, data):
        self._acquire()
        try:
            return self._run(self._prepare(data), lambda *_: None)
        finally:
            self.generating.release()

    def start(self, data):
        self._acquire()
        try:
            prepared = self._prepare(data)
            job = uuid4().hex
            size = len(prepared[2])
            total = size+1 if size>1 else 1
            with self.jobs_lock:
                self.jobs[job] = dict(job=job,status="running",completed=0,total=total,message="准备复盘")
                while len(self.jobs)>8:
                    self.jobs.popitem(last=False)

            def update(**fields):
                with self.jobs_lock:
                    self.jobs[job].update(fields)

            def execute():
                try:
                    answer = self._run(prepared, lambda n,msg: update(completed=n,message=msg))
                    update(**answer, status="done", completed=total, message="复盘已生成")
                except Stop as exc:
                    update(status="error",error=str(exc))
                except Exception:
                    update(status="error",error="未能完成复盘，请检查材料并重试。")
                finally:
                    self.generating.release()

            threading.Thread(target=execute, daemon=True, name="review").start()
            return {"job":job}
        except Exception:
            self.generating.release()
            raise

    def progress(self, data):
        job = data.get("job")
        with self.jobs_lock:
            if not isinstance(job,str) or job not in self.jobs:
                raise Stop("找不到这次复盘，工作台重启后请重新导入。")
            return self.jobs[job].copy()

    def save(self, data):
        card, _ = self._card(data)
        markdown = _content(data.get("markdown"), MAX_MARKDOWN, "复盘卡正文")
        metadata = f"材料类型：{SOURCE_TYPES[card['source_type']]}"
        if "session_id" in card:
            metadata += "\n登记场次编号 " + card["session_id"]
        elif "actual_key" in card:
            metadata += "\n实播场次编号 " + card["actual_key"]
            if "actual_start" in card:
                metadata += " " + card["actual_start"]
        body = f"# {card['title']}\n\n{metadata}\n\n{markdown}\n"
        stem = f"{card['date']}-{card['host']}-复盘卡"
        with self.saving:
            path = self.directory / (stem + ".md")
            version = 1
            while path.exists() or path.is_symlink():
                version += 1
                path = self.directory / f"{stem}-v{version}.md"
            try:
                atomic_write(path, body.encode("utf-8"))
            except OSError:
                raise Stop("复盘卡保存失败，请检查本机文件夹的写入权限。") from None
        return {"item": self._read(path)[0]}

    def _read(self, path):
        match = REVIEW_ID.fullmatch(path.stem)
        if not match or path.is_symlink() or not path.is_file():
            raise Stop("找不到这份复盘卡，请刷新本机列表。")
        try:
            with path.open(encoding="utf-8") as file:
                heading, metadata, markdown = file.read(MAX_MARKDOWN + 300).split("\n\n", 2)
            source, separator, binding = metadata.partition("\n")
            source_type = SOURCE_KEYS.get(source.removeprefix("材料类型："))
            if not heading.startswith("# ") or not source.startswith("材料类型："):
                raise ValueError("invalid review file")
            linked = _read_binding(binding) if separator else {}
        except (OSError, UnicodeError, ValueError, Stop):
            raise Stop("无法读取这份本机复盘卡。") from None
        card = _session({"date": match[1], "host": match[2], "source_type": source_type})
        card.update(linked)
        item = card.copy()
        item.update(id=path.stem, path=str(path), version=int(match[3] or 1))
        card["markdown"] = _content(markdown, MAX_MARKDOWN, "复盘卡正文")
        return item, card

    def _list(self, day=None):
        matches = []
        for path in self.directory.glob("*.md"):
            match = REVIEW_ID.fullmatch(path.stem)
            if not match or (day is not None and match[1] != day):
                continue
            try:
                matches.append((path.stat().st_mtime_ns, self._read(path)[0]))
            except (OSError, Stop):
                continue
        matches.sort(key=lambda entry: (entry[1]["date"], entry[0], entry[1]["version"]), reverse=True)
        return [item for _, item in matches]

    def for_day(self, day):
        return self._list(day)

    def library(self):
        sessions = []
        snapshot = self.history.snapshot()
        linked = set()
        for receipt in self.store.all():
            if receipt["state"] != "done":
                continue
            session = {key: receipt[key] for key in ("id", "date", "host", "platform", "start")}
            details = receipt.get("review", {})
            session.update(account=details.get("account", ""), duration=details.get("duration", ""),
                           has_screenshot=self.store.has_review_image(receipt))
            row = self._match(receipt, snapshot["rows"])
            if row:
                session["linked_key"] = row["actual_key"]
                linked.add(row["actual_key"])
            sessions.append(session)
        for row in snapshot["rows"]:
            if row["actual_key"] not in linked:
                item = {k:row[k] for k in ("date","host","platform","account","start","duration","actual_key")}
                sessions.append(dict(item,id="actual-"+row["actual_key"],has_screenshot=False))
        sessions.sort(key=lambda session: (session["date"], session["start"]), reverse=True)
        return {
            "items": self._list(), "available": self.assistant.available("review"), "lead_site":self.leads.site(),
            "lead_cards":list(self.leads.cards()),
            "lead_binding":self.leads.status(),
            "lead_recent":self.leads.recent(snapshot["rows"]),
            "chat_available": self._can_chat(),
            "sessions": sessions, "history_updated":snapshot["updated"], "image_review": self.assistant.available("review_image"),
        }

    def open(self, data):
        identifier = data.get("id")
        if not isinstance(identifier, str) or not REVIEW_ID.fullmatch(identifier):
            raise Stop("请选择一份本机复盘卡。")
        item, card = self._read(self.directory / (identifier + ".md"))
        return {"item": item, "card": card}
