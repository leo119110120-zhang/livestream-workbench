# 直播运营工作台

简体中文 · [English](README.en.md)

**[在线试一场](https://leo119110120-zhang.github.io/livestream-workbench/)　·　[下载 Windows 免安装版](https://github.com/leo119110120-zhang/livestream-workbench/releases/download/v1.0.0/Livestream-Workbench-v1.0.0-windows-x64.zip)　·　[查看演示视频](https://github.com/leo119110120-zhang/livestream-workbench/releases/download/v1.0.0/Livestream-Workbench-demo.mp4)　·　[提反馈](https://github.com/leo119110120-zhang/livestream-workbench/issues/new?template=feedback.yml)**

[![直播运营工作台。把“大家多互动一下”换成“住半个月，您更在意房间安静，还是做饭方便？”](docs/cover.png)](https://leo119110120-zhang.github.io/livestream-workbench/)

我做旅居酒店直播运营。以前下播后，我把后台截图发到飞书群，让机器人填表。场观有了，主播第二天开播前还会遇到一个问题。

**复盘写着「加强互动」，下一句到底怎么说？**

我用 Codex 把排班、备稿、制图、登记和复盘放进同一个本机工作台。复盘时，找到当时的原话，改成一句能说出口的话，再给主播一张下场能照着练的卡。

> **试一段虚构的带练**<br>
> 主播问「如果要住半个月，您更在意房间安静，还是做饭方便？」说完停一下。<br>
> 有人选「安静」，就接「我先关上窗，您听听屋里还剩多少声音。」<br>
> 下一场回看这个片段，看看有没有人回答，主播有没有接住。

[读读我为什么做它](https://leo119110120-zhang.github.io/livestream-workbench/story/) · [查看今日工作台全图](docs/preview.png)

![开源版实际操作录屏，使用虚构班次与示例数据](docs/walkthrough.gif)

## 怎么开始

| 想做什么 | 从这里开始 |
| --- | --- |
| 用手机先试一下 | [在线体验](https://leo119110120-zhang.github.io/livestream-workbench/)用预设样例模拟登记、核对和带练。免登录，不上传资料，不调用 AI 或飞书。 |
| 在电脑上用完整工作台 | [下载 Windows x64 压缩包](https://github.com/leo119110120-zhang/livestream-workbench/releases/download/v1.0.0/Livestream-Workbench-v1.0.0-windows-x64.zip)，全部解压，进入 `Livestream-Workbench` 文件夹，双击 `Livestream-Workbench.exe`。内含 Python，无需另装。[版本说明与校验值](https://github.com/leo119110120-zhang/livestream-workbench/releases/tag/v1.0.0) |
| 从源码运行或改造 | [查看环境、启动命令与配置指南](docs/setup.md) · [构建 Windows 包](packaging/windows/README.md) |

本机启动后会打开「今日工作台」。保留启动窗口，按 `Ctrl+C` 退出。第一次点 **直播登记 → 查看示例**，试着改开播时间，观察下播时间如何变化。示例不会保存。按 `Ctrl+K` 可搜索页面。

## 从排班到复盘

| 阶段 | 运营可以做什么 | 需要准备什么 |
| --- | --- | --- |
| 排班 | 看今天轮到谁、核对月工时、保存本机 Excel | 四个可替换的主播代号，手动排班无需模型 |
| 备稿、制图 | 维护有效期和报价，起草开场与答疑，管理封面和贴片版本 | 自己核实的业务资料，生成内容需配置模型 |
| 登记 | 遮挡截图隐私，核对视频号、抖音或快手数据，查重后手动确认写入 | 截图识别需模型，在线台账需自己的飞书表格 |
| 复盘 | 对照逐字稿和视频号分时数据，回看关键片段，导出主播改进卡 | 可补充报表和逐字稿，AI 分析需模型 |

主助手使用已登录的 Codex CLI，配图也可选择已配置的 Gemini 引擎。建议按配置说明在独立数据目录中连接飞书测试表。[配置说明](docs/setup.md) · [台账字段](workbench/fields.py) · [模型接口](workbench/assistant_provider.py)

## 下一步想做什么

- **三类话术库**。标出容易违规的表述，整理留人和引流的问法，拆解优秀直播中值得练习的片段。
- **让复盘更懂现场节奏**。结合运营反馈和获授权、已脱敏的培训记录、回放逐字稿与课程，研究什么时候停顿、追问或示范。再用下一场的实际表现校正建议。
- **主播专属入口**。按角色限制访问，让主播只看自己的班次、练习和学习资料。当前版本供单人本机使用。

如果你也带主播，欢迎[留下一条试用反馈](https://github.com/leo119110120-zhang/livestream-workbench/issues/new?template=feedback.yml)。最有用的是「我在哪一步停住了，希望这里能做什么」。请用虚构例子，别贴真实截图、客户信息或密钥。想跟进更新，可以给仓库点个 Star。

## 数据与许可

服务仅监听 `127.0.0.1`，请勿转发到公网。Windows 默认数据目录为 `%LOCALAPPDATA%\LivestreamWorkbench`。飞书凭据受当前 Windows 账户保护，业务文件需要自己管理访问权限。调用外部模型或飞书时，相关内容会发送到对应服务。关联复盘可能再次发送已保存的登记截图，请在登记前脱敏。开源包不附带真实记录、账号或密钥。

代码采用 [MIT 许可证](LICENSE)。[图标](workbench/static/shore-icons.svg) 保留 Lucide 和 Feather 许可说明。
