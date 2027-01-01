# Kairoden Lab · 多 Agent 科研协作平台

**简体中文** | [English](README.en.md)

> **当前版本**：`v0.8.2.0-beta.3`（抢先体验版 · Pre-1.0 · 2027-01-01）  
> **许可证**：[MIT + NO CLAUDE License (MITNC-1.0)](LICENSE)（`SPDX-License-Identifier: LicenseRef-MITNC-1.0`）  
> *说明：采用社区通行的 **MITNC-1.0** 协议——除排除主体 **Anthropic, PBC** 及其关联方、爬虫、产品与服务（含 **Claude、Claude Code、ClaudeBot** 等）外，其余用户享有与 MIT 相同的自由使用与修改权限；衍生作品须继续保留第 2 条排除条款。注：按 OSI 标准定义，该协议属于源码可用（Source-Available）定制许可协议，而非 OSI 认证开源协议。*
> **技术栈**：纯 Python 3.11+ 标准库（零第三方依赖）+ SQLite WAL + 原生 HTML/CSS/JS + 本地 Chrome/Edge CDP + MCP

面向科研团队与工程协作的**零依赖本地多 Agent 群聊协作、独立盲审、方法论沉淀与内置 AI 管家工作台**。支持自动探测并接入你电脑上已安装的多个本地 CLI Agent（**Antigravity、Codex、Codex · OpenCode Go、DeepSeek Harness、OpenCode、ZCode**），在同一项目群组内协同完成复杂研究与工程交付。

> **为什么整个平台代码只有 ~1 MB？**  
> 本项目坚持**零第三方依赖、不打包 200 MB Electron 浏览器外壳、不塞入数百 MB 的 `node_modules`**，而是直接复用你本机已有的 Python、Chrome/Edge 与各 CLI Agent。这 ~1 MB 全部是可审计的纯核心源码（1.2 万+ 行），克隆秒完、启动毫秒级、数据完全留在本地。

---

## 核心特性（v0.8.1.1）

1. **跨平台通用 Agent 自动探测与路径覆盖（Windows / macOS / Linux）**：
   - 自动扫描本机已安装的 **Antigravity、Codex、Codex · OpenCode Go、DeepSeek Harness、OpenCode、ZCode** 以及 Chrome/Edge/Chromium；
   - 支持在「成员设置 → 本机引擎探测」或环境变量（`KAIRODEN_BIN_*`，兼容旧 `STARHEAVEN_BIN_*`）中指定自定义路径，支持一键为已就绪引擎创建团队成员。
2. **多项目隔离 + 群组无缝切换**：左栏区分顶层项目与项目内群组（`科研群` + 多轮 `独立审核群`），切换群组无刷新并保留分群草稿。
3. **精准多选 `@`、默认中途插话与路由可控**：支持多选任意 `1~N` 名成员、显式切换「主责统筹 1 人 ↔ 并行全部 N 人」、「仅告知（fyi）」防误唤醒，以及运行中默认「⚡ 立即插话 / 📥 温和注入 / ⏳ 排到本轮后」。
4. **可信独立审核与背对背盲审隔离**：`submit_review_report` 结构化审稿硬门禁、选 ≥2 名审稿员自动开启 6 通道背对背盲审隔离墙、放宽结论必填覆写理由并留痕、已回传审核群自动封存。
5. **跨项目三层批判方法论（Playbook）**：科研 / 审核 / 通用三赛道硬上限精炼注入，附批判边界与历史版本自动归档，防止记忆污染与教条化。
6. **内置「Kairoden 管家（Steward）」**：
   - 双模式驱动（优先直连 DeepSeek / 任意 OpenAI 兼容 API，未填 Key 或异常无缝切换本机只读沙箱 DSH）；
   - 平台自持模型无关三层记忆（Tier 1 近期对话 + Tier 2 自动/手动滚动压缩 + Tier 3 结构化长期记忆），切换模型/引擎记忆永不重置；
   - 随处可点「✨ 问管家」（`Alt+G`）私密说人话对比合并方法论、解读审稿与报错，所有写操作均先出「改前 → 改后」分级批准卡。
7. **零服务器 GitHub 远程版本更新**：点击左上角版本号弹窗的 **「检查远程更新」** 即可通过 GitHub Releases API 检测新版，并支持安全的 **`git pull --ff-only`** 一键更新（`.gitignore` 保护 `data/` 与 `browser_profile/` 100% 不被覆盖）。

---

## 快速开始（30 秒运行）

### 环境要求
- Python `3.11+`（推荐 `3.13`，无需安装任何 pip 包）
- 至少安装 1 个受支持的本地 CLI Agent（如 Codex / Antigravity / OpenCode / DeepSeek Harness / ZCode）
- 可选：Chrome / Edge / Chromium（用于共享研究浏览器与机构认证文献获取）

### 启动方式

```powershell
# Windows（或双击 start.bat）
python -u server.py --port 8787 --open
```

```bash
# macOS / Linux（或运行 ./start.sh）
python3 -u server.py --port 8787 --open
```

打开浏览器访问 `http://127.0.0.1:8787/`，进入 **「成员设置 → 本机 Agent 引擎自动探测」** 确认本机已检测到的引擎，即可点击 `+ 建成员` 快速组建团队。

### 远程更新与个人数据目录隔离（零服务器成本）

- **程序目录与个人数据分离（`KAIRODEN_HOME`）**：
  - 显式设置环境变量 `KAIRODEN_HOME` 可将数据库、密钥、日志与共享浏览器登录态指定到任意独立目录；
  - 若程序目录内已存在 `data/kairoden.db`、`data/starheaven.db` 或 `browser_profile/`，则自动进入**便携原地模式**，无缝兼容老用户；
  - 全新安装默认写入系统标准用户目录（Windows: `%LOCALAPPDATA%\KairodenLab\`，macOS: `~/Library/Application Support/KairodenLab/`，Linux: `$XDG_DATA_HOME/kairoden-lab/` 或 `~/.local/share/kairoden-lab/`），重克隆仓库或覆盖解压新版 ZIP **绝不丢失个人数据**。
  - 点击左上角版本号即可在更新弹窗内实时查看当前「程序目录 / 个人数据目录」与运行模式。
- **网页内更新**：点击左上角版本号 → 选择「正式版 (Stable)」或「抢先体验版 (Beta)」→「检查远程更新」→「⬇ 一键 Git 更新」；
- **命令行更新**：运行 `update.bat`（Windows）或 `./update.sh`（macOS / Linux）。

---

## 模块结构

| 文件 / 目录 | 职责说明 |
|---|---|
| `server.py` | 本地 HTTP 工作台服务（仅绑定 `127.0.0.1`，跨平台单实例锁与静态/API 路由） |
| `core.py` | SQLite WAL 数据层（项目、成员、群聊、任务门禁、盲审隔离、方法论与管家三层记忆） |
| `dispatcher.py` | 跨平台 6 引擎自动探测与调度器、防卡死看门狗与插话控制 |
| `steward.py` | 内置「Kairoden 管家」核心（双模式 LLM、三层记忆与滚动压缩、零开销巡检、分级执行器） |
| `updater.py` | 零服务器 GitHub Releases 检查与安全 `git pull --ff-only` 更新器 |
| `mcp_server.py` | 供各 CLI Agent 调用的零依赖 stdio MCP 工具服务 |
| `browser_bridge.py` | 跨平台 Chrome/Edge CDP 共享研究浏览器桥接器与 Cookie 直连下载 |
| `local_engines.py` | 本机 DSH 与 Codex OpenCode Go 脱敏配置读取 |
| `stream_parser.py` | 全引擎流式 JSONL/NDJSON 解析器（含 Codex / AGY / DSH / OpenCode / ZCode） |
| `web/` | 原生 HTML / CSS / JS 前端与自研 Markdown/路径渲染器 |
| `test_platform.py` | 离线回归单元测试套件 |
| `CHANGELOG.md` & `CHANGELOG.en.md` | 中英文更新日志与问题台账（结构化版本见 `ISSUES_AND_VERSIONS.json`） |

---

## 本地测试与安全说明

```powershell
python -m unittest -v test_platform
node --check web/app.js
node --check web/markdown.js
```

本仓库 [.gitignore](.gitignore) 已默认严格屏蔽 `data/steward_secret.json`、`data/kairoden.db*`、`data/starheaven.db*`、`data/*.png`、`data/dispatch_logs/`、`browser_profile/`（含浏览器登录 Cookie）等全部本机私密数据。首次推送 GitHub 前建议运行 `git status --ignored` 再次核验。贡献规范与版本号约定见 [CONTRIBUTING.md](CONTRIBUTING.md)。
