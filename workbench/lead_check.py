"""临时的个人身份只读检查。运行 python -m workbench.lead_check，从标准输入读入一条知识库链接。"""
import json
import os
import secrets
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock
from pathlib import Path

import requests

from .lead_access import ACCOUNT, OPEN, SCOPES, Probe, target
from .fields import Stop
from .local import Store, home_dir


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def send(self, status, value, html=False):
        body = value if html else json.dumps(value, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", ("text/html" if html else "application/json")+"; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control","no-store")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'nonce-"+self.server.nonce+
                         "'; style-src 'nonce-"+self.server.nonce+"'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path not in ("/", "/?v=2") or self.headers.get("Host") != self.server.address:
            return self.send(404,{})
        return self.send(200, self.server.page, True)

    def do_POST(self):
        if (self.headers.get("Host") != self.server.address or self.headers.get("Origin") != "http://"+self.server.address
                or self.headers.get("X-Workbench") != "local" or self.headers.get_content_type() != "application/json"):
            return self.send(403,{})
        probe = self.server.probe
        try:
            length = int(self.headers.get("Content-Length","0"))
            if not 0 < length <= 512:
                return self.send(400,{})
            data = json.loads(self.rfile.read(length))
            with self.server.lock:
                now = time.monotonic()
                if self.path == "/begin":
                    if probe.sample and data.get("confirmSample") is not True:
                        raise Stop("请先确认这次只读核验的四列范围。")
                    value = probe.begin(now)
                    if probe.sample:
                        probe.confirm_host = data.get("confirmHost") is True
                elif self.path == "/poll":
                    value = probe.poll(data["ticket"],now)
                elif self.path == "/cancel":
                    value = probe.cancel(data["ticket"])
                else:
                    return self.send(404,{})
        except Stop as exc:
            return self.send(400,{"message":str(exc)})
        except Exception:
            return self.send(400,{"message":"测试未完成，请检查飞书返回的授权结果。"})
        self.send(200,value)


class CheckServer(ThreadingHTTPServer):
    allow_reuse_address = False

    def __init__(self, probe, port=8877):
        super().__init__(("127.0.0.1",port), Handler)
        self.lock = Lock()
        self.probe = probe
        self.address = f"127.0.0.1:{self.server_port}"
        self.nonce = secrets.token_urlsafe(24)
        page = (Path(__file__).parent/"static"/"lead_check.html").read_text(encoding="utf8")
        self.page = page.replace("@NONCE@",self.nonce).replace("@SITE@",probe.source[3]).replace(
            "@MODE@", "sample" if probe.sample else "headers").encode()

    def handle_error(self,*args):
        pass


if __name__ == "__main__":
    location = target(os.environ.pop("WORKBENCH_WIKI_CHECK", "") or sys.stdin.readline().strip())
    with requests.Session() as http:
        http.trust_env = False
        diagnostic = Probe(location, Store(home_dir()).credentials, http)
        with CheckServer(diagnostic) as server:
            server.timeout = 5
            deadline = time.monotonic() + 7200
            while time.monotonic() < max(deadline, diagnostic.expires):
                server.handle_request()
