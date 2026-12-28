"""只从在线表头建立映射；校验类型并在回读时还原日期、数字和富文本。"""

import hashlib
import json
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from .fields import (
    BY_KEY, CHINA, FIELDS, HOURS, METRICS, PLATFORMS, Stop,
    duration_seconds, duration_value, identity, platform_name, times,
)

MATCH_METRICS = ("views", "peak", "watch")


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class Target:
    kind: str
    token: str
    table: str
    name: str
    rows: int = 0
    width: int = 0

    @property
    def key(self):
        return digest([self.kind, self.token, self.table])


@dataclass(frozen=True)
class Column:
    name: str
    kind: str
    field_id: str
    options: tuple = ()


def title(text):
    return re.sub(r"\s", "", unicodedata.normalize("NFKC", text))


def scoped_title(text, platform):
    """只认完整平台前缀或括号后缀，例如「抖音-场观」「场观（快手）」。"""
    names = ("视频号", "微信视频号") if platform == "视频号" else (platform,)
    for name in names:
        for prefix in (name, f"【{name}】", f"[{name}]", f"({name})"):
            if text.startswith(prefix):
                return text[len(prefix):].lstrip("-_:·")
        if text.endswith(f"({name})"):
            return text[:-len(name)-2]
    return ""


class MissingMetrics(Stop):
    def __init__(self, keys):
        self.keys = keys
        labels = "、".join(BY_KEY[k].label for k in keys)
        super().__init__(f"原表没有可写的同口径列：{labels}。请核对表头，或确认本场跳过这些指标。")


def compatible(field, column):
    if column.kind in ("sheet", "text"):
        return True
    if column.kind == "date":
        return field.kind in ("date", "clock")
    if column.kind == "number":
        return field.kind in ("duration", "count", "delta")
    if column.kind in ("select", "multi"):
        return field.key in ("platform", "account", "host", "control", "weekday")
    return column.kind == "formula" and field.key in ("weekday", "duration")


def hours_formula(target, mapped, expression):
    """只认原表这条按秒计算小时数的公式，不能仅凭列名假定公式的单位和来源。"""
    if target.kind != "bitable" or not isinstance(expression, str):
        return False
    if any(k not in mapped or mapped[k].kind != "date" for k in ("start", "end")):
        return False
    start, end = (f"bitable::$table[{target.table}].$field[{mapped[k].field_id}]" for k in ("start", "end"))
    expected = (
        f"DAYS({end},{start})*24+(HOUR({end})-HOUR({start}))"
        f"+(MINUTE({end})-MINUTE({start}))/60+(SECOND({end})-SECOND({start}))/3600"
    )
    return "".join(expression.split()) == expected


def encode_cell(field, column, value, row):
    if field.kind in ("date", "clock"):
        start, end = times(row)
        at = {"date": start.replace(hour=0, minute=0, second=0), "start": start, "end": end}[field.key]
        if column.kind == "date":
            return int(at.timestamp() * 1000)
        if column.kind == "sheet" and field.kind == "clock":
            return at.strftime("%Y-%m-%d %H:%M:%S")
    if column.kind in ("select", "multi"):
        if field.key == "platform" and value not in column.options:
            value = next((s for s in column.options if platform_name(s) == value), value)
        if field.key == "weekday" and value not in column.options:
            short = "周" + value[-1]
            value = next((k for k in (short, short.replace("日", "天"), value.replace("日", "天"))
                          if k in column.options), value)
        if value not in column.options:
            raise Stop(f"飞书「{column.name}」没有「{value}」这个选项，请核对后再登记。")
        return [value] if column.kind == "multi" else value
    if column.kind in ("number", "sheet"):
        if field.kind in ("count", "delta"):
            return int(value)
        if field.kind == "duration":
            if ":" in value:
                if column.kind == "number":
                    raise Stop("实际直播时长是数字列，请选择小时数。")
            else:
                return float(value)
    return value


class Plan:
    def __init__(self, target, columns, *, numeric_formulas=None):
        self.target = target
        self.columns = columns
        self.mapped = {}
        self.scoped = {p: {} for p in PLATFORMS}
        self.problems = []
        self.problems_by_key = {}

        def problem(key, message):
            self.problems.append(message)
            self.problems_by_key.setdefault(key, []).append(message)

        names_by_platform = {
            p: [(scoped_title(title(c.name), p), c) for c in columns] for p in PLATFORMS
        }
        for field in FIELDS:
            names = {title(s) for s in (field.label, *field.aliases)}
            matches = [c for c in columns if title(c.name) in names]
            if len(matches) > 1:
                problem(field.key, f"「{field.label}」有多个候选列，需人工核实。")
            elif matches and compatible(field, matches[0]):
                self.mapped[field.key] = matches[0]
            elif field.key == "platform" and not matches:
                continue
            elif field.required or field.key in ("end", "weekday", "note"):
                why = "字段类型不兼容" if matches else "缺少对应列"
                problem(field.key, f"「{field.label}」{why}。")
            if field.key in METRICS:
                for platform, pairs in names_by_platform.items():
                    hits = [col for name, col in pairs if name in names]
                    if len(hits) > 1 or (hits and not compatible(field, hits[0])):
                        problem(field.key, f"「{platform} · {field.label}」重名或类型不兼容。")
                    elif hits:
                        self.scoped[platform][field.key] = hits[0]
        self.platform_mode = "column" if "platform" in self.mapped else None
        self.computed_duration = "duration" in self.mapped and self.mapped["duration"].kind == "formula"
        self._duration_expression = None
        if self.computed_duration:
            expression = (numeric_formulas or {}).get(self.mapped["duration"].field_id)
            if not hours_formula(target, self.mapped, expression):
                problem("duration", "「实际直播时长」是未核实的公式，需确认计算方式和单位。")
            self._duration_expression = expression
        self._selects = {k: c for k, c in self.mapped.items()
                         if target.kind == "bitable" and k in ("account", "control") and c.kind == "select"}
        # 兼容两代已确认的表头。新绑定另存单选项核对信息，允许新增和排序变化。
        self.legacy_signature = self._schema_signature({})
        self.signature = self._schema_signature({"account": ()})
        self.structure_signature = self._schema_signature({"account": (), "control": ()})
        self.option_keys = {k: sorted(digest(name) for name in c.options) for k, c in self._selects.items()}

    def _schema_signature(self, overrides):
        options = {self._selects[k].field_id: values for k, values in overrides.items() if k in self._selects}
        columns = [vars(c) | {"options": options.get(c.field_id, c.options)} for c in self.columns]
        schema = [self.target.key, self.target.name, columns]
        if self.computed_duration:
            schema.append(self._duration_expression)
        return digest(schema)

    def binding_metadata(self):
        # 只供本机核对，不在状态接口、配置文件中列出账号和场控名单。
        return {
            "structure_signature": self.structure_signature,
            "field_ids": {k: c.field_id for k, c in self.mapped.items()},
            "option_keys": self.option_keys,
        }

    def require_same_columns(self, binding, keys):
        """按用途核对一组字段。排班无需依赖登记专用列或任何下拉选项。"""
        names = binding.get("columns") if binding else None
        kinds = binding.get("types") if binding else None
        ids = binding.get("field_ids") if binding else None
        if binding is not None:
            if binding.get("key") != self.target.key:
                raise Stop("飞书原表位置已变化。")
            if names is None or kinds is None:
                if binding.get("signature") not in (self.signature, self.legacy_signature):
                    raise Stop("旧版绑定缺少可核对的表头信息。")
                names = kinds = None
        for key in keys:
            if key not in BY_KEY:
                raise Stop("原表绑定含有当前版本无法识别的字段。")
            if key in self.problems_by_key:
                raise Stop(self.problems_by_key[key][0])
            label = BY_KEY[key].label
            col = self.mapped.get(key)
            if col is None:
                raise Stop(f"「{label}」缺失或类型不兼容。")
            if names is not None and names.get(key) != col.name:
                raise Stop(f"「{label}」列名与上次确认的不一致。")
            if kinds is not None and kinds.get(key) != col.kind:
                raise Stop(f"「{label}」字段类型已变。")
            if ids is not None and ids.get(key) != col.field_id:
                raise Stop(f"「{label}」对应的列已变化。")

    def require_compatible_binding(self, binding, store):
        """验证完整登记表。旧绑定只有整体签名，须能用已存的原始选项核实变动范围。"""
        if self.problems:
            raise Stop(self.problems[0])
        self.require_same_columns(binding, binding.get("columns", {}))
        if "structure_signature" in binding:
            if binding["structure_signature"] != self.structure_signature:
                raise Stop("飞书表名、列结构、公式或其他下拉选项有变。")
            saved = binding.get("option_keys", {})
            for key, current in self.option_keys.items():
                if key not in saved or Counter(saved[key]) - Counter(current):
                    raise Stop(f"「{BY_KEY[key].label}」已有选项被删除或改名。")
            return
        signature = binding.get("signature")
        if signature in (self.signature, self.legacy_signature):
            return
        control = self._selects.get("control")
        if control:
            for previous in store.previous_control_options(control.field_id):
                if signature in (self._schema_signature({"account": (), "control": previous}),
                                 self._schema_signature({"control": previous})):
                    if Counter(previous) - Counter(control.options):
                        raise Stop("「场控」已有选项被删除或改名。")
                    return
        raise Stop("飞书表头与旧版绑定不一致，无法核实全部变化。")

    def choose_platform_mode(self, mode):
        if "platform" in self.mapped:
            self.platform_mode = "column"
        elif mode in ("local", "note"):
            self.platform_mode = mode
        else:
            raise Stop("原表没有平台列，请先选择仅本机区分，或在已有备注列标注平台。")

    def require_ready(self):
        if self.problems:
            raise Stop(" ".join(self.problems) + " 已停写，未改原表。")

    def require_mode(self, mode):
        if self.computed_duration:
            if mode != "formula":
                raise Stop("原表时长由飞书公式计算，不能指定写入格式。请刷新后重新确认表头。")
        elif mode not in HOURS or (mode == "clock" and self.mapped["duration"].kind == "number"):
            raise Stop("请选择与原表兼容的时长格式。")

    def public(self):
        return {
            "name": self.target.name, "kind": self.target.kind, "signature": self.signature,
            "columns": {k: c.name for k, c in self.mapped.items()},
            "types": {k: c.kind for k, c in self.mapped.items()},
            "platform_mode": self.platform_mode,
            "scoped": {p: {k: c.name for k, c in cols.items()} for p, cols in self.scoped.items()},
            "problems": self.problems,
        }

    def session_key(self, row):
        parts = [self.target.key, *identity(row["date"], row["account"], row["start"])]
        if self.platform_mode != "local":
            parts.append(row["platform"])
        return digest(parts)

    def new_account(self, row):
        """只在确认新增本场记录时让飞书补充账号选项，识别或手填不影响此规则。"""
        column = self.mapped["account"]
        return (self.target.kind == "bitable" and column.kind == "select"
                and row["platform"] in PLATFORMS and bool(row["account"])
                and (row["platform"] == "视频号" or title(column.name) != "视频号名称")
                and row["account"] not in column.options)

    def encode(self, row, mode, skipped=()):
        self.require_ready()
        self.choose_platform_mode(self.platform_mode)
        self.require_mode(mode)
        if self.computed_duration:
            # 核对准备写入飞书的起止时间是否能得到截图实播时长。
            start, end = times(row)
            difference = int((end - start).total_seconds()) - duration_seconds(row["duration"])
            if difference:
                raise Stop(f"飞书按起止计算的时长与实播相差 {abs(difference)} 秒。"
                           "请核对开播时间和实际直播时长。已暂停写入。")
        mapping = {**self.mapped, **self.scoped[row["platform"]]}
        if title(mapping["account"].name) == "视频号名称" and row["platform"] != "视频号":
            raise Stop("原表只有「视频号名称」，不能把其他平台账号写到这里。")
        missing = [k for k in METRICS if row[k] and k not in mapping]
        if list(skipped) != missing:
            if missing:
                raise MissingMetrics(missing)
            raise Stop("待跳过的指标有变化，请重新核对。")
        result = {}
        for field in FIELDS:
            value = row[field.key]
            if field.key == "platform" and self.platform_mode != "column":
                continue
            if field.key == "note" and self.platform_mode == "note":
                marker = f"【{row['platform']}】"
                if any(value.startswith(f"【{p}】") for p in PLATFORMS):
                    raise Stop("备注会自动标注平台，请去掉手填的平台前缀。")
                value = marker + value
            if not value or field.key in missing:
                continue
            column = mapping.get(field.key)
            if not column:
                raise Stop(f"原表没有可写的「{field.label}」列。请确认列名，或清空此项后再核对。")
            if column.kind == "formula":
                continue
            if field.key == "duration":
                value = duration_value(value, mode)
            if field.key == "account" and self.new_account(row):
                result[column.name] = value
            else:
                result[column.name] = encode_cell(field, column, value, row)
        return result

    def matches(self, expected, actual, *, duration=None):
        if self.computed_duration:
            # 搜索和按行回读的小数位数不同；只容许浮点尾差，不接受显示值取整或公式尚未返回。
            hours = comparable("duration", actual.get(self.mapped["duration"].name))
            if (not duration or not isinstance(hours, Decimal) or not hours.is_finite()
                    or not 0 < hours <= 24 or abs(hours * 3600 - duration_seconds(duration)) > Decimal("0.001")):
                return False
        keys = {col.name: key for mapping in (self.mapped, *self.scoped.values())
                for key, col in mapping.items()}
        return bool(expected) and all(
            name in keys and name in actual and
            comparable(keys[name], actual[name]) == comparable(keys[name], value)
            for name, value in expected.items()
        )

    def placeholder(self, record):
        """原表空行、仅预填主播的行也会算出 0 小时。其他场次信息只要有一项就不能忽略。"""
        if not self.computed_duration:
            return False
        duration = self.mapped["duration"].name
        allowed = {duration, self.mapped["host"].name}
        return (comparable("duration", record.get(duration)) == 0
                and not any(plain(value) for key, value in record.items() if key not in allowed))

    def same_metrics(self, row, record):
        """异名账号仅作相似提示，不建别名、不合并；空值或全零场不能作识别依据。"""
        for key in MATCH_METRICS:
            column = self.scoped[row["platform"]].get(key) or self.mapped.get(key)
            value = comparable(key, row.get(key))
            if (not column or not isinstance(value, Decimal) or not value.is_finite()
                    or value <= 0 or value != comparable(key, record.get(column.name))):
                return False
        return True

    def brief(self, record):
        def cell(key):
            return record.get(self.mapped[key].name)

        platform = ""
        if self.platform_mode == "column":
            platform = platform_name(plain(cell("platform")))
        elif self.platform_mode == "note":
            marker = re.match(r"^【(视频号|抖音|快手)】", plain(cell("note")))
            platform = marker[1] if marker else ""
        return {
            "platform": platform,
            "date": parsed_day(cell("date")), "account": plain(cell("account")),
            "host": plain(cell("host")), "start": parsed_clock(cell("start")),
            "end": parsed_clock(cell("end")), "duration": plain(cell("duration")),
        }


def plain(value):
    if value is None:
        return ""
    if isinstance(value, list):
        return "".join(plain(part) for part in value).strip()
    if isinstance(value, dict):
        return plain(value.get("text", value.get("value", value.get("name"))))
    return str(value).strip()


def numeric_date(value):
    if isinstance(value, (int, float)) or re.fullmatch(r"\d{13}", plain(value)):
        value = float(plain(value))
        if 946656000000 <= value < 4133952000000:
            return datetime.fromtimestamp(value / 1000, CHINA)
        if 0 <= value < 65000:
            # 电子表格的未格式化日期以 1899-12-30 为原点。
            return datetime(1899, 12, 30) + timedelta(seconds=round(value * 86400))
    return None


def parsed_day(value):
    at = numeric_date(value)
    if at:
        return at.date().isoformat()
    match = re.search(r"(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})", plain(value))
    if match:
        try:
            return datetime(*(int(i) for i in match.groups())).date().isoformat()
        except ValueError:
            pass
    return ""


def parsed_clock(value):
    at = numeric_date(value)
    if at:
        return at.strftime("%H:%M:%S")
    match = re.search(r"(?<!\d)(\d{1,2})[:：]([0-5]\d)(?:[:：]([0-5]\d))?", plain(value))
    if match and int(match[1]) <= 23:
        return f"{int(match[1]):02}:{match[2]}:{match[3] or '00'}"
    return ""


def comparable(key, value):
    if key == "date":
        return parsed_day(value)
    if key in ("start", "end"):
        return parsed_day(value), parsed_clock(value)
    if BY_KEY[key].kind in ("duration", "count", "delta"):
        try:
            return Decimal(plain(value).replace(",", ""))
        except InvalidOperation:
            pass
    return plain(value)


def minutes(text):
    return int(text[:2]) * 60 + int(text[3:5])


def conflicts(plan, row, records):
    day, account, minute = identity(row["date"], row["account"], row["start"])
    exact, similar = [], []
    for ref, fields in records:
        item = plan.brief(fields)
        # 原行平台缺失时不能证明是不同场次，继续按账号、日期和开播分钟保守查重。
        if item["platform"] and item["platform"] != row["platform"]:
            continue
        other_day, other_account, other_minute = identity(item["date"], item["account"], item["start"])
        if not any(item.values()) or (not other_day and plan.placeholder(fields)):
            continue
        if not other_day:
            if other_account == account or not other_account:
                raise Stop("原表有日期无法辨认的相关记录，查重未完成，请先核实。")
            continue
        if day != other_day:
            continue
        if not other_account or not other_minute:
            raise Stop("原表同日有缺少账号或开播时间的记录，需先核实，暂停写入。")
        found = {**item, "ref": ref}
        if account == other_account and minute == other_minute:
            exact.append(found)
        elif minute == other_minute and plan.same_metrics(row, fields):
            similar.append({**found, "same_metrics": True})
        elif abs(minutes(minute) - minutes(other_minute)) <= 5 and (
            account == other_account or (row.get("host") and row["host"] == item["host"])
        ):
            similar.append(found)
    return exact, similar
