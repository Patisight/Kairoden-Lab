#!/usr/bin/env python3
"""Optional extension plugin host for Kairoden Lab (pure Python stdlib).

Zero coupling: plugins live in external directories declared via `kairoden_plugin.json`,
and user registrations are stored in `core.DATA_DIR / "plugins.json"` (gitignored).
When no plugins are registered or enabled, runtime overhead is effectively zero.
"""

from __future__ import annotations

import atexit
import json
import os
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


def read_manifest(plugin_dir: str | Path) -> dict[str, Any]:
    d = Path(plugin_dir).expanduser().resolve()
    mf = d / "kairoden_plugin.json"
    if not mf.is_file():
        raise FileNotFoundError(f"未找到插件清单文件：{mf}")
    data = json.loads(mf.read_text(encoding="utf-8"))
    pid = str(data.get("id") or "").strip()
    name = str(data.get("name") or pid).strip()
    if not pid:
        raise ValueError("kairoden_plugin.json 缺少有效的 'id' 字段")
    data["id"] = pid
    data["name"] = name
    data["path"] = str(d)
    return data


def _check_health(url: str, timeout: float = 0.6) -> bool:
    if not url:
        return False
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url, timeout=timeout) as resp:
            return 200 <= resp.status < 300
    except Exception:
        return False


def list_plugins(include_health: bool = True) -> list[dict[str, Any]]:
    with _REGISTRY_LOCK:
        regs = _load_registry()
    out: list[dict[str, Any]] = []
    for r in regs:
        pid = r["id"]
        pdir = Path(r["path"])
        try:
            mf = read_manifest(pdir)
            valid = True
            err = ""
        except Exception as exc:
            mf = {"id": pid, "name": r.get("name") or pid, "path": str(pdir), "tools": [], "version": ""}
            valid = False
            err = str(exc)
        proc = _UI_PROCS.get(pid)
        managed_alive = bool(proc and proc.poll() is None)
        ui_running = (_check_health(str(mf.get("health_url") or "")) if (include_health and valid and mf.get("health_url")) else managed_alive)
        out.append({
            "id": pid,
            "name": mf.get("name") or pid,
            "name_zh": mf.get("name_zh") or mf.get("name") or pid,
            "version": mf.get("version") or "",
            "description": mf.get("description") or "",
            "license": mf.get("license") or "",
            "path": str(pdir),
            "enabled": bool(r.get("enabled", True)),
            "valid": valid,
            "error": err,
            "ui_url": mf.get("ui_url") or "",
            "has_ui": bool(mf.get("ui_command")),
            "has_mcp": bool(mf.get("mcp_command")),
            "ui_running": ui_running,
            "tools": list(mf.get("tools") or []),
        })
    return out


def register_plugin(plugin_path: str, enabled: bool = True) -> dict[str, Any]:
    mf = read_manifest(plugin_path)
    with _REGISTRY_LOCK:
        regs = _load_registry()
        regs = [r for r in regs if r["id"] != mf["id"]]
        regs.append({"id": mf["id"], "name": mf["name"], "path": mf["path"], "enabled": bool(enabled)})
        _save_registry(regs)
    return next(p for p in list_plugins(include_health=False) if p["id"] == mf["id"])


def set_plugin_enabled(plugin_id: str, enabled: bool) -> dict[str, Any]:
    pid = (plugin_id or "").strip()
    with _REGISTRY_LOCK:
        regs = _load_registry()
        found = False
        for r in regs:
            if r["id"] == pid:
                r["enabled"] = bool(enabled)
                found = True
                break
        if not found:
            raise ValueError(f"未找到插件：{pid}")
        _save_registry(regs)
    if not enabled:
        _close_mcp_proxy(pid)
    return next(p for p in list_plugins(include_health=False) if p["id"] == pid)


def remove_plugin(plugin_id: str) -> dict[str, Any]:
    pid = (plugin_id or "").strip()
    stop_plugin_ui(pid)
    _close_mcp_proxy(pid)
    with _REGISTRY_LOCK:
        regs = _load_registry()
        nxt = [r for r in regs if r["id"] != pid]
        if len(nxt) == len(regs):
            raise ValueError(f"未找到插件：{pid}")
        _save_registry(nxt)
    return {"ok": True, "removed": pid}


def start_plugin_ui(plugin_id: str) -> dict[str, Any]:
    pid = (plugin_id or "").strip()
    with _REGISTRY_LOCK:
        reg = next((r for r in _load_registry() if r["id"] == pid), None)
    if not reg:
        raise ValueError(f"未找到插件：{pid}")
    mf = read_manifest(reg["path"])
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
        except Exception:
            pass
    return {"ok": True, "id": pid}


# ---------------------------------------------------------------------------
# Lightweight persistent stdio MCP proxy (only spawned for enabled plugins)
# ---------------------------------------------------------------------------

def _close_mcp_proxy(plugin_id: str) -> None:
    entry = _MCP_PROCS.pop(plugin_id, None)
    if not entry:
        return
    proc = entry.get("proc")
    if proc is None:
        return
    for stream in (proc.stdin, proc.stdout):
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
            except Exception:
                pass


def _get_mcp_proxy(manifest: dict[str, Any]) -> dict[str, Any]:
    pid = manifest["id"]
    entry = _MCP_PROCS.get(pid)
    if entry and entry["proc"].poll() is None:
        return entry
    cmd = _resolve_cmd(list(manifest.get("mcp_command") or []))
    if not cmd:
        raise ValueError(f"Plugin {pid} does not declare mcp_command")
    proc = subprocess.Popen(
        cmd, cwd=manifest["path"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace",
        bufsize=1, creationflags=_NO_WINDOW,
    )
    entry = {"proc": proc, "lock": threading.Lock(), "next_id": 1}
    _MCP_PROCS[pid] = entry
    _proxy_rpc(entry, "initialize", {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "kairoden-lab", "version": "1.0"}})
    return entry


def _proxy_rpc(entry: dict[str, Any], method: str, params: dict[str, Any]) -> dict[str, Any]:
    proc = entry["proc"]
    with entry["lock"]:
        rid = entry["next_id"]
        entry["next_id"] += 1
        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params}, ensure_ascii=False) + "\n")
        proc.stdin.flush()
        while True:
            line = proc.stdout.readline()
            if not line:
                raise RuntimeError("Plugin MCP server closed unexpectedly")
            msg = json.loads(line)
            if msg.get("id") == rid:
                return msg


def list_enabled_mcp_tools() -> list[dict[str, Any]]:
    tools: list[dict[str, Any]] = []
    with _REGISTRY_LOCK:
        regs = [r for r in _load_registry() if r.get("enabled", True)]
    for r in regs:
        try:
            mf = read_manifest(r["path"])
            if not mf.get("mcp_command"):
                continue
            resp = _proxy_rpc(_get_mcp_proxy(mf), "tools/list", {})
            for t in ((resp.get("result") or {}).get("tools") or []):
                if isinstance(t, dict) and t.get("name"):
                    tools.append(t)
        except Exception:
            continue
    return tools


def call_plugin_tool(tool_name: str, arguments: dict[str, Any]) -> tuple[bool, Any]:
    """Forward a tool call to the enabled plugin owning `tool_name`. Returns `(handled, result)`."""
    with _REGISTRY_LOCK:
        regs = [r for r in _load_registry() if r.get("enabled", True)]
    for r in regs:
        try:
            mf = read_manifest(r["path"])
            declared = set(mf.get("tools") or [])
            if declared and tool_name not in declared:
                continue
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
            if tool_name in set((r.get("tools") or [])):
                raise
            # Re-raise if this plugin explicitly declared the tool
            try:
                if tool_name in set(read_manifest(r["path"]).get("tools") or []):
                    raise RuntimeError(f"Plugin tool {tool_name} failed: {exc}") from exc
            except FileNotFoundError:
                pass
    return False, None


def shutdown_all() -> None:
    for pid in list(_MCP_PROCS.keys()):
        _close_mcp_proxy(pid)
    for pid in list(_UI_PROCS.keys()):
        stop_plugin_ui(pid)


atexit.register(shutdown_all)
