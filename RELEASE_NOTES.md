# Kairoden Lab v0.8.1.1

Zero-dependency, local-first multi-agent research collaboration workbench built with Python 3.11+ stdlib, SQLite WAL, vanilla HTML/CSS/JS, Chrome/Edge CDP, and MCP.

## What Changed in v0.8.1.1

- **Resilient remote update checks (`updater.py`)**: Added automatic `git ls-remote --tags` fallback when the unauthenticated GitHub REST API returns HTTP 403 (rate limit), 404, or a network error, so version checks remain reliable across shared networks and private repositories.
- **Documentation & metadata hygiene**: Scoped release notes, changelogs, issue ledger entries, code comments, and UI placeholders strictly to Kairoden Lab project functionality, removing off-topic examples and internal narrative.

## Current Core Capabilities

- **Cross-Platform 7-Engine Discovery**: Auto-detects **Antigravity, Codex, Codex · OpenCode Go, DeepSeek Harness, OpenCode, Claude Code, and ZCode** plus Chrome/Edge/Chromium across Windows, macOS, and Linux, with manual path overrides in settings and `KAIRODEN_BIN_*` environment variables.
- **Workspace & Review Isolation**: Multi-project workspaces with seamless group switching (`research` and multi-round `review` groups), structured `submit_review_report` gatekeeping, back-to-back blind review isolation (`≥2` reviewers), and SHA-256 artifact drift checks.
- **Routing, Control & Observability**: Multi-`@` addressing, Lead vs. parallel routing toggle, `fyi` intent filtering, mid-run interjection (`Interrupt` / `Inject` / `Queue`), stall watchdog, and a human-readable member workbench.
- **Knowledge & Built-in Steward**: 3-track critical Playbook with versioned archival, plus an embedded dual-mode **Steward** (OpenAI-compatible API or local read-only DSH fallback) featuring 3-tier SQLite-backed memory, rolling compression, deterministic project audits, and approval cards.
- **Zero-Server Updates**: In-app update check and safe `git pull --ff-only` upgrade (`update.bat` / `./update.sh`) that leaves ignored local data (`data/`, `browser_profile/`) untouched.

## Quick Start

1. Download and extract `kairoden-lab-v0.8.1.1.zip` (or `git clone https://github.com/Patisight/Kairoden-Lab.git`).
2. Requires Python `3.11+` (`3.13` recommended; no `pip install` needed).
3. Run `start.bat` (Windows) or `./start.sh` (macOS / Linux), then open `http://127.0.0.1:8787/`.

---

## 中文说明

**Kairoden Lab v0.8.1.1** —— 基于纯 Python 3.11+ 标准库（零第三方依赖）+ SQLite WAL + 原生 HTML/CSS/JS + Chrome/Edge CDP + MCP 的本地多 Agent 协作工作台。

### 本版变更（v0.8.1.1）
- **增强远程更新检测可靠性（`updater.py`）**：当 GitHub 匿名 API 返回 HTTP 403（请求限频）、404 或网络异常时，自动回退至 `git ls-remote --tags origin` 检测远程版本标签，确保共享网络或私有仓库环境下检查更新依然可用。
- **发布文档与占位文案清理**：将 Release 说明、更新日志、问题台账、代码注释及前端占位示例全面收敛为平台功能本身，移除与项目无关的背景描述与非通用示例。

### 核心能力概览
- **跨平台 7 引擎自动探测**：支持 Windows / macOS / Linux 自动识别 **Antigravity、Codex、Codex · OpenCode Go、DeepSeek Harness、OpenCode、Claude Code、ZCode** 与 Chrome/Edge/Chromium，支持设置页及 `KAIRODEN_BIN_*` 环境变量覆盖路径。
- **多项目与独立盲审隔离**：项目与群组无缝切换，内置 `submit_review_report` 结构化审稿门禁、≥2 人背对背盲审隔离墙与产物 SHA-256 指纹变更检测。
- **精准路由与可观测性**：多选 `@`、主责/并行切换、`fyi` 仅告知防误唤醒、运行中插话（打断/注入/排队）、静默卡死看门狗与成员工作台。
- **方法论库与内置管家（Steward）**：三赛道精炼方法论（含批判边界与历史归档），以及双模式管家（OpenAI 兼容 API / 本机只读 DSH 兜底）、平台自持三层记忆、滚动压缩、本地巡检与分级批准卡。
- **零服务器远程更新**：支持网页内检查更新与安全 `git pull --ff-only` 一键升级（`.gitignore` 保护 `data/` 与 `browser_profile/`）。

### 快速启动
1. 下载解压 `kairoden-lab-v0.8.1.1.zip`（或 `git clone https://github.com/Patisight/Kairoden-Lab.git`）。
2. 需要 Python `3.11+`（推荐 `3.13`），无需安装任何第三方 pip 包。
3. 运行 `start.bat`（Windows）或 `./start.sh`（macOS / Linux），浏览器访问 `http://127.0.0.1:8787/`。
