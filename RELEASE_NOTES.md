# Kairoden Lab v0.8.2.0-beta.6 (Early Access)

> **Early Access / Pre-release**: Hardens multi-agent runtime reliability (DSH MCP CLI ergonomics, Codex `--effort` & usage-limit pause, root-cause-first error diagnostics) and upgrades Kairoden Steward with read-only evidence verification, full roster validation, and operational proposals.

## What Changed in v0.8.2.0-beta.6
- **Steward v2 Evidence & Action Upgrade (`ST-05` / `ST-06`)**:
  - Injects full **research + review member rosters** into every Steward prompt and auto-calibrates/guards `member_remind` mismatches (prevents sending a ZCode reminder to `codex`).
  - Adds bounded **read-only evidence lookup** (`steward_lookup`: `read_jobs`, `read_messages`, `read_review_reports`, `read_task_detail`, `check_project_files`, `read_job_log_tail`) with strict path containment and secret blocking — Steward verifies files, logs, and review reports before answering.
  - Preloads recent jobs (with root causes) and latest review report summaries (`depth_tags`, `checked_scope`, `unchecked_items`) in freeform chat.
  - Adds `alert_dismiss`, `job_cancel`, `job_retry` proposals and full `description`/`acceptance` editing in `task_update`.
- **DSH & MCP CLI Reliability (`MC-01`)**:
  - `mcp_server.py --cli tool` now accepts `--args`, `--args-file`, `--task-id`, `--rel-path`, `--note`, merges CLI flags cleanly, and emits 1-line JSON errors instead of raw Python tracebacks.
  - Gives DSH an exact CLI cheat sheet and warns not to loop on `HTTP 402` built-in web search errors.
- **Codex Flags, Noise Filtering & Smart Error Classification (`DP-01` / `DP-02`)**:
  - Replaced deprecated `-c model_reasoning_effort=...` with `--effort <LEVEL>` in both `exec` and `exec resume`.
  - Strips non-actionable noise (`deprecated`, `Statsig timeout`, `stale revision`, `Model metadata fallback`, `root agent idle`).
  - Surfaces plain-Chinese root cause first (`usage limit` + reset ETA, `HTTP 402`, `502/503/504`, `Connect Timeout`, `ECONNRESET`, `max-tokens`, `EOF`) and pauses auto-dispatch on Codex `hit your usage limit`.
- **Review Tag Clarity & Dismissible System Alerts (`RV-01`)**:
  - Added `"部分引文缺失"` alongside `"无权取得原文"` so reviewers distinguish missing a few paywalled/legacy citations from total source unavailability.
  - Added non-destructive `dismissed_alerts` retention + `POST /api/messages/dismiss` + collapsed UI display.

---

## 中文说明（抢先体验版）

> **抢先体验版（Pre-release）**：基于真实长跑日志全面加固多引擎稳定性（DSH MCP CLI 易用性、Codex `--effort` 与额度熔断、根因优先异常摘要），并将 Kairoden 管家升级为「先查证再开口、不再发错人、真能管队列与告警」。

### 本版变更（v0.8.2.0-beta.6）
- **管家核查闭环与动作升级（`ST-05` / `ST-06`）**：
  - 上下文补齐**科研群 + 评审群完整花名册**，后端校验并自动校准 `member_remind` 接收人与标题不一致的低级错发；
  - 新增受控只读核查闭环 `steward_lookup`（`read_jobs`、`read_messages`、`read_review_reports`、`read_task_detail`、`check_project_files`、`read_job_log_tail`），严格限制项目目录与敏感文件过滤；
  - 自由对话自动预载近期任务根因与最新评审报告摘要（`depth_tags` / `unchecked_items`）；
  - 新增 `alert_dismiss`（折叠旧异常保留审计）、`job_cancel`、`job_retry` 提案卡，且 `task_update` 支持修改 `description` 与 `acceptance`。
- **DSH 与 MCP CLI 易用性修复（`MC-01`）**：
  - `mcp_server.py --cli tool` 支持 `--args`、`--args-file`、`--task-id`、`--rel-path`、`--note` 与参数自动映射，错误改为单行可读 JSON；
  - DSH 提示词提供精确 CLI 速查表，并提示遇 `HTTP 402` 内置付费搜索时勿反复重试。
- **Codex 参数、噪音过滤与根因优先诊断（`DP-01` / `DP-02`）**：
  - `exec` / `exec resume` 改为标准 `--effort <LEVEL>`；
  - 过滤 `deprecated`、`Statsig`、`stale revision`、`Model metadata`、`root agent idle` 等噪音，成功任务不再挂假报错；
  - 异常摘要置顶真实中文根因（额度耗尽含恢复时间、`HTTP 402`、`502/503/504`、连接超时、`ECONNRESET`、`max-tokens`、`EOF`），并识别 Codex `hit your usage limit` 自动暂停避免连环空跑。
- **审稿标签区分与可折叠旧告警（`RV-01`）**：
  - 新增「部分引文缺失」标签（与「无权取得原文」区分）；
  - 新增 `dismissed_alerts` 软忽略机制（保留全部审计记录，界面单行折叠）。
