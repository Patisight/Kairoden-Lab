# Kairoden Lab v0.8.2.0-beta.4 (Early Access)

> **Early Access / Pre-release**: Reliability hardening release addressing all Kairoden Lab & governance findings (`KL-01`–`KL-06`, `GT-01`–`GT-02`) plus scoped plugin integration (`HF-06`). Users preferring Stable should remain on `v0.8.1.1`.

## What Changed in v0.8.2.0-beta.4
- **Channel-Safe Plan-Based Updater (`KL-01`)**: `check_for_updates()` builds an immutable update plan bound to `repo`, `channel`, `target_tag`, and `target_commit`. `apply_git_update()` refuses missing/stale/mismatched plans, blocks prereleases on `stable`, refuses dirty trees or active dispatch jobs, and pins the exact verified release tag instead of running `git pull`.
- **Plugin Lifecycle & Manifest Approval (`KL-02`)**: Tracks `approved_sha256` and approved commands; disabled plugins refuse `start_plugin_ui()` and skip health probes; modified manifests require explicit confirmation (`confirm_changes=True`).
- **Bounded Plugin RPC Timeouts (`KL-03`)**: Queue-based stdout reading with explicit init/list/call timeouts, sanitized stderr tail, `last_error` reporting, and isolation from built-in `emc-team` tools.
- **Scope & Interjection Integration (`HF-06`)**: `mcp_server.py` injects bound `project_id`/`owner_member`/`task_id`/`room_type` into plugin calls and passes plugin results through `active_goal` and mid-run PI interjections.
- **Scripts, Legacy Flag & Transparency (`KL-04`–`KL-06`)**: Hardened `stop.bat` / `update.bat` / `update.sh` with strict exit codes and executable bits; non-destructively flags legacy unverified `通过` review rooms; shows channel, data dir, enabled plugin versions, and Beta/Stable isolation tip.
- **CI & Hygiene (`GT-01` / `GT-02`)**: Hardened `.gitignore`, added tracked-file hygiene scan, strict release tag regex, and bilingual [COMPATIBILITY.md](COMPATIBILITY.md).

---

## 中文说明（抢先体验版）

> **抢先体验版（Pre-release）**：针对联合审计报告完成全部主平台与治理整改项（`KL-01`–`KL-06`、`GT-01`–`GT-02`）及插件作用域透传（`HF-06`）。追求稳妥的用户可停留在 **正式版 (Stable)** `v0.8.1.1`。

### 本版变更（v0.8.2.0-beta.4）
- **通道隔离的计划式精准更新（`KL-01`）**：`check_for_updates()` 返回绑定 `repo/channel/target_tag/target_commit` 的更新计划；`apply_git_update()` 强制校验计划、通道、干净工作区与空闲调度队列，禁止直接 `git pull` 未标记分支，仅精准切换至已校验标签提交。
- **插件彻底停用与清单变更确认（`KL-02`）**：记录 `approved_sha256` 与已批准命令；停用插件禁启界面且不探测健康检查；清单/命令漂移需显式确认后方可启用或启动。
- **插件 RPC 有界超时与错误隔离（`KL-03`）**：采用队列读取线程 + 脱敏 stderr 环形缓存 + 分阶段超时，暴露 `last_error` 且单个慢/坏插件不影响内置 `emc-team` 工具。
- **插件作用域与插话透传（`HF-06`）**：调用外部插件工具时注入绑定 `project_id`/`owner_member`/`task_id`/`room_type`，插件返回值统一经过 `active_goal` 与 `⚡_PI_MID_RUN_INTERJECTION`。
- **脚本可靠性、历史待核标记与透明度（`KL-04`–`KL-06`）**：加固 `stop.bat` / `update.bat` / `update.sh` 与 `+x` 执行位；非破坏性标记缺少正式提交/裁定留痕的历史“通过”审核群；更新弹窗展示通道、数据目录、已启用插件版本与并行隔离建议。
- **CI 与仓库卫生（`GT-01` / `GT-02`）**：强化 `.gitignore`、增加敏感追踪文件扫描、严格标签正则与双语兼容矩阵 [COMPATIBILITY.md](COMPATIBILITY.md)。
