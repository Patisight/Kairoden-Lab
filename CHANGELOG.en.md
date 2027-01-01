# Kairoden Lab · Changelog (English)

[简体中文台账](CHANGELOG.md) | **English**

> **Current Version**: `v0.8.1.0` (2027-01-01 · Open-Source Ready Release)  
> **Versioning Scheme**: Pre-1.0 four-part semantic versioning `v0.<milestone>.<feature>.<patch>` (`v1.0.0.0` is reserved for a major generational architecture milestone).  
> **Machine-Readable Ledger**: [ISSUES_AND_VERSIONS.json](ISSUES_AND_VERSIONS.json)

---

## v0.8.1.0 · 2027-01-01 · Open-Source Generalization, Cross-Platform Engine Discovery & Zero-Server Updates

### Highlights
- **Kairoden Lab Rebrand & Zero Personal Hardcodes (`I-54`)**:
  - Removed all personal paths, usernames, and institution names from runtime source files (enforced by automated unit test `test_v081_no_personal_hardcodes_or_secrets`).
  - Default fresh database uses `data/kairoden.db`, while existing local `data/starheaven.db` files continue working seamlessly as a legacy fallback.
  - Added `KAIRODEN_*` environment variables with legacy `STARHEAVEN_*` read fallbacks.
  - Hardened `.gitignore` to exclude `data/*.png` / `data/browser_latest.png` alongside SQLite DBs, logs, secrets, and `browser_profile/`.
- **Cross-Platform 7-Engine Auto-Discovery + OpenCode & Claude Code (`I-55`)**:
  - Added native **`opencode`** (`opencode run --format json` + `parse_opencode_line`) and **`claude`** (`claude -p --output-format stream-json` + `parse_claude_line`) adapters.
  - All 7 engines (`antigravity`, `codex`, `codex_go`, `dsh`, `opencode`, `claude`, `zcode`) and Chrome/Edge/Chromium support 4-tier discovery: `KAIRODEN_BIN_*` env var → UI `engine_paths` override → `PATH` → OS default install paths.
- **Cross-Platform Runtime & Launch Scripts (`I-56`)**:
  - Cross-platform single-instance locking (`CreateMutexW` + `msvcrt` on Windows, `fcntl.flock` on macOS/Linux), cross-platform browser discovery, and terminal handoff.
  - Included `start.bat` / `stop.bat` / `start.sh` / `update.bat` / `update.sh`.
- **Zero-Server GitHub Update Checker (`I-57`)**:
  - Pure stdlib GitHub Releases/Tags checker (`updater.py`) with safe `git pull --ff-only` upgrades and dirty working-tree protection.
- **Pre-1.0 Release Engineering (`I-58`)**:
  - MIT `LICENSE`, `CONTRIBUTING.md`, bilingual docs (`README.md` / `README.en.md` / `CHANGELOG.en.md` / `RELEASE_NOTES.md`), and GitHub Actions CI + bilingual Release workflow (`windows-latest` & `ubuntu-latest`).

---

## Earlier Internal History Summary (`v0.1.0.0 → v0.8.0.0`, not published as separate tags)

Full Chinese engineering details and issue IDs (`75` tracked items: `73` resolved, `2` external-environment checks) are documented in [CHANGELOG.md](CHANGELOG.md).

| Version | Date | Milestone Summary |
| :--- | :--- | :--- |
| `v0.8.0.0` | 2027-01-01 | Embedded **Kairoden Steward** with dual-mode API/DSH routing, platform-owned 3-tier memory, rolling compression, and before/after approval cards |
| `v0.7.0.0` | 2026-12-31 | 17-item real-world QA sweep: structured review hard gates, 6-channel back-to-back blind review wall, artifact fingerprint drift detection, delivery cards |
| `v0.6.1.0` | 2026-12-30 | Seamless group switching, 3-track critical Playbook with version archival, DSH native streaming integration |
| `v0.6.0.0` | 2026-12-28 | Persistent goal protection, multi-round independent review groups, exact skip semantics, anti-collision wake routing |
| `v0.5.0.x` | 2026-12-26 | Human-readable Member Workbench, default mid-run interjection, `120s/480s` stall watchdog, CDP Shadow DOM/iframe upgrade, ZCode session reset recovery |
| `v0.4.0.0` | 2026-12-24 | Shared Chrome CDP browser bridge, `ask_pi` interactive cards, draggable workspace splitters |
| `v0.3.0.0` | 2026-12-23 | Markdown & file-path rendering, CLI log rotation, persona presets & memory framing |
| `v0.2.0.0` | 2026-12-22 | Unified platform layout, dynamic multi-member personas decoupled from engines, precise multi-`@` routing, full-access presets |
| `v0.1.0.0` | 2026-12-20 | Initial MVP multi-agent group chat workbench |
