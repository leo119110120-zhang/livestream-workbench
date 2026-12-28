"""兼容原复盘入口，打开包含直播登记的新版工作台。"""
import argparse

from .__main__ import PORT_OPTIONS, PREVIEW_PORT, serve
from .local import Store, home_dir


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--open", action="store_true", help="打开或返回本机直播复盘页")
    ports = (PREVIEW_PORT, *(port for port in PORT_OPTIONS if port != PREVIEW_PORT))
    serve(Store(home_dir()), "/review", parser.parse_args().open, ports=ports)


if __name__ == "__main__":
    main()
