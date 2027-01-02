#!/usr/bin/env python3
"""
server.py — Unified HTTP workbench server for Kairoden Lab Multi-Agent Platform.

- Pure Python 3 standard library; serves modular frontend from platform/web/.
- Strictly binds to 127.0.0.1 loopback with Origin check on POST requests.
- Supports multi-project switching, dynamic custom members (create/clone/edit/delete),
  true multi-select @mention routing, reply-to threading, live parsed CLI streams,
  in-project file/memory preview & editing, and graceful shutdown.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import ctypes
import io
import json
import mimetypes
import os
import re
import socket
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

HERE = Path(__file__).resolve().parent
WEB_DIR = HERE / "web"
CHANGELOG_JSON_PATH = HERE / "ISSUES_AND_VERSIONS.json"
CHANGELOG_MD_PATH = HERE / "CHANGELOG.md"
PLATFORM_VERSION = "0.8.2.0-beta.6"

_INSTANCE_MUTEX_HANDLE: Any = None
_INSTANCE_LOCK_FH: Any = None

if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import core  # noqa: E402
import dispatcher as disp_mod  # noqa: E402
import browser_bridge as bb  # noqa: E402
import steward as steward_mod  # noqa: E402
import updater as updater_mod  # noqa: E402
import plugins as plugins_mod  # noqa: E402

PID_FILE = core.DATA_DIR / "server.pid"

DISPATCHER: disp_mod.AutoDispatcher | None = None
_STEWARD_BADGE_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_STEWARD_BADGE_LOCK = threading.Lock()


def _steward_badge_fast(proj: dict[str, Any], deliverables: dict[str, Any] | None, disp_snap: dict[str, Any] | None) -> dict[str, Any]:
    """Ultra-lightweight cached Steward badge for 2s /api/state polling (<2ms cached, 0 LLM cost)."""
    cfg = core.get_platform_config()
    enabled = bool(cfg.get("steward_enabled", True))
    quiet = bool(cfg.get("steward_quiet_audit", True))
    pid = proj["id"]
    if not enabled:
        return {"enabled": False, "audit_count": 0, "high_count": 0, "pending_proposals": 0}
    now_t = time.time()
    with _STEWARD_BADGE_LOCK:
        cached = _STEWARD_BADGE_CACHE.get(pid)
        if cached and (now_t - cached[0]) < 12.0:
            base = dict(cached[1])
            base["pending_proposals"] = len(core.list_steward_proposals(pid, status="pending", limit=20))
            return base
    audit = steward_mod.run_project_audit(pid, deliverables=deliverables, dispatch_snapshot=disp_snap) if quiet else {"count": 0, "high_count": 0}
    res = {
        "enabled": True,
        "quiet_audit": quiet,
        "audit_count": int(audit.get("count") or 0),
        "high_count": int(audit.get("high_count") or 0),
        "pending_proposals": len(core.list_steward_proposals(pid, status="pending", limit=20)),
    }
    with _STEWARD_BADGE_LOCK:
        _STEWARD_BADGE_CACHE[pid] = (now_t, dict(res))
    return res


def _invalidate_steward_badge(pid: str = "") -> None:
    with _STEWARD_BADGE_LOCK:
        if pid:
            _STEWARD_BADGE_CACHE.pop(pid, None)
        else:
            _STEWARD_BADGE_CACHE.clear()

SKIP_WALK_DIRS = {
    ".state", "__pycache__", "node_modules", ".git", ".obsidian", "_archive",
    "browser_profile", ".codex", ".zcode", ".mimosa", ".venv", "venv",
}
ALLOWED_PREVIEW_EXTS = {
    ".md", ".txt", ".csv", ".json", ".jsonl", ".yaml", ".yml", ".toml", ".pdf",
    ".py", ".js", ".css", ".html", ".sh", ".ps1", ".bat", ".bib", ".ris", ".log", ".tex",
    ".zip", ".png", ".jpg", ".jpeg", ".webp", ".svg", ".docx", ".xlsx",
}
IMAGE_PREVIEW_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".svg"}
DOWNLOAD_ONLY_EXTS = {".zip", ".docx", ".xlsx"}


def _discover_manuscript_versions(proj: dict[str, Any]) -> list[dict[str, Any]]:
    """Auto-discover versioned manuscript folders (e.g. draft-v1, draft-v2) with PDF, zip, evidence.csv & references.csv."""
    root = Path(proj["root_path"]).resolve()
    if not root.exists():
        return []
    found: list[dict[str, Any]] = []
    seen_dirs: set[str] = set()
    for dirpath, dirnames, filenames in os.walk(root):
        dp = Path(dirpath)
        rel_parts = dp.relative_to(root).parts
        if len(rel_parts) > 4:
            dirnames[:] = []
            continue
        dirnames[:] = [d for d in sorted(dirnames) if d not in SKIP_WALK_DIRS and not d.startswith(".")]
        fset = set(filenames)
        has_pdf = "main.pdf" in fset
        has_ev = "evidence.csv" in fset
        has_ref = "references.csv" in fset
        if not (has_pdf or (has_ev and has_ref)):
            continue
        rel_dir = dp.relative_to(root).as_posix()
        if rel_dir in seen_dirs:
            continue
        seen_dirs.add(rel_dir)
        ver_m = re.search(r"(R\d+)", dp.name, re.I)
        ver_label = ver_m.group(1).upper() if ver_m else dp.name
        zips = sorted(f for f in filenames if f.lower().endswith(".zip"))
        notes = sorted(f for f in filenames if f.lower().endswith(".md") and f.lower() != "readme.md")
        ev_cnt = 0
        ref_cnt = 0
        if has_ev:
            try:
                with (dp / "evidence.csv").open("r", encoding="utf-8-sig", errors="replace", newline="") as f:
                    ev_cnt = sum(1 for r in csv.DictReader(f) if any(str(v or "").strip() for v in r.values()))
            except OSError:
                pass
        if has_ref:
            try:
                with (dp / "references.csv").open("r", encoding="utf-8-sig", errors="replace", newline="") as f:
                    ref_cnt = sum(1 for r in csv.DictReader(f) if any(str(v or "").strip() for v in r.values()))
            except OSError:
                pass
        pdf_path = f"{rel_dir}/main.pdf" if has_pdf else ""
        pdf_size = (dp / "main.pdf").stat().st_size if has_pdf else 0
        mtime = (dp / ("main.pdf" if has_pdf else "references.csv")).stat().st_mtime
        found.append({
            "version": ver_label,
            "dir": rel_dir,
            "pdf_path": pdf_path,
            "pdf_size": pdf_size,
            "zip_path": f"{rel_dir}/{zips[0]}" if zips else "",
            "evidence_path": f"{rel_dir}/evidence.csv" if has_ev else "",
            "references_path": f"{rel_dir}/references.csv" if has_ref else "",
            "note_paths": [f"{rel_dir}/{n}" for n in notes[:4]],
            "evidence_count": ev_cnt,
            "references_count": ref_cnt,
            "mtime": mtime,
        })
    found.sort(key=lambda x: (int(re.sub(r"\D+", "", x["version"]) or 0), x["mtime"]), reverse=True)
    return found


def _build_deliverables_summary(proj: dict[str, Any]) -> dict[str, Any]:
    """QA-10 & PI Home Summary: Unified deliverable manifest combining version folders, tasks, and review status."""
    if proj.get("parent_id"):
        return {"versions": [], "latest": None}
    versions = _discover_manuscript_versions(proj)
    tasks = core.list_tasks(proj["id"])
    reviews = [p for p in core.list_projects() if p.get("parent_id") == proj["id"]]
    latest = versions[0] if versions else None
    if latest:
        ver = latest["version"]
        rel_tasks = [t for t in tasks if ver.lower() in f"{t.get('title','')} {t.get('artifacts','')} {t.get('version_tag','')}".lower()]
        done_checks = [t for t in rel_tasks if t["status"] == "done"]
        linked_reviews = [
            r for r in reviews
            if ver.lower() in f"{r.get('name','')} {r.get('review_round_label','')}".lower()
            or (rel_tasks and r.get("source_task") in {t["id"] for t in rel_tasks})
        ]
        latest_rev = linked_reviews[-1] if linked_reviews else None
        drifted_any = any(t.get("artifact_drifted") for t in rel_tasks)
        if latest_rev and latest_rev.get("verdict") == "通过" and not drifted_any:
            stage_label = "独立复审已通过"
        elif latest_rev and latest_rev.get("verdict"):
            stage_label = f"独立复审：{latest_rev['verdict']}"
        elif latest_rev:
            stage_label = "独立复审进行中"
        elif drifted_any:
            stage_label = "文件有变更 · 待复核"
        else:
            stage_label = "作者稿已交付 · 整稿待独审"
        latest["stage_label"] = stage_label
        latest["related_tasks"] = [{"id": t["id"], "title": t["title"], "owner": t["owner"], "status": t["status"], "drifted": t.get("artifact_drifted", False)} for t in rel_tasks[-8:]]
        latest["checks_done"] = len(done_checks)
        latest["checks_total"] = len(rel_tasks)
        latest["primary_task_id"] = rel_tasks[-1]["id"] if rel_tasks else ""
        latest["linked_review_id"] = latest_rev["id"] if latest_rev else ""
        latest["linked_review_verdict"] = (latest_rev.get("verdict") or "") if latest_rev else ""
    return {"versions": versions, "latest": latest}


def _load_manuscript_citations(proj: dict[str, Any], ver_dir: str = "") -> dict[str, Any]:
    """QA-16: Load manuscript references.csv joined with evidence.csv cases and local PDF matches."""
    root = Path(proj["root_path"]).resolve()
    versions = [v for v in _discover_manuscript_versions(proj) if v["references_count"] or v["evidence_count"]]
    chosen = next((v for v in versions if v["dir"] == ver_dir), None) or (versions[0] if versions else None)
    if not chosen:
        return {"versions": [], "selected": None, "citations": [], "cases": []}
    dp = root / chosen["dir"]
    cases: list[dict[str, Any]] = []
    cases_by_cit: dict[str, list[dict[str, Any]]] = {}
    if (dp / "evidence.csv").is_file():
        with (dp / "evidence.csv").open("r", encoding="utf-8-sig", errors="replace", newline="") as f:
            for idx, r in enumerate(csv.DictReader(f), start=1):
                if not any(str(v or "").strip() for v in r.values()):
                    continue
                cit = str(r.get("Citation") or "").strip()
                item = {
                    "idx": idx,
                    "citation": cit,
                    "key": str(r.get("Key") or "").strip(),
                    "evidence": str(r.get("Evidence") or "").strip(),
                    "band": str(r.get("Band") or "").strip(),
                    "geometry": str(r.get("Geometry and conditions") or "").strip(),
                    "observable": str(r.get("Observable") or "").strip(),
                    "source_location": str(r.get("Source location") or "").strip(),
                    "restriction": str(r.get("Restriction") or "").strip(),
                }
                cases.append(item)
                for ck in (cit, item["key"]):
                    if ck:
                        cases_by_cit.setdefault(ck.lower(), []).append(item)

    pdf_map: dict[str, str] = {}
    for base_sub in (dp / "sources", root / "Step1_系统文献调研与综述撰写" / "pdfs"):
        if base_sub.exists():
            for fp in base_sub.rglob("*.pdf"):
                try:
                    pdf_map[fp.stem.lower()] = fp.resolve().relative_to(root).as_posix()
                except ValueError:
                    pass
    doi_to_pdf: dict[str, str] = {}
    step1_csv = root / "Step1_系统文献调研与综述撰写" / "11_文献工作索引.csv"
    if step1_csv.is_file():
        try:
            with step1_csv.open("r", encoding="utf-8-sig", errors="replace", newline="") as f:
                for r in csv.DictReader(f):
                    d_v = str(r.get("工作DOI") or r.get("原DOI") or "").strip().lower()
                    rel = str(r.get("原文路径_相对项目根") or "").strip().replace("\\", "/")
                    if d_v and rel and (root / rel).is_file():
                        doi_to_pdf[d_v] = rel
        except OSError:
            pass

    citations: list[dict[str, Any]] = []
    if (dp / "references.csv").is_file():
        with (dp / "references.csv").open("r", encoding="utf-8-sig", errors="replace", newline="") as f:
            for r in csv.DictReader(f):
                if not any(str(v or "").strip() for v in r.values()):
                    continue
                cit = str(r.get("Citation") or "").strip()
                bkey = str(r.get("BibTeX key") or "").strip()
                doi = str(r.get("DOI") or "").strip()
                matched_cases = cases_by_cit.get(cit.lower(), []) or cases_by_cit.get(bkey.lower(), [])
                local_pdf = doi_to_pdf.get(doi.lower(), "")
                if not local_pdf and bkey:
                    local_pdf = next((rel for st, rel in pdf_map.items() if bkey.lower() in st), "")
                linkage = str(r.get("DOI linkage") or "").strip()
                status_lbl = "已关联本地 PDF" if local_pdf else ("本稿已列 DOI / 核查证据" if (doi or matched_cases) else "本稿题录（未入 Step1 旧表）")
                citations.append({
                    "citation": cit,
                    "key": bkey,
                    "doi": doi,
                    "url": f"https://doi.org/{doi}" if doi else "",
                    "wos": str(r.get("WoS accession") or "").strip(),
                    "linkage": linkage,
                    "local_pdf": local_pdf,
                    "case_count": len(matched_cases),
                    "cases": matched_cases[:4],
                    "status_label": status_lbl,
                })
    return {"versions": versions, "selected": chosen, "citations": citations, "cases": cases}


def _load_literature_index(proj: dict[str, Any]) -> dict[str, Any]:
    root = Path(proj["root_path"])
    csv_path = root / "Step1_系统文献调研与综述撰写" / "11_文献工作索引.csv"
    rows: list[dict[str, Any]] = []
    if csv_path.is_file():
        with csv_path.open("r", encoding="utf-8-sig", errors="replace", newline="") as f:
            reader = csv.DictReader(f)
            for r in reader:
                if not any(str(v or "").strip() for v in r.values()):
                    continue
                rel = str(r.get("原文路径_相对项目根") or "").strip().replace("\\", "/")
                doi = str(r.get("工作DOI") or r.get("原DOI") or "").strip()
                entry = str(r.get("检索入口") or "").strip()
                rows.append({
                    "id": str(r.get("来源行") or "").strip(),
                    "priority": str(r.get("阅读优先级") or "").strip(),
                    "topic": str(r.get("初筛主题") or "").strip(),
                    "title": str(r.get("原题名或著录") or "").strip(),
                    "doi": doi,
                    "url": entry if entry.startswith("http") else (f"https://doi.org/{doi}" if doi else ""),
                    "status": str(r.get("全文状态") or "").strip(),
                    "rel_path": rel,
                    "has_pdf": bool(rel and (root / rel).is_file()),
                })
    # Also scan pdfs dir directly for newly downloaded files not yet indexed
    dl_dir = bb.default_download_dir(proj["id"])
    indexed_rels = {r["rel_path"].lower() for r in rows if r["rel_path"]}
    extra_pdfs: list[dict[str, Any]] = []
    if dl_dir.exists():
        for fp in sorted(dl_dir.glob("*.pdf"), key=lambda x: x.stat().st_mtime, reverse=True):
            try:
                rel = fp.resolve().relative_to(root.resolve()).as_posix()
            except ValueError:
                continue
            if rel.lower() not in indexed_rels:
                extra_pdfs.append({"name": fp.name, "rel_path": rel, "size": fp.stat().st_size})
    return {"has_index": csv_path.is_file(), "csv_path": str(csv_path.relative_to(root)).replace("\\", "/") if csv_path.is_file() else "", "rows": rows, "extra_pdfs": extra_pdfs, "download_dir": str(dl_dir)}


def _memory_docs_for_project(proj: dict[str, Any]) -> list[dict[str, Any]]:
    root = Path(proj["root_path"])
    candidates = [
        ("PROJECT_BRIEF", "项目共享简报 (01_PROJECT_BRIEF.md)", root / "team_hub" / "01_PROJECT_BRIEF.md"),
        ("WORKLOG", "共享工作记录 (08_WORKLOG.md)", root / "team_hub" / "08_WORKLOG.md"),
        ("TEAM", "团队协作协议 (02_TEAM.md)", root / "team_hub" / "02_TEAM.md"),
        ("CHATGPT_IMPORT", "历史上下文导入区", root / "team_hub" / "handoffs" / "chatgpt_context_import.md"),
        ("AGENTS", "项目协作规则 (AGENTS.md)", root / "AGENTS.md"),
    ]
    out: list[dict[str, Any]] = []
    for key, label, fp in candidates:
        if key in ("PROJECT_BRIEF", "WORKLOG", "AGENTS") or fp.exists():
            try:
                rel = fp.relative_to(root).as_posix()
            except ValueError:
                rel = str(fp)
            out.append({"key": key, "label": label, "path": rel, "exists": fp.exists(), "_abs": fp})
    return out


def _safe_project_file(proj: dict[str, Any], rel_path: str) -> Path:
    raw = (rel_path or "").strip().replace("\\", "/").lstrip("/")
    if not raw or ".." in raw.split("/"):
        raise ValueError("非法文件路径")
    root = Path(proj["root_path"]).resolve()
    target = (root / raw).resolve()
    if not target.is_relative_to(root):
        raise ValueError("不允许访问项目目录之外的文件")
    if not target.exists() or not target.is_file():
        raise FileNotFoundError(f"文件不存在：{raw}")
    return target


def _list_project_files(proj: dict[str, Any], query: str = "", limit: int = 120) -> list[dict[str, Any]]:
    """QA-10: Index the ENTIRE project root safely (no hardcoded 4-folder blind spot!), sorted by relevance & mtime."""
    root = Path(proj["root_path"]).resolve()
    if not root.exists():
        return []
    q = (query or "").strip().lower()
    hits: list[dict[str, Any]] = []
    seen: set[str] = set()
    for dirpath, dirnames, filenames in os.walk(root):
        dp = Path(dirpath)
        depth = len(dp.relative_to(root).parts)
        if depth >= 6:
            dirnames[:] = []
        else:
            dirnames[:] = [d for d in sorted(dirnames) if d not in SKIP_WALK_DIRS and not d.startswith(".")]
        for fn in sorted(filenames):
            fp = dp / fn
            if fp.suffix.lower() not in ALLOWED_PREVIEW_EXTS:
                continue
            rel = fp.relative_to(root).as_posix()
            if rel in seen:
                continue
            if q and q not in rel.lower():
                continue
            seen.add(rel)
            try:
                st = fp.stat()
                sz, mt = int(st.st_size), float(st.st_mtime)
            except OSError:
                sz, mt = 0, 0.0
            hits.append({"path": rel, "name": fn, "size": sz, "mtime": mt, "ext": fp.suffix.lower()})
            if len(hits) >= 600:
                break
        if len(hits) >= 600:
            break
    hits.sort(key=lambda x: (1 if (q and q in x["name"].lower()) else 0, x["mtime"]), reverse=True)
    return hits[: max(1, min(int(limit or 120), 300))]


def _acquire_single_instance_lock(port: int) -> bool:
    """
    Prevent two server.py processes from running concurrently on the same port across
    Windows (named mutex + msvcrt file lock) and macOS/Linux (fcntl.flock).
    """
    global _INSTANCE_MUTEX_HANDLE, _INSTANCE_LOCK_FH
    lock_path = core.DATA_DIR / f"server_{port}.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        try:
            k32 = ctypes.windll.kernel32
            k32.SetLastError(0)
            handle = k32.CreateMutexW(None, True, f"Local\\KairodenLabServer_{port}")
            last_err = k32.GetLastError()
            if not handle or last_err == 183:  # ERROR_ALREADY_EXISTS
                if handle:
                    k32.CloseHandle(handle)
                return False
            _INSTANCE_MUTEX_HANDLE = handle
        except Exception:
            pass
        try:
            import msvcrt
            fh = lock_path.open("a+b")
            try:
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                _INSTANCE_LOCK_FH = fh
            except OSError:
                fh.close()
                return False
        except Exception:
            pass
        return True
    # macOS / Linux POSIX file lock
    try:
        import fcntl
        fh = lock_path.open("a+b")
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            _INSTANCE_LOCK_FH = fh
        except OSError:
            fh.close()
            return False
    except Exception:
        pass
    return True


def _release_single_instance_lock() -> None:
    global _INSTANCE_MUTEX_HANDLE, _INSTANCE_LOCK_FH
    if _INSTANCE_LOCK_FH is not None:
        try:
            if os.name == "nt":
                import msvcrt
                _INSTANCE_LOCK_FH.seek(0)
                msvcrt.locking(_INSTANCE_LOCK_FH.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(_INSTANCE_LOCK_FH.fileno(), fcntl.LOCK_UN)
        except Exception:
            pass
        try:
            _INSTANCE_LOCK_FH.close()
        except Exception:
            pass
        _INSTANCE_LOCK_FH = None
    if _INSTANCE_MUTEX_HANDLE is not None and os.name == "nt":
        try:
            k32 = ctypes.windll.kernel32
            k32.ReleaseMutex(_INSTANCE_MUTEX_HANDLE)
            k32.CloseHandle(_INSTANCE_MUTEX_HANDLE)
        except Exception:
            pass
        _INSTANCE_MUTEX_HANDLE = None


class ExclusiveThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"
    daemon_threads = True

    def server_bind(self) -> None:
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            try:
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            except OSError:
                pass
        super().server_bind()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        return

    def _send_bytes(self, raw: bytes, content_type: str, status: int = 200) -> None:
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            if len(raw)>16384 and content_type.startswith("application/json") and "gzip" in self.headers.get("Accept-Encoding",""):
                raw = gzip.compress(raw,compresslevel=2)
                self.send_header("Content-Encoding","gzip")
                self.send_header("Vary","Accept-Encoding")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError, OSError):
            return

    def _send_json(self, obj: Any, status: int = 200) -> None:
        self._send_bytes(json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", status)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or "0")
        if length < 0 or length > 2 * 1024 * 1024:
            raise ValueError("请求体大小无效")
        if length == 0:
            return {}
        data = json.loads(self.rfile.read(length).decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("JSON 必须是对象")
        return data

    def _origin_ok(self) -> bool:
        origin = self.headers.get("Origin", "")
        if not origin:
            return True
        parsed = urlparse(origin)
        return parsed.hostname in ("127.0.0.1", "localhost")

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path in ("/", "/index.html"):
            idx = WEB_DIR / "index.html"
            if not idx.is_file():
                self._send_json({"error": "Frontend index.html missing"}, status=500)
                return
            self._send_bytes(idx.read_bytes(), "text/html; charset=utf-8")
            return

        if path.startswith("/static/"):
            rel = path[len("/static/"):]
            if not rel or ".." in rel.split("/"):
                self._send_json({"error": "Forbidden"}, status=403)
                return
            web_root = WEB_DIR.resolve()
            fp = (web_root / rel).resolve()
            if not fp.is_relative_to(web_root) or not fp.is_file():
                self._send_json({"error": "Not found"}, status=404)
                return
            ctype, _ = mimetypes.guess_type(str(fp))
            if fp.suffix == ".js":
                ctype = "application/javascript"
            elif fp.suffix == ".css":
                ctype = "text/css"
            ctype = (ctype or "application/octet-stream") + (
                "; charset=utf-8" if (ctype or "").startswith(("text/", "application/javascript", "application/json")) else ""
            )
            self._send_bytes(fp.read_bytes(), ctype)
            return

        if path == "/api/state":
            try:
                pid = (qs.get("project_id") or [""])[0]
                proj = core.get_project(pid)
                docs = [{"key": d["key"], "label": d["label"], "path": d["path"], "exists": d["exists"]} for d in _memory_docs_for_project(proj)]
                all_projects = core.list_projects()
                top_projects = [p for p in all_projects if not p.get("parent_id")]
                parent_id = proj.get("parent_id") or proj["id"]
                review_groups = [p for p in all_projects if p.get("parent_id") == parent_id]
                parent_proj = next((p for p in all_projects if p["id"] == parent_id), proj)
                anchor_drifted = bool(
                    proj.get("parent_id")
                    and not proj.get("verdict")
                    and (proj.get("parent_anchor_snapshot") or proj.get("anchor_goal") or "") != (parent_proj.get("anchor_goal") or "")
                )
                delivs = _build_deliverables_summary(parent_proj)
                disp_snap = DISPATCHER.get_snapshot(proj["id"], job_limit=40) if DISPATCHER else None
                payload = {
                    "version": PLATFORM_VERSION,
                    "projects": all_projects,
                    "top_projects": top_projects,
                    "review_groups": review_groups,
                    "root_project_id": parent_id,
                    "active_project": proj,
                    "anchor_drifted": anchor_drifted,
                    "parent_anchor_latest": parent_proj.get("anchor_goal") or "",
                    "review_summary": core.list_review_submissions(proj["id"], viewer_id="user") if proj.get("parent_id") else None,
                    "deliverables": delivs,
                    "root_tasks": core.list_tasks(parent_id) if proj.get("parent_id") else None,
                    "recovery_items": core.list_recovery_items(proj["id"], status="pending"),
                    "handoff_verifications": core.list_handoff_verifications(proj["id"], 10),
                    "members": core.list_members(include_disabled=True, project_id=proj["id"]),
                    "directory": core.list_members(include_disabled=True),
                    "status": core.project_status(proj["id"], "user"),
                    "chat": core.read_group_chat(proj["id"], 150, viewer_id="user"),
                    "pending_questions": core.list_pending_questions(proj["id"]),
                    "tasks": {"tasks": core.list_tasks(proj["id"])},
                    "locks": {"locks": core.list_locks(proj["id"])},
                    "worklog": core.list_worklog(proj["id"], 20, viewer_id="user"),
                    "playbook_stats": core.list_playbook(limit=1)["stats"],
                    "dispatch": disp_snap,
                    "steward_badge": _steward_badge_fast(proj, delivs, disp_snap),
                    "memory_docs": docs,
                }
                self._send_json(payload)
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=500)
            return

        if path == "/api/chat/page":
            try:
                pid = (qs.get("project_id") or [""])[0]
                before_id = int((qs.get("before_id") or ["0"])[0] or 0)
                lim = int((qs.get("limit") or ["100"])[0] or 100)
                self._send_json(core.read_group_chat(pid, lim, before_id=before_id, viewer_id="user"))
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if path == "/api/chat/search":
            try:
                pid = (qs.get("project_id") or [""])[0]
                q = (qs.get("q") or [""])[0]
                sender = (qs.get("sender") or [""])[0]
                tid = (qs.get("task_id") or [""])[0]
                mid_q = int((qs.get("msg_id") or ["0"])[0] or 0)
                self._send_json(core.search_group_chat(pid, query=q, sender=sender, task_id=tid, msg_id=mid_q, viewer_id="user"))
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if path == "/api/deliverables":
            try:
                proj = core.get_project((qs.get("project_id") or [""])[0])
                self._send_json(_build_deliverables_summary(proj))
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if path == "/api/steward/state":
            try:
                pid = (qs.get("project_id") or [""])[0]
                inc_arc = (qs.get("include_archived") or ["0"])[0] in ("1", "true", "yes")
                proj = core.get_project(pid)
                parent_proj = core.get_project(proj["parent_id"]) if proj.get("parent_id") else proj
                delivs = _build_deliverables_summary(parent_proj)
                disp_snap = DISPATCHER.get_snapshot(proj["id"], job_limit=40) if DISPATCHER else None
                res = steward_mod.get_steward_state(
                    proj["id"],
                    deliverables=delivs,
                    dispatch_snapshot=disp_snap,
                    include_archived_memories=inc_arc,
                )
                _invalidate_steward_badge(proj["id"])
                self._send_json(res)
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if path == "/api/steward/audit":
            try:
                pid = (qs.get("project_id") or [""])[0]
                proj = core.get_project(pid)
                parent_proj = core.get_project(proj["parent_id"]) if proj.get("parent_id") else proj
                delivs = _build_deliverables_summary(parent_proj)
                disp_snap = DISPATCHER.get_snapshot(proj["id"], job_limit=40) if DISPATCHER else None
                _invalidate_steward_badge(proj["id"])
                self._send_json(steward_mod.run_project_audit(proj["id"], deliverables=delivs, dispatch_snapshot=disp_snap))
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if path == "/api/update/status":
            try:
                ch = str(core.get_platform_config().get("update_channel") or "stable").strip().lower()
                if ch not in ("stable", "beta"):
                    ch = "stable"
                enabled_plugins = [
                    {"id": p["id"], "name": p.get("name_zh") or p["name"], "version": p.get("version") or ""}
                    for p in plugins_mod.list_plugins(include_health=False)
                    if p.get("enabled")
                ]
                self._send_json({
                    "ok": True,
                    "version": PLATFORM_VERSION,
                    "is_prerelease": updater_mod.is_prerelease(PLATFORM_VERSION),
                    "channel": ch,
                    "storage": core.get_storage_info(),
                    "enabled_plugins": enabled_plugins,
                    "beta_isolation_tip": "如需同时并行运行 Stable 与 Beta，请为 Beta 单独指定 KAIRODEN_HOME 与 --port（如 8788）。",
                    "git": updater_mod.get_local_git_info(),
                })
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if path == "/api/plugins":
            try:
                self._send_json({"ok": True, "plugins": plugins_mod.list_plugins()})
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if path == "/api/engines/status":
            try:
                br_kind, br_path = bb.find_browser_exe()
                probe = DISPATCHER.refresh_probe() if DISPATCHER else {}
                cfg_paths = core.get_platform_config().get("engine_paths") or {}
                self._send_json({
                    "ok": True,
                    "os": sys.platform,
                    "probe": probe,
                    "browser": {"available": bool(br_path), "kind": br_kind, "path": br_path},
                    "engine_paths": cfg_paths,
                })
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if path == "/api/recovery":
            try:
                pid = (qs.get("project_id") or [""])[0]
                self._send_json({"items": core.list_recovery_items(pid, status="pending")})
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if path == "/api/member_work":
            if not DISPATCHER:
                self._send_json({"error": "未启用自动调度"}, status=400)
                return
            try:
                pid = (qs.get("project_id") or [""])[0]
                mid = (qs.get("member_id") or [""])[0]
                jid = int((qs.get("job_id") or ["0"])[0] or 0)
                self._send_json(DISPATCHER.get_member_work_view(pid, mid, jid))
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if path == "/api/changelog":
            try:
                meta: dict[str, Any] = {"current_version": PLATFORM_VERSION, "issue_stats": {}, "versions": []}
                if CHANGELOG_JSON_PATH.is_file():
                    meta = json.loads(CHANGELOG_JSON_PATH.read_text(encoding="utf-8", errors="replace"))
                md_txt = CHANGELOG_MD_PATH.read_text(encoding="utf-8", errors="replace") if CHANGELOG_MD_PATH.is_file() else ""
                en_path = HERE / "CHANGELOG.en.md"
                md_en = en_path.read_text(encoding="utf-8", errors="replace") if en_path.is_file() else ""
                meta["markdown"] = md_txt
                meta["markdown_en"] = md_en
                self._send_json(meta)
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=500)
            return

        if path in ("/api/events", "/api/dispatch/log"):
            if not DISPATCHER:
                self._send_json({"error": "未启用自动调度"}, status=400)
                return
            try:
                jid = int((qs.get("job_id") or ["0"])[0])
                self._send_json(DISPATCHER.read_job_events(jid))
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if path == "/api/files":
            try:
                proj = core.get_project((qs.get("project_id") or [""])[0])
                q = (qs.get("q") or [""])[0]
                self._send_json({"files": _list_project_files(proj, q, limit=120)})
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if path == "/api/file/raw":
            try:
                proj = core.get_project((qs.get("project_id") or [""])[0])
                rel = (qs.get("path") or [""])[0]
                as_dl = (qs.get("download") or ["0"])[0] in ("1", "true", "yes")
                fp = _safe_project_file(proj, rel)
                ctype, _ = mimetypes.guess_type(str(fp))
                raw = fp.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", ctype or ("application/pdf" if fp.suffix.lower() == ".pdf" else "application/octet-stream"))
                self.send_header("Content-Length", str(len(raw)))
                disp_type = "attachment" if (as_dl or fp.suffix.lower() in DOWNLOAD_ONLY_EXTS) else "inline"
                safe_fname = quote(fp.name)
                self.send_header("Content-Disposition", f"{disp_type}; filename=\"file{fp.suffix.lower()}\"; filename*=UTF-8''{safe_fname}")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                try:
                    self.wfile.write(raw)
                except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError, OSError):
                    pass
            except FileNotFoundError as exc:
                self._send_json({"error": str(exc)}, status=404)
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if path == "/api/file":
            try:
                proj = core.get_project((qs.get("project_id") or [""])[0])
                rel = (qs.get("path") or [""])[0]
                fp = _safe_project_file(proj, rel)
                sz = fp.stat().st_size
                ext = fp.suffix.lower()
                rel_posix = fp.relative_to(Path(proj["root_path"]).resolve()).as_posix()
                raw_url = f"/api/file/raw?project_id={quote(proj['id'], safe='')}&path={quote(rel_posix, safe='')}"
                dl_url = raw_url + "&download=1"
                if ext == ".pdf":
                    self._send_json({"path": rel_posix, "name": fp.name, "ext": ext, "size": sz, "preview_type": "pdf", "raw_url": raw_url, "download_url": dl_url})
                    return
                if ext in IMAGE_PREVIEW_EXTS:
                    self._send_json({"path": rel_posix, "name": fp.name, "ext": ext, "size": sz, "preview_type": "image", "raw_url": raw_url, "download_url": dl_url})
                    return
                if ext in DOWNLOAD_ONLY_EXTS or ext not in ALLOWED_PREVIEW_EXTS:
                    self._send_json({"path": rel_posix, "name": fp.name, "ext": ext, "binary": True, "size": sz, "preview_type": "download", "download_url": dl_url, "content": f"归档/二进制文件（{fp.name}，{sz / 1024:.1f} KB），可点击上方按钮直接下载到本地。"})
                    return
                max_bytes = 512 * 1024
                with fp.open("rb") as f:
                    raw = f.read(max_bytes + 1)
                truncated = len(raw) > max_bytes
                txt = raw[:max_bytes].decode("utf-8", errors="replace")
                self._send_json({
                    "path": rel_posix,
                    "name": fp.name,
                    "ext": ext,
                    "size": sz,
                    "truncated": truncated,
                    "download_url": dl_url,
                    "content": txt,
                })
            except FileNotFoundError as exc:
                self._send_json({"error": str(exc)}, status=404)
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if path == "/api/browser/status":
            try:
                pid = (qs.get("project_id") or [""])[0]
                self._send_json(bb.status(pid))
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if path == "/api/browser/screenshot":
            try:
                pid = core.get_project((qs.get("project_id") or [""])[0])["id"]
                tabs = bb.status(pid)["tabs"]
                if not tabs:
                    self._send_json({"error":"当前群没有可预览标签页"}, status=404)
                    return
                raw = bb.screenshot_bytes(tab_id=tabs[0]["id"])
                self._send_bytes(raw, "image/png", 200)
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if path == "/api/browser/downloads":
            try:
                pid = (qs.get("project_id") or [""])[0]
                proj = core.get_project(pid)
                added = bb.scan_new_downloads(proj["id"])
                self._send_json({"downloads": core.list_downloads(proj["id"], 50), "newly_detected": added, "download_dir": str(bb.default_download_dir(proj["id"]))})
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if path == "/api/worklog":
            try:
                proj = core.get_project((qs.get("project_id") or [""])[0])
                self._send_json({"worklog": core.list_worklog(proj["id"], 40)})
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if path == "/api/literature":
            try:
                proj = core.get_project((qs.get("project_id") or [""])[0])
                ver_dir = (qs.get("ver_dir") or [""])[0]
                out = _load_literature_index(proj)
                out["manuscript"] = _load_manuscript_citations(proj, ver_dir)
                self._send_json(out)
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if path == "/api/playbook":
            try:
                tr = (qs.get("track") or [""])[0]
                st = (qs.get("status") or [""])[0]
                inc_arc = (qs.get("include_archive") or ["0"])[0] in ("1", "true", "yes")
                q = (qs.get("q") or [""])[0]
                self._send_json(core.list_playbook(track=tr, status=st, include_archive=inc_arc, query=q, limit=150))
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if path == "/api/memory":
            try:
                proj = core.get_project((qs.get("project_id") or [""])[0])
                key = ((qs.get("doc") or [""])[0]).strip().upper()
                doc = next((d for d in _memory_docs_for_project(proj) if d["key"] == key), None)
                if not doc:
                    self._send_json({"error": "未知文档"}, status=400)
                    return
                fp: Path = doc["_abs"]
                txt = fp.read_text(encoding="utf-8", errors="replace") if fp.exists() else ""
                self._send_json({"key": key, "label": doc["label"], "path": doc["path"], "content": txt})
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        self._send_json({"error": "Not found"}, status=404)

    def do_POST(self) -> None:  # noqa: N802
        if not self._origin_ok():
            self._send_json({"error": "Forbidden origin"}, status=403)
            return
        path = urlparse(self.path).path
        try:
            body = self._read_json()

            if path == "/api/shutdown":
                self._send_json({"ok": True, "message": "shutting down"})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return

            if path == "/api/projects":
                proj = core.create_project(
                    name=str(body.get("name") or ""),
                    root_path=str(body.get("root_path") or ""),
                    project_id=str(body.get("id") or ""),
                    readonly_paths=str(body.get("readonly_paths") or ""),
                )
                self._send_json({"ok": True, "project": proj})
                return

            if path == "/api/projects/switch":
                proj = core.get_project(str(body.get("project_id") or ""))
                core.set_platform_config({"active_project_id": proj["id"]})
                self._send_json({"ok": True, "project": proj})
                return

            if path == "/api/reviews":
                auto_wake = bool(body.get("auto_wake", False))
                revs = body.get("reviewers") if isinstance(body.get("reviewers"), list) else ([str(body.get("reviewer") or "")] if body.get("reviewer") else [])
                rmode = str(body.get("review_mode") or ("blind_parallel" if len(revs) >= 2 else "single"))
                ffiles = body.get("frozen_files") if isinstance(body.get("frozen_files"), list) else None
                rlabel = str(body.get("round_label") or "")
                review = core.create_review(
                    str(body["project_id"]), str(body.get("task_id") or ""),
                    str(body.get("brief") or ""), reviewer=revs[0] if revs else "",
                    reviewers=revs, review_mode=rmode, frozen_files=ffiles, round_label=rlabel,
                )
                rev_targets = json.loads(review.get("review_reviewers_json") or "[]") or [review["current_lead"]]
                if auto_wake:
                    core.post_message(
                        review["id"], "user", rev_targets, "独立审核委托",
                        "请按本群委托与冻结材料清单独立逐项核验，并使用 `submit_review_report` 提交正式结构化审稿报告。",
                        force_parallel=(rmode == "blind_parallel"),
                    )
                else:
                    mode_txt = f"背对背盲审（{len(rev_targets)} 人隔离）" if rmode == "blind_parallel" else f"单人独立审核（主审 @{review['current_lead']}）"
                    msg_res = core.post_message(
                        review["id"], "system", ["all"], "审核群已就绪 · 等待吩咐",
                        f"模式：{mode_txt}。审稿员尚未唤醒，请先在下方补充审核重点、指定材料与禁忌，发送后即可启动。",
                        intent="fyi",
                    )
                    if msg_res.get("message_id"):
                        disp_mod.suppress_message(int(msg_res["message_id"]))
                self._send_json({"project": review, "auto_woken": auto_wake})
                return
            if path == "/api/playbook":
                action = str(body.get("action") or "upsert").strip().lower()
                if action in ("upsert", "create", "update"):
                    self._send_json(core.upsert_playbook_item(body, actor="user"))
                elif action == "approve":
                    self._send_json(core.set_playbook_status(int(body["id"]), "active", str(body.get("reason") or "PI 审批通过"), "user"))
                elif action == "withdraw":
                    self._send_json(core.set_playbook_status(int(body["id"]), "pending", str(body.get("reason") or "PI 撤回至待审"), "user"))
                elif action == "archive":
                    self._send_json(core.set_playbook_status(int(body["id"]), "archived", str(body.get("reason") or "PI 移入归档"), "user"))
                elif action == "restore":
                    self._send_json(core.set_playbook_status(int(body["id"]), "active", str(body.get("reason") or "从归档恢复"), "user"))
                elif action == "merge":
                    self._send_json(core.merge_playbook_items(
                        target_id=int(body["target_id"]),
                        source_id=int(body["source_id"]),
                        title=str(body.get("title") or ""),
                        rule=str(body.get("rule") or ""),
                        when_to_question=str(body.get("when_to_question") or ""),
                        tags=str(body.get("tags") or ""),
                        reason=str(body.get("reason") or ""),
                        actor="user",
                    ))
                elif action == "delete":
                    self._send_json(core.delete_playbook_item(int(body["id"])))
                else:
                    raise ValueError(f"未知操作：{action}")
                _invalidate_steward_badge()
                return
            if path == "/api/steward/ask":
                pid = str(body.get("project_id") or "")
                proj = core.get_project(pid)
                parent_proj = core.get_project(proj["parent_id"]) if proj.get("parent_id") else proj
                delivs = _build_deliverables_summary(parent_proj)
                disp_snap = DISPATCHER.get_snapshot(proj["id"], job_limit=40) if DISPATCHER else None
                res = steward_mod.ask_steward(
                    project_id=proj["id"],
                    prompt=str(body.get("prompt") or ""),
                    context_kind=str(body.get("context_kind") or "chat"),
                    context_ref=str(body.get("context_ref") or ""),
                    deliverables=delivs,
                    dispatch_snapshot=disp_snap,
                    lang=str(body.get("lang") or "zh"),
                )
                _invalidate_steward_badge(proj["id"])
                self._send_json(res)
                return
            if path == "/api/steward/proposal":
                res = steward_mod.execute_proposal(
                    int(body["id"]),
                    decision=str(body.get("decision") or "approve"),
                    suppress_fn=disp_mod.suppress_message,
                    dispatcher=DISPATCHER,
                )
                _invalidate_steward_badge()
                self._send_json(res)
                return
            if path == "/api/messages/dismiss":
                pid = str(body.get("project_id") or "")
                res = core.dismiss_alert_message(
                    pid,
                    int(body["message_id"]),
                    reason=str(body.get("reason") or "PI 已确认忽略"),
                )
                _invalidate_steward_badge(pid)
                self._send_json(res)
                return
            if path == "/api/steward/config":
                res = steward_mod.update_steward_config(body)
                _invalidate_steward_badge()
                self._send_json({"ok": True, "config": res})
                return
            if path == "/api/steward/test":
                self._send_json(steward_mod.test_steward_connection())
                return
            if path == "/api/steward/compact":
                pid = str(body.get("project_id") or "")
                self._send_json(steward_mod.compact_memory_now(pid, force=bool(body.get("force", True))))
                return
            if path == "/api/steward/memory":
                act = str(body.get("action") or "upsert").strip().lower()
                if act in ("upsert", "create", "update"):
                    self._send_json({"ok": True, "memory": core.upsert_steward_memory(body)})
                elif act == "archive":
                    self._send_json({"ok": True, "memory": core.set_steward_memory_status(int(body["id"]), "archived")})
                elif act == "restore":
                    self._send_json({"ok": True, "memory": core.set_steward_memory_status(int(body["id"]), "active")})
                else:
                    raise ValueError(f"未知记忆操作：{act}")
                return
            if path == "/api/update/check":
                repo = str(body.get("repo") or "").strip()
                channel = str(body.get("channel") or "").strip().lower()
                updates: dict[str, Any] = {}
                if "repo" in body:
                    updates["update_repo"] = repo
                if channel in ("stable", "beta"):
                    updates["update_channel"] = channel
                if updates:
                    core.set_platform_config(updates)
                self._send_json(updater_mod.check_for_updates(PLATFORM_VERSION, repo=repo, channel=channel))
                return
            if path == "/api/update/apply":
                conn = core.get_conn()
                try:
                    active_cnt = int(conn.execute("SELECT COUNT(*) FROM dispatch_jobs WHERE status IN ('queued','running')").fetchone()[0])
                finally:
                    conn.close()
                plan = body.get("plan") if isinstance(body.get("plan"), dict) else None
                channel = str(body.get("channel") or "").strip().lower()
                self._send_json(updater_mod.apply_git_update(plan=plan, channel=channel, active_jobs=active_cnt))
                return
            if path == "/api/engines/paths":
                paths_map = body.get("engine_paths") if isinstance(body.get("engine_paths"), dict) else body
                core.set_platform_config({"engine_paths": paths_map})
                probe = DISPATCHER.refresh_probe() if DISPATCHER else {}
                br_kind, br_path = bb.find_browser_exe()
                self._send_json({
                    "ok": True,
                    "engine_paths": core.get_platform_config().get("engine_paths") or {},
                    "probe": probe,
                    "browser": {"available": bool(br_path), "kind": br_kind, "path": br_path},
                })
                return
            if path == "/api/reviews/submit":
                self._send_json(core.submit_review_report(
                    project_id=str(body["project_id"]),
                    reviewer_id=str(body.get("reviewer_id") or body.get("member_id") or ""),
                    verdict=str(body.get("verdict") or ""),
                    body=str(body.get("body") or ""),
                    checked_scope=str(body.get("checked_scope") or ""),
                    unchecked_items=str(body.get("unchecked_items") or ""),
                    methods_used=str(body.get("methods_used") or ""),
                    sample_ratio=str(body.get("sample_ratio") or ""),
                    evidence_locations=str(body.get("evidence_locations") or ""),
                    depth_tags=list(body.get("depth_tags") or []),
                    target_files=list(body.get("target_files") or []),
                    target_label=str(body.get("target_label") or ""),
                ))
                return
            if path == "/api/reviews/reveal":
                self._send_json(core.reveal_blind_review(str(body["project_id"])))
                return
            if path == "/api/reviews/publish":
                sub_ids = body.get("submission_ids") if isinstance(body.get("submission_ids"), list) else None
                self._send_json(core.publish_review(
                    str(body["project_id"]),
                    message_id=int(body.get("message_id") or 0),
                    verdict=str(body.get("verdict") or ""),
                    submission_ids=sub_ids,
                    override_reason=str(body.get("override_reason") or ""),
                ))
                return
            if path == "/api/reviews/clarify":
                self._send_json(core.clarify_review_verdict(str(body["project_id"]), str(body["verdict"]), str(body.get("reason") or "")))
                return
            if path == "/api/reviews/sync_anchor":
                self._send_json(core.sync_review_anchor(str(body["project_id"]), str(body.get("action") or "sync")))
                return
            if path == "/api/recovery":
                action = str(body.get("action") or "").strip().lower()
                if action == "resume":
                    if not DISPATCHER:
                        raise ValueError("未启用自动调度")
                    self._send_json(DISPATCHER.resume_recovery_item(int(body["id"])))
                elif action == "resume_all":
                    if not DISPATCHER:
                        raise ValueError("未启用自动调度")
                    items = core.list_recovery_items(str(body.get("project_id") or ""), status="pending")
                    resumed = []
                    for it in items:
                        if not it.get("already_delivered"):
                            try:
                                resumed.append(DISPATCHER.resume_recovery_item(it["id"]))
                            except Exception:
                                pass
                        else:
                            core.mark_recovery_item(it["id"], "dismissed")
                    self._send_json({"ok": True, "resumed": resumed})
                elif action == "dismiss":
                    self._send_json(core.mark_recovery_item(int(body["id"]), "dismissed"))
                elif action == "dismiss_all":
                    for it in core.list_recovery_items(str(body.get("project_id") or ""), status="pending"):
                        core.mark_recovery_item(it["id"], "dismissed")
                    self._send_json({"ok": True})
                else:
                    raise ValueError(f"未知恢复动作：{action}")
                return
            if path == "/api/task_archive":
                self._send_json(core.set_task_archived(str(body["project_id"]), str(body["task_id"]), bool(body.get("archived", True))))
                return
            if path == "/api/mission/edit":
                proj = core.edit_project_mission(
                    project_id=str(body.get("project_id") or ""),
                    mission=str(body.get("mission") or ""),
                    lead=str(body.get("lead") or ""),
                    anchor=body.get("anchor"),
                    version_label=body.get("version_label"),
                    bump_round=bool(body.get("bump_round", False)),
                )
                self._send_json({"ok": True, "project": proj})
                return

            if path == "/api/members":
                m = core.upsert_member(body)
                if DISPATCHER and m["enabled"]:
                    with DISPATCHER._lock:
                        DISPATCHER._ensure_worker_locked(m["id"])
                self._send_json({"ok": True, "member": m})
                return

            if path == "/api/members/clone":
                src = core.get_member(str(body.get("source_id") or body.get("id") or ""))
                if not src:
                    raise ValueError("未找到要克隆的成员")
                new_payload = dict(src)
                new_payload["is_new"] = True
                new_payload["id"] = str(body.get("new_id") or f"{src['id']}-copy")
                new_payload["name"] = str(body.get("name") or f"{src['name']} 副本")
                if body.get("model") is not None:
                    new_payload["model"] = str(body["model"])
                if body.get("effort") is not None:
                    new_payload["effort"] = str(body["effort"])
                if body.get("role_tag") is not None:
                    new_payload["role_tag"] = str(body["role_tag"])
                if body.get("avatar_color") is not None:
                    new_payload["avatar_color"] = str(body["avatar_color"])
                if body.get("avatar_text") is not None:
                    new_payload["avatar_text"] = str(body["avatar_text"])
                new_payload["sort_order"] = int(src.get("sort_order") or 50) + 5
                new_payload["enabled"] = True
                m = core.upsert_member(new_payload)
                if DISPATCHER:
                    with DISPATCHER._lock:
                        DISPATCHER._ensure_worker_locked(m["id"])
                self._send_json({"ok": True, "member": m})
                return

            if path == "/api/members/delete":
                self._send_json(core.delete_member(str(body.get("id") or body.get("member_id") or "")))
                return

            if path == "/api/assign_lead":
                pid = str(body.get("project_id") or "")
                lead_id = str(body.get("lead_id") or body.get("agent") or "")
                mission = str(body.get("mission") or "")
                auto_wake = bool(body.get("auto_wake", True))
                if DISPATCHER:
                    with DISPATCHER._poll_lock:
                        res = core.set_lead(pid, lead_id, mission, updated_by="user", announce=True)
                        if not auto_wake and res.get("announcement_id"):
                            disp_mod.suppress_message(int(res["announcement_id"]))
                else:
                    res = core.set_lead(pid, lead_id, mission, updated_by="user", announce=True)
                self._send_json(res)
                return

            if path == "/api/chat":
                pid = str(body.get("project_id") or "")
                recs = body.get("recipients") if body.get("recipients") is not None else body.get("recipient", "all")
                reply_to = int(body["reply_to_id"]) if body.get("reply_to_id") else None
                auto_wake = bool(body.get("auto_wake", True))
                force_parallel = bool(body.get("force_parallel", False))
                req_intent = str(body.get("intent") or "").strip().lower()
                raw_mode = str(body.get("interject_mode") or "").strip().lower()
                legacy_steer = body.get("steer")
                if raw_mode in ("auto", "interrupt", "inject", "queue"):
                    interject_mode = raw_mode
                elif legacy_steer is True:
                    interject_mode = "interrupt"
                elif legacy_steer is False:
                    interject_mode = "queue"
                else:
                    interject_mode = "auto"

                if DISPATCHER:
                    with DISPATCHER._poll_lock:
                        proj_pre = core.get_project(pid)
                        is_sealed_review = bool(proj_pre.get("parent_id") and proj_pre.get("verdict"))
                        res = core.post_message(
                            project_id=pid,
                            sender="user",
                            recipients=recs,
                            subject=str(body.get("subject") or ""),
                            body=str(body.get("body") or ""),
                            task_id=str(body.get("task_id") or ""),
                            message_type="note",
                            reply_to_id=reply_to,
                            force_parallel=force_parallel or (proj_pre.get("review_mode") == "blind_parallel"),
                            intent=req_intent,
                        )
                        msg_id = int(res.get("message_id") or 0)
                        pid = proj_pre["id"]
                        eff_intent = res.get("intent") or "action"
                        running_now = set(DISPATCHER.running_in(pid))
                        enabled_members = core.list_members(include_disabled=False, project_id=pid)
                        enabled_ids = [m["id"] for m in enabled_members if (m.get("health_state") or "ok") == "ok"]
                        skipped_members = [
                            {"id": m["id"], "name": m["name"], "reason": m.get("health_note") or m.get("health_state")}
                            for m in enabled_members if (m.get("health_state") or "ok") != "ok"
                        ]
                        if "all" in res["recipients"]:
                            inline = core.extract_inline_mentions(f"{res['subject']}\n{body.get('body') or ''}")
                            resolved_targets = [x for x in inline if x in enabled_ids] if inline else enabled_ids
                        else:
                            resolved_targets = [r for r in res["recipients"] if r in enabled_ids]

                        lead = proj_pre["current_lead"]
                        cfg = core.get_platform_config()
                        eff_parallel = force_parallel or (proj_pre.get("review_mode") == "blind_parallel")
                        auto_wake = auto_wake and cfg["auto_enabled"] and (eff_intent == "action") and (not is_sealed_review)
                        routing_mode = "parallel"
                        if not eff_parallel and cfg.get("prefer_lead_on_multi") and len(resolved_targets) >= 2 and lead in resolved_targets:
                            resolved_targets = [lead]
                            routing_mode = "lead_first"
                        elif not auto_wake:
                            routing_mode = "sealed_review" if is_sealed_review else ("fyi_no_wake" if eff_intent != "action" else "record_only")
                        running_targets = [t for t in resolved_targets if t in running_now]
                        if auto_wake and interject_mode == "inject" and running_targets:
                            conn = core.get_conn()
                            try:
                                conn.execute("UPDATE messages SET inject_targets=? WHERE id=?", (json.dumps(running_targets), msg_id))
                            finally:
                                conn.close()
                        idle_targets = [t for t in resolved_targets if t not in running_now]
                        should_interrupt = auto_wake and bool(running_targets) and interject_mode in ("auto", "interrupt")

                        if (not auto_wake or should_interrupt) and msg_id:
                            disp_mod.suppress_message(msg_id)

                        res["dispatched_members"] = resolved_targets if auto_wake else []
                        res["skipped_members"] = skipped_members
                        res["routing_mode"] = routing_mode
                        res["sealed_review"] = is_sealed_review

                    if should_interrupt and msg_id:
                        proj = core.get_project(pid)
                        msg_obj = {
                            "id": msg_id,
                            "sender": "user",
                            "recipients": res["recipients"],
                            "subject": res["subject"],
                            "body": str(body.get("body") or ""),
                            "task_id": str(body.get("task_id") or ""),
                        }
                        steered = [DISPATCHER.steer_member(proj["id"], tid, msg_obj) for tid in running_targets]
                        queued_idle = []
                        for tid in idle_targets:
                            m_obj = core.get_member(tid)
                            if m_obj:
                                pr = disp_mod.build_prompt(m_obj, proj, "mention", msg_obj)
                                qjid = DISPATCHER._enqueue_job(
                                    project_id=proj["id"],
                                    member_id=tid,
                                    engine=m_obj["engine"],
                                    role="mention",
                                    trigger_msg_id=msg_id,
                                    task_id=str(body.get("task_id") or ""),
                                    round_id=proj["current_round_id"] or "R0",
                                    hop_depth=0,
                                    prompt=pr,
                                )
                                queued_idle.append({"member_id": tid, "job_id": qjid})
                        res["steered"] = steered
                        res["steered_members"] = running_targets
                        res["queued_idle"] = queued_idle
                        res["interject_applied"] = "interrupt"
                    elif auto_wake and running_targets and interject_mode == "inject":
                        res["interject_applied"] = "inject"
                        res["injected_members"] = running_targets
                    else:
                        res["interject_applied"] = "queue" if running_targets else "normal"
                else:
                    res = core.post_message(
                        project_id=pid,
                        sender="user",
                        recipients=recs,
                        subject=str(body.get("subject") or ""),
                        body=str(body.get("body") or ""),
                        task_id=str(body.get("task_id") or ""),
                        message_type="note",
                        reply_to_id=reply_to,
                        force_parallel=force_parallel,
                    )
                self._send_json(res)
                return

            if path == "/api/members/health":
                mid = str(body.get("member_id") or body.get("id") or "")
                hs = str(body.get("health_state") or "ok")
                note = str(body.get("note") or "")
                self._send_json({"ok": True, "member": core.set_member_health(mid, hs, note, failures=0 if hs == "ok" else None)})
                return

            if path == "/api/worklog":
                self._send_json(
                    core.add_worklog(
                        project_id=str(body.get("project_id") or ""),
                        member_id=str(body.get("member_id") or "user"),
                        task_id=str(body.get("task_id") or ""),
                        summary=str(body.get("summary") or ""),
                        artifacts=str(body.get("artifacts") or ""),
                        verified_facts=str(body.get("verified_facts") or ""),
                        next_step=str(body.get("next_step") or ""),
                    )
                )
                return

            if path == "/api/browser/launch":
                self._send_json(bb.launch(str(body.get("url") or ""), str(body.get("project_id") or ""), bring_front=True))
                return
            if path == "/api/browser/open":
                member = str(body.get("member_id") or "")
                if member:
                    project = core.get_project(str(body["project_id"]))
                    core.require_room(project, member)
                    tab = core.get_member_tab(project["id"]+"::"+member)
                    if tab and bb.is_running():
                        focused = bb.switch_tab(tab, member_id=project["id"]+"::"+member)
                        if focused["ok"]:
                            self._send_json(focused)
                            return
                pid = core.get_project(str(body.get("project_id") or ""))["id"]
                self._send_json(bb.open_url(str(body.get("url") or ""), new_tab=bool(body.get("new_tab", False)), project_id=pid,
                                            member_id=pid+"::"+(member or "user"), bring_front=bool(body.get("bring_front", True))))
                return
            if path == "/api/browser/close":
                self._send_json(bb.close_browser())
                return

            if path == "/api/answer_question":
                pid = str(body.get("project_id") or "")
                mid = int(body.get("message_id") or 0)
                reply = str(body.get("reply") or "").strip()
                self._send_json(core.resolve_question(pid, mid, reply))
                return

            if path == "/api/task_create":
                pid = str(body.get("project_id") or "")
                self._send_json(
                    core.upsert_task(
                        project_id=pid,
                        title=str(body.get("title") or ""),
                        owner=str(body.get("owner") or "antigravity"),
                        status=str(body.get("status") or "todo"),
                        priority=str(body.get("priority") or "P1"),
                        description=str(body.get("description") or ""),
                        scope_paths=str(body.get("scope_paths") or ""),
                        acceptance=str(body.get("acceptance") or ""),
                        updated_by="user",
                    )
                )
                return

            if path == "/api/task_status":
                pid = str(body.get("project_id") or "")
                tid = str(body.get("task_id") or "").strip()
                new_st = str(body.get("status") or "").strip().lower()
                wake = bool(body.get("wake", False))
                reason = str(body.get("reason") or "").strip()
                tasks = core.list_tasks(pid)
                match = next((t for t in tasks if t["id"] == tid), None)
                if not match:
                    self._send_json({"error": f"未找到任务 {tid}"}, status=404)
                    return
                res = core.upsert_task(
                    project_id=pid,
                    task_id=tid,
                    title=str(body.get("title") or match["title"]),
                    owner=str(body.get("owner") or match["owner"]),
                    status=new_st,
                    priority=str(body.get("priority") or match["priority"]),
                    updated_by="user",
                    summary=reason if reason else match["summary"],
                )
                if wake and core.get_member(res["task"]["owner"]):
                    core.post_message(
                        project_id=pid,
                        sender="user",
                        recipients=[res["task"]["owner"]],
                        subject=f"[退回修改] {tid} {res['task']['title']}",
                        body=reason or "请根据验收标准补充修改后重新提交。",
                        task_id=tid,
                        message_type="task",
                    )
                self._send_json(res)
                return

            if path == "/api/memory":
                proj = core.get_project(str(body.get("project_id") or ""))
                key = str(body.get("key") or "").strip().upper()
                doc = next((d for d in _memory_docs_for_project(proj) if d["key"] == key), None)
                if not doc:
                    self._send_json({"error": "不允许修改此文档"}, status=400)
                    return
                fp: Path = doc["_abs"]
                core.atomic_write_text(fp, str(body.get("content") or ""))
                self._send_json({"ok": True, "key": key, "saved_at": core.now_iso()})
                return

            if path == "/api/plugins/register":
                self._send_json({"ok": True, "plugin": plugins_mod.register_plugin(str(body.get("path") or ""), enabled=bool(body.get("enabled", True)))})
                return
            if path == "/api/plugins/toggle":
                self._send_json({"ok": True, "plugin": plugins_mod.set_plugin_enabled(str(body.get("id") or ""), bool(body.get("enabled", True)), confirm_changes=bool(body.get("confirm_changes", False)))})
                return
            if path == "/api/plugins/remove":
                self._send_json(plugins_mod.remove_plugin(str(body.get("id") or "")))
                return
            if path == "/api/plugins/start_ui":
                self._send_json(plugins_mod.start_plugin_ui(str(body.get("id") or ""), confirm_changes=bool(body.get("confirm_changes", False))))
                return
            if path == "/api/plugins/stop_ui":
                self._send_json(plugins_mod.stop_plugin_ui(str(body.get("id") or "")))
                return

            if path == "/api/lock/release":
                pid = str(body.get("project_id") or "")
                self._send_json(core.unlock_path(pid, "user", str(body.get("rel_path") or "")))
                return

            if not DISPATCHER:
                self._send_json({"error": "当前未启用自动调度"}, status=400)
                return

            if path == "/api/dispatch/config":
                self._send_json(core.set_platform_config(body))
                return
            if path == "/api/dispatch/probe":
                self._send_json(DISPATCHER.refresh_probe())
                return
            if path == "/api/dispatch/ping":
                target = str(body.get("member_id") or body.get("agent") or "").strip() or None
                self._send_json(DISPATCHER.live_ping(target, str(body.get("project_id") or "")))
                return
            if path == "/api/dispatch/wake":
                self._send_json(
                    DISPATCHER.manual_wake(
                        project_id=str(body.get("project_id") or ""),
                        member_id=str(body.get("member_id") or body.get("agent") or ""),
                        role=str(body.get("role") or ""),
                        extra_note=str(body.get("note") or ""),
                        task_id=str(body.get("task_id") or ""),
                    )
                )
                return
            if path == "/api/dispatch/cancel_member":
                self._send_json(DISPATCHER.cancel_member(str(body.get("member_id") or body.get("agent") or ""),core.get_project(str(body.get("project_id") or ""))["id"]))
                return
            if path == "/api/dispatch/cancel_job":
                self._send_json(DISPATCHER.cancel_job(int(body.get("job_id") or 0)))
                return
            if path == "/api/dispatch/retry_job":
                self._send_json(DISPATCHER.retry_job(int(body.get("job_id") or 0)))
                return
            if path == "/api/dispatch/reset_session":
                pid = str(body.get("project_id") or "")
                target = str(body.get("member_id") or body.get("agent") or "").strip() or None
                self._send_json(DISPATCHER.reset_session(pid, target))
                return
            if path == "/api/dispatch/compact_session":
                self._send_json(DISPATCHER.compact_and_reset_session(str(body.get("project_id") or ""), str(body.get("member_id") or body.get("agent") or "")))
                return
            if path == "/api/dispatch/cleanup_logs":
                self._send_json(DISPATCHER.cleanup_logs_now())
                return
            if path == "/api/dispatch/open_terminal":
                self._send_json(
                    DISPATCHER.open_member_terminal(
                        str(body.get("project_id") or ""),
                        str(body.get("member_id") or body.get("agent") or ""),
                    )
                )
                return

            self._send_json({"error": "Not found"}, status=404)
        except Exception as exc:
            self._send_json({"error": str(exc)}, status=400)


def main() -> int:
    global DISPATCHER
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            try:
                s.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass

    parser = argparse.ArgumentParser(description="Kairoden Lab Multi-Agent Platform")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--open", action="store_true")
    parser.add_argument("--no-dispatch", action="store_true")
    args = parser.parse_args()

    core.init_db()
    url = f"http://127.0.0.1:{args.port}/"
    if not _acquire_single_instance_lock(args.port):
        print(f"[Kairoden Lab] Platform is already running on {url} (single-instance lock active)")
        if args.open:
            threading.Timer(0.1, lambda: webbrowser.open(url)).start()
            time.sleep(0.3)
        return 0
    try:
        server = ExclusiveThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    except OSError:
        _release_single_instance_lock()
        print(f"[Kairoden Lab] Already running on {url}")
        if args.open:
            threading.Timer(0.1, lambda: webbrowser.open(url)).start()
            time.sleep(0.3)
        return 0

    try:
        PID_FILE.parent.mkdir(parents=True, exist_ok=True)
        PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
    except OSError:
        pass

    if not args.no_dispatch:
        DISPATCHER = disp_mod.AutoDispatcher()
        DISPATCHER.start()

    print(f"[Kairoden Lab] Platform v{PLATFORM_VERSION} started: {url} ({'board-only' if args.no_dispatch else 'auto-dispatch enabled'})")
    print(f"[Kairoden Lab] Data dir ({core.HOME_SOURCE}): {core.DATA_DIR}")
    print("[Kairoden Lab] Stop via UI '关闭平台', stop bat, or Ctrl+C.")
    if args.open:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if DISPATCHER:
            DISPATCHER.stop()
        server.server_close()
        _release_single_instance_lock()
        try:
            PID_FILE.unlink(missing_ok=True)
        except OSError:
            pass
        print("[Kairoden Lab] Server stopped cleanly.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
