# 参与贡献（Contributing Guide）

**简体中文** | [English](CONTRIBUTING.en.md)

欢迎为 **Kairoden Lab** 贡献代码、新的 Agent 引擎适配器或文档改进！

## 设计底线

1. **零第三方依赖**：后端严格使用 Python 3.11+ 标准库 + SQLite WAL，前端使用原生 HTML/CSS/JS（不引入臃肿的 `node_modules` 或 Electron 套壳）。
2. **数据库严格增量兼容**：任何表结构变更必须在 `core.init_db()` 中使用 `CREATE TABLE IF NOT EXISTS` 或幂等 `_add_col(...)`，绝不破坏旧版本用户的 `kairoden.db` / `starheaven.db`。
3. **零凭据泄露**：任何 API Key、凭据库内容或浏览器 Cookie 严禁输出到日志、前端响应或提交到 Git。

## 版本号规范（Pre-1.0 四段式语义版本）

在架构与跨平台生态达到大规模正式发布标准前，采用 `v0.<阶段>.<功能>.<热修>` 格式（例如 `v0.8.1.0`）：
- **第 1 位（`0` → `1`）**：仅在平台整体架构实现重大代际跃升并稳定对外正式发布时升为 `1.x`。
- **第 2 位（阶段里程碑）**：重要架构能力里程碑（如 `0.6` 独立审核、`0.7` 盲审与交付门禁、`0.8` 内置 Kairoden 管家）。
- **第 3 位（功能迭代）**：重要功能或开源通用化增强（如 `0.8.1.0` 跨平台自动发现与远程更新）。
- **第 4 位（热修补丁）**：缺陷修复与体验打磨（如 `0.8.1.1`）。

## 如何新增一个本地 CLI Agent 引擎

1. 在 `core.py` 的 `VALID_ENGINES`、`ENGINE_DEFAULT_COLORS`、`ENGINE_DEFAULT_MODE` 中登记引擎 ID。
2. 在 `dispatcher.py` 中添加跨平台 `discover_<engine>()`（遵循：环境变量 `KAIRODEN_BIN_<ENGINE>` → 设置页 `engine_paths` → `shutil.which` → Windows/macOS/Linux 常见安装目录），并在 `refresh_probe()`、`_invoke_cli()`、`open_member_terminal()` 中接入。
3. 在 `stream_parser.py` 添加流式解析函数 `parse_<engine>_line()`。
4. 在 `web/index.html`、`web/app.js` 注册引擎名称、权限预设与自动探测卡片。
5. 在 `test_platform.py` 补充离线单测。

## 本地验证命令

```powershell
python -m unittest -v test_platform
node --check web/app.js
node --check web/markdown.js
```

## 提交规范（Conventional Commits）

- `feat(engine): add opencode cli adapter`
- `fix(steward): preserve full rule diff preview`
- `docs(changelog): record v0.8.1.0 release notes`
- `test(updater): cover semver compare and dirty-tree guard`

## 许可协议

所有贡献均按 **MIT + NO CLAUDE License (MITNC-1.0)**（`LicenseRef-MITNC-1.0`）发布；改动面向用户的文档或界面时，请同步更新中英文版本。
