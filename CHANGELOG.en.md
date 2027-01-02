# Kairoden Lab · Changelog (English)

[简体中文台账](CHANGELOG.md) | **English**

> **Current Version**: `v0.8.2.0-beta.6` (2027-01-02 · Early Access)  
> **Versioning Scheme**: Pre-1.0 four-part semantic versioning `v0.<milestone>.<feature>.<patch>` (pre-releases append `-beta.N` / `-rc.N`)  
> **Machine-Readable Ledger**: [ISSUES_AND_VERSIONS.json](ISSUES_AND_VERSIONS.json)

---

## v0.8.2.0-beta.6 · 2027-01-02 · Early Access: Steward Evidence Loop & Runtime Hardening

- **Full Roster Injection & Recipient Guard (`ST-05`)**: Steward always receives both research and review member rosters and auto-calibrates `member_remind` mismatches when title/reason unambiguously names a different member.
- **Read-Only Evidence Lookup & Operational Proposals (`ST-06`)**: Added bounded `steward_lookup` (`read_jobs`, `read_messages`, `read_review_reports`, `read_task_detail`, `check_project_files`, `read_job_log_tail`) with path containment and secret filtering. Preloads recent job root causes and latest review reports into freeform chat. Added `alert_dismiss`, `job_cancel`, `job_retry`, and `description`/`acceptance` editing in `task_update`.
- **MCP CLI Ergonomics & DSH Search Guard (`MC-01`)**: `mcp_server.py --cli tool` now supports `--args`, `--args-file`, `--task-id`, `--rel-path`, `--note`, flag-to-payload mapping, and clean 1-line JSON errors. Gives DSH an exact CLI cheat sheet and instructs it not to loop on `HTTP 402` built-in search errors.
- **Codex `--effort` & Quota Pause (`DP-01`)**: Replaced deprecated `-c model_reasoning_effort` with `--effort <LEVEL>`, detects Codex `hit your usage limit` with reset ETA, and pauses auto-dispatch to stop wasting follow-up runs.
- **Root-Cause-First Error Summaries (`DP-02`)**: Filters non-actionable noise (`deprecated`, `Statsig`, `stale revision`, `Model metadata`, `root agent idle`) and surfaces concise Chinese root causes and recovery hints first.
- **Review Tag Clarity & Dismissible Alerts (`RV-01`)**: Added `"部分引文缺失"` alongside `"无权取得原文"` and non-destructive `dismissed_alerts` soft-collapse (`POST /api/messages/dismiss`).

---

## v0.8.2.0-beta.5 · 2027-01-01 · Early Access: Steward Clarity, Cross-Room Dispatch & Fixed Review Group

- **Fix Misrouted Reminders (`ST-01`)**: Proposals for `member_remind`, `task_update`, `task_create`, and `mission_update` now always target the root research group rather than whichever sealed review round the PI happened to view. Legacy failed reminders targeting a sealed round now expose a one-click **Retry in Research** action (`decision="retry_research"`).
- **Auto-Supersede Conflicting Proposals (`ST-02`)**: Applying any `playbook_*` proposal marks sibling `pending` proposals touching the same rule IDs as `superseded`, and flags already-archived merge sources with a stale warning.
- **Plain-Language Proposal Cards & Receipts (`ST-03`)**: Removed repetitive disclaimer boilerplate, added origin badges (`Direct` / `Rewritten` / `New Action` / `Dispatch Review`), explicit target/audience metadata, and structured action/result/next-step receipts. Approval failures now immediately refresh the Steward drawer.
- **`review_dispatch`, `task_create` & Fixed Review Group (`ST-04`)**: Steward can now draft one-click review-assignment proposals (`review_dispatch`) for newly delivered drafts and create board tasks (`task_create`). The left rail now shows two fixed channels — **Research Group** and **Review Group** — with per-round switching (and `+ New Round`) inside the Review Group header, preserving full blind-review isolation and SHA-256 traceability without cluttering the sidebar.

---

## v0.8.2.0-beta.4 · 2027-01-01 · Early Access: Audit Hardening (KL-01~06 / GT-01~02)

- **Channel-Safe Plan-Based Updates (`KL-01`)**: `check_for_updates()` now issues an explicit plan bound to `repo`/`channel`/`target_tag`/`target_commit` and never treats branch-tip commits as `stable` updates. `apply_git_update()` verifies the plan, channel, clean tree, and idle dispatch queue before pinning the exact verified release tag (never blindly running `git pull`).
- **Complete Plugin Disable & Manifest Approval (`KL-02`)**: Records `approved_sha256` and approved commands at registration; disabled plugins refuse `start_plugin_ui()` and skip health probes; modified manifests require explicit `confirm_changes=True` before loading or launching.
- **Bounded Plugin RPC Timeouts & Isolation (`KL-03`)**: Added threaded queue-based stdout reading, sanitized stderr ring buffers, explicit init/list/call timeouts, and `last_error` reporting so a stalled plugin never blocks built-in `emc-team` tools.
- **Plugin Scope & Interjection Forwarding (`HF-06`)**: `mcp_server.py` injects bound `project_id`/`owner_member`/`task_id`/`room_type` into plugin tool calls and routes plugin outputs through the `active_goal` + `⚡_PI_MID_RUN_INTERJECTION` side-channel.
- **Script Reliability (`KL-04`)**: Hardened `stop.bat` (dynamic `KAIRODEN_HOME` PID lookup + `server.py` command-line check), routed `update.bat`/`update.sh` through `updater.py --apply` with strict exit codes, and set Git `+x` executable bits on `start.sh` and `update.sh`.
- **Legacy Unverified Verdict Flag (`KL-05`)**: Non-destructively flags review rooms marked `通过` without `review_submissions` or `review_verdict_history` rows via `legacy_unverified_verdict=True` and a `Legacy Unverified` UI badge.
- **Channel / Storage / Plugin Transparency (`KL-06`)**: Update modal surfaces active channel, program dir, user data dir, enabled plugin versions, and a Beta/Stable parallel isolation tip.
- **CI & Hygiene (`GT-01` / `GT-02`)**: Expanded `.gitignore`, added tracked-file hygiene checks and strict tag regex validation in GitHub Actions, and added bilingual `COMPATIBILITY.md`.

---

## v0.8.2.0-beta.3 · 2027-01-01 · Early Access: Optional Plugin Host & UI Polish

- **Optional Extension Plugin Host (`I-67`)**: Added `plugins.py` (pure stdlib) with `<DATA_DIR>/plugins.json` registration driven by `kairoden_plugin.json`. Dynamically proxies enabled plugin stdio MCP tools via `mcp_server.py` and renders enable/disable/UI launch controls inside **Settings → Extension Plugins** without coupling any heavy dependencies into Kairoden Lab core.
- **Version Badge & Tooltip Polish (`I-68`)**: Added `white-space: nowrap` to `.ver-pill` and translated `#versionBtn.title` directly via `KairodenI18n.t(...)` during `/api/state` polling.

---

## v0.8.2.0-beta.2 · 2027-01-01 · Early Access: User-Data Separation, MITNC-1.0 & i18n Fixes

- **License Update (`I-63`)**: Switched `LICENSE` and README notices to canonical **MIT + NO CLAUDE License (MITNC-1.0)** (`SPDX-License-Identifier: LicenseRef-MITNC-1.0`), excluding Anthropic, PBC and its affiliates, crawlers, tools, products, and services, with mandatory flow-down and EU DSM Article 4(3) TDM opt-out.
- **Engine Scope Cleanup (`I-64`)**: Removed the built-in `claude` CLI adapter from `core.py`, `dispatcher.py`, `stream_parser.py`, and UI selectors/cards (6 supported engines remain: `antigravity`, `codex`, `codex_go`, `dsh`, `opencode`, `zcode`), backed by a regression assertion.
- **Program vs. User-Data Separation (`I-65`)**: Added `resolve_home_dir()` (`KAIRODEN_HOME` env override → existing portable `data/` / `browser_profile/` → OS standard user-data directory) covering DB, secrets, PID, port lock, logs, and browser profile. The update modal and startup logs display active paths and mode.
- **i18n Round-Trip & Dynamic Attribute Fixes (`I-66`)**: Fixed `#shutdownBtn` keeping `"Stop"` when toggled back to Chinese, and observed `title`/`placeholder` attribute mutations so dynamic tooltips translate immediately in English mode.

---

## v0.8.2.0-beta.1 · 2027-01-01 · Early Access: Bilingual UI & Update Channels

- **Zero-Dependency Chinese ↔ English Switcher (`I-61`)**: Added `web/i18n.js` with an `EN` / `中文` toggle (`kairoden-lang` in `localStorage`) and lossless original-text caching that never modifies chat bodies, Markdown, code blocks, or file previews. Steward replies follow the selected language and the Changelog modal loads `CHANGELOG.en.md` in English mode.
- **Stable vs. Early Access (Beta) Channels (`I-62`)**: Upgraded `parse_semver()` for proper pre-release ordering (`0.8.1.1 < 0.8.2.0-beta.1 < 0.8.2.0`), added an amber beta badge + update-channel selector (`Stable` / `Early Access (Beta)`), and configured GitHub Actions to mark pre-release tags with `prerelease: true`.

---

## v0.8.1.1 · 2027-01-01 · Update Fallback & Release Hygiene

- **Git Fallback for Update Checks (`I-59`)**: When the unauthenticated GitHub REST API hits HTTP 403 (rate limit), 404, or a network error, `updater.py` automatically falls back to `git ls-remote --tags origin` (and checks tracked branch HEAD commits) so version checks work reliably on shared networks and private repositories.
- **Project-Only Documentation & Placeholders (`I-60`)**: Scoped release notes, changelogs, issue ledger entries, code comments, and UI placeholders strictly to Kairoden Lab platform functionality. Added automated checks to prevent non-generic example strings from creeping back in.

---

## v0.8.1.0 · 2027-01-01 · Cross-Platform Engine Discovery & Zero-Server Updates

- **Environment Decoupling & Security (`I-54`)**: Fresh installs default to a generic workspace and `KAIRODEN_DEFAULT_PROJECT_ROOT`. `.gitignore` excludes SQLite DBs, API secrets, runtime screenshots, logs, and `browser_profile/`.
- **Cross-Platform 7-Engine Discovery + OpenCode & Claude Code (`I-55`)**: Added native `opencode` (`opencode run --format json`) and `claude` (`claude -p --output-format stream-json`) adapters with streaming parsers. All 7 engines (`antigravity`, `codex`, `codex_go`, `dsh`, `opencode`, `claude`, `zcode`) and browsers use 4-tier discovery: `KAIRODEN_BIN_*` env var → UI `engine_paths` override → `PATH` → OS default paths.
- **Cross-Platform Runtime & Scripts (`I-56`)**: Added POSIX `fcntl.flock` alongside Windows mutex/`msvcrt` locking, macOS/Linux browser and terminal discovery, plus `start.bat` / `stop.bat` / `start.sh` / `update.bat` / `update.sh`.
- **Zero-Server GitHub Updater (`I-57`)**: Pure stdlib GitHub Releases/Tags update checker (`updater.py`) with safe `git pull --ff-only` and dirty working-tree guards.
- **Open-Source Standards (`I-58`)**: Added MIT `LICENSE`, `CONTRIBUTING.md`, bilingual docs, and Windows + Ubuntu GitHub Actions CI & Release packaging.

---

## Earlier Version Summary (`v0.1.0.0 → v0.8.0.0`)

Full Chinese module details and issue counts (`77` tracked items: `75` completed, `2` pending external-environment verification) are available in [CHANGELOG.md](CHANGELOG.md).

| Version | Date | Milestone Summary |
| :--- | :--- | :--- |
| `v0.8.0.0` | 2027-01-01 | Embedded **Kairoden Steward**: dual-mode API/DSH routing, platform-owned 3-tier memory, rolling compression, deterministic local audit, and approval cards |
| `v0.7.0.0` | 2026-12-31 | 17-item quality sweep (`QA-01`–`QA-17`): structured review gates, 6-channel blind review wall, SHA-256 drift detection, delivery cards, full history search |
| `v0.6.1.0` | 2026-12-27 | Seamless group switching, 3-track critical Playbook with versioned archival, DSH native credentials & NDJSON streaming |
| `v0.6.0.0` | 2026-12-27 | Persistent goal protection, multi-round independent review groups, exact skip semantics, anti-collision wake routing |
| `v0.5.0.0` | 2026-12-26 | Human-readable member workbench, default mid-run interjection, stall watchdog, CDP Shadow DOM/iframe upgrade, ZCode session recovery |
| `v0.4.0.0` | 2026-12-25 | Per-member isolated browser tabs, cookie-backed downloads, shared worklog, draggable workspace splitters |
| `v0.3.0.0` | 2026-12-24 | Shared Chrome CDP browser bridge, `ask_pi` suspend/resume cards, inline PDF preview, context token alerts |
| `v0.2.0.0` | 2026-12-22 | Unified multi-project platform, dynamic engine-decoupled members, precise multi-`@` routing, full-access presets |
| `v0.1.0.0` | 2026-12-20 | Initial SQLite WAL + MCP multi-agent group chat workbench, Markdown renderer, and log rotation |
