# Kairoden Lab v0.8.2.0-beta.5 (Early Access)

> **Early Access / Pre-release**: Improves Kairoden Steward clarity, fixes cross-room proposal misrouting and stale pending cards, adds one-click review dispatch & task creation, and consolidates the sidebar into a fixed **Research Group + Review Group** with in-room round switching.

## What Changed in v0.8.2.0-beta.5
- **Fix Misrouted Reminders (`ST-01`)**: `member_remind`, `task_update`, `task_create`, and `mission_update` now always default to the root research group; failed legacy reminders targeting a sealed review round offer a one-click **Retry in Research** button.
- **Auto-Supersede Old Proposals (`ST-02`)**: Applying any `playbook_*` proposal marks conflicting sibling `pending` proposals as `superseded` and warns on archived sources.
- **Plain-Language Cards & Receipts (`ST-03`)**: Removed repetitive permission boilerplate; every card now displays origin mode (`Direct` / `Rewritten` / `New Action` / `Dispatch Review`), target/audience scope, and structured action/result receipts; failures refresh UI immediately.
- **Cross-Room Review Dispatch & Fixed Review Group (`ST-04`)**: Added `review_dispatch` and `task_create` Steward actions. Left rail now stays clean with **Research Group** and **Review Group**; individual review rounds switch cleanly inside the Review Group header with full blind-review isolation preserved.

---

## 中文说明（抢先体验版）

> **抢先体验版（Pre-release）**：基于真实使用反馈升级 Kairoden 管家透明度与执行可靠性，新增跨群派审与新建任务能力，并将左栏收束为固定「科研群 + 评审群（内嵌轮次切换）」。

### 本版变更（v0.8.2.0-beta.5）
- **修复提案跨群串台（`ST-01`）**：`member_remind`、`task_update`、`task_create`、`mission_update` 默认路由回母课题科研群；旧的已封存评审提醒卡片支持一键「改发到科研群重试」。
- **冲突旧提案自动替代（`ST-02`）**：批准 `playbook_*` 提案后，自动将关联同一条目 ID 的其余 `pending` 提案标为「已替代（superseded）」，并对源条目已归档的待审卡片提示跳过。
- **大白话卡片与回执（`ST-03`）**：精简免责套话，卡片新增来源标签（`原样执行` / `管家已改写` / `新拟动作` / `跨群派审`）、目标与受众说明及三行结果回执；失败立即刷新面板状态。
- **跨群派审与固定「评审群」（`ST-04`）**：新增 `review_dispatch` 与 `task_create` 提案类型及「派审最新版」快捷按钮；左栏固定仅展示「科研群」和「评审群」，各轮次评审记录通过顶部下拉条切换（底层盲审隔离与文件指纹完整保留）。
