"""最小飞书适配器：只读知识库节点/表结构/记录，唯一写操作为单场追加。"""

import re
import time
from urllib.parse import urlsplit

import requests

from .columns import MATCH_METRICS, Column, Plan, Target, plain
from .fields import Stop

BASE = "https://open.feishu.cn/open-apis"
LOOKUP = ("date", "account", "host", "start", "end", "duration")


def wiki_token(url):
    parts = urlsplit(url)
    match = re.fullmatch(r"/wiki/([A-Za-z0-9_-]+)/?", parts.path)
    if (parts.scheme != "https" or not match
            or not re.fullmatch(r"(?:[\w-]+\.)?feishu\.cn", parts.netloc)):
        raise Stop("请设置《直播数据登记》的飞书知识库链接。")
    return match[1]


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[\w-]{1,180}", value, re.ASCII):
        raise Stop("飞书未返回可核实的资源编号，请重新读取原表。")
    return value


def letter(n):
    name = ""
    while n:
        n, digit = divmod(n - 1, 26)
        name = chr(65 + digit) + name
    return name


class PermissionDenied(Stop):
    pass


class Feishu:
    def __init__(self, url, app_id, secret):
        self.wiki = wiki_token(url)
        self._credentials = {"app_id": app_id, "app_secret": secret}
        self._http = requests.Session()
        self._http.trust_env = False
        self._expires = 0
        self._token = None

    def _request(self, method, path, *, params=None, data=None, auth=True):
        headers = {"Content-Type": "application/json; charset=utf-8"}
        if auth:
            if time.monotonic() >= self._expires:
                token = self._request("POST", "/auth/v3/tenant_access_token/internal",
                                      data=self._credentials, auth=False)
                self._token = token.get("tenant_access_token")
                if not self._token:
                    raise Stop("未取得飞书应用授权，请核对应用配置。")
                self._expires = time.monotonic() + max(0, int(token.get("expire", 0)) - 120)
            headers["Authorization"] = "Bearer " + self._token
        try:
            response = self._http.request(
                method, BASE + path, params=params, json=data, headers=headers,
                timeout=(5, 18), allow_redirects=False,
            )
            body = response.json()
        except (requests.RequestException, ValueError):
            raise Stop("飞书连接中断或响应不完整，请检查网络。") from None
        if not isinstance(body, dict):
            raise Stop("飞书没有返回可核实的结果。")
        code = body.get("code")
        if response.status_code != 200 or code != 0:
            number = code if isinstance(code, int) else response.status_code
            if not auth:
                raise PermissionDenied(f"飞书未通过应用验证（{number}）。请核对 App ID 和 App Secret。")
            if response.status_code in (401, 403) or code in (131006, 1254302, 1254303, 99991672, 99991663):
                self._expires = 0
                raise PermissionDenied(f"飞书授权不足（{number}）。检查应用是否已发布、有接口权限且能编辑原表。")
            raise Stop(f"飞书请求未成功（{number}）。请核对原表、应用权限和字段格式。")
        if not auth:
            return body
        if not isinstance(body.get("data"), dict):
            raise Stop("飞书返回的数据不完整，无法继续核实。")
        return body["data"]

    def _pages(self, path, *, body=None, size=100):
        params = {"page_size": size}
        seen = set()
        while True:
            data = self._request("GET" if body is None else "POST", path, params=params, data=body)
            items = data.get("items")
            if not isinstance(items, list) or not isinstance(data.get("has_more"), bool):
                raise Stop("原表分页结果不完整，已停止检查。")
            yield from items
            if not data["has_more"]:
                return
            token = data.get("page_token")
            if not token or token in seen or len(seen) >= 199:
                raise Stop("未能检查原表全部记录，不允许写入。")
            params["page_token"] = token
            seen.add(token)

    def targets(self):
        node = self._request("GET", "/wiki/v2/spaces/get_node", params={"token": self.wiki})["node"]
        kind, token = node["obj_type"], identifier(node["obj_token"])
        if kind == "bitable":
            tables = self._pages(f"/bitable/v1/apps/{token}/tables")
            result = [Target(kind, token, identifier(t["table_id"]), t["name"]) for t in tables]
        elif kind == "sheet":
            sheets = self._request("GET", f"/sheets/v3/spreadsheets/{token}/sheets/query")["sheets"]
            result = []
            for sheet in sheets:
                if sheet.get("hidden") or not sheet.get("grid_properties"):
                    continue
                grid = sheet["grid_properties"]
                result.append(Target(kind, token, identifier(sheet["sheet_id"]), sheet["title"],
                                     int(grid["row_count"]), int(grid["column_count"])))
        else:
            raise Stop("这个知识库节点不是多维表格或电子表格，需要先确认原表链接。")
        if not result:
            raise Stop("没有找到可用的数据表，未创建任何新表。")
        return result

    @staticmethod
    def _base(target):
        return f"/bitable/v1/apps/{target.token}/tables/{target.table}"

    def plan(self, key):
        target = next((t for t in self.targets() if t.key == key), None)
        if not target:
            raise Stop("原表位置已变化。请重新选择原表并确认列名。")
        numeric_formulas = {}
        if target.kind == "bitable":
            columns = []
            kinds = {1: "text", 2: "number", 3: "select", 4: "multi", 5: "date", 20: "formula"}
            for field in self._pages(self._base(target) + "/fields"):
                kind = kinds.get(field["type"], "other")
                if field.get("ui_type") in ("Email", "Barcode", "Currency", "Rating", "Progress"):
                    kind = "other"
                props = field.get("property") or {}
                result_type = props.get("type")
                if kind == "formula" and isinstance(result_type, dict) and result_type.get("data_type") == 2:
                    numeric_formulas[field["field_id"]] = props.get("formula_expression")
                opts = props.get("options") or []
                columns.append(Column(field["field_name"], kind, field["field_id"],
                                      tuple(o["name"] for o in opts)))
        else:
            if not 1 <= target.width <= 100 or target.rows < 1:
                raise Stop("原表的网格范围需人工确认，不能用截断的表头写入。")
            rows = self._range(target, f"A1:{letter(target.width)}1")
            if not rows:
                raise Stop("没有读取到第一行表头。")
            columns = [Column(plain(value), "sheet", letter(i)) for i, value in enumerate(rows[0], 1)]
        return Plan(target, columns, numeric_formulas=numeric_formulas)

    def _range(self, target, cells):
        path = f"/sheets/v2/spreadsheets/{target.token}/values/{target.table}!{cells}"
        data = self._request("GET", path, params={"valueRenderOption": "UnformattedValue"})
        result = data["valueRange"]["values"]
        if not isinstance(result, list):
            raise Stop("电子表格未返回完整范围，已暂停。")
        return result

    @staticmethod
    def _sheet_fields(plan, cells):
        return {col.name: value for col, value in zip(plan.columns, cells or []) if col.name}

    def records(self, plan):
        """精简投影，不查询客户资料，也不在本地复制全表。"""
        target = plan.target
        columns = [plan.mapped[k] for k in LOOKUP]
        for mapping in (plan.mapped, *plan.scoped.values()):
            columns.extend(mapping[k] for k in MATCH_METRICS if k in mapping)
        if plan.platform_mode == "column":
            columns.append(plan.mapped["platform"])
        elif plan.platform_mode == "note":
            columns.append(plan.mapped["note"])
        if target.kind == "bitable":
            for item in self._pages(self._base(target) + "/records/search", size=500,
                                    body={"field_names": [c.name for c in columns]}):
                yield identifier(item["record_id"]), item["fields"]
        else:
            right = letter(1 + max(plan.columns.index(c) for c in columns))
            for first in range(2, target.rows + 1, 1000):
                end = min(first + 999, target.rows)
                for idx, row in enumerate(self._range(target, f"A{first}:{right}{end}"), first):
                    if row and any(item is not None for item in row):
                        yield str(idx), self._sheet_fields(plan, row)

    def append(self, plan, fields, operation):
        """只由人工确认入口调用。禁止自动重试，不覆盖已有记录。"""
        target = plan.target
        if target.kind == "bitable":
            data = self._request("POST", self._base(target) + "/records",
                                 params={"client_token": operation}, data={"fields": fields})
            return identifier(data["record"]["record_id"])
        width = 1 + max(i for i, col in enumerate(plan.columns) if col.name in fields)
        values = [fields.get(col.name, "") for col in plan.columns[:width]]
        data = self._request(
            "POST", f"/sheets/v2/spreadsheets/{target.token}/values_append",
            params={"insertDataOption": "INSERT_ROWS"},
            data={"valueRange": {
                "range": f"{target.table}!A1:{letter(width)}{target.rows}", "values": [values],
            }},
        )
        update = data["updates"]
        match = re.fullmatch(re.escape(target.table) + r"!A(\d+):[A-Z]+(\d+)", update["updatedRange"])
        if (not match or match[1] != match[2] or int(match[1]) < 2 or update["updatedRows"] != 1):
            raise Stop("飞书未返回可核实的单行位置。")
        return match[1]

    def read(self, plan, ref):
        target = plan.target
        if target.kind == "bitable":
            record = self._request("GET", self._base(target) + "/records/" + identifier(ref))["record"]
            if record["record_id"] != ref:
                raise Stop("回读位置与回执不一致。")
            return record["fields"]
        row = int(ref)
        rows = self._range(target, f"A{row}:{letter(len(plan.columns))}{row}")
        if len(rows) != 1:
            raise Stop("未回读到指定的原表行。")
        return self._sheet_fields(plan, rows[0])
