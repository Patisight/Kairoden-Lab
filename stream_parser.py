#!/usr/bin/env python3
"""
stream_parser.py — Real-time CLI event parser & log rotation for Kairoden Lab.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

NOISE_PATTERNS = (
    re.compile(r"Reading additional input from stdin", re.I),
    re.compile(r"failed to refresh available models:\s*request timed out", re.I),
    re.compile(r"ZCode Built-in skipped \(not-due\)", re.I),
    re.compile(r"ZCode Built-in unchanged", re.I),
    re.compile(r"ZCode Built-in stale revision=", re.I),
    re.compile(r"Warning:\s*-c/--config for model_reasoning_effort is deprecated", re.I),
    re.compile(r"Codex is ignoring \d+ unrecognized configuration setting", re.I),
    re.compile(r"computer_use\.windows\.always_allowed_app_ids.*is ignored", re.I),
    re.compile(r"statsig_client::evaluations::.*timed out", re.I),
    re.compile(r"Model metadata for .+ not found\. Defaulting to fallback metadata", re.I),
    re.compile(r"root agent idle;\s*waiting up to .+ for \d+ background task", re.I),
)


def _now_hms() -> str:
    return time.strftime("%H:%M:%S")


def _clip(text: Any, limit: int = 240) -> str:
    s = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    return s if len(s) <= limit else s[:limit].rstrip() + "…"


def _short_path(path_str: str, project_root: str = "") -> str:
    s = str(path_str or "").strip()
    if project_root and s.lower().startswith(project_root.lower()):
        s = s[len(project_root):].lstrip("\\/")
    return s.replace("\\", "/")


def is_noise_stderr(line: str) -> bool:
    return any(p.search(line or "") for p in NOISE_PATTERNS)


def classify_runtime_error(text: str) -> tuple[str, str, str]:
    """Classify a CLI failure into (category, short_zh_reason, recovery_hint)."""
    raw = text or ""
    low = raw.lower()
    if any(k in low for k in ("hit your usage limit", "usage limit reached", "insufficient_quota", "quota exceeded", "exceeded your current quota")):
        m = re.search(r"try again at\s+([A-Za-z0-9,:\s]+?)(?:\.|\n|$)", raw, re.I)
        reset = m.group(1).strip() if m else ""
        detail = f"账号额度已用尽（预计恢复：{reset}）" if reset else "账号额度已用尽"
        return "quota", detail, "等待额度恢复后再恢复该成员自动派单，或临时切换其他引擎/模型。"
    if "402" in low and ("insufficient balance" in low or "payment required" in low or "deepseek" in low):
        return "balance_402", "上游 API 余额不足（HTTP 402）", "检查对应供应商余额；若仅网页搜索报错，改用本机研究浏览器或本地原文。"
    if "subscription ended" in low or "payment method" in low:
        return "auth", "订阅已过期或支付需重新授权", "检查客户端订阅与登录状态后再恢复。"
    if "invalid api key" in low or "unauthorized" in low or "authentication failed" in low or ("401" in low and "api" in low):
        return "auth", "API 密钥或登录态失效", "重新登录客户端或核对供应商密钥配置。"
    if re.search(r"\b(502|503|504)\b|bad gateway|service unavailable|gateway time[- ]?out", low):
        m_code = re.search(r"\b(502|503|504)\b", raw)
        code = m_code.group(1) if m_code else "5xx"
        return "gateway_5xx", f"上游网关故障（HTTP {code}）", "多为供应商节点波动，可稍后重跑这一轮或临时换备用模型。"
    if "und_err_connect_timeout" in low or "connect timeout error" in low:
        return "connect_timeout", "连接供应商 API 超时（网络/代理波动）", "检查本机代理或网络连通性后再重跑。"
    if "econnreset" in low or "socket disconnected before secure tls" in low:
        return "tls_reset", "TLS 连接被重置（网络抖动）", "属瞬时断连，可直接重跑这一轮。"
    if "max-tokens" in low or "max_tokens" in low:
        return "max_tokens", "单轮输出达到上限（max-tokens）", "拆小任务或要求分步落盘后再续跑。"
    if "streamgeneratecontent" in low and "eof" in low:
        return "eof", "模型流式连接意外断开（EOF）", "属网络/服务端瞬断，可直接重跑。"
    return "", "", ""


def filter_meaningful_error(text: str, limit: int = 900) -> str:
    keep = [ln.strip() for ln in (text or "").splitlines() if ln.strip() and not is_noise_stderr(ln)]
    if not keep:
        return ""
    joined = "\n".join(keep)
    cat, short_zh, _ = classify_runtime_error(joined)
    if cat and short_zh:
        return _clip(f"根因：{short_zh}\n{joined}", limit)
    return _clip(joined, limit)


def make_event(kind: str, label: str, detail: str = "", state: str = "info") -> dict[str, Any]:
    detail_lim = 4000 if kind == "narration" else 420
    return {
        "ts": _now_hms(),
        "kind": kind,
        "state": state,
        "label": _clip(label, 140),
        "detail": _clip(detail, detail_lim),
    }


def _extract_rel_path(text: str, project_root: str = "") -> str:
    s = str(text or "").strip()
    if not s:
        return ""
    m = re.search(r"(?:Path|path|rel_path)=([^,\n]+)", s)
    raw = m.group(1).strip().strip('"').strip("'") if m else s
    raw = _short_path(raw, project_root)
    if len(raw) > 120:
        return Path(raw).name or raw[-80:]
    return raw


def _domain_of(text: str) -> str:
    m = re.search(r"https?://([^/\s,]+)", str(text or ""))
    return m.group(1) if m else ""


def humanize_activity(ev: dict[str, Any], project_root: str = "") -> str:
    """Turn a raw CLI event into a concise plain-Chinese 1-line status for PI."""
    kind = str(ev.get("kind") or "")
    label = str(ev.get("label") or "")
    detail = str(ev.get("detail") or "")
    low_lbl = label.lower()

    if kind == "narration":
        if "正在生成" in label:
            return "正在组织回复内容…"
        return "已产出阶段说明，准备收尾或继续下一步"
    if kind == "usage":
        return "本轮执行已完成"
    if kind == "error":
        return f"遇到异常：{_clip(detail or label, 64)}"
    if kind == "status":
        if "已启动" in label or "启动" in label:
            return "正在启动会话并读取团队上下文…"
        if "思考" in label:
            return "正在思考分析方案…"
        return _clip(label, 64)

    # Browser & web search actions
    if "browser_request_human" in low_lbl:
        return "请求你在研究浏览器中人工操作（登录/验证）"
    if "browser_download_url" in low_lbl:
        dom = _domain_of(detail)
        return f"正在通过机构权限下载全文{('（' + dom + '）') if dom else ''}…"
    if "browser_open" in low_lbl:
        dom = _domain_of(detail)
        return f"正在浏览网页{('：' + dom) if dom else ''}…"
    if "browser_snapshot" in low_lbl:
        return "正在读取当前网页内容与控件…"
    if "browser_click" in low_lbl or "browser_select" in low_lbl:
        return "正在操作网页按钮或下拉菜单…"
    if "browser_type" in low_lbl:
        return "正在网页输入框填写检索词…"
    if "browser_screenshot" in low_lbl:
        return "正在截屏查看网页界面…"
    if "search_web" in low_lbl or "联网检索" in label:
        return f"正在联网检索资料：{_clip(detail.replace('query=', ''), 46)}"

    # Team MCP collaboration actions
    if "team_status" in low_lbl or "read_group_chat" in low_lbl or "read_inbox" in low_lbl or "read_worklog" in low_lbl:
        return "正在同步团队最新群聊与工作进展…"
    if "post_message" in low_lbl:
        return "正在向群聊发送汇报消息…"
    if "ask_pi" in low_lbl:
        return "正在向你发起置顶确认卡，等待指示…"
    if "delegate_plan" in low_lbl:
        return "正在拆解并分配团队子任务…"
    if "claim_task" in low_lbl:
        return "正在认领团队任务…"
    if "complete_task" in low_lbl:
        return "正在提交任务成果并交接…"
    if "log_work" in low_lbl:
        return "正在写入团队共享工作记录…"
    if "lock_path" in low_lbl:
        return "正在申请文件编辑锁…"

    # File operations
    if any(k in low_lbl for k in ("write_file", "edit_file", "replace_file", "已修改", "正在修改")):
        fp = _extract_rel_path(detail, project_root)
        fname = Path(fp).name if fp else "项目文件"
        return f"正在编写/修改：{fname}"
    if any(k in low_lbl for k in ("read_file", "view_file")):
        fp = _extract_rel_path(detail, project_root)
        if ".gemini" in fp or "steps/" in fp or "mcp/" in fp:
            return "正在查阅内部工具输出与上下文…"
        fname = Path(fp).name if fp else "项目资料"
        return f"正在阅读：{fname}"

    # Commands / scripts
    if kind == "cmd" or "run_command" in low_lbl or "运行命令" in label:
        if "python" in detail.lower():
            return "正在运行 Python 脚本核查/处理数据…"
        if any(k in detail.lower() for k in ("pdflatex", "xelatex", "bibtex", "latex")):
            return "正在编译 LaTeX 论文稿件…"
        return "正在运行本地命令检查文件…"

    return _clip(label, 64)


def extract_touched_files(events: list[dict[str, Any]], project_root: str = "") -> list[dict[str, str]]:
    """Return deduplicated project files written/edited/downloaded during a job."""
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    proot_norm = (project_root or "").replace("\\", "/").rstrip("/").lower()

    def _add(raw_path: str, action: str) -> None:
        p = str(raw_path or "").strip().strip('"').strip("'").replace("\\", "/")
        if not p or "…" in p:
            return
        if proot_norm and p.lower().startswith(proot_norm + "/"):
            p = p[len(proot_norm) + 1 :]
        elif re.match(r"^[A-Za-z]:/", p) or p.startswith("/"):
            return  # outside project root (e.g., internal .gemini brain scratch)
        if p.startswith(".") or ".gemini" in p:
            return
        key = p.lower()
        if key not in seen:
            seen.add(key)
            out.append({"path": p, "name": Path(p).name, "action": action})

    for ev in events:
        lbl = str(ev.get("label") or "").lower()
        det = str(ev.get("detail") or "")
        if any(k in lbl for k in ("write_file", "edit_file", "replace_file")):
            m = re.search(r"Path=([^,\n]+)", det)
            if m:
                _add(m.group(1), "写入" if "write" in lbl else "修改")
        elif ev.get("kind") == "file" and ("修改" in lbl or "edit:" in det or "add:" in det):
            for part in det.split(","):
                part = part.strip()
                if ":" in part:
                    act, fp = part.split(":", 1)
                    _add(fp, "新增" if act.strip() in ("add", "create") else "修改")
        elif "browser_download_url" in lbl:
            m = re.search(r"filename=([^,\n]+)", det)
            if m and m.group(1).strip():
                _add(f"Step1_系统文献调研与综述撰写/pdfs/{m.group(1).strip()}", "下载")
        elif ev.get("kind") == "narration":
            # Also catch explicit markdown project file links mentioned in final reply
            for m in re.finditer(r"file:///([A-Za-z]:/[^)\s]+)", det):
                _add(m.group(1), "产出")
    return out[:20]


def build_readable_feed(events: list[dict[str, Any]], project_root: str = "") -> list[dict[str, Any]]:
    """
    Convert raw tool-by-tool telemetry into a clean conversation-style progress stream:
    - Narration / stage replies & errors render as standalone Markdown cards.
    - Consecutive mechanical steps (file reads, browser ops, scripts, MCP sync) collapse into
      human-readable grouped pills (e.g. '🔍 查阅了 5 份资料 ▸', '🌐 浏览网页 4 步 ▸') that expand on click.
    """
    feed: list[dict[str, Any]] = []
    cur_group: dict[str, Any] | None = None

    def _flush() -> None:
        nonlocal cur_group
        if not cur_group:
            return
        cat = cur_group["category"]
        cnt = len(cur_group["items"])
        icon_map = {
            "read": "🔍",
            "write": "📝",
            "browser": "🌐",
            "cmd": "⚙️",
            "team": "💬",
            "tool": "🔧",
            "warn": "⚠",
        }
        names = cur_group["highlights"]
        hint = ("：" + "、".join(names[:3]) + (" 等" if len(names) > 3 else "")) if names else ""
        title_map = {
            "read": f"查阅了 {cnt} 次文件/资料{hint}",
            "write": f"编写/更新了 {cnt} 次文件{hint}",
            "browser": f"操作网页与检索 {cnt} 步{hint}",
            "cmd": f"运行了 {cnt} 次脚本/命令",
            "team": f"与团队同步协作 {cnt} 次{hint}",
            "tool": f"执行了 {cnt} 步工具操作",
            "warn": f"终端告警（已折叠 {cnt} 条）",
        }
        feed.append({
            "type": "group",
            "category": cat,
            "icon": icon_map.get(cat, "🔧"),
            "title": title_map.get(cat, f"执行了 {cnt} 步操作"),
            "count": cnt,
            "ts_start": cur_group["ts_start"],
            "ts_end": cur_group["ts_end"],
            "has_error": cur_group["has_error"],
            "items": cur_group["items"],
        })
        cur_group = None

    for ev in events:
        kind = str(ev.get("kind") or "")
        state = str(ev.get("state") or "")
        label = str(ev.get("label") or "")
        detail = str(ev.get("detail") or "")
        ts = str(ev.get("ts") or "")
        low_lbl = label.lower()

        # Skip noisy internal/duplicate start rows when a done row follows
        if state == "active" and kind in ("file", "cmd", "mcp", "search", "tool"):
            # Only keep active event if it's the VERY LAST event (still running right now!)
            if ev is not events[-1]:
                continue
        if "system_message" in low_lbl or "checkpoint" in low_lbl:
            continue

        # Standalone human cards: narration, error, usage, key status
        if kind == "narration":
            if state == "active" and ev is not events[-1]:
                continue
            _flush()
            feed.append({
                "type": "message",
                "ts": ts,
                "label": label,
                "text": detail,
                "active": state == "active",
            })
            continue
        if kind == "error" or state == "error":
            _flush()
            lbl_h = humanize_activity(ev, project_root)
            det_s = detail or label
            # QA-09: Fold repeated consecutive warnings/errors (e.g. reconnect spam) into a single counted alert!
            if feed and feed[-1].get("type") == "alert" and feed[-1].get("label") == lbl_h:
                feed[-1]["repeat_count"] = int(feed[-1].get("repeat_count") or 1) + 1
                feed[-1]["ts"] = ts
            else:
                feed.append({
                    "type": "alert",
                    "ts": ts,
                    "label": lbl_h,
                    "detail": det_s,
                    "repeat_count": 1,
                })
            continue
        if kind == "warn" or state == "warn":
            # Fold repeated stderr warnings cleanly so logs stay scannable!
            if cur_group and cur_group["category"] == "warn":
                cur_group["items"].append({
                    "ts": ts, "human": _clip(detail or label, 120), "label": label, "detail": _clip(detail, 260),
                    "active": False, "error": False,
                })
                cur_group["ts_end"] = ts
            else:
                _flush()
                cur_group = {
                    "category": "warn",
                    "ts_start": ts,
                    "ts_end": ts,
                    "has_error": False,
                    "highlights": [],
                    "items": [{
                        "ts": ts, "human": _clip(detail or label, 120), "label": label, "detail": _clip(detail, 260),
                        "active": False, "error": False,
                    }],
                }
            continue
        if kind == "usage":
            _flush()
            feed.append({
                "type": "milestone",
                "icon": "✅",
                "ts": ts,
                "label": "本轮执行结束",
                "detail": detail,
            })
            continue
        if kind == "status":
            if "启动" in label:
                _flush()
                feed.append({
                    "type": "milestone",
                    "icon": "🚀",
                    "ts": ts,
                    "label": label,
                    "detail": detail,
                })
            continue

        # Classify mechanical action into human-friendly collapsible group
        if any(k in low_lbl for k in ("write_file", "edit_file", "replace_file", "已修改", "正在修改")):
            cat = "write"
            hl = Path(_extract_rel_path(detail, project_root)).name
        elif any(k in low_lbl for k in ("browser", "search_web", "联网检索")):
            cat = "browser"
            hl = _domain_of(detail) or ("请求人工登录" if "request_human" in low_lbl else ("下载全文" if "download" in low_lbl else ""))
        elif kind == "mcp":
            cat = "team"
            hl = (
                "群聊汇报" if "post_message" in low_lbl else
                ("发起确认卡" if "ask_pi" in low_lbl else
                 ("写工作记录" if "log_work" in low_lbl else
                  ("提交任务" if "complete_task" in low_lbl else
                   ("分配任务" if "delegate_plan" in low_lbl else ""))))
            )
        elif kind == "cmd" or "run_command" in low_lbl or "运行命令" in label:
            cat = "cmd"
            hl = ""
        elif any(k in low_lbl for k in ("read_file", "view_file")):
            cat = "read"
            fp = _extract_rel_path(detail, project_root)
            hl = "" if (".gemini" in fp or "steps/" in fp or "mcp/" in fp) else Path(fp).name
        else:
            cat = "tool"
            hl = ""

        item_obj = {
            "ts": ts,
            "human": humanize_activity(ev, project_root),
            "label": label,
            "detail": _clip(detail, 260),
            "active": state == "active",
            "error": state == "error",
        }
        if cur_group and cur_group["category"] == cat and len(cur_group["items"]) < 25:
            cur_group["items"].append(item_obj)
            cur_group["ts_end"] = ts
            if state == "error":
                cur_group["has_error"] = True
            if hl and hl not in cur_group["highlights"]:
                cur_group["highlights"].append(hl)
        else:
            _flush()
            cur_group = {
                "category": cat,
                "ts_start": ts,
                "ts_end": ts,
                "has_error": state == "error",
                "highlights": [hl] if hl else [],
                "items": [item_obj],
            }
    _flush()
    return feed


def parse_codex_line(line: str, project_root: str = "") -> tuple[list[dict[str, Any]], dict[str, Any]]:
    s = (line or "").strip()
    if not s.startswith("{"):
        return [], {}
    try:
        ev = json.loads(s)
    except Exception:
        return [], {}

    etype = ev.get("type", "")
    info: dict[str, Any] = {}
    out: list[dict[str, Any]] = []

    if etype == "thread.started" and ev.get("thread_id"):
        info["session_id"] = str(ev["thread_id"])
        out.append(make_event("status", "会话已连接", f"thread: {info['session_id'][:14]}…", "info"))
    elif etype == "turn.started":
        out.append(make_event("status", "开始思考与执行", "", "active"))
    elif etype == "turn.completed":
        u = ev.get("usage") or {}
        if u:
            info["usage"] = {
                "input_tokens": int(u.get("input_tokens") or 0),
                "cached_tokens": int(u.get("cached_input_tokens") or 0),
                "output_tokens": int(u.get("output_tokens") or 0),
                "reasoning_tokens": int(u.get("reasoning_output_tokens") or 0),
            }
            out.append(
                make_event(
                    "usage",
                    "本轮完成",
                    f"输入 {u.get('input_tokens', 0):,}（缓存 {u.get('cached_input_tokens', 0):,}）· 输出 {u.get('output_tokens', 0):,}",
                    "done",
                )
            )
    elif etype in ("item.started", "item.completed"):
        item = ev.get("item") or {}
        itype = item.get("type", "")
        done = etype == "item.completed"
        st = "done" if done else "active"
        if itype == "agent_message":
            txt = str(item.get("text") or "").strip()
            if txt:
                phase = str(item.get("phase") or "")
                out.append(make_event("narration", "进展说明" if phase == "commentary" else "生成回复", txt, "done"))
                info["last_message"] = txt
        elif itype == "mcp_tool_call":
            srv = item.get("server") or "mcp"
            tool = item.get("tool") or ""
            args = item.get("arguments") or {}
            hint = ", ".join(f"{k}={_clip(v, 36)}" for k, v in list(args.items())[:3] if v not in (None, "")) if isinstance(args, dict) else ""
            if item.get("error"):
                out.append(make_event("mcp", f"调用 {srv}.{tool} 失败", _clip(item["error"], 200), "error"))
            else:
                out.append(make_event("mcp", f"{'完成' if done else '调用'} {srv}.{tool}", hint, st))
        elif itype == "command_execution":
            cmd = str(item.get("command") or "")
            m = re.search(r'-Command\s+"?(.*)"?$', cmd)
            if m:
                cmd = m.group(1).rstrip('"')
            ec = item.get("exit_code")
            if done and ec is not None:
                out.append(make_event("cmd", f"运行命令 (rc={ec})", _clip(cmd, 180), "done" if ec == 0 else "warn"))
            else:
                out.append(make_event("cmd", "正在运行命令", _clip(cmd, 180), "active"))
        elif itype == "file_change":
            changes = item.get("changes") or []
            if changes:
                summary = ", ".join(f"{c.get('kind','edit')}:{_short_path(str(c.get('path','')), project_root)}" for c in changes[:4])
                out.append(make_event("file", f"{'已修改' if done else '正在修改'} {len(changes)} 个文件", summary, st))
        elif itype == "web_search":
            q = item.get("query") or (item.get("action") or {}).get("query") or ""
            out.append(make_event("search", f"{'完成' if done else '正在'}联网检索", _clip(q, 160), st))
        elif itype == "tool_call" and not done:
            out.append(make_event("tool", f"调用工具 · {item.get('tool') or 'tool'}", "", "active"))
    elif etype == "error" and ev.get("message"):
        msg = str(ev["message"])
        info["error"] = msg
        out.append(make_event("error", "报错", msg, "error"))
    return out, info


class AgyStreamParser:
    def __init__(self, project_root: str = "") -> None:
        self.project_root = project_root
        self._text_buf: dict[int, str] = {}
        self._think_buf: dict[int, str] = {}
        self._active_steps: set[int] = set()

    def feed(self, line: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        s = (line or "").strip()
        if not s.startswith("{"):
            return [], {}
        try:
            ev = json.loads(s)
        except Exception:
            return [], {}
        etype = ev.get("event", "")
        out: list[dict[str, Any]] = []
        info: dict[str, Any] = {}

        if etype == "init":
            cid = str(ev.get("conversation_id") or "")
            if cid:
                info["session_id"] = cid
            model = str((ev.get("init") or {}).get("model") or "")
            out.append(make_event("status", "Antigravity 已启动", f"模型: {model or '默认'} · 会话 {cid[:12]}…", "active"))
        elif etype == "step_update":
            su = ev.get("step_update") or {}
            cid = str(su.get("conversation_id") or "")
            if cid:
                info["session_id"] = cid
            idx = int(su.get("step_index") or 0)
            st_raw = str(su.get("state") or "").upper()
            stype = str(su.get("step_type") or "")
            delta = str(su.get("text_delta") or "")
            if stype == "user_input":
                return out, info
            if stype in ("agent_response", "response"):
                self._text_buf[idx] = self._text_buf.get(idx, "") + delta
                if st_raw == "ACTIVE" and idx not in self._active_steps:
                    self._active_steps.add(idx)
                    out.append(make_event("narration", "正在生成回复", _clip(self._text_buf[idx], 160), "active"))
                elif st_raw == "DONE":
                    txt = self._text_buf.pop(idx, "").strip()
                    self._active_steps.discard(idx)
                    if txt:
                        info["agent_response_done"] = txt
                        out.append(make_event("narration", "阶段回复", txt, "done"))
            elif "think" in stype or "reason" in stype:
                self._think_buf[idx] = self._think_buf.get(idx, "") + delta
                if st_raw == "DONE":
                    txt = self._think_buf.pop(idx, "").strip()
                    if txt:
                        out.append(make_event("narration", "推理摘要", txt, "done"))
                elif idx not in self._active_steps:
                    self._active_steps.add(idx)
                    out.append(make_event("status", "正在思考", "", "active"))
            else:
                tinfo = su.get("tool_info") if isinstance(su.get("tool_info"), dict) else {}
                tname = str(su.get("tool_name") or tinfo.get("name") or su.get("name") or stype or "step")
                params = tinfo.get("parameters") if isinstance(tinfo.get("parameters"), dict) else (su.get("args") if isinstance(su.get("args"), dict) else {})
                # Show real MCP target tool name (e.g. call_mcp_tool -> emc-team.post_message)
                if tname == "call_mcp_tool" and params.get("ToolName"):
                    srv = params.get("ServerName") or "mcp"
                    tname = f"{srv}.{params['ToolName']}"
                    sub_args = params.get("Arguments") if isinstance(params.get("Arguments"), dict) else {}
                    summary = ", ".join(f"{k}={_clip(v, 36)}" for k, v in list(sub_args.items())[:4] if v not in (None, ""))
                else:
                    summary = next((str(su[k]) for k in ("summary", "command", "path", "query", "description", "error") if su.get(k)), "")
                    if not summary and params:
                        summary = ", ".join(f"{k}={_clip(v, 60)}" for k, v in list(params.items())[:3] if v not in (None, ""))
                if not summary and tinfo.get("output"):
                    summary = _clip(tinfo["output"], 160)
                if not summary and delta:
                    summary = delta
                st = "done" if st_raw == "DONE" else ("error" if st_raw == "ERROR" else "active")
                if st_raw == "ACTIVE" and idx in self._active_steps:
                    return out, info
                if st_raw == "ACTIVE":
                    self._active_steps.add(idx)
                elif st_raw in ("DONE", "ERROR"):
                    self._active_steps.discard(idx)
                kind = "file" if any(x in tname for x in ("file", "write", "edit", "view_file")) else (
                    "cmd" if any(x in tname for x in ("command", "run_")) else (
                        "search" if any(x in tname for x in ("search", "web", "browser")) else (
                            "mcp" if ("mcp" in tname or "." in tname) else "tool"
                        )
                    )
                )
                out.append(make_event(kind, f"{'完成' if st=='done' else ('失败' if st=='error' else '执行')} · {tname}", summary, st))
        elif etype == "result":
            res = ev.get("result") or {}
            if res.get("conversation_id"):
                info["session_id"] = str(res["conversation_id"])
            info["result_obj"] = res
            u = res.get("usage") or {}
            if u:
                info["usage"] = {
                    "input_tokens": int(u.get("input_tokens") or 0),
                    "cached_tokens": int(u.get("cache_read_tokens") or 0),
                    "output_tokens": int(u.get("output_tokens") or 0),
                    "thinking_tokens": int(u.get("thinking_tokens") or 0),
                }
            if str(res.get("status") or "") == "SUCCESS":
                detail = ""
                if u:
                    detail = f"输入 {u.get('input_tokens', 0):,} / 输出 {u.get('output_tokens', 0):,} / 思考 {u.get('thinking_tokens', 0):,}"
                out.append(make_event("usage", "本轮完成", detail, "done"))
            else:
                err_txt = str(res.get("error") or res.get("status") or "")
                info["error"] = err_txt
                out.append(make_event("error", "执行失败", err_txt, "error"))
        elif ev.get("error"):
            err_txt = str(ev["error"])
            info["error"] = err_txt
            out.append(make_event("error", "报错", err_txt, "error"))
        return out, info


def parse_dsh_line(line: str, project_root: str = "") -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Parse DeepSeek Harness `dsh --profile headless --json` NDJSON event line."""
    s = (line or "").strip()
    if not s.startswith("{"):
        return [], {}
    try:
        ev = json.loads(s)
    except Exception:
        return [], {}
    if not isinstance(ev, dict):
        return [], {}

    etype = str(ev.get("type") or "")
    out: list[dict[str, Any]] = []
    info: dict[str, Any] = {}

    if etype == "session":
        sid = str(ev.get("sessionId") or "")
        if sid:
            info["session_id"] = sid
        out.append(make_event("status", "DSH 会话已连接", f"session: {sid[:14]}…" if sid else "", "info"))
    elif etype == "status":
        phase = str(ev.get("phase") or "")
        if phase == "turn_start":
            out.append(make_event("status", "开始思考与执行", f"turn {ev.get('turn', 1)}", "active"))
        elif phase == "step_start":
            out.append(make_event("status", "正在思考", f"步骤 {ev.get('step', 1)}", "active"))
        elif phase == "step_end":
            u = ev.get("usage") or {}
            if isinstance(u, dict) and (u.get("inputTokens") or u.get("outputTokens") or u.get("totalTokens")):
                inp = int(u.get("inputTokens") or 0)
                out_t = int(u.get("outputTokens") or 0)
                tot = int(u.get("totalTokens") or (inp + out_t))
                info["usage"] = {
                    "input_tokens": inp,
                    "output_tokens": out_t,
                    "total_tokens": tot,
                }
        elif phase == "turn_end":
            reason = ev.get("reason") or {}
            if isinstance(reason, dict) and reason.get("kind") and reason.get("kind") != "completed":
                err_obj = reason.get("error") or {}
                err_msg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj or reason.get("kind"))
                if err_msg:
                    info["error"] = str(err_msg)
                    out.append(make_event("error", "执行异常", str(err_msg), "error"))
    elif etype == "text":
        txt = str(ev.get("text") or "").strip()
        if txt:
            info["text"] = txt
            out.append(make_event("narration", "阶段回复", txt, "done"))
    elif etype in ("tool_call", "tool_start", "tool_result", "tool_end"):
        tname = str(ev.get("toolName") or ev.get("name") or ev.get("tool") or "tool")
        args = ev.get("arguments") or ev.get("input") or ev.get("args") or {}
        hint = ""
        if isinstance(args, dict):
            hint = ", ".join(f"{k}={_clip(v, 36)}" for k, v in list(args.items())[:3] if v not in (None, ""))
        elif ev.get("error"):
            hint = _clip(ev.get("error"), 180)
        elif ev.get("output") or ev.get("result"):
            hint = _clip(ev.get("output") or ev.get("result"), 160)
        done = etype in ("tool_result", "tool_end")
        st = "error" if ev.get("error") or ev.get("isError") else ("done" if done else "active")
        low = tname.lower()
        kind = "file" if any(k in low for k in ("fs", "file", "read", "write", "edit")) else (
            "cmd" if any(k in low for k in ("bash", "pwsh", "shell", "cmd", "exec")) else (
                "search" if any(k in low for k in ("web", "search", "fetch")) else "tool"
            )
        )
        out.append(make_event(kind, f"{'完成' if st == 'done' else ('失败' if st == 'error' else '执行')} · {tname}", hint, st))
    elif etype == "error":
        err_msg = str(ev.get("message") or ev.get("error") or "")
        if err_msg:
            info["error"] = err_msg
            out.append(make_event("error", "报错", err_msg, "error"))
    elif etype == "final":
        sid = str(ev.get("sessionId") or "")
        if sid:
            info["session_id"] = sid
        txt = str(ev.get("text") or "").strip()
        if txt:
            info["final_text"] = txt
        reason = ev.get("reason") or {}
        kind = reason.get("kind") if isinstance(reason, dict) else ""
        if kind == "completed":
            out.append(make_event("usage", "本轮完成", f"session: {sid[:12]}…" if sid else "", "done"))
        else:
            err_obj = reason.get("error") if isinstance(reason, dict) else None
            err_msg = (err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj or "")) or str(kind or "未正常完成")
            info["error"] = err_msg
            out.append(make_event("error", "执行失败", err_msg, "error"))
    return out, info


def parse_zcode_result(obj: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    info: dict[str, Any] = {}
    out: list[dict[str, Any]] = []
    if obj.get("sessionId"):
        info["session_id"] = str(obj["sessionId"])
    u = obj.get("usage") or {}
    proj = obj.get("projection") or {}
    if u:
        info["usage"] = {
            "input_tokens": int(u.get("inputTokens") or 0),
            "cached_tokens": int(u.get("cacheReadTokens") or 0),
            "output_tokens": int(u.get("outputTokens") or 0),
            "reasoning_tokens": int(u.get("reasoningTokens") or 0),
            "total_tokens": int(u.get("totalTokens") or 0),
            "context_used": int(proj.get("contextUsed") or 0),
            "context_window": int(proj.get("contextWindow") or 0),
        }
        out.append(make_event("usage", "本轮完成", f"总 Token {u.get('totalTokens', 0):,}（推理 {u.get('reasoningTokens', 0):,}）", "done"))
    return out, info


def parse_stderr_line(line: str) -> dict[str, Any] | None:
    s = (line or "").strip()
    if not s or is_noise_stderr(s):
        return None
    low = s.lower()
    if any(k in low for k in ("error", "failed", "conflict", "exception")):
        return make_event("error", "终端错误", s, "error")
    return make_event("warn", "终端输出", s, "warn")


def detect_auth_or_quota_error(text: str) -> str:
    """Return short plain-Chinese reason if CLI failure looks like subscription/auth/quota outage."""
    cat, short_zh, _ = classify_runtime_error(text or "")
    if cat in ("quota", "auth"):
        return short_zh
    return ""


def parse_opencode_line(line: str, project_root: str = "") -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Parse one JSON event line from `opencode run --format json`."""
    s = (line or "").strip()
    if not s.startswith("{"):
        return [], {}
    try:
        ev = json.loads(s)
    except Exception:
        return [], {}
    if not isinstance(ev, dict):
        return [], {}
    out: list[dict[str, Any]] = []
    info: dict[str, Any] = {}
    sid = str(ev.get("sessionID") or ev.get("session_id") or "")
    if sid:
        info["session_id"] = sid
    etype = str(ev.get("type") or "").lower()
    part = ev.get("part") if isinstance(ev.get("part"), dict) else {}
    if etype == "text" or part.get("type") == "text":
        txt = str(part.get("text") or ev.get("text") or "").strip()
        if txt:
            info["text"] = txt
            out.append(make_event("narration", "生成回复", txt, "done"))
    elif etype in ("tool_use", "tool") or part.get("type") in ("tool", "tool-invocation"):
        tname = str(part.get("tool") or part.get("name") or ev.get("tool") or "tool")
        state = part.get("state") if isinstance(part.get("state"), dict) else {}
        st_str = str(state.get("status") or ev.get("status") or "active").lower()
        done = st_str in ("completed", "done", "success", "error", "failed")
        ev_state = "error" if st_str in ("error", "failed") else ("done" if done else "active")
        detail = _clip(state.get("title") or state.get("input") or part.get("input") or "", 160)
        out.append(make_event("tool", f"{'完成' if done else '调用'} {tname}", detail, ev_state))
    elif etype in ("step_finish", "finish", "result"):
        tokens = part.get("tokens") if isinstance(part.get("tokens"), dict) else (ev.get("usage") if isinstance(ev.get("usage"), dict) else {})
        if tokens:
            cache = tokens.get("cache") if isinstance(tokens.get("cache"), dict) else {}
            info["usage"] = {
                "input_tokens": int(tokens.get("input") or tokens.get("input_tokens") or 0),
                "cached_tokens": int(cache.get("read") or tokens.get("cached_tokens") or 0),
                "output_tokens": int(tokens.get("output") or tokens.get("output_tokens") or 0),
            }
    elif etype == "error" or ev.get("error"):
        err = ev.get("error")
        msg = str(err.get("message") if isinstance(err, dict) else (err or ev.get("message") or ""))
        if msg:
            info["error"] = msg
            out.append(make_event("error", "报错", _clip(msg, 240), "error"))
    return out, info


def truncate_log_file(path: Path, max_kb: int = 1500) -> int:
    if not path.is_file():
        return 0
    max_bytes = max(256, int(max_kb)) * 1024
    size = path.stat().st_size
    if size <= max_bytes:
        return 0
    head_bytes = 64 * 1024
    tail_bytes = max(64 * 1024, max_bytes - head_bytes - 256)
    with path.open("rb") as f:
        head = f.read(head_bytes)
        f.seek(max(0, size - tail_bytes))
        tail = f.read(tail_bytes)
    dropped = size - len(head) - len(tail)
    marker = f"\n\n... [日志已自动截断，省略中间 {dropped // 1024} KB] ...\n\n".encode("utf-8")
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(head + marker + tail)
    os.replace(str(tmp), str(path))
    return max(0, size - path.stat().st_size)


def get_log_stats(log_dir: Path) -> dict[str, Any]:
    if not log_dir.exists():
        return {"file_count": 0, "event_file_count": 0, "total_bytes": 0, "total_mb": 0.0}
    raw_files = [p for p in log_dir.glob("*.log") if p.is_file()]
    ev_files = [p for p in log_dir.glob("*.events.jsonl") if p.is_file()]
    total_bytes = sum(p.stat().st_size for p in raw_files) + sum(p.stat().st_size for p in ev_files)
    return {
        "file_count": len(raw_files),
        "event_file_count": len(ev_files),
        "total_bytes": total_bytes,
        "total_mb": round(total_bytes / (1024 * 1024), 2),
    }


def cleanup_logs(
    log_dir: Path,
    max_files: int = 30,
    max_total_mb: float = 20.0,
    max_single_kb: int = 1500,
    keep_prefixes: set[str] | None = None,
) -> dict[str, Any]:
    if not log_dir.exists():
        return {"removed_files": 0, "truncated_files": 0, "freed_mb": 0.0, "after": get_log_stats(log_dir)}
    keep_prefixes = keep_prefixes or set()
    before_bytes = get_log_stats(log_dir)["total_bytes"]
    truncated = 0
    removed = 0
    raw_files = sorted(
        (p for p in log_dir.glob("*.log") if p.is_file()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for p in list(raw_files):
        if p.name.startswith("ping_"):
            try:
                p.unlink()
                raw_files.remove(p)
                removed += 1
            except OSError:
                pass
    for p in raw_files:
        if truncate_log_file(p, max_single_kb) > 0:
            truncated += 1

    def _prot(path: Path) -> bool:
        return any(path.name.startswith(pref) for pref in keep_prefixes)

    while len(raw_files) > max(1, int(max_files)):
        victim = raw_files.pop()
        if _prot(victim):
            continue
        try:
            victim.unlink()
            removed += 1
            evp = victim.with_suffix(".events.jsonl")
            if evp.exists():
                evp.unlink()
        except OSError:
            pass
    max_bytes = max(1.0, float(max_total_mb)) * 1024 * 1024
    while raw_files and get_log_stats(log_dir)["total_bytes"] > max_bytes:
        victim = raw_files[-1]
        if _prot(victim):
            break
        raw_files.pop()
        try:
            victim.unlink()
            removed += 1
            evp = victim.with_suffix(".events.jsonl")
            if evp.exists():
                evp.unlink()
        except OSError:
            pass
    after = get_log_stats(log_dir)
    return {
        "removed_files": removed,
        "truncated_files": truncated,
        "freed_mb": round(max(0, before_bytes - after["total_bytes"]) / (1024 * 1024), 2),
        "after": after,
    }
