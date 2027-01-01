# Kairoden Lab v0.8.2.0-beta.2 (Early Access)

> **Early Access / Pre-release**: Marked with `-beta.2` for real-world preview testing. Conservative users can remain on `v0.8.1.1` (Stable) by keeping the update channel set to **Stable**.

## What Changed in v0.8.2.0-beta.2

- **Program vs. User-Data Directory Separation (`KAIRODEN_HOME`)**: Added `resolve_home_dir()` (`KAIRODEN_HOME` override → existing portable `data/` or `browser_profile/` → OS standard user-data directory `%LOCALAPPDATA%\KairodenLab` / `~/Library/Application Support/KairodenLab` / `~/.local/share/kairoden-lab`). Covers `data/`, `starheaven.db`/`kairoden.db`, `server.pid`, port locks, and `browser_profile/`. Re-cloning or replacing a Release ZIP never touches user data. The update modal now displays the resolved Program Dir, User Data Dir, and active mode.
- **i18n Polish Fixes**: Fixed `#shutdownBtn` keeping `"Stop"` when switching `EN → 中文`, and added `attributes: true` (`title`, `placeholder`) observation to `web/i18n.js` so dynamic tooltips (such as the Early Access version badge) translate immediately.
- **License & Engine Scope (`MITNC-1.0`)**: Adopted canonical **MIT + NO CLAUDE License (MITNC-1.0)** (`LicenseRef-MITNC-1.0`) and removed the built-in `claude` CLI engine adapter (`antigravity`, `codex`, `codex_go`, `dsh`, `opencode`, and `zcode` remain supported).

---

## 中文说明（抢先体验版）

> **抢先体验版（Pre-release）**：带 `-beta.2` 标识，供提前试用与问题反馈。希望保持稳妥的用户可在更新通道保留 **正式版 (Stable)**（`v0.8.1.1`）。

### 本版变更（v0.8.2.0-beta.2）
- **程序目录与个人数据目录彻底分离（`KAIRODEN_HOME`）**：新增 `resolve_home_dir()`，按「`KAIRODEN_HOME` 环境变量 → 原有便携 `data/` / `browser_profile/` 自动兼容 → 系统标准用户数据目录」三级解析，统一托管数据库、密钥、PID、端口锁、日志与共享浏览器登录态，重克隆或覆盖 ZIP 升级绝不丢数据；更新弹窗直接显示当前程序目录、个人数据目录与运行模式。
- **双语切换细节修复**：修复左下角退出按钮 `关闭 → Stop → 关闭` 往返时误覆盖原文的问题；`MutationObserver` 增加 `title` / `placeholder` 属性监听，确保动态悬浮提示在英文模式下实时翻译。
- **协议与引擎收敛（`MITNC-1.0`）**：采用标准 **MIT + NO CLAUDE License (MITNC-1.0)** 协议（`LicenseRef-MITNC-1.0`），并移除内置 `claude` CLI 引擎适配器（保留 `antigravity`、`codex`、`codex_go`、`dsh`、`opencode`、`zcode` 六大引擎）。
