# Kairoden Lab v0.8.2.0-beta.1 (Early Access)

> **Early Access / Pre-release**: Marked with a `-beta.1` suffix for real-world preview testing. Conservative users can stay on `v0.8.1.1` (Stable) by keeping the update channel set to **Stable**.

## What Changed in v0.8.2.0-beta.1

- **Chinese ↔ English UI Switcher (`web/i18n.js`)**: Zero-dependency `EN` / `中文` toggle in the top-left header with `localStorage` persistence (`kairoden-lang`). Uses lossless original-string caching so switching back and forth never alters chat messages, Markdown bodies, code blocks, or file previews.
- **English Steward & Changelog Support**: In English mode, Kairoden Steward replies in English (preserving JSON keys/IDs) and the Changelog modal displays `CHANGELOG.en.md`.
- **Early Access (Beta) vs. Stable Update Channels (`updater.py`)**: Full pre-release SemVer ordering (`0.8.1.1 < 0.8.2.0-beta.1 < 0.8.2.0`), amber preview badge in the top-left corner, channel selector (`Stable` / `Early Access (Beta)`) in the update modal, and automatic `prerelease: true` tagging in GitHub Actions Releases.

## Quick Start & Channel Switching

1. Run `start.bat` (Windows) or `./start.sh` (macOS / Linux), then open `http://127.0.0.1:8787/`.
2. Click `EN` / `中文` under the brand title to switch UI language immediately.
3. Click the version badge to switch between **Stable** and **Early Access (Beta)** update checks.

---

## 中文说明（抢先体验版）

> **抢先体验版（Pre-release）**：带 `-beta.1` 标识，供提前试用与问题反馈。希望保持稳妥的用户可在更新通道中保留 **正式版 (Stable)**（`v0.8.1.1`）。

### 本版变更（v0.8.2.0-beta.1）
- **零依赖中英文一键切换（`web/i18n.js`）**：左上角新增 **`EN` / `中文`** 切换胶囊（状态持久化在 `kairoden-lang`）。采用原始文本缓存，切换无损可逆，且严格跳过群聊正文、Markdown、代码块与文件预览内容。
- **双语管家与英文更新日志**：英文模式下，Kairoden Steward 自动按英文回复（保留 JSON 键名与 ID），版本弹窗「Full Markdown」直接加载 `CHANGELOG.en.md`。
- **正式版 / 抢先体验版双通道更新（`updater.py`）**：补齐预发布语义版本排序（`0.8.1.1 < 0.8.2.0-beta.1 < 0.8.2.0`）、左上角琥珀色测试版徽标、版本弹窗通道下拉框（正式版 / 抢先体验版），以及 GitHub Actions 自动识别预发布标签并标记 `Pre-release`。

### 快速体验
1. 运行 `start.bat`（Windows）或 `./start.sh`（macOS / Linux），访问 `http://127.0.0.1:8787/`。
2. 点击左上角 **`EN` / `中文`** 无刷新切换中英文界面。
3. 点击版本号可切换 **正式版 (Stable)** 与 **抢先体验版 (Beta)** 检查更新。
