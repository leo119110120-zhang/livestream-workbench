# Livestream Workbench

[简体中文](README.md) · English

**[Try the interactive demo](https://leo119110120-zhang.github.io/livestream-workbench/) · [Download for Windows x64](https://github.com/leo119110120-zhang/livestream-workbench/releases/download/v1.0.0/Livestream-Workbench-v1.0.0-windows-x64.zip) · [Watch the walkthrough](https://github.com/leo119110120-zhang/livestream-workbench/releases/download/v1.0.0/Livestream-Workbench-demo.mp4) · [Give feedback](https://github.com/leo119110120-zhang/livestream-workbench/issues/new?template=feedback.yml)**

A local workspace for people who schedule livestream hosts, prepare scripts and visuals, record results and coach the next session. **The app and the interactive demo are in Simplified Chinese.**

I work in livestream operations for extended-stay hotels. I used to send a screenshot to a bot in a Feishu group after each stream. That got the numbers into a spreadsheet. It still left me with a coaching problem. **If the review says “engage the audience more,” what should the host actually say?**

Here’s a fictional exercise from the demo.

> **Host** — “If you were staying for two weeks, would you care more about a quiet room or being able to cook?”<br>
> **Pause** — Give viewers a chance to pick one.<br>
> **If someone says quiet** — “Let me close the window so you can hear the difference.”

I built this with Codex to put the original line, an alternative and a concrete next action on a card the host can practice. The next review can check whether viewers answered and how the host responded.

![The desktop workbench in action with fictional data](docs/walkthrough.gif)

## Try it

- **Browser** — [Walk through a simulated session](https://leo119110120-zhang.github.io/livestream-workbench/). All examples are fictional and scripted. No sign-in, uploads, model calls or spreadsheet writes.
- **Windows 10/11 x64** — [Download the portable ZIP](https://github.com/leo119110120-zhang/livestream-workbench/releases/download/v1.0.0/Livestream-Workbench-v1.0.0-windows-x64.zip), extract it fully, open the `Livestream-Workbench` folder and run `Livestream-Workbench.exe`. Python is bundled. See the [release and checksums](https://github.com/leo119110120-zhang/livestream-workbench/releases/tag/v1.0.0). Leave the console open while working. Press `Ctrl+C` to stop.
- **From source** — Run the following in PowerShell from the repository root with Python 3.12 installed.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r workbench\requirements.txt
.\.venv\Scripts\python.exe -m workbench
```

The dashboard opens at <http://127.0.0.1:8876/today> by default. If the port is busy, use the URL printed in the console. Choose **直播登记 → 查看示例** to preview a sample without saving it. Use `Ctrl+K` to find other pages.

## What runs where

| Task | Requirements |
| --- | --- |
| Manage shifts, local Excel schedules and product notes | No model needed for manual entry. Four configurable host aliases. |
| Draft scripts, prepare artwork and extract metrics from screenshots | A configured Codex CLI. An optional Gemini provider is available for images. |
| Log WeChat Channels, Douyin or Kuaishou sessions | Connect your own Feishu sheet. Use a separate data folder for testing. Review fields and duplicates before explicitly confirming a write. |
| Review a session and export a coaching card | Add optional reports and a transcript for context. AI analysis requires a model. |

[Configuration guide in Chinese](docs/setup.md) · [Windows build](packaging/windows/README.md) · [Field definitions](workbench/fields.py) · [Model adapter](workbench/assistant_provider.py)

The current app is single-user and binds to loopback. Do not expose it to the public internet. Files default to `%LOCALAPPDATA%\LivestreamWorkbench`. Windows protects Feishu credentials for the current user. Business files still need access controls. Selected content may be sent to external services when you use AI or Feishu. A linked review may resend a saved screenshot to the model. Redact personal information before logging a session.

## Roadmap and feedback

Planned work includes script libraries for compliance, audience engagement and examples worth studying, better coaching based on authorized, redacted training material, and separate views for hosts and operators.

[What got in your way?](https://github.com/leo119110120-zhang/livestream-workbench/issues/new?template=feedback.yml) Tell us which step you tried and what you expected. Please use fictional examples and keep personal information, secrets and real business records out of public issues.

[MIT](LICENSE) · [Icon licenses and attribution](workbench/static/shore-icons.svg)
