"""单独授权读取一张线索视图，内存中按实播归集。仅在运营选用后把整场汇总给复盘。"""
import secrets
import threading
import time

import requests

from .columns import digest
from .fields import Stop, now
from .lead_access import OPEN, Probe, target
from .lead_binding import ENABLE, PERSIST, READ, LeadBinding, grant
from .lead_cells import allowed, cell, type_label, time_cell_state
from .lead_names import HostNames, NameRules
from .lead_rules import FOLLOWUPS, LIVE_CARDS, LeadTally, live_card, live_prefix, summary_lines
from .local import read_json, windows_protect, write_json

NAMES = {
    "进电时间":("进电时间",), "卡号":("卡号",), "线上账号来源":("线上账号来源",),
    "主播归属":("主播归属","归属主播"), "有效":("有效",),
    "手机号归属地":("手机号归属地","手机号码归属地","手机归属地","号码归属地"),
    "重复判定":("重复判定","重复判断"), "年龄":("年龄",),
}
NOTES = {key:(key, key+"记录", name+"次跟进", name+"次跟进记录", short+"追")
         for key,name,short in zip(FOLLOWUPS,"首二三四五六","一二三四五六")}
NOTES["首追"] += ("一次跟进","初次跟进","首次跟进情况","第一次跟进")
OPTIONAL = {"重复判定", "年龄", *FOLLOWUPS}


def mapping(types, notes, confirm_host=False):
    fields, skipped = {}, []
    for label, aliases in (NAMES | (NOTES if notes else {})).items():
        matches = [v for v in dict.fromkeys(aliases) if v in types]
        if len(matches) == 1:
            field = matches[0]
            kind, ui = types[field]
            if allowed(label,kind,ui,confirm_host=confirm_host):
                fields[label] = field
                continue
            if label not in OPTIONAL:
                raise Stop(f"「{label}」为{type_label(kind)}，不能用于本次汇总，未查询记录。请核对字段类型及读取范围。")
        if label not in OPTIONAL:
            raise Stop(f"无法唯一识别可用的「{label}」列，未查询记录。请核对列名与类型。")
        skipped.append(label)
    return fields, skipped


def signature(rows):
    return digest([[row.get(k) for k in ("actual_key","date","start","duration","account","host","platform")]
                   for row in rows])


class ViewProbe(Probe):
    scopes = READ

    def __init__(self, source, credentials, http, sessions, notes, confirm_host=False, cards=LIVE_CARDS,
                 discover=False, rules=None):
        super().__init__(source,credentials,http)
        self.notes = notes
        self.confirm_host = confirm_host
        self.signature = signature(sessions)
        self.tally = LeadTally(sessions, cards, rules.data["accounts"] if rules else ())
        self.names = HostNames(rules) if rules and confirm_host else None
        self.stopped = threading.Event()
        self.discover = discover
        self.options = None
        self.resume = self.timer = None
        self.new_grant = self.bound = self.renew = None
        self.retried = False

    def on_authorized(self, info, app):
        if self.scopes == PERSIST:
            self.new_grant = grant(info,app,self.source,self.notes)
        else:
            super().on_authorized(info,app)

    def request(self, method, url, **params):
        if self.stopped.is_set():
            raise Stop("已取消同步。")
        if self.bound and url.startswith(OPEN+"/"):
            # 只重试一次只读请求。翻页或等待选卡期间，旧访问凭证也可能到期。
            params["headers"] = {"Authorization":"Bearer "+self.bound["access"]}
            data = super().request(method,url,**params)
            if data.get("code") not in (99991677,99991668,99991663,20005,20006):
                return data
            if self.retried:
                raise Stop("飞书未接受新凭证，请展开线索状态，重新授权。")
            self.retried = True
            self.bound = self.renew(self.bound,force=True)
            return self.request(method,url,**params)
        return super().request(method,url,**params)

    def on_field(self, field):
        if self.discover and field.get("field_name") == "卡号" and field.get("type") in (3,4):
            options = (field.get("property") or {}).get("options")
            if isinstance(options,list) and options and all(isinstance(o,dict) and isinstance(o.get("name"),str) for o in options):
                self.options = [o["name"] for o in options]

    def on_fields(self, token, path, types, names):
        columns, skipped = mapping(types, self.notes, self.confirm_host)
        if self.discover:
            field = columns["卡号"]
            options = self.options
            if options is None:
                # 文本列等没有选项列表时，只用卡号逐页发现候选。确认前不读取跟进或其他列。
                options = (cell("卡号",row.get(field),types[field][0]) for row in self.pages(token,path,[field]))
            choices = list(dict.fromkeys(name.strip() for name in options
                                         if live_prefix(name) and name.strip() not in self.tally.cards))
            if choices:
                self.resume = (token,path,types,columns,skipped)
                return dict(state="cards",candidates=choices,cards=list(self.tally.cards))
        return self.collect(token,path,types,columns,skipped)

    def pages(self, token, path, names):
        # 带 filter/sort 的查询会忽略指定视图，只允许 view_id 和核对过的列。
        body = {"field_names":names,"view_id":self.source[2]}
        params = {"page_size":500}
        ids, pages = set(), set()
        while True:
            if self.stopped.is_set():
                raise Stop("已停止核对。")
            obj = self.request("POST", OPEN+path+"/records/search", params=params.copy(), json=body,
                               headers={"Authorization":"Bearer "+token})
            code = obj.get("code")
            if code != 0:
                number = str(code) if type(code) is int else "未知"
                raise Stop(f"查询线索记录失败（{number}）。请核对「根据条件搜索记录」用户身份权限和视图权限。")
            page = obj.get("data")
            items = page.get("items") if isinstance(page,dict) else None
            if (not isinstance(items,list) or not isinstance(page.get("has_more"),bool)
                    or len(items)>500 or (not items and page["has_more"])):
                raise Stop("无法核实完整的分页结果，本次汇总已停用。")
            for item in items:
                ref = item.get("record_id") if isinstance(item,dict) else None
                if not isinstance(ref,str) or not ref or not isinstance(item.get("fields"),dict):
                    raise Stop("线索记录格式不完整，无法确认本次汇总。")
                if ref in ids:
                    raise Stop("不同分页出现重复记录编号，请重新刷新。")
                ids.add(ref)
                yield item["fields"]
            if not page["has_more"]:
                break
            cursor = page.get("page_token")
            if not isinstance(cursor,str) or not cursor or cursor in pages:
                raise Stop("无法核对下一页，未采用部分统计。")
            pages.add(cursor)
            params["page_token"] = cursor
        if not ids:
            raise Stop("指定视图没有返回可见记录，请检查账号和视图权限。不能据此判定零线索。")
    def collect(self, token, path, types, columns, skipped):
        card_field=columns["卡号"]
        personnel = self.names if types[columns["主播归属"]][0] == 11 else None
        for fields in self.pages(token,path,list(columns.values())):
            card=cell("卡号",fields.get(card_field),types[card_field][0])
            if live_card(card,self.tally.cards) is None:
                self.tally.add({"卡号":card})
                continue
            row={"卡号":card}
            row.update({key:cell(key,fields.get(name),types[name][0],confirm_host=self.confirm_host)
                        for key,name in columns.items() if key!="卡号"})
            status=time_cell_state(fields,columns["进电时间"],row["进电时间"])
            self.tally.add(row,empty_time_reason=status,personnel=personnel)
        return dict(state="done",audit=dict(self.tally.audit),skipped=skipped,cards=list(self.tally.cards),
                    updated=now().strftime("%Y-%m-%d %H:%M"),batch=secrets.token_urlsafe(24))


class ReviewLeads:
    def __init__(self, store, history):
        self.store, self.history = store, history
        self.lock = threading.Lock()
        self.active = self.batch = None
        self.binding = LeadBinding(store)
        self.batch_key = self.batch_names = None

    def source(self):
        path = self.store.root / "config" / "lead-view.dpapi"
        return windows_protect(path.read_bytes(),decrypt=True).decode("utf8") if path.is_file() else ""

    def site(self):
        try:
            source = self.source()
            if source:
                return target(source)[3]
            return self.binding.load("")["source"][3] if self.binding.path.exists() else ""
        except (OSError, ValueError, Stop):
            return ""

    def status(self, data=None):
        if not self.binding.path.exists():
            return {"state":"off"}
        try:
            saved = self.binding.load(self.source())
            return {"state":"ready","notes":saved["notes"]}
        except (OSError, ValueError, Stop):
            return {"state":"renew"}

    def disconnect(self, data):
        if data.get("confirmed") is not True:
            raise Stop("请确认要在本机解除飞书线索表绑定。")
        probe = self.active
        if probe:
            probe.stopped.set()
        with self.lock:
            self._close()
            self.batch = self.batch_key = self.batch_names = None
            self.binding.forget()
        return {"state":"off"}

    def _card_config(self, source):
        return self.store.root / "config" / "lead-cards" / (digest(source)+".json")

    def cards(self, source=None):
        if source is None:
            if not self.site():
                return LIVE_CARDS
            url = self.source()
            source = target(url) if url else self.binding.load("")["source"]
        path = self._card_config(source)
        if not path.is_file():
            return LIVE_CARDS
        saved = read_json(path)
        if not isinstance(saved,list) or not all(isinstance(n,str) and live_prefix(n) for n in saved):
            raise Stop("本机确认的直播卡号格式异常，请核对配置。")
        return tuple(dict.fromkeys((*LIVE_CARDS,*saved)))

    def _expire(self, ticket):
        with self.lock:
            if self.active and self.active.ticket == ticket and self.active.resume:
                self._close()

    def client(self):
        http = requests.Session()
        http.trust_env = False
        return http

    def _close(self):
        if self.active:
            if self.active.timer:
                self.active.timer.cancel()
            self.active.resume = None
            self.active.new_grant = self.active.bound = self.active.renew = None
            self.active.http.close()
            self.active.device = self.active.ticket = ""
            self.active = None

    def begin(self, data):
        if data.get("confirmed") is not True or type(data.get("notes")) is not bool:
            raise Stop("请先确认本次视图和读取范围。")
        remember = data.get("remember") is True
        if remember and (data.get("confirm_host") is not True or data.get("discover_cards") is not True):
            raise Stop("请先确认要读取的线索范围。")
        with self.lock:
            at = time.monotonic()
            if self.active and at < self.active.expires:
                raise Stop("已有授权在等待确认，请回到原页面或等授权过期后重试。")
            self._close()
            url = data.get("url") or self.source()
            if not isinstance(url,str) or not url:
                raise Stop("请提供包含 table 和 view 的线索表链接。")
            source = target(url.strip())
            if remember and self.source() and source != target(self.source()):
                raise Stop("请使用工作台已配置的线索表。")
            rows = self.history.sessions()
            if not rows:
                raise Stop("请先在复盘页刷新飞书实播。")
            cards=self.cards(source)
            rules = NameRules(self.store, source)
            self.active = ViewProbe(source, self.store.credentials, self.client(), rows, data["notes"],
                                    confirm_host=data.get("confirm_host") is True,cards=cards,
                                    discover=data.get("discover_cards") is True,rules=rules)
            if remember:
                self.active.scopes = PERSIST
            try:
                return self.active.begin(at)
            except Stop as exc:
                self._close()
                if remember and "未能发起授权" in str(exc):
                    raise Stop(ENABLE) from None
                raise
            except Exception:
                self._close()
                raise

    def _ask_cards(self, probe, at):
        if probe.timer is None:
            probe.expires=at+300
            probe.timer=threading.Timer(300,self._expire,args=(probe.ticket,))
            probe.timer.daemon=True
            probe.timer.start()
        return {**probe.last, "ticket":probe.ticket}

    def sync(self, data):
        """使用已授予的绑定。客户端不能传入另一张表或静默扩大字段范围。"""
        change = "notes" in data
        if set(data)-{"notes","confirmed"} or (change and
                (data.get("confirmed") is not True or type(data["notes"]) is not bool)):
            raise Stop("请在飞书线索设置里确认读取范围。")
        with self.lock:
            url = self.source()
            saved = self.binding.load(url)
            now_tick = time.monotonic()
            if self.active and now_tick < self.active.expires:
                if (not change and self.active.resume and self.active.bound
                        and self.active.bound["key"] == saved["key"]):
                    return self._ask_cards(self.active,now_tick)
                raise Stop("还有一次同步待确认，请先完成或取消。")
            self._close()
            rows = self.history.sessions()
            if not rows:
                raise Stop("请先刷新飞书实播，再点「关联飞书线索」。")
            source = tuple(saved["source"])
            notes = data.get("notes",saved["notes"])
            rules = NameRules(self.store, source)
            probe = ViewProbe(source,self.store.credentials,self.client(),rows,notes,
                              confirm_host=True,cards=self.cards(source),discover=True,rules=rules)
            self.active = probe
            probe.ticket = secrets.token_urlsafe(32)
            try:
                probe.renew = lambda record, **kw: self.binding.renew(self.source(),record,probe.request,**kw)
                probe.bound = probe.renew(saved)
                probe.last = probe.metadata(probe.bound["access"])
                if probe.last["state"] == "cards":
                    return self._ask_cards(probe,time.monotonic())
                self._complete(probe,probe.last)
                return probe.last
            finally:
                if not probe.timer:
                    self._close()

    def cancel(self, data):
        probe = self.active
        if probe:
            probe.validate(data.get("ticket"))
            probe.stopped.set()
            with self.lock:
                if self.active is probe:
                    self._close()
        return {"state":"cancelled"}

    def poll(self, data):
        with self.lock:
            probe = self.active
            if not probe:
                raise Stop("此次核验已结束，请重新授权。")
            ticket = data.get("ticket")
            probe.validate(ticket)
            try:
                at = time.monotonic()
                result = probe.poll(ticket,at)
                if result["state"] == "pending":
                    return result
                if result["state"] == "cards":
                    return self._ask_cards(probe,at)
                self._complete(probe,result)
            except Exception:
                self._close()
                raise
            self._close()
            return result

    def _complete(self, probe, result, additions=()):
        if probe.stopped.is_set():
            raise Stop("已取消本次核验。")
        if probe.signature != signature(self.history.sessions()):
            raise Stop("核验期间实播数据发生改变，请重新核对。")
        results = {key:probe.tally.summary(key) for key in probe.tally.totals}
        if probe.new_grant:
            configured = self.source()
            if configured and target(configured) != probe.source:
                raise Stop("线索视图已变更，请重新授权。")
            self.binding.connect(probe.new_grant)
        if probe.bound:
            latest = self.binding.load(self.source())
            if latest["key"] != probe.bound["key"] or latest["notes"] != probe.bound["notes"]:
                raise Stop("飞书绑定已更改，请重新同步。")
            if latest["notes"] != probe.notes:
                self.binding.set_notes(self.source(),latest["key"],probe.notes)
        if additions:
            saved=[name for name in probe.tally.cards if name not in LIVE_CARDS]
            write_json(self._card_config(probe.source),saved)
        linked = probe.bound or probe.new_grant
        self.batch_key = linked["key"] if linked else None
        self.batch_names = probe.names if linked else None
        if self.batch_names:
            result["suggested_hosts"] = sum(bool(row["suggested"]) for row in self.batch_names.options()["rows"])
        result["automatic"] = bool(linked)
        result["notes"] = probe.notes
        self.batch = (result.copy(),probe.signature,results)

    def choose(self, data):
        with self.lock:
            probe=self.active
            if not probe or probe.resume is None:
                raise Stop("选择已结束，请重新授权核对。")
            probe.validate(data.get("ticket"))
            if time.monotonic() >= probe.expires:
                self._close()
                raise Stop("本次卡号选择已过期，请重新授权核对。")
            selected=data.get("cards")
            if (data.get("confirmed") is not True or not isinstance(selected,list)
                    or any(not isinstance(n,str) or n not in probe.last["candidates"] for n in selected)
                    or len(selected)!=len(set(selected))):
                raise Stop("请只确认本次发现的卡号。")
            try:
                probe.tally.cards=(*probe.tally.cards,*selected)
                result=probe.collect(*probe.resume)
                self._complete(probe,result,selected)
                return result
            finally:
                self._close()

    def _name_choices(self, data):
        names = self.batch_names
        if (not names or self.active or not self.batch or self.batch[0]["batch"] != data.get("batch")
                or self.binding.load(self.source())["key"] != self.batch_key
                or self.batch[1] != signature(self.history.sessions()) or names.rules.read() != names.rules.data):
            raise Stop("同步结果已改变，请更新飞书线索后再核对主播。")
        return names

    def names(self, data):
        with self.lock:
            return self._name_choices(data).options()

    def save_names(self, data):
        if data.get("confirmed") is not True or set(data) != {"batch","confirmed","hosts"}:
            raise Stop("请先确认飞书姓名和直播名的对应关系。")
        with self.lock:
            self._name_choices(data).save(data["hosts"])
            self.batch = self.batch_key = self.batch_names = None
        return {"state":"saved"}

    def pending_names(self, key, batch):
        if self.batch and self.batch[0]["batch"] == batch and self.batch_names:
            return self.batch_names.pending[key]
        return 0

    def _checked_batch(self, rows, batch):
        current = self.batch
        if not current or current[0]["batch"] != batch:
            raise Stop("本次线索汇总已失效，请重新核对。")
        if self.batch_key:
            saved = self.binding.load(self.source())
            if saved["key"] != self.batch_key or saved["notes"] != current[0]["notes"]:
                raise Stop("本次线索汇总已失效，请重新核对。")
        if self.batch_names and self.batch_names.rules.read() != self.batch_names.rules.data:
            raise Stop("主播对应已更新，本次线索汇总已失效，请重新同步。")
        info, stamp, totals = current
        if signature(rows) != stamp:
            raise Stop("实播已变化，请重新核对线索。")
        return info, totals

    def _latest(self, rows):
        if not self.batch:
            return None
        try:
            return self._checked_batch(rows, self.batch[0]["batch"])
        except (Stop, OSError, ValueError):
            return None

    def recent(self, rows):
        """只提供手动沿用入口，单次授权不跨页面。使用时 lookup 会再次验证。"""
        if not self.lock.acquire(blocking=False):
            return None
        try:
            latest = self._latest(rows) if self.batch_key else None
            if not latest:
                return None
            info, _ = latest
            return {key:info[key] for key in ("batch","updated","suggested_hosts") if key in info}
        finally:
            self.lock.release()

    def dashboard_counts(self, rows):
        """只读本进程最近一次成功核对的匿名场次汇总。rows 必须是筛选前的完整实播快照。"""
        with self.lock:
            latest = self._latest(rows)
        if not latest:
            return None
        info, totals = latest
        # 未匹配的场次不填零，归属地不完整的有效线索保留 weighted=None。
        fields = ("gross", "yes", "pending", "focus", "weighted")
        return {"updated":info["updated"],
                "totals":{key:{field:counts[field] for field in fields}
                          for key,counts in totals.items() if counts}}

    def lookup(self, key, rows, batch):
        info, totals = self._checked_batch(rows, batch)
        result = totals.get(key)
        if not result:
            return None, "本场未找到唯一匹配的直播进电。未匹配不代表零线索。"
        text = f"公司线索表 · {info['updated']} · 仅计本视图中账号、进电时段、主播唯一匹配的直播进电。重复客户照计。\n"
        text += summary_lines(result)
        if info["skipped"]:
            text += "\n已略过未核实的" + "、".join(info["skipped"]) + "列。"
        return result,text
