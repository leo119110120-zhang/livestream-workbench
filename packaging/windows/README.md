# 构建 Windows x64 免安装包

直接使用发布包时，先完整解压 ZIP，双击 `Livestream-Workbench.exe`，保留命令窗口。再次双击会复用已经运行的工作台。按 Ctrl+C 停止服务。可用 `--no-browser` 禁止自动打开浏览器。

个人数据默认保存在 `%LOCALAPPDATA%\LivestreamWorkbench`。用 `LIVESTREAM_HOME` 指向其他绝对路径前，请先关闭正在运行的工作台。飞书和 AI 需要单独配置。

## 从源码构建

在 Windows 10/11 x64 上使用 Python 3.12 和系统 .NET Framework 的 64 位 C# 编译器，在仓库根目录执行

```powershell
python -m pip install -r workbench/requirements.txt
python -B packaging/windows/build.py
```

脚本输出 `dist/Livestream-Workbench-v1.0.0-windows-x64.zip` 和 SHA-256。用 `--output` 指定输出目录，`--cache` 指定下载缓存。首次构建需要访问 Python 官网和 PyPI。

- 使用 [CPython 3.14.11 Windows embeddable package (64-bit)](https://www.python.org/downloads/release/python-31411/) 和 `wheels.lock` 指定的八个 wheel，逐个校验 SHA-256。发行包内保留原始许可证与声明。
- 只从 `workbench.install.bundle()` 提取允许发布的程序和静态资源。启动器不安装软件，不创建快捷方式，未做代码签名。
- 升级依赖时，按 `workbench/requirements.txt` 重新解析目标平台 `win_amd64`、Python 3.14、ABI `cp314` 的 wheel，并用 PyPI 发布记录复核下载地址、哈希和许可证。脚本只接受无 `.data` 安装目录的 wheel。
- 发布前，先关闭本机已有的工作台。在临时目录完整解压，设置独立的 `LIVESTREAM_HOME`，用 `--no-browser` 启动两次，确认复用、今日页面、排班保存与 Excel 读取均正常。
