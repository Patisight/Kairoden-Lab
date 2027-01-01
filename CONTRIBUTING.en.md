# Contributing to Kairoden Lab

[简体中文](CONTRIBUTING.md) | **English**

Contributions of bug fixes, new local CLI agent adapters, optional plugins, and documentation improvements are welcome!

## Design Principles

1. **Zero third-party runtime dependencies**: The backend uses Python `3.11+` stdlib + SQLite WAL, and the frontend uses vanilla HTML/CSS/JS (no `node_modules` or Electron wrapper).
2. **Incremental, backward-compatible database migrations**: Any schema change inside `core.init_db()` must use `CREATE TABLE IF NOT EXISTS` or idempotent `_add_col(...)`, never breaking existing `kairoden.db` / `starheaven.db` files.
3. **Zero credential leakage**: Never log, return, or commit API keys, secret stores, or browser cookies.
4. **Keep bilingual docs and UI in sync**: When updating user-facing documentation or UI strings, update both Chinese and English versions (`README*.md`, `CHANGELOG*.md`, `CONTRIBUTING*.md`, `RELEASE_NOTES.md`, `web/i18n.js`).

## Pre-1.0 Four-Part Semantic Versioning

Before reaching broad 1.0 stability, releases use `v0.<milestone>.<feature>.<patch>` (pre-releases append `-beta.N` / `-rc.N`):
- **1st digit (`0` → `1`)**: Reserved for a major generational architecture milestone.
- **2nd digit**: Major capability milestones (e.g. `0.6` independent review, `0.7` blind review & delivery gates, `0.8` embedded Steward).
- **3rd digit**: Feature iterations (e.g. `0.8.1.0` cross-platform discovery & zero-server updates, `0.8.2.0` bilingual UI, data separation & optional plugin host).
- **4th digit**: Patch/hotfix releases (e.g. `0.8.1.1`).

## Adding a Local CLI Agent Engine

1. Register the engine ID in `VALID_ENGINES`, `ENGINE_DEFAULT_COLORS`, and `ENGINE_DEFAULT_MODE` in `core.py`.
2. Add cross-platform `discover_<engine>()` in `dispatcher.py` (`KAIRODEN_BIN_<ENGINE>` → `engine_paths` → `shutil.which` → OS default directories) and wire it into `refresh_probe()`, `_invoke_cli()`, and `open_member_terminal()`.
3. Add a streaming parser `parse_<engine>_line()` in `stream_parser.py`.
4. Register labels, permission presets, and probe cards in `web/index.html`, `web/app.js`, and `web/i18n.js`.
5. Add offline unit tests in `test_platform.py`.

## Local Verification

```bash
python -m unittest -v test_platform
node --check web/i18n.js web/app.js web/markdown.js
```

## Commit Style (Conventional Commits)

- `feat(plugins): add optional external plugin host`
- `fix(i18n): preserve shutdown button label on round-trip`
- `docs(readme): sync Chinese and English docs`
- `test(updater): cover prerelease ordering and git fallback`

## License

Contributions are distributed under **MIT + NO CLAUDE License (MITNC-1.0)** (`LicenseRef-MITNC-1.0`).
