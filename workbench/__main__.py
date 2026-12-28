"""python -m workbench"""

import argparse
import errno
import webbrowser
from concurrent.futures import ThreadPoolExecutor

import requests

from .feishu import wiki_token
from .fields import Stop
from .local import Store, home_dir, write_json
from .register import Register
from .server import Handler, LocalServer

PORT = 8876
PREVIEW_PORT = 8879
UPGRADE_PORT = 8880
PORT_OPTIONS = (PORT, PREVIEW_PORT, *range(UPGRADE_PORT, 8900))


def main():
    parser = argparse.ArgumentParser(description="直播运营工作台")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--source", help="首次设置《直播数据登记》的飞书 wiki 地址，不接受密钥")
    args = parser.parse_args()
    store = Store(home_dir())
    if args.source and not store.original():
        wiki_token(args.source)
        write_json(store.source, {"wiki": args.source})
    serve(store, "/today", not args.no_browser)


def _edition(url):
    try:
        with requests.Session() as check:
            check.trust_env = False
            response = check.get(url + "/health", timeout=(0.4, 2), allow_redirects=False)
            if response.status_code == 200 and response.json() == {"app":"livestream-workbench"}:
                return response.headers.get("Server", "").split(" ", 1)[0]
    except (requests.RequestException, ValueError):
        pass
    return None


def serve(store, page, launch, ports=PORT_OPTIONS):
    # 优先复用任何一个新版窗口。只有旧版仍在使用时才换端口，不打断正在操作的页面。
    # Windows 上未监听的端口有连接延迟，并发检查以缩短启动时间。
    with ThreadPoolExecutor(max_workers=len(ports)) as pool:
        urls = [f"http://127.0.0.1:{port}" for port in ports]
        editions = dict(zip(ports, pool.map(_edition, urls)))
    for port, edition in editions.items():
        if edition == Handler.server_version:
            landing = f"http://127.0.0.1:{port}" + page
            if launch:
                webbrowser.open(landing)
            print("工作台已在运行", landing, flush=True)
            return
    for port, edition in editions.items():
        if edition is not None:
            continue
        try:
            server = LocalServer(Register(store), port)
        except Stop as error:
            raise SystemExit(str(error)) from None
        except OSError as error:
            if error.errno in (errno.EADDRINUSE, errno.EACCES):
                continue
            raise
        break
    else:
        raise SystemExit("工作台的候选端口均不可用，请检查本机的端口占用情况。")
    with server:
        landing = server.url + page
        print("直播运营工作台", landing, flush=True)
        print("使用期间请保留这个窗口。按 Ctrl+C 退出。", flush=True)
        if launch:
            webbrowser.open(landing)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
