"""运行数据位于仓库外。本机保存登记回执和经过隐私核对的场次材料。"""

import ctypes
import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

from .fields import Stop


DRAFT_ID = re.compile(r"[0-9a-f]{32}")


def home_dir():
    """Store every local record outside the checkout by default."""
    custom = os.environ.get("LIVESTREAM_HOME", "").strip()
    if custom:
        path = Path(custom).expanduser()
        if not path.is_absolute():
            raise Stop("LIVESTREAM_HOME 需要使用绝对路径。")
        return path.resolve()
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "LivestreamWorkbench"
    return Path.home() / ".local" / "share" / "livestream-workbench"


def reveal_in_explorer(path, *, select_file):
    if os.name != "nt":
        raise Stop("在文件夹中显示需要在 Windows 本机使用。")
    try:
        if select_file:
            explorer = Path(os.environ.get("WINDIR", "C:/Windows")) / "explorer.exe"
            # Explorer 的 /select, 需要自己的路径引号，不能引用整个参数。
            subprocess.Popen(f'"{explorer}" /select,"{path}"', executable=str(explorer), shell=False)
        else:
            os.startfile(str(path), "explore")
    except OSError:
        raise Stop("没有打开文件资源管理器，请检查本机 Windows 会话。") from None


def atomic_write(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def write_json(path, value):
    atomic_write(path, json.dumps(value, ensure_ascii=False).encode("utf-8"))


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise Stop("无法读取本地配置或回执。为防重复登记，先暂停写入。") from None


def windows_protect(data, *, decrypt=False):
    """DPAPI 绑定当前 Windows 账户，不把解密材料或明文写到配置、日志、模型目录。"""
    if os.name != "nt":
        raise Stop("保存飞书应用配置需要在本机 Windows 运行。")

    class Blob(ctypes.Structure):
        _fields_ = [("size", ctypes.c_ulong), ("data", ctypes.c_void_p)]

    source = ctypes.create_string_buffer(data)
    incoming = Blob(len(data), ctypes.addressof(source))
    output = Blob()
    api = ctypes.windll.crypt32
    transform = api.CryptUnprotectData if decrypt else api.CryptProtectData
    # CRYPTPROTECT_UI_FORBIDDEN；默认用户作用域。
    if not transform(ctypes.byref(incoming), None, None, None, None, 1, ctypes.byref(output)):
        raise Stop("Windows 无法保护或解开应用配置，请用同一 Windows 账户重新连接。")
    try:
        return ctypes.string_at(output.data, output.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(output.data))


class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.directory = self.root / "register"
        self.directory.mkdir(parents=True, exist_ok=True)
        self.source = self.root / "config" / "source.json"
        self.vault = self.root / "config" / "feishu.dpapi"
        self.binding = self.root / "config" / "binding.json"
        self.jobs = self.root / "recognition"

    def original(self):
        return read_json(self.source)["wiki"] if self.source.is_file() else ""

    def connect(self, url, app_id, secret):
        data = json.dumps([app_id, secret]).encode("utf-8")
        sealed = windows_protect(data)
        self.binding.unlink(missing_ok=True)
        write_json(self.source, {"wiki": url})
        atomic_write(self.vault, sealed)

    def credentials(self):
        if not self.vault.is_file():
            raise Stop("请先在工作台连接飞书；草稿可以先保存在本机。")
        return json.loads(windows_protect(self.vault.read_bytes(), decrypt=True))

    def bound(self):
        return read_json(self.binding) if self.binding.is_file() else None

    def bind(self, plan, mode):
        write_json(self.binding, {
            "key": plan.target.key, "mode": mode, **plan.public(), **plan.binding_metadata(),
        })

    def previous_control_options(self, field_id):
        """从本机表头维护备份读取旧场控选项。调用者还需核对整张表的原绑定。"""
        folder = self.root / "config" / "schema-snapshots"
        for path in folder.glob("*.dpapi"):
            if path.is_symlink() or not re.fullmatch(r"[0-9a-f]{64}", path.stem):
                continue
            try:
                fields = json.loads(windows_protect(path.read_bytes(), decrypt=True))
                field = fields[field_id]
                if field["type"] != 3 or field["field_id"] != field_id:
                    continue
                values = tuple(option["name"] for option in field["property"]["options"])
                if all(isinstance(name, str) for name in values):
                    yield values
            except (OSError, ValueError, KeyError, TypeError, Stop):
                continue

    def _path(self, draft_id):
        if not isinstance(draft_id, str) or not DRAFT_ID.fullmatch(draft_id):
            raise Stop("场次编号无效。")
        return self.directory / (draft_id + ".json")

    def one(self, draft_id):
        path = self._path(draft_id)
        if not path.is_file():
            raise Stop("这份草稿不存在或已删除，请刷新。")
        return read_json(path)

    def all(self):
        return sorted((read_json(p) for p in self.directory.glob("*.json")),
                      key=lambda item: item["updated"], reverse=True)

    def image(self, draft_id):
        if self.one(draft_id)["state"] == "done":
            raise Stop("本场已核实，可在直播复盘里查看登记材料。")
        return self._path(draft_id).with_suffix(".png").read_bytes()

    def has_review_image(self, receipt):
        if receipt["state"] != "done" or "review" not in receipt:
            return False
        picture = self._path(receipt["id"]).with_suffix(".png")
        return picture.is_file() and not picture.is_symlink()

    def review_image(self, receipt):
        if not self.has_review_image(receipt):
            raise Stop("这场没有可查看的登记截图。")
        try:
            image = self._path(receipt["id"]).with_suffix(".png").read_bytes()
        except OSError:
            raise Stop("无法读取本机登记截图。") from None
        if hashlib.sha256(image).hexdigest() != receipt.get("image_hash"):
            raise Stop("本机截图与登记回执不一致，请在登记页重新导入原截图。")
        return image

    def save(self, draft, image=None):
        path = self._path(draft["id"])
        picture = path.with_suffix(".png")
        if image is not None:
            atomic_write(picture, image)
        try:
            write_json(path, draft)
        except OSError:
            if image is not None:
                picture.unlink(missing_ok=True)
            raise
        if draft["state"] == "done" and "review" not in draft:
            picture.unlink(missing_ok=True)

    def discard(self, draft_id):
        if self.one(draft_id)["state"] != "draft":
            raise Stop("待核实的场次或回执不能直接删除。")
        path = self._path(draft_id)
        path.with_suffix(".png").unlink(missing_ok=True)
        path.unlink()
