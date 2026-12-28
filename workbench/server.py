"""仅监听本机；不托管运行目录，不输出图片、参数、接口响应或访问日志。"""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from threading import Lock

from .fields import Stop
from .graphics import MAX_REQUEST as GRAPHICS_REQUEST_BYTES, Graphics
from .knowledge import MAX_KNOWLEDGE_REQUEST
from .recognition import MAX_BYTES
from .reviews import MAX_REVIEW_REQUEST, Reviews
from .review_image import coach_image
from .schedule_rules import HOSTS
from .schedule import Schedule, ScheduleChanged
from .schedule_voice import MAX_AUDIO_BYTES, transcribe_audio
from .scriptwriting import ScriptWriting
from .today import Today
from .dashboard import overview

STATIC = files("workbench") / "static"
SCHEDULE_SAVE_BYTES = 1024 * 1024
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/schedule": ("schedule.html", "text/html; charset=utf-8"),
    "/schedule.css": ("schedule.css", "text/css; charset=utf-8"),
    "/schedule.js": ("schedule.js", "text/javascript; charset=utf-8"),
    "/scripts": ("scripts.html", "text/html; charset=utf-8"),
    "/scripts.css": ("scripts.css", "text/css; charset=utf-8"),
    "/scripts.js": ("scripts.js", "text/javascript; charset=utf-8"),
    "/graphics": ("graphics.html", "text/html; charset=utf-8"),
    "/graphics.css": ("graphics.css", "text/css; charset=utf-8"),
    "/graphics.js": ("graphics.js", "text/javascript; charset=utf-8"),
    "/today": ("today.html", "text/html; charset=utf-8"),
    "/dashboard": ("dashboard.html", "text/html; charset=utf-8"),
    "/dashboard.css": ("dashboard.css", "text/css; charset=utf-8"),
    "/dashboard.js": ("dashboard.js", "text/javascript; charset=utf-8"),
    "/today.css": ("today.css", "text/css; charset=utf-8"),
    "/today.js": ("today.js", "text/javascript; charset=utf-8"),
    "/knowledge": ("knowledge.html", "text/html; charset=utf-8"),
    "/knowledge.css": ("knowledge.css", "text/css; charset=utf-8"),
    "/knowledge.js": ("knowledge.js", "text/javascript; charset=utf-8"),
    "/review": ("review.html", "text/html; charset=utf-8"),
    "/review.css": ("review.css", "text/css; charset=utf-8"),
    "/review.js": ("review.js", "text/javascript; charset=utf-8"),
    "/coast.svg": ("coast.svg", "image/svg+xml"),
    "/shore-icons.svg": ("shore-icons.svg", "image/svg+xml"),
    "/seaside.css": ("seaside.css", "text/css; charset=utf-8"),
    "/shell.js": ("shell.js", "text/javascript; charset=utf-8"),
    "/night.css": ("night.css", "text/css; charset=utf-8"),
    "/night-pages.css": ("night-pages.css", "text/css; charset=utf-8"),
    "/motion.css": ("motion.css", "text/css; charset=utf-8"),
    "/motion.js": ("motion.js", "text/javascript; charset=utf-8"),
    "/mark.svg": ("mark.svg", "image/svg+xml"),
}


class LocalServer(ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = False

    def __init__(self, register, port):
        super().__init__(("127.0.0.1", port), Handler)
        self.register = register
        self.schedule = Schedule(register)
        self.scripts = ScriptWriting(register.store, assistant=register.assistant)
        self.graphics = Graphics(register.store, assistant=register.assistant)
        self.reviews = Reviews(register.store, register.assistant, register)
        self.knowledge_upload = Lock()
        self.today = Today(register, self.schedule, self.reviews)
        self.address = f"127.0.0.1:{self.server_port}"
        self.url = "http://" + self.address

    def handle_error(self, request, client_address):
        # 例如浏览器中途断开。禁止默认回溯输出请求内容。
        pass


class Handler(BaseHTTPRequestHandler):
    server_version = "Livestream/1"
    timeout = 20

    def log_message(self, *args):
        pass

    def output(self, status, payload, mime="application/json; charset=utf-8"):
        if not isinstance(payload, bytes):
            payload = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", (
            "default-src 'self'; img-src 'self' blob: data:; style-src 'self'; "
            "connect-src 'self'; object-src 'none'; form-action 'none'; "
            "base-uri 'none'; frame-ancestors 'none'"
        ))
        self.end_headers()
        self.wfile.write(payload)

    def _knowledge_suggest(self, length):
        if not self.server.knowledge_upload.acquire(blocking=False):
            raise Stop("正在整理上一份资料，请稍候。")
        try:
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise Stop("知识库提交内容不完整，请重试。")
            try:
                data = json.loads(raw)
            except (ValueError, RecursionError):
                raise Stop("知识库提交格式不正确，请重新选择资料。") from None
            del raw
            if not isinstance(data, dict):
                raise Stop("知识库提交格式不正确，请重新选择资料。")
            return self.output(200, self.server.reviews.knowledge.suggest(data))
        finally:
            self.server.knowledge_upload.release()

    def _dispatch(self):
        if self.headers.get("Host") != self.server.address:
            return self.output(403, {"error": "请用本机地址打开工作台。"})
        if self.command == "GET":
            if self.path == "/health":
                return self.output(200, {"app": "livestream-workbench"})
            asset = self.path.partition("?")[0]
            if asset in ASSETS:
                name, mime = ASSETS[asset]
                return self.output(200, (STATIC / name).read_bytes(), mime)
        if (self.headers.get("X-Workbench") != "local" or
                self.headers.get("Origin", self.server.url) != self.server.url):
            return self.output(403, {"error": "请从本机工作台操作。"})
        app = self.server.register
        if self.command == "GET":
            if self.path == "/api/status":
                return self.output(200, {**app.status(), "hosts": HOSTS})
            if self.path == "/api/today":
                return self.output(200, self.server.today.open())
            if self.path == "/api/reviews/library":
                return self.output(200, {**self.server.reviews.library(), "hosts": HOSTS})
            if self.path.startswith("/api/reviews/screenshot/"):
                identifier = self.path.removeprefix("/api/reviews/screenshot/")
                return self.output(200, self.server.reviews.screenshot(identifier), "image/png")
            if self.path.startswith("/api/image/"):
                return self.output(200, app.store.image(self.path[11:]), "image/png")
            if self.path == "/api/graphics/library":
                return self.output(200, self.server.graphics.list())
            if self.path.startswith("/api/graphics/image/"):
                identifier = self.path.removeprefix("/api/graphics/image/")
                return self.output(200, self.server.graphics.image(identifier), "image/png")
            return self.output(404, {"error": "没有此页面。"})
        if self.headers.get("Origin") != self.server.url:
            return self.output(403, {"error": "仅允许本机页面提交。"})
        length = int(self.headers.get("Content-Length", "0"))
        image = self.path == "/api/scan"
        voice = self.path == "/api/schedule/voice"
        knowledge = self.path == "/api/knowledge/suggest"
        limit = MAX_BYTES if image else 65536
        if voice:
            limit = MAX_AUDIO_BYTES
        elif self.path == "/api/schedule/save":
            limit = SCHEDULE_SAVE_BYTES
        elif self.path == "/api/graphics/chat":
            limit = GRAPHICS_REQUEST_BYTES
        elif knowledge:
            limit = MAX_KNOWLEDGE_REQUEST
        elif self.path == "/api/knowledge/save":
            limit = 256 * 1024
        elif self.path in ("/api/reviews/chat", "/api/reviews/coach-image"):
            limit = 1024 * 1024
        elif self.path in ("/api/reviews/generate", "/api/reviews/save", "/api/reviews/start", "/api/reviews/check"):
            limit = MAX_REVIEW_REQUEST
        if not 0 < length <= limit:
            if voice:
                raise Stop("录音为空或过长，请重新录一小段。")
            if self.path.startswith("/api/schedule/"):
                raise Stop("排班提交内容过大或为空，请核对班次和备注。")
            if self.path == "/api/graphics/chat":
                raise Stop("素材请求过大或为空，请检查制作要求或重新选择参考图。")
            if knowledge:
                raise Stop("知识库提交内容过大或为空。最多 10 张截图，单张不超过 12 MiB，原文件合计不超过 36 MiB。")
            if self.path.startswith("/api/reviews/"):
                raise Stop("复盘材料过大或为空，请保留本场需要核对的文字。")
            raise Stop("请选择一张不超过 12 MB 的截图，或检查提交内容。")
        if image:
            if self.headers.get("X-Privacy") != "checked":
                raise Stop("请先移除截图中的客户信息。")
            return self.output(200, app.scan(self.rfile.read(length)))
        if voice:
            transcript = transcribe_audio(self.rfile.read(length), self.headers.get_content_type())
            return self.output(200, {"text": transcript})
        if self.headers.get_content_type() != "application/json":
            raise Stop("请求格式错误。")
        if knowledge:
            return self._knowledge_suggest(length)
        data = json.loads(self.rfile.read(length))
        if not isinstance(data, dict):
            raise Stop("提交内容不正确。")
        if self.path == "/api/reviews/coach-image":
            return self.output(200,coach_image(data),"image/png")
        action = {
            "/api/targets": app.targets, "/api/inspect": app.inspect, "/api/bind": app.bind,
            "/api/open": app.open, "/api/save": app.save, "/api/discard": app.discard,
            "/api/confirm": app.confirm, "/api/reconcile": app.reconcile,
            "/api/schedule/open": self.server.schedule.open,
            "/api/schedule/refresh": self.server.schedule.refresh,
            "/api/schedule/reconcile": self.server.schedule.reconcile,
            "/api/schedule/save": self.server.schedule.save,
            "/api/schedule/chat": self.server.schedule.chat,
            "/api/schedule/delete": self.server.schedule.delete,
            "/api/schedule/undo": self.server.schedule.undo,
            "/api/scripts/list": self.server.scripts.list,
            "/api/scripts/generate": self.server.scripts.generate,
            "/api/scripts/save": self.server.scripts.save,
            "/api/scripts/open": self.server.scripts.open,
            "/api/graphics/chat": self.server.graphics.chat,
            "/api/graphics/reveal": self.server.graphics.reveal,
            "/api/today/refresh": self.server.today.refresh,
            "/api/dashboard/open": lambda data: overview(self.server.reviews, data),
            "/api/knowledge/list": self.server.reviews.knowledge.list,
            "/api/knowledge/save": self.server.reviews.knowledge.save,
            "/api/reviews/refresh": self.server.reviews.history.refresh,
            "/api/reviews/exports": self.server.reviews.find_exports,
            "/api/reviews/exports/folder": self.server.reviews.exports.reveal,
            "/api/reviews/leads/begin": self.server.reviews.leads.begin,
            "/api/reviews/leads/sync": self.server.reviews.leads.sync,
            "/api/reviews/leads/names": self.server.reviews.leads.names,
            "/api/reviews/leads/names/save": self.server.reviews.leads.save_names,
            "/api/reviews/leads/status": self.server.reviews.leads.status,
            "/api/reviews/leads/disconnect": self.server.reviews.leads.disconnect,
            "/api/reviews/leads/poll": self.server.reviews.leads.poll,
            "/api/reviews/leads/choose": self.server.reviews.leads.choose,
            "/api/reviews/leads/cancel": self.server.reviews.leads.cancel,
            "/api/reviews/check": self.server.reviews.check,
            "/api/reviews/chat": self.server.reviews.chat,
            "/api/reviews/start": self.server.reviews.start,
            "/api/reviews/progress": self.server.reviews.progress,
            "/api/reviews/generate": self.server.reviews.generate,
            "/api/reviews/save": self.server.reviews.save,
            "/api/reviews/open": self.server.reviews.open,
        }.get(self.path)
        if not action:
            return self.output(404, {"error": "没有此操作。"})
        return self.output(200, action(data))

    def do_GET(self):
        try:
            self._dispatch()
        except ScheduleChanged as error:
            self.output(409, {"error": str(error)})
        except Stop as error:
            self.output(400, {"error": str(error)})
        except (ValueError, KeyError, TypeError, AttributeError):
            self.output(400, {"error": "提交内容或飞书返回格式异常。请刷新并核实当前状态。"})
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        except Exception:
            self.output(500, {"error": "工作台未能完成操作。请先刷新查看草稿或回执，不要重复提交。"})

    do_POST = do_GET
