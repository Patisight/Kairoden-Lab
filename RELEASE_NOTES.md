# Kairoden Lab v0.8.1.0

First public-ready Pre-1.0 release of **Kairoden Lab** — a zero-dependency, local-first multi-agent research collaboration workbench built on Python 3.11+ stdlib, SQLite WAL, vanilla HTML/CSS/JS, Chrome/Edge CDP, and MCP.

## English

### Highlights
- **Rebranded to Kairoden Lab**: Clean project identity, `KL` UI branding, `kairoden-lab-v0.8.1.0.zip` clean release archive, `KAIRODEN_*` env vars (with legacy `STARHEAVEN_*` read fallback), and fresh `data/kairoden.db` (existing local `data/starheaven.db` continues seamlessly).
- **Zero Personal Hardcodes & Tightened Security**: Removed personal paths/names/institution strings (verified by unit tests) and added `data/*.png` / `data/browser_latest.png` to `.gitignore` alongside DBs, logs, secrets, and `browser_profile/`.
- **Cross-Platform 7-Engine Auto-Discovery**: Added native **OpenCode** (`opencode run --format json`) and **Claude Code** (`claude -p --output-format stream-json`) adapters alongside **Antigravity, Codex, Codex · OpenCode Go, DeepSeek Harness, and ZCode**, with 4-tier binary discovery across Windows, macOS, and Linux.
- **Zero-Server Remote Updates**: Built-in GitHub Releases/Tags update checker (`updater.py`) with safe `git pull --ff-only` upgrades that preserve ignored local data.
- **Core Platform Capabilities Included**: Multi-project/group isolation, precise multi-`@` routing, default mid-run interjection, `submit_review_report` blind-review isolation wall, 3-track critical Playbook memory, and embedded **Kairoden Steward** with dual-mode API/DSH routing and 3-tier platform-owned memory.
- **Bilingual Documentation**: Added [README.en.md](README.en.md) and [CHANGELOG.en.md](CHANGELOG.en.md) paired with Chinese [README.md](README.md) and [CHANGELOG.md](CHANGELOG.md).

### Quick Start
1. Download and extract `kairoden-lab-v0.8.1.0.zip` (or `git clone https://github.com/Patisight/Kairoden-Lab.git`).
2. Requires Python `3.11+` (`3.13` recommended) and zero `pip install` steps.
3. Run `start.bat` (Windows) or `./start.sh` (macOS / Linux), then open `http://127.0.0.1:8787/`.

> **Note**: Earlier internal milestones (`v0.1.0.0 → v0.8.0.0`) are summarized in `CHANGELOG.md` / `CHANGELOG.en.md` and intentionally not published as separate historical release tags.

---

## 中文说明

**Kairoden Lab** 首个开源就绪 Pre-1.0 正式版本（`v0.8.1.0`）——基于纯 Python 3.11+ 标准库（零第三方依赖）+ SQLite WAL + 原生 HTML/CSS/JS + Chrome/Edge CDP + MCP 的本地多 Agent 科研协作工作台。

### 本版亮点
- **全面启用 `Kairoden Lab` 品牌**：统一 UI 标识（`KL`）、`kairoden-lab-v0.8.1.0.zip` 发布包名、`KAIRODEN_*` 环境变量（兼容旧 `STARHEAVEN_*` 读取）；全新安装默认创建 `data/kairoden.db`，已有本地 `data/starheaven.db` 自动平滑兼容不丢数据。
- **彻底去个人化与防泄密加固**：清理全部个人路径、用户名与机构文案（单测自动校验）；[.gitignore](.gitignore) 补齐 `data/*.png` / `data/browser_latest.png`，严防数据库、密钥、运行截图与浏览器 Cookie 误传。
- **跨平台 7 引擎自动探测**：新增原生 **OpenCode** 与 **Claude Code** 适配器，联合 **Antigravity、Codex、Codex · OpenCode Go、DeepSeek Harness、ZCode** 支持 Windows / macOS / Linux 四级自动发现与自定义路径覆盖。
- **零服务器 GitHub 远程更新**：内置 `updater.py` 对接 GitHub Releases/Tags 检测新版，支持安全 `git pull --ff-only` 一键升级且绝不覆盖本地数据。
- **已内置核心协作能力**：多项目/独立审核群无缝切换、精准多选 `@`、默认中途插话、背对背盲审隔离墙、三赛道批判方法论库，以及双模式「Kairoden 管家（Steward）」三层持久化记忆。
- **中英双语文档齐备**：同步提供 [README.md](README.md) / [README.en.md](README.en.md) 与 [CHANGELOG.md](CHANGELOG.md) / [CHANGELOG.en.md](CHANGELOG.en.md)。

### 快速启动
1. 下载解压 `kairoden-lab-v0.8.1.0.zip`（或 `git clone https://github.com/Patisight/Kairoden-Lab.git`）。
2. 需要 Python `3.11+`（推荐 `3.13`），无需安装任何第三方 pip 包。
3. 运行 `start.bat`（Windows）或 `./start.sh`（macOS / Linux），浏览器访问 `http://127.0.0.1:8787/`。

> **说明**：早期内测演进（`v0.1.0.0 → v0.8.0.0`）已完整归档于 `CHANGELOG.md` / `CHANGELOG.en.md`，本次仅发布最新稳定版 `v0.8.1.0` Release，不补发历史旧 tag。
