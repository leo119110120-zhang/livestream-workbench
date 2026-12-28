"""仅为用户明确选择的线索视图续期。凭证只经 Windows 当前账户加密后落盘。"""
import json
import os
import secrets
import time
from contextlib import contextmanager

from .fields import Stop
from .lead_access import ACCOUNT, SCOPES, target
from .local import atomic_write, windows_protect

READ = SCOPES + " base:record:retrieve"
PERSIST = READ + " offline_access"
REAUTHORIZE = "飞书授权已失效，请重新授权。"
ENABLE = "请在飞书应用开通用户身份权限 offline_access，发布版本后重新授权。"


def _tokens(data, start, *, old=None):
    scope = data.get("scope", "")
    if (not isinstance(scope, str) or not set(PERSIST.split()).issubset(scope.split())
            or str(data.get("token_type","Bearer")).lower() != "bearer"):
        raise Stop(ENABLE)
    for key in ("access_token", "refresh_token"):
        value = data.get(key)
        if not isinstance(value, str) or not value or not value.isascii() or not value.isprintable() or " " in value:
            raise Stop("飞书没有返回可用的续期凭证。" + ENABLE)
    if old and data["refresh_token"] == old["refresh"]:
        raise Stop("飞书没有更换续期凭证，请重新授权。")
    for key in ("expires_in","refresh_token_expires_in"):
        if type(data.get(key)) is not int or data[key] <= 0:
            raise Stop("飞书没有返回有效的续期时间，请重新授权。")
    end = old["limit"] if old else start + 365*86400
    return dict(access=data["access_token"], refresh=data["refresh_token"], limit=end,
                access_end=min(end,start+data["expires_in"]),
                refresh_end=min(end,start+data["refresh_token_expires_in"]))


def grant(data, app, source, notes):
    return dict(key=secrets.token_hex(16), app=app, source=list(source), notes=notes,
                **_tokens(data,time.time()))


class LeadBinding:
    def __init__(self, store):
        self.store = store
        self.path = store.root / "config" / "lead-auto.dpapi"

    @contextmanager
    def _exclusive(self):
        # 两个工作台进程也不能同时使用同一枚一次性续期凭证。
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_suffix(".lock").open("a+b") as lock:
            lock.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise Stop("另一窗口正在更新飞书授权，请稍后重试。") from None
            yield  # 关闭文件释放操作系统锁。

    def _save(self, record):
        try:
            encrypted = windows_protect(json.dumps(record,ensure_ascii=False).encode("utf8"))
            atomic_write(self.path,encrypted)
        except (OSError, Stop):
            raise Stop("无法在本机加密保存飞书授权，请检查 Windows 账户和目录权限。") from None

    def load(self, configured):
        if not self.path.exists():
            raise Stop("请先关联飞书线索。")
        try:
            value = json.loads(windows_protect(self.path.read_bytes(),decrypt=True))
            if (not isinstance(value,dict) or not isinstance(value.get("source"),list)
                    or len(value["source"]) != 4 or type(value.get("notes")) is not bool
                    or not all(isinstance(s,str) and s for s in value["source"])
                    or not isinstance(value.get("key"),str) or not value.get("access")
                    or not value.get("refresh") or value["refresh_end"] <= time.time()
                    or value["limit"] <= time.time()):
                raise Stop(REAUTHORIZE)
            if self.store.credentials()[0] != value["app"] or (configured and list(target(configured)) != value["source"]):
                raise Stop("飞书应用或线索视图已变更，请重新授权。")
            return value
        except (OSError, ValueError, KeyError, TypeError):
            raise Stop("无法读取本机保存的飞书授权，请重新授权。") from None

    def connect(self, record):
        with self._exclusive():
            if record["app"] != self.store.credentials()[0]:
                raise Stop("飞书应用已更换，请重新授权。")
            self._save(record)

    def forget(self):
        with self._exclusive():
            self.path.unlink(missing_ok=True)

    def set_notes(self, configured, key, notes):
        with self._exclusive():
            latest = self.load(configured)
            if latest["key"] != key:
                raise Stop("飞书绑定已变更，请重新同步。")
            self._save({**latest,"notes":notes})

    def renew(self, configured, current, request, *, force=False):
        """仅在有效期临近或接口拒绝过期访问凭证时换新，并立即保存新凭证。"""
        with self._exclusive():
            latest = self.load(configured)
            if latest["key"] != current["key"] or latest["notes"] != current["notes"]:
                raise Stop("飞书绑定或同步范围已变更，请重新同步。")
            at = time.time()
            if latest["access"] != current["access"] or (not force and latest["access_end"] > at+120):
                return latest
            app, secret = self.store.credentials()
            if app != latest["app"]:
                raise Stop("飞书应用已更换，请重新授权。")
            data = request("POST",ACCOUNT+"/oauth/v3/token",data={
                "client_id":app, "client_secret":secret, "grant_type":"refresh_token",
                "refresh_token":latest["refresh"],
            })
            try:
                if data.get("code") in (20010,20026,20037,20064,20073) or data.get("error") == "invalid_grant":
                    self._save({"expired":True})
                    raise Stop(REAUTHORIZE)
                if data.get("code") == 20074:
                    raise Stop("请在飞书应用的安全设置中允许刷新用户凭证，发布后再试。")
                if data.get("code",0) != 0 or data.get("error"):
                    raise Stop("飞书暂时无法续期，稍后再点「关联飞书线索」。")
                try:
                    rotated = _tokens(data,at,old=latest)
                except Stop:
                    self._save({"expired":True})
                    raise
                latest.update(rotated)
                self._save(latest)
                return latest
            finally:
                data.clear()
