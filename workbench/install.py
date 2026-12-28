"""把可运行的源码和静态资源打到本机，不打包草稿、用户配置、测试或 Wiki。"""

import argparse
import io
import sys
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from .local import atomic_write, home_dir
from .server import ASSETS

ARCHIVE = "livestream-workbench.pyz"
MARKER = b"@rem Livestream workbench\r\n"


def bundle():
    package = Path(__file__).parent
    data = io.BytesIO()
    with ZipFile(data, "w", compression=ZIP_DEFLATED) as app:
        app.writestr("__main__.py", "from workbench.__main__ import main\nmain()\n")
        for name in ("__init__", "__main__", "assistant_provider", "columns", "feishu", "fields",
                     "graphics", "graphics_agent", "graphics_gemini", "local", "lead_access", "lead_binding", "lead_cells", "lead_names", "lead_rules", "lead_sync",
                     "recognition", "reconciliation", "register", "review_agent", "review_image", "reviews", "materials", "knowledge",
                     "review_history", "review_exports", "review_details", "review_report", "review_insights", "review_trials", "review_events", "review_moments", "review_coach", "review_lag", "transcripts", "schedule", "schedule_agent", "schedule_excel",
                     "schedule_feishu", "schedule_rules", "schedule_voice", "scriptwriting",
                     "scriptwriting_agent", "server", "today", "dashboard", "dashboard_data",
                     "review_teaching", "review_lesson"):
            app.write(package / (name + ".py"), f"workbench/{name}.py")
        for name, _ in ASSETS.values():
            app.write(package / "static" / name, "workbench/static/" + name)
    return data.getvalue()


def install(desktop=False, *, separate=False):
    root = home_dir()
    launcher = root / "启动直播工作台-开源版.cmd"
    launchers = [launcher]
    if desktop:
        launchers.append(Path.home() / "Desktop" / "直播工作台-开源版.cmd")
    for path in launchers:
        if path.exists() and not path.read_bytes().startswith(MARKER):
            raise SystemExit(f"入口同名且不是本工作台创建的，未覆盖：{path}")
    payload = bundle()
    if separate:
        # Windows 正在运行的旧版会占用压缩包，保留原包到用户正常退出。
        from hashlib import sha256
        archive = root / "releases" / sha256(payload).hexdigest()[:16] / ARCHIVE
    else:
        archive = root / ARCHIVE
    if not archive.is_file() or archive.read_bytes() != payload:
        atomic_write(archive, payload)
    script = MARKER + (
        '@echo off\r\nchcp 65001 >nul\r\n'
        f'cd /d "{root}"\r\n'
        f'set "LIVESTREAM_HOME={root}"\r\n'
        f'"{sys.executable}" -X utf8 "{archive}"\r\n'
        'if errorlevel 1 pause\r\n'
    ).encode("utf-8")
    for path in launchers:
        atomic_write(path, script)
        print("启动入口：", path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--desktop", action="store_true", help="额外放置桌面启动入口")
    parser.add_argument("--separate", action="store_true", help="保留正在使用的安装包，新版安装到独立目录")
    options = parser.parse_args()
    install(options.desktop, separate=options.separate)
