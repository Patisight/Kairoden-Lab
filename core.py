#!/usr/bin/env python3
"""
core.py — Unified SQLite data layer for Kairoden Lab Multi-Agent Platform.

Key capabilities:
- Multi-project workspace isolation (each project has its own chat, tasks, decisions,
  locks, Lead/mission, and shared Markdown mirror in <project_root>/team_hub/).
- Dynamic custom team members (multiple named members can share the same engine
  e.g. antigravity-helium & antigravity-neon, with independent models, permissions,
  personas, and CLI sessions while sharing 100% of project memory & group chat).
- True multi-recipient @mention routing + reply-to message threading + ask_pi cards.
- Full-access / Turbo permission defaults matching native client capabilities.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

PLATFORM_DIR = Path(__file__).resolve().parent
INSTITUTE_ROOT = PLATFORM_DIR.parent


def resolve_home_dir(platform_dir: Path | None = None) -> tuple[Path, str]:
    """Resolve user data root (`data/`, `browser_profile/`, secrets) decoupled from program code.

    Priority:
      1. Explicit `KAIRODEN_HOME` (or legacy `STARHEAVEN_HOME`) environment variable -> ("env").
      2. Portable / existing local data inside `platform_dir` (`data/starheaven.db`, `data/kairoden.db`,
         or `browser_profile/`) -> ("portable"), guaranteeing zero migration risk for existing installs.
      3. OS standard user data directory -> ("os-default"), keeping fresh git/ZIP upgrades completely safe.
    """
    pdir = (platform_dir or PLATFORM_DIR).resolve()
    env_home = (os.getenv("KAIRODEN_HOME") or os.getenv("STARHEAVEN_HOME") or "").strip()
    if env_home:
        return Path(env_home).expanduser().resolve(), "env"
    if (
        (pdir / "data" / "starheaven.db").exists()
        or (pdir / "data" / "kairoden.db").exists()
        or (pdir / "browser_profile").exists()
    ):
        return pdir, "portable"
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        return (base / "KairodenLab").resolve(), "os-default"
    if sys.platform == "darwin":
        return (Path.home() / "Library" / "Application Support" / "KairodenLab").resolve(), "os-default"
    xdg = (os.environ.get("XDG_DATA_HOME") or "").strip()
    base = Path(xdg).expanduser() if xdg else (Path.home() / ".local" / "share")
    return (base / "kairoden-lab").resolve(), "os-default"


HOME_DIR, HOME_SOURCE = resolve_home_dir(PLATFORM_DIR)
DATA_DIR = HOME_DIR / "data"
LEGACY_DB_PATH = DATA_DIR / "starheaven.db"
DB_PATH = LEGACY_DB_PATH if LEGACY_DB_PATH.exists() else (DATA_DIR / "kairoden.db")
LOG_DIR = DATA_DIR / "dispatch_logs"
BROWSER_PROFILE_DIR = HOME_DIR / "browser_profile"


def get_storage_info() -> dict[str, str]:
    """Return resolved program and user-data directory paths for transparency in UI & logs."""
    return {
        "mode": HOME_SOURCE,
        "platform_dir": str(PLATFORM_DIR),
        "home_dir": str(HOME_DIR),
        "data_dir": str(DATA_DIR),
        "db_path": str(DB_PATH),
        "browser_profile_dir": str(BROWSER_PROFILE_DIR),
    }

TZ_LOCAL = timezone(timedelta(hours=8))

VALID_ENGINES = ("antigravity", "codex", "zcode", "codex_go", "dsh", "opencode")
VALID_STATUSES = ("backlog", "todo", "in_progress", "review", "blocked", "done")
VALID_PRIORITIES = ("P0", "P1", "P2", "P3")
VALID_MSG_TYPES = ("note", "task", "handoff", "review", "decision", "question")

DEFAULT_PROJECT_ROOT = Path(os.getenv("KAIRODEN_DEFAULT_PROJECT_ROOT") or os.getenv("STARHEAVEN_DEFAULT_PROJECT_ROOT") or (INSTITUTE_ROOT / "workspace"))
DEFAULT_PROJECT_ID = "default-workspace"
EMC_DEFAULT_ROOT = DEFAULT_PROJECT_ROOT  # backwards-compatible alias
EMC_PROJECT_ID = DEFAULT_PROJECT_ID  # backwards-compatible alias

PERSONA_PRESETS: dict[str, dict[str, str]] = {
    "natural": {
        "name": "自然同事（推荐·说人话）",
        "prompt": (
            "像熟悉业务的靠谱同事一样跟 PI 交流：先给结论，用短句大白话，尽量不超过 6–8 条要点；"
            "不要满屏堆任务号、哈希、JSON 或合规八股，详细证据写进项目文件并只附简洁路径。"
        ),
    },
    "research": {
        "name": "严谨科研审校",
        "prompt": (
            "严谨区分证据层级（解析 / 矩量法 / 全波 / 实测），给出出处、页码或图表位置与不确定项；"
            "同时保持排版清爽易读，给 PI 的群聊汇报先写人话结论。"
        ),
    },
    "engineer": {
        "name": "简洁工程执行",
        "prompt": (
            "像资深工程师一样干脆汇报：做了什么、改了哪些文件、跑了什么验证与结果、还有什么风险或阻塞。"
        ),
    },
    "custom": {
        "name": "自定义角色提示词",
        "prompt": "",
    },
}

DEFAULT_PLATFORM_CONFIG: dict[str, Any] = {
    "auto_enabled": True,
    "reset_sessions_on_new_mission": True,
    "prefer_lead_on_multi": True,
    "browser_port": 9222,
    "context_warn_tokens": 2000000,
    "max_hops": 10,
    "max_jobs_per_round": 24,
    "default_timeout_sec": 600,
    "stall_warn_sec": 120,
    "stall_timeout_sec": 480,
    "max_log_files": 30,
    "max_log_total_mb": 20,
    "max_single_log_kb": 1500,
    "active_project_id": DEFAULT_PROJECT_ID,
    "last_seen_msg_id": 0,
    # v0.8.1.0 Open-source universal engine path overrides & zero-server GitHub remote updater
    "engine_paths": {},
    "update_repo": "",
    "update_channel": "stable",  # stable | beta (early access / prerelease)
    # v0.8.0 Embedded AI Steward (non-secret settings; API key lives separately in steward_secret.json)
    "steward_enabled": True,
    "steward_mode": "auto",  # auto | api | dsh
    "steward_api_base": "https://api.deepseek.com/v1",
    "steward_api_model": "deepseek-chat",
    "steward_dsh_model": "",
    "steward_compact_threshold": 14,
    "steward_keep_recent": 6,
    "steward_quiet_audit": True,
}

ENGINE_DEFAULT_COLORS = {
    "codex_go": "#0369a1", "dsh": "#4354ca",
    "antigravity": "#8b5cf6",
    "codex": "#10a37f",
    "zcode": "#f59e0b",
    "opencode": "#06b6d4",
}

ENGINE_DEFAULT_MODE = {
    "codex_go": "danger-full-access", "dsh": "danger-full-access",
    "antigravity": "auto",
    "codex": "danger-full-access",
    "zcode": "yolo",
    "opencode": "auto",
}

SPECIAL_SENDERS = {"user", "system"}


def now_dt() -> datetime:
    return datetime.now(TZ_LOCAL)


def now_iso() -> str:
    return now_dt().strftime("%Y-%m-%d %H:%M:%S")


def slugify_id(raw: str, fallback: str = "item") -> str:
    s = re.sub(r"[^a-zA-Z0-9_-]+", "-", (raw or "").strip().lower()).strip("-_")
    return s[:36] or f"{fallback}-{int(time.time()) % 10000}"


def norm_rel_path(rel_path: str) -> tuple[str, str]:
    raw = (rel_path or "").strip().replace("\\", "/")
    if not raw:
        raise ValueError("路径不能为空")
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        raise ValueError("请使用相对项目根目录的路径")
    parts: list[str] = []
    for part in raw.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            raise ValueError("路径不允许包含 '..' 越界访问")
        parts.append(part)
    if not parts:
        raise ValueError("不能锁定项目根目录本身")
    display = "/".join(parts)
    return display, display.casefold()


def _md_cell(text: Any) -> str:
    return str(text if text is not None else "").replace("\r\n", "\n").replace("\r", "\n").replace("|", "\\|").replace("\n", "<br>").strip()


def atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = content.encode("utf-8")
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp", delete=False) as f:
            tmp_path = Path(f.name)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        last_err: Exception | None = None
        for attempt in range(8):
            try:
                os.replace(str(tmp_path), str(path))
                return
            except PermissionError as exc:
                last_err = exc
                time.sleep(0.05 * (attempt + 1))
        if last_err:
            raise last_err
    finally:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def get_conn() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=15.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=15000;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def init_db() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    conn = get_conn()
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS platform_config (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                root_path TEXT NOT NULL,
                current_lead TEXT NOT NULL DEFAULT '',
                current_mission TEXT NOT NULL DEFAULT '',
                current_round_id TEXT NOT NULL DEFAULT 'R0',
                readonly_paths TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS members (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                engine TEXT NOT NULL,
                role_tag TEXT NOT NULL DEFAULT '',
                avatar_text TEXT NOT NULL DEFAULT '',
                avatar_color TEXT NOT NULL DEFAULT '#3b82f6',
                model TEXT NOT NULL DEFAULT '',
                effort TEXT NOT NULL DEFAULT '',
                provider TEXT NOT NULL DEFAULT '',
                mode TEXT NOT NULL DEFAULT '',
                skip_permissions INTEGER NOT NULL DEFAULT 1,
                timeout_sec INTEGER NOT NULL DEFAULT 0,
                fresh_session INTEGER NOT NULL DEFAULT 0,
                persona_preset TEXT NOT NULL DEFAULT 'natural',
                persona_custom TEXT NOT NULL DEFAULT '',
                enabled INTEGER NOT NULL DEFAULT 1,
                sort_order INTEGER NOT NULL DEFAULT 100,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS tasks (
                project_id TEXT NOT NULL,
                id TEXT NOT NULL,
                title TEXT NOT NULL,
                owner TEXT NOT NULL,
                status TEXT NOT NULL,
                priority TEXT NOT NULL DEFAULT 'P1',
                description TEXT NOT NULL DEFAULT '',
                scope_paths TEXT NOT NULL DEFAULT '',
                acceptance TEXT NOT NULL DEFAULT '',
                artifacts TEXT NOT NULL DEFAULT '',
                summary TEXT NOT NULL DEFAULT '',
                updated_by TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (project_id, id)
            );

            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id TEXT NOT NULL,
                sender TEXT NOT NULL,
                recipient TEXT NOT NULL,
                recipients_json TEXT NOT NULL DEFAULT '[]',
                reply_to_id INTEGER,
                subject TEXT NOT NULL,
                body TEXT NOT NULL,
                task_id TEXT NOT NULL DEFAULT '',
                message_type TEXT NOT NULL DEFAULT 'note',
                options_json TEXT NOT NULL DEFAULT '[]',
                q_resolved INTEGER NOT NULL DEFAULT 0,
                q_resolved_reply TEXT NOT NULL DEFAULT '',
                q_resolved_at TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS message_reads (
                message_id INTEGER NOT NULL,
                member_id TEXT NOT NULL,
                read_at TEXT NOT NULL,
                PRIMARY KEY (message_id, member_id),
                FOREIGN KEY (message_id) REFERENCES messages(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS locks (
                project_id TEXT NOT NULL,
                lock_key TEXT NOT NULL,
                rel_path TEXT NOT NULL,
                member_id TEXT NOT NULL,
                reason TEXT NOT NULL DEFAULT '',
                acquired_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                PRIMARY KEY (project_id, lock_key)
            );

            CREATE TABLE IF NOT EXISTS decisions (
                project_id TEXT NOT NULL,
                id TEXT NOT NULL,
                title TEXT NOT NULL,
                decision TEXT NOT NULL,
                rationale TEXT NOT NULL DEFAULT '',
                author TEXT NOT NULL,
                related_files TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                PRIMARY KEY (project_id, id)
            );

            CREATE TABLE IF NOT EXISTS member_sessions (
                project_id TEXT NOT NULL,
                member_id TEXT NOT NULL,
                session_id TEXT NOT NULL,
                round_id TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL,
                PRIMARY KEY (project_id, member_id)
            );

            CREATE TABLE IF NOT EXISTS dispatch_jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id TEXT NOT NULL,
                member_id TEXT NOT NULL,
                engine TEXT NOT NULL DEFAULT '',
                role TEXT NOT NULL DEFAULT 'mention',
                trigger_msg_id INTEGER NOT NULL DEFAULT 0,
                task_id TEXT NOT NULL DEFAULT '',
                round_id TEXT NOT NULL DEFAULT '',
                hop_depth INTEGER NOT NULL DEFAULT 0,
                prompt TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'queued',
                session_id TEXT NOT NULL DEFAULT '',
                exit_code INTEGER,
                output_preview TEXT NOT NULL DEFAULT '',
                error_text TEXT NOT NULL DEFAULT '',
                log_path TEXT NOT NULL DEFAULT '',
                usage_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                started_at TEXT NOT NULL DEFAULT '',
                finished_at TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS dispatch_suppressed (
                message_id INTEGER PRIMARY KEY,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS browser_downloads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id TEXT NOT NULL,
                source_url TEXT NOT NULL DEFAULT '',
                filename TEXT NOT NULL,
                rel_path TEXT NOT NULL,
                sha256 TEXT NOT NULL DEFAULT '',
                size_bytes INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS worklog (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id TEXT NOT NULL,
                member_id TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT '',
                task_id TEXT NOT NULL DEFAULT '',
                summary TEXT NOT NULL,
                artifacts TEXT NOT NULL DEFAULT '',
                verified_facts TEXT NOT NULL DEFAULT '',
                next_step TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS member_browser_tabs (
                member_id TEXT PRIMARY KEY,
                tab_id TEXT NOT NULL,
                url TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS mid_run_deliveries (
                job_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                delivered_at TEXT NOT NULL,
                PRIMARY KEY (job_id, message_id)
            );
            """
        )
        # Safe additive schema upgrades for existing DBs
        def _add_col(table: str, col: str, ddl: str) -> None:
            cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
            if col not in cols:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")

        _add_col("messages", "q_kind", "TEXT NOT NULL DEFAULT 'question'")
        _add_col("messages", "q_url", "TEXT NOT NULL DEFAULT ''")
        _add_col("messages", "force_parallel", "INTEGER NOT NULL DEFAULT 0")
        _add_col("members", "health_state", "TEXT NOT NULL DEFAULT 'ok'")
        _add_col("members", "health_note", "TEXT NOT NULL DEFAULT ''")
        _add_col("members", "consecutive_failures", "INTEGER NOT NULL DEFAULT 0")
        _add_col("members", "role_duty", "TEXT NOT NULL DEFAULT ''")
        _add_col("projects", "last_session_summary", "TEXT NOT NULL DEFAULT ''")
        _add_col("dispatch_jobs", "last_activity_at", "TEXT NOT NULL DEFAULT ''")
        _add_col("dispatch_jobs", "current_activity", "TEXT NOT NULL DEFAULT ''")

        conn.execute("BEGIN IMMEDIATE")
        for col in ("parent_id", "source_task", "verdict", "anchor_goal"):
            _add_col("projects", col, "TEXT NOT NULL DEFAULT ''")
        _add_col("messages", "inject_targets", "TEXT NOT NULL DEFAULT '[]'")
        _add_col("members", "room", "TEXT NOT NULL DEFAULT 'research'")
        conn.execute("""CREATE TABLE IF NOT EXISTS handoffs (
            project_id TEXT, member_id TEXT, round_id TEXT, summary TEXT,
            PRIMARY KEY(project_id,member_id))""")
        conn.execute("""CREATE TABLE IF NOT EXISTS project_history (
            id INTEGER PRIMARY KEY, project_id TEXT, kind TEXT, detail TEXT, created_at TEXT)""")
        # v6.1: 3-Layer Critical Methodology Memory (shared compact playbook + versioned archive)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS playbook_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                track TEXT NOT NULL DEFAULT 'common',
                title TEXT NOT NULL,
                rule TEXT NOT NULL,
                when_to_question TEXT NOT NULL DEFAULT '',
                tags TEXT NOT NULL DEFAULT '',
                source_project TEXT NOT NULL DEFAULT '',
                source_ref TEXT NOT NULL DEFAULT '',
                evidence_count INTEGER NOT NULL DEFAULT 1,
                version INTEGER NOT NULL DEFAULT 1,
                status TEXT NOT NULL DEFAULT 'pending',
                created_by TEXT NOT NULL DEFAULT 'user',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS playbook_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                item_id INTEGER NOT NULL,
                version INTEGER NOT NULL,
                snapshot_json TEXT NOT NULL,
                reason TEXT NOT NULL DEFAULT '',
                changed_by TEXT NOT NULL DEFAULT 'user',
                created_at TEXT NOT NULL
            )
        """)
        # v7.0: Formal review submissions, verdict audit chain, blind parallel isolation,
        # deliverable gates, restart recovery manifest, and browser handoff verification.
        for col, ddl in (
            ("review_mode", "TEXT NOT NULL DEFAULT ''"),
            ("blind_revealed", "INTEGER NOT NULL DEFAULT 0"),
            ("frozen_files_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("review_round_label", "TEXT NOT NULL DEFAULT ''"),
            ("review_reviewers_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("parent_anchor_snapshot", "TEXT NOT NULL DEFAULT ''"),
            ("version_label", "TEXT NOT NULL DEFAULT ''"),
        ):
            _add_col("projects", col, ddl)
        for col, ddl in (
            ("deliverable_stage", "TEXT NOT NULL DEFAULT 'draft'"),
            ("verifier", "TEXT NOT NULL DEFAULT ''"),
            ("required_checks_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("artifact_fingerprints_json", "TEXT NOT NULL DEFAULT '{}'"),
            ("archived", "INTEGER NOT NULL DEFAULT 0"),
            ("version_tag", "TEXT NOT NULL DEFAULT ''"),
        ):
            _add_col("tasks", col, ddl)
        _add_col("messages", "intent", "TEXT NOT NULL DEFAULT 'action'")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS review_submissions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                review_project_id TEXT NOT NULL,
                reviewer_id TEXT NOT NULL,
                message_id INTEGER NOT NULL DEFAULT 0,
                target_label TEXT NOT NULL DEFAULT '',
                target_files_json TEXT NOT NULL DEFAULT '[]',
                verdict TEXT NOT NULL,
                methods_used TEXT NOT NULL DEFAULT '',
                checked_scope TEXT NOT NULL DEFAULT '',
                sample_ratio TEXT NOT NULL DEFAULT '',
                evidence_locations TEXT NOT NULL DEFAULT '',
                unchecked_items TEXT NOT NULL DEFAULT '',
                depth_tags_json TEXT NOT NULL DEFAULT '[]',
                body TEXT NOT NULL,
                published_at TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS review_verdict_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                review_project_id TEXT NOT NULL,
                action TEXT NOT NULL,
                verdict TEXT NOT NULL,
                prev_verdict TEXT NOT NULL DEFAULT '',
                submission_ids_json TEXT NOT NULL DEFAULT '[]',
                reason TEXT NOT NULL DEFAULT '',
                actor TEXT NOT NULL DEFAULT 'user',
                created_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS recovery_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id TEXT NOT NULL,
                job_id INTEGER NOT NULL,
                member_id TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'mention',
                task_id TEXT NOT NULL DEFAULT '',
                trigger_msg_id INTEGER NOT NULL DEFAULT 0,
                prev_status TEXT NOT NULL DEFAULT '',
                last_activity TEXT NOT NULL DEFAULT '',
                produced_files_json TEXT NOT NULL DEFAULT '[]',
                already_delivered INTEGER NOT NULL DEFAULT 0,
                prompt TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                resolved_at TEXT NOT NULL DEFAULT ''
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS handoff_verifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id TEXT NOT NULL,
                question_msg_id INTEGER NOT NULL DEFAULT 0,
                member_id TEXT NOT NULL DEFAULT '',
                task_id TEXT NOT NULL DEFAULT '',
                target_url TEXT NOT NULL DEFAULT '',
                tab_id TEXT NOT NULL DEFAULT '',
                state TEXT NOT NULL DEFAULT 'waiting_human',
                downloaded_file TEXT NOT NULL DEFAULT '',
                sha256 TEXT NOT NULL DEFAULT '',
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        # v8.0: Model-agnostic 3-tier Steward memory (working turns, rolling compactions,
        # curated long-term memory) + graded-approval action proposals.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS steward_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id TEXT NOT NULL DEFAULT '',
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                context_kind TEXT NOT NULL DEFAULT '',
                context_ref TEXT NOT NULL DEFAULT '',
                engine_used TEXT NOT NULL DEFAULT '',
                compacted_into_id INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_steward_msg_proj ON steward_messages(project_id, compacted_into_id, id)")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS steward_compactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id TEXT NOT NULL DEFAULT '',
                from_msg_id INTEGER NOT NULL,
                to_msg_id INTEGER NOT NULL,
                msg_count INTEGER NOT NULL DEFAULT 0,
                summary TEXT NOT NULL,
                key_facts_json TEXT NOT NULL DEFAULT '[]',
                engine_used TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS steward_memories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                scope TEXT NOT NULL DEFAULT 'global',
                project_id TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL DEFAULT 'pi_pref',
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                boundary TEXT NOT NULL DEFAULT '',
                source_ref TEXT NOT NULL DEFAULT '',
                confidence REAL NOT NULL DEFAULT 0.85,
                version INTEGER NOT NULL DEFAULT 1,
                use_count INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS steward_proposals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id TEXT NOT NULL DEFAULT '',
                message_id INTEGER NOT NULL DEFAULT 0,
                action_type TEXT NOT NULL,
                title TEXT NOT NULL,
                reason TEXT NOT NULL DEFAULT '',
                before_preview TEXT NOT NULL DEFAULT '',
                after_preview TEXT NOT NULL DEFAULT '',
                payload_json TEXT NOT NULL DEFAULT '{}',
                risk_level TEXT NOT NULL DEFAULT 'low',
                status TEXT NOT NULL DEFAULT 'pending',
                result_note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                resolved_at TEXT NOT NULL DEFAULT ''
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS dismissed_alerts (
                project_id TEXT NOT NULL,
                message_id INTEGER NOT NULL,
                reason TEXT NOT NULL DEFAULT '',
                dismissed_by TEXT NOT NULL DEFAULT 'user',
                created_at TEXT NOT NULL,
                PRIMARY KEY (project_id, message_id)
            )
        """)
        if not conn.execute("SELECT 1 FROM platform_config WHERE key='playbook_seeded_v61'").fetchone():
            _seed_default_playbook(conn)
            conn.execute("INSERT INTO platform_config VALUES ('playbook_seeded_v61','true')")
        if not conn.execute("SELECT 1 FROM platform_config WHERE key='rooms_v6'").fetchone():
            conn.execute("UPDATE members SET room='review' WHERE name IN ('审稿员','审核检查员','独立审稿员')")
            conn.execute("DELETE FROM member_sessions WHERE member_id IN (SELECT id FROM members WHERE room='review')")
            conn.execute("UPDATE projects SET anchor_goal=current_mission WHERE anchor_goal=''")
            conn.execute("INSERT INTO platform_config VALUES ('rooms_v6','true')")
        conn.execute("""INSERT INTO project_history(project_id,kind,detail,created_at)
            SELECT id,'初始长期目标',anchor_goal,? FROM projects p WHERE anchor_goal<>'' AND parent_id=''
            AND NOT EXISTS (SELECT 1 FROM project_history h WHERE h.project_id=p.id
            AND h.kind IN ('初始长期目标','长期目标'))""",(now_iso(),))
        for k, v in DEFAULT_PLATFORM_CONFIG.items():
            conn.execute(
                "INSERT OR IGNORE INTO platform_config (key, value) VALUES (?, ?)",
                (k, json.dumps(v, ensure_ascii=False)),
            )
        # Seed a clean generic default workspace ONLY when DB is brand new (existing DBs stay untouched!)
        if conn.execute("SELECT COUNT(*) AS c FROM projects").fetchone()["c"] == 0:
            ts = now_iso()
            DEFAULT_PROJECT_ROOT.mkdir(parents=True, exist_ok=True)
            conn.execute(
                """
                INSERT INTO projects (id, name, root_path, current_lead, current_mission, current_round_id, readonly_paths, created_at, updated_at)
                VALUES (?, ?, ?, '', '', 'R0', '', ?, ?)
                """,
                (
                    DEFAULT_PROJECT_ID,
                    "默认科研协作项目",
                    str(DEFAULT_PROJECT_ROOT),
                    ts,
                    ts,
                ),
            )
        if conn.execute("SELECT COUNT(*) AS c FROM members").fetchone()["c"] == 0:
            _seed_default_members(conn)
        if not conn.execute("SELECT 1 FROM platform_config WHERE key='adapters_v6'").fetchone():
            ts = now_iso()
            for i, (engine, label, duty) in enumerate([
                ("dsh", "DeepSeek Harness", "方法提炼、文献核查与可复现实验"),
                ("codex_go", "Codex Go", "仿真脚本、数据复核与论文构建"),
            ]):
                conn.execute("""INSERT OR IGNORE INTO members
                    (id,name,engine,role_tag,avatar_text,avatar_color,mode,fresh_session,enabled,sort_order,created_at,updated_at)
                    VALUES (?,?,?,?,?,?,?,1,0,?,?,?)""",
                    (engine,label,engine,duty,("DS","GO")[i],ENGINE_DEFAULT_COLORS[engine],ENGINE_DEFAULT_MODE[engine],60+i,ts,ts))
            if not conn.execute("SELECT 1 FROM members WHERE room='review'").fetchone():
                conn.execute("""INSERT OR IGNORE INTO members
                    (id,name,engine,role_tag,avatar_text,avatar_color,mode,room,sort_order,created_at,updated_at)
                    VALUES ('reviewer','独立审稿员','codex','独立审核','审','#7354a8','danger-full-access','review',70,?,?)""", (ts,ts))
            conn.execute("INSERT INTO platform_config VALUES ('adapters_v6','true')")
        conn.execute("COMMIT")
    finally:
        conn.close()


def _seed_default_members(conn: sqlite3.Connection) -> None:
    ts = now_iso()
    defaults = [
        (
            "antigravity", "Antigravity", "antigravity", "总控 / 查新 / 核查", "AG", "#8b5cf6",
            "gemini-helium-xhigh", "", "", "auto", 1, 0, 0, "natural", "", 1, 10, ts, ts,
        ),
        (
            "codex", "Codex", "codex", "理论 / 仿真 / 审校", "CX", "#10a37f",
            "gpt-6.3-astra", "high", "", "danger-full-access", 1, 0, 0, "natural", "", 1, 20, ts, ts,
        ),
        (
            "zcode", "ZCode", "zcode", "整理 / 执笔 / 表格", "ZC", "#f59e0b",
            "deepseek-v4.1-flash", "", "opencode-go-responses", "yolo", 1, 0, 0, "natural", "", 1, 30, ts, ts,
        ),
    ]
    conn.executemany(
        """
        INSERT INTO members (
            id, name, engine, role_tag, avatar_text, avatar_color,
            model, effort, provider, mode, skip_permissions, timeout_sec,
            fresh_session, persona_preset, persona_custom, enabled, sort_order,
            created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        defaults,
    )


# ---------------------------------------------------------------------------
# Platform Config
# ---------------------------------------------------------------------------

def get_platform_config() -> dict[str, Any]:
    conn = get_conn()
    try:
        rows = conn.execute("SELECT key, value FROM platform_config").fetchall()
    finally:
        conn.close()
    out = dict(DEFAULT_PLATFORM_CONFIG)
    for r in rows:
        try:
            out[r["key"]] = json.loads(r["value"])
        except Exception:
            out[r["key"]] = r["value"]
    return out


def set_platform_config(updates: dict[str, Any]) -> dict[str, Any]:
    allowed_bool = (
        "auto_enabled", "reset_sessions_on_new_mission", "prefer_lead_on_multi",
        "steward_enabled", "steward_quiet_audit",
    )
    allowed_int = (
        "max_hops", "max_jobs_per_round", "default_timeout_sec",
        "stall_warn_sec", "stall_timeout_sec",
        "max_log_files", "max_log_total_mb", "max_single_log_kb",
        "last_seen_msg_id", "browser_port", "context_warn_tokens",
        "steward_compact_threshold", "steward_keep_recent",
    )
    allowed_str = ("active_project_id", "steward_mode", "steward_api_base", "steward_api_model")
    allowed_opt_str = ("steward_dsh_model", "update_repo", "update_channel")
    allowed_dict = ("engine_paths",)
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        for k, v in updates.items():
            if k in allowed_bool:
                conn.execute("INSERT OR REPLACE INTO platform_config (key, value) VALUES (?, ?)", (k, json.dumps(bool(v))))
            elif k in allowed_int:
                iv = int(v)
                if k == "max_hops":
                    iv = max(1, min(iv, 30))
                elif k == "max_jobs_per_round":
                    iv = max(1, min(iv, 100))
                elif k == "default_timeout_sec":
                    iv = max(30, min(iv, 7200))
                elif k == "stall_warn_sec":
                    iv = max(30, min(iv, 1800))
                elif k == "stall_timeout_sec":
                    iv = max(90, min(iv, 3600))
                elif k == "max_log_files":
                    iv = max(5, min(iv, 200))
                elif k == "max_log_total_mb":
                    iv = max(2, min(iv, 500))
                elif k == "max_single_log_kb":
                    iv = max(256, min(iv, 10240))
                elif k == "steward_compact_threshold":
                    iv = max(6, min(iv, 40))
                elif k == "steward_keep_recent":
                    iv = max(3, min(iv, 16))
                conn.execute("INSERT OR REPLACE INTO platform_config (key, value) VALUES (?, ?)", (k, json.dumps(iv)))
            elif k in allowed_str and str(v).strip():
                conn.execute("INSERT OR REPLACE INTO platform_config (key, value) VALUES (?, ?)", (k, json.dumps(str(v).strip(), ensure_ascii=False)))
            elif k in allowed_opt_str:
                conn.execute("INSERT OR REPLACE INTO platform_config (key, value) VALUES (?, ?)", (k, json.dumps(str(v or "").strip(), ensure_ascii=False)))
            elif k in allowed_dict and isinstance(v, dict):
                clean_map = {str(ek).strip().lower(): str(ev or "").strip() for ek, ev in v.items() if str(ek).strip()}
                clean_map = {ek: ev for ek, ev in clean_map.items() if ev}
                conn.execute("INSERT OR REPLACE INTO platform_config (key, value) VALUES (?, ?)", (k, json.dumps(clean_map, ensure_ascii=False)))
        conn.execute("COMMIT")
    finally:
        conn.close()
    return get_platform_config()


# ---------------------------------------------------------------------------
# Projects
# ---------------------------------------------------------------------------

def list_projects() -> list[dict[str, Any]]:
    conn = get_conn()
    try:
        rows = conn.execute("SELECT * FROM projects ORDER BY created_at ASC").fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows]


def get_project(project_id: str = "") -> dict[str, Any]:
    pid = (project_id or "").strip() or str(get_platform_config().get("active_project_id") or EMC_PROJECT_ID)
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
        if not row and project_id:
            raise ValueError("项目或群组不存在")
        if not row:
            row = conn.execute("SELECT * FROM projects ORDER BY created_at ASC LIMIT 1").fetchone()
    finally:
        conn.close()
    if not row:
        raise ValueError("尚无任何项目，请先新建项目")
    return dict(row)


def create_project(name: str, root_path: str, project_id: str = "", readonly_paths: str = "") -> dict[str, Any]:
    nm = (name or "").strip()
    rp = (root_path or "").strip()
    if not nm or not rp:
        raise ValueError("项目名称与本地文件夹路径不能为空")
    p = Path(rp)
    if not p.exists():
        raise ValueError(f"文件夹不存在：{rp}")
    pid = slugify_id(project_id or nm, "proj")
    ts = now_iso()
    conn = get_conn()
    try:
        if conn.execute("SELECT 1 FROM projects WHERE id=?", (pid,)).fetchone():
            pid = f"{pid}-{int(time.time()) % 1000}"
        conn.execute(
            """
            INSERT INTO projects (id, name, root_path, current_lead, current_mission, current_round_id, readonly_paths, created_at, updated_at)
            VALUES (?, ?, ?, '', '', 'R0', ?, ?, ?)
            """,
            (pid, nm, str(p.resolve()), (readonly_paths or "").strip(), ts, ts),
        )
        # Seed a lightweight team_hub/README in new project if empty
        hub = p / "team_hub"
        hub.mkdir(parents=True, exist_ok=True)
        brief = hub / "01_PROJECT_BRIEF.md"
        if not brief.exists():
            atomic_write_text(
                brief,
                f"---\ntitle: {nm} 项目简报\nupdated: {ts[:10]}\n---\n\n# {nm}\n\n- **项目目录**：`{p.resolve()}`\n- **共享记忆**：所有成员共同读写本文件与决策日志。\n",
            )
    finally:
        conn.close()
    set_platform_config({"active_project_id": pid})
    sync_project_markdown(pid)
    return get_project(pid)


def edit_project_mission(project_id: str, mission: str, lead: str = "", anchor: str | None = None, version_label: str | None = None, bump_round: bool = False) -> dict[str, Any]:
    proj = get_project(project_id)
    goal = (mission or "").strip()
    if not goal:
        raise ValueError("总目标不能为空")
    new_lead = (lead or "").strip()
    if new_lead:
        require_room(proj, new_lead, active=True)
    if new_lead:
        m = get_member(new_lead)
        if not m:
            raise ValueError(f"未找到成员：{new_lead}")
    ts = now_iso()
    vlabel = (version_label if version_label is not None else proj.get("version_label") or "").strip()[:32]
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if anchor is not None:
            if not anchor.strip():
                raise ValueError("长期目标不能为空")
            if anchor.strip() != proj["anchor_goal"]:
                _anchor(conn, proj["id"], anchor.strip())
        old_mission = (proj.get("current_mission") or "").strip()
        old_lead = (proj.get("current_lead") or "").strip()
        old_vlabel = (proj.get("version_label") or "").strip()
        if old_mission and old_mission != goal:
            conn.execute(
                "INSERT INTO project_history(project_id,kind,detail,created_at) VALUES (?,?,?,?)",
                (proj["id"], "阶段变更", f"旧阶段（已被替代）：{old_mission}\n新阶段：{goal}", ts),
            )
        if new_lead and old_lead and new_lead != old_lead:
            conn.execute(
                "INSERT INTO project_history(project_id,kind,detail,created_at) VALUES (?,?,?,?)",
                (proj["id"], "主责交接", f"@{old_lead} → @{new_lead}", ts),
            )
        new_round = proj.get("current_round_id") or "R0"
        if bump_round or (vlabel and vlabel != old_vlabel):
            new_round = f"{vlabel or 'R'}-{int(time.time()) % 100000}"
        conn.execute(
            "UPDATE projects SET current_mission=?, current_lead=COALESCE(NULLIF(?, ''), current_lead), version_label=?, current_round_id=?, updated_at=? WHERE id=?",
            (goal, new_lead, vlabel, new_round, ts, proj["id"]),
        )
        conn.execute("COMMIT")
    finally:
        conn.close()
    sync_project_markdown(proj["id"])
    return get_project(proj["id"])


# ---------------------------------------------------------------------------
# Dynamic Custom Team Members
# ---------------------------------------------------------------------------

def list_members(include_disabled: bool = True, project_id: str = "") -> list[dict[str, Any]]:
    conn = get_conn()
    try:
        if include_disabled:
            rows = conn.execute("SELECT * FROM members ORDER BY sort_order ASC, created_at ASC").fetchall()
        else:
            rows = conn.execute("SELECT * FROM members WHERE enabled=1 ORDER BY sort_order ASC, created_at ASC").fetchall()
    finally:
        conn.close()
    room = room_of(get_project(project_id)) if project_id else ""
    out = []
    for r in rows:
        if room and r["room"] != room:
            continue
        d = dict(r)
        d["skip_permissions"] = bool(d["skip_permissions"])
        d["fresh_session"] = bool(d["fresh_session"])
        d["enabled"] = bool(d["enabled"])
        out.append(d)
    return out


def get_member(member_id: str) -> dict[str, Any] | None:
    mid = (member_id or "").strip()
    if not mid:
        return None
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM members WHERE id=?", (mid,)).fetchone()
        if not row:
            row = conn.execute("SELECT * FROM members WHERE lower(id)=lower(?) OR lower(name)=lower(?)", (mid, mid)).fetchone()
    finally:
        conn.close()
    if not row:
        return None
    d = dict(row)
    d["skip_permissions"] = bool(d["skip_permissions"])
    d["fresh_session"] = bool(d["fresh_session"])
    d["enabled"] = bool(d["enabled"])
    return d


def upsert_member(payload: dict[str, Any]) -> dict[str, Any]:
    name = str(payload.get("name") or "").strip()
    engine = str(payload.get("engine") or "").strip().lower()
    if engine not in VALID_ENGINES:
        raise ValueError(f"engine 必须是: {', '.join(VALID_ENGINES)}")
    if not name:
        raise ValueError("成员名称不能为空")

    raw_id = str(payload.get("id") or "").strip()
    is_new = bool(payload.get("is_new", False))
    mid = slugify_id(raw_id or name, engine)
    if mid in SPECIAL_SENDERS or mid == "all":
        raise ValueError(f"保留 ID 不能使用：{mid}")

    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute("SELECT * FROM members WHERE id=?", (mid,)).fetchone()
        if is_new and existing:
            mid = f"{mid}-{time.time_ns() % 100000000}"
            existing = None
        ts = now_iso()
        room = payload.get("room", existing["room"] if existing else "research")
        if conn.execute("SELECT 1 FROM members WHERE id<>? AND (lower(id)=lower(?) OR lower(name)=lower(?) OR lower(name)=lower(?))", (mid,name,name,mid)).fetchone():
            raise ValueError("成员名称或 ID 与其他角色重复，请换一个唯一名称")
        if room not in ("research", "review"):
            raise ValueError("成员群组无效")
        if existing and conn.execute("SELECT 1 FROM dispatch_jobs WHERE member_id=? AND status IN ('queued','running')", (mid,)).fetchone():
            raise ValueError("该成员仍有排队或运行任务，请先结束任务再修改角色")
        if existing and room != existing["room"] and conn.execute("SELECT 1 FROM projects WHERE current_lead=? AND verdict=''", (mid,)).fetchone():
            raise ValueError("请先交接本成员负责的项目，再切换群组")
        role_tag = str(payload.get("role_tag") if "role_tag" in payload else (existing["role_tag"] if existing else "")).strip()
        role_duty = str(payload.get("role_duty") if "role_duty" in payload else (existing["role_duty"] if existing else "")).strip()
        av_text = str(payload.get("avatar_text") if "avatar_text" in payload else (existing["avatar_text"] if existing else name[:2].upper())).strip()[:4] or name[:2].upper()
        av_color = str(payload.get("avatar_color") if "avatar_color" in payload else (existing["avatar_color"] if existing else ENGINE_DEFAULT_COLORS[engine])).strip() or ENGINE_DEFAULT_COLORS[engine]
        model = str(payload.get("model") if "model" in payload else (existing["model"] if existing else "")).strip()
        effort = str(payload.get("effort") if "effort" in payload else (existing["effort"] if existing else "")).strip()
        # Safety: clear effort if Antigravity model already encodes effort suffix
        if engine == "antigravity" and re.search(r"-(?:none|low|medium|high|xhigh|max)$", model, re.I):
            effort = ""
        provider = str(payload.get("provider") if "provider" in payload else (existing["provider"] if existing else "")).strip()
        mode = str(payload.get("mode") if "mode" in payload else (existing["mode"] if existing else ENGINE_DEFAULT_MODE[engine])).strip() or ENGINE_DEFAULT_MODE[engine]
        skip_perm = 1 if bool(payload.get("skip_permissions", bool(existing["skip_permissions"]) if existing else True)) else 0
        timeout_sec = max(0, min(int(payload.get("timeout_sec", existing["timeout_sec"] if existing else 0) or 0), 7200))
        fresh_sess = 1 if bool(payload.get("fresh_session", bool(existing["fresh_session"]) if existing else False)) else 0
        persona_preset = str(payload.get("persona_preset") if "persona_preset" in payload else (existing["persona_preset"] if existing else "natural")).strip() or "natural"
        if persona_preset not in PERSONA_PRESETS:
            persona_preset = "natural"
        persona_custom = str(payload.get("persona_custom") if "persona_custom" in payload else (existing["persona_custom"] if existing else "")).strip()
        enabled = 1 if bool(payload.get("enabled", bool(existing["enabled"]) if existing else True)) else 0
        sort_order = int(payload.get("sort_order", existing["sort_order"] if existing else 50) or 50)

        if engine in ("dsh","codex_go"):
            if mode not in ("danger-full-access","workspace-write","read-only"):
                raise ValueError("所选引擎不支持该权限模式")
            fresh_sess = 1
        if existing:
            conn.execute(
                """
                UPDATE members SET
                  name=?, engine=?, role_tag=?, role_duty=?, avatar_text=?, avatar_color=?,
                  model=?, effort=?, provider=?, mode=?, skip_permissions=?,
                  timeout_sec=?, fresh_session=?, persona_preset=?, persona_custom=?,
                  enabled=?, sort_order=?, updated_at=?
                WHERE id=?
                """,
                (name, engine, role_tag, role_duty, av_text, av_color, model, effort, provider, mode,
                 skip_perm, timeout_sec, fresh_sess, persona_preset, persona_custom, enabled, sort_order, ts, mid),
            )
            # Switching engine/provider (or ZCode model) invalidates persisted CLI session routing
            # (e.g. ZCode --resume pins the old providerId stored in its session DB!) and should clear stale auth_error.
            provider_changed = (
                existing["engine"] != engine
                or (existing["provider"] or "") != provider
                or any(existing[k] != v for k,v in {
                    "room":room, "model":model, "effort":effort, "mode":mode, "role_tag":role_tag,
                    "role_duty":role_duty, "persona_preset":persona_preset, "persona_custom":persona_custom,
                    "fresh_session":fresh_sess, "skip_permissions":skip_perm, "name":name,
                }.items())
            )
            if provider_changed:
                conn.execute("DELETE FROM handoffs WHERE member_id=?", (mid,))
                conn.execute("DELETE FROM member_browser_tabs WHERE member_id=? OR substr(member_id,-length(?)-2)='::'||?", (mid,mid,mid))
                conn.execute("DELETE FROM member_sessions WHERE member_id=?", (mid,))
                conn.execute(
                    "UPDATE members SET health_state='ok', health_note='', consecutive_failures=0, updated_at=? WHERE id=?",
                    (ts, mid),
                )
        else:
            conn.execute(
                """
                INSERT INTO members (
                    id, name, engine, role_tag, role_duty, avatar_text, avatar_color,
                    model, effort, provider, mode, skip_permissions, timeout_sec,
                    fresh_session, persona_preset, persona_custom, enabled, sort_order,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (mid, name, engine, role_tag, role_duty, av_text, av_color, model, effort, provider, mode,
                 skip_perm, timeout_sec, fresh_sess, persona_preset, persona_custom, enabled, sort_order, ts, ts),
            )
        conn.execute("UPDATE members SET room=? WHERE id=?", (room, mid))
        conn.execute("COMMIT")
    finally:
        conn.close()
    return get_member(mid)  # type: ignore[return-value]


def delete_member(member_id: str) -> dict[str, Any]:
    m = get_member(member_id)
    if not m:
        raise ValueError(f"未找到成员：{member_id}")
    conn = get_conn()
    try:
        if conn.execute("SELECT 1 FROM dispatch_jobs WHERE member_id=? AND status IN ('running','queued')", (m["id"],)).fetchone():
            raise ValueError("请先结束成员的任务")
        has_hist = (
            conn.execute("SELECT 1 FROM messages WHERE sender=? LIMIT 1", (m["id"],)).fetchone()
            or conn.execute("SELECT 1 FROM tasks WHERE owner=? LIMIT 1", (m["id"],)).fetchone()
        )
        if has_hist:
            conn.execute("UPDATE members SET enabled=0, updated_at=? WHERE id=?", (now_iso(), m["id"]))
            return {"ok": True, "action": "disabled", "id": m["id"], "detail": "该成员已有历史消息/任务，已停用保留历史记录"}
        conn.execute("DELETE FROM member_sessions WHERE member_id=?", (m["id"],))
        conn.execute("DELETE FROM handoffs WHERE member_id=?", (m["id"],))
        conn.execute("DELETE FROM member_browser_tabs WHERE member_id=? OR substr(member_id,-length(?)-2)='::'||?", (m["id"],)*3)
        conn.execute("DELETE FROM members WHERE id=?", (m["id"],))
        return {"ok": True, "action": "deleted", "id": m["id"]}
    finally:
        conn.close()


def normalize_recipients(raw_recipients: Any, include_disabled: bool = False) -> list[str]:
    """Accept list[str] or comma-separated str -> deduplicated valid member IDs / 'user' / 'all'."""
    if isinstance(raw_recipients, str):
        items = [x.strip() for x in re.split(r"[,;\s]+", raw_recipients) if x.strip()]
    elif isinstance(raw_recipients, (list, tuple)):
        items = [str(x).strip() for x in raw_recipients if str(x).strip()]
    else:
        items = []

    if not items:
        return ["all"]

    members = list_members(include_disabled=include_disabled)
    by_key: dict[str, str] = {}
    for m in members:
        by_key[m["id"].lower()] = m["id"]
        by_key[m["name"].lower()] = m["id"]

    out: list[str] = []
    for it in items:
        low = it.lstrip("@").lower()
        if low in ("all", "everyone", "全员"):
            return ["all"]
        if low in ("user", "pi", "human"):
            if "user" not in out:
                out.append("user")
            continue
        if low in by_key:
            mid = by_key[low]
            if mid not in out:
                out.append(mid)
            continue
        # Convenience legacy aliases
        if low in ("anti-gravity", "agy", "gemini") and "antigravity" in by_key:
            if "antigravity" not in out:
                out.append("antigravity")
        elif low == "openai" and "codex" in by_key:
            if "codex" not in out:
                out.append("codex")
    if not out:
        raise ValueError("收件人不存在，请重新选择")
    return out


def extract_inline_mentions(text: str) -> list[str]:
    """Match @member_id or @display_name (longest match first, supports arbitrary custom names!)."""
    members = list_members(include_disabled=True)
    candidates: list[tuple[str, str]] = []
    for m in members:
        candidates.append((m["id"], m["id"]))
        candidates.append((m["name"], m["id"]))
    candidates.extend([("anti-gravity", "antigravity"), ("agy", "antigravity")])
    candidates.sort(key=lambda pair: len(pair[0]), reverse=True)

    hits: list[str] = []
    src = text or ""
    valid_ids = {m["id"] for m in members}
    mapping = {token.casefold(): mid for token,mid in candidates if mid in valid_ids}
    if not mapping:
        return []
    tokens = "|".join(re.escape(t) for t in mapping)
    pattern = re.compile(rf"(?<![A-Za-z0-9_])@({tokens})(?![A-Za-z0-9_-])", re.I)
    for hit in pattern.finditer(src):
        mid = mapping.get(hit[1].casefold())
        if mid and mid not in hits:
            hits.append(mid)
    return hits


# ---------------------------------------------------------------------------
# Messaging, Questions, Tasks, Locks, Decisions
# ---------------------------------------------------------------------------

def _next_id(conn: sqlite3.Connection, table: str, project_id: str, prefix: str) -> str:
    rows = conn.execute(f"SELECT id FROM {table} WHERE project_id=?", (project_id,)).fetchall()
    mx = 0
    pat = re.compile(rf"^{re.escape(prefix)}-(\d+)$")
    for r in rows:
        m = pat.match(r["id"])
        if m:
            mx = max(mx, int(m.group(1)))
    return f"{prefix}-{mx + 1:03d}"


NO_REPLY_PATTERNS = (
    re.compile(r"(?:不用再?回(?:复|我)?|无需再?回(?:复)?|不需要回(?:复)?|别再回(?:复)?|不用再?确认|无需再?确认|收到即可|仅告知|仅供参考|先不用开工)", re.I),
)


def detect_no_reply_intent(text: str) -> str:
    s = (text or "").strip()
    if not s:
        return "action"
    if any(p.search(s) for p in NO_REPLY_PATTERNS):
        return "fyi"
    return "action"


def is_blind_active(proj: dict[str, Any]) -> bool:
    return bool(
        proj
        and proj.get("parent_id")
        and (proj.get("review_mode") or "") == "blind_parallel"
        and not int(proj.get("blind_revealed") or 0)
    )


def post_message(
    project_id: str,
    sender: str,
    recipients: Any,
    subject: str,
    body: str,
    task_id: str = "",
    message_type: str = "note",
    reply_to_id: int | None = None,
    options: list[str] | None = None,
    q_kind: str = "question",
    q_url: str = "",
    force_parallel: bool = False,
    skip_sync: bool = False,
    intent: str = "",
) -> dict[str, Any]:
    proj = get_project(project_id)
    s = (sender or "user").strip()
    rec_list = normalize_recipients(recipients, include_disabled=True)
    for who in [s, *rec_list]:
        require_room(proj, who)
    rec_primary = rec_list[0] if len(rec_list) == 1 else ("all" if "all" in rec_list else "multi")
    subj = (subject or "").strip() or (body or "").strip()[:28]
    content = (body or "").strip()
    mtype = (message_type or "note").strip().lower()
    if mtype not in VALID_MSG_TYPES:
        mtype = "note"
    if not content:
        raise ValueError("消息内容不能为空")
    eff_intent = (intent or "").strip().lower()
    if eff_intent not in ("action", "fyi", "ack"):
        eff_intent = detect_no_reply_intent(f"{subj}\n{content}") if mtype == "note" else "action"
    opts = [str(o).strip() for o in (options or []) if str(o).strip()][:6]
    ts = now_iso()
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if reply_to_id and not conn.execute("SELECT 1 FROM messages WHERE id=? AND project_id=?", (reply_to_id, proj["id"])).fetchone():
            raise ValueError("引用消息不在当前群组")
        cur = conn.execute(
            """
            INSERT INTO messages (
                project_id, sender, recipient, recipients_json, reply_to_id,
                subject, body, task_id, message_type, options_json,
                q_kind, q_url, force_parallel, intent, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                proj["id"], s, rec_primary, json.dumps(rec_list, ensure_ascii=False),
                int(reply_to_id) if reply_to_id else None,
                subj, content, (task_id or "").strip(), mtype,
                json.dumps(opts, ensure_ascii=False),
                (q_kind or "question").strip(), (q_url or "").strip(),
                1 if force_parallel else 0, eff_intent, ts,
            ),
        )
        mid = int(cur.lastrowid)
        conn.execute("COMMIT")
    finally:
        conn.close()
    if not skip_sync:
        sync_project_markdown(proj["id"])
    return {
        "ok": True,
        "project_id": proj["id"],
        "message_id": mid,
        "sender": s,
        "recipient": rec_primary,
        "recipients": rec_list,
        "reply_to_id": reply_to_id,
        "q_kind": q_kind,
        "q_url": q_url,
        "force_parallel": bool(force_parallel),
        "intent": eff_intent,
        "subject": subj,
        "task_id": (task_id or "").strip(),
        "created_at": ts,
    }


def _row_to_msg(r: sqlite3.Row) -> dict[str, Any]:
    d = dict(r)
    try:
        rec = json.loads(d.pop("recipients_json", "[]") or "[]")
    except Exception:
        rec = []
    if not rec:
        rec = [d["recipient"]] if d.get("recipient") else ["all"]
    d["recipients"] = rec
    try:
        d["options"] = json.loads(d.pop("options_json", "[]") or "[]")
    except Exception:
        d["options"] = []
    d["q_resolved"] = bool(d.get("q_resolved"))
    d["q_kind"] = d.get("q_kind") or "question"
    d["q_url"] = d.get("q_url") or ""
    d["force_parallel"] = bool(d.get("force_parallel"))
    d["intent"] = d.get("intent") or "action"
    return d


def _msg_visible_in_blind(msg: dict[str, Any], viewer_id: str) -> bool:
    if viewer_id in ("", "user", "system"):
        return True
    s = str(msg.get("sender") or "")
    if s == viewer_id:
        return True
    if s in ("user", "system"):
        recs = msg.get("recipients") or [msg.get("recipient") or "all"]
        return "all" in recs or viewer_id in recs
    return False


def read_group_chat(project_id: str, limit: int = 120, before_id: int = 0, viewer_id: str = "") -> dict[str, Any]:
    proj = get_project(project_id)
    lim = max(1, min(int(limit or 120), 400))
    blind = is_blind_active(proj) and viewer_id not in ("", "user", "system")
    conn = get_conn()
    try:
        total_count = int(conn.execute("SELECT COUNT(*) AS c FROM messages WHERE project_id=?", (proj["id"],)).fetchone()["c"])
        if before_id and int(before_id) > 0:
            rows = conn.execute(
                "SELECT * FROM (SELECT * FROM messages WHERE project_id=? AND id < ? ORDER BY id DESC LIMIT ?) ORDER BY id ASC",
                (proj["id"], int(before_id), lim * (3 if blind else 1)),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM (SELECT * FROM messages WHERE project_id=? ORDER BY id DESC LIMIT ?) ORDER BY id ASC",
                (proj["id"], lim * (3 if blind else 1)),
            ).fetchall()
        all_by_id = {int(r["id"]): dict(r) for r in rows}
        dismissed_map = {
            int(dr["message_id"]): str(dr["reason"] or "")
            for dr in conn.execute("SELECT message_id, reason FROM dismissed_alerts WHERE project_id=?", (proj["id"],)).fetchall()
        }
        oldest_raw = int(rows[0]["id"]) if rows else 0
        has_more = bool(
            oldest_raw > 0
            and conn.execute("SELECT 1 FROM messages WHERE project_id=? AND id < ? LIMIT 1", (proj["id"], oldest_raw)).fetchone()
        )
    finally:
        conn.close()
    msgs = []
    for r in rows:
        d = _row_to_msg(r)
        if int(d["id"]) in dismissed_map:
            d["dismissed_alert"] = True
            d["dismiss_reason"] = dismissed_map[int(d["id"])]
        if blind and not _msg_visible_in_blind(d, viewer_id):
            continue
        rt = d.get("reply_to_id")
        if rt and int(rt) in all_by_id:
            ref = all_by_id[int(rt)]
            ref_d = _row_to_msg(ref) if isinstance(ref, sqlite3.Row) else ref
            if not blind or _msg_visible_in_blind(ref_d, viewer_id):
                d["reply_preview"] = {
                    "id": int(ref["id"]),
                    "sender": ref["sender"],
                    "excerpt": (ref["body"] or "").replace("\n", " ")[:90],
                }
        msgs.append(d)
    msgs = msgs[-lim:]
    return {
        "project_id": proj["id"],
        "current_lead": proj["current_lead"],
        "anchor_goal": proj["anchor_goal"],
        "current_mission": proj["current_mission"],
        "count": len(msgs),
        "total_count": total_count,
        "has_more": has_more,
        "oldest_id": msgs[0]["id"] if msgs else 0,
        "newest_id": msgs[-1]["id"] if msgs else 0,
        "blind_filtered": blind,
        "messages": msgs,
    }


def search_group_chat(
    project_id: str,
    query: str = "",
    sender: str = "",
    task_id: str = "",
    msg_id: int = 0,
    limit: int = 60,
    viewer_id: str = "",
) -> dict[str, Any]:
    proj = get_project(project_id)
    blind = is_blind_active(proj) and viewer_id not in ("", "user", "system")
    q = (query or "").strip()
    m_id = int(msg_id or 0)
    if not m_id and re.fullmatch(r"#?\d+", q):
        m_id = int(q.lstrip("#"))
        q = ""
    s_flt = (sender or "").strip()
    t_flt = (task_id or "").strip().upper()
    lim = max(1, min(int(limit or 60), 200))
    conn = get_conn()
    try:
        clauses = ["project_id=?"]
        params: list[Any] = [proj["id"]]
        if m_id > 0:
            clauses.append("id=?")
            params.append(m_id)
        if s_flt:
            clauses.append("sender=?")
            params.append(s_flt)
        if t_flt:
            clauses.append("upper(task_id)=?")
            params.append(t_flt)
        if q:
            clauses.append("(lower(subject) LIKE ? OR lower(body) LIKE ? OR lower(task_id) LIKE ?)")
            pat = f"%{q.lower()}%"
            params.extend([pat, pat, pat])
        rows = conn.execute(
            f"SELECT * FROM messages WHERE {' AND '.join(clauses)} ORDER BY id DESC LIMIT ?",
            [*params, lim * (3 if blind else 1)],
        ).fetchall()
    finally:
        conn.close()
    hits = []
    for r in rows:
        d = _row_to_msg(r)
        if blind and not _msg_visible_in_blind(d, viewer_id):
            continue
        hits.append(d)
    return {"project_id": proj["id"], "count": len(hits[:lim]), "messages": hits[:lim]}


def read_inbox(project_id: str, member_id: str, unread_only: bool = True, limit: int = 20, mark_read: bool = True) -> dict[str, Any]:
    proj = get_project(project_id)
    m = get_member(member_id)
    require_room(proj, member_id)
    me = m["id"] if m else member_id.strip()
    blind = is_blind_active(proj) and me not in ("user", "system")
    lim = max(1, min(int(limit or 20), 100))
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM messages WHERE project_id=? AND sender != ? ORDER BY id DESC LIMIT 250",
            (proj["id"], me),
        ).fetchall()
        reads = {r["message_id"] for r in conn.execute("SELECT message_id FROM message_reads WHERE member_id=?", (me,)).fetchall()}
        matched = []
        for r in rows:
            d = _row_to_msg(r)
            if blind and not _msg_visible_in_blind(d, me):
                continue
            if me in d["recipients"] or "all" in d["recipients"]:
                d["is_read"] = d["id"] in reads
                if not unread_only or not d["is_read"]:
                    matched.append(d)
        matched = matched[:lim]
        if mark_read and matched:
            ts = now_iso()
            conn.executemany(
                "INSERT OR IGNORE INTO message_reads (message_id, member_id, read_at) VALUES (?, ?, ?)",
                [(d["id"], me, ts) for d in matched],
            )
    finally:
        conn.close()
    if mark_read and matched:
        sync_project_markdown(proj["id"])
    return {"project_id": proj["id"], "member_id": me, "count": len(matched), "messages": matched}


def list_pending_questions(project_id: str) -> list[dict[str, Any]]:
    proj = get_project(project_id)
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM messages WHERE project_id=? AND message_type='question' AND q_resolved=0 ORDER BY id DESC LIMIT 12",
            (proj["id"],),
        ).fetchall()
    finally:
        conn.close()
    return [_row_to_msg(r) for r in rows]


def ask_pi(
    project_id: str,
    member_id: str,
    question: str,
    options: list[str] | None = None,
    subject: str = "",
    task_id: str = "",
    kind: str = "question",
    url: str = "",
) -> dict[str, Any]:
    q = (question or "").strip()
    if not q:
        raise ValueError("question 不能为空")
    k = (kind or "question").strip().lower()
    if k not in ("question", "login", "captcha", "confirm"):
        k = "question"
    default_opts = (
        ["我已登录，继续执行", "暂缓此步，先用公开来源"] if k == "login"
        else (["我已完成验证，继续执行", "暂缓此步"] if k == "captcha" else [])
    )
    opts = [str(o).strip() for o in (options or default_opts) if str(o).strip()][:6]
    prefix = {"login": "[请登录]", "captcha": "[人机验证]", "confirm": "[请确认]", "question": "[待你确认]"}[k]
    subj = (subject or "").strip() or f"{prefix} {q[:26]}"
    return post_message(
        project_id=project_id,
        sender=member_id,
        recipients=["user"],
        subject=subj,
        body=q,
        task_id=task_id,
        message_type="question",
        options=opts,
        q_kind=k,
        q_url=(url or "").strip(),
    )


def get_question_state(message_id: int) -> dict[str, Any] | None:
    conn = get_conn()
    try:
        r = conn.execute("SELECT id, project_id, sender, q_resolved, q_resolved_reply, q_resolved_at FROM messages WHERE id=?", (int(message_id),)).fetchone()
    finally:
        conn.close()
    if not r:
        return None
    return {
        "message_id": int(r["id"]),
        "resolved": bool(r["q_resolved"]),
        "reply": r["q_resolved_reply"] or "",
        "resolved_at": r["q_resolved_at"] or "",
    }


def set_member_health(member_id: str, health_state: str, note: str = "", failures: int | None = None) -> dict[str, Any]:
    st = (health_state or "ok").strip().lower()
    if st not in ("ok", "auth_error", "paused"):
        st = "ok"
    conn = get_conn()
    try:
        if failures is None:
            conn.execute(
                "UPDATE members SET health_state=?, health_note=?, updated_at=? WHERE id=?",
                (st, (note or "").strip(), now_iso(), member_id),
            )
        else:
            conn.execute(
                "UPDATE members SET health_state=?, health_note=?, consecutive_failures=?, updated_at=? WHERE id=?",
                (st, (note or "").strip(), max(0, int(failures)), now_iso(), member_id),
            )
    finally:
        conn.close()
    return get_member(member_id) or {"id": member_id, "health_state": st}


def record_download(project_id: str, source_url: str, filename: str, rel_path: str, sha256: str, size_bytes: int) -> dict[str, Any]:
    ts = now_iso()
    conn = get_conn()
    try:
        cur = conn.execute(
            "INSERT INTO browser_downloads (project_id, source_url, filename, rel_path, sha256, size_bytes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (project_id, source_url or "", filename, rel_path, sha256, int(size_bytes), ts),
        )
        did = int(cur.lastrowid)
    finally:
        conn.close()
    return {"id": did, "project_id": project_id, "source_url": source_url, "filename": filename, "rel_path": rel_path, "sha256": sha256, "size_bytes": int(size_bytes), "created_at": ts}


def list_downloads(project_id: str, limit: int = 30) -> list[dict[str, Any]]:
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM browser_downloads WHERE project_id=? ORDER BY id DESC LIMIT ?",
            (project_id, max(1, min(int(limit), 500))),
        ).fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows]


def add_worklog(
    project_id: str,
    member_id: str,
    summary: str,
    artifacts: str = "",
    verified_facts: str = "",
    next_step: str = "",
    task_id: str = "",
    role: str = "",
    skip_sync: bool = False,
) -> dict[str, Any]:
    proj = get_project(project_id)
    sm = (summary or "").strip()
    if not sm:
        raise ValueError("工作记录 summary 不能为空")
    ts = now_iso()
    conn = get_conn()
    try:
        cur = conn.execute(
            """
            INSERT INTO worklog (project_id, member_id, role, task_id, summary, artifacts, verified_facts, next_step, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (proj["id"], (member_id or "system").strip(), (role or "").strip(), (task_id or "").strip(),
             sm[:800], (artifacts or "").strip()[:600], (verified_facts or "").strip()[:800], (next_step or "").strip()[:400], ts),
        )
        wid = int(cur.lastrowid)
    finally:
        conn.close()
    if not skip_sync:
        sync_project_markdown(proj["id"])
    return {"ok": True, "id": wid, "project_id": proj["id"], "member_id": member_id, "summary": sm, "created_at": ts}


def list_worklog(project_id: str, limit: int = 25, viewer_id: str = "") -> list[dict[str, Any]]:
    proj = get_project(project_id)
    blind = is_blind_active(proj) and viewer_id not in ("", "user", "system")
    conn = get_conn()
    try:
        if blind:
            rows = conn.execute(
                "SELECT * FROM worklog WHERE project_id=? AND member_id=? ORDER BY id DESC LIMIT ?",
                (proj["id"], viewer_id, max(1, min(int(limit or 25), 100))),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM worklog WHERE project_id=? ORDER BY id DESC LIMIT ?",
                (proj["id"], max(1, min(int(limit or 25), 100))),
            ).fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows]


def get_member_tab(member_id: str) -> str:
    conn = get_conn()
    try:
        r = conn.execute("SELECT tab_id FROM member_browser_tabs WHERE member_id=?", (member_id,)).fetchone()
    finally:
        conn.close()
    return str(r["tab_id"]) if r else ""


def set_member_tab(member_id: str, tab_id: str, url: str = "") -> None:
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM member_browser_tabs WHERE tab_id=? AND member_id<>?", (tab_id,member_id)).fetchone():
            raise ValueError("标签页已被其他成员占用")
        conn.execute(
            "INSERT OR REPLACE INTO member_browser_tabs (member_id, tab_id, url, updated_at) VALUES (?, ?, ?, ?)",
            (member_id, tab_id, (url or "")[:400], now_iso()),
        )
        conn.execute("COMMIT")
    finally:
        conn.close()


def list_member_tabs() -> dict[str, str]:
    conn = get_conn()
    try:
        rows = conn.execute("SELECT member_id, tab_id FROM member_browser_tabs").fetchall()
    finally:
        conn.close()
    return {str(r["member_id"]): str(r["tab_id"]) for r in rows}


def claim_queued_job_atomic(job_id: int, member_id: str) -> dict[str, Any]:
    """
    Atomically transition a queued job to 'running' ONLY if NO other job is currently running
    for the same member_id across all processes. Returns status & pre-run snapshots.
    """
    ts = now_iso()
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM dispatch_jobs WHERE id=?", (int(job_id),)).fetchone()
        if row and row["member_id"] != member_id:
            return {"claimed":False, "reason":"wrong_member"}
        if not row or row["status"] != "queued":
            conn.execute("COMMIT")
            return {"claimed": False, "reason": "not_queued"}
        role = conn.execute("SELECT * FROM members WHERE id=?", (member_id,)).fetchone()
        project = conn.execute("SELECT * FROM projects WHERE id=?", (row["project_id"],)).fetchone()
        if (not role or not project or role["room"] != room_of(project) or role["engine"] != row["engine"]
                or row["member_id"] != member_id or not role["enabled"] or role["health_state"] != "ok"
                or row["round_id"] != project["current_round_id"]):
            conn.execute("UPDATE dispatch_jobs SET status='skipped', error_text=?, finished_at=? WHERE id=?",
                         ("群组、轮次或成员状态已变更，请核对后重新派单", ts, job_id))
            conn.execute("COMMIT")
            return {"claimed": False, "reason": "inactive"}
        if project["parent_id"] and project["verdict"]:
            conn.execute("UPDATE dispatch_jobs SET status='skipped', error_text=?, finished_at=? WHERE id=?",
                         ("该审核轮次已回传封存，请为新版本建立复审轮次", ts, job_id))
            conn.execute("COMMIT")
            return {"claimed": False, "reason": "review_sealed"}
        conflict = conn.execute(
            "SELECT id FROM dispatch_jobs WHERE member_id=? AND status='running' AND id!=? LIMIT 1",
            (member_id, int(job_id)),
        ).fetchone()
        if conflict:
            conn.execute("COMMIT")
            return {"claimed": False, "reason": "member_busy", "busy_job_id": int(conflict["id"])}
        trig_id = int(row["trigger_msg_id"] or 0)
        if trig_id > 0 and row["role"] in ("mention", "review"):
            delivered = conn.execute("""SELECT 1 FROM mid_run_deliveries d JOIN dispatch_jobs j ON j.id=d.job_id
                WHERE d.message_id=? AND j.member_id=? AND j.project_id=? AND j.status='succeeded'""",
                (trig_id,member_id,row["project_id"])).fetchone()
            if delivered:
                conn.execute("UPDATE dispatch_jobs SET status='skipped', error_text='已在上轮注入并成功结束', finished_at=? WHERE id=?", (ts,job_id))
                conn.execute("COMMIT")
                return {"claimed":False,"reason":"delivered"}
            already_replied = conn.execute(
                "SELECT id FROM messages WHERE project_id=? AND sender=? AND reply_to_id=? LIMIT 1",
                (row["project_id"], member_id, trig_id),
            ).fetchone()
            skip_reason_txt = ""
            if already_replied:
                skip_reason_txt = f"已在消息 #{already_replied['id']} 明确回复 #{trig_id}，自动跳过避免重复往返"
            elif row["role"] == "review" and row["task_id"]:
                accepted = conn.execute("""SELECT m.id FROM messages m JOIN tasks t
                    ON t.project_id=m.project_id AND t.id=m.task_id
                    WHERE m.project_id=? AND m.sender=? AND m.id>? AND m.task_id=? AND t.status='done'
                    AND m.message_type='handoff' AND t.updated_by=m.sender""",
                    (row["project_id"], member_id, trig_id, row["task_id"])).fetchone()
                if accepted:
                    already_replied = accepted
                    skip_reason_txt = f"同任务 {row['task_id']} 已在消息 #{accepted['id']} 验收完成，静默合并旧交接"
            if already_replied:
                conn.execute(
                    "UPDATE dispatch_jobs SET status='skipped', error_text=?, finished_at=? WHERE id=?",
                    (skip_reason_txt, ts, int(job_id)),
                )
                conn.execute("COMMIT")
                return {"claimed": False, "reason": "stale_skipped"}
        sess_row = conn.execute(
            "SELECT * FROM member_sessions WHERE project_id=? AND member_id=?",
            (row["project_id"], member_id),
        ).fetchone()
        msg_before = conn.execute("SELECT COALESCE(MAX(id), 0) AS m FROM messages WHERE project_id=?", (row["project_id"],)).fetchone()["m"]
        wl_before = conn.execute("SELECT COALESCE(MAX(id), 0) AS m FROM worklog WHERE project_id=?", (row["project_id"],)).fetchone()["m"]
        conn.execute(
            "UPDATE dispatch_jobs SET status='running', started_at=?, last_activity_at=?, current_activity='正在启动会话…' WHERE id=?",
            (ts, ts, int(job_id)),
        )
        conn.execute("COMMIT")
        return {
            "claimed": True,
            "row": dict(row),
            "sess_row": dict(sess_row) if sess_row else None,
            "msg_before": int(msg_before),
            "wl_before": int(wl_before),
        }
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise
    finally:
        conn.close()


def pop_mid_run_pi_updates(project_id: str, member_id: str, job_id: int) -> list[dict[str, Any]]:
    """Return PI messages sent to member_id (or all) while job_id has been running and not yet delivered via MCP side-channel."""
    if job_id <= 0 or not member_id:
        return []
    conn = get_conn()
    try:
        jrow = conn.execute(
            "SELECT project_id, member_id, started_at, trigger_msg_id FROM dispatch_jobs WHERE id=? AND status='running'",
            (int(job_id),),
        ).fetchone()
        if not jrow or jrow["member_id"] != member_id or (project_id and project_id != jrow["project_id"]):
            return []
        pid = project_id or jrow["project_id"]
        started_at = jrow["started_at"] or ""
        trig_id = int(jrow["trigger_msg_id"] or 0)
        rows = conn.execute(
            """
            SELECT * FROM messages
            WHERE project_id=? AND sender='user' AND id > ? AND created_at >= ?
              AND EXISTS (SELECT 1 FROM json_each(inject_targets) WHERE value=?)
              AND id NOT IN (SELECT message_id FROM mid_run_deliveries WHERE job_id=?)
            ORDER BY id ASC LIMIT 8
            """,
            (pid, trig_id, started_at, member_id, int(job_id)),
        ).fetchall()
        hits: list[dict[str, Any]] = []
        for r in rows:
            m = _row_to_msg(r)
            if member_id in m["recipients"] or "all" in m["recipients"]:
                hits.append({
                    "id": int(m["id"]),
                    "subject": m.get("subject") or "",
                    "body": m.get("body") or "",
                    "created_at": m.get("created_at") or "",
                })
        if hits:
            ts = now_iso()
            conn.executemany(
                "INSERT OR IGNORE INTO mid_run_deliveries (job_id, message_id, delivered_at) VALUES (?, ?, ?)",
                [(int(job_id), h["id"], ts) for h in hits],
            )
            conn.executemany(
                "INSERT OR IGNORE INTO message_reads (message_id, member_id, read_at) VALUES (?, ?, ?)",
                [(h["id"], member_id, ts) for h in hits],
            )
        return hits
    finally:
        conn.close()


def build_handoff_summary(project_id: str, member_id: str) -> str:
    proj = get_project(project_id)
    msgs = [m for m in read_group_chat(proj["id"], 40, viewer_id=member_id)["messages"] if member_id in m["recipients"] or m["sender"]==member_id]
    tasks = [t for t in list_tasks(proj["id"]) if t["status"] != "done" and t["owner"]==member_id][:8]
    lines = [
        f"## 会话压缩交接摘要（{now_iso()} · {member_id}）",
        f"- **项目**：{proj['name']} | **Lead**：`{proj['current_lead'] or '未指定'}`",
        f"- **阶段任务**：{proj['current_mission'] or '—'}",
        "- **未完成任务**：" + ("；".join(f"{t['id']}({t['owner']},{t['status']}) {t['title']}" for t in tasks) or "无"),
        "- **近期群聊要点**：",
    ]
    for m in msgs[-8:]:
        excerpt = (m.get("body") or "").replace("\n", " ")[:110]
        lines.append(f"  - `#{m['id']}` {m['sender']}: {m.get('subject', '')} — {excerpt}")
    return "\n".join(lines)


def resolve_question(project_id: str, message_id: int, reply_text: str) -> dict[str, Any]:
    proj = get_project(project_id)
    reply = (reply_text or "").strip()
    if not reply:
        raise ValueError("回复内容不能为空")
    ts = now_iso()
    conn = get_conn()
    try:
        m = conn.execute("SELECT * FROM messages WHERE id=? AND project_id=?", (int(message_id), proj["id"])).fetchone()
        if not m:
            raise ValueError(f"未找到问题 #{message_id}")
        if m["message_type"] != "question":
            raise ValueError("该消息不是待确认问题")
        target = m["sender"]
        require_room(proj, target)
        conn.execute("BEGIN IMMEDIATE")
        changed = conn.execute(
            "UPDATE messages SET q_resolved=1, q_resolved_reply=?, q_resolved_at=? WHERE id=? AND q_resolved=0",
            (reply, ts, int(message_id)),
        )
        if not changed.rowcount:
            return {"ok": True, "already_resolved": True}
        cur = conn.execute("""INSERT INTO messages
            (project_id, sender, recipient, recipients_json, reply_to_id, subject, body, task_id, message_type, created_at)
            VALUES (?, 'user', ?, ?, ?, ?, ?, ?, 'note', ?)""",
            (proj["id"], target, json.dumps([target]), int(message_id), f"[已确认 #{message_id}] {reply[:24]}", reply, m["task_id"], ts))
        conn.execute("COMMIT")
    finally:
        conn.close()
    sync_project_markdown(proj["id"])
    try:
        update_handoff_state(proj["id"], "answered", question_msg_id=int(message_id), note=f"PI 已回复：{reply[:120]}")
    except Exception:
        pass
    return {"ok":True,"project_id":proj["id"],"message_id":cur.lastrowid,"recipients":[target]}



def set_lead(project_id: str, lead_id: str, mission: str, updated_by: str = "user", announce: bool = True) -> dict[str, Any]:
    proj = get_project(project_id)
    require_room(proj, lead_id, active=True)
    m = get_member(lead_id)
    if not m:
        raise ValueError(f"未找到成员：{lead_id}")
    goal = (mission or "").strip()
    if not goal:
        raise ValueError("总目标不能为空")
    ts = now_iso()
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if updated_by == "user" and not proj["anchor_goal"]:
            _anchor(conn, proj["id"], goal)
        conn.execute(
            "UPDATE projects SET current_lead=?, current_mission=?, updated_at=? WHERE id=?",
            (m["id"], goal, ts, proj["id"]),
        )
        conn.execute("COMMIT")
    finally:
        conn.close()
    ann_id = None
    if announce:
        body = (
            f"本轮任务指定 **{m['name']}**（`{m['id']}`）为主责负责人（Lead）。\n\n"
            f"**阶段任务**：{goal}\n\n"
            f"请先阅读共享简报与群聊；遇歧义先调 `ask_pi` 确认，明确后用 `delegate_plan` 分工给团队成员（可包含自己）。"
        )
        res = post_message(
            project_id=proj["id"],
            sender=updated_by or "user",
            recipients=["all"],
            subject=f"[新任务 / 主责 @{m['id']}] {goal[:36]}",
            body=body,
            message_type="decision",
        )
        ann_id = res["message_id"]
    return {"ok": True, "project_id": proj["id"], "current_lead": m["id"], "current_mission": goal, "announcement_id": ann_id}


def delegate_plan(project_id: str, lead_id: str, mission: str, subtasks: list[dict[str, Any]], plan_summary: str = "") -> dict[str, Any]:
    proj = get_project(project_id)
    require_room(proj, lead_id, active=True)
    lm = get_member(lead_id)
    lead = lm["id"] if lm else lead_id.strip()
    goal = (mission or proj["current_mission"]).strip()
    if not subtasks:
        raise ValueError("subtasks 不能为空")
    ts = now_iso()
    created: list[dict[str, Any]] = []
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("UPDATE projects SET current_lead=?, current_mission=?, updated_at=? WHERE id=?", (lead, goal, ts, proj["id"]))
        summary_lines = [f"主责 **`{lead}`** 已完成分工：", f"**阶段任务**：{goal}"]
        if (plan_summary or "").strip():
            summary_lines.append(f"**思路**：{plan_summary.strip()}")
        summary_lines.append("")

        for idx, item in enumerate(subtasks, start=1):
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            om = get_member(str(item.get("owner") or ""))
            owner = om["id"] if om else str(item.get("owner") or "user").strip()
            require_room(proj, owner, active=True)
            prio = str(item.get("priority") or "P1").strip().upper()
            if prio not in VALID_PRIORITIES:
                prio = "P1"
            st = str(item.get("status") or ("in_progress" if owner == lead and idx == 1 else "todo")).strip().lower()
            if st not in VALID_STATUSES:
                st = "todo"
            tid = _next_id(conn, "tasks", proj["id"], "T")
            conn.execute(
                """
                INSERT INTO tasks (project_id, id, title, owner, status, priority, description, scope_paths, acceptance, artifacts, summary, updated_by, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '', '', ?, ?, ?)
                """,
                (proj["id"], tid, title, owner, st, prio, str(item.get("description") or "").strip(), str(item.get("scope_paths") or "").strip(), str(item.get("acceptance") or "").strip(), lead, ts, ts),
            )
            created.append({"id": tid, "title": title, "owner": owner, "status": st, "priority": prio})
            summary_lines.append(f"- `{tid}` [{prio}] → @{owner}：**{title}**")
            if owner != lead and owner != "user":
                pbody = f"主责 `{lead}` 指派任务 **{tid}：{title}**"
                if item.get("description"):
                    pbody += f"\n- 说明：{item['description']}"
                if item.get("scope_paths"):
                    pbody += f"\n- 范围：{item['scope_paths']}"
                if item.get("acceptance"):
                    pbody += f"\n- 验收：{item['acceptance']}"
                conn.execute(
                    """
                    INSERT INTO messages (project_id, sender, recipient, recipients_json, subject, body, task_id, message_type, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 'task', ?)
                    """,
                    (proj["id"], lead, owner, json.dumps([owner]), f"[分工指派] {tid} {title}", pbody, tid, ts),
                )
        conn.execute(
            """
            INSERT INTO messages (project_id, sender, recipient, recipients_json, subject, body, task_id, message_type, created_at)
            VALUES (?, ?, 'all', '["all"]', ?, ?, '', 'handoff', ?)
            """,
            (proj["id"], lead, f"[Lead 分工方案] {goal[:34]}", "\n".join(summary_lines), ts),
        )
        conn.execute("COMMIT")
    finally:
        conn.close()
    sync_project_markdown(proj["id"])
    return {"ok": True, "project_id": proj["id"], "lead": lead, "created_count": len(created), "tasks": created}


def parse_artifact_paths(artifacts: str) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in re.split(r"[;\n]+", str(artifacts or "")):
        p = raw.strip().strip("`").strip('"').strip("'").replace("\\", "/")
        if not p or p.startswith(("http://", "https://")):
            continue
        if p.startswith("./"):
            p = p[2:]
        key = p.casefold()
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


def file_fingerprint(root_path: str, rel_path: str) -> dict[str, Any] | None:
    root = Path(root_path).resolve()
    rel = str(rel_path or "").strip().replace("\\", "/").lstrip("/")
    if not rel or ".." in rel.split("/"):
        return None
    fp = (root / rel).resolve()
    try:
        if not fp.is_relative_to(root) or not fp.is_file():
            return None
        st = fp.stat()
        h = hashlib.sha256()
        with fp.open("rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return {
            "path": fp.relative_to(root).as_posix(),
            "size": int(st.st_size),
            "mtime": round(st.st_mtime, 2),
            "sha256": h.hexdigest()[:16],
        }
    except OSError:
        return None


def snapshot_artifact_fingerprints(root_path: str, artifacts: str, require_exists: bool = False) -> dict[str, dict[str, Any]]:
    fps: dict[str, dict[str, Any]] = {}
    missing: list[str] = []
    for rel in parse_artifact_paths(artifacts):
        info = file_fingerprint(root_path, rel)
        if info:
            fps[info["path"]] = info
        elif require_exists:
            missing.append(rel)
    if missing:
        raise ValueError(f"交付文件在项目目录中不存在，不能标为完成：{', '.join(missing[:4])}")
    return fps


def detect_artifact_drift(root_path: str, fp_json: str) -> list[dict[str, Any]]:
    try:
        stored = json.loads(fp_json or "{}")
    except Exception:
        return []
    if not isinstance(stored, dict) or not stored:
        return []
    drifted: list[dict[str, Any]] = []
    root = Path(root_path).resolve()
    for rel, old in stored.items():
        if not isinstance(old, dict):
            continue
        fp = (root / rel).resolve()
        if not fp.is_file():
            drifted.append({"path": rel, "reason": "missing", "old_size": old.get("size", 0), "new_size": 0})
            continue
        try:
            st = fp.stat()
            if int(st.st_size) != int(old.get("size", -1)) or abs(round(st.st_mtime, 2) - float(old.get("mtime", -1))) > 1.5:
                cur = file_fingerprint(root_path, rel)
                if cur and cur["sha256"] != old.get("sha256"):
                    drifted.append({
                        "path": rel,
                        "reason": "modified",
                        "old_size": old.get("size", 0),
                        "new_size": cur["size"],
                        "old_sha": old.get("sha256", ""),
                        "new_sha": cur["sha256"],
                    })
        except OSError:
            pass
    return drifted


def list_tasks(project_id: str, status: str = "", owner: str = "", include_archived: bool = True) -> list[dict[str, Any]]:
    proj = get_project(project_id)
    clauses = ["project_id=?"]
    params: list[Any] = [proj["id"]]
    if (status or "").strip():
        clauses.append("status=?")
        params.append(status.strip().lower())
    if (owner or "").strip():
        m = get_member(owner)
        clauses.append("owner=?")
        params.append(m["id"] if m else owner.strip())
    if not include_archived:
        clauses.append("archived=0")
    conn = get_conn()
    try:
        rows = conn.execute(f"SELECT * FROM tasks WHERE {' AND '.join(clauses)} ORDER BY priority ASC, id ASC", params).fetchall()
    finally:
        conn.close()
    out: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        d["archived"] = bool(d.get("archived"))
        try:
            d["required_checks"] = json.loads(d.get("required_checks_json") or "[]")
        except Exception:
            d["required_checks"] = []
        d["artifact_list"] = parse_artifact_paths(d.get("artifacts") or "")
        drifted = detect_artifact_drift(proj["root_path"], d.get("artifact_fingerprints_json") or "{}") if d["status"] == "done" else []
        d["artifact_drifted"] = bool(drifted)
        d["drifted_files"] = drifted
        out.append(d)
    return out


def set_task_archived(project_id: str, task_id: str, archived: bool = True) -> dict[str, Any]:
    proj = get_project(project_id)
    ts = now_iso()
    conn = get_conn()
    try:
        cur = conn.execute(
            "UPDATE tasks SET archived=?, updated_at=? WHERE project_id=? AND id=?",
            (1 if archived else 0, ts, proj["id"], task_id.strip()),
        )
        if not cur.rowcount:
            raise ValueError(f"未找到任务 {task_id}")
    finally:
        conn.close()
    sync_project_markdown(proj["id"])
    return {"ok": True, "task_id": task_id.strip(), "archived": bool(archived)}


def _check_task_done_gates(
    conn: sqlite3.Connection,
    proj: dict[str, Any],
    task_row: sqlite3.Row | None,
    actor: str,
    summary: str,
    artifacts: str,
    required_checks: list[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Enforce QA-03: only owner/verifier/Lead/PI can mark done; non-empty summary; files exist; required checks done."""
    me = (actor or "").strip()
    if me != "user":
        allowed = {proj.get("current_lead") or ""}
        if task_row:
            allowed.add(task_row["owner"] or "")
            if task_row["verifier"]:
                allowed.add(task_row["verifier"])
        if me not in allowed:
            raise ValueError(f"仅任务负责人、指定验收人、主责 Lead 或 PI 可将任务标为完成（当前操作者：@{me}）")
        if not (summary or "").strip():
            raise ValueError("标记任务完成时必须填写非空验收/完成摘要（summary）")
    fps = snapshot_artifact_fingerprints(proj["root_path"], artifacts, require_exists=(me != "user" and bool(parse_artifact_paths(artifacts))))
    req_list = list(required_checks or [])
    if not req_list and task_row:
        try:
            req_list = json.loads(task_row["required_checks_json"] or "[]")
        except Exception:
            req_list = []
    if req_list:
        missing_checks: list[str] = []
        for cid in req_list:
            sub = conn.execute("SELECT id, status, artifact_fingerprints_json FROM tasks WHERE project_id=? AND id=?", (proj["id"], cid)).fetchone()
            if not sub or sub["status"] != "done":
                missing_checks.append(f"{cid}({sub['status'] if sub else '不存在'})")
            elif detect_artifact_drift(proj["root_path"], sub["artifact_fingerprints_json"] or "{}"):
                missing_checks.append(f"{cid}(文件已变更需复核)")
        if missing_checks:
            raise ValueError(f"必需前置核查未完成或文件已变更，暂不能标为终验完成（可先提交 review 待核查）：{', '.join(missing_checks)}")
    return fps


def upsert_task(
    project_id: str,
    title: str,
    owner: str,
    status: str = "todo",
    priority: str = "P1",
    description: str = "",
    scope_paths: str = "",
    acceptance: str = "",
    task_id: str = "",
    updated_by: str = "user",
    summary: str = "",
    artifacts: str = "",
    verifier: str = "",
    required_checks: list[str] | None = None,
    deliverable_stage: str = "",
    version_tag: str = "",
    archived: bool | None = None,
) -> dict[str, Any]:
    proj = get_project(project_id)
    require_room(proj, owner)
    om = get_member(owner)
    t_owner = om["id"] if om else owner.strip()
    st = (status or "todo").strip().lower()
    if st not in VALID_STATUSES:
        raise ValueError(f"无效状态：{st}")
    prio = (priority or "P1").strip().upper()
    if prio not in VALID_PRIORITIES:
        prio = "P1"
    ts = now_iso()
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        tid = (task_id or "").strip()
        ex = conn.execute("SELECT * FROM tasks WHERE project_id=? AND id=?", (proj["id"], tid)).fetchone() if tid else None
        eff_art = artifacts if artifacts != "" else (ex["artifacts"] if ex else "")
        eff_sum = summary if summary != "" else (ex["summary"] if ex else "")
        fps_json = ex["artifact_fingerprints_json"] if ex else "{}"
        if st == "done":
            fps = _check_task_done_gates(conn, proj, ex, updated_by, eff_sum, eff_art, required_checks)
            if fps:
                fps_json = json.dumps(fps, ensure_ascii=False)
        elif eff_art and st == "review":
            fps = snapshot_artifact_fingerprints(proj["root_path"], eff_art, require_exists=False)
            if fps:
                fps_json = json.dumps(fps, ensure_ascii=False)

        eff_stage = (deliverable_stage or "").strip() or (
            ex["deliverable_stage"] if ex else ("author_submitted" if st in ("review", "done") else "draft")
        )
        if st == "done" and eff_stage == "draft":
            eff_stage = "topic_verified" if required_checks else "author_submitted"
        eff_ver = verifier if verifier != "" else (ex["verifier"] if ex else "")
        req_json = json.dumps(list(required_checks), ensure_ascii=False) if required_checks is not None else (ex["required_checks_json"] if ex else "[]")
        eff_vtag = version_tag if version_tag != "" else (ex["version_tag"] if ex else (proj.get("version_label") or ""))
        eff_arc = (1 if archived else 0) if archived is not None else (int(ex["archived"]) if ex else 0)

        if ex:
            conn.execute(
                """
                UPDATE tasks SET title=?, owner=?, status=?, priority=?, description=?, scope_paths=?, acceptance=?,
                  artifacts=?, summary=?, verifier=?, required_checks_json=?, deliverable_stage=?,
                  artifact_fingerprints_json=?, version_tag=?, archived=?, updated_by=?, updated_at=?
                WHERE project_id=? AND id=?
                """,
                (
                    title.strip(), t_owner, st, prio,
                    description if description != "" else ex["description"],
                    scope_paths if scope_paths != "" else ex["scope_paths"],
                    acceptance if acceptance != "" else ex["acceptance"],
                    eff_art, eff_sum, eff_ver, req_json, eff_stage, fps_json, eff_vtag, eff_arc,
                    updated_by, ts, proj["id"], tid,
                ),
            )
            action = "updated"
        else:
            tid = tid or _next_id(conn, "tasks", proj["id"], "T")
            conn.execute(
                """
                INSERT INTO tasks (
                    project_id, id, title, owner, status, priority, description, scope_paths, acceptance,
                    artifacts, summary, verifier, required_checks_json, deliverable_stage,
                    artifact_fingerprints_json, version_tag, archived, updated_by, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (proj["id"], tid, title.strip(), t_owner, st, prio, description.strip(), scope_paths.strip(), acceptance.strip(),
                 eff_art.strip(), eff_sum.strip(), eff_ver, req_json, eff_stage, fps_json, eff_vtag, eff_arc, updated_by, ts, ts),
            )
            action = "created"
        row = dict(conn.execute("SELECT * FROM tasks WHERE project_id=? AND id=?", (proj["id"], tid)).fetchone())
        conn.execute("COMMIT")
    finally:
        conn.close()
    sync_project_markdown(proj["id"])
    return {"ok": True, "action": action, "task": row}


def claim_task(project_id: str, task_id: str, member_id: str, note: str = "") -> dict[str, Any]:
    proj = get_project(project_id)
    m = get_member(member_id)
    require_room(proj, member_id)
    me = m["id"] if m else member_id.strip()
    ts = now_iso()
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM tasks WHERE project_id=? AND id=?", (proj["id"], task_id.strip())).fetchone()
        if not row:
            raise ValueError(f"未找到任务 {task_id}")
        if row["status"] == "in_progress" and row["owner"] != me:
            raise ValueError(f"{task_id} 正被 {row['owner']} 执行中")
        conn.execute("UPDATE tasks SET owner=?, status='in_progress', summary=?, updated_by=?, updated_at=? WHERE project_id=? AND id=?", (me, (note or "").strip() or row["summary"], me, ts, proj["id"], task_id.strip()))
        out = dict(conn.execute("SELECT * FROM tasks WHERE project_id=? AND id=?", (proj["id"], task_id.strip())).fetchone())
        conn.execute("COMMIT")
    finally:
        conn.close()
    sync_project_markdown(proj["id"])
    return {"ok": True, "task": out}


def complete_task(project_id: str, task_id: str, member_id: str, summary: str, artifacts: str = "", target_status: str = "review", notify: str = "all") -> dict[str, Any]:
    proj = get_project(project_id)
    m = get_member(member_id)
    require_room(proj, member_id)
    me = m["id"] if m else member_id.strip()
    for target in normalize_recipients(notify, include_disabled=True):
        require_room(proj,target)
    st = (target_status or "review").strip().lower()
    if st not in ("review", "done", "blocked"):
        st = "review"
    ts = now_iso()
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM tasks WHERE project_id=? AND id=?", (proj["id"], task_id.strip())).fetchone()
        if not row:
            raise ValueError(f"未找到任务 {task_id}")
        art = (artifacts or "").strip() or row["artifacts"]
        fps_json = row["artifact_fingerprints_json"] or "{}"
        if st == "done":
            fps = _check_task_done_gates(conn, proj, row, me, summary, art)
            if fps:
                fps_json = json.dumps(fps, ensure_ascii=False)
        elif st == "review" and art:
            fps = snapshot_artifact_fingerprints(proj["root_path"], art, require_exists=(me != "user"))
            if fps:
                fps_json = json.dumps(fps, ensure_ascii=False)
        new_stage = "topic_verified" if (st == "done" and json.loads(row["required_checks_json"] or "[]")) else (
            "author_submitted" if st in ("review", "done") else row["deliverable_stage"]
        )
        conn.execute(
            "UPDATE tasks SET status=?, summary=?, artifacts=?, artifact_fingerprints_json=?, deliverable_stage=?, updated_by=?, updated_at=? WHERE project_id=? AND id=?",
            (st, summary.strip(), art, fps_json, new_stage, me, ts, proj["id"], task_id.strip()),
        )
        out = dict(conn.execute("SELECT * FROM tasks WHERE project_id=? AND id=?", (proj["id"], task_id.strip())).fetchone())
        conn.execute("COMMIT")
    finally:
        conn.close()
    if (notify or "").strip():
        body = f"任务 `{task_id}`（{out['title']}）已更新为 `{st}`。\n\n{summary.strip()}"
        if art:
            body += f"\n\n产出：`{art}`"
        post_message(proj["id"], me, notify, f"[{st}] {task_id} {out['title']}", body, task_id=task_id, message_type="handoff")
    else:
        sync_project_markdown(proj["id"])
    return {"ok": True, "task": out}


def _prune_locks(conn: sqlite3.Connection, project_id: str) -> int:
    return conn.execute("DELETE FROM locks WHERE project_id=? AND expires_at <= ?", (project_id, now_iso())).rowcount


def lock_path(project_id: str, member_id: str, rel_path: str, reason: str = "", ttl_minutes: int = 120) -> dict[str, Any]:
    proj = get_project(project_id)
    m = get_member(member_id)
    require_room(proj, member_id)
    me = m["id"] if m else member_id.strip()
    display, key = norm_rel_path(rel_path)
    ttl = max(5, min(int(ttl_minutes or 120), 1440))
    now = now_dt()
    acq, exp = now.strftime("%Y-%m-%d %H:%M:%S"), (now + timedelta(minutes=ttl)).strftime("%Y-%m-%d %H:%M:%S")
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _prune_locks(conn, proj["id"])
        for lk in conn.execute("SELECT * FROM locks WHERE project_id=?", (proj["id"],)).fetchall():
            if lk["member_id"] != me and (key == lk["lock_key"] or key.startswith(lk["lock_key"] + "/") or lk["lock_key"].startswith(key + "/")):
                raise ValueError(f"路径 `{display}` 与 `{lk['member_id']}` 的锁 `{lk['rel_path']}` 冲突")
        conn.execute("INSERT OR REPLACE INTO locks (project_id, lock_key, rel_path, member_id, reason, acquired_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?)", (proj["id"], key, display, me, (reason or "").strip(), acq, exp))
        conn.execute("COMMIT")
    finally:
        conn.close()
    sync_project_markdown(proj["id"])
    return {"ok": True, "rel_path": display, "member_id": me, "expires_at": exp}


def unlock_path(project_id: str, member_id: str, rel_path: str) -> dict[str, Any]:
    proj = get_project(project_id)
    display, key = norm_rel_path(rel_path)
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        lk = conn.execute("SELECT * FROM locks WHERE project_id=? AND lock_key=?", (proj["id"], key)).fetchone()
        if not lk:
            conn.execute("COMMIT")
            return {"ok": True, "released": False}
        if lk["member_id"] != member_id and member_id != "user":
            raise ValueError(f"锁属于 {lk['member_id']}，仅持有者或 PI 可释放")
        conn.execute("DELETE FROM locks WHERE project_id=? AND lock_key=?", (proj["id"], key))
        conn.execute("COMMIT")
    finally:
        conn.close()
    sync_project_markdown(proj["id"])
    return {"ok": True, "released": True, "rel_path": display}


def list_locks(project_id: str) -> list[dict[str, Any]]:
    proj = get_project(project_id)
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _prune_locks(conn, proj["id"])
        rows = [dict(r) for r in conn.execute("SELECT * FROM locks WHERE project_id=? ORDER BY rel_path ASC", (proj["id"],)).fetchall()]
        conn.execute("COMMIT")
    finally:
        conn.close()
    return rows


def record_decision(project_id: str, author: str, title: str, decision: str, rationale: str = "", related_files: str = "") -> dict[str, Any]:
    proj = get_project(project_id)
    ts = now_iso()
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        did = _next_id(conn, "decisions", proj["id"], "D")
        conn.execute(
            "INSERT INTO decisions (project_id, id, title, decision, rationale, author, related_files, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (proj["id"], did, title.strip(), decision.strip(), (rationale or "").strip(), author.strip(), (related_files or "").strip(), ts),
        )
        row = dict(conn.execute("SELECT * FROM decisions WHERE project_id=? AND id=?", (proj["id"], did)).fetchone())
        conn.execute("COMMIT")
    finally:
        conn.close()
    sync_project_markdown(proj["id"])
    return {"ok": True, "decision": row}


def project_status(project_id: str = "", member_id: str = "") -> dict[str, Any]:
    proj = get_project(project_id)
    members = list_members(include_disabled=False, project_id=proj["id"])
    conn = get_conn()
    try:
        tasks = [dict(r) for r in conn.execute("SELECT * FROM tasks WHERE project_id=? ORDER BY priority ASC, id ASC", (proj["id"],)).fetchall()]
        msgs = [_row_to_msg(r) for r in conn.execute("SELECT * FROM messages WHERE project_id=? ORDER BY id DESC LIMIT 150", (proj["id"],)).fetchall()]
        reads = {(r["message_id"], r["member_id"]) for r in conn.execute("SELECT message_id, member_id FROM message_reads").fetchall()}
        decs = [dict(r) for r in conn.execute("SELECT id, title, author, created_at FROM decisions WHERE project_id=? ORDER BY id DESC LIMIT 6", (proj["id"],)).fetchall()]
        locks = [dict(r) for r in conn.execute("SELECT rel_path, member_id, reason, expires_at FROM locks WHERE project_id=? AND expires_at > ?", (proj["id"], now_iso())).fetchall()]
    finally:
        conn.close()

    t_counts = {s: sum(1 for t in tasks if t["status"] == s) for s in VALID_STATUSES}
    unread: dict[str, int] = {}
    for m in members:
        mid = m["id"]
        unread[mid] = sum(
            1 for msg in msgs
            if msg["sender"] != mid
            and (mid in msg["recipients"] or "all" in msg["recipients"])
            and (msg["id"], mid) not in reads
        )
    return {
        "project": proj,
        "project_id": proj["id"],
        "project_root": proj["root_path"],
        "current_lead": proj["current_lead"],
        "anchor_goal": proj["anchor_goal"],
        "current_mission": proj["current_mission"],
        "current_round_id": proj["current_round_id"],
        "member_id": member_id,
        "members": [{"id": m["id"], "name": m["name"], "engine": m["engine"], "role_tag": m["role_tag"]} for m in members],
        "task_counts": t_counts,
        "active_tasks": [t for t in tasks if t["status"] != "done"][:25],
        "unread_counts": unread,
        "active_locks": locks,
        "latest_decisions": decs,
        "timestamp": now_iso(),
    }


def sync_project_markdown(project_id: str) -> None:
    """Mirror active project state to <project_root>/team_hub/*.md so Obsidian stays live."""
    try:
        proj = get_project(project_id)
        root = Path(proj["root_path"])
        if not root.exists():
            return
        hub = root / "team_hub"
        hub.mkdir(parents=True, exist_ok=True)
        conn = get_conn()
        try:
            tasks = conn.execute("SELECT * FROM tasks WHERE project_id=? ORDER BY priority ASC, id ASC", (proj["id"],)).fetchall()
            decs = conn.execute("SELECT * FROM decisions WHERE project_id=? ORDER BY id DESC", (proj["id"],)).fetchall()
            msgs = [_row_to_msg(r) for r in conn.execute("SELECT * FROM messages WHERE project_id=? ORDER BY id DESC LIMIT 180", (proj["id"],)).fetchall()]
            locks = conn.execute("SELECT * FROM locks WHERE project_id=? AND expires_at > ? ORDER BY rel_path ASC", (proj["id"], now_iso())).fetchall()
            wlogs = conn.execute("SELECT * FROM worklog WHERE project_id=? ORDER BY id DESC LIMIT 80", (proj["id"],)).fetchall()
        finally:
            conn.close()
        ts = now_iso()

        # 03_TASK_BOARD.md
        bp = [
            f"---\ntitle: {proj['name']} 任务看板\nupdated: {ts}\nauto_generated: true\n---\n",
            f"# {proj['name']} — 任务看板（自动同步）\n",
            f"> 当前 Lead：`{proj['current_lead'] or '未指定'}` | 长期目标：{proj['anchor_goal'] or '待确认'} | 阶段任务：{proj['current_mission'] or '—'}\n",
            "| ID | 优先级 | 负责人 | 状态 | 标题 | 更新时间 |",
            "| :--- | :---: | :---: | :---: | :--- | :--- |",
        ]
        for t in tasks:
            bp.append(f"| `{t['id']}` | {t['priority']} | `{t['owner']}` | `{t['status']}` | {_md_cell(t['title'])} | {t['updated_at']} |")
        atomic_write_text(hub / "03_TASK_BOARD.md", "\n".join(bp) + "\n")

        # 04_DECISIONS.md
        dp = [f"---\ntitle: 决策日志\nupdated: {ts}\nauto_generated: true\n---\n", "# 决策日志（自动同步）\n"]
        for d in decs:
            dp.append(f"## `{d['id']}` {d['title']}\n- **时间**：{d['created_at']} | **记录人**：`{d['author']}`\n- **决策**：{d['decision']}")
            if d["rationale"]:
                dp.append(f"- **理由**：{d['rationale']}")
            dp.append("")
        atomic_write_text(hub / "04_DECISIONS.md", "\n".join(dp) + "\n")

        # 06_LOCKS.md
        lp = [f"---\ntitle: 文件锁\nupdated: {ts}\nauto_generated: true\n---\n", "# 当前文件锁（自动同步）\n"]
        if locks:
            for lk in locks:
                lp.append(f"- `{lk['rel_path']}` — `{lk['member_id']}`（至 {lk['expires_at']}）{lk['reason']}")
        else:
            lp.append("_当前无活动文件锁。_")
        atomic_write_text(hub / "06_LOCKS.md", "\n".join(lp) + "\n")

        # 07_GROUP_CHAT.md (shield reviewer messages while blind_parallel is unrevealed!)
        blind = is_blind_active(proj)
        cp = [f"---\ntitle: 团队群聊记录\nupdated: {ts}\nauto_generated: true\n---\n", "# 团队群聊记录（自动同步）\n"]
        if blind:
            cp.append("> **盲审隔离保护中**：揭盲前不在此共享文件输出各审稿员报告与过程记录。\n")
        for m in reversed(msgs):
            if blind and m["sender"] not in ("user", "system"):
                continue
            rec_str = ", ".join("@" + r for r in m["recipients"])
            cp.append(f"**{m['sender']}** → {rec_str} · `{m['message_type']}` · _{m['created_at']}_")
            if m["subject"]:
                cp.append(f"> **{m['subject']}**")
            for ln in str(m["body"]).splitlines():
                cp.append(f"> {ln}" if ln.strip() else ">")
            cp.append("")
        atomic_write_text(hub / "07_GROUP_CHAT.md", "\n".join(cp) + "\n")

        # 08_WORKLOG.md — Shared structured working memory across all team members
        wp = [
            f"---\ntitle: {proj['name']} 团队共享工作记录\nupdated: {ts}\nauto_generated: true\n---\n",
            f"# {proj['name']} — 团队共享工作记录（自动同步）\n",
            "> 记录每位成员实际落盘的产出、已核实事实与下一步，换新会话或交接时全员直接共享。\n",
        ]
        if blind:
            wp.append("_（盲审隔离中：揭盲前不合并各审稿员个人工作记录。）_\n")
        elif wlogs:
            for w in wlogs:
                tb = f" · `{w['task_id']}`" if w["task_id"] else ""
                wp.append(f"## #{w['id']} `{w['member_id']}`{tb} · _{w['created_at']}_")
                wp.append(f"- **完成内容**：{w['summary']}")
                if w["artifacts"]:
                    wp.append(f"- **产出文件**：`{w['artifacts']}`")
                if w["verified_facts"]:
                    wp.append(f"- **已核实结论**：{w['verified_facts']}")
                if w["next_step"]:
                    wp.append(f"- **下一步**：{w['next_step']}")
                wp.append("")
        else:
            wp.append("_（暂无结构化工作记录；成员完成任务后会自动写入。）_\n")
        atomic_write_text(hub / "08_WORKLOG.md", "\n".join(wp) + "\n")
    except Exception:
        pass


# Rooms share the CLI adapters and permission settings. All collaboration data
# uses the project key, so a new review gets an independent root and DB scope.
def room_of(project):
    return "review" if project["parent_id"] else "research"


def require_room(project, mid, active=False):
    if mid in ("user", "system", "all"):
        return
    member = get_member(mid)
    if not member or member["room"] != room_of(project):
        raise ValueError(f"成员 @{mid} 不在本群，请检查群组或通过独立送审交接")
    if active and (not member["enabled"] or member["health_state"] != "ok"):
        raise ValueError(f"成员 @{mid} 已停用或暂停")


def _anchor(conn, pid, goal):
    if conn.execute("SELECT 1 FROM dispatch_jobs WHERE project_id=? AND status='running'", (pid,)).fetchone():
        raise ValueError("请先结束本群正在运行的任务，再更改长期目标")
    conn.execute("UPDATE projects SET anchor_goal=?,current_round_id=? WHERE id=?", (goal, f"G-{time.time_ns()}", pid))
    conn.execute("DELETE FROM member_sessions WHERE project_id=?", (pid,))
    conn.execute("DELETE FROM handoffs WHERE project_id=?", (pid,))
    conn.execute("UPDATE dispatch_jobs SET status='cancelled',finished_at=?,error_text='长期目标已调整，请重新确认任务' WHERE project_id=? AND status='queued'", (now_iso(), pid))
    conn.execute("INSERT INTO project_history(project_id,kind,detail,created_at) VALUES (?,?,?,?)", (pid, "长期目标", goal, now_iso()))


def goal_context(pid, mid="", task_id=""):
    conn = get_conn()
    try:
        p = conn.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
        if not p:
            raise ValueError("项目不存在")
        task = conn.execute("SELECT * FROM tasks WHERE project_id=? AND id=?", (pid,task_id)).fetchone() if task_id else None
        vtag = f"（当前版本：{p['version_label']}）" if (p["version_label"] or "").strip() else ""
        text = f"长期目标（仅 PI 可改）：{p['anchor_goal'] or '尚待 PI 确认'}\n当前阶段{vtag}：{p['current_mission'] or '待明确'}"
        last_chg = conn.execute(
            "SELECT kind, detail, created_at FROM project_history WHERE project_id=? AND kind IN ('阶段变更','主责交接') ORDER BY id DESC LIMIT 1",
            (pid,),
        ).fetchone()
        if last_chg:
            text += f"\n最新生效变更（{last_chg['created_at'][5:16]} · {last_chg['kind']}）：{last_chg['detail'].splitlines()[-1][:180]}"
        if p["parent_id"]:
            try:
                frozen = json.loads(p["frozen_files_json"] or "[]")
            except Exception:
                frozen = []
            if frozen:
                fl = "、".join(f"{f['path']}({f.get('size',0)}B, sha:{f.get('sha256','')[:8]})" for f in frozen[:6])
                text += f"\n待审冻结清单：{fl}"
        if task:
            text += f"\n本单 {task_id} · {task['title']} · {task['status']}\n范围：{task['scope_paths']}\n验收：{task['acceptance'] or '未指定'}"
        hand = conn.execute("SELECT summary FROM handoffs WHERE project_id=? AND member_id=? AND round_id=?", (pid, mid, p['current_round_id'])).fetchone()
        return {"goal":text, "handoff":hand[0] if hand else ""}
    finally:
        conn.close()


VALID_REVIEW_VERDICTS = ("通过", "需修改", "证据不足", "部分完成")
VALID_PUBLISH_VERDICTS = ("通过", "需修改", "证据不足")
VALID_DEPTH_TAGS = ("读了目录", "读了全文", "复算过", "部分引文缺失", "无权取得原文")
VERDICT_SEVERITY = {"通过": 0, "部分完成": 1, "需修改": 2, "证据不足": 2}


def create_review(
    project_id: str,
    task_id: str,
    brief: str,
    reviewer: str = "",
    reviewers: list[str] | None = None,
    review_mode: str = "single",
    frozen_files: list[str] | None = None,
    round_label: str = "",
):
    parent = get_project(project_id)
    if parent["parent_id"]:
        raise ValueError("请从科研群或基于父课题发起独立审核")
    if not parent["anchor_goal"]:
        raise ValueError("请先在顶部确认长期目标")

    rev_list: list[str] = []
    for r in (reviewers or ([reviewer] if reviewer else [])):
        rid = str(r or "").strip()
        if rid and rid not in rev_list:
            rev_list.append(rid)
    if not rev_list:
        raise ValueError("请至少选择一名独立审核员")
    for rid in rev_list:
        if rid in SPECIAL_SENDERS or rid == "all":
            raise ValueError("请选择具体的独立审核员")
        require_room({"parent_id": parent["id"]}, rid, active=True)

    mode = "blind_parallel" if (review_mode == "blind_parallel" or len(rev_list) >= 2) else "single"
    primary_lead = rev_list[0]
    pid = f"review-{time.time_ns()}"
    root = DATA_DIR / "reviews" / pid
    root.mkdir(parents=True)
    # Create isolated per-reviewer working subdirectories for blind parallel review!
    for rid in rev_list:
        (root / "reviewers" / slugify_id(rid, "rev")).mkdir(parents=True, exist_ok=True)

    ts = now_iso()
    brief_clean = (brief or "").strip()
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        task = conn.execute("SELECT title, artifacts, version_tag FROM tasks WHERE project_id=? AND id=?", (parent["id"], task_id)).fetchone()
        if task_id and not task:
            raise ValueError("关联任务不存在")
        # Build frozen file fingerprint manifest from explicit list or linked task artifacts
        raw_files = list(frozen_files or [])
        if not raw_files and task and task["artifacts"]:
            raw_files = parse_artifact_paths(task["artifacts"])
        frozen_meta = []
        for rel in raw_files[:20]:
            fp = file_fingerprint(parent["root_path"], rel)
            frozen_meta.append(fp if fp else {"path": rel, "size": 0, "sha256": "", "missing": True})

        rlabel = (round_label or "").strip()[:24] or (task["version_tag"] if task and task["version_tag"] else (parent.get("version_label") or ""))
        prefix_lbl = f"{rlabel} · " if rlabel else ""
        first_line = brief_clean.splitlines()[0][:28] if brief_clean else (task["title"][:28] if task else "新审核群")
        mode_tag = f"盲审{len(rev_list)}人" if mode == "blind_parallel" else "独立审核"
        name = f"{mode_tag} · {prefix_lbl}{task_id or '专项'} · {first_line}"
        mission_body = brief_clean or "（待 PI 入群补充具体审核方向、指定材料与验收要求）"
        mission = f"材料所在根目录：{parent['root_path']}\n{mission_body}"
        conn.execute(
            """
            INSERT INTO projects (
                id, name, root_path, current_lead, current_mission, anchor_goal,
                parent_id, source_task, review_mode, blind_revealed, frozen_files_json,
                review_round_label, review_reviewers_json, parent_anchor_snapshot, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                pid, name, str(root), primary_lead, mission, parent["anchor_goal"],
                parent["id"], task_id, mode, 0 if mode == "blind_parallel" else 1,
                json.dumps(frozen_meta, ensure_ascii=False), rlabel,
                json.dumps(rev_list, ensure_ascii=False), parent["anchor_goal"], ts, ts,
            ),
        )
        conn.execute(
            "INSERT INTO project_history(project_id,kind,detail,created_at) VALUES (?,?,?,?)",
            (parent["id"], "独立送审", f"{pid} · {mode_tag} · {rlabel} · {task_id} · {', '.join('@'+r for r in rev_list)}\n{mission_body}", ts),
        )
        conn.execute("COMMIT")
    finally:
        conn.close()
    sync_project_markdown(pid)
    return get_project(pid)


def sync_review_anchor(pid: str, action: str = "sync") -> dict[str, Any]:
    """QA-05: Let PI explicitly sync updated parent anchor_goal into an open review room or acknowledge snapshot."""
    rev = get_project(pid)
    if not rev.get("parent_id"):
        raise ValueError("仅独立审核群支持同步母项目长期目标")
    parent = get_project(rev["parent_id"])
    ts = now_iso()
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if action == "keep":
            conn.execute("UPDATE projects SET parent_anchor_snapshot=?, updated_at=? WHERE id=?", (parent["anchor_goal"], ts, rev["id"]))
            detail = "确认继续沿用本轮送审时的长期目标快照"
        else:
            conn.execute("UPDATE projects SET anchor_goal=?, parent_anchor_snapshot=?, updated_at=? WHERE id=?", (parent["anchor_goal"], parent["anchor_goal"], ts, rev["id"]))
            detail = f"已同步母项目最新长期目标：{parent['anchor_goal']}"
        conn.execute("INSERT INTO project_history(project_id,kind,detail,created_at) VALUES (?,?,?,?)", (rev["id"], "审核目标同步", detail, ts))
        conn.execute("COMMIT")
    finally:
        conn.close()
    return {"ok": True, "project": get_project(rev["id"])}


def submit_review_report(
    project_id: str,
    reviewer_id: str,
    verdict: str,
    body: str,
    checked_scope: str,
    unchecked_items: str,
    methods_used: str = "",
    sample_ratio: str = "",
    evidence_locations: str = "",
    depth_tags: list[str] | None = None,
    target_files: list[str] | None = None,
    target_label: str = "",
) -> dict[str, Any]:
    """QA-01 & QA-11: Formal structured review submission separated from archive/general chat receipts."""
    proj = get_project(project_id)
    if not proj.get("parent_id"):
        raise ValueError("仅独立审核群可提交正式审核报告")
    if proj.get("verdict"):
        raise ValueError("本轮审核已回传封存，请在新建立的复审轮次提交报告")
    require_room(proj, reviewer_id, active=True)
    m = get_member(reviewer_id)
    rid = m["id"] if m else reviewer_id.strip()
    v = (verdict or "").strip()
    if v not in VALID_REVIEW_VERDICTS:
        raise ValueError(f"verdict 必须是: {', '.join(VALID_REVIEW_VERDICTS)}")
    scope = (checked_scope or "").strip()
    unchecked = (unchecked_items or "").strip()
    content = (body or "").strip()
    if not content:
        raise ValueError("正式审核报告正文 body 不能为空")
    if not scope:
        raise ValueError("必须填写「已查范围 checked_scope」，明确说明核查了哪些章节、图表或数据")
    if not unchecked:
        raise ValueError("必须填写「未覆盖项与原因 unchecked_items」（如已全覆盖请显式写明「无遗漏必查项」）")
    dtags = [str(t).strip() for t in (depth_tags or []) if str(t).strip() in VALID_DEPTH_TAGS]
    if v == "通过" and dtags and set(dtags) <= {"读了目录", "无权取得原文"}:
        raise ValueError("仅「读了目录」或「无权取得原文」时不能给出「通过」结论，请标为「部分完成」或「证据不足」")

    parent = get_project(proj["parent_id"])
    try:
        frozen = json.loads(proj.get("frozen_files_json") or "[]")
    except Exception:
        frozen = []
    if target_files:
        file_meta = []
        for rel in target_files[:20]:
            fp = file_fingerprint(parent["root_path"], rel)
            file_meta.append(fp if fp else {"path": rel, "size": 0, "sha256": ""})
    else:
        file_meta = frozen

    tlabel = (target_label or "").strip() or (proj.get("review_round_label") or proj.get("source_task") or "本轮稿件")
    depth_line = " / ".join(dtags) if dtags else "未标注深度标签"
    header = (
        f"**[正式审核报告 · {v}]** 对象：{tlabel} ｜ 深度：{depth_line}\n"
        f"- **已查范围**：{scope}" + (f"（抽样：{sample_ratio}）" if sample_ratio else "") + "\n"
        f"- **未覆盖项与原因**：{unchecked}\n"
    )
    if methods_used:
        header += f"- **检查方法**：{methods_used.strip()}\n"
    if evidence_locations:
        header += f"- **原文定位**：{evidence_locations.strip()}\n"
    if file_meta:
        fl = "、".join(f"`{f['path']}` ({f.get('size',0)}B, sha:{f.get('sha256','')[:8]})" for f in file_meta[:5])
        header += f"- **核验稿件指纹**：{fl}\n"
    full_body = f"{header}\n{content}"

    # Post linked message_type='review' to PI (invisible to peer reviewers while blind_revealed=0!)
    msg = post_message(
        project_id=proj["id"],
        sender=rid,
        recipients=["user"],
        subject=f"[正式审核报告 · {v}] {tlabel}",
        body=full_body,
        task_id=proj.get("source_task") or "",
        message_type="review",
        skip_sync=True,
    )
    ts = now_iso()
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute(
            """
            INSERT INTO review_submissions (
                review_project_id, reviewer_id, message_id, target_label, target_files_json,
                verdict, methods_used, checked_scope, sample_ratio, evidence_locations,
                unchecked_items, depth_tags_json, body, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                proj["id"], rid, int(msg["message_id"]), tlabel, json.dumps(file_meta, ensure_ascii=False),
                v, (methods_used or "").strip(), scope, (sample_ratio or "").strip(),
                (evidence_locations or "").strip(), unchecked, json.dumps(dtags, ensure_ascii=False),
                content, ts,
            ),
        )
        sid = int(cur.lastrowid)
        conn.execute("COMMIT")
    finally:
        conn.close()
    sync_project_markdown(proj["id"])
    return {
        "ok": True,
        "submission_id": sid,
        "message_id": int(msg["message_id"]),
        "review_project_id": proj["id"],
        "reviewer_id": rid,
        "verdict": v,
        "target_label": tlabel,
        "target_files": file_meta,
    }


def list_review_submissions(project_id: str, viewer_id: str = "") -> dict[str, Any]:
    proj = get_project(project_id)
    blind = is_blind_active(proj) and viewer_id not in ("", "user", "system")
    conn = get_conn()
    try:
        if blind:
            rows = conn.execute(
                "SELECT * FROM review_submissions WHERE review_project_id=? AND reviewer_id=? ORDER BY id DESC",
                (proj["id"], viewer_id),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM review_submissions WHERE review_project_id=? ORDER BY id DESC",
                (proj["id"],),
            ).fetchall()
        hist = [
            dict(h) for h in conn.execute(
                "SELECT * FROM review_verdict_history WHERE review_project_id=? ORDER BY id DESC",
                (proj["id"],),
            ).fetchall()
        ]
    finally:
        conn.close()

    subs = []
    for r in rows:
        d = dict(r)
        try:
            d["target_files"] = json.loads(d.pop("target_files_json", "[]") or "[]")
        except Exception:
            d["target_files"] = []
        try:
            d["depth_tags"] = json.loads(d.pop("depth_tags_json", "[]") or "[]")
        except Exception:
            d["depth_tags"] = []
        subs.append(d)

    try:
        assigned = json.loads(proj.get("review_reviewers_json") or "[]")
    except Exception:
        assigned = []
    if not assigned and proj.get("current_lead"):
        assigned = [proj["current_lead"]]
    submitted_by = {s["reviewer_id"] for s in subs}
    verdict = str(proj.get("verdict") or "")
    legacy_unverified = bool(proj.get("parent_id") and verdict == "通过" and len(subs) == 0 and len(hist) == 0)
    return {
        "review_project_id": proj["id"],
        "review_mode": proj.get("review_mode") or "single",
        "blind_revealed": bool(int(proj.get("blind_revealed") or 0)) or (proj.get("review_mode") != "blind_parallel"),
        "assigned_reviewers": assigned,
        "submitted_reviewers": sorted(submitted_by),
        "submissions": subs,
        "verdict_history": hist,
        "legacy_unverified_verdict": legacy_unverified,
        "legacy_verdict_note": (
            "该历史“通过”结论缺少正式审稿提交或裁定留痕，仅供核查参考，平台未自动修改或删除原记录。"
            if legacy_unverified
            else ""
        ),
    }


def reveal_blind_review(project_id: str) -> dict[str, Any]:
    proj = get_project(project_id)
    if not proj.get("parent_id"):
        raise ValueError("仅独立审核群支持揭盲")
    ts = now_iso()
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("UPDATE projects SET blind_revealed=1, updated_at=? WHERE id=?", (ts, proj["id"]))
        conn.execute("INSERT INTO project_history(project_id,kind,detail,created_at) VALUES (?,?,?,?)", (proj["id"], "盲审揭盲", "PI 已揭盲，现可并排对比各审稿员报告并选择回传", ts))
        conn.execute("COMMIT")
    finally:
        conn.close()
    sync_project_markdown(proj["id"])
    return list_review_submissions(proj["id"], viewer_id="user")


def publish_review(pid: str, message_id: int = 0, verdict: str = "", submission_ids: list[int] | None = None, override_reason: str = ""):
    p = get_project(pid)
    if not p["parent_id"] or verdict not in VALID_PUBLISH_VERDICTS:
        raise ValueError("请在独立审核群选择有效结论（通过 / 需修改 / 证据不足）")
    ts = now_iso()
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if p["verdict"]:
            raise ValueError("此轮审核已回传，复审请重新送审（如需修正历史结论请使用「追加结论更正」）")

        chosen_subs: list[sqlite3.Row] = []
        ids = [int(x) for x in (submission_ids or []) if int(x) > 0]
        if ids:
            ph = ",".join("?" for _ in ids)
            chosen_subs = conn.execute(
                f"SELECT * FROM review_submissions WHERE review_project_id=? AND id IN ({ph}) ORDER BY id ASC",
                (pid, *ids),
            ).fetchall()
            if len(chosen_subs) != len(set(ids)):
                raise ValueError("所选正式审核报告不存在或不属于本审核群")
        elif message_id:
            # Strict QA-01 guard: message_id MUST be backed by a formal review_submissions row
            # (or a legacy message_type='review' report with non-receipt content; plain 'note' archive receipts are REJECTED!)
            sub_row = conn.execute(
                "SELECT * FROM review_submissions WHERE review_project_id=? AND message_id=?",
                (pid, int(message_id)),
            ).fetchone()
            if sub_row:
                chosen_subs = [sub_row]
            else:
                msg = conn.execute("SELECT * FROM messages WHERE project_id=? AND id=?", (pid, int(message_id))).fetchone()
                if not msg or msg["sender"] in SPECIAL_SENDERS or msg["message_type"] != "review":
                    raise ValueError("仅允许回传通过 submit_review_report 提交的正式审核报告（归档回执与普通群聊消息不可作为稿件结论回传）")
                # Even for legacy message_type='review', reject short archive receipts
                if re.search(r"(?:已归档|归档完成|已落盘|回执)", f"{msg['subject']} {msg['body'][:80]}") and len(msg["body"]) < 300:
                    raise ValueError("该消息疑似归档回执而非正式评审报告，请先由审稿员提交正式报告")
                chosen_subs = [{
                    "id": 0, "reviewer_id": msg["sender"], "message_id": int(msg["id"]),
                    "verdict": "需修改" if re.search(r"(?:大修|Major Revision|需修改|拒绝|Reject)", msg["body"], re.I) else verdict,
                    "checked_scope": "（历史兼容报告）", "unchecked_items": "见正文",
                    "target_label": p["review_round_label"] or p["source_task"] or "本轮稿件",
                    "target_files_json": p["frozen_files_json"] or "[]",
                    "body": msg["body"],
                }]
        else:
            raise ValueError("请至少选择一份正式审核报告")

        # Override guard: if PI chooses a more favorable verdict than ANY selected report, require override_reason!
        chosen_sev = VERDICT_SEVERITY.get(verdict, 1)
        conflicting = [s for s in chosen_subs if VERDICT_SEVERITY.get(s["verdict"], 1) > chosen_sev]
        oreason = (override_reason or "").strip()
        if conflicting and not oreason:
            c_txt = "、".join(f"@{s['reviewer_id']}({s['verdict']})" for s in conflicting)
            raise ValueError(f"所选正式报告含更严格意见（{c_txt}），以「{verdict}」覆盖必须填写覆写理由")

        # Reveal blind room automatically on publish & seal verdict atomically
        if not conn.execute(
            "UPDATE projects SET verdict=?, blind_revealed=1, updated_at=? WHERE id=? AND verdict=''",
            (verdict, ts, pid),
        ).rowcount:
            raise ValueError("此轮审核已回传，复审请重新送审")

        real_sub_ids = [int(s["id"]) for s in chosen_subs if int(s["id"]) > 0]
        if real_sub_ids:
            ph = ",".join("?" for _ in real_sub_ids)
            conn.execute(f"UPDATE review_submissions SET published_at=? WHERE id IN ({ph})", (ts, *real_sub_ids))

        conn.execute(
            """
            INSERT INTO review_verdict_history (review_project_id, action, verdict, prev_verdict, submission_ids_json, reason, actor, created_at)
            VALUES (?, ?, ?, '', ?, ?, 'user', ?)
            """,
            (pid, "override" if conflicting else "publish", verdict, json.dumps(real_sub_ids), oreason, ts),
        )

        # Build crisp consolidated summary preserving consensus, disagreements, fingerprints, and unchecked items
        rlabel = p["review_round_label"] or p["source_task"] or "专项"
        subject = f"独立审核 · {rlabel} · {verdict}（汇总 {len(chosen_subs)} 份报告）"
        verdict_set = {s["verdict"] for s in chosen_subs}
        lines = [
            f"**综合结论**：`{verdict}` ｜ **审核轮次**：`{rlabel}` ｜ **已收正式报告**：{len(chosen_subs)} 份",
        ]
        if len(verdict_set) > 1:
            lines.append("- **审稿分歧**：" + "；".join(f"@{s['reviewer_id']} → `{s['verdict']}`" for s in chosen_subs))
        if conflicting:
            lines.append(f"- **PI 结论覆写说明**：原报告含更严格结论，PI 决定以「{verdict}」回传；理由：{oreason}")
        lines.append("")
        for idx, s in enumerate(chosen_subs, start=1):
            lines.append(f"### 报告 {idx} · @{s['reviewer_id']}（判定：`{s['verdict']}` · 消息 #{s['message_id']}）")
            lines.append(f"- **已查范围**：{s['checked_scope']}")
            lines.append(f"- **未覆盖项**：{s['unchecked_items']}")
            lines.append("")
            lines.append(str(s["body"])[:3000])
            lines.append("")

        conn.execute(
            """
            INSERT INTO messages (project_id, sender, recipient, recipients_json, subject, body, task_id, message_type, intent, created_at)
            VALUES (?, 'system', 'all', '["all"]', ?, ?, ?, 'review', 'fyi', ?)
            """,
            (p["parent_id"], subject, "\n".join(lines).strip(), p["source_task"], ts),
        )
        conn.execute(
            "INSERT INTO project_history(project_id,kind,detail,created_at) VALUES (?,?,?,?)",
            (p["parent_id"], "回传审核", f"{pid} subs={real_sub_ids} {subject}" + (f" [覆写:{oreason}]" if oreason else ""), ts),
        )
        # Update linked source_task deliverable_stage honestly
        if p["source_task"]:
            new_stg = "independent_reviewed" if verdict == "通过" else "author_submitted"
            conn.execute(
                "UPDATE tasks SET deliverable_stage=?, updated_at=? WHERE project_id=? AND id=?",
                (new_stg, ts, p["parent_id"], p["source_task"]),
            )
        conn.execute("COMMIT")
    finally:
        conn.close()
    sync_project_markdown(p["parent_id"])
    sync_project_markdown(pid)
    return {"ok": True, "project_id": p["parent_id"], "published_count": len(chosen_subs), "verdict": verdict}


def clarify_review_verdict(pid: str, new_verdict: str, reason: str) -> dict[str, Any]:
    """QA-01: Append an immutable verdict correction/clarification without deleting historical #188."""
    p = get_project(pid)
    if not p["parent_id"] or not p["verdict"]:
        raise ValueError("仅已回传的独立审核群可追加结论更正")
    if new_verdict not in VALID_PUBLISH_VERDICTS:
        raise ValueError("更正结论必须是 通过 / 需修改 / 证据不足")
    rsn = (reason or "").strip()
    if not rsn:
        raise ValueError("追加更正必须填写明确理由")
    ts = now_iso()
    old_v = p["verdict"]
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("UPDATE projects SET verdict=?, updated_at=? WHERE id=?", (new_verdict, ts, pid))
        conn.execute(
            """
            INSERT INTO review_verdict_history (review_project_id, action, verdict, prev_verdict, submission_ids_json, reason, actor, created_at)
            VALUES (?, 'clarify', ?, ?, '[]', ?, 'user', ?)
            """,
            (pid, new_verdict, old_v, rsn, ts),
        )
        subj = f"[审核结论更正] {p['source_task'] or '专项'}：{old_v} → {new_verdict}"
        body = f"PI 对历史审核回传 `{p['name']}` 追加了更正记录（保留原记录不删除）：\n- **原标注**：`{old_v}`\n- **更正为**：`{new_verdict}`\n- **说明**：{rsn}"
        conn.execute(
            """
            INSERT INTO messages (project_id, sender, recipient, recipients_json, subject, body, task_id, message_type, intent, created_at)
            VALUES (?, 'system', 'all', '["all"]', ?, ?, ?, 'review', 'fyi', ?)
            """,
            (p["parent_id"], subj, body, p["source_task"], ts),
        )
        conn.execute("INSERT INTO project_history(project_id,kind,detail,created_at) VALUES (?,?,?,?)", (p["parent_id"], "更正审核结论", f"{pid}: {old_v}->{new_verdict} ({rsn})", ts))
        conn.execute("COMMIT")
    finally:
        conn.close()
    sync_project_markdown(p["parent_id"])
    return {"ok": True, "project_id": p["parent_id"], "prev_verdict": old_v, "verdict": new_verdict}


# ---------------------------------------------------------------------------
# Restart Recovery Manifest (QA-07) & Browser Handoff Verification (QA-17)
# ---------------------------------------------------------------------------

def record_recovery_items(items: list[dict[str, Any]]) -> int:
    if not items:
        return 0
    ts = now_iso()
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        for it in items:
            conn.execute(
                """
                INSERT INTO recovery_items (
                    project_id, job_id, member_id, role, task_id, trigger_msg_id,
                    prev_status, last_activity, produced_files_json, already_delivered,
                    prompt, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                """,
                (
                    it["project_id"], int(it["job_id"]), it["member_id"], it.get("role") or "mention",
                    it.get("task_id") or "", int(it.get("trigger_msg_id") or 0),
                    it.get("prev_status") or "", (it.get("last_activity") or "")[:200],
                    json.dumps(it.get("produced_files") or [], ensure_ascii=False),
                    1 if it.get("already_delivered") else 0,
                    it.get("prompt") or "", ts,
                ),
            )
        conn.execute("COMMIT")
        return len(items)
    finally:
        conn.close()


def list_recovery_items(project_id: str = "", status: str = "pending") -> list[dict[str, Any]]:
    conn = get_conn()
    try:
        if project_id:
            rows = conn.execute(
                "SELECT * FROM recovery_items WHERE project_id=? AND status=? ORDER BY id DESC LIMIT 30",
                (project_id, status),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM recovery_items WHERE status=? ORDER BY id DESC LIMIT 30",
                (status,),
            ).fetchall()
    finally:
        conn.close()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["produced_files"] = json.loads(d.pop("produced_files_json", "[]") or "[]")
        except Exception:
            d["produced_files"] = []
        d["already_delivered"] = bool(d.get("already_delivered"))
        out.append(d)
    return out


def mark_recovery_item(item_id: int, status: str) -> dict[str, Any]:
    ts = now_iso()
    conn = get_conn()
    try:
        conn.execute("UPDATE recovery_items SET status=?, resolved_at=? WHERE id=?", (status, ts, int(item_id)))
    finally:
        conn.close()
    return {"ok": True, "id": int(item_id), "status": status}


def record_handoff_verification(
    project_id: str,
    question_msg_id: int,
    member_id: str,
    task_id: str = "",
    target_url: str = "",
    tab_id: str = "",
    note: str = "",
) -> dict[str, Any]:
    ts = now_iso()
    conn = get_conn()
    try:
        cur = conn.execute(
            """
            INSERT INTO handoff_verifications (
                project_id, question_msg_id, member_id, task_id, target_url, tab_id,
                state, note, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'waiting_human', ?, ?, ?)
            """,
            (project_id, int(question_msg_id), member_id, task_id, target_url, tab_id, note[:300], ts, ts),
        )
        hid = int(cur.lastrowid)
    finally:
        conn.close()
    return {"ok": True, "id": hid, "state": "waiting_human"}


def update_handoff_state(
    project_id: str,
    state: str,
    question_msg_id: int = 0,
    member_id: str = "",
    downloaded_file: str = "",
    sha256: str = "",
    note: str = "",
) -> None:
    if state not in ("waiting_human", "answered", "resumed", "downloaded", "still_restricted"):
        return
    ts = now_iso()
    conn = get_conn()
    try:
        if question_msg_id:
            row = conn.execute("SELECT id FROM handoff_verifications WHERE question_msg_id=? ORDER BY id DESC LIMIT 1", (int(question_msg_id),)).fetchone()
        else:
            row = conn.execute(
                "SELECT id FROM handoff_verifications WHERE project_id=? AND member_id=? AND state IN ('waiting_human','answered','resumed','still_restricted') ORDER BY id DESC LIMIT 1",
                (project_id, member_id),
            ).fetchone()
        if row:
            conn.execute(
                """
                UPDATE handoff_verifications
                SET state=?, downloaded_file=COALESCE(NULLIF(?, ''), downloaded_file),
                    sha256=COALESCE(NULLIF(?, ''), sha256), note=COALESCE(NULLIF(?, ''), note), updated_at=?
                WHERE id=?
                """,
                (state, downloaded_file, sha256, note[:300], ts, int(row["id"])),
            )
    finally:
        conn.close()


def list_handoff_verifications(project_id: str, limit: int = 12) -> list[dict[str, Any]]:
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM handoff_verifications WHERE project_id=? ORDER BY id DESC LIMIT ?",
            (project_id, max(1, min(int(limit), 50))),
        ).fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# 3-Layer Critical Methodology Playbook (Shared distilled rules + Archive)
# ---------------------------------------------------------------------------

VALID_PLAYBOOK_TRACKS = ("common", "research", "review")
VALID_PLAYBOOK_STATUSES = ("pending", "active", "archived")
PLAYBOOK_MAX_ACTIVE_PER_TRACK = 15
PLAYBOOK_PROMPT_CHAR_BUDGET = 2800
PLAYBOOK_DIR = DATA_DIR / "playbook"


def _seed_default_playbook(conn: sqlite3.Connection) -> None:
    ts = now_iso()
    seeds = [
        (
            "common",
            "引用数字与单位必回核原文",
            "写入综述、结论或评审报告的定量指标（数值、单位、频段、条件）须核对一手原文或表头，不得仅凭摘要或二手转述抄录。",
            "若是探索性头脑风暴或定性量级估算，只需标注“量级估算/未核原表”，避免过度考据阻塞思路。",
            "核查,数据,引用",
            "builtin",
            "通用核查准则",
            3,
        ),
        (
            "common",
            "跨项目经验仅作假设检验起点",
            "历史项目提炼的方法只提供检查清单与避坑线索；进入新课题时先对照当前证据验证前提是否成立，发现反例即提出修订或归档。",
            "物理尺度、频率范围、评价标准或目标函数发生改变时，旧经验可能完全失效，切忌直接套用。",
            "批判思维,迁移",
            "kairoden-lab",
            "v6.1 设计准则",
            1,
        ),
        (
            "research",
            "多库文献去重须双键核对",
            "合并多数据库检索结果时，同时按规范化 DOI 与（题名+首作者+年份）核对去重，并单独记录筛选排除理由，保证总数可复现。",
            "早期预印本与期刊正式版可能同题不同 DOI，若要保留版本演变线索，应标注关联关系而非盲删。",
            "文献调研,去重",
            "builtin",
            "文献核查准则",
            2,
        ),
        (
            "research",
            "空载、带载与边界条件不可混比",
            "对比不同研究或仿真算例的性能指标前，先对齐关键边界（空载/带载、近场/远场、极化、测试体积与容差定义），未对齐时先列差异再比较。",
            "当公开文献未披露完整边界条件时，不应强行补全假设；应显式标记“条件缺失，不可直接横比”。",
            "仿真,实验对比",
            "builtin",
            "实验对比准则",
            2,
        ),
        (
            "review",
            "独立审核与作者自评物理隔离",
            "审稿只依据委托范围、指定原始材料与独立核验结果；不继承作者讨论过程与自查口径，按严重性列出位置、证据、影响、修改建议与复核法。",
            "遇到需理解设计取舍背景的专项咨询时，应由 PI 决定补充哪些冻结背景，而非直接挂载全部过程群聊。",
            "审核,独立性",
            "builtin",
            "独立审核准则",
            3,
        ),
    ]
    conn.executemany(
        """
        INSERT INTO playbook_items (
            track, title, rule, when_to_question, tags, source_project, source_ref,
            evidence_count, version, status, created_by, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, 'active', 'system', ?, ?)
        """,
        [(*s, ts, ts) for s in seeds],
    )


def _row_to_playbook(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "track": row["track"],
        "title": row["title"],
        "rule": row["rule"],
        "when_to_question": row["when_to_question"] or "",
        "tags": row["tags"] or "",
        "source_project": row["source_project"] or "",
        "source_ref": row["source_ref"] or "",
        "evidence_count": int(row["evidence_count"] or 1),
        "version": int(row["version"] or 1),
        "status": row["status"],
        "created_by": row["created_by"] or "user",
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _snapshot_playbook_item(conn: sqlite3.Connection, row: sqlite3.Row, reason: str, changed_by: str) -> None:
    snap = _row_to_playbook(row)
    conn.execute(
        """
        INSERT INTO playbook_history (item_id, version, snapshot_json, reason, changed_by, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (snap["id"], snap["version"], json.dumps(snap, ensure_ascii=False), (reason or "").strip()[:300], changed_by or "user", now_iso()),
    )


def list_playbook(
    track: str = "",
    status: str = "",
    include_archive: bool = False,
    query: str = "",
    limit: int = 80,
) -> dict[str, Any]:
    tr = (track or "").strip().lower()
    st = (status or "").strip().lower()
    q = (query or "").strip().lower()
    conn = get_conn()
    try:
        rows = conn.execute("SELECT * FROM playbook_items ORDER BY status='pending' DESC, evidence_count DESC, updated_at DESC, id DESC").fetchall()
        hist_rows = conn.execute("SELECT * FROM playbook_history ORDER BY id DESC LIMIT 120").fetchall() if include_archive else []
    finally:
        conn.close()

    all_items = [_row_to_playbook(r) for r in rows]
    active_items = [x for x in all_items if x["status"] == "active"]
    # QA-15: Attach related existing active rules to pending candidates so PI can compare before approving!
    for it in all_items:
        if it["status"] == "pending":
            words = set(re.findall(r"[\u4e00-\u9fff]{2,}|[A-Za-z0-9_-]{3,}", f"{it['title']} {it['tags']} {it['rule']}"))
            rel_matches = []
            for act in active_items:
                if act["track"] != it["track"] and act["track"] != "common":
                    continue
                awords = set(re.findall(r"[\u4e00-\u9fff]{2,}|[A-Za-z0-9_-]{3,}", f"{act['title']} {act['tags']} {act['rule']}"))
                overlap = words & awords
                if overlap:
                    rel_matches.append({"id": act["id"], "title": act["title"], "rule": act["rule"][:120], "overlap": sorted(overlap)[:4]})
            rel_matches.sort(key=lambda x: len(x["overlap"]), reverse=True)
            it["related_active"] = rel_matches[:2]
    stats = {
        "active_by_track": {t: sum(1 for x in all_items if x["status"] == "active" and x["track"] == t) for t in VALID_PLAYBOOK_TRACKS},
        "max_per_track": PLAYBOOK_MAX_ACTIVE_PER_TRACK,
        "pending_count": sum(1 for x in all_items if x["status"] == "pending"),
        "archived_count": sum(1 for x in all_items if x["status"] == "archived"),
        "active_total": sum(1 for x in all_items if x["status"] == "active"),
    }

    filtered = []
    for it in all_items:
        if tr and tr != "all" and it["track"] != tr:
            continue
        if st:
            if it["status"] != st:
                continue
        elif not include_archive and it["status"] == "archived":
            continue
        if q and q not in f"{it['title']} {it['rule']} {it['when_to_question']} {it['tags']}".lower():
            continue
        filtered.append(it)
    filtered = filtered[: max(1, min(int(limit or 80), 200))]

    history = []
    for h in hist_rows:
        try:
            snap = json.loads(h["snapshot_json"] or "{}")
        except Exception:
            snap = {}
        history.append({
            "id": int(h["id"]),
            "item_id": int(h["item_id"]),
            "version": int(h["version"]),
            "title": snap.get("title", ""),
            "track": snap.get("track", ""),
            "rule": snap.get("rule", ""),
            "when_to_question": snap.get("when_to_question", ""),
            "reason": h["reason"],
            "changed_by": h["changed_by"],
            "created_at": h["created_at"],
        })
    return {"items": filtered, "stats": stats, "history": history}


def upsert_playbook_item(payload: dict[str, Any], actor: str = "user") -> dict[str, Any]:
    title = str(payload.get("title") or "").strip()[:80]
    rule = str(payload.get("rule") or "").strip()[:480]
    when_q = str(payload.get("when_to_question") or "").strip()[:320]
    if not title or not rule:
        raise ValueError("方法论标题与核心要点不能为空")
    track = str(payload.get("track") or "common").strip().lower()
    if track not in VALID_PLAYBOOK_TRACKS:
        raise ValueError(f"track 必须是: {', '.join(VALID_PLAYBOOK_TRACKS)}")
    tags = str(payload.get("tags") or "").strip()[:120]
    src_proj = str(payload.get("source_project") or "").strip()[:60]
    src_ref = str(payload.get("source_ref") or "").strip()[:120]
    reason = str(payload.get("reason") or "").strip()[:300]
    item_id = int(payload.get("id") or payload.get("supersedes_id") or 0)
    want_status = str(payload.get("status") or ("active" if actor == "user" else "pending")).strip().lower()
    if want_status not in VALID_PLAYBOOK_STATUSES:
        want_status = "pending"
    # Non-PI proposals always enter as pending for lightweight PI approval (prevents noisy pollution).
    if actor != "user" and want_status == "active":
        want_status = "pending"
    ts = now_iso()

    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if want_status == "active":
            cur_cnt = conn.execute(
                "SELECT COUNT(*) AS c FROM playbook_items WHERE status='active' AND track=? AND id<>?",
                (track, item_id),
            ).fetchone()["c"]
            if cur_cnt >= PLAYBOOK_MAX_ACTIVE_PER_TRACK:
                raise ValueError(f"「{track}」赛道已满 {PLAYBOOK_MAX_ACTIVE_PER_TRACK} 条活跃方法论，请先归档或合并旧条目以保持记忆精炼")

        if item_id > 0 and actor == "user":
            old = conn.execute("SELECT * FROM playbook_items WHERE id=?", (item_id,)).fetchone()
            if not old:
                raise ValueError(f"未找到方法论条目 #{item_id}")
            _snapshot_playbook_item(conn, old, reason or "PI 修订，旧版自动归档", actor)
            new_ver = int(old["version"] or 1) + 1
            ev_cnt = max(int(old["evidence_count"] or 1), int(payload.get("evidence_count") or old["evidence_count"] or 1))
            conn.execute(
                """
                UPDATE playbook_items SET track=?, title=?, rule=?, when_to_question=?, tags=?,
                  source_project=?, source_ref=?, evidence_count=?, version=?, status=?, updated_at=?
                WHERE id=?
                """,
                (track, title, rule, when_q, tags, src_proj or old["source_project"], src_ref or old["source_ref"], ev_cnt, new_ver, want_status, ts, item_id),
            )
            saved = _row_to_playbook(conn.execute("SELECT * FROM playbook_items WHERE id=?", (item_id,)).fetchone())
        else:
            if item_id > 0 and actor != "user":
                # Agent proposes a revision targeting existing item #item_id
                src_ref = f"修订建议 #{item_id}" + (f" · {src_ref}" if src_ref else "")
                if reason:
                    when_q = (when_q + f"（修订依据：{reason}）").strip()[:320]
            cur = conn.execute(
                """
                INSERT INTO playbook_items (
                    track, title, rule, when_to_question, tags, source_project, source_ref,
                    evidence_count, version, status, created_by, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)
                """,
                (track, title, rule, when_q, tags, src_proj, src_ref, max(1, int(payload.get("evidence_count") or 1)), want_status, actor, ts, ts),
            )
            saved = _row_to_playbook(conn.execute("SELECT * FROM playbook_items WHERE id=?", (int(cur.lastrowid),)).fetchone())
        conn.execute("COMMIT")
    finally:
        conn.close()
    sync_playbook_markdown()
    return {"ok": True, "item": saved}


def set_playbook_status(item_id: int, new_status: str, reason: str = "", actor: str = "user") -> dict[str, Any]:
    st = (new_status or "").strip().lower()
    if st not in VALID_PLAYBOOK_STATUSES:
        raise ValueError(f"status 必须是: {', '.join(VALID_PLAYBOOK_STATUSES)}")
    ts = now_iso()
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        old = conn.execute("SELECT * FROM playbook_items WHERE id=?", (int(item_id),)).fetchone()
        if not old:
            raise ValueError(f"未找到方法论条目 #{item_id}")
        if st == "active" and old["status"] != "active":
            cur_cnt = conn.execute(
                "SELECT COUNT(*) AS c FROM playbook_items WHERE status='active' AND track=?",
                (old["track"],),
            ).fetchone()["c"]
            if cur_cnt >= PLAYBOOK_MAX_ACTIVE_PER_TRACK:
                raise ValueError(f"「{old['track']}」赛道已满 {PLAYBOOK_MAX_ACTIVE_PER_TRACK} 条活跃方法论，请先归档旧条目再启用")
        if old["status"] == "active" and st == "archived":
            _snapshot_playbook_item(conn, old, reason or "移入历史归档", actor)
        conn.execute(
            "UPDATE playbook_items SET status=?, updated_at=? WHERE id=?",
            (st, ts, int(item_id)),
        )
        saved = _row_to_playbook(conn.execute("SELECT * FROM playbook_items WHERE id=?", (int(item_id),)).fetchone())
        conn.execute("COMMIT")
    finally:
        conn.close()
    sync_playbook_markdown()
    return {"ok": True, "item": saved}


def delete_playbook_item(item_id: int) -> dict[str, Any]:
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        old = conn.execute("SELECT * FROM playbook_items WHERE id=?", (int(item_id),)).fetchone()
        if not old:
            raise ValueError(f"未找到方法论条目 #{item_id}")
        _snapshot_playbook_item(conn, old, "删除前自动备份", "user")
        conn.execute("DELETE FROM playbook_items WHERE id=?", (int(item_id),))
        conn.execute("COMMIT")
    finally:
        conn.close()
    sync_playbook_markdown()
    return {"ok": True, "deleted_id": int(item_id)}


def playbook_prompt_block(room: str) -> str:
    """Return ultra-compact, critically framed active methodology block for daily prompts."""
    allowed_tracks = ("review", "common") if room == "review" else ("research", "common")
    conn = get_conn()
    try:
        placeholders = ",".join("?" for _ in allowed_tracks)
        rows = conn.execute(
            f"SELECT * FROM playbook_items WHERE status='active' AND track IN ({placeholders}) "
            "ORDER BY evidence_count DESC, updated_at DESC, id ASC LIMIT 12",
            allowed_tracks,
        ).fetchall()
    finally:
        conn.close()
    if not rows:
        return ""
    header = (
        "【跨项目共享方法论（非教条·批判参考）】\n"
        "以下经验提炼自过往实践，仅作检查线索与假设起点；面对当前任务须用一手证据独立验证适用边界，"
        "遇反例请勿生搬硬套，可调 `propose_method` 提议修订或淘汰（旧版将自动归档）："
    )
    lines = [header]
    used = len(header)
    for r in rows:
        tr_lbl = {"common": "通用", "research": "科研", "review": "审核"}.get(r["track"], r["track"])
        crit = f"（慎用/核验：{r['when_to_question']}）" if (r["when_to_question"] or "").strip() else ""
        ln = f"- [{tr_lbl}|#{r['id']} v{r['version']}] **{r['title']}**：{r['rule']}{crit}"
        if used + len(ln) + 1 > PLAYBOOK_PROMPT_CHAR_BUDGET:
            break
        lines.append(ln)
        used += len(ln) + 1
    return "\n".join(lines)


def search_past_projects(query: str, exclude_project_ids: set[str] | None = None, limit: int = 8) -> dict[str, Any]:
    """Explicit on-demand cross-project read-only lookup (never auto-injected into daily prompts).
    QA-04: STRICTLY excludes all unpublished review rooms and all unrevealed blind rooms!"""
    q = (query or "").strip().lower()
    if not q:
        raise ValueError("请提供检索关键词 query")
    excludes = {x for x in (exclude_project_ids or set()) if x}
    lim = max(1, min(int(limit or 8), 20))
    conn = get_conn()
    try:
        proj_map = {r["id"]: dict(r) for r in conn.execute("SELECT id, name, parent_id, verdict, review_mode, blind_revealed FROM projects").fetchall()}
        for pid_k, p_obj in proj_map.items():
            # Never leak unpublished review rooms or unrevealed blind reviews across rooms!
            if p_obj.get("parent_id") and (not (p_obj.get("verdict") or "").strip() or is_blind_active(p_obj)):
                excludes.add(pid_k)
        hits: list[dict[str, Any]] = []
        for r in conn.execute("SELECT project_id, id, title, decision, rationale, created_at FROM decisions ORDER BY created_at DESC LIMIT 200").fetchall():
            if r["project_id"] in excludes:
                continue
            blob = f"{r['title']} {r['decision']} {r['rationale']}".lower()
            if q in blob:
                hits.append({
                    "kind": "decision",
                    "project_id": r["project_id"],
                    "project_name": proj_map.get(r["project_id"], {}).get("name", r["project_id"]),
                    "ref": r["id"],
                    "title": r["title"],
                    "excerpt": (r["decision"] or "")[:240],
                    "created_at": r["created_at"],
                })
        for r in conn.execute("SELECT project_id, id, member_id, task_id, summary, verified_facts, created_at FROM worklog ORDER BY id DESC LIMIT 200").fetchall():
            if r["project_id"] in excludes:
                continue
            blob = f"{r['summary']} {r['verified_facts']} {r['task_id']}".lower()
            if q in blob:
                hits.append({
                    "kind": "worklog",
                    "project_id": r["project_id"],
                    "project_name": proj_map.get(r["project_id"], {}).get("name", r["project_id"]),
                    "ref": f"#{r['id']} {r['task_id']}".strip(),
                    "title": f"{r['member_id']} 工作记录",
                    "excerpt": f"{r['summary'][:180]}" + (f" ｜ 核实：{r['verified_facts'][:120]}" if r["verified_facts"] else ""),
                    "created_at": r["created_at"],
                })
    finally:
        conn.close()
    hits.sort(key=lambda x: x["created_at"], reverse=True)
    return {"ok": True, "query": query, "count": min(len(hits), lim), "hits": hits[:lim],
            "note": "跨项目历史仅供按需参照（已自动屏蔽未回传审核群与未揭盲盲审记录），当前项目仍须独立核验一手证据。"}


def sync_playbook_markdown() -> None:
    try:
        pb_dir = DATA_DIR / "playbook"
        pb_dir.mkdir(parents=True, exist_ok=True)
        data = list_playbook(include_archive=True, limit=200)
        ts = now_iso()
        act_lines = [
            f"---\ntitle: Kairoden Lab 共享方法论（活跃精炼版）\nupdated: {ts}\nauto_generated: true\n---\n",
            "# 共享精炼方法论（Playbook Active）\n",
            "> 本表跨项目共享，仅保留可迁移方法与批判边界；旧版自动移入 `PLAYBOOK_ARCHIVE.md`。\n",
        ]
        for it in data["items"]:
            if it["status"] != "active":
                continue
            tr_lbl = {"common": "通用", "research": "科研", "review": "审核"}.get(it["track"], it["track"])
            act_lines.append(f"## #{it['id']} [{tr_lbl}] {it['title']}（v{it['version']} · 证据 {it['evidence_count']}）")
            act_lines.append(f"- **方法要点**：{it['rule']}")
            if it["when_to_question"]:
                act_lines.append(f"- **批判边界（何时勿照搬）**：{it['when_to_question']}")
            act_lines.append("")
        atomic_write_text(pb_dir / "PLAYBOOK_ACTIVE.md", "\n".join(act_lines) + "\n")

        arc_lines = [
            f"---\ntitle: Kairoden Lab 共享方法论（历史归档）\nupdated: {ts}\nauto_generated: true\n---\n",
            "# 历史方法论归档（Playbook Archive）\n",
            "> 本档案**不注入日常提示词**，仅在必要复盘或显式查阅时调取。\n",
        ]
        for it in data["items"]:
            if it["status"] == "archived":
                arc_lines.append(f"- [已归档 #{it['id']} v{it['version']}] **{it['title']}**：{it['rule']}（批判边界：{it['when_to_question']}）")
        if data["history"]:
            arc_lines.append("\n## 版本修订快照\n")
            for h in data["history"]:
                arc_lines.append(f"- `{h['created_at']}` 条目 #{h['item_id']} v{h['version']} **{h['title']}** — {h['reason']}（by `{h['changed_by']}`）")
        atomic_write_text(pb_dir / "PLAYBOOK_ARCHIVE.md", "\n".join(arc_lines) + "\n")
    except Exception:
        pass


def merge_playbook_items(
    target_id: int,
    source_id: int,
    title: str,
    rule: str,
    when_to_question: str = "",
    tags: str = "",
    reason: str = "",
    actor: str = "user",
) -> dict[str, Any]:
    """Atomically merge source playbook item (usually pending) into an existing active target item.
    Old target is snapshotted into playbook_history, target bumps version & evidence_count,
    and source is archived cleanly with provenance."""
    tid = int(target_id or 0)
    sid = int(source_id or 0)
    if tid <= 0 or sid <= 0 or tid == sid:
        raise ValueError("合并需要提供两个不同的有效方法论条目编号")
    t_title = (title or "").strip()[:80]
    t_rule = (rule or "").strip()[:480]
    t_when = (when_to_question or "").strip()[:320]
    if not t_title or not t_rule:
        raise ValueError("合并后的标题与核心要点不能为空")
    ts = now_iso()
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        tgt = conn.execute("SELECT * FROM playbook_items WHERE id=?", (tid,)).fetchone()
        src = conn.execute("SELECT * FROM playbook_items WHERE id=?", (sid,)).fetchone()
        if not tgt:
            raise ValueError(f"未找到目标方法论 #{tid}")
        if not src:
            raise ValueError(f"未找到待合并条目 #{sid}")
        merge_reason = (reason or f"合并吸收 #{sid}「{src['title']}」并精炼更新").strip()[:300]
        _snapshot_playbook_item(conn, tgt, merge_reason, actor)
        if src["status"] == "active":
            _snapshot_playbook_item(conn, src, f"已合并入 #{tid}「{t_title}」", actor)
        new_ver = int(tgt["version"] or 1) + 1
        new_ev = int(tgt["evidence_count"] or 1) + max(1, int(src["evidence_count"] or 1))
        merged_tags = (tags or "").strip()[:120]
        if not merged_tags:
            tag_set: list[str] = []
            for raw_t in f"{tgt['tags'] or ''},{src['tags'] or ''}".split(","):
                tok = raw_t.strip()
                if tok and tok not in tag_set:
                    tag_set.append(tok)
            merged_tags = ",".join(tag_set)[:120]
        src_ref = tgt["source_ref"] or ""
        add_ref = f"合并#{sid}" + (f"({src['source_ref']})" if src["source_ref"] else "")
        if add_ref not in src_ref:
            src_ref = (f"{src_ref} · {add_ref}" if src_ref else add_ref)[:120]
        conn.execute(
            """
            UPDATE playbook_items
            SET title=?, rule=?, when_to_question=?, tags=?, source_ref=?,
                evidence_count=?, version=?, status='active', updated_at=?
            WHERE id=?
            """,
            (t_title, t_rule, t_when or (tgt["when_to_question"] or ""), merged_tags, src_ref, new_ev, new_ver, ts, tid),
        )
        conn.execute(
            "UPDATE playbook_items SET status='archived', updated_at=? WHERE id=?",
            (ts, sid),
        )
        updated_tgt = _row_to_playbook(conn.execute("SELECT * FROM playbook_items WHERE id=?", (tid,)).fetchone())
        archived_src = _row_to_playbook(conn.execute("SELECT * FROM playbook_items WHERE id=?", (sid,)).fetchone())
        conn.execute("COMMIT")
    finally:
        conn.close()
    sync_playbook_markdown()
    return {"ok": True, "target": updated_tgt, "archived_source": archived_src}


# ---------------------------------------------------------------------------
# v8.0 Embedded AI Steward: Platform-Owned 3-Tier Memory & Action Proposals
# ---------------------------------------------------------------------------

VALID_STEWARD_MEM_SCOPES = ("global", "project")
VALID_STEWARD_MEM_CATEGORIES = ("pi_pref", "curation", "project_fact", "ops_rule")
STEWARD_MEM_MAX_ACTIVE_PER_SCOPE = 25


def root_project_id_for(project_id: str) -> str:
    """Resolve a review room to its parent root project ID so Steward memory spans research + review naturally."""
    pid = (project_id or "").strip()
    if not pid:
        return ""
    try:
        proj = get_project(pid)
        return str(proj.get("parent_id") or proj["id"])
    except Exception:
        return pid


def add_steward_message(
    project_id: str,
    role: str,
    content: str,
    context_kind: str = "",
    context_ref: str = "",
    engine_used: str = "",
) -> dict[str, Any]:
    r_pid = root_project_id_for(project_id)
    ts = now_iso()
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute(
            """
            INSERT INTO steward_messages (project_id, role, content, context_kind, context_ref, engine_used, compacted_into_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 0, ?)
            """,
            (r_pid, role, content, (context_kind or "")[:40], (context_ref or "")[:120], (engine_used or "")[:80], ts),
        )
        mid = int(cur.lastrowid)
        row = conn.execute("SELECT * FROM steward_messages WHERE id=?", (mid,)).fetchone()
        conn.execute("COMMIT")
    finally:
        conn.close()
    return dict(row)


def list_steward_messages(
    project_id: str,
    limit: int = 40,
    only_uncompacted: bool = False,
) -> list[dict[str, Any]]:
    r_pid = root_project_id_for(project_id)
    lim = max(1, min(int(limit or 40), 200))
    conn = get_conn()
    try:
        if only_uncompacted:
            rows = conn.execute(
                "SELECT * FROM steward_messages WHERE project_id=? AND compacted_into_id=0 ORDER BY id DESC LIMIT ?",
                (r_pid, lim),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM steward_messages WHERE project_id=? ORDER BY id DESC LIMIT ?",
                (r_pid, lim),
            ).fetchall()
    finally:
        conn.close()
    return [dict(r) for r in reversed(rows)]


def list_steward_compactions(project_id: str, limit: int = 12) -> list[dict[str, Any]]:
    r_pid = root_project_id_for(project_id)
    lim = max(1, min(int(limit or 12), 50))
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM steward_compactions WHERE project_id=? ORDER BY id DESC LIMIT ?",
            (r_pid, lim),
        ).fetchall()
    finally:
        conn.close()
    out = []
    for r in reversed(rows):
        d = dict(r)
        try:
            d["key_facts"] = json.loads(d.get("key_facts_json") or "[]")
        except Exception:
            d["key_facts"] = []
        out.append(d)
    return out


def record_steward_compaction(
    project_id: str,
    msg_ids: list[int],
    summary: str,
    key_facts: list[str] | None = None,
    engine_used: str = "",
) -> dict[str, Any]:
    r_pid = root_project_id_for(project_id)
    clean_ids = sorted({int(x) for x in msg_ids if int(x) > 0})
    if not clean_ids:
        raise ValueError("没有可压缩的管家对话记录")
    ts = now_iso()
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute(
            """
            INSERT INTO steward_compactions (project_id, from_msg_id, to_msg_id, msg_count, summary, key_facts_json, engine_used, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                r_pid,
                clean_ids[0],
                clean_ids[-1],
                len(clean_ids),
                (summary or "").strip()[:1800],
                json.dumps([str(x).strip()[:200] for x in (key_facts or []) if str(x).strip()][:10], ensure_ascii=False),
                (engine_used or "")[:80],
                ts,
            ),
        )
        cid = int(cur.lastrowid)
        placeholders = ",".join("?" for _ in clean_ids)
        conn.execute(
            f"UPDATE steward_messages SET compacted_into_id=? WHERE id IN ({placeholders})",
            [cid, *clean_ids],
        )
        row = conn.execute("SELECT * FROM steward_compactions WHERE id=?", (cid,)).fetchone()
        conn.execute("COMMIT")
    finally:
        conn.close()
    d = dict(row)
    d["key_facts"] = json.loads(d.get("key_facts_json") or "[]")
    return d


def list_steward_memories(
    project_id: str = "",
    include_archived: bool = False,
    scope: str = "",
) -> list[dict[str, Any]]:
    r_pid = root_project_id_for(project_id) if project_id else ""
    conn = get_conn()
    try:
        if scope == "global":
            q = "SELECT * FROM steward_memories WHERE scope='global'"
            params: list[Any] = []
        elif scope == "project" and r_pid:
            q = "SELECT * FROM steward_memories WHERE scope='project' AND project_id=?"
            params = [r_pid]
        elif r_pid:
            q = "SELECT * FROM steward_memories WHERE (scope='global' OR (scope='project' AND project_id=?))"
            params = [r_pid]
        else:
            q = "SELECT * FROM steward_memories WHERE 1=1"
            params = []
        if not include_archived:
            q += " AND status='active'"
        q += " ORDER BY status='active' DESC, scope='project' DESC, use_count DESC, updated_at DESC, id DESC"
        rows = conn.execute(q, params).fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows]


def upsert_steward_memory(payload: dict[str, Any]) -> dict[str, Any]:
    title = str(payload.get("title") or "").strip()[:80]
    content = str(payload.get("content") or "").strip()[:480]
    if not title or not content:
        raise ValueError("长期记忆的标题和内容不能为空")
    scope = str(payload.get("scope") or "global").strip().lower()
    if scope not in VALID_STEWARD_MEM_SCOPES:
        scope = "global"
    r_pid = root_project_id_for(str(payload.get("project_id") or "")) if scope == "project" else ""
    if scope == "project" and not r_pid:
        scope = "global"
    cat = str(payload.get("category") or "pi_pref").strip().lower()
    if cat not in VALID_STEWARD_MEM_CATEGORIES:
        cat = "pi_pref"
    boundary = str(payload.get("boundary") or "").strip()[:240]
    source_ref = str(payload.get("source_ref") or "").strip()[:120]
    conf = max(0.1, min(1.0, float(payload.get("confidence") or 0.85)))
    status = "archived" if str(payload.get("status") or "active").lower() == "archived" else "active"
    mem_id = int(payload.get("id") or 0)
    ts = now_iso()

    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if mem_id > 0:
            old = conn.execute("SELECT * FROM steward_memories WHERE id=?", (mem_id,)).fetchone()
            if not old:
                raise ValueError(f"未找到管家长期记忆 #{mem_id}")
            new_ver = int(old["version"] or 1) + 1
            conn.execute(
                """
                UPDATE steward_memories
                SET scope=?, project_id=?, category=?, title=?, content=?, boundary=?,
                    source_ref=?, confidence=?, version=?, status=?, updated_at=?
                WHERE id=?
                """,
                (scope, r_pid, cat, title, content, boundary, source_ref or old["source_ref"], conf, new_ver, status, ts, mem_id),
            )
            saved = dict(conn.execute("SELECT * FROM steward_memories WHERE id=?", (mem_id,)).fetchone())
        else:
            # Deduplicate by exact title within same scope/project
            dup = conn.execute(
                "SELECT * FROM steward_memories WHERE scope=? AND project_id=? AND title=? AND status='active'",
                (scope, r_pid, title),
            ).fetchone()
            if dup:
                new_ver = int(dup["version"] or 1) + 1
                conn.execute(
                    """
                    UPDATE steward_memories
                    SET category=?, content=?, boundary=?, source_ref=?, confidence=?, version=?, updated_at=?
                    WHERE id=?
                    """,
                    (cat, content, boundary or dup["boundary"], source_ref or dup["source_ref"], conf, new_ver, ts, int(dup["id"])),
                )
                saved = dict(conn.execute("SELECT * FROM steward_memories WHERE id=?", (int(dup["id"]),)).fetchone())
            else:
                if status == "active":
                    cnt = conn.execute(
                        "SELECT COUNT(*) AS c FROM steward_memories WHERE status='active' AND scope=? AND project_id=?",
                        (scope, r_pid),
                    ).fetchone()["c"]
                    if cnt >= STEWARD_MEM_MAX_ACTIVE_PER_SCOPE:
                        # Auto-archive the oldest least-used active entry in this scope to prevent bloat
                        oldest = conn.execute(
                            "SELECT id FROM steward_memories WHERE status='active' AND scope=? AND project_id=? "
                            "ORDER BY use_count ASC, updated_at ASC LIMIT 1",
                            (scope, r_pid),
                        ).fetchone()
                        if oldest:
                            conn.execute("UPDATE steward_memories SET status='archived', updated_at=? WHERE id=?", (ts, int(oldest["id"])))
                cur = conn.execute(
                    """
                    INSERT INTO steward_memories (
                        scope, project_id, category, title, content, boundary, source_ref,
                        confidence, version, use_count, status, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, 0, ?, ?, ?)
                    """,
                    (scope, r_pid, cat, title, content, boundary, source_ref, conf, status, ts, ts),
                )
                saved = dict(conn.execute("SELECT * FROM steward_memories WHERE id=?", (int(cur.lastrowid),)).fetchone())
        conn.execute("COMMIT")
    finally:
        conn.close()
    sync_steward_memory_markdown()
    return saved


def set_steward_memory_status(mem_id: int, status: str) -> dict[str, Any]:
    st = "archived" if (status or "").strip().lower() == "archived" else "active"
    ts = now_iso()
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        old = conn.execute("SELECT * FROM steward_memories WHERE id=?", (int(mem_id),)).fetchone()
        if not old:
            raise ValueError(f"未找到管家长期记忆 #{mem_id}")
        conn.execute("UPDATE steward_memories SET status=?, updated_at=? WHERE id=?", (st, ts, int(mem_id)))
        saved = dict(conn.execute("SELECT * FROM steward_memories WHERE id=?", (int(mem_id),)).fetchone())
        conn.execute("COMMIT")
    finally:
        conn.close()
    sync_steward_memory_markdown()
    return saved


def touch_steward_memories(mem_ids: list[int]) -> None:
    clean = [int(x) for x in mem_ids if int(x) > 0]
    if not clean:
        return
    conn = get_conn()
    try:
        placeholders = ",".join("?" for _ in clean)
        conn.execute(f"UPDATE steward_memories SET use_count = use_count + 1 WHERE id IN ({placeholders})", clean)
    finally:
        conn.close()


def create_steward_proposal(
    project_id: str,
    action_type: str,
    title: str,
    reason: str = "",
    before_preview: str = "",
    after_preview: str = "",
    payload: dict[str, Any] | None = None,
    message_id: int = 0,
    risk_level: str = "low",
) -> dict[str, Any]:
    ts = now_iso()
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute(
            """
            INSERT INTO steward_proposals (
                project_id, message_id, action_type, title, reason,
                before_preview, after_preview, payload_json, risk_level,
                status, result_note, created_at, resolved_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', '', ?, '')
            """,
            (
                project_id or "",
                int(message_id or 0),
                (action_type or "").strip()[:48],
                (title or "").strip()[:120],
                (reason or "").strip()[:360],
                (before_preview or "").strip()[:800],
                (after_preview or "").strip()[:1000],
                json.dumps(payload or {}, ensure_ascii=False),
                "medium" if risk_level == "medium" else "low",
                ts,
            ),
        )
        row = conn.execute("SELECT * FROM steward_proposals WHERE id=?", (int(cur.lastrowid),)).fetchone()
        conn.execute("COMMIT")
    finally:
        conn.close()
    d = dict(row)
    d["payload"] = json.loads(d.get("payload_json") or "{}")
    return d


def list_steward_proposals(project_id: str = "", status: str = "", limit: int = 40) -> list[dict[str, Any]]:
    r_pid = root_project_id_for(project_id) if project_id else ""
    lim = max(1, min(int(limit or 40), 100))
    conn = get_conn()
    try:
        q = "SELECT * FROM steward_proposals WHERE 1=1"
        params: list[Any] = []
        if r_pid:
            # Include proposals scoped to root project or any of its review rooms
            child_ids = [r["id"] for r in conn.execute("SELECT id FROM projects WHERE parent_id=?", (r_pid,)).fetchall()]
            all_pids = [r_pid, *child_ids, ""]
            placeholders = ",".join("?" for _ in all_pids)
            q += f" AND project_id IN ({placeholders})"
            params.extend(all_pids)
        if status:
            q += " AND status=?"
            params.append(status)
        q += " ORDER BY id DESC LIMIT ?"
        params.append(lim)
        rows = conn.execute(q, params).fetchall()
    finally:
        conn.close()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["payload"] = json.loads(d.get("payload_json") or "{}")
        except Exception:
            d["payload"] = {}
        out.append(d)
    return out


def get_steward_proposal(proposal_id: int) -> dict[str, Any] | None:
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM steward_proposals WHERE id=?", (int(proposal_id),)).fetchone()
    finally:
        conn.close()
    if not row:
        return None
    d = dict(row)
    try:
        d["payload"] = json.loads(d.get("payload_json") or "{}")
    except Exception:
        d["payload"] = {}
    return d


def resolve_steward_proposal(proposal_id: int, status: str, result_note: str = "") -> dict[str, Any]:
    st = status if status in ("applied", "dismissed", "failed", "superseded") else "dismissed"
    ts = now_iso()
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "UPDATE steward_proposals SET status=?, result_note=?, resolved_at=? WHERE id=?",
            (st, (result_note or "")[:500], ts, int(proposal_id)),
        )
        row = conn.execute("SELECT * FROM steward_proposals WHERE id=?", (int(proposal_id),)).fetchone()
        conn.execute("COMMIT")
    finally:
        conn.close()
    d = dict(row) if row else {}
    if d:
        d["payload"] = json.loads(d.get("payload_json") or "{}")
    return d


def supersede_conflicting_playbook_proposals(exclude_id: int, item_ids: set[int], by_proposal_id: int) -> int:
    """Mark pending playbook proposals referencing any touched playbook ID as superseded."""
    if not item_ids:
        return 0
    ts = now_iso()
    note = f"已被你批准的提案 #{by_proposal_id} 覆盖处理，无需重复执行。"
    changed = 0
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute(
            "SELECT id, action_type, payload_json FROM steward_proposals "
            "WHERE status='pending' AND id!=? AND action_type IN ('playbook_approve','playbook_archive','playbook_merge','playbook_update')",
            (int(exclude_id),),
        ).fetchall()
        for r in rows:
            try:
                p = json.loads(r["payload_json"] or "{}")
            except Exception:
                continue
            touched = {int(p[k]) for k in ("id", "target_id", "source_id") if str(p.get(k) or "").isdigit()}
            if touched & item_ids:
                conn.execute(
                    "UPDATE steward_proposals SET status='superseded', result_note=?, resolved_at=? WHERE id=?",
                    (note, ts, int(r["id"])),
                )
                changed += 1
        conn.execute("COMMIT")
    finally:
        conn.close()
    return changed


def steward_memory_stats(project_id: str) -> dict[str, Any]:
    r_pid = root_project_id_for(project_id)
    cfg = get_platform_config()
    threshold = max(6, int(cfg.get("steward_compact_threshold") or 14))
    conn = get_conn()
    try:
        uncompacted = conn.execute(
            "SELECT COUNT(*) AS c FROM steward_messages WHERE project_id=? AND compacted_into_id=0",
            (r_pid,),
        ).fetchone()["c"]
        total_msgs = conn.execute(
            "SELECT COUNT(*) AS c FROM steward_messages WHERE project_id=?",
            (r_pid,),
        ).fetchone()["c"]
        compactions = conn.execute(
            "SELECT COUNT(*) AS c FROM steward_compactions WHERE project_id=?",
            (r_pid,),
        ).fetchone()["c"]
        global_mem = conn.execute(
            "SELECT COUNT(*) AS c FROM steward_memories WHERE status='active' AND scope='global'",
        ).fetchone()["c"]
        proj_mem = conn.execute(
            "SELECT COUNT(*) AS c FROM steward_memories WHERE status='active' AND scope='project' AND project_id=?",
            (r_pid,),
        ).fetchone()["c"]
        archived_mem = conn.execute(
            "SELECT COUNT(*) AS c FROM steward_memories WHERE status='archived' AND (scope='global' OR project_id=?)",
            (r_pid,),
        ).fetchone()["c"]
    finally:
        conn.close()
    return {
        "root_project_id": r_pid,
        "uncompacted_turns": int(uncompacted),
        "compact_threshold": threshold,
        "total_turns": int(total_msgs),
        "compaction_count": int(compactions),
        "global_memories": int(global_mem),
        "project_memories": int(proj_mem),
        "active_memories": int(global_mem) + int(proj_mem),
        "archived_memories": int(archived_mem),
    }


def dismiss_alert_message(project_id: str, message_id: int, reason: str = "", dismissed_by: str = "user") -> dict[str, Any]:
    """Soft-dismiss a system alert message so UI & Steward stop nagging while preserving full audit log."""
    proj = get_project(project_id)
    mid = int(message_id)
    conn = get_conn()
    try:
        row = conn.execute("SELECT id, project_id, sender, subject FROM messages WHERE id=?", (mid,)).fetchone()
        if not row:
            raise ValueError(f"未找到消息 #{mid}")
        if row["project_id"] != proj["id"]:
            raise ValueError(f"消息 #{mid} 不属于当前项目 {proj['id']}")
        if row["sender"] != "system":
            raise ValueError(f"仅可忽略系统告警消息，#{mid} 由 {row['sender']} 发送")
        ts = now_iso()
        conn.execute(
            "INSERT OR REPLACE INTO dismissed_alerts (project_id, message_id, reason, dismissed_by, created_at) VALUES (?, ?, ?, ?, ?)",
            (proj["id"], mid, (reason or "").strip()[:300], (dismissed_by or "user").strip()[:40], ts),
        )
        return {"ok": True, "project_id": proj["id"], "message_id": mid, "subject": row["subject"], "reason": (reason or "").strip()[:300]}
    finally:
        conn.close()


def list_dismissed_alert_ids(project_id: str) -> set[int]:
    proj = get_project(project_id)
    conn = get_conn()
    try:
        return {int(r["message_id"]) for r in conn.execute("SELECT message_id FROM dismissed_alerts WHERE project_id=?", (proj["id"],)).fetchall()}
    finally:
        conn.close()


def sync_steward_memory_markdown() -> None:
    """Mirror Steward curated long-term memory into readable Markdown under data/steward/ (zero impact if IO fails)."""
    try:
        sdir = DATA_DIR / "steward"
        sdir.mkdir(parents=True, exist_ok=True)
        mems = list_steward_memories(include_archived=True)
        ts = now_iso()
        lines = [
            f"---\ntitle: Kairoden 管家长期记忆档案（模型无关·平台自持）\nupdated: {ts}\nauto_generated: true\n---\n",
            "# Kairoden 管家长期记忆（Steward Long-Term Memory）\n",
            "> 本记忆完全归属平台本地 SQLite，与 DeepSeek API / 本机 DSH / 模型切换解耦，切换引擎绝不重置记忆。\n",
        ]
        for m in mems:
            if m["status"] != "active":
                continue
            sc = "全院通用" if m["scope"] == "global" else f"项目:{m['project_id']}"
            lines.append(f"## #{m['id']} [{sc} · {m['category']}] {m['title']}（v{m['version']}）")
            lines.append(f"- **要点**：{m['content']}")
            if m["boundary"]:
                lines.append(f"- **适用边界**：{m['boundary']}")
            lines.append("")
        atomic_write_text(sdir / "STEWARD_MEMORY.md", "\n".join(lines) + "\n")
    except Exception:
        pass
