"""个人身份的飞书授权与指定视图表头读取。默认只使用当次授权。"""
import re
import secrets
from urllib.parse import parse_qs, urlsplit

import requests

from .feishu import BASE as OPEN, identifier, wiki_token
from .fields import Stop

ACCOUNT = "https://accounts.feishu.cn"
SCOPES = "wiki:node:read base:field:read"
CANDIDATE = re.compile(r"日期|时间|账号|帐号|平台|来源|渠道|线索|意向|判定|有效|无效|跟进|状态|场次|主播|直播|咨询|进线|登记")
PRIVATE = re.compile(r"姓名|手机|电话|号码|详情|正文|备注|内容|记录|昵称|地址|微信号|客户名|联系人|描述|[0-9]{7}")


def target(url):
    wiki = wiki_token(url)
    parts = urlsplit(url)
    query = parse_qs(parts.query)
    table, view = query.get("table", []), query.get("view", [])
    if (len(table) != 1 or not re.fullmatch("tbl[A-Za-z0-9]+", table[0]) or
            len(view) != 1 or not re.fullmatch("vew[A-Za-z0-9]+", view[0])):
        raise Stop("请使用含 table 和 view 的多维表格知识库链接。")
    return wiki, table[0], view[0], parts.hostname


class Probe:
    scopes = SCOPES
    sample = False

    def __init__(self, source, credentials, http):
        self.source = source
        self.credentials = credentials
        self.http = http
        self.ticket = self.device = ""
        self.last = None
        self.expires = 0
        self._table_url = None

    def _allowed(self, method, url, args):
        """即使应用权限日后扩大，个人线索授权也只用于原视图查询。"""
        if method == "POST" and url == ACCOUNT + "/oauth/v1/device_authorization":
            scope = args.get("data", {}).get("scope")
            return (scope == self.scopes and
                    set(scope.split()) <= set(SCOPES.split()) | {"base:record:retrieve", "offline_access"})
        if method == "POST" and url == ACCOUNT + "/oauth/v3/token":
            return args.get("data", {}).get("grant_type") in (
                "urn:ietf:params:oauth:grant-type:device_code", "refresh_token")
        params = args.get("params", {})
        if method == "GET" and url == OPEN + "/wiki/v2/spaces/get_node":
            return params == {"token": self.source[0]}
        if not self._table_url:
            return False
        if method == "GET" and url == self._table_url + "/fields":
            return params.get("view_id") == self.source[2] and set(params) <= {"view_id","page_size","page_token"}
        if method == "POST" and url == self._table_url + "/records/search":
            body = args.get("json", {})
            return ("base:record:retrieve" in self.scopes.split()
                    and set(params) <= {"page_size","page_token"}
                    and set(body) == {"view_id","field_names"} and body["view_id"] == self.source[2]
                    and isinstance(body["field_names"],list) and bool(body["field_names"]))
        return False

    def request(self, method, url, **params):
        if not self._allowed(method, url, params):
            raise Stop("公司线索表仅限只读查询，已拦截超出授权范围的操作。")
        try:
            response = self.http.request(method, url, **params, allow_redirects=False, timeout=(5, 15))
            value = response.json()
        except (requests.RequestException, ValueError):
            raise Stop("飞书连接中断，请重新测试。") from None
        if not isinstance(value, dict):
            raise Stop("飞书未返回可识别的结果。")
        return value

    def begin(self, at):
        if self.device and at < self.expires:
            raise Stop("已有授权在等待确认，请回到原页面，或等待 10 分钟后重试。")
        self.ticket = self.device = ""
        self.last = None
        app, secret = self.credentials()
        info = self.request("POST", ACCOUNT + "/oauth/v1/device_authorization",
                            auth=(app, secret), data={"client_id":app,"scope":self.scopes})
        url = info.get("verification_uri_complete", "")
        parsed = urlsplit(url)
        if info.get("error") or not info.get("device_code"):
            raise Stop("飞书未能发起授权。请在个人自建应用中检查所需的用户身份权限。")
        if parsed.scheme != "https" or parsed.netloc != "accounts.feishu.cn":
            raise Stop("授权入口与预期不符，已停止。")
        ttl = min(600, int(info.get("expires_in", 600)))
        self.interval = max(5, int(info.get("interval", 5)))
        self.next = at + self.interval
        self.expires = at + ttl
        self.device = info["device_code"]
        self.ticket = secrets.token_urlsafe(32)
        return {"url":url, "ticket":self.ticket, "seconds":ttl}

    def validate(self, ticket):
        if not self.ticket or not isinstance(ticket, str) or not secrets.compare_digest(ticket, self.ticket):
            raise Stop("没有正在进行的测试，请重新开始。")

    def cancel(self, ticket):
        self.validate(ticket)
        self.device = self.ticket = ""
        self.last = None
        return {"state":"cancelled"}

    def poll(self, ticket, at):
        self.validate(ticket)
        if self.last is not None:
            return self.last
        if not self.device or at >= self.expires:
            self.cancel(ticket)
            raise Stop("本次授权已结束，请重新开始。")
        if at < self.next:
            return {"state":"pending"}
        app, secret = self.credentials()
        info = self.request("POST", ACCOUNT + "/oauth/v3/token", data={
            "client_id":app, "client_secret":secret, "device_code":self.device,
            "grant_type":"urn:ietf:params:oauth:grant-type:device_code"})
        error = info.get("error")
        if error in ("authorization_pending", "slow_down"):
            if error == "slow_down":
                self.interval += 5
            self.next = at + self.interval
            return {"state":"pending"}
        self.device = ""
        if error == "access_denied":
            raise Stop("本次未授权，已停止。")
        if error == "expired_token":
            raise Stop("飞书授权已过期，请重新开始。")
        if error or not info.get("access_token") or str(info.get("token_type","Bearer")).lower() != "bearer":
            raise Stop("未取得本次授权，请核对个人应用的用户身份权限与授权页提示。")
        try:
            self.on_authorized(info,app)
            self.last = self.metadata(info["access_token"])
            return self.last
        finally:
            info.clear()
            self.http.cookies.clear()

    def on_authorized(self, info, app):
        if info.get("scope") and not set(self.scopes.split()) <= set(info["scope"].split()):
            raise Stop("未授权所需的全部只读权限，请检查个人应用的用户身份权限。")

    def metadata(self, token):
        wiki, table, view, _ = self.source

        def read(path, params, stage):
            data = self.request("GET", OPEN + path, params=params, headers={"Authorization":"Bearer "+token})
            code = data.get("code")
            if code == 99991672:
                raise Stop(stage+"失败（99991672）。请在个人自建应用中检查用户身份权限及发布状态。")
            if code == 131006:
                raise Stop(stage+"失败（131006）。当前用户身份无法通过接口访问这个知识库节点，请核对账号与外部协作权限。")
            if code != 0 or not isinstance(data.get("data"),dict):
                number = str(code) if type(code) is int else "无返回码"
                raise Stop(stage+"失败（"+number+"）。请检查分享范围、表格高级权限或视图是否有效。")
            return data["data"]

        node = read("/wiki/v2/spaces/get_node", {"token":wiki}, "读取知识库节点")["node"]
        if node.get("obj_type") != "bitable":
            raise Stop("链接没有指向多维表格。")
        path = f"/bitable/v1/apps/{identifier(node['obj_token'])}/tables/{table}/fields"
        self._table_url = OPEN + path.removesuffix("/fields")
        params = {"view_id":view, "page_size":100}
        names, seen, count, types = [], set(), 0, {}
        while True:
            page = read(path, params.copy(), "读取表头")
            if not isinstance(page.get("items"),list) or not isinstance(page.get("has_more"),bool):
                raise Stop("字段列表不完整，已停止。")
            for field in page["items"]:
                name = field["field_name"]
                self.on_field(field)
                types[name] = (field.get("type"),field.get("ui_type"))
                if CANDIDATE.search(name) and not PRIVATE.search(name) and len(name) <= 42:
                    names.append(name)
                count += 1
            if not page["has_more"]:
                break
            cursor = page.get("page_token")
            if not cursor or cursor in seen or len(seen) >= 30:
                raise Stop("无法核实表头分页。")
            seen.add(cursor)
            params["page_token"] = cursor
        if not count:
            raise Stop("知识库节点可读，但没有返回可见字段。请核对视图或高级权限。")
        return self.on_fields(token, path.removesuffix("/fields"), types, names)

    def on_field(self, field):
        pass

    def on_fields(self, token, path, types, names):
        return {"state":"done", "count":len(types), "fields":names}
