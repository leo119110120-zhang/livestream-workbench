"""Build the portable Windows x64 ZIP using Python's embeddable distribution."""
import argparse
import hashlib
import os
import subprocess
import sys
import tempfile
from io import BytesIO
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from workbench.install import bundle

APP = "Livestream-Workbench"
VERSION = "1.0.0"
PYTHON = "https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip"
PYTHON_SHA256 = "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964"
GUIDE = r"""直播运营工作台 · Windows x64

1. 完整解压 ZIP，双击 Livestream-Workbench.exe，等待浏览器打开「今日工作台」。
2. 使用期间保留命令窗口。若浏览器没有打开，复制窗口中显示的本机网址。
3. 想先试用可直接打开排班，添加一条班次后保存 Excel。飞书和 AI 功能需另外配置。
4. 再次双击可打开已运行的工作台。回到最早的命令窗口按 Ctrl+C 可停止服务。

数据默认保存在 %LOCALAPPDATA%\LivestreamWorkbench，升级前请备份。
可用 LIVESTREAM_HOME 指定绝对路径。切换目录前请先停止已运行的服务。
命令行参数 --no-browser 用于仅启动本机服务。

项目许可证见 LICENSE。第三方软件沿用各自的许可证。
CPython 3.14.11 及随附组件见 runtime\LICENSE.txt。
各 Python 包的许可证和声明位于 runtime 下对应的 .dist-info 文件夹及其 licenses 子目录。
Lucide 图标的许可声明位于 runtime\workbench\static\shore-icons.svg。
"""


def download(cache, url, expected):
    path = cache / url.rsplit("/", 1)[-1]
    if path.is_file():
        data = path.read_bytes()
    else:
        with urlopen(url, timeout=90) as response:
            data = response.read()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"SHA-256 mismatch for {path.name}")
    if not path.is_file():
        cache.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return BytesIO(data)


def build_icon(path):
    # Programmatic Windows icon matching workbench/static/mark.svg.
    size = 384
    icon = Image.new("RGBA", (size, size))
    draw = ImageDraw.Draw(icon)
    for n in range(2 * size):
        color = tuple(round(a + (b - a) * n / (2 * size)) for a, b in
                      [(178, 87), (140, 47), (255, 186)])
        draw.line((n, 0, 0, n), fill=color)
    mask = Image.new("L", icon.size)
    ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
    icon.putalpha(mask)
    for x, y in [(12, 22), (18, 14), (24, 18), (30, 12), (36, 20)]:
        x, y = x * 8, y * 8
        draw.rounded_rectangle((x - 13, y - 13, x + 13, size - y + 13), 13, "white")
    icon.save(path)


def stage(folder, cache):
    runtime = folder / "runtime"
    with ZipFile(download(cache, PYTHON, PYTHON_SHA256)) as archive:
        archive.extractall(runtime)
    for line in (HERE / "wheels.lock").read_text(encoding="utf-8").splitlines():
        expected, url = line.split()
        if not url.startswith("https://files.pythonhosted.org/packages/") or not url.endswith(".whl"):
            raise ValueError("Expected a PyPI wheel")
        with ZipFile(download(cache / "wheels", url, expected)) as wheel:
            if any(name.split("/")[0].endswith(".data") for name in wheel.namelist()):
                raise ValueError("Only flat wheels are supported")
            wheel.extractall(runtime)  # Keep upstream licenses, notices and metadata.

    # Share the existing source allowlist. Never copy a whole checkout or user directory.
    with ZipFile(BytesIO(bundle())) as app:
        app.extractall(runtime, [n for n in app.namelist() if n.startswith("workbench/")])
    (folder / "LICENSE").write_bytes((ROOT / "LICENSE").read_bytes())
    (folder / "使用说明.txt").write_text(GUIDE, encoding="utf-8-sig")
    icon = folder.parent / "app.ico"
    build_icon(icon)
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    subprocess.run([compiler, "/nologo", "/platform:x64", "/target:exe", "/codepage:65001",
                    "/debug-", "/optimize+", f"/win32icon:{icon}", f"/out:{folder / APP}.exe",
                    HERE / "launcher.cs"], check=True, cwd=folder.parent)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    parser.add_argument("--cache", type=Path, default=Path(tempfile.gettempdir()) / "livestream-windows-cache")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    target = args.output / f"{APP}-v{VERSION}-windows-x64.zip"
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp) / APP
        stage(folder, args.cache)
        with ZipFile(target, "w") as archive:
            for path in sorted(folder.rglob("*")):
                if path.is_file():
                    name = path.relative_to(temp).as_posix()
                    archive.writestr(ZipInfo(name), path.read_bytes(), compress_type=ZIP_DEFLATED)
    print(f"{hashlib.sha256(target.read_bytes()).hexdigest()}  {target}")


if __name__ == "__main__":
    main()
