"""一场一行：存草稿 → 预检 → 人工确认 → 单次写入 → 按原行回读。"""

import hashlib
import secrets
import threading
import time
import uuid
from functools import wraps

from .assistant_provider import load_assistant_provider
from .columns import MissingMetrics, conflicts, digest
from .feishu import Feishu, PermissionDenied
from .fields import (
    ABBREVIATED_COUNTS, HOURS, METRICS, PLATFORMS, Stop, clean_draft, duration_value, excluded_reason,
    field_specs, lookup_row, normalize, now, times,
)
from .recognition import image_only


def serialized(method):
    @wraps(method)
    def run(self, *args, **kwargs):
        with self.lock:
            return method(self, *args, **kwargs)
    return run


def summary(draft):
    row = draft.get("values", draft)
    return {
        "id": draft["id"], "state": draft["state"], "updated": draft["updated"],
        "platform": row.get("platform", ""),
        "date": row.get("date", ""), "host": row.get("host", ""), "start": row.get("start", ""),
        "ref": draft.get("ref", ""),
    }


def public_draft(draft):
    result = {**summary(draft), **{k: draft[k] for k in ("values", "version", "uncertain") if k in draft}}
    if draft["state"] == "draft":
        result["values"] = clean_draft(draft["values"])
        result["uncertain"] = [key for key in draft.get("uncertain", []) if key != "end"]
    return result


class Register:
    def __init__(self, store, *, reader=None, factory=Feishu, assistant=None):
        self.store = store
        self.assistant = assistant if assistant is not None else load_assistant_provider()
        self.reader = reader if reader is not None else self.assistant.recognize
        self.factory = factory
        self.client = None
        self.lock = threading.RLock()
        self.scanning = threading.Lock()
        self.checks = {}

    @property
    def api(self):
        if not self.client:
            self.client = self.factory(self.store.original(), *self.store.credentials())
        return self.client

    @serialized
    def status(self):
        items = self.store.all()
        binding = self.store.bound()
        if binding:
            binding = {k: v for k, v in binding.items()
                       if k not in ("field_ids", "option_keys", "structure_signature")}
        return {
            "source": self.store.original(), "has_app": self.store.vault.is_file(),
            "binding": binding, "codex": self.assistant.available("recognition"),
            "fields": field_specs(), "modes": HOURS, "platforms": PLATFORMS, "today": now().date().isoformat(),
            "drafts": [summary(d) for d in items if d["state"] != "done"],
            "receipts": [summary(d) for d in items if d["state"] == "done"][:12],
        }

    @serialized
    def targets(self, data):
        if data.get("app_id") or data.get("secret"):
            url = self.store.original() or data.get("url", "").strip()
            app_id, secret = data.get("app_id", "").strip(), data.get("secret", "").strip()
            if not url or not app_id or not secret or max(len(app_id), len(secret)) > 256:
                raise Stop("请在本机填写完整的飞书应用配置。")
            candidate = self.factory(url, app_id, secret)
            tables = candidate.targets()
            self.store.connect(url, app_id, secret)
            self.client = candidate
            self.checks.clear()
        else:
            tables = self.api.targets()
        return {"tables": [{"key": t.key, "kind": t.kind, "name": t.name} for t in tables]}

    @serialized
    def inspect(self, data):
        return self.api.plan(data["key"]).public()

    @serialized
    def bind(self, data):
        plan = self.api.plan(data["key"])
        plan.require_ready()
        if data.get("confirmed") is not True or data.get("signature") != plan.signature:
            raise Stop("请重新读取并确认当前表头。")
        plan.choose_platform_mode(data.get("platform_mode"))
        mode = data.get("mode")
        plan.require_mode(mode)
        # 重新授权会暂时清掉 binding；以未决操作自身的目标为准，仍允许接回同一张表。
        for pending in self.store.all():
            if pending["state"] == "pending" and (
                pending["target"] != plan.target.key or pending["mode"] != mode
                or pending.get("platform_mode", "local") != plan.platform_mode
            ):
                raise Stop("还有写入待核实的场次，暂不能切换原表、平台记录方式或时长单位。")
        # 确认有读取记录的权限；绝不通过试写一条假记录来测试编辑权限。
        next(self.api.records(plan), None)
        self.store.bind(plan, mode)
        self.checks.clear()
        return {"bound": True}

    def _live(self):
        binding = self.store.bound()
        if not binding:
            raise Stop("草稿已暂存，连接飞书并确认列名后才能查重和写入。")
        plan = self.api.plan(binding["key"])
        try:
            plan.require_compatible_binding(binding, self.store)
            plan.require_mode(binding["mode"])
        except Stop as error:
            raise Stop(f"{error}已暂停登记，请到「飞书设置」读取原表并确认表头和格式。") from None
        plan.choose_platform_mode(binding.get("platform_mode"))
        if binding["signature"] != plan.signature or binding.get("option_keys") != plan.option_keys:
            self.store.bind(plan, binding["mode"])
        return plan, binding["mode"]

    def scan(self, raw):
        if not self.scanning.acquire(blocking=False):
            raise Stop("正在识别另一张截图，请稍后再试。")
        try:
            image = image_only(raw)
            fingerprint = hashlib.sha256(image).hexdigest()
            with self.lock:
                for item in self.store.all():
                    if item["image_hash"] == fingerprint:
                        if item["state"] == "done":
                            try:
                                self.store.review_image(item)
                            except Stop:
                                item.setdefault("review", {})
                                self.store.save(item, image)
                        return {"draft": public_draft(item), "reused": True}
            values, uncertain = self.reader(image, self.store.jobs)
            draft = {
                "id": uuid.uuid4().hex, "version": 1, "state": "draft",
                "updated": now().isoformat(), "values": clean_draft(values),
                "uncertain": uncertain, "image_hash": fingerprint,
            }
            with self.lock:
                self.store.save(draft, image)
            return {"draft": public_draft(draft), "reused": False}
        finally:
            self.scanning.release()

    @serialized
    def open(self, data):
        return public_draft(self.store.one(data["id"]))

    def _editable(self, data):
        draft = self.store.one(data["id"])
        if draft["state"] != "draft" or data.get("version") != draft["version"]:
            raise Stop("本场已在其他页面变更，不能覆盖。请重新打开草稿。")
        return draft

    @serialized
    def discard(self, data):
        self._editable(data)
        self.store.discard(data["id"])
        self.checks.pop(data["id"], None)
        return {"discarded": True}

    def _lookup(self, values):
        row = lookup_row(values)
        plan, mode = self._live()
        key = plan.session_key(row)
        previous = next((item for item in self.store.all() if item.get("session") == key), None)
        if previous and previous["state"] == "pending":
            raise Stop("相同场次有一笔待核实写入。请先打开那笔回执，不能再写。")
        exact, similar = conflicts(plan, row, self.api.records(plan))
        if previous and not exact:
            raise Stop("本地已有该场回执，但在原表未找到。请先核查原表，不能直接再写。")
        return plan, mode, key, exact, similar

    @serialized
    def save(self, data):
        draft = self._editable(data)
        self.checks.pop(draft["id"], None)
        values = clean_draft(data["values"])
        if values != draft["values"]:
            corrected = {key for key in ABBREVIATED_COUNTS if values[key] != draft["values"].get(key)
                         and len(values[key]) <= 9 and values[key].isascii() and values[key].isdigit()}
            if corrected:
                draft["uncertain"] = [key for key in draft.get("uncertain", []) if key not in corrected]
            draft.update(values=values, version=draft["version"] + 1, updated=now().isoformat())
            self.store.save(draft)
        result = {"draft": public_draft(draft), "excluded": excluded_reason(values)}
        if not data.get("check"):
            return result
        skipped = data.get("skipped", [])
        try:
            plan, mode, key, exact, similar = self._lookup(values)
            if exact:
                return {**result, "duplicate": exact, "blocked": "相同账号、日期和开播时间已有记录，未能区分为不同平台，暂停写入。"}
            # 即使主播、实播时长或未匹配指标还待核对，也要能看见相似记录。
            result["similar"] = similar
            row = normalize(values)
            fields = plan.encode(row, mode, skipped)
        except MissingMetrics as error:
            return {**result, "blocked": str(error), "unmatched": error.keys}
        except Stop as error:
            return {**result, "blocked": str(error)}
        start, end = times(row)
        new_account = plan.new_account(row)
        token = secrets.token_urlsafe()
        # 外部新增无关单选项不影响预检，实际写入内容和是否需新建账号仍需完全一致。
        self.checks[draft["id"]] = (
            token, time.monotonic(), digest([plan.structure_signature, mode, key, fields, similar, skipped, new_account]),
        )
        return {
            **result, "ticket": token, "overnight": end.date() != start.date(),
            "skipped": skipped, "platform_mode": plan.platform_mode,
            "computed_duration": plan.computed_duration, "new_account": new_account,
            "written_duration": (row["duration"] if plan.computed_duration else
                                 duration_value(row["duration"], mode) + ("" if mode == "clock" else " 小时")),
        }

    def _complete(self, draft, ref, row):
        skipped = draft.get("skipped", ())
        receipt = {
            **summary(draft), "session": draft["session"], "image_hash": draft["image_hash"],
            "state": "done", "ref": ref, "start": row["start"], "updated": now().isoformat(),
            "review": {
                "account": row["account"], "duration": row["duration"],
                "exclusion": excluded_reason(row),
                "metrics": {key: int(row[key]) for key in METRICS if row[key] and key not in skipped},
            },
        }
        self.store.save(receipt)
        return public_draft(receipt)

    @serialized
    def confirm(self, data):
        draft = self._editable(data)
        checked = self.checks.pop(draft["id"], None)
        if (data.get("confirmed") is not True or not checked or data.get("ticket") != checked[0]
                or time.monotonic() - checked[1] > 600):
            raise Stop("预检已失效，请重新检查后由你确认。")
        skipped = data.get("skipped", [])
        plan, mode, key, exact, similar = self._lookup(draft["values"])
        row = normalize(draft["values"])
        fields = plan.encode(row, mode, skipped)
        new_account = plan.new_account(row)
        if exact or digest([plan.structure_signature, mode, key, fields, similar, skipped, new_account]) != checked[2]:
            raise Stop("原表记录或待写内容已变，请重新查重。没有写入。")
        if similar and data.get("distinct") is not True:
            raise Stop("发现相近场次，请先核实是否另一场。")
        # 先可靠落盘再发起唯一一次追加。即使此时断电，重启也只能查，不能盲目重发。
        pending = {
            **draft, "state": "pending", "operation": str(uuid.uuid4()), "session": key,
            "platform_mode": plan.platform_mode, "skipped": skipped,
            "target": plan.target.key, "mode": mode, "updated": now().isoformat(),
        }
        self.store.save(pending)
        try:
            ref = self.api.append(plan, fields, pending["operation"])
        except PermissionDenied:
            self.store.save(draft)
            raise
        except Exception:
            return public_draft(pending)
        pending["ref"] = ref
        self.store.save(pending)
        try:
            actual = self.api.read(plan, ref)
        except Exception:
            return public_draft(pending)
        if not plan.matches(fields, actual, duration=row["duration"]):
            return public_draft(pending)
        return self._complete(pending, ref, row)

    @serialized
    def reconcile(self, data):
        """仅重新查原表。即使人确认未写入，也只退回草稿，不发起追加。"""
        draft = self.store.one(data["id"])
        if draft["state"] != "pending":
            raise Stop("这笔记录不需要再次核实，请刷新。")
        row = normalize(draft["values"], preserve_end=bool(draft["values"].get("end")))
        plan, mode = self._live()
        if (draft["target"] != plan.target.key or draft["mode"] != mode
                or draft.get("platform_mode", "local") != plan.platform_mode):
            raise Stop("请先恢复写入时的原表、平台记录方式和时长格式。")
        fields = plan.encode(row, mode, draft.get("skipped", ()))
        ref = draft.get("ref")
        if not ref:
            exact, _ = conflicts(plan, row, self.api.records(plan))
            if not exact:
                if data.get("absent_confirmed") is not True:
                    return {"absent": True}
                for k in ("operation", "session", "target", "mode", "platform_mode", "skipped"):
                    draft.pop(k, None)
                draft.update(state="draft", version=draft["version"] + 1, updated=now().isoformat())
                self.store.save(draft)
                return {"draft": public_draft(draft)}
            if len(exact) != 1:
                raise Stop("找到多条相同场次，请人工核实原表，暂不重写。")
            ref = exact[0]["ref"]
        if not plan.matches(fields, self.api.read(plan, ref), duration=row["duration"]):
            raise Stop("原行或公式时长与确认内容不一致。请核对飞书原行，工作台不会自动覆盖或重发。")
        return {"draft": self._complete(draft, ref, row)}
