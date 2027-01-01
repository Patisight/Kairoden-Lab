# Kairoden Lab v0.8.2.0-beta.3 (Early Access)

> **Early Access / Pre-release**: Marked with `-beta.3` for preview testing. Conservative users can remain on `v0.8.1.1` (Stable) by keeping the update channel set to **Stable**.

## What Changed in v0.8.2.0-beta.3

- **Optional Extension Plugin Host (`plugins.py`)**: Zero-bloat external plugin registry (`<DATA_DIR>/plugins.json`, gitignored) driven by `kairoden_plugin.json` manifests. Plugins stay completely decoupled from Kairoden Lab core — when registered and enabled in **Settings → Extension Plugins**, `mcp_server.py` dynamically proxies their stdio MCP tools to AI agents, and users can start/stop/open each plugin's local UI directly from the card.
- **UI & i18n Polish**: Prevented long pre-release badges from wrapping in the left rail (`white-space: nowrap`) and applied `KairodenI18n.t(...)` directly when refreshing `#versionBtn.title` during polling.

---

## 中文说明（抢先体验版）

> **抢先体验版（Pre-release）**：带 `-beta.3` 标识，供提前试用与反馈。希望保持稳妥的用户可在更新通道保留 **正式版 (Stable)**（`v0.8.1.1`）。

### 本版变更（v0.8.2.0-beta.3）
- **可选扩展插件宿主（`plugins.py`）**：纯标准库零耦合插件注册机制（用户配置保存在 `data/plugins.json`，已 gitignore），通过 `kairoden_plugin.json` 清单按需接入外部插件（如 `HFSS-Optimizer`）。启用后 `mcp_server.py` 动态代理插件 MCP 工具给 AI 成员，并在「成员设置 → 扩展插件」提供一键启停/打开独立界面、启用/停用和移除。未启用时零后台占用、不往核心塞入任何重型依赖。
- **左上角角标与悬浮提示打磨**：`.ver-pill` 增加 `white-space: nowrap` 避免 `v0.8.2.0-beta.3` 折行；`app.js` 轮询更新 `#versionBtn.title` 时直接走 `KairodenI18n.t(...)` 消除英文模式瞬时回弹。
