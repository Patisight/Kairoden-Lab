# Kairoden Lab · Multi-Agent Research Collaboration Platform

[简体中文](README.md) | **English**

> **Current Version**: `v0.8.2.0-beta.3` (Early Access · Pre-1.0 · 2027-01-01)  
> **License**: [MIT + NO CLAUDE License (MITNC-1.0)](LICENSE) (`SPDX-License-Identifier: LicenseRef-MITNC-1.0`)  
> *Notice: Licensed under **MITNC-1.0** — grants MIT-style permissions to everyone except Excluded Parties (**Anthropic, PBC**, its Affiliates, crawlers, software tools, products, and services, including **Claude, Claude Code, and ClaudeBot**), with a mandatory flow-down clause and EU DSM Article 4(3) TDM opt-out. Note: Because it excludes a specific entity, MITNC-1.0 is classified as a source-available license rather than an OSI-approved open-source license.*
> **Stack**: Zero-dependency Python 3.11+ stdlib + SQLite WAL + Vanilla HTML/CSS/JS + Local Chrome/Edge CDP + MCP

A **zero-dependency, local-first multi-agent group chat, blind peer-review, methodology memory, and AI Steward workbench** for research teams and engineering workflows. Automatically discovers and orchestrates local CLI agents installed on your machine — **Antigravity, Codex, Codex · OpenCode Go, DeepSeek Harness, OpenCode, and ZCode** — inside isolated project workspaces.

> **Why is the entire codebase ~1 MB?**  
> Kairoden Lab intentionally uses **zero third-party runtime packages**, **no 200 MB Electron shell**, and **no `node_modules` bloat**. It directly reuses your existing Python, Chrome/Edge, and CLI agents. Everything stays auditable, fast to clone, instant to launch, and 100% local.

---

## Key Features (v0.8.1.1)

1. **Cross-Platform Auto-Discovery & Path Overrides (Windows / macOS / Linux)**:
   - Automatically detects installed **Antigravity, Codex, Codex · OpenCode Go, DeepSeek Harness, OpenCode, ZCode**, and Chrome/Edge/Chromium binaries;
   - Override custom binary paths in **Member Settings → Engine Discovery** or via environment variables (`KAIRODEN_BIN_*`, with legacy `STARHEAVEN_BIN_*` fallback), and create named team members in one click.
2. **Project Isolation & Seamless Group Switching**: Separate top-level projects with dedicated `research` channels and multi-round independent `review` groups — preserving per-group drafts with zero page reload.
3. **Precise Multi-`@` Routing & Default Mid-Run Interjection**: Address any `1–N` members explicitly, toggle Lead vs. parallel routing, mark messages as `fyi` to avoid accidental wake-ups, and steer active agents mid-run (`Interrupt` / `Inject` / `Queue`).
4. **Credible Independent Review & Back-to-Back Blind Wall**: Structured `submit_review_report` gatekeeping, automatic 6-channel isolation when `≥2` reviewers are assigned, mandatory rationale on relaxed overrides, and read-only archiving once returned.
5. **Cross-Project 3-Track Critical Playbook**: Curated `research` / `review` / `common` methodology rules with explicit "when to question" boundaries and versioned archival.
6. **Embedded Kairoden Steward**:
   - Dual-mode engine (DeepSeek / OpenAI-compatible API preferred, seamless fallback to a read-only local DeepSeek Harness sandbox);
   - Platform-owned, model-agnostic 3-tier memory (Tier 1 recent turns + Tier 2 rolling compression + Tier 3 curated long-term memory) so switching models never wipes memory;
   - Private `Ask Steward` (`Alt+G`) helper to compare playbook rules, explain review findings, and draft before/after approval cards for any state change.
7. **Zero-Server GitHub Update Checker**: Check GitHub Releases directly from the top-left version modal and upgrade safely with `git pull --ff-only` (`.gitignore` protects `data/` and `browser_profile/`).

---

## Quick Start (30 Seconds)

### Requirements
- Python `3.11+` (`3.13` recommended; no `pip install` required)
- At least one supported local CLI agent (Codex / Antigravity / OpenCode / DeepSeek Harness / ZCode)
- Optional: Chrome / Edge / Chromium for the shared research browser & authenticated paper access

### Launch

```powershell
# Windows (or double-click start.bat)
python -u server.py --port 8787 --open
```

```bash
# macOS / Linux (or run ./start.sh)
python3 -u server.py --port 8787 --open
```

Open `http://127.0.0.1:8787/`, visit **Member Settings → Local Engine Discovery**, and click `+ New Member` for any detected agent.

### Updating & User-Data Isolation (Zero-Server)

- **Program vs. User-Data Separation (`KAIRODEN_HOME`)**:
  - Set `KAIRODEN_HOME` to store your SQLite DB, API secrets, dispatch logs, and shared browser profile in any dedicated directory;
  - Existing portable installs with local `data/kairoden.db`, `data/starheaven.db`, or `browser_profile/` continue running in place (**Portable Mode**) with zero migration risk;
  - Fresh installs default to your OS user-data directory (Windows: `%LOCALAPPDATA%\KairodenLab\`, macOS: `~/Library/Application Support/KairodenLab/`, Linux: `$XDG_DATA_HOME/kairoden-lab/` or `~/.local/share/kairoden-lab/`), so replacing or re-cloning the code folder **never touches your data**.
  - Open the top-left version modal to inspect the active Program Dir, User Data Dir, and storage mode.
- **In-app**: Click the version badge → choose **Stable** or **Early Access (Beta)** → **Check Updates** → **Git Update**;
- **CLI**: Run `update.bat` (Windows) or `./update.sh` (macOS / Linux).

---

## Repository Layout

| Path | Responsibility |
|---|---|
| `server.py` | Local HTTP workbench (`127.0.0.1` only, cross-platform single-instance lock, API & static routes) |
| `core.py` | SQLite WAL data layer (projects, members, chat, gates, blind walls, playbook, Steward 3-tier memory) |
| `dispatcher.py` | Cross-platform 6-engine discovery & CLI scheduler, stall watchdog, mid-run interjection |
| `steward.py` | Embedded Kairoden Steward (dual-mode LLM, 3-tier memory, rolling compression, approval cards) |
| `updater.py` | Zero-server GitHub Releases checker & safe `git pull --ff-only` updater |
| `mcp_server.py` | Zero-dependency stdio MCP tool server for CLI agents |
| `browser_bridge.py` | Cross-platform Chrome/Edge CDP bridge & authenticated cookie-backed PDF download |
| `local_engines.py` | Redacted local config discovery for DSH and Codex OpenCode Go |
| `stream_parser.py` | Streaming JSONL/NDJSON parsers (Codex / AGY / DSH / OpenCode / ZCode) |
| `web/` | Vanilla HTML / CSS / JS frontend with custom Markdown & file-path renderer |
| `test_platform.py` | Offline regression unit test suite |
| `CHANGELOG.md` & `CHANGELOG.en.md` | Bilingual release & issue history (`ISSUES_AND_VERSIONS.json` machine-readable ledger) |

---

## Local Tests & Security Notes

```powershell
python -m unittest -v test_platform
node --check web/app.js
node --check web/markdown.js
```

[.gitignore](.gitignore) strictly excludes `data/steward_secret.json`, `data/kairoden.db*`, `data/starheaven.db*`, `data/*.png`, `data/dispatch_logs/`, and `browser_profile/` (including browser cookies). Run `git status --ignored` before pushing changes. See [CONTRIBUTING.md](CONTRIBUTING.md) for guidelines and Pre-1.0 versioning rules.
