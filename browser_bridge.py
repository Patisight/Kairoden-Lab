#!/usr/bin/env python3
"""
browser_bridge.py — Fast, multi-tab, cross-process-safe Chrome CDP Research Browser bridge.

Key improvements:
- Zero pip/npm dependencies (tiny stdlib RFC 6455 localhost WebSocket client).
- Cross-process file lock around browser launch so concurrent MCP subprocesses never spawn duplicate Chrome instances.
- Per-member isolated tabs (`member_browser_tabs` in SQLite) inside the SAME Chrome window:
  Antigravity, Codex, and ZCode share 100% of institutional cookies (e.g. Shanghai University CARSI)
  while browsing concurrently without ever stealing or overwriting each other's tab!
- Fast by default: NO wasteful PNG screenshot capture during open_url/snapshot (screenshots only on-demand
  for Web UI or human handoff), cutting page navigation + snapshot latency to ~0.5s.
- Direct authenticated file download (`download_url`) via in-page `fetch(..., {credentials:'include'})`
  straight into the active project's pdfs/ folder with SHA-256 verification and HTML login-redirect detection.
- Strict safety boundary: refuses password fields, never solves CAPTCHAs or fills credentials; surfaces
  `needs_human` cleanly so agents pause and hand over to PI.
"""

from __future__ import annotations

import base64
import hashlib
import http.cookiejar
import json
import os
import re
import socket
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import core  # noqa: E402

PROFILE_DIR = HERE / "browser_profile"
THUMB_PATH = core.DATA_DIR / "browser_latest.png"
LAUNCH_LOCK_PATH = core.DATA_DIR / ".browser_launch.lock"
DEFAULT_PORT = 9222

_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

LOGIN_URL_RE = re.compile(
    r"(newsso\.|sso\.|cas\.|oauth|saml|shibboleth|carsi|/login|/signin|sign-in|account/login|auth\.|idp\.|wayf|institutional)",
    re.I,
)
CAPTCHA_RE = re.compile(
    r"(captcha|recaptcha|hcaptcha|turnstile|cf-challenge|verify you are human|are you a robot|人机验证|滑动验证|安全验证)",
    re.I,
)


@contextmanager
def _cross_process_launch_lock(timeout: float = 20.0) -> Iterator[None]:
    """Portable atomic-file lock preventing concurrent MCP processes from launching 2 Chromes."""
    core.DATA_DIR.mkdir(parents=True, exist_ok=True)
    deadline = time.time() + timeout
    fd: int | None = None
    while time.time() < deadline:
        try:
            fd = os.open(str(LAUNCH_LOCK_PATH), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, f"{os.getpid()} {time.time()}\n".encode("ascii"))
            os.close(fd)
            fd = None
            break
        except FileExistsError:
            # Break stale lock older than 30s
            try:
                if time.time() - LAUNCH_LOCK_PATH.stat().st_mtime > 30.0:
                    LAUNCH_LOCK_PATH.unlink(missing_ok=True)
                    continue
            except OSError:
                pass
            time.sleep(0.15)
    try:
        yield
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            LAUNCH_LOCK_PATH.unlink(missing_ok=True)
        except OSError:
            pass


def find_browser_exe() -> tuple[str, str]:
    import shutil as _shutil
    import sys as _sys
    # 1. Explicit env var or UI engine_paths.browser override
    cfg_paths = core.get_platform_config().get("engine_paths") or {}
    for raw in (os.getenv("KAIRODEN_BROWSER_PATH") or os.getenv("STARHEAVEN_BROWSER_PATH"), cfg_paths.get("browser")):
        p = str(raw or "").strip().strip('"')
        if p and os.path.isfile(p):
            kind = "edge" if "edge" in p.lower() else ("brave" if "brave" in p.lower() else "chrome")
            return kind, p

    candidates: list[tuple[str, str]] = []
    if os.name == "nt":
        candidates.extend([
            ("chrome", r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
            ("chrome", r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
            ("chrome", os.path.join(os.environ.get("LOCALAPPDATA", ""), r"Google\Chrome\Application\chrome.exe")),
            ("edge", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
            ("edge", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
            ("brave", os.path.join(os.environ.get("LOCALAPPDATA", ""), r"BraveSoftware\Brave-Browser\Application\brave.exe")),
        ])
    elif _sys.platform == "darwin":
        candidates.extend([
            ("chrome", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            ("edge", "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
            ("chromium", "/Applications/Chromium.app/Contents/MacOS/Chromium"),
            ("brave", "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"),
        ])
    for kind, bin_name in (
        ("chrome", "google-chrome"),
        ("chrome", "google-chrome-stable"),
        ("chromium", "chromium"),
        ("chromium", "chromium-browser"),
        ("edge", "microsoft-edge"),
        ("brave", "brave-browser"),
    ):
        found = _shutil.which(bin_name)
        if found:
            candidates.append((kind, found))
    for name, path in candidates:
        if path and os.path.isfile(path):
            return name, path
    return "", ""


def _http_json(url: str, method: str = "GET", timeout: float = 4.0) -> Any:
    req = urllib.request.Request(url, method=method)
    with _NO_PROXY_OPENER.open(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw) if raw.strip() else {}


def _cdp_base(port: int | None = None) -> str:
    p = port or int(core.get_platform_config().get("browser_port") or DEFAULT_PORT)
    return f"http://127.0.0.1:{p}"


def default_download_dir(project_id: str = "") -> Path:
    proj = core.get_project(project_id)
    root = Path(proj["root_path"])
    step1_pdfs = root / "Step1_系统文献调研与综述撰写" / "pdfs"
    if step1_pdfs.parent.exists():
        step1_pdfs.mkdir(parents=True, exist_ok=True)
        return step1_pdfs
    dl = root / "downloads"
    dl.mkdir(parents=True, exist_ok=True)
    return dl


# ---------------------------------------------------------------------------
# Minimal RFC 6455 localhost WebSocket client for CDP
# ---------------------------------------------------------------------------

class _CdpClient:
    def __init__(self, ws_url: str, timeout: float = 20.0) -> None:
        parsed = urllib.parse.urlparse(ws_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 9222
        path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(timeout)
        self._buf = bytearray()
        self._msg_id = 0

        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode("ascii"))

        while b"\r\n\r\n" not in self._buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("CDP WebSocket handshake closed unexpectedly")
            self._buf.extend(chunk)
        sep = self._buf.index(b"\r\n\r\n") + 4
        hdr = bytes(self._buf[:sep]).decode("latin1", errors="replace")
        del self._buf[:sep]
        if "101" not in hdr.splitlines()[0]:
            raise ConnectionError(f"CDP WebSocket handshake failed: {hdr.splitlines()[0]}")

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass

    def __enter__(self) -> "_CdpClient":
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    def _recv_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(max(8192, n - len(self._buf)))
            if not chunk:
                raise ConnectionError("CDP WebSocket closed")
            self._buf.extend(chunk)
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        mask = os.urandom(4)
        header = bytearray([0x80 | opcode])
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask)
        masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def _recv_message(self) -> str:
        fragments: list[bytes] = []
        while True:
            b1, b2 = self._recv_exact(2)
            fin = (b1 & 0x80) != 0
            opcode = b1 & 0x0F
            masked = (b2 & 0x80) != 0
            length = b2 & 0x7F
            if length == 126:
                (length,) = struct.unpack("!H", self._recv_exact(2))
            elif length == 127:
                (length,) = struct.unpack("!Q", self._recv_exact(8))
            mask_key = self._recv_exact(4) if masked else b""
            data = self._recv_exact(length) if length else b""
            if masked:
                data = bytes(b ^ mask_key[i & 3] for i, b in enumerate(data))
            if opcode == 0x8:
                raise ConnectionError("CDP socket closed by browser")
            if opcode == 0x9:
                self._send_frame(0xA, data)
                continue
            if opcode == 0xA:
                continue
            fragments.append(data)
            if fin:
                return b"".join(fragments).decode("utf-8", errors="replace")

    def call(self, method: str, params: dict[str, Any] | None = None, timeout: float = 20.0) -> dict[str, Any]:
        self._msg_id += 1
        mid = self._msg_id
        self.sock.settimeout(timeout)
        self._send_frame(0x1, json.dumps({"id": mid, "method": method, "params": params or {}}).encode("utf-8"))
        deadline = time.time() + timeout
        while time.time() < deadline:
            raw = self._recv_message()
            obj = json.loads(raw)
            if obj.get("id") == mid:
                if "error" in obj:
                    raise RuntimeError(f"CDP {method} error: {obj['error']}")
                return obj.get("result") or {}
        raise TimeoutError(f"CDP {method} timed out after {timeout}s")


# ---------------------------------------------------------------------------
# Lifecycle & Per-Member Tab Allocation
# ---------------------------------------------------------------------------

def is_running(port: int | None = None) -> bool:
    try:
        _http_json(f"{_cdp_base(port)}/json/version", timeout=1.5)
        return True
    except Exception:
        return False


def list_tabs(port: int | None = None) -> list[dict[str, Any]]:
    try:
        raw = _http_json(f"{_cdp_base(port)}/json/list", timeout=2.5)
        if not isinstance(raw, list):
            return []
        return [
            {
                "id": t.get("id", ""),
                "title": t.get("title", ""),
                "url": t.get("url", ""),
                "type": t.get("type", ""),
                "openerId": t.get("openerId",""),
                "ws_url": t.get("webSocketDebuggerUrl", ""),
            }
            for t in raw
            if t.get("type") == "page" and not str(t.get("url") or "").startswith("devtools://")
        ]
    except Exception:
        return []


def _ensure_tab_for_member(member_id: str = "", tab_id: str = "", port: int | None = None) -> dict[str, Any]:
    """Return a dedicated tab for member_id (creating a fresh tab if others own existing ones)."""
    tabs = list_tabs(port)
    if not tabs:
        raise RuntimeError("研究浏览器没有打开的网页标签页")
    if tab_id:
        if member_id and any(k!=member_id and v==tab_id for k,v in core.list_member_tabs().items()):
            raise ValueError("该标签属于其他成员")
        for t in tabs:
            if t["id"] == tab_id and t.get("ws_url"):
                return t
        raise ValueError("标签页已关闭，请重新获取标签列表")
    if member_id:
        saved_tid = core.get_member_tab(member_id)
        if saved_tid:
            for t in tabs:
                if t["id"] == saved_tid and t.get("ws_url"):
                    return t
        # Never adopt an arbitrary unowned page, which may contain another role's work.
        try:
            created = _http_json(f"{_cdp_base(port)}/json/new?about:blank", method="PUT", timeout=5.0)
            if isinstance(created, dict) and created.get("id"):
                core.set_member_tab(member_id, created["id"], created.get("url", ""))
                return {
                    "id": created["id"],
                    "title": created.get("title", ""),
                    "url": created.get("url", ""),
                    "type": "page",
                    "ws_url": created.get("webSocketDebuggerUrl", ""),
                }
        except Exception as exc:
            raise RuntimeError("无法创建独立标签页") from exc
        raise RuntimeError("浏览器未分配独立标签页")
    for t in tabs:
        if t.get("ws_url") and not t.get("url", "").startswith(("chrome://", "edge://", "about:")):
            return t
    for t in tabs:
        if t.get("ws_url"):
            return t
    raise RuntimeError("未找到可连接的浏览器标签页 WebSocket")


def _bring_browser_window_front() -> None:
    if os.name != "nt":
        return
    try:
        ps = (
            "$sig = '[DllImport(\"user32.dll\")] public static extern bool SetForegroundWindow(IntPtr h);'; "
            "Add-Type -MemberDefinition $sig -Name W -Namespace N -ErrorAction SilentlyContinue; "
            "$p = Get-Process chrome,msedge -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Sort-Object StartTime -Descending | Select-Object -First 1; "
            "if ($p) { [N.W]::SetForegroundWindow($p.MainWindowHandle) | Out-Null }"
        )
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:
        pass


def launch(url: str = "", project_id: str = "", bring_front: bool = True, member_id: str = "") -> dict[str, Any]:
    with _cross_process_launch_lock():
        port = int(core.get_platform_config().get("browser_port") or DEFAULT_PORT)
        if is_running(port):
            if url:
                return open_url(url, new_tab=False, project_id=project_id, bring_front=bring_front, member_id=member_id)
            if bring_front:
                tabs = list_tabs(port)
                if tabs:
                    try:
                        with _CdpClient(tabs[0]["ws_url"], timeout=5) as cdp:
                            cdp.call("Page.bringToFront")
                    except Exception:
                        pass
                _bring_browser_window_front()
            return status(project_id)

        kind, exe = find_browser_exe()
        if not exe:
            raise RuntimeError("未找到 Chrome 或 Edge 可执行文件")
        PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        dl_dir = default_download_dir(project_id)
        target_url = (url or "about:blank").strip()
        cmd = [
            exe,
            f"--remote-debugging-port={port}",
            "--remote-debugging-address=127.0.0.1",
            f"--user-data-dir={PROFILE_DIR}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-popup-blocking",
            "--new-window",
            target_url,
        ]
        subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.time() + 15.0
        while time.time() < deadline:
            if is_running(port) and list_tabs(port):
                break
            time.sleep(0.3)
        if not is_running(port):
            raise RuntimeError(f"已尝试启动 {kind}，但 CDP 端口 {port} 未响应")
        try:
            set_download_dir(str(dl_dir))
        except Exception:
            pass
        if target_url != "about:blank":
            nav_deadline = time.time() + 5.0
            while time.time() < nav_deadline:
                t_now = list_tabs(port)
                if t_now and not str(t_now[0].get("url") or "").startswith(("about:", "chrome://", "edge://")):
                    if member_id:
                        core.set_member_tab(member_id, t_now[0]["id"], t_now[0].get("url", ""))
                    break
                time.sleep(0.25)
            else:
                try:
                    tab = _ensure_tab_for_member(member_id, "", port)
                    with _CdpClient(tab["ws_url"], timeout=12) as cdp:
                        cdp.call("Page.enable")
                        cdp.call("Page.navigate", {"url": target_url})
                    time.sleep(1.5)
                except Exception:
                    pass
        elif member_id:
            t_now = list_tabs(port)
            if t_now:
                core.set_member_tab(member_id, t_now[0]["id"], t_now[0].get("url", ""))
        if bring_front:
            _bring_browser_window_front()
        return status(project_id)


def close_browser() -> dict[str, Any]:
    port = int(core.get_platform_config().get("browser_port") or DEFAULT_PORT)
    if not is_running(port):
        return {"ok": True, "was_running": False}
    try:
        ver = _http_json(f"{_cdp_base(port)}/json/version", timeout=2.0)
        ws = ver.get("webSocketDebuggerUrl")
        if ws:
            with _CdpClient(ws, timeout=5) as cdp:
                cdp.call("Browser.close")
    except Exception:
        pass
    return {"ok": True, "was_running": True}


def set_download_dir(path_str: str) -> dict[str, Any]:
    p = Path(path_str).resolve()
    p.mkdir(parents=True, exist_ok=True)
    port = int(core.get_platform_config().get("browser_port") or DEFAULT_PORT)
    ver = _http_json(f"{_cdp_base(port)}/json/version", timeout=2.5)
    ws = ver.get("webSocketDebuggerUrl")
    if not ws:
        raise RuntimeError("未找到 Browser WebSocket")
    with _CdpClient(ws, timeout=8) as cdp:
        cdp.call("Browser.setDownloadBehavior", {"behavior": "allow", "downloadPath": str(p), "eventsEnabled": True})
    return {"ok": True, "download_dir": str(p)}


def scan_new_downloads(project_id: str = "", source_url: str = "") -> list[dict[str, Any]]:
    proj = core.get_project(project_id)
    root = Path(proj["root_path"]).resolve()
    dl_dir = default_download_dir(proj["id"])
    exts = {".pdf", ".csv", ".ris", ".bib", ".txt", ".xlsx", ".zip"}
    existing = {r["sha256"] for r in core.list_downloads(proj["id"], limit=500)}
    added: list[dict[str, Any]] = []
    if not dl_dir.exists():
        return added
    for fp in sorted(dl_dir.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
        if not fp.is_file() or fp.suffix.lower() not in exts:
            continue
        if fp.name.endswith(".crdownload") or fp.name.endswith(".tmp"):
            continue
        try:
            data = fp.read_bytes()
        except OSError:
            continue
        digest = hashlib.sha256(data).hexdigest()
        if digest in existing:
            continue
        try:
            rel = fp.resolve().relative_to(root).as_posix()
        except ValueError:
            rel = str(fp)
        rec = core.record_download(proj["id"], source_url, fp.name, rel, digest, len(data))
        existing.add(digest)
        added.append(rec)
    return added


def _detect_needs_human(url: str, title: str = "", text: str = "") -> tuple[bool, str]:
    blob_url = url or ""
    blob_all = f"{title}\n{text[:2000]}"
    if CAPTCHA_RE.search(blob_url) or CAPTCHA_RE.search(blob_all):
        return True, "captcha"
    if LOGIN_URL_RE.search(blob_url):
        return True, "login"
    return False, ""


def status(project_id: str = "") -> dict[str, Any]:
    port = int(core.get_platform_config().get("browser_port") or DEFAULT_PORT)
    kind, exe = find_browser_exe()
    running = is_running(port)
    tabs = list_tabs(port) if running else []
    active = tabs[0] if tabs else None
    tab_owners = {tid: mid for mid, tid in core.list_member_tabs().items()} if running else {}
    if project_id:
        prefix = project_id+"::"
        tabs = [t for t in tabs if not tab_owners.get(t["id"]) or tab_owners[t["id"]].startswith(prefix)]
        tab_owners = {k:v.removeprefix(prefix) for k,v in tab_owners.items()}
        active = tabs[0] if tabs else None
    dl_dir = ""
    downloads: list[dict[str, Any]] = []
    if project_id or core.DB_PATH.exists():
        try:
            proj = core.get_project(project_id)
            dl_dir = str(default_download_dir(proj["id"]))
            if running:
                scan_new_downloads(proj["id"], active["url"] if active else "")
            downloads = core.list_downloads(proj["id"], limit=20)
        except Exception:
            pass
    needs_human, human_kind = _detect_needs_human(active["url"] if active else "", active["title"] if active else "")
    return {
        "available": bool(exe),
        "browser_kind": kind,
        "running": running,
        "port": port,
        "profile_dir": str(PROFILE_DIR),
        "download_dir": dl_dir,
        "active_url": active["url"] if active else "",
        "active_title": active["title"] if active else "",
        "tabs": [{**{k: v for k, v in t.items() if k != "ws_url"}, "owner": tab_owners.get(t["id"], "")} for t in tabs],
        "needs_human": needs_human,
        "human_kind": human_kind,
        "next_action": "browser_request_human" if needs_human else "",
        "has_screenshot": THUMB_PATH.is_file(),
        "downloads": downloads,
    }


def open_url(
    url: str,
    new_tab: bool = False,
    project_id: str = "",
    bring_front: bool = False,
    wait_ms: int = 1800,
    member_id: str = "",
    take_screenshot: bool = False,
) -> dict[str, Any]:
    target = (url or "").strip()
    if not target:
        raise ValueError("URL 不能为空")
    if not re.match(r"^(?:https?://|data:)", target, re.I) and target != "about:blank":
        target = "https://" + target
    port = int(core.get_platform_config().get("browser_port") or DEFAULT_PORT)
    if not is_running(port):
        launch(target, project_id=project_id, bring_front=bring_front, member_id=member_id)
        return snapshot(max_chars=5000, project_id=project_id, member_id=member_id, take_screenshot=take_screenshot)

    try:
        dl_dir = default_download_dir(project_id)
        set_download_dir(str(dl_dir))
    except Exception:
        pass

    if new_tab:
        created = _http_json(f"{_cdp_base(port)}/json/new?about:blank", method="PUT", timeout=5.0)
        ws_new = created.get("webSocketDebuggerUrl") if isinstance(created, dict) else ""
        if member_id and isinstance(created, dict) and created.get("id"):
            core.set_member_tab(member_id, created["id"], target)
        if ws_new:
            with _CdpClient(ws_new, timeout=15) as cdp:
                cdp.call("Page.enable")
                cdp.call("Page.navigate", {"url": target})
                if bring_front:
                    cdp.call("Page.bringToFront")
                deadline = time.time() + min(max(wait_ms, 400), 8000) / 1000.0
                time.sleep(0.35)
                while time.time() < deadline:
                    try:
                        st_js = cdp.call("Runtime.evaluate", {"expression": "document.readyState", "returnByValue": True}, timeout=3)
                        if (st_js.get("result") or {}).get("value") in ("interactive", "complete"):
                            break
                    except Exception:
                        break
                    time.sleep(0.2)
    else:
        tab = _ensure_tab_for_member(member_id, "", port)
        with _CdpClient(tab["ws_url"], timeout=15) as cdp:
            cdp.call("Page.enable")
            cdp.call("Page.navigate", {"url": target})
            if bring_front:
                cdp.call("Page.bringToFront")
            # Smart readyState wait (returns early as soon as DOM settles, max wait_ms)
            deadline = time.time() + min(max(wait_ms, 300), 8000) / 1000.0
            time.sleep(0.35)
            while time.time() < deadline:
                try:
                    st_js = cdp.call("Runtime.evaluate", {"expression": "document.readyState", "returnByValue": True}, timeout=3)
                    if (st_js.get("result") or {}).get("value") in ("interactive", "complete"):
                        break
                except Exception:
                    break
                time.sleep(0.2)
        if member_id:
            core.set_member_tab(member_id, tab["id"], target)

    if bring_front:
        _bring_browser_window_front()
    return snapshot(max_chars=5000, project_id=project_id, member_id=member_id, take_screenshot=take_screenshot)


def screenshot_bytes(tab_id: str = "", member_id: str = "") -> bytes:
    port = int(core.get_platform_config().get("browser_port") or DEFAULT_PORT)
    tab = _ensure_tab_for_member(member_id, tab_id, port)
    with _CdpClient(tab["ws_url"], timeout=15) as cdp:
        res = cdp.call("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": False}, timeout=15)
    raw = base64.b64decode(res.get("data") or "")
    if raw:
        THUMB_PATH.parent.mkdir(parents=True, exist_ok=True)
        THUMB_PATH.write_bytes(raw)
    return raw


_SNAPSHOT_JS = r"""
(() => {
  const refs = {};
  const els = [];
  const SEL = [
    'a[href]', 'button', 'input', 'select', 'textarea',
    '[role="button"]', '[role="link"]', '[role="combobox"]', '[role="listbox"]',
    '[role="option"]', '[role="menuitem"]', '[role="tab"]', '[role="checkbox"]',
    '[role="radio"]', '[aria-haspopup]', 'mat-select', '[contenteditable="true"]',
    'summary', '[tabindex]:not([tabindex="-1"])'
  ].join(',');
  let idx = 1;
  const seenEl = new Set();

  function walkRoot(root, ox, oy, depth) {
    if (!root || depth > 5 || idx > 140) return;
    let nodes = [];
    try { nodes = root.querySelectorAll(SEL); } catch (e) { nodes = []; }
    for (const el of nodes) {
      if (idx > 140) break;
      if (seenEl.has(el)) continue;
      seenEl.add(el);
      let r;
      try { r = el.getBoundingClientRect(); } catch (e) { continue; }
      const vx = r.left + ox, vy = r.top + oy;
      if (r.width < 4 || r.height < 4 || vy + r.height < -40 || vy > window.innerHeight + 650) continue;
      let style;
      try { style = (el.ownerDocument.defaultView || window).getComputedStyle(el); } catch (e) { continue; }
      if (style.display === 'none' || style.visibility === 'hidden' || Number(style.opacity) === 0) continue;
      const tag = (el.tagName || '').toLowerCase();
      const role = el.getAttribute('role') || '';
      const type = el.getAttribute('type') || '';
      // Skip generic focusable container divs without interactive role or label
      if ((tag === 'div' || tag === 'span' || tag === 'section') && !role && !el.getAttribute('aria-haspopup') && el.getAttribute('contenteditable') !== 'true') {
        continue;
      }
      let label = (
        el.innerText || el.value || el.getAttribute('aria-label') ||
        el.getAttribute('placeholder') || el.getAttribute('title') ||
        el.getAttribute('name') || ''
      ).replace(/\s+/g, ' ').trim();
      if (type.toLowerCase() === "password" || el.autocomplete === "one-time-code") label = "[需本人输入]";
      if (!label && tag === 'input' && type === 'checkbox') label = 'checkbox';
      if (!label && !role && tag !== 'input' && tag !== 'select' && tag !== 'textarea') continue;
      if (label.length > 80) label = label.slice(0, 80) + '…';
      try { el.setAttribute('data-sh-idx', String(idx)); } catch (e) {}
      refs[idx] = { el, ox, oy };
      const href = tag === 'a' ? (el.getAttribute('href') || '').slice(0, 140) : '';
      const item = {
        i: idx, tag, label,
        cx: Math.round(vx + r.width / 2),
        cy: Math.round(vy + r.height / 2),
      };
      if (type) item.type = type;
      if (role) item.role = role;
      if (href) item.href = href;
      if (el.getAttribute('aria-expanded') !== null) item.expanded = el.getAttribute('aria-expanded');
      if (el.disabled || el.getAttribute('aria-disabled') === 'true') item.disabled = true;
      els.push(item);
      idx++;
    }
    // Traverse Shadow DOM roots & same-origin iframes
    let all = [];
    try { all = root.querySelectorAll('*'); } catch (e) { all = []; }
    for (const node of all) {
      if (idx > 140) break;
      if (node.shadowRoot) {
        walkRoot(node.shadowRoot, ox, oy, depth + 1);
      }
      if (node.tagName === 'IFRAME') {
        try {
          const fr = node.getBoundingClientRect();
          if (fr.width >= 20 && fr.height >= 20 && node.contentDocument) {
            walkRoot(node.contentDocument, ox + fr.left, oy + fr.top, depth + 1);
          }
        } catch (e) {}
      }
    }
  }

  walkRoot(document, 0, 0, 0);
  window.__shRefs = refs;

  let text = (document.body && document.body.innerText || '').replace(/\n{3,}/g, '\n\n').trim();
  // Collect open overlay/shadow text if body innerText looks sparse
  if (text.length < 180) {
    const extra = [];
    for (const n of document.querySelectorAll('*')) {
      if (n.shadowRoot && n.shadowRoot.textContent) {
        const t = n.shadowRoot.textContent.replace(/\s+/g, ' ').trim();
        if (t) extra.push(t.slice(0, 600));
      }
    }
    if (extra.length) text = (text + '\n' + extra.join('\n')).trim();
  }
  return {
    url: location.href,
    title: document.title,
    viewport: { w: window.innerWidth, h: window.innerHeight, scrollY: Math.round(window.scrollY), scrollH: document.documentElement ? document.documentElement.scrollHeight : 0 },
    elements: els,
    text
  };
})()
"""


def _eval_js_raw(tab_id: str, expr: str, member_id: str = "", timeout: float = 20.0) -> Any:
    port = int(core.get_platform_config().get("browser_port") or DEFAULT_PORT)
    tab = _ensure_tab_for_member(member_id, tab_id, port)
    with _CdpClient(tab["ws_url"], timeout=timeout) as cdp:
        res = cdp.call("Runtime.evaluate", {"expression": expr, "returnByValue": True, "awaitPromise": True}, timeout=timeout)
        if res.get("exceptionDetails"):
            raise RuntimeError(f"JS error: {res['exceptionDetails'].get('text', 'exception')}")
        return (res.get("result") or {}).get("value")


def _dispatch_real_mouse_click(cdp: _CdpClient, x: float, y: float) -> None:
    """Send real Chrome hardware pointer events (works on Angular mat-select, React portals, Clarivate WoS)."""
    cx, cy = float(x), float(y)
    cdp.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": cx, "y": cy, "button": "none"})
    time.sleep(0.05)
    cdp.call("Input.dispatchMouseEvent", {"type": "mousePressed", "x": cx, "y": cy, "button": "left", "clickCount": 1})
    time.sleep(0.06)
    cdp.call("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": cx, "y": cy, "button": "left", "clickCount": 1})


def _resolve_target_js(target: str | int) -> str:
    """JS snippet returning {ok, el, ox, oy} supporting index, 'text:...' substring (incl. Shadow DOM), or CSS selector."""
    raw = str(target or "").strip()
    if raw.isdigit():
        idx = int(raw)
        return f"""
        (() => {{
          const hit = window.__shRefs && window.__shRefs[{idx}];
          if (hit && hit.el && hit.el.isConnected) return {{ ok: true, el: hit.el, ox: hit.ox || 0, oy: hit.oy || 0 }};
          const q = document.querySelector('[data-sh-idx="{idx}"]');
          return q ? {{ ok: true, el: q, ox: 0, oy: 0 }} : {{ ok: false, error: '未找到编号为 {idx} 的元素，请先刷新 browser_snapshot' }};
        }})()
        """
    if raw.lower().startswith("text:"):
        needle = raw[5:].strip().lower()
        return f"""
        (() => {{
          const needle = {json.dumps(needle)};
          const SEL = 'a,button,input,select,[role="button"],[role="link"],[role="option"],[role="menuitem"],[role="combobox"],mat-option,mat-select,li,label,span';
          let best = null;
          function scan(root, ox, oy, d) {{
            if (!root || d > 5) return;
            let list = [];
            try {{ list = root.querySelectorAll(SEL); }} catch (e) {{}}
            for (const el of list) {{
              const txt = (el.innerText || el.value || el.getAttribute('aria-label') || el.getAttribute('title') || '').replace(/\\s+/g, ' ').trim().toLowerCase();
              if (!txt || !txt.includes(needle)) continue;
              const r = el.getBoundingClientRect();
              if (r.width < 4 || r.height < 4) continue;
              const score = (txt === needle ? 0 : 10) + txt.length;
              if (!best || score < best.score) best = {{ el, ox, oy, score }};
            }}
            for (const n of root.querySelectorAll('*')) {{
              if (n.shadowRoot) scan(n.shadowRoot, ox, oy, d + 1);
              if (n.tagName === 'IFRAME') {{
                try {{
                  const fr = n.getBoundingClientRect();
                  if (n.contentDocument) scan(n.contentDocument, ox + fr.left, oy + fr.top, d + 1);
                }} catch (e) {{}}
              }}
            }}
          }}
          scan(document, 0, 0, 0);
          return best ? {{ ok: true, el: best.el, ox: best.ox, oy: best.oy }} : {{ ok: false, error: '未找到包含文字的元素: ' + needle }};
        }})()
        """
    return f"""
    (() => {{
      function findCss(root, ox, oy, d) {{
        if (!root || d > 5) return null;
        try {{
          const q = root.querySelector({json.dumps(raw)});
          if (q) return {{ ok: true, el: q, ox, oy }};
        }} catch (e) {{}}
        for (const n of root.querySelectorAll('*')) {{
          if (n.shadowRoot) {{
            const h = findCss(n.shadowRoot, ox, oy, d + 1);
            if (h) return h;
          }}
          if (n.tagName === 'IFRAME') {{
            try {{
              const fr = n.getBoundingClientRect();
              if (n.contentDocument) {{
                const h = findCss(n.contentDocument, ox + fr.left, oy + fr.top, d + 1);
                if (h) return h;
              }}
            }} catch (e) {{}}
          }}
        }}
        return null;
      }}
      return findCss(document, 0, 0, 0) || {{ ok: false, error: '未找到元素: ' + {json.dumps(raw)} }};
    }})()
    """


def snapshot(
    tab_id: str = "",
    max_chars: int = 7000,
    project_id: str = "",
    member_id: str = "",
    take_screenshot: bool = False,
) -> dict[str, Any]:
    val = _eval_js_raw(tab_id, _SNAPSHOT_JS, member_id=member_id) or {}
    url = str(val.get("url") or "")
    title = str(val.get("title") or "")
    text = str(val.get("text") or "")[:max(1000, min(int(max_chars or 7000), 20000))]
    elements = val.get("elements") or []
    needs_human, human_kind = _detect_needs_human(url, title, text)
    if human_kind == "captcha":
        elements = []
    if take_screenshot:
        try:
            screenshot_bytes(tab_id, member_id=member_id)
        except Exception:
            pass
    return {
        "ok": True,
        "member_tab": member_id or "default",
        "url": url,
        "title": title,
        "viewport": val.get("viewport") or {},
        "needs_human": needs_human,
        "human_kind": human_kind,
        "elements": elements,
        "text": text,
    }


def click(target: str | int, tab_id: str = "", wait_ms: int = 900, member_id: str = "", hover: bool = False) -> dict[str, Any]:
    """Click by snapshot index, 'text:Label' substring, or CSS selector using real CDP mouse pointer events."""
    port = int(core.get_platform_config().get("browser_port") or DEFAULT_PORT)
    tab = _ensure_tab_for_member(member_id, tab_id, port)
    before = {t["id"] for t in list_tabs(port)}
    locate_js = f"""
    (() => {{
      const hit = {_resolve_target_js(target)};
      if (!hit || !hit.ok || !hit.el) return hit || {{ ok: false, error: '未找到目标元素' }};
      const el = hit.el;
      try {{ el.scrollIntoView({{ block: 'center', inline: 'center' }}); }} catch (e) {{}}
      const r = el.getBoundingClientRect();
      if (el.disabled || el.getAttribute("aria-disabled")==="true") return {{ok:false,error:"目标不可用"}};
      let x = r.left + r.width / 2, y = r.top + r.height / 2;
      let win = el.ownerDocument.defaultView;
      while (win && win !== window) {{
        const frame = win.frameElement;
        if (!frame) return {{ok:false,error:"请重新获取页面快照"}};
        const box = frame.getBoundingClientRect();
        x += box.left + frame.clientLeft; y += box.top + frame.clientTop;
        win = win.parent;
      }}
      const cx = Math.round(x), cy = Math.round(y);
      const root = el.getRootNode();
      const topEl = root.elementFromPoint?.(r.left + r.width / 2,r.top + r.height / 2);
      if (topEl && topEl !== el && !el.contains(topEl) && !topEl.contains(el))
        return {{ok:false,error:"目标被遮挡，请检查弹窗或滚动后再试"}};
      return {{
        ok: true,
        tag: (el.tagName || '').toLowerCase(),
        label: (el.innerText || el.getAttribute('aria-label') || '').replace(/\\s+/g, ' ').trim().slice(0, 70),
        cx, cy, w: Math.round(r.width), h: Math.round(r.height)
      }};
    }})()
    """
    with _CdpClient(tab["ws_url"], timeout=15) as cdp:
        res_raw = cdp.call("Runtime.evaluate", {"expression": locate_js, "returnByValue": True}, timeout=12)
        loc = (res_raw.get("result") or {}).get("value") or {"ok": False, "error": "locate failed"}
        if not loc.get("ok"):
            return loc
        if loc.get("w",0)<=0 or loc.get("h",0)<=0:
            return {"ok":False, "error":"目标不可见，请重新获取快照"}
        if hover:
            cdp.call("Input.dispatchMouseEvent", {"type":"mouseMoved","x":loc["cx"],"y":loc["cy"]})
        else:
            _dispatch_real_mouse_click(cdp, loc["cx"], loc["cy"])
    if wait_ms > 0:
        time.sleep(min(wait_ms, 5000) / 1000.0)
    after = list_tabs(port)
    loc["new_tabs"] = [t["id"] for t in after if t.get("openerId")==tab["id"] and t["id"] not in before]
    loc["url"] = next((t["url"] for t in after if t["id"]==tab["id"]), "")
    return loc


def click_xy(x: float, y: float, tab_id: str = "", wait_ms: int = 900, member_id: str = "") -> dict[str, Any]:
    """Click an exact viewport coordinate (useful after inspecting browser_screenshot)."""
    port = int(core.get_platform_config().get("browser_port") or DEFAULT_PORT)
    tab = _ensure_tab_for_member(member_id, tab_id, port)
    with _CdpClient(tab["ws_url"], timeout=12) as cdp:
        _dispatch_real_mouse_click(cdp, float(x), float(y))
    if wait_ms > 0:
        time.sleep(min(wait_ms, 5000) / 1000.0)
    return {"ok": True, "x": float(x), "y": float(y)}


def type_text(target: str | int, text: str, press_enter: bool = False, tab_id: str = "", member_id: str = "") -> dict[str, Any]:
    port = int(core.get_platform_config().get("browser_port") or DEFAULT_PORT)
    tab = _ensure_tab_for_member(member_id, tab_id, port)
    js = f"""
    (() => {{
      const hit = {_resolve_target_js(target)};
      if (!hit || !hit.ok || !hit.el) return hit || {{ ok: false, error: '未找到输入框' }};
      const el = hit.el;
      const tp = (el.getAttribute('type') || '').toLowerCase();
      if (el.disabled || el.readOnly) return {{ok:false,error:"输入框不可编辑"}};
      if (tp === 'password' || el.autocomplete === 'one-time-code') return {{ ok: false, refused: true, error: 'REFUSED_PASSWORD_FIELD: 请由 PI 本人在浏览器窗口输入密码，严禁自动填密。' }};
      try {{ el.scrollIntoView({{ block: 'center' }}); }} catch (e) {{}}
      el.focus();
      if (el.getAttribute('contenteditable') === 'true') {{
        el.textContent = {json.dumps(text)};
      }} else {{
        const proto = el.tagName === 'TEXTAREA' ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;
        const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
        if (setter) setter.call(el, {json.dumps(text)});
        else el.value = {json.dumps(text)};
      }}
      el.dispatchEvent(new Event('input', {{ bubbles: true }}));
      el.dispatchEvent(new Event('change', {{ bubbles: true }}));
      return {{ ok: true, tag: (el.tagName || '').toLowerCase() }};
    }})()
    """
    with _CdpClient(tab["ws_url"], timeout=15) as cdp:
        res_raw = cdp.call("Runtime.evaluate", {"expression": js, "returnByValue": True}, timeout=12)
        res = (res_raw.get("result") or {}).get("value") or {"ok": False}
        if res.get("ok") and press_enter:
            cdp.call("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13})
            cdp.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13})
            time.sleep(0.8)
    return res


def select_option(target: str | int, option_text: str, tab_id: str = "", member_id: str = "") -> dict[str, Any]:
    """Select an option in either a native <select> OR a custom SPA dropdown (Angular mat-select / Clarivate / ARIA combobox)."""
    opt_q = (option_text or "").strip()
    if not opt_q:
        raise ValueError("option_text 不能为空")
    port = int(core.get_platform_config().get("browser_port") or DEFAULT_PORT)
    tab = _ensure_tab_for_member(member_id, tab_id, port)

    # Step 1: Check if native <select>
    native_js = f"""
    (() => {{
      const hit = {_resolve_target_js(target)};
      if (!hit || !hit.ok || !hit.el) return {{ found: false, error: (hit && hit.error) || '未找到下拉框' }};
      const el = hit.el;
      if (el.tagName === 'SELECT') {{
        const needle = {json.dumps(opt_q.lower())};
        for (let i = 0; i < el.options.length; i++) {{
          const o = el.options[i];
          if ((o.text || '').toLowerCase().includes(needle) || (o.value || '').toLowerCase().includes(needle)) {{
            el.selectedIndex = i;
            el.dispatchEvent(new Event('input', {{ bubbles: true }}));
            el.dispatchEvent(new Event('change', {{ bubbles: true }}));
            return {{ found: true, native: true, ok: true, selected: o.text }};
          }}
        }}
        return {{ found: true, native: true, ok: false, error: '原生下拉框中未匹配到选项: ' + {json.dumps(opt_q)}, options: Array.from(el.options).slice(0, 20).map(o => o.text) }};
      }}
      el.scrollIntoView({{ block: 'center' }});
      const r = el.getBoundingClientRect();
      return {{ found: true, native: false, cx: Math.round((hit.ox||0) + r.left + r.width/2), cy: Math.round((hit.oy||0) + r.top + r.height/2), tag: el.tagName.toLowerCase() }};
    }})()
    """
    with _CdpClient(tab["ws_url"], timeout=18) as cdp:
        r1 = (cdp.call("Runtime.evaluate", {"expression": native_js, "returnByValue": True}, timeout=12).get("result") or {}).get("value") or {}
        if not r1.get("found"):
            return {"ok": False, "error": r1.get("error", "未找到下拉控件")}
        if r1.get("native"):
            return r1

        # Step 2: Custom SPA dropdown — real CDP mouse click to open popup/overlay!
        _dispatch_real_mouse_click(cdp, r1["cx"], r1["cy"])
        time.sleep(0.65)

        # If clicking opened/focused a filterable combobox input, type option_text to filter long lists (e.g. Clarivate institutions!)
        filter_js = f"""
        (() => {{
          const ae = document.activeElement;
          if (ae && (ae.tagName === 'INPUT' || ae.getAttribute('role') === 'combobox') && (ae.getAttribute('type') || '').toLowerCase() !== 'password') {{
            const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set;
            if (setter) setter.call(ae, {json.dumps(opt_q)});
            else ae.value = {json.dumps(opt_q)};
            ae.dispatchEvent(new Event('input', {{ bubbles: true }}));
            return true;
          }}
          return false;
        }})()
        """
        typed_filter = (cdp.call("Runtime.evaluate", {"expression": filter_js, "returnByValue": True}, timeout=6).get("result") or {}).get("value")
        if typed_filter:
            time.sleep(0.7)

        # Step 3: Find matching visible option across DOM, CDK overlays, Shadow DOM & iframes
        find_opt_js = f"""
        (() => {{
          const needle = {json.dumps(opt_q.lower())};
          const SEL = '[role="option"], mat-option, .mat-option, .mdc-list-item, [role="menuitem"], .dropdown-item, li, button, a';
          let best = null;
          function scan(root, ox, oy, d) {{
            if (!root || d > 5) return;
            let nodes = [];
            try {{ nodes = root.querySelectorAll(SEL); }} catch (e) {{}}
            for (const el of nodes) {{
              const r = el.getBoundingClientRect();
              if (r.width < 8 || r.height < 8 || r.bottom < 0 || r.top > window.innerHeight) continue;
              const txt = (el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim();
              const low = txt.toLowerCase();
              if (!low || !low.includes(needle)) continue;
              const isRoleOpt = el.getAttribute('role') === 'option' || el.tagName.toLowerCase() === 'mat-option';
              const score = (isRoleOpt ? 0 : 20) + (low === needle ? 0 : 10) + txt.length;
              if (!best || score < best.score) {{
                best = {{ txt: txt.slice(0, 80), cx: Math.round(ox + r.left + r.width/2), cy: Math.round(oy + r.top + r.height/2), score }};
              }}
            }}
            for (const n of root.querySelectorAll('*')) {{
              if (n.shadowRoot) scan(n.shadowRoot, ox, oy, d + 1);
            }}
          }}
          scan(document, 0, 0, 0);
          return best ? {{ ok: true, ...best }} : {{ ok: false, error: '已展开下拉菜单，但未找到匹配选项: ' + {json.dumps(opt_q)} }};
        }})()
        """
        opt_hit = (cdp.call("Runtime.evaluate", {"expression": find_opt_js, "returnByValue": True}, timeout=10).get("result") or {}).get("value") or {}
        if not opt_hit.get("ok"):
            return opt_hit
        _dispatch_real_mouse_click(cdp, opt_hit["cx"], opt_hit["cy"])
        time.sleep(0.6)
        return {"ok": True, "native": False, "selected": opt_hit["txt"], "cx": opt_hit["cx"], "cy": opt_hit["cy"]}


_KEY_MAP = {
    "enter": ("Enter", "Enter", 13),
    "escape": ("Escape", "Escape", 27),
    "esc": ("Escape", "Escape", 27),
    "tab": ("Tab", "Tab", 9),
    "arrowdown": ("ArrowDown", "ArrowDown", 40),
    "down": ("ArrowDown", "ArrowDown", 40),
    "arrowup": ("ArrowUp", "ArrowUp", 38),
    "up": ("ArrowUp", "ArrowUp", 38),
    "backspace": ("Backspace", "Backspace", 8),
    "space": (" ", "Space", 32),
    "pagedown": ("PageDown", "PageDown", 34),
    "pageup": ("PageUp", "PageUp", 33),
}


def press_key(key: str, tab_id: str = "", member_id: str = "") -> dict[str, Any]:
    k_key, k_code, vk = _KEY_MAP.get((key or "").strip().lower(), (key, key, 0))
    port = int(core.get_platform_config().get("browser_port") or DEFAULT_PORT)
    tab = _ensure_tab_for_member(member_id, tab_id, port)
    with _CdpClient(tab["ws_url"], timeout=10) as cdp:
        cdp.call("Input.dispatchKeyEvent", {"type": "keyDown", "key": k_key, "code": k_code, "windowsVirtualKeyCode": vk})
        cdp.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": k_key, "code": k_code, "windowsVirtualKeyCode": vk})
    time.sleep(0.35)
    return {"ok": True, "key": k_key}


def wait_for(text: str = "", selector: str = "", timeout_s: int = 10, project_id: str = "", member_id: str = "") -> dict[str, Any]:
    """Wait until dynamic SPA finishes loading text/selector (e.g. Scopus result table), then return fresh snapshot."""
    deadline = time.time() + max(1, min(int(timeout_s or 10), 30))
    needle = (text or "").strip().lower()
    sel = (selector or "").strip()
    matched = False
    while time.time() < deadline:
        check_js = f"""
        (() => {{
          const txt = (document.body && document.body.innerText || '').toLowerCase();
          const hasText = {json.dumps(bool(needle))} ? txt.includes({json.dumps(needle)}) : true;
          const hasSel = {json.dumps(bool(sel))} ? Boolean(document.querySelector({json.dumps(sel)})) : true;
          const ready = document.readyState === 'complete';
          return {{ matched: hasText && hasSel && ({json.dumps(bool(needle or sel))} || ready) }};
        }})()
        """
        try:
            r = _eval_js_raw("", check_js, member_id=member_id, timeout=5) or {}
            if r.get("matched"):
                matched = True
                break
        except Exception:
            pass
        time.sleep(0.45)
    snap = snapshot(max_chars=7000, project_id=project_id, member_id=member_id)
    snap["waited_matched"] = matched
    return snap


def go_back(project_id: str = "", member_id: str = "") -> dict[str, Any]:
    _eval_js_raw("", "window.history.back(); true", member_id=member_id, timeout=8)
    time.sleep(1.2)
    return snapshot(max_chars=5000, project_id=project_id, member_id=member_id)


def save_screenshot_for_agent(project_id: str = "", member_id: str = "") -> dict[str, Any]:
    """Save current browser viewport PNG into project team_hub/.browser_shots/ so vision agents can inspect it via read_file."""
    proj = core.get_project(project_id)
    root = Path(proj["root_path"]).resolve()
    shot_dir = root / "team_hub" / ".browser_shots"
    shot_dir.mkdir(parents=True, exist_ok=True)
    raw = screenshot_bytes(member_id=member_id)
    fname = f"{core.slugify_id(member_id or 'shared')}_latest.png"
    dest = shot_dir / fname
    dest.write_bytes(raw)
    tab = _ensure_tab_for_member(member_id, "", int(core.get_platform_config().get("browser_port") or DEFAULT_PORT))
    return {
        "ok": True,
        "path": str(dest),
        "rel_path": f"team_hub/.browser_shots/{fname}",
        "bytes": len(raw),
        "url": tab.get("url", ""),
        "title": tab.get("title", ""),
        "hint": "可直接用 read_file 查看该 PNG 截图识别页面布局，再用 browser_click / browser_click_xy / browser_select 操作。",
    }


def switch_tab(tab_id: str = "", member_id: str = "") -> dict[str, Any]:
    port = int(core.get_platform_config().get("browser_port") or DEFAULT_PORT)
    tabs = list_tabs(port)
    if member_id:
        owned = {v for k,v in core.list_member_tabs().items() if k!=member_id}
        tabs = [t for t in tabs if t["id"] not in owned]
    if not tab_id:
        return {"ok": True, "tabs": [{k: v for k, v in t.items() if k != "ws_url"} for t in tabs]}
    hit = next((t for t in tabs if t["id"] == tab_id or tab_id in t.get("url", "") or tab_id in t.get("title", "")), None)
    if not hit and tab_id.isdigit():
        i = int(tab_id) - 1
        if 0 <= i < len(tabs):
            hit = tabs[i]
    if not hit:
        return {"ok": False, "error": f"未找到标签页: {tab_id}", "tabs": [{k: v for k, v in t.items() if k != "ws_url"} for t in tabs]}
    if member_id:
        core.set_member_tab(member_id, hit["id"], hit.get("url", ""))
    try:
        with _CdpClient(hit["ws_url"], timeout=8) as cdp:
            cdp.call("Page.bringToFront")
    except Exception:
        return {"ok":False,"error":"无法切换到该标签页，请重新获取标签列表"}
    return {"ok": True, "active_tab": {k: v for k, v in hit.items() if k != "ws_url"}}


def scroll(dy: int = 600, tab_id: str = "", member_id: str = "") -> dict[str, Any]:
    val = _eval_js_raw(tab_id, f"window.scrollBy(0, {int(dy)}); ({{ ok: true, scrollY: window.scrollY }})", member_id=member_id)
    return val or {"ok": True}


def download_url(url: str, filename: str = "", project_id: str = "", member_id: str = "") -> dict[str, Any]:
    """Download a PDF/CSV/RIS/BIB using the shared Chrome's authenticated cookies (CORS-free, supports cross-domain CDNs)."""
    target = (url or "").strip()
    if not target:
        raise ValueError("url 不能为空")
    port = int(core.get_platform_config().get("browser_port") or DEFAULT_PORT)
    if not is_running(port):
        launch(target, project_id=project_id, bring_front=False, member_id=member_id)

    proj = core.get_project(project_id)
    dl_dir = default_download_dir(proj["id"])
    tab = _ensure_tab_for_member(member_id, "", port)

    # Pull live browser cookies (including HttpOnly institutional SSO cookies) + User-Agent over localhost CDP
    cj = http.cookiejar.CookieJar()
    ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    with _CdpClient(tab["ws_url"], timeout=15) as cdp:
        try:
            ua_res = cdp.call("Runtime.evaluate", {"expression": "navigator.userAgent", "returnByValue": True}, timeout=5)
            if (ua_res.get("result") or {}).get("value"):
                ua = str(ua_res["result"]["value"])
        except Exception:
            pass
        cookies_res = cdp.call("Storage.getCookies", {}, timeout=10)
        for ck in cookies_res.get("cookies") or []:
            domain = str(ck.get("domain") or "")
            name = str(ck.get("name") or "")
            if not domain or not name:
                continue
            exp = ck.get("expires")
            exp_int = int(exp) if isinstance(exp, (int, float)) and exp > 0 else None
            c_obj = http.cookiejar.Cookie(
                version=0,
                name=name,
                value=str(ck.get("value") or ""),
                port=None,
                port_specified=False,
                domain=domain,
                domain_specified=True,
                domain_initial_dot=domain.startswith("."),
                path=str(ck.get("path") or "/"),
                path_specified=True,
                secure=bool(ck.get("secure")),
                expires=exp_int,
                discard=exp_int is None,
                comment=None,
                comment_url=None,
                rest={"HttpOnly": None} if ck.get("httpOnly") else {},
                rfc2109=False,
            )
            cj.set_cookie(c_obj)

    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    req = urllib.request.Request(
        target,
        headers={
            "User-Agent": ua,
            "Accept": "application/pdf,application/octet-stream,text/csv,*/*;q=0.8",
            "Referer": tab.get("url") or target,
        },
    )
    try:
        with opener.open(req, timeout=45) as resp:
            final_url = resp.geturl() or target
            ct = str(resp.headers.get("Content-Type") or "").lower()
            cd = str(resp.headers.get("Content-Disposition") or "")
            raw = resp.read(50 * 1024 * 1024 + 1)
            if len(raw) > 50 * 1024 * 1024:
                return {"ok": False, "error": "文件超过 50 MB，请在浏览器窗口直接点击下载"}
    except urllib.error.HTTPError as exc:
        return {"ok": False, "status": exc.code, "final_url": target, "error": f"HTTP {exc.code} {exc.reason}"}
    except Exception as exc:
        return {"ok": False, "final_url": target, "error": str(exc)}

    # Smart IEEE Xplore stamp.jsp wrapper auto-unwrap -> fetch actual embedded getPDF.jsp binary!
    if ("text/html" in ct or raw[:200].lstrip().lower().startswith((b"<!doctype html", b"<html"))) and not (filename or "").endswith(".html"):
        html_txt = raw[:12000].decode("utf-8", errors="replace")
        m_ieee = re.search(r'<iframe[^>]+src=["\']([^"\']*getPDF\.jsp[^"\']+)["\']', html_txt, re.I)
        if m_ieee:
            pdf_sub = urllib.parse.urljoin(final_url, m_ieee.group(1).replace("&amp;", "&"))
            try:
                req2 = urllib.request.Request(
                    pdf_sub,
                    headers={"User-Agent": ua, "Accept": "application/pdf,*/*;q=0.8", "Referer": final_url},
                )
                with opener.open(req2, timeout=45) as resp2:
                    ct2 = str(resp2.headers.get("Content-Type") or "").lower()
                    cd2 = str(resp2.headers.get("Content-Disposition") or "")
                    raw2 = resp2.read(50 * 1024 * 1024 + 1)
                    if "pdf" in ct2 or raw2[:5] == b"%PDF-":
                        final_url, ct, cd, raw = resp2.geturl() or pdf_sub, ct2, cd2, raw2
            except Exception:
                pass

    # Detect silent redirect to HTML login/paywall page!
    if ("text/html" in ct or raw[:200].lstrip().lower().startswith((b"<!doctype html", b"<html"))) and not (filename or "").endswith(".html"):
        nh, hk = _detect_needs_human(final_url, "", raw[:2000].decode("utf-8", errors="replace"))
        return {
            "ok": False,
            "needs_human": True,
            "human_kind": hk or "login",
            "final_url": final_url,
            "error": "返回的是网页而非文件（通常表示尚未完成机构登录或需要点击页面 PDF 按钮），请先调 browser_request_human。",
        }

    fname = (filename or "").strip()
    if not fname:
        m_cd = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";\r\n]+)"?', cd, re.I)
        if m_cd:
            fname = urllib.parse.unquote(m_cd.group(1)).strip()
    if not fname:
        p_name = Path(urllib.parse.urlparse(final_url).path).name
        fname = p_name if "." in p_name else f"paper_{int(time.time())}.pdf"
    fname = re.sub(r'[<>:"/\\|?*]+', "_", fname).strip("._ ") or f"paper_{int(time.time())}.pdf"
    if "pdf" in ct and not fname.lower().endswith(".pdf"):
        fname += ".pdf"

    dest = dl_dir / fname
    dest.write_bytes(raw)
    digest = hashlib.sha256(raw).hexdigest()
    root = Path(proj["root_path"]).resolve()
    try:
        rel = dest.resolve().relative_to(root).as_posix()
    except ValueError:
        rel = str(dest)
    rec = core.record_download(proj["id"], final_url, fname, rel, digest, len(raw))
    return {"ok": True, "download": rec}
