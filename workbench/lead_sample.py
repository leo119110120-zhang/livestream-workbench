"""一次性核对指定视图的四个字段，内存中计算可匹配性，只返回统计。"""
import json
import sys
import time

import requests

from .fields import Stop
from .lead_cells import HOST, allowed, cell, type_label, time_cell_state
from .lead_rules import SessionIndex, normalized, time_reason
from .lead_check import CheckServer, OPEN, Probe, SCOPES, target
from .local import Store, home_dir
from .register import Register
from .review_history import History

COLUMNS = ("进电时间", "线上账号来源", "主播归属", "有效")
LIMIT = 50


def summarize(rows, sessions):
    index = SessionIndex(sessions)
    result = dict(total=len(rows), match=0, no_time=0, no_account=0, no_host=0, conflict=0,
                  ambiguous=0, out_of_slot=0, valid_present=0, time_only=0, time_midnight=0, candidate=0,
                  time_blank=0,time_omitted=0,time_unsupported=0,time_no_year=0,time_date_only=0,time_invalid=0)
    for item in rows:
        if normalized(item.get("有效")):
            result["valid_present"] += 1
        reason, _ = index.locate(item)
        if reason == "no_host" and len(index.windows(item)[1]) == 1:
            result["candidate"] += 1
        if reason == "no_time":
            detail = item.get("_time_state") or time_reason(item.get("进电时间"))
            result[detail] += 1
        result[reason] += 1
    return result


class SampleProbe(Probe):
    sample = True
    confirm_host = False
    scopes = SCOPES + " base:record:retrieve"

    def __init__(self, source, credentials, http, sessions):
        super().__init__(source, credentials, http)
        self.sessions = sessions

    def on_fields(self, token, path, types, names):
        labels, selected, skipped = {}, [], []
        for key in COLUMNS:
            if key not in types:
                raise Stop(f"当前视图缺少「{key}」，没有查询记录。")
            kind, ui = types[key]
            labels[key] = type_label(kind)
            if allowed(key, kind, ui, confirm_host=self.confirm_host):
                selected.append(key)
            elif key == HOST and self.confirm_host:
                skipped.append(key)
            else:
                raise Stop(f"「{key}」为{labels[key]}，当前范围不支持，未查询记录。请刷新新版核验页。")
        slots = self.sessions()
        if not slots:
            raise Stop("缺少同机实播数据，请先在直播复盘页面刷新飞书实播。")
        # Feishu ignores view_id if a custom filter or sort is supplied. Keep the exact view.
        obj = self.request("POST", OPEN+path+"/records/search", params={"page_size":LIMIT},
                           json={"view_id":self.source[2],"field_names":selected},
                           headers={"Authorization":"Bearer "+token})
        code = obj.get("code")
        if code != 0:
            number = str(code) if type(code) is int else "未知"
            raise Stop(f"表头可读，查询记录失败（{number}）。请核对用户身份的「根据条件搜索记录」和表格高级权限。")
        data = obj.get("data") or {}
        items = data.get("items")
        if not isinstance(items,list) or len(items)>LIMIT or not isinstance(data.get("has_more"),bool):
            raise Stop("飞书未返回可核实的样本，已停止。")
        if not items:
            raise Stop("当前视图没有返回可见记录，请核对视图和高级权限。不能据此判定为零线索。")
        rows = []
        for item in items:
            if not isinstance(item,dict) or not isinstance(item.get("fields"),dict):
                raise Stop("缺少可核实的字段，已停止。")
            fields=item["fields"]
            row={k:cell(k,fields.get(k),types[k][0],confirm_host=self.confirm_host) for k in selected}
            row["_time_state"]=time_cell_state(fields,"进电时间",row["进电时间"])
            rows.append(row)
        return {"state":"done", "stats":summarize(rows,slots), "types":labels, "more":data["has_more"],
                "skipped":skipped,"present":{k:sum(bool(normalized(row[k])) for row in rows) for k in selected}}


class ConsoleProbe(SampleProbe):
    """仅向本机测试进程报告固定格式的样本计数、字段类型和安全错误。"""
    def on_fields(self, token, path, types, names):
        labels={k:type_label(types[k][0]) if k in types else "缺列" for k in COLUMNS}
        print("四列表头核对", json.dumps(labels,ensure_ascii=False), flush=True)
        return super().on_fields(token,path,types,names)

    def begin(self, at):
        try:
            result = super().begin(at)
        except Stop:
            print("只读核验未能发起授权，未查询记录。", flush=True)
            raise
        print("只读核验等待飞书确认。", flush=True)
        return result

    def poll(self, ticket, at):
        new = self.last is None
        try:
            result = super().poll(ticket, at)
        except Stop as err:
            if self.ticket and self.ticket == ticket:
                print("只读核验",str(err),flush=True)
            raise
        if new and result["state"] == "done":
            print("本机样本统计",json.dumps(result,ensure_ascii=False),flush=True)
        return result


if __name__ == "__main__":
    location = target(sys.stdin.readline().strip())
    store = Store(home_dir())
    actuals = History(store,Register(store))
    with requests.Session() as http:
        http.trust_env = False
        probe = ConsoleProbe(location,store.credentials,http,actuals.sessions)
        with CheckServer(probe, port=8788) as server:
            server.timeout = 5
            deadline = time.monotonic()+7200
            while time.monotonic() < max(deadline,probe.expires):
                server.handle_request()
