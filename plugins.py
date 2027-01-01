#!/usr/bin/env python3
"""Optional extension plugin host for Kairoden Lab (pure Python stdlib).

Hardening guarantees (v0.8.2.0-beta.4):
- Zero coupling: plugins live outside the repo and register in `<DATA_DIR>/plugins.json`.
- Manifest digest tracking (`KL-02`): records SHA-256 + approved commands at register time.
  Modified manifests/commands require explicit `confirm_changes=True` before launching.
- Complete disable (`KL-02`): disabled plugins cannot launch UI or spawn MCP proxies, and
  do not get health-probed (managed orphan UI PIDs are still surfaced with a stop button).
- Bounded RPC timeouts & error isolation (`KL-03`): queue-based stdout reader thread,
  sanitized stderr ring buffer, explicit per-phase timeouts, and `last_error` reporting so
  one slow/broken plugin never hangs built-in `emc-team` tools.
"""

from __future__ import annotations

import atexit
import collections
import hashlib
import json
import os
import queue
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import core

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
_REGISTRY_LOCK = threading.Lock()
_UI_PROCS: dict[str, subprocess.Popen[bytes]] = {}
_MCP_PROCS: dict[str, dict[str, Any]] = {}
_PLUGIN_ERRORS: dict[str, str] = {}

INIT_TIMEOUT_SEC = float(os.getenv("KAIRODEN_PLUGIN_INIT_TIMEOUT") or 8.0)
LIST_TIMEOUT_SEC = float(os.getenv("KAIRODEN_PLUGIN_LIST_TIMEOUT") or 8.0)
CALL_TIMEOUT_SEC = float(os.getenv("KAIRODEN_PLUGIN_CALL_TIMEOUT") or 30.0)


def _registry_path() -> Path:
    return core.DATA_DIR / "plugins.json"


def _load_registry() -> list[dict[str, Any]]:
    p = _registry_path()
    if not p.is_file():
        return []
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        items = raw.get("plugins") if isinstance(raw, dict) else raw
        return [x for x in (items or []) if isinstance(x, dict) and x.get("id") and x.get("path")]
    except Exception:
        return []


def _save_registry(items: list[dict[str, Any]]) -> None:
    p = _registry_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"plugins": items}, ensure_ascii=False, indent=2), encoding="utf-8")


def _resolve_cmd(cmd: list[str]) -> list[str]:
    if not cmd:
        return []
    out = [str(x) for x in cmd]
    if out[0].lower() in ("python", "python3"):
        out[0] = sys.executable
    return out


def _manifest_digest(data: dict[str, Any], raw_bytes: bytes) -> str:
    canonical = json.dumps(
        {
            "id": data.get("id"),
            "version": data.get("version"),
            "mcp_command": data.get("mcp_command"),
            "ui_command": data.get("ui_command"),
            "tools": sorted(data.get("tools") or []),
            "raw_sha": hashlib.sha256(raw_bytes).hexdigest(),
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]


def read_manifest(plugin_dir: str | Path) -> dict[str, Any]:
    d = Path(plugin_dir).expanduser().resolve()
    mf = d / "kairoden_plugin.json"
    if not mf.is_file():
        raise FileNotFoundError(f"未找到插件清单文件：{mf}")
    raw_bytes = mf.read_bytes()
    data = json.loads(raw_bytes.decode("utf-8"))
    pid = str(data.get("id") or "").strip()
    name = str(data.get("name") or pid).strip()
    if not pid:
        raise ValueError("kairoden_plugin.json 缺少有效的 'id' 字段")
    data["id"] = pid
    data["name"] = name
    data["path"] = str(d)
    data["_sha256"] = _manifest_digest(data, raw_bytes)
    return data


def _is_manifest_changed(reg: dict[str, Any], mf: dict[str, Any]) -> bool:
    approved = str(reg.get("approved_sha256") or "")
    if not approved:
        return False
    return approved != str(mf.get("_sha256") or "")


def _check_health(url: str, timeout: float = 0.6) -> bool:
    if not url:
        return False
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url, timeout=timeout) as resp:
            return 200 <= resp.status < 300
    except Exception:
        return False


def _sanitize_stderr_line(text: str) -> str:
    s = (text or "").strip().replace("\r", " ").replace("\n", " ")
    if len(s) > 240:
        s = s[:237] + "..."
    return s


def list_plugins(include_health: bool = True) -> list[dict[str, Any]]:
    with _REGISTRY_LOCK:
        regs = _load_registry()
    out: list[dict[str, Any]] = []
    for r in regs:
        pid = r["id"]
        pdir = Path(r["path"])
        enabled = bool(r.get("enabled", True))
        try:
            mf = read_manifest(pdir)
            valid = True
            err = ""
        except Exception as exc:
            mf = {"id": pid, "name": r.get("name") or pid, "path": str(pdir), "tools": [], "version": "", "_sha256": ""}
            valid = False
            err = str(exc)
        changed = valid and _is_manifest_changed(r, mf)
        proc = _UI_PROCS.get(pid)
        managed_alive = bool(proc and proc.poll() is None)
        # Do NOT probe health endpoints for disabled plugins; report only managed process liveness.
        if enabled and include_health and valid and mf.get("health_url"):
            ui_running = _check_health(str(mf.get("health_url") or ""))
        else:
            ui_running = managed_alive
        entry = _MCP_PROCS.get(pid)
        stderr_tail = list(entry["stderr"]) if entry else []
        out.append({
            "id": pid,
            "name": mf.get("name") or pid,
            "name_zh": mf.get("name_zh") or mf.get("name") or pid,
            "version": mf.get("version") or "",
            "approved_version": str(r.get("approved_version") or ""),
            "manifest_changed": changed,
            "description": mf.get("description") or "",
            "license": mf.get("license") or "",
            "path": str(pdir),
            "enabled": enabled,
            "valid": valid,
            "error": err,
            "last_error": _PLUGIN_ERRORS.get(pid, ""),
            "stderr_tail": stderr_tail[-6:],
            "ui_url": mf.get("ui_url") or "",
            "has_ui": bool(mf.get("ui_command")),
            "has_mcp": bool(mf.get("mcp_command")),
            "managed_alive": managed_alive,
            "ui_running": ui_running,
            "tools": list(mf.get("tools") or []),
        })
    return out


def register_plugin(plugin_path: str, enabled: bool = True) -> dict[str, Any]:
    mf = read_manifest(plugin_path)
    with _REGISTRY_LOCK:
        regs = _load_registry()
        regs = [r for r in regs if r["id"] != mf["id"]]
        regs.append({
            "id": mf["id"],
            "name": mf["name"],
            "path": mf["path"],
            "enabled": bool(enabled),
            "approved_sha256": mf["_sha256"],
            "approved_version": mf.get("version") or "",
            "approved_mcp_command": list(mf.get("mcp_command") or []),
            "approved_ui_command": list(mf.get("ui_command") or []),
        })
        _save_registry(regs)
    _PLUGIN_ERRORS.pop(mf["id"], None)
    return next(p for p in list_plugins(include_health=False) if p["id"] == mf["id"])


def set_plugin_enabled(plugin_id: str, enabled: bool, *, confirm_changes: bool = False) -> dict[str, Any]:
    pid = (plugin_id or "").strip()
    with _REGISTRY_LOCK:
        regs = _load_registry()
        reg = next((r for r in regs if r["id"] == pid), None)
        if not reg:
            raise ValueError(f"未找到插件：{pid}")
        if enabled:
            mf = read_manifest(reg["path"])
            if _is_manifest_changed(reg, mf) and not confirm_changes:
                raise ValueError("检测到插件清单/启动命令已变更，请先确认信任变更后再启用（confirm_changes=true）。")
            if confirm_changes or not reg.get("approved_sha256"):
                reg["approved_sha256"] = mf["_sha256"]
                reg["approved_version"] = mf.get("version") or ""
                reg["approved_mcp_command"] = list(mf.get("mcp_command") or [])
                reg["approved_ui_command"] = list(mf.get("ui_command") or [])
        reg["enabled"] = bool(enabled)
        _save_registry(regs)
    if not enabled:
        _close_mcp_proxy(pid)
    else:
        _PLUGIN_ERRORS.pop(pid, None)
    return next(p for p in list_plugins(include_health=False) if p["id"] == pid)


def remove_plugin(plugin_id: str) -> dict[str, Any]:
    pid = (plugin_id or "").strip()
    stop_plugin_ui(pid)
    _close_mcp_proxy(pid)
    _PLUGIN_ERRORS.pop(pid, None)
    with _REGISTRY_LOCK:
        regs = _load_registry()
        nxt = [r for r in regs if r["id"] != pid]
        if len(nxt) == len(regs):
            raise ValueError(f"未找到插件：{pid}")
        _save_registry(nxt)
    return {"ok": True, "removed": pid}


def start_plugin_ui(plugin_id: str, *, confirm_changes: bool = False) -> dict[str, Any]:
    pid = (plugin_id or "").strip()
    with _REGISTRY_LOCK:
        regs = _load_registry()
        reg = next((r for r in regs if r["id"] == pid), None)
        if not reg:
            raise ValueError(f"未找到插件：{pid}")
        if not reg.get("enabled", True):
            raise ValueError(f"插件 {pid} 已停用，请先启用后再启动其独立界面。")
        mf = read_manifest(reg["path"])
        if _is_manifest_changed(reg, mf):
            if not confirm_changes:
                raise ValueError(f"插件 {pid} 清单或启动命令已发生变更，需确认信任变更后方可启动。")
            reg["approved_sha256"] = mf["_sha256"]
            reg["approved_version"] = mf.get("version") or ""
            reg["approved_mcp_command"] = list(mf.get("mcp_command") or [])
            reg["approved_ui_command"] = list(mf.get("ui_command") or [])
            _save_registry(regs)
    cmd = _resolve_cmd(list(mf.get("ui_command") or []))
    if not cmd:
        raise ValueError(f"插件 {pid} 未声明 ui_command")
    hurl = str(mf.get("health_url") or "")
    if hurl and _check_health(hurl):
        return {"ok": True, "id": pid, "ui_url": mf.get("ui_url") or "", "already_running": True}
    proc = _UI_PROCS.get(pid)
    if proc is None or proc.poll() is not None:
        _UI_PROCS[pid] = subprocess.Popen(
            cmd, cwd=mf["path"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW,
        )
    return {"ok": True, "id": pid, "ui_url": mf.get("ui_url") or "", "started": True}


def stop_plugin_ui(plugin_id: str) -> dict[str, Any]:
    pid = (plugin_id or "").strip()
    with _REGISTRY_LOCK:
        reg = next((r for r in _load_registry() if r["id"] == pid), None)
    if reg:
        try:
            mf = read_manifest(reg["path"])
            ui_url = str(mf.get("ui_url") or "").rstrip("/")
            if ui_url:
                req = urllib.request.Request(f"{ui_url}/api/shutdown", data=b"{}", headers={"Content-Type": "application/json"}, method="POST")
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                opener.open(req, timeout=1.5).close()
        except Exception:
            pass
    proc = _UI_PROCS.pop(pid, None)
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=2.0)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    return {"ok": True, "id": pid}


# ---------------------------------------------------------------------------
# Hardened persistent stdio MCP proxy with bounded timeouts & stderr buffer
# ---------------------------------------------------------------------------

def _close_mcp_proxy(plugin_id: str) -> None:
    entry = _MCP_PROCS.pop(plugin_id, None)
    if not entry:
        return
    proc = entry.get("proc")
    if proc is None:
        return
    for stream in (proc.stdin, proc.stdout, proc.stderr):
        if stream is not None:
            try:
                stream.close()
            except Exception:
                pass
    if proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=2.0)
        except Exception:
            try:
                proc.kill()
                proc.wait(timeout=1.0)
            except Exception:
                pass


def _start_reader_threads(proc: subprocess.Popen[str], out_q: queue.Queue[str | None], stderr_buf: collections.deque[str]) -> None:
    def _read_stdout() -> None:
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                out_q.put(line)
        except Exception:
            pass
        finally:
            out_q.put(None)

    def _read_stderr() -> None:
        try:
            assert proc.stderr is not None
            for line in proc.stderr:
                s = _sanitize_stderr_line(line)
                if s:
                    stderr_buf.append(s)
        except Exception:
            pass

    threading.Thread(target=_read_stdout, daemon=True).start()
    threading.Thread(target=_read_stderr, daemon=True).start()


def _get_mcp_proxy(manifest: dict[str, Any]) -> dict[str, Any]:
    pid = manifest["id"]
    entry = _MCP_PROCS.get(pid)
    if entry and entry["proc"].poll() is None:
        return entry
    cmd = _resolve_cmd(list(manifest.get("mcp_command") or []))
    if not cmd:
        raise ValueError(f"Plugin {pid} does not declare mcp_command")
    proc = subprocess.Popen(
        cmd,
        cwd=manifest["path"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        creationflags=_NO_WINDOW,
    )
    out_q: queue.Queue[str | None] = queue.Queue()
    stderr_buf: collections.deque[str] = collections.deque(maxlen=30)
    _start_reader_threads(proc, out_q, stderr_buf)
    call_timeout = max(2.0, float(manifest.get("rpc_timeout_sec") or CALL_TIMEOUT_SEC))
    entry = {
        "id": pid,
        "proc": proc,
        "lock": threading.Lock(),
        "next_id": 1,
        "out_q": out_q,
        "stderr": stderr_buf,
        "call_timeout": call_timeout,
    }
    _MCP_PROCS[pid] = entry
    try:
        _proxy_rpc(
            entry,
            "initialize",
            {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "kairoden-lab", "version": "1.0"}},
            timeout=INIT_TIMEOUT_SEC,
        )
    except Exception:
        _close_mcp_proxy(pid)
        raise
    return entry


def _proxy_rpc(entry: dict[str, Any], method: str, params: dict[str, Any], *, timeout: float | None = None) -> dict[str, Any]:
    pid = entry["id"]
    proc = entry["proc"]
    eff_timeout = float(timeout if timeout is not None else entry.get("call_timeout") or CALL_TIMEOUT_SEC)
    with entry["lock"]:
        rid = entry["next_id"]
        entry["next_id"] += 1
        assert proc.stdin is not None
        try:
            proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params}, ensure_ascii=False) + "\n")
            proc.stdin.flush()
        except Exception as exc:
            _PLUGIN_ERRORS[pid] = f"RPC write failed ({method}): {exc}"
            _close_mcp_proxy(pid)
            raise RuntimeError(_PLUGIN_ERRORS[pid]) from exc

        out_q: queue.Queue[str | None] = entry["out_q"]
        while True:
            try:
                line = out_q.get(timeout=eff_timeout)
            except queue.Empty:
                tail = " | ".join(list(entry["stderr"])[-3:])
                msg = f"Plugin {pid} RPC '{method}' timed out after {eff_timeout:.1f}s" + (f" ({tail})" if tail else "")
                _PLUGIN_ERRORS[pid] = msg
                _close_mcp_proxy(pid)
                raise TimeoutError(msg)
            if line is None:
                tail = " | ".join(list(entry["stderr"])[-3:])
                msg = f"Plugin {pid} MCP server closed unexpectedly" + (f" ({tail})" if tail else "")
                _PLUGIN_ERRORS[pid] = msg
                _close_mcp_proxy(pid)
                raise RuntimeError(msg)
            raw = line.strip()
            if not raw:
                continue
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if msg.get("id") == rid:
                _PLUGIN_ERRORS.pop(pid, None)
                return msg


def list_enabled_mcp_tools() -> list[dict[str, Any]]:
    tools: list[dict[str, Any]] = []
    with _REGISTRY_LOCK:
        regs = [r for r in _load_registry() if r.get("enabled", True)]
    for r in regs:
        pid = r["id"]
        try:
            mf = read_manifest(r["path"])
            if _is_manifest_changed(r, mf):
                _PLUGIN_ERRORS[pid] = "Manifest changed; re-approval required before loading MCP tools."
                continue
            if not mf.get("mcp_command"):
                continue
            resp = _proxy_rpc(_get_mcp_proxy(mf), "tools/list", {}, timeout=LIST_TIMEOUT_SEC)
            for t in ((resp.get("result") or {}).get("tools") or []):
                if isinstance(t, dict) and t.get("name"):
                    tools.append(t)
        except Exception as exc:
            _PLUGIN_ERRORS[pid] = str(exc)
            continue
    return tools


def call_plugin_tool(tool_name: str, arguments: dict[str, Any]) -> tuple[bool, Any]:
    """Forward a tool call to the enabled plugin owning `tool_name`. Returns `(handled, result)`."""
    with _REGISTRY_LOCK:
        regs = [r for r in _load_registry() if r.get("enabled", True)]
    for r in regs:
        pid = r["id"]
        declared: set[str] = set()
        try:
            mf = read_manifest(r["path"])
            declared = set(mf.get("tools") or [])
            if declared and tool_name not in declared:
                continue
            if _is_manifest_changed(r, mf):
                raise RuntimeError(f"Plugin {pid} manifest changed; re-approval required before calling {tool_name}.")
            if not mf.get("mcp_command"):
                continue
            resp = _proxy_rpc(_get_mcp_proxy(mf), "tools/call", {"name": tool_name, "arguments": arguments or {}})
            res = resp.get("result") or {}
            content = res.get("content") or []
            if content and isinstance(content[0], dict) and content[0].get("type") == "text":
                txt = str(content[0].get("text") or "")
                try:
                    parsed = json.loads(txt)
                    return True, parsed
                except json.JSONDecodeError:
                    if res.get("isError"):
                        raise RuntimeError(txt)
                    return True, {"ok": True, "text": txt}
            return True, res
        except Exception as exc:
            _PLUGIN_ERRORS[pid] = str(exc)
            if tool_name in declared:
                raise RuntimeError(f"Plugin tool {tool_name} failed: {exc}") from exc
    return False, None


def shutdown_all() -> None:
    for pid in list(_MCP_PROCS.keys()):
        _close_mcp_proxy(pid)
    for pid in list(_UI_PROCS.keys()):
        stop_plugin_ui(pid)


atexit.register(shutdown_all)
