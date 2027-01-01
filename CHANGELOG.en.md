# Kairoden Lab · Changelog (English)

[简体中文台账](CHANGELOG.md) | **English**

> **Current Version**: `v0.8.1.1` (2027-01-01)  
> **Versioning Scheme**: Pre-1.0 four-part semantic versioning `v0.<milestone>.<feature>.<patch>`  
> **Machine-Readable Ledger**: [ISSUES_AND_VERSIONS.json](ISSUES_AND_VERSIONS.json)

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
