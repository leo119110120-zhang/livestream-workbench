"""仅在本机核对直播名。只保留本轮候选计数和经用户确认的名称关系。"""
import json
import re
from collections import Counter, defaultdict

from .columns import digest
from .fields import Stop
from .lead_rules import normalized
from .local import atomic_write, windows_protect
from .schedule_rules import HOSTS


def _label(name):
    return (isinstance(name, str) and 0 < len(name) <= 80 and name == name.strip()
            and name.isprintable() and not re.search(r"@|\d{7}|^(?:ou_|on_|https?://)", normalized(name)))


def _verify(data):
    if (not isinstance(data, dict) or set(data) != {"accounts", "hosts"}
            or not isinstance(data["accounts"], list) or not isinstance(data["hosts"], dict)):
        raise Stop("无法辨认本机的名称对应设置。")
    for pair in data["accounts"]:
        if (not isinstance(pair, dict) or set(pair) != {"platform", "source", "account"}
                or pair["platform"] != "视频号" or not all(_label(n) for n in pair.values())):
            raise Stop("请检查视频号名称对应设置。")
    seen = set(HOSTS)
    for host, label in data["hosts"].items():
        if host not in HOSTS or not _label(label) or normalized(label) in seen:
            raise Stop("同一个飞书姓名只能对应一个直播名。")
        seen.add(normalized(label))


class NameRules:
    """不同线索视图的对应关系互不通用，跟随当前 Windows 用户。"""
    def __init__(self, store, source):
        self.scope = digest(source)
        self.path = store.root / "config" / "lead-names" / (self.scope + ".dpapi")
        self.data = self.read()

    def read(self):
        if not self.path.is_file():
            return {"accounts": [], "hosts": {}}
        try:
            payload = json.loads(windows_protect(self.path.read_bytes(), decrypt=True))
        except (OSError, ValueError):
            raise Stop("本机名称对应设置无法读取，请检查后重新同步。") from None
        if not isinstance(payload, dict) or payload.get("scope") != self.scope:
            raise Stop("名称对应设置与当前线索表不一致。")
        data = payload.get("data")
        _verify(data)
        return data

    def save(self, *, accounts=None, hosts=None):
        if self.read() != self.data:
            raise Stop("名称对应已更新，请重新同步。")
        data = self.data.copy()
        if accounts is not None:
            data["accounts"] = accounts
        if hosts is not None:
            data["hosts"] = hosts
        _verify(data)
        payload = json.dumps({"scope": self.scope, "data": data}, ensure_ascii=False).encode("utf8")
        atomic_write(self.path, windows_protect(payload))
        self.data = data


class HostNames:
    """仅在卡号已确认、账号和时段唯一时观察人员列。建议不参与归属。"""
    def __init__(self, rules):
        self.rules = rules
        self.saved = rules.data["hosts"]
        self.confirmed = {normalized(name): host for host, name in self.saved.items()}
        self.labels = {normalized(name): name for name in self.saved.values()}
        self.counts = defaultdict(Counter)
        self.pending = Counter()

    def resolve(self, value, expected, key):
        name = normalized(value)
        if expected not in HOSTS or not key or not isinstance(value, str) or not _label(value.strip()):
            return name
        if name in HOSTS:
            if name == expected:
                self.counts[expected][name] += 1
            return name
        self.labels.setdefault(name, value.strip())
        self.counts[expected][name] += 1
        if name in self.confirmed:
            return self.confirmed[name]
        if expected not in self.saved:
            self.pending[key] += 1
        return name

    def _choices(self, host):
        counts = self.counts[host]
        names = [n for n, _ in counts.most_common() if n in self.labels]
        current = normalized(self.saved.get(host, ""))
        if current and current not in names:
            names.append(current)
        return names

    def _suggest(self, host, names):
        # 双向均为唯一最高且至少有两条，才在核对窗口标记建议。姓名相同已可直接匹配。
        counts = self.counts[host]
        if not names or host in self.saved or counts[host]:
            return ""
        first = names[0]
        total = counts[first]
        if (total < 2 or first in self.confirmed or (len(names) > 1 and total == counts[names[1]])
                or any(other != host and self.counts[other][first] >= total for other in HOSTS)):
            return ""
        return first

    def options(self):
        rows = []
        for host in HOSTS:
            names = self._choices(host)
            suggestion = self._suggest(host, names)
            rows.append(dict(host=host, exact=self.counts[host][host], current=self.saved.get(host, ""),
                             suggested=self.labels.get(suggestion, ""),
                             choices=[dict(name=self.labels[n], count=self.counts[host][n]) for n in names]))
        return {"accounts": self.rules.data["accounts"], "rows": rows}

    def save(self, selections):
        if not isinstance(selections, dict) or set(selections) != set(HOSTS):
            raise Stop("请核对全部直播名后再保存。")
        hosts = {}
        for host, name in selections.items():
            if name == "":
                continue
            if not isinstance(name, str) or name not in [self.labels[n] for n in self._choices(host)]:
                raise Stop("请选择本次核对中列出的飞书姓名。")
            hosts[host] = name
        self.rules.save(hosts=hosts)
