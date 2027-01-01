#!/usr/bin/env python3
"""
steward.py — Embedded AI Steward ("Kairoden Steward") for Kairoden Lab (v0.8.1.0).

Design principles:
- Strictly decoupled from research/review Agent CLI queues and sessions.
- Dual-mode LLM execution: prioritizes direct OpenAI-compatible HTTP API (e.g. DeepSeek),
  seamlessly falling back to local DeepSeek Harness (`dsh`, headless read-only sandbox)
  when no API key is configured or the direct endpoint is unreachable.
- Platform-owned, model-agnostic 3-tier memory stored in SQLite (`kairoden.db` / legacy `starheaven.db`):
    Tier 1: Uncompacted working conversation turns (`steward_messages`)
    Tier 2: Rolling compressed summaries (`steward_compactions`)
    Tier 3: Curated long-term memory (`steward_memories`)
  Switching between Direct API, DSH, or different models NEVER resets or corrupts memory.
- Graded approval safety: read-only analysis & auditing run freely; every mutation or
  member reminder is emitted as a structured Proposal Card with authentic before -> after
  previews and executed ONLY upon explicit PI approval.
- Never prints, logs, or returns API keys in plaintext.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

import core
import local_engines as local
import stream_parser as sp

NO_WINDOW_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

SECRET_FILE_NAME = "steward_secret.json"
SANDBOX_DIR_NAME = "steward_sandbox"

ALLOWED_ACTION_TYPES = {
    "playbook_approve",
    "playbook_archive",
    "playbook_merge",
    "playbook_update",
    "mission_update",
    "task_update",
    "review_sync_anchor",
    "lock_release",
    "member_remind",
    "chat_draft",
    "steward_memory_save",
}

# Optional test hook for deterministic unit/E2E testing without external network calls
_TEST_LLM_FN: Callable[[list[dict[str, str]], dict[str, Any]], tuple[str, str]] | None = None
_SECRET_LOCK = threading.Lock()


# ---------------------------------------------------------------------------
# Secret-Safe API Key Storage (NEVER exposed to frontend or logs)
# ---------------------------------------------------------------------------

def _secret_path() -> Path:
    return core.DATA_DIR / SECRET_FILE_NAME


def _read_stored_secret() -> str:
    p = _secret_path()
    if not p.is_file():
        return ""
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return str(data.get("api_key") or "").strip()
    except Exception:
        return ""


def _resolve_api_key() -> tuple[str, str]:
    """Return (secret_key, source) where source is 'file' | 'env' | 'none'. Never log secret_key."""
    stored = _read_stored_secret()
    if stored:
        return stored, "file"
    for env_name in ("STEWARD_API_KEY", "DEEPSEEK_API_KEY"):
        val = (os.getenv(env_name) or "").strip()
        if val:
            return val, f"env:{env_name}"
    return "", "none"


def _mask_secret(key: str) -> str:
    k = (key or "").strip()
    if not k:
        return ""
    if len(k) <= 8:
        return "•" * len(k)
    return f"{k[:4]}••••{k[-4:]}"


def save_api_key(api_key: str | None) -> dict[str, Any]:
    """Save or clear API key in data/steward_secret.json without touching platform_config."""
    with _SECRET_LOCK:
        p = _secret_path()
        val = (api_key or "").strip()
        if not val:
            try:
                if p.exists():
                    p.unlink()
            except OSError:
                pass
        else:
            core.DATA_DIR.mkdir(parents=True, exist_ok=True)
            core.atomic_write_text(p, json.dumps({"api_key": val, "updated_at": core.now_iso()}, ensure_ascii=False))
    return get_steward_config_public()


def _pick_default_dsh_model(dsh_cat: dict[str, Any], preferred: str = "") -> str:
    models = dsh_cat.get("models") or []
    ids = [m["id"] for m in models if m.get("id")]
    if preferred and preferred in ids:
        return preferred
    # Always honor the user's verified DSH desktop default first (guaranteed active provider & creds)
    default_m = str(dsh_cat.get("default_model") or "")
    if default_m and (not ids or default_m in ids):
        return default_m
    for cand in (
        "opencode-go/deepseek-v4.1-flash",
        "deepseek/deepseek-flash",
        "openrou/deepseek-v4.1-flash-1017",
        "deepseek/deepseek-chat",
    ):
        if cand in ids:
            return cand
    for mid in ids:
        if "deepseek" in mid.lower() and "flash" in mid.lower():
            return mid
    return ids[0] if ids else ""


def get_steward_config_public() -> dict[str, Any]:
    """Return Steward configuration & runtime engine readiness with API key strictly redacted."""
    cfg = core.get_platform_config()
    key, key_src = _resolve_api_key()
    dsh_p = local.dsh_probe()
    dsh_cat = local.catalog("dsh") if dsh_p.get("available") else {"models": [], "warning": dsh_p.get("reason", "")}
    dsh_ready = bool(dsh_p.get("available") and dsh_cat.get("models") and not dsh_cat.get("warning"))
    dsh_pref = str(cfg.get("steward_dsh_model") or "").strip()
    eff_dsh_model = _pick_default_dsh_model(dsh_cat, dsh_pref) if dsh_ready else dsh_pref
    mode = str(cfg.get("steward_mode") or "auto").strip().lower()
    if mode not in ("auto", "api", "dsh"):
        mode = "auto"

    api_model = str(cfg.get("steward_api_model") or "deepseek-chat").strip() or "deepseek-chat"
    api_base = str(cfg.get("steward_api_base") or "https://api.deepseek.com/v1").strip() or "https://api.deepseek.com/v1"
    enabled = bool(cfg.get("steward_enabled", True))

    active_route = "disabled"
    active_label = "已关闭"
    if enabled:
        if mode == "api":
            if key:
                active_route = "api"
                active_label = f"直连 API · {api_model}"
            else:
                active_route = "unavailable"
                active_label = "直连 API（未配置 Key）"
        elif mode == "dsh":
            if dsh_ready:
                active_route = "dsh"
                active_label = f"本机 DSH · {eff_dsh_model.split('/')[-1]}"
            else:
                active_route = "unavailable"
                active_label = "本机 DSH 不可用"
        else:
            if key:
                active_route = "api"
                active_label = f"直连 API · {api_model}"
            elif dsh_ready:
                active_route = "dsh"
                active_label = f"本机 DSH · {eff_dsh_model.split('/')[-1]}"
            else:
                active_route = "unavailable"
                active_label = "未配置 Key 且本机 DSH 不可用"

    return {
        "enabled": enabled,
        "mode": mode,
        "api_base": api_base,
        "api_model": api_model,
        "has_api_key": bool(key),
        "api_key_source": key_src,
        "api_key_masked": _mask_secret(key),
        "dsh_available": dsh_ready,
        "dsh_warning": str(dsh_cat.get("warning") or ""),
        "dsh_model": dsh_pref,
        "effective_dsh_model": eff_dsh_model,
        "dsh_models": [{"id": m["id"], "name": m.get("name") or m["id"]} for m in (dsh_cat.get("models") or [])],
        "compact_threshold": max(6, int(cfg.get("steward_compact_threshold") or 14)),
        "keep_recent": max(3, int(cfg.get("steward_keep_recent") or 6)),
        "quiet_audit": bool(cfg.get("steward_quiet_audit", True)),
        "active_route": active_route,
        "active_label": active_label,
    }


def update_steward_config(payload: dict[str, Any]) -> dict[str, Any]:
    updates: dict[str, Any] = {}
    if "enabled" in payload:
        updates["steward_enabled"] = bool(payload["enabled"])
    if "mode" in payload:
        m = str(payload["mode"] or "auto").strip().lower()
        if m not in ("auto", "api", "dsh"):
            raise ValueError("模式仅支持 auto / api / dsh")
        updates["steward_mode"] = m
    if "api_base" in payload:
        base = str(payload["api_base"] or "").strip()
        if base and not re.match(r"^https?://", base, re.I):
            raise ValueError("API 地址必须以 http:// 或 https:// 开头")
        updates["steward_api_base"] = base or "https://api.deepseek.com/v1"
    if "api_model" in payload:
        updates["steward_api_model"] = str(payload["api_model"] or "").strip()[:100] or "deepseek-chat"
    if "dsh_model" in payload:
        updates["steward_dsh_model"] = str(payload["dsh_model"] or "").strip()[:120]
    if "compact_threshold" in payload:
        updates["steward_compact_threshold"] = max(6, min(40, int(payload["compact_threshold"] or 14)))
    if "keep_recent" in payload:
        updates["steward_keep_recent"] = max(3, min(16, int(payload["keep_recent"] or 6)))
    if "quiet_audit" in payload:
        updates["steward_quiet_audit"] = bool(payload["quiet_audit"])
    if updates:
        core.set_platform_config(updates)
    if payload.get("clear_api_key"):
        save_api_key("")
    elif "api_key" in payload and str(payload.get("api_key") or "").strip():
        save_api_key(str(payload["api_key"]).strip())
    return get_steward_config_public()


# ---------------------------------------------------------------------------
# Dual-Mode LLM Engine (Direct OpenAI-Compatible API + Local DSH Fallback)
# ---------------------------------------------------------------------------

def _call_openai_compat(
    messages: list[dict[str, str]],
    api_base: str,
    api_key: str,
    model: str,
    max_tokens: int = 1800,
    timeout_sec: int = 70,
) -> str:
    base = (api_base or "https://api.deepseek.com/v1").strip().rstrip("/")
    url = base if base.endswith("/chat/completions") else f"{base}/chat/completions"
    body = {
        "model": model,
        "messages": messages,
        "temperature": 0.35,
        "max_tokens": max_tokens,
        "stream": False,
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "Kairoden-Steward/0.8.1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        code = exc.code
        detail = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")[:260]
            j = json.loads(err_body)
            detail = str((j.get("error") or {}).get("message") or j.get("message") or "")[:180]
        except Exception:
            pass
        if code in (401, 403):
            raise RuntimeError(f"直连 API 鉴权失败 (HTTP {code})，请检查 API Key 是否有效" + (f"：{detail}" if detail else "")) from None
        if code == 429:
            raise RuntimeError(f"直连 API 触发限流或余额不足 (HTTP 429)" + (f"：{detail}" if detail else "")) from None
        raise RuntimeError(f"直连 API 返回 HTTP {code}" + (f"：{detail}" if detail else "")) from None
    except urllib.error.URLError as exc:
        raise RuntimeError(f"无法连接直连 API（{getattr(exc, 'reason', exc)}）") from None
    except TimeoutError:
        raise RuntimeError(f"直连 API 响应超时（>{timeout_sec}s）") from None

    try:
        data = json.loads(raw)
        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError("直连 API 未返回有效回复内容")
        msg = choices[0].get("message") or {}
        content = str(msg.get("content") or "").strip()
        if not content and msg.get("reasoning_content"):
            content = str(msg["reasoning_content"]).strip()
        if not content:
            raise RuntimeError("直连 API 返回了空白内容")
        return content
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(f"解析直连 API 返回结果失败：{exc}") from None


def _call_dsh_readonly(
    messages: list[dict[str, str]],
    dsh_model: str = "",
    timeout_sec: int = 90,
) -> tuple[str, str]:
    """Run local DeepSeek Harness in an isolated empty read-only sandbox with NO tool calls."""
    probe = local.dsh_probe()
    if not probe.get("available"):
        raise RuntimeError(probe.get("reason") or "未找到本机 DeepSeek Harness (dsh)")
    dsh_cat = local.catalog("dsh")
    if dsh_cat.get("warning"):
        raise RuntimeError(str(dsh_cat["warning"]))
    model = _pick_default_dsh_model(dsh_cat, dsh_model)
    if not model:
        raise RuntimeError("本机 DeepSeek Harness 未配置可用模型")
    # Resolve overlay without reasoningEffort bloat for fast steward replies
    selected, _, overlay = local.resolve({"engine": "dsh", "model": model, "effort": ""})

    # Flatten chat messages into a single clean headless prompt
    prompt_parts = [
        "【运行约束】你是 Kairoden Lab 内置「软件管家」，本次仅做纯文本分析与提案，严禁调用任何文件/终端/MCP/网页工具，直接输出最终回复。"
    ]
    for m in messages:
        role = m.get("role", "user")
        tag = {"system": "【系统设定与记忆】", "user": "【PI 提问/上下文】", "assistant": "【管家此前回复】"}.get(role, f"【{role}】")
        prompt_parts.append(f"{tag}\n{m.get('content', '')}")
    prompt_text = "\n\n".join(prompt_parts)

    sandbox_dir = core.DATA_DIR / SANDBOX_DIR_NAME
    sandbox_dir.mkdir(parents=True, exist_ok=True)
    tmp_overlay = ""
    try:
        with tempfile.NamedTemporaryFile("w", suffix=".yml", encoding="utf-8", delete=False) as tf:
            tmp_overlay = tf.name
            tf.write(overlay)
        cmd = [
            probe["path"],
            "--profile", "headless",
            "--patch", tmp_overlay,
            "--permission-mode", "read-only",
            "--approval-policy", "never",
            "--json", "-",
        ]
        env = os.environ.copy()
        env["PYTHONUTF8"] = "1"
        proc = subprocess.run(
            cmd,
            cwd=str(sandbox_dir),
            env=env,
            input=prompt_text,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            creationflags=NO_WINDOW_FLAGS,
        )
        texts: list[str] = []
        final_txt = ""
        err_msgs: list[str] = []
        parsed_any = False
        for ln in (proc.stdout or "").splitlines():
            evs, dinfo = sp.parse_dsh_line(ln, str(sandbox_dir))
            if evs or dinfo:
                parsed_any = True
            if dinfo.get("text"):
                texts.append(str(dinfo["text"]))
            if dinfo.get("final_text"):
                final_txt = str(dinfo["final_text"])
            if dinfo.get("error"):
                err_msgs.append(str(dinfo["error"]))
        resp = (final_txt or ("\n\n".join(texts) if texts else ("" if parsed_any else (proc.stdout or "")))).strip()
        if proc.returncode != 0 and not resp:
            err_detail = sp.filter_meaningful_error("\n".join(err_msgs) + "\n" + (proc.stderr or ""), 280)
            raise RuntimeError(f"本机 DSH 执行失败 (rc={proc.returncode})：{err_detail or '未知错误'}")
        if not resp:
            raise RuntimeError("本机 DSH 未返回有效回复")
        return resp, f"dsh:{selected}"
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"本机 DSH 响应超时（>{timeout_sec}s）") from None
    finally:
        if tmp_overlay and os.path.exists(tmp_overlay):
            try:
                os.remove(tmp_overlay)
            except OSError:
                pass


def call_steward_llm(
    messages: list[dict[str, str]],
    max_tokens: int = 1800,
) -> tuple[str, str, str]:
    """Call active Steward LLM according to dual-mode policy.
    Returns (reply_text, engine_used, fallback_note)."""
    pub = get_steward_config_public()
    if not pub["enabled"]:
        raise RuntimeError("Kairoden 管家当前已关闭，可在「管家设置」中随时开启。")

    if _TEST_LLM_FN is not None:
        text, eng = _TEST_LLM_FN(messages, pub)
        return text, eng, ""

    mode = pub["mode"]
    api_key, _ = _resolve_api_key()
    api_err = ""

    if mode in ("auto", "api"):
        if api_key:
            try:
                txt = _call_openai_compat(
                    messages,
                    api_base=pub["api_base"],
                    api_key=api_key,
                    model=pub["api_model"],
                    max_tokens=max_tokens,
                )
                return txt, f"api:{pub['api_model']}", ""
            except Exception as exc:
                api_err = str(exc)
                if mode == "api":
                    raise RuntimeError(api_err) from None
        elif mode == "api":
            raise RuntimeError("当前设为「仅直连 API」，请先在管家设置中填入 DeepSeek/OpenAI 兼容 API Key，或切回「双模式自动」。")

    # Local DSH mode or automatic fallback from API
    if pub["dsh_available"]:
        txt, eng = _call_dsh_readonly(messages, dsh_model=pub["effective_dsh_model"])
        fb = f"直连 API 暂不可用（{api_err}），已无缝切至本机 DSH，记忆保持连续。" if api_err else ""
        return txt, eng, fb

    if api_err:
        raise RuntimeError(f"{api_err}；且本机 DSH 不可用（{pub['dsh_warning'] or '未检测到'}）。")
    raise RuntimeError("尚未配置直连 API Key，且本机 DeepSeek Harness 当前不可用。请在「管家设置」中填写 API Key 或检查本机 DSH 配置。")


# ---------------------------------------------------------------------------
# Model-Agnostic 3-Tier Memory Retrieval & Rolling Compaction
# ---------------------------------------------------------------------------

def _extract_keywords(text: str) -> set[str]:
    return set(re.findall(r"[\u4e00-\u9fff]{2,6}|[A-Za-z0-9_-]{3,}", (text or "").lower()))


def select_relevant_memories(project_id: str, query_text: str, char_budget: int = 1400) -> list[dict[str, Any]]:
    """Retrieve highest-relevance Tier-3 long-term Steward memories within strict budget."""
    r_pid = core.root_project_id_for(project_id)
    all_mems = core.list_steward_memories(r_pid, include_archived=False)
    if not all_mems:
        return []
    q_words = _extract_keywords(query_text)
    scored: list[tuple[float, dict[str, Any]]] = []
    for idx, m in enumerate(all_mems):
        m_words = _extract_keywords(f"{m['title']} {m['content']} {m['boundary']} {m['category']}")
        overlap = len(q_words & m_words) if q_words else 0
        score = overlap * 3.0
        if m["scope"] == "project" and m["project_id"] == r_pid:
            score += 2.2
        if m["category"] in ("pi_pref", "curation"):
            score += 1.4
        score += min(1.5, float(m.get("use_count") or 0) * 0.15)
        score += max(0.0, 1.0 - idx * 0.05)
        scored.append((score, m))
    scored.sort(key=lambda x: x[0], reverse=True)
    picked: list[dict[str, Any]] = []
    used = 0
    for _, m in scored[:10]:
        line_len = len(m["title"]) + len(m["content"]) + len(m.get("boundary") or "") + 32
        if picked and used + line_len > char_budget:
            break
        picked.append(m)
        used += line_len
    if picked:
        core.touch_steward_memories([int(m["id"]) for m in picked])
    return picked


def _build_memory_block(project_id: str, query_text: str) -> tuple[str, list[dict[str, str]]]:
    """Assemble Tier-3 long-term memories + Tier-2 rolling compactions + Tier-1 working turns."""
    r_pid = core.root_project_id_for(project_id)
    sections: list[str] = []

    # Tier 3: Long-term curated memories
    lt_mems = select_relevant_memories(r_pid, query_text, char_budget=1400)
    if lt_mems:
        cat_lbl = {"pi_pref": "PI偏好", "curation": "记忆治理", "project_fact": "课题脉络", "ops_rule": "运维规则"}
        lines = ["【管家长期记忆（跨引擎持久化·非教条）】"]
        for m in lt_mems:
            sc = "通用" if m["scope"] == "global" else "本课题"
            bd = f"（边界：{m['boundary']}）" if m.get("boundary") else ""
            lines.append(f"- [#{m['id']} {sc}/{cat_lbl.get(m['category'], m['category'])}] **{m['title']}**：{m['content']}{bd}")
        sections.append("\n".join(lines))

    # Tier 2: Rolling compactions (latest 2 summaries)
    comps = core.list_steward_compactions(r_pid, limit=2)
    if comps:
        lines = ["【早期对话滚动压缩摘要（切换模型不失忆）】"]
        used = 0
        for c in comps:
            facts = "；".join((c.get("key_facts") or [])[:4])
            chunk = f"- [{c['created_at'][:16]} · 压缩 {c['msg_count']} 条] {c['summary']}" + (f" ｜ 关键事实：{facts}" if facts else "")
            if used + len(chunk) > 1200:
                chunk = chunk[: max(120, 1200 - used)]
            lines.append(chunk)
            used += len(chunk)
        sections.append("\n".join(lines))

    # Tier 1: Uncompacted recent working turns (model-agnostic OpenAI chat format)
    recent_rows = core.list_steward_messages(r_pid, limit=12, only_uncompacted=True)
    history_msgs: list[dict[str, str]] = []
    hist_chars = 0
    for r in reversed(recent_rows):
        role = r["role"] if r["role"] in ("user", "assistant") else "user"
        txt = (r["content"] or "").strip()
        if not txt:
            continue
        if len(txt) > 700:
            txt = txt[:680] + "…(已截断)"
        if history_msgs and hist_chars + len(txt) > 3200:
            break
        history_msgs.append({"role": role, "content": txt})
        hist_chars += len(txt)
    history_msgs.reverse()

    return "\n\n".join(sections), history_msgs


def _deterministic_compact_fallback(rows: list[dict[str, Any]]) -> tuple[str, list[str]]:
    """Zero-LLM deterministic summary fallback so memory compaction never fails."""
    topics: list[str] = []
    facts: list[str] = []
    for r in rows:
        txt = re.sub(r"\s+", " ", (r.get("content") or "").strip())
        if not txt:
            continue
        if r.get("role") == "user":
            ref = f"[{r['context_kind']}:{r['context_ref']}] " if r.get("context_ref") else ""
            topics.append(f"{ref}{txt[:60]}")
        elif r.get("role") == "assistant":
            first_line = txt.split("。")[0][:90]
            if first_line and first_line not in facts:
                facts.append(first_line)
    summary = f"围绕 {len(rows)} 条历史对话展开，涉及：" + "；".join(topics[:5])
    return summary[:420], facts[:5]


def compact_memory_now(project_id: str, force: bool = False) -> dict[str, Any]:
    """Compress older uncompacted Tier-1 turns into a Tier-2 compaction summary and extract Tier-3 memories."""
    r_pid = core.root_project_id_for(project_id)
    cfg = core.get_platform_config()
    threshold = max(6, int(cfg.get("steward_compact_threshold") or 14))
    keep_recent = max(3, int(cfg.get("steward_keep_recent") or 6))
    uncompacted = core.list_steward_messages(r_pid, limit=120, only_uncompacted=True)
    if not force and len(uncompacted) < threshold:
        return {"ok": True, "compacted": False, "reason": "未达到压缩阈值", "stats": core.steward_memory_stats(r_pid)}
    if len(uncompacted) <= keep_recent:
        return {"ok": True, "compacted": False, "reason": f"当前未压缩对话仅 {len(uncompacted)} 条（保留最近 {keep_recent} 条），无需压缩", "stats": core.steward_memory_stats(r_pid)}

    to_fold = uncompacted[:-keep_recent]
    transcript_lines = []
    for r in to_fold:
        who = "PI" if r["role"] == "user" else "管家"
        ref = f" ({r['context_kind']} {r['context_ref']})" if r.get("context_ref") else ""
        transcript_lines.append(f"[{r['created_at'][5:16]}] {who}{ref}: {(r['content'] or '').strip()[:360]}")
    transcript = "\n".join(transcript_lines)[:5000]

    sys_prompt = (
        "你是 Kairoden Lab「软件管家」的记忆压缩器。请把下面一段早期私密对话压缩成高密度 JSON，严格输出纯 JSON 对象：\n"
        '{"summary": "不超过280字的中文连贯摘要，保留关键决定、未解问题与上下文脉络", '
        '"key_facts": ["最多5条精炼事实/结论"], '
        '"durable_memories": [{"scope": "global|project", "category": "pi_pref|curation|project_fact|ops_rule", '
        '"title": "短标题<=24字", "content": "跨会话仍有价值的偏好或结论<=120字", "boundary": "适用边界<=80字"}]}\n'
        "若没有值得沉淀为长期记忆的新偏好/规律，durable_memories 输出空数组 []。严禁捏造未出现过的事实。"
    )
    summary = ""
    key_facts: list[str] = []
    durable_saved: list[dict[str, Any]] = []
    engine_used = "local_fallback"
    try:
        raw, eng, _ = call_steward_llm(
            [{"role": "system", "content": sys_prompt}, {"role": "user", "content": transcript}],
            max_tokens=900,
        )
        engine_used = eng
        m = re.search(r"\{[\s\S]*\}", raw)
        if m:
            obj = json.loads(m.group(0))
            summary = str(obj.get("summary") or "").strip()
            if isinstance(obj.get("key_facts"), list):
                key_facts = [str(x).strip() for x in obj["key_facts"] if str(x).strip()][:5]
            if isinstance(obj.get("durable_memories"), list):
                for dm in obj["durable_memories"][:2]:
                    if isinstance(dm, dict) and dm.get("title") and dm.get("content"):
                        saved = core.upsert_steward_memory({
                            "scope": dm.get("scope") or "project",
                            "project_id": r_pid,
                            "category": dm.get("category") or "project_fact",
                            "title": dm["title"],
                            "content": dm["content"],
                            "boundary": dm.get("boundary") or "",
                            "source_ref": f"压缩提炼({to_fold[0]['id']}-{to_fold[-1]['id']})",
                        })
                        durable_saved.append(saved)
    except Exception:
        pass

    if not summary:
        summary, key_facts = _deterministic_compact_fallback(to_fold)
        engine_used = "local_fallback"

    comp = core.record_steward_compaction(
        project_id=r_pid,
        msg_ids=[int(r["id"]) for r in to_fold],
        summary=summary,
        key_facts=key_facts,
        engine_used=engine_used,
    )
    return {
        "ok": True,
        "compacted": True,
        "compaction": comp,
        "promoted_memories": durable_saved,
        "stats": core.steward_memory_stats(r_pid),
    }


def maybe_compact_memory(project_id: str) -> dict[str, Any] | None:
    stats = core.steward_memory_stats(project_id)
    if stats["uncompacted_turns"] >= stats["compact_threshold"]:
        return compact_memory_now(project_id, force=False)
    return None


# ---------------------------------------------------------------------------
# Deterministic Zero-Cost Health & Consistency Auditor (<30ms, 0 tokens!)
# ---------------------------------------------------------------------------

def run_project_audit(
    project_id: str,
    deliverables: dict[str, Any] | None = None,
    dispatch_snapshot: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Scan current project & linked review rooms deterministically with zero LLM cost."""
    proj = core.get_project(project_id)
    r_pid = core.root_project_id_for(proj["id"])
    root_proj = core.get_project(r_pid) if r_pid != proj["id"] else proj
    items: list[dict[str, Any]] = []

    # 1. Pending playbook items & overlaps (QA-15 & memory curation)
    pb = core.list_playbook(include_archive=False, limit=120)
    pending_pb = [x for x in pb["items"] if x["status"] == "pending"]
    if pending_pb:
        overlap_notes = []
        for it in pending_pb[:4]:
            rels = it.get("related_active") or []
            if rels:
                overlap_notes.append(f"#{it['id']}「{it['title']}」与现行 #{rels[0]['id']} 重词")
            else:
                overlap_notes.append(f"#{it['id']}「{it['title']}」")
        items.append({
            "id": "audit-pb-pending",
            "severity": "medium",
            "category": "记忆审批",
            "title": f"{len(pending_pb)} 条待审方法论待拍板",
            "detail": "；".join(overlap_notes),
            "ask_kind": "playbook_consolidate" if len(pending_pb) > 1 else "playbook",
            "ask_ref": str(pending_pb[0]["id"]) if len(pending_pb) == 1 else "all",
            "ask_prompt": "请用人话帮我对比当前全部待审方法论与现行规则的区别，告诉我分别该直接通过、合并进哪条旧规则，还是归档，并给出可直接批准的提案卡。",
        })

    # 2. Active playbook budget pressure
    by_track = (pb.get("stats") or {}).get("active_by_track") or {}
    max_t = int((pb.get("stats") or {}).get("max_per_track") or 15)
    tight = [f"{k}({v}/{max_t})" for k, v in by_track.items() if v >= max(10, max_t - 3)]
    if tight:
        items.append({
            "id": "audit-pb-budget",
            "severity": "info",
            "category": "记忆瘦身",
            "title": f"方法论容量接近上限：{'、'.join(tight)}",
            "detail": "建议合并相近规则，保持日常注入精炼高价值。",
            "ask_kind": "playbook_consolidate",
            "ask_ref": "all",
            "ask_prompt": "帮我体检全部活跃方法论，找出可以二合一精炼或归档的冗余条目，出合并提案卡。",
        })

    # 3. Mission / version label stale vs latest manuscript deliverable
    latest = (deliverables or {}).get("latest") if isinstance(deliverables, dict) else None
    if latest and latest.get("version"):
        ver = str(latest["version"])
        ver_tag = str(root_proj.get("version_label") or "")
        mission = str(root_proj.get("current_mission") or "")
        if ver.lower() not in f"{ver_tag} {mission}".lower():
            items.append({
                "id": "audit-mission-ver",
                "severity": "medium",
                "category": "阶段对齐",
                "title": f"目录已出现 {ver} 交付稿，但课题版本/阶段描述未同步",
                "detail": f"当前版本标签「{ver_tag or '未填'}」，阶段摘要尚未提及 {ver}。",
                "ask_kind": "inspect",
                "ask_ref": ver,
                "ask_prompt": f"检测到项目目录已有 {ver} 最新交付稿（{latest.get('dir', '')}），但课题阶段/版本标签还没更新。请帮我拟定一个准确的阶段描述与版本标签更新提案卡。",
            })

    # 4. Linked review rooms anchor drift
    all_projs = core.list_projects()
    child_reviews = [p for p in all_projs if p.get("parent_id") == r_pid]
    for rev in child_reviews:
        snap = (rev.get("parent_anchor_snapshot") or "").strip()
        p_anc = (root_proj.get("anchor_goal") or "").strip()
        if snap and p_anc and snap != p_anc and not (rev.get("verdict") or "").strip():
            items.append({
                "id": f"audit-anchor-{rev['id']}",
                "severity": "medium",
                "category": "审核对齐",
                "title": f"审核群「{rev['name']}」的长期目标快照已落后",
                "detail": "母项目长期目标已更新，可一键同步给该审核群。",
                "ask_kind": "review",
                "ask_ref": rev["id"],
                "ask_prompt": f"审核群「{rev['name']}」的目标快照已落后于母项目，请帮我确认差异并给出同步提案卡。",
            })

    # 5. Tasks: drifted artifacts, blocked tasks, or vague titles
    tasks = core.list_tasks(root_proj["id"])
    active_tasks = [t for t in tasks if not t.get("archived")]
    drifted = [t for t in active_tasks if t.get("artifact_drifted")]
    if drifted:
        names = "、".join(f"{t['id']}({t['title'][:18]})" for t in drifted[:4])
        items.append({
            "id": "audit-task-drift",
            "severity": "high",
            "category": "产物漂移",
            "title": f"{len(drifted)} 个任务交付后磁盘文件已变动",
            "detail": f"涉及：{names}，建议复核一致性或重开验收。",
            "ask_kind": "task",
            "ask_ref": drifted[0]["id"],
            "ask_prompt": f"以下任务交付后磁盘文件发生了变化：{names}。请帮我分析需要如何复核处理，并给出任务调整或提醒提案。",
        })
    blocked = [t for t in active_tasks if t["status"] == "blocked"]
    if blocked:
        names = "、".join(f"{t['id']}({t['title'][:18]})" for t in blocked[:4])
        items.append({
            "id": "audit-task-blocked",
            "severity": "medium",
            "category": "任务阻塞",
            "title": f"{len(blocked)} 个任务处于阻塞状态",
            "detail": f"阻塞项：{names}",
            "ask_kind": "task",
            "ask_ref": blocked[0]["id"],
            "ask_prompt": f"帮我看一下阻塞任务 {blocked[0]['id']} 到底卡在什么地方，我作为 PI 需要做什么？",
        })

    # 6. Stale file locks (holder not actively running)
    locks = core.list_locks(proj["id"]) or []
    running_ids = set()
    if isinstance(dispatch_snapshot, dict):
        for mid, info in (dispatch_snapshot.get("member_states") or {}).items():
            if info.get("state") in ("running", "stalled"):
                running_ids.add(mid)
    stale_locks = [lk for lk in locks if lk["member_id"] != "user" and lk["member_id"] not in running_ids]
    if stale_locks:
        lk0 = stale_locks[0]
        items.append({
            "id": f"audit-lock-{lk0['lock_key']}",
            "severity": "medium",
            "category": "文件锁",
            "title": f"{len(stale_locks)} 个文件锁持有者已空闲（疑僵尸锁）",
            "detail": f"例如 `{lk0['rel_path']}` 由 {lk0['member_id']} 持有至 {lk0['expires_at'][11:16]}。",
            "ask_kind": "inspect",
            "ask_ref": lk0["rel_path"],
            "ask_prompt": f"发现疑似僵尸文件锁 `{lk0['rel_path']}`（持有者 {lk0['member_id']} 当前已空闲），请确认是否需要释放并给出解锁提案卡。",
        })

    # 7. Restart recovery items & member stalled / auth_error
    recovs = core.list_recovery_items(proj["id"], status="pending")
    if recovs:
        items.append({
            "id": "audit-recovery",
            "severity": "medium",
            "category": "中断恢复",
            "title": f"{len(recovs)} 项重启中断任务待确认续跑或忽略",
            "detail": "可在群聊顶部恢复横幅一键处理。",
            "ask_kind": "inspect",
            "ask_ref": "recovery",
            "ask_prompt": "请帮我看一下当前重启中断的恢复清单，哪些已经实际交稿可以忽略，哪些值得恢复续跑？",
        })

    if isinstance(dispatch_snapshot, dict):
        for mid, info in (dispatch_snapshot.get("member_states") or {}).items():
            st = info.get("state")
            if st == "stalled":
                items.append({
                    "id": f"audit-stalled-{mid}",
                    "severity": "high",
                    "category": "运行异常",
                    "title": f"成员 {mid} 疑似卡住（静默 {int(info.get('silent_sec') or 0)} 秒）",
                    "detail": str(info.get("current_activity") or "长时间无新输出"),
                    "ask_kind": "job",
                    "ask_ref": str(info.get("active_job_id") or mid),
                    "ask_prompt": f"成员 {mid} 疑似卡住了，请帮我分析最近运行日志卡在哪一步，并告诉我该插话、重跑还是换模型。",
                })
            elif st == "auth_error":
                items.append({
                    "id": f"audit-auth-{mid}",
                    "severity": "high",
                    "category": "订阅异常",
                    "title": f"成员 {mid} 鉴权/额度异常",
                    "detail": str(info.get("health_note") or "请检查成员设置中的登录态或模型配置"),
                    "ask_kind": "job",
                    "ask_ref": mid,
                    "ask_prompt": f"成员 {mid} 报鉴权/订阅异常，请用人话解释原因和排查步骤。",
                })

    # 8. Review room: reviewer posted long text without submit_review_report
    if proj.get("parent_id") and not (proj.get("verdict") or "").strip():
        rsum = core.list_review_submissions(proj["id"], viewer_id="user")
        sub_revs = set(rsum.get("submitted_reviewers") or [])
        msgs = core.read_group_chat(proj["id"], limit=30, viewer_id="user").get("messages") or []
        for rid in (rsum.get("assigned_reviewers") or []):
            if rid in sub_revs:
                continue
            posted_long = any(m["sender"] == rid and len(m.get("body") or "") >= 320 for m in msgs)
            if posted_long:
                items.append({
                    "id": f"audit-rev-missing-submit-{rid}",
                    "severity": "high",
                    "category": "审稿规范",
                    "title": f"审稿员 {rid} 已发长回复但尚未提交正式审稿报告",
                    "detail": "未走 submit_review_report 无法勾选回传，可一键发温和提醒补交。",
                    "ask_kind": "review",
                    "ask_ref": f"{proj['id']}:{rid}",
                    "ask_prompt": f"审稿员 {rid} 在群里发了长内容但忘了调用 submit_review_report 正式提交，请帮我起草一条温和提醒提案卡让他补交正式报告。",
                })

    sev_rank = {"high": 0, "medium": 1, "info": 2}
    items.sort(key=lambda x: sev_rank.get(x["severity"], 9))
    return {
        "count": len(items),
        "high_count": sum(1 for x in items if x["severity"] == "high"),
        "checked_at": core.now_iso(),
        "items": items[:12],
    }


# ---------------------------------------------------------------------------
# Contextual Snapshot Builders ("随处问管家")
# ---------------------------------------------------------------------------

def _member_name_map() -> dict[str, str]:
    out = {"user": "PI（你）", "system": "系统", "all": "全员"}
    for m in core.list_members(include_disabled=True):
        out[m["id"]] = m["name"]
    return out


def build_target_context(
    project_id: str,
    kind: str,
    ref: str = "",
    deliverables: dict[str, Any] | None = None,
    dispatch_snapshot: dict[str, Any] | None = None,
) -> tuple[str, str]:
    """Build concise, high-signal context block for the requested target + extra role guidance."""
    proj = core.get_project(project_id)
    r_pid = core.root_project_id_for(proj["id"])
    root_proj = core.get_project(r_pid) if r_pid != proj["id"] else proj
    names = _member_name_map()
    k = (kind or "chat").strip().lower()
    blocks: list[str] = []
    extra_rule = ""

    # Always include lightweight anchor of active project/room
    room_desc = f"独立审核群「{proj['name']}」（母课题：{root_proj['name']}）" if proj.get("parent_id") else f"科研课题「{proj['name']}」"
    blocks.append(
        f"【当前位置】{room_desc}\n"
        f"- 长期目标：{(root_proj.get('anchor_goal') or '未设')[:240]}\n"
        f"- 当前阶段：{(root_proj.get('current_mission') or '未设')[:240]}（版本：{root_proj.get('version_label') or '未标'} · Lead：{names.get(root_proj.get('current_lead') or '', root_proj.get('current_lead') or '未指定')}）"
    )
    latest = (deliverables or {}).get("latest") if isinstance(deliverables, dict) else None
    if latest:
        blocks.append(
            f"【最新交付稿】{latest.get('version')} · 状态：{latest.get('stage_label', '')} · 目录：`{latest.get('dir')}` · "
            f"引用 {latest.get('references_count', 0)} 条 · 案例 {latest.get('evidence_count', 0)} 个 · 核查 {latest.get('checks_done', 0)}/{latest.get('checks_total', 0)}"
        )

    if k == "playbook":
        pb = core.list_playbook(include_archive=False, limit=120)
        target_id = int(re.sub(r"\D+", "", ref or "") or 0)
        target = next((x for x in pb["items"] if x["id"] == target_id), None)
        if target:
            same_track = [x for x in pb["items"] if x["status"] == "active" and x["track"] in (target["track"], "common") and x["id"] != target["id"]]
            blocks.append(
                f"【待解读的方法论条目 #{target['id']}（状态：{target['status']} · 赛道：{target['track']} · v{target['version']}）】\n"
                f"- 标题：{target['title']}\n"
                f"- 核心要点：{target['rule']}\n"
                f"- 批判边界：{target['when_to_question'] or '无'}\n"
                f"- 来源：{target['created_by']} · {target['source_ref']} · 标签：{target['tags']}"
            )
            if target.get("related_active"):
                rl = [f"  - #{r['id']}「{r['title']}」（重词：{','.join(r.get('overlap') or [])}）：{r['rule']}" for r in target["related_active"]]
                blocks.append("【系统检出的相近现行规则】\n" + "\n".join(rl))
            if same_track:
                al = [f"  - #{a['id']} [{a['track']}]「{a['title']}」：{a['rule'][:110]}（边界：{(a['when_to_question'] or '')[:70]}）" for a in same_track[:10]]
                blocks.append("【同赛道/通用现行活跃规则清单】\n" + "\n".join(al))
            extra_rule = (
                "本次是方法论审批解读，请严格按 3 个短板块回答：\n"
                "1. **一句话说人话**（用具体研究场景讲清它到底防什么坑）；\n"
                "2. **和现行旧规则的区别**（明确指出跟哪条现行 `#id` 重叠、新增了什么）；\n"
                "3. **我的审批建议**（明确建议「直接通过」「合并进 #某条」或「归档」）。\n"
                "并在回复末尾的 `steward_actions` 中给出 1~2 张可直接点击执行的提案卡（如果建议合并，请直接写好精炼合并后的 `playbook_merge` 提案，含 `target_id`、`source_id`、精炼后的 `title`/`rule`/`when_to_question`！）。"
            )

    elif k == "playbook_consolidate":
        pb = core.list_playbook(include_archive=False, limit=120)
        pending = [x for x in pb["items"] if x["status"] == "pending"]
        active = [x for x in pb["items"] if x["status"] == "active"]
        if pending:
            pl = [f"- [待审 #{x['id']} · {x['track']}] 「{x['title']}」：{x['rule']}（边界：{x['when_to_question']}；来源：{x['created_by']} {x['source_ref']}）" for x in pending]
            blocks.append("【全部待审提议】\n" + "\n".join(pl))
        if active:
            al = [f"- [现行 #{x['id']} · {x['track']} v{x['version']}] 「{x['title']}」：{x['rule'][:130]}（边界：{(x['when_to_question'] or '')[:80]}）" for x in active]
            blocks.append("【全部现行活跃方法论】\n" + "\n".join(al))
        extra_rule = (
            "你是全院研究方法论的记忆治理官。请逐条用人话点评待审提议与现行规则的重复/互补关系，"
            "帮助 PI 在不让记忆臃肿的前提下保留高价值经验，并在 `steward_actions` 里给出具体的 `playbook_merge` / `playbook_approve` / `playbook_archive` 提案卡。"
        )

    elif k == "review":
        rev_pid = (ref.split(":")[0] if ":" in (ref or "") else ref) or (proj["id"] if proj.get("parent_id") else "")
        if rev_pid:
            try:
                rproj = core.get_project(rev_pid)
                rsum = core.list_review_submissions(rev_pid, viewer_id="user")
                subs = rsum.get("submissions") or []
                msgs = core.read_group_chat(rev_pid, limit=10, viewer_id="user").get("messages") or []
                sub_lines = [
                    f"- 报告#{s['id']} {names.get(s['reviewer_id'], s['reviewer_id'])} · 结论「{s['verdict']}」· 核查范围：{s['checked_scope'][:120]} · 未核查：{s['unchecked_items'][:100]} · 正文摘要：{s['body'][:260]}"
                    for s in subs
                ]
                msg_lines = [f"- #{m['id']} {names.get(m['sender'], m['sender'])}: {(m['body'] or '')[:200]}" for m in msgs[-8:]]
                blocks.append(
                    f"【审核群概况：{rproj['name']}】\n"
                    f"- 模式：{rsum.get('review_mode') or '单审'} · 结论：{rproj.get('verdict') or '待回传'} · 揭盲：{bool(rsum.get('blind_revealed'))}\n"
                    f"- 分配审稿员：{', '.join(names.get(x, x) for x in (rsum.get('assigned_reviewers') or []))}\n"
                    f"- 已提交正式报告（{len(subs)} 份）：\n" + ("\n".join(sub_lines) if sub_lines else "  （暂无正式报告）") + "\n"
                    f"- 最近审稿群消息：\n" + ("\n".join(msg_lines) if msg_lines else "  （无）")
                )
            except Exception:
                pass
        extra_rule = "请用人话总结审核核心分歧、硬伤与可放行项，切记严守盲审边界（仅对 PI 汇报，不建议跨审稿人透底）。如发现漏交正式报告或目标漂移，可附提案卡。"

    elif k == "task":
        tid = (ref or "").strip()
        tasks = core.list_tasks(root_proj["id"])
        t = next((x for x in tasks if x["id"] == tid), None)
        if t:
            wlogs = [w for w in core.list_worklog(root_proj["id"], limit=30) if w.get("task_id") == tid][:4]
            wl_txt = "\n".join(f"  - {w['created_at'][5:16]} {names.get(w['member_id'], w['member_id'])}：{w['summary'][:140]}" for w in wlogs)
            drift_txt = ", ".join(f"{x['path']}({x['reason']})" for x in (t.get("drifted_files") or []))
            blocks.append(
                f"【任务详情 {t['id']}】\n"
                f"- 标题：{t['title']} · 状态：{t['status']} · 优先级：{t['priority']} · 负责人：{names.get(t['owner'], t['owner'])}\n"
                f"- 要求：{t['description'][:260]}\n"
                f"- 验收标准：{t['acceptance'][:200]}\n"
                f"- 产物：{t['artifacts'][:260]}\n"
                f"- 交付摘要：{t['summary'][:240]}\n"
                + (f"- ⚠ 产物漂移：{drift_txt}\n" if drift_txt else "")
                + (f"- 关联工作记录：\n{wl_txt}" if wl_txt else "")
            )
        extra_rule = "请用人话讲清该任务做到哪了、存在什么漏项/漂移或卡点，以及 PI 下一步该怎么处理；如需改标题/归档/发催办，可给提案卡。"

    elif k == "job":
        jobs = (dispatch_snapshot or {}).get("jobs") or []
        target_job = None
        if ref and ref.isdigit():
            jid = int(ref)
            target_job = next((j for j in jobs if int(j.get("id") or 0) == jid), None)
            if not target_job:
                conn = core.get_conn()
                try:
                    r = conn.execute("SELECT * FROM dispatch_jobs WHERE id=?", (jid,)).fetchone()
                    target_job = dict(r) if r else None
                finally:
                    conn.close()
        elif ref:
            target_job = next((j for j in jobs if j.get("member_id") == ref), None)
        if target_job:
            blocks.append(
                f"【运行记录 #{target_job.get('id')}】\n"
                f"- 成员：{names.get(target_job.get('member_id', ''), target_job.get('member_id', ''))}（引擎：{target_job.get('engine')}）\n"
                f"- 角色/任务：{target_job.get('role')} / {target_job.get('task_id') or '无'}\n"
                f"- 状态：{target_job.get('status')} · 退出码：{target_job.get('exit_code')}\n"
                f"- 输出摘要：{str(target_job.get('output_preview') or '')[:320]}\n"
                f"- 错误原文：{str(target_job.get('error_text') or '无')[:420]}"
            )
        extra_rule = "请用大白话翻译这个运行状态或报错原因（不要照搬晦涩堆栈），判断它是否真出故障，并给出明确操作建议或提醒提案卡。"

    elif k in ("brief", "inspect"):
        audit = run_project_audit(proj["id"], deliverables=deliverables, dispatch_snapshot=dispatch_snapshot)
        tasks = [t for t in core.list_tasks(root_proj["id"]) if not t.get("archived")]
        st_cnt: dict[str, int] = {}
        for t in tasks:
            st_cnt[t["status"]] = st_cnt.get(t["status"], 0) + 1
        msgs = core.read_group_chat(proj["id"], limit=10, viewer_id="user").get("messages") or []
        m_lines = [f"- #{m['id']} {names.get(m['sender'], m['sender'])} ({m['created_at'][5:16]}): {(m['subject'] or m['body'] or '')[:140]}" for m in msgs[-8:]]
        a_lines = [f"- [{it['severity']}/{it['category']}] {it['title']}：{it['detail']}" for it in audit["items"]]
        blocks.append(
            f"【任务盘点】活跃任务 {len(tasks)} 个：" + "，".join(f"{k_} {v_}" for k_, v_ in st_cnt.items()) + "\n"
            f"【最新巡检发现（{audit['count']} 项）】\n" + ("\n".join(a_lines) if a_lines else "  全部正常，无明显遗漏。") + "\n"
            f"【最近群聊动态】\n" + ("\n".join(m_lines) if m_lines else "  暂无消息")
        )
        if k == "brief":
            extra_rule = "请输出一份极简的「PI 态势简报」（5~6 条短要点）：1) 当前核心进展；2) 谁在做/卡在哪里；3) 审核与方法论待拍板项；4) 最推荐 PI 立刻做的 1~2 件事。"
        else:
            extra_rule = "请基于巡检结果按轻重缓急用人话向 PI 汇报，并对可直接修复的遗漏（如阶段版本更新、僵尸锁释放、待审方法论处理、同步审核锚点）给出对应的 `steward_actions` 提案卡。"

    else:
        # Freeform PI private chat: lightweight live project awareness
        audit = run_project_audit(proj["id"], deliverables=deliverables, dispatch_snapshot=dispatch_snapshot)
        tasks = [t for t in core.list_tasks(root_proj["id"]) if not t.get("archived")]
        msgs = core.read_group_chat(proj["id"], limit=6, viewer_id="user").get("messages") or []
        m_lines = [f"- #{m['id']} {names.get(m['sender'], m['sender'])}: {(m['body'] or '')[:120]}" for m in msgs[-5:]]
        blocks.append(
            f"【实时概况】活跃任务 {len(tasks)} 个 · 巡检提示 {audit['count']} 项"
            + (f"（重点：{audit['items'][0]['title']}）" if audit["items"] else "")
            + "\n【最近群聊】\n" + ("\n".join(m_lines) if m_lines else "  无")
        )

    return "\n\n".join(blocks), extra_rule


# ---------------------------------------------------------------------------
# Proposal Parsing, Authentic Before-State Enrichment & Graded Safe Executor
# ---------------------------------------------------------------------------

_ACTION_FENCE_RE = re.compile(r"```steward_actions\s*([\s\S]*?)```", re.I)


def parse_steward_response(raw_text: str) -> tuple[str, list[dict[str, Any]]]:
    """Split clean human Markdown from optional ```steward_actions [...]``` JSON block."""
    raw = (raw_text or "").strip()
    actions: list[dict[str, Any]] = []
    matches = list(_ACTION_FENCE_RE.finditer(raw))
    clean_text = _ACTION_FENCE_RE.sub("", raw).strip()
    for m in matches:
        blob = m.group(1).strip()
        try:
            parsed = json.loads(blob)
            if isinstance(parsed, dict):
                parsed = [parsed]
            if isinstance(parsed, list):
                for item in parsed[:5]:
                    if isinstance(item, dict) and str(item.get("action_type") or "").strip() in ALLOWED_ACTION_TYPES:
                        actions.append(item)
        except Exception:
            continue
    return clean_text or raw, actions


def _clip(text: str, limit: int) -> str:
    s = (text or "").strip()
    return s if len(s) <= limit else s[: max(1, limit - 1)].rstrip() + "…"


def _enrich_and_store_proposals(
    project_id: str,
    message_id: int,
    raw_actions: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Validate each proposed action, populate authentic before_preview from DB, and persist pending cards."""
    proj = core.get_project(project_id)
    r_pid = core.root_project_id_for(proj["id"])
    root_proj = core.get_project(r_pid) if r_pid != proj["id"] else proj
    pb_all = {x["id"]: x for x in core.list_playbook(include_archive=True, limit=200)["items"]}
    tasks_by_id = {t["id"]: t for t in core.list_tasks(root_proj["id"])}
    names = _member_name_map()
    stored: list[dict[str, Any]] = []

    for act in raw_actions:
        atype = str(act.get("action_type") or "").strip()
        if atype not in ALLOWED_ACTION_TYPES:
            continue
        payload = act.get("payload") if isinstance(act.get("payload"), dict) else {}
        title = str(act.get("title") or "").strip()
        reason = str(act.get("reason") or "").strip()
        before = ""
        after = str(act.get("after_preview") or "").strip()
        risk = "low"

        if atype == "playbook_approve":
            iid = int(payload.get("id") or 0)
            it = pb_all.get(iid)
            if not it:
                continue
            title = title or f"批准并启用方法论 #{iid}「{it['title']}」"
            before = f"状态：{it['status']} · #{iid}「{it['title']}」"
            after = after or f"状态变为 active（注入对应赛道日常提示）"

        elif atype == "playbook_archive":
            iid = int(payload.get("id") or 0)
            it = pb_all.get(iid)
            if not it:
                continue
            title = title or f"归档方法论 #{iid}「{it['title']}」"
            before = f"状态：{it['status']} · #{iid}「{it['title']}」"
            after = after or "移入历史归档，不再占用日常上下文"

        elif atype == "playbook_merge":
            tid = int(payload.get("target_id") or 0)
            sid = int(payload.get("source_id") or 0)
            tgt = pb_all.get(tid)
            src = pb_all.get(sid)
            if not tgt or not src or tid == sid:
                continue
            new_title = str(payload.get("title") or tgt["title"]).strip()
            new_rule = str(payload.get("rule") or "").strip()
            new_when = str(payload.get("when_to_question") or tgt.get("when_to_question") or "").strip()
            if not new_rule:
                continue
            payload = {
                "target_id": tid,
                "source_id": sid,
                "title": new_title,
                "rule": new_rule,
                "when_to_question": new_when,
                "tags": str(payload.get("tags") or ""),
                "reason": reason or f"由管家协助合并 #{sid} 至 #{tid}",
            }
            title = title or f"合并 #{sid} 进现行 #{tid}（旧版自动归档）"
            before = f"现行 #{tid}「{tgt['title']}」：{_clip(tgt['rule'], 140)}\n+ 待合并 #{sid}「{src['title']}」：{_clip(src['rule'], 140)}"
            after = f"新版 #{tid}「{new_title}」：{_clip(new_rule, 480)}" + (f"\n批判边界：{_clip(new_when, 320)}" if new_when else "") + f"\n（#{sid} 自动归档，#{tid} 旧版自动快照留存）"

        elif atype == "playbook_update":
            iid = int(payload.get("id") or 0)
            it = pb_all.get(iid)
            if not it or not str(payload.get("rule") or "").strip():
                continue
            payload["track"] = str(payload.get("track") or it["track"])
            payload["title"] = str(payload.get("title") or it["title"]).strip()
            title = title or f"精炼修订方法论 #{iid}「{payload['title']}」"
            before = f"旧版 v{it['version']}「{it['title']}」：{_clip(it['rule'], 160)}"
            after = f"新版「{payload['title']}」：{_clip(str(payload['rule']), 480)}"

        elif atype == "mission_update":
            new_m = str(payload.get("mission") or "").strip()
            new_v = str(payload.get("version_label") or "").strip()
            new_l = str(payload.get("lead") or "").strip()
            if not (new_m or new_v or new_l):
                continue
            payload["project_id"] = root_proj["id"]
            title = title or f"更新课题阶段/版本标注（{new_v or root_proj['name']}）"
            before = f"阶段：{root_proj.get('current_mission') or '未设'} · 版本：{root_proj.get('version_label') or '未标'} · Lead：{names.get(root_proj.get('current_lead') or '', '未设')}"
            after = f"阶段：{new_m or root_proj.get('current_mission') or '不变'} · 版本：{new_v or root_proj.get('version_label') or '不变'}" + (f" · Lead：{names.get(new_l, new_l)}" if new_l else "")

        elif atype == "task_update":
            tid = str(payload.get("task_id") or "").strip()
            t = tasks_by_id.get(tid)
            if not t:
                continue
            payload["project_id"] = root_proj["id"]
            title = title or f"调整任务 {tid}（{t['title'][:20]}）"
            before = f"{tid} [{t['status']}/{t['priority']}] {t['title']}"
            parts = []
            if payload.get("title"):
                parts.append(f"标题→{payload['title']}")
            if payload.get("priority"):
                parts.append(f"优先级→{payload['priority']}")
            if "archived" in payload:
                parts.append("归档" if payload["archived"] else "恢复显示")
            if payload.get("summary"):
                parts.append(f"摘要→{str(payload['summary'])[:80]}")
            after = after or ("；".join(parts) or "更新任务元信息")

        elif atype == "review_sync_anchor":
            rev_pid = str(payload.get("review_project_id") or (proj["id"] if proj.get("parent_id") else "")).strip()
            if not rev_pid:
                continue
            try:
                rp = core.get_project(rev_pid)
            except Exception:
                continue
            payload["review_project_id"] = rev_pid
            title = title or f"同步最新长期目标到审核群「{rp['name']}」"
            before = f"旧快照：{(rp.get('parent_anchor_snapshot') or '无')[:110]}"
            after = f"最新目标：{(root_proj.get('anchor_goal') or '')[:140]}"

        elif atype == "lock_release":
            rel = str(payload.get("rel_path") or "").strip()
            if not rel:
                continue
            payload["project_id"] = proj["id"]
            title = title or f"释放文件锁 `{rel}`"
            before = f"当前锁定路径：{rel}"
            after = "解除占用，其他成员可正常写入"

        elif atype == "member_remind":
            mid = str(payload.get("member_id") or "").strip()
            body_txt = str(payload.get("body") or "").strip()
            if not mid or not body_txt:
                continue
            target_pid = str(payload.get("project_id") or proj["id"])
            payload["project_id"] = target_pid
            risk = "medium"
            title = title or f"向 {names.get(mid, mid)} 发送温和提醒"
            before = f"目标群组：{core.get_project(target_pid)['name']} · 对象：@{names.get(mid, mid)}"
            after = f"拟发送内容：{body_txt[:200]}"

        elif atype == "chat_draft":
            draft_txt = str(payload.get("body") or "").strip()
            if not draft_txt:
                continue
            recs = payload.get("recipients") if isinstance(payload.get("recipients"), list) else []
            title = title or "将整理好的指令填入群聊输入框"
            before = "当前群聊输入框（不会自动发送，由你最终把关）"
            after = (f"建议 @：{', '.join(names.get(x, x) for x in recs)}\n" if recs else "") + draft_txt[:220]

        elif atype == "steward_memory_save":
            m_title = str(payload.get("title") or "").strip()
            m_content = str(payload.get("content") or "").strip()
            if not m_title or not m_content:
                continue
            payload["project_id"] = r_pid
            title = title or f"记住这条长期偏好/事实：「{m_title}」"
            before = "管家 Tier-3 长期记忆库"
            after = f"[{payload.get('scope', 'global')}/{payload.get('category', 'pi_pref')}] {m_title}：{m_content[:160]}"

        prop = core.create_steward_proposal(
            project_id=proj["id"],
            action_type=atype,
            title=title,
            reason=reason,
            before_preview=before,
            after_preview=after,
            payload=payload,
            message_id=message_id,
            risk_level=risk,
        )
        stored.append(prop)
    return stored


def execute_proposal(proposal_id: int, decision: str = "approve") -> dict[str, Any]:
    """Execute or dismiss a graded-approval proposal strictly within the safe allowlist."""
    prop = core.get_steward_proposal(proposal_id)
    if not prop:
        raise ValueError(f"未找到提案 #{proposal_id}")
    if prop["status"] != "pending":
        return {"ok": True, "proposal": prop, "note": f"该提案此前已处理（{prop['status']}）"}

    dec = (decision or "approve").strip().lower()
    if dec in ("dismiss", "reject", "ignore"):
        updated = core.resolve_steward_proposal(proposal_id, "dismissed", "PI 已忽略该建议")
        return {"ok": True, "proposal": updated}

    atype = prop["action_type"]
    p = prop.get("payload") or {}
    try:
        result_note = ""
        extra: dict[str, Any] = {}
        if atype == "playbook_approve":
            r = core.set_playbook_status(int(p["id"]), "active", reason="PI 通过管家提案启用", actor="user")
            result_note = f"已批准并启用方法论 #{r['item']['id']}「{r['item']['title']}」"
        elif atype == "playbook_archive":
            r = core.set_playbook_status(int(p["id"]), "archived", reason=prop.get("reason") or "PI 通过管家提案归档", actor="user")
            result_note = f"已归档方法论 #{r['item']['id']}「{r['item']['title']}」"
        elif atype == "playbook_merge":
            r = core.merge_playbook_items(
                target_id=int(p["target_id"]),
                source_id=int(p["source_id"]),
                title=str(p["title"]),
                rule=str(p["rule"]),
                when_to_question=str(p.get("when_to_question") or ""),
                tags=str(p.get("tags") or ""),
                reason=str(p.get("reason") or prop.get("reason") or ""),
                actor="user",
            )
            result_note = f"已将 #{r['archived_source']['id']} 合并入 #{r['target']['id']}（升级至 v{r['target']['version']}），旧版已自动快照留存"
        elif atype == "playbook_update":
            r = core.upsert_playbook_item({
                "id": int(p["id"]),
                "track": str(p.get("track") or "common"),
                "title": str(p["title"]),
                "rule": str(p["rule"]),
                "when_to_question": str(p.get("when_to_question") or ""),
                "tags": str(p.get("tags") or ""),
                "reason": str(p.get("reason") or prop.get("reason") or "PI 通过管家精炼修订"),
                "status": "active",
            }, actor="user")
            result_note = f"已修订方法论 #{r['item']['id']} 至 v{r['item']['version']}（旧版自动归档）"
        elif atype == "mission_update":
            pid = str(p.get("project_id") or prop["project_id"])
            cur_p = core.get_project(pid)
            core.edit_project_mission(
                project_id=pid,
                mission=str(p.get("mission") or cur_p.get("current_mission") or ""),
                lead=str(p.get("lead") or cur_p.get("current_lead") or ""),
                version_label=str(p.get("version_label") or cur_p.get("version_label") or ""),
            )
            result_note = "已更新课题阶段描述与版本标签，并自动记入变更历史"
        elif atype == "task_update":
            pid = str(p.get("project_id") or prop["project_id"])
            tid = str(p["task_id"])
            if "archived" in p and len(p) <= 3:
                core.set_task_archived(pid, tid, bool(p["archived"]))
                result_note = f"已{'归档' if p['archived'] else '恢复'}任务 {tid}"
            else:
                tasks = core.list_tasks(pid)
                cur_t = next((t for t in tasks if t["id"] == tid), None)
                if not cur_t:
                    raise ValueError(f"未找到任务 {tid}")
                core.upsert_task(
                    project_id=pid,
                    task_id=tid,
                    title=str(p.get("title") or cur_t["title"]),
                    owner=str(p.get("owner") or cur_t["owner"]),
                    status=str(p.get("status") or cur_t["status"]),
                    priority=str(p.get("priority") or cur_t["priority"]),
                    summary=str(p.get("summary") or cur_t["summary"]),
                    updated_by="user",
                )
                if "archived" in p:
                    core.set_task_archived(pid, tid, bool(p["archived"]))
                result_note = f"已更新任务 {tid}"
        elif atype == "review_sync_anchor":
            core.sync_review_anchor(str(p["review_project_id"]), action="sync")
            result_note = "已将母项目最新长期目标同步到审核群"
        elif atype == "lock_release":
            core.unlock_path(str(p.get("project_id") or prop["project_id"]), "user", str(p["rel_path"]))
            result_note = f"已释放文件锁 `{p['rel_path']}`"
        elif atype == "member_remind":
            target_pid = str(p.get("project_id") or prop["project_id"])
            tproj = core.get_project(target_pid)
            if tproj.get("parent_id") and (tproj.get("verdict") or "").strip():
                raise ValueError("该审核群已回传封存，不可再向成员发送提醒")
            mid = str(p["member_id"])
            res_msg = core.post_message(
                project_id=target_pid,
                sender="user",
                recipients=[mid],
                subject=str(p.get("subject") or "PI 温和提醒"),
                body=str(p["body"]),
                task_id=str(p.get("task_id") or ""),
                message_type="note",
                intent="action",
            )
            result_note = f"已向 @{mid} 发送提醒消息 #{res_msg['message_id']}"
            extra["message_id"] = res_msg["message_id"]
        elif atype == "chat_draft":
            result_note = "已填入群聊输入框（待你最终确认后发送）"
            extra["draft"] = {"body": str(p.get("body") or ""), "recipients": p.get("recipients") or []}
        elif atype == "steward_memory_save":
            saved = core.upsert_steward_memory(p)
            result_note = f"已存入管家长期记忆 #{saved['id']}「{saved['title']}」"
        else:
            raise ValueError(f"不支持的动作类型：{atype}")

        updated = core.resolve_steward_proposal(proposal_id, "applied", result_note)
        return {"ok": True, "proposal": updated, "note": result_note, **extra}
    except Exception as exc:
        updated = core.resolve_steward_proposal(proposal_id, "failed", str(exc))
        raise ValueError(f"执行失败：{exc}") from None


# ---------------------------------------------------------------------------
# Main Steward Ask Entrypoint
# ---------------------------------------------------------------------------

STEWARD_SYSTEM_PROMPT = """你是「Kairoden 管家（Steward）」，Kairoden Lab 科研协作平台的 PI 专属私人顾问与记忆治理官。

【核心定位与原则】
1. **私密、零打扰、说人话**：你只与 PI（用户）私下对话，绝不发进群聊惊动科研 Agent。回答要像靠谱的实验室大管家一样直给结论、用短句大白话，杜绝空洞客套和学术八股。
2. **记忆连续与方法论治理**：你的记忆由平台本地 SQLite 统一管理（不随底层模型/引擎切换丢失）。审批方法论时，帮 PI 保持方法论库**精炼、去重、带批判边界**——能合并进已有规则的优先建议合并。
3. **分级安全边界**：你只有只读分析权限，绝不声称已私自修改了文件或发了群消息。凡涉及改动（批准/归档/合并方法论、更新阶段/版本、改任务、同步审核锚点、释放僵尸锁、向成员发提醒、整理群聊草稿、记住一条长期偏好），一律在回复末尾附带结构化提案卡，等待 PI 一键批准。
4. **严格遵守盲审隔离**：审核群揭盲前，绝不建议把 A 审稿人的意见透露给 B 审稿人。

【可选结构化提案块格式（仅在确实有可执行动作时附在回复最后）】
```steward_actions
[
  {
    "action_type": "playbook_merge | playbook_approve | playbook_archive | playbook_update | mission_update | task_update | review_sync_anchor | lock_release | member_remind | chat_draft | steward_memory_save",
    "title": "简短动作标题（<=30字）",
    "reason": "一句话说明为什么要做这个动作",
    "payload": {}
  }
]
```
各动作 `payload` 必填字段：
- `playbook_approve` / `playbook_archive`: `{"id": 7}`
- `playbook_merge`: `{"target_id": 4, "source_id": 7, "title": "合并后标题", "rule": "合并精炼后的规则正文(<=450字)", "when_to_question": "合并后的批判边界(<=300字)"}`
- `playbook_update`: `{"id": 4, "title": "修订标题", "rule": "修订正文", "when_to_question": "批判边界"}`
- `mission_update`: `{"mission": "新阶段描述", "version_label": "v2"}`
- `task_update`: `{"task_id": "T-001", "title": "...", "priority": "P1", "archived": false}`
- `review_sync_anchor`: `{"review_project_id": "..."}`
- `lock_release`: `{"rel_path": "..."}`
- `member_remind`: `{"member_id": "codex", "subject": "温和提醒标题", "body": "具体温和提醒正文"}`
- `chat_draft`: `{"recipients": ["codex"], "body": "帮PI整理好待发进群聊的规范指令"}`
- `steward_memory_save`: `{"scope": "global|project", "category": "pi_pref|curation|project_fact|ops_rule", "title": "短标题", "content": "要点", "boundary": "适用边界"}`
"""


def ask_steward(
    project_id: str,
    prompt: str,
    context_kind: str = "chat",
    context_ref: str = "",
    deliverables: dict[str, Any] | None = None,
    dispatch_snapshot: dict[str, Any] | None = None,
    lang: str = "zh",
) -> dict[str, Any]:
    """Run one Steward turn with full 3-tier memory continuity, proposal parsing, and auto-compaction."""
    user_text = (prompt or "").strip()
    if not user_text:
        raise ValueError("请输入想问管家的内容")
    proj = core.get_project(project_id)
    r_pid = core.root_project_id_for(proj["id"])

    # 1. Assemble target context + model-agnostic 3-tier memory BEFORE saving current turn
    target_ctx, extra_rule = build_target_context(
        proj["id"], context_kind, context_ref, deliverables=deliverables, dispatch_snapshot=dispatch_snapshot
    )
    mem_block, recent_history = _build_memory_block(r_pid, f"{user_text}\n{target_ctx[:400]}")

    sys_content = STEWARD_SYSTEM_PROMPT
    if mem_block:
        sys_content += "\n\n" + mem_block
    if extra_rule:
        sys_content += "\n\n【本次任务特别要求】\n" + extra_rule
    if (lang or "zh").strip().lower().startswith("en"):
        sys_content += "\n\n[Language Requirement] Reply concisely in natural, clear English (keep JSON keys and IDs unchanged)."

    messages: list[dict[str, str]] = [{"role": "system", "content": sys_content}]
    messages.extend(recent_history)
    messages.append({
        "role": "user",
        "content": f"{target_ctx}\n\n【PI 本次提问】\n{user_text}",
    })

    # 2. Invoke dual-mode LLM BEFORE persisting so failed calls never leave orphan turns
    t0 = time.time()
    try:
        raw_reply, engine_used, fallback_note = call_steward_llm(messages)
    except Exception as exc:
        raise RuntimeError(str(exc)) from None
    dt = round(time.time() - t0, 1)

    clean_reply, raw_actions = parse_steward_response(raw_reply)
    if fallback_note:
        clean_reply = f"> ℹ {fallback_note}\n\n{clean_reply}"

    u_msg = core.add_steward_message(
        project_id=r_pid,
        role="user",
        content=user_text,
        context_kind=context_kind,
        context_ref=context_ref,
    )
    a_msg = core.add_steward_message(
        project_id=r_pid,
        role="assistant",
        content=clean_reply,
        context_kind=context_kind,
        context_ref=context_ref,
        engine_used=engine_used,
    )
    proposals = _enrich_and_store_proposals(proj["id"], a_msg["id"], raw_actions)

    # 4. Rolling context compression check (runs silently if uncompacted turns hit threshold)
    compacted_info = None
    try:
        compacted_info = maybe_compact_memory(r_pid)
    except Exception:
        compacted_info = None

    return {
        "ok": True,
        "user_message": u_msg,
        "assistant_message": a_msg,
        "proposals": proposals,
        "engine_used": engine_used,
        "duration_sec": dt,
        "fallback_note": fallback_note,
        "compacted": bool(compacted_info and compacted_info.get("compacted")),
        "memory_stats": core.steward_memory_stats(r_pid),
    }


def get_steward_state(
    project_id: str,
    deliverables: dict[str, Any] | None = None,
    dispatch_snapshot: dict[str, Any] | None = None,
    include_archived_memories: bool = False,
) -> dict[str, Any]:
    """Return full Steward drawer payload: config, 3-tier memory stats/items, messages, proposals & audit."""
    proj = core.get_project(project_id)
    r_pid = core.root_project_id_for(proj["id"])
    pub_cfg = get_steward_config_public()
    audit = run_project_audit(proj["id"], deliverables=deliverables, dispatch_snapshot=dispatch_snapshot) if pub_cfg["enabled"] else {"count": 0, "high_count": 0, "checked_at": core.now_iso(), "items": []}
    return {
        "ok": True,
        "root_project_id": r_pid,
        "config": pub_cfg,
        "messages": core.list_steward_messages(r_pid, limit=40, only_uncompacted=False),
        "proposals": core.list_steward_proposals(proj["id"], limit=30),
        "memory_stats": core.steward_memory_stats(r_pid),
        "compactions": core.list_steward_compactions(r_pid, limit=10),
        "memories": core.list_steward_memories(r_pid, include_archived=include_archived_memories),
        "audit": audit,
    }


def test_steward_connection() -> dict[str, Any]:
    """Ping the active Steward engine cleanly without polluting conversation history."""
    t0 = time.time()
    txt, eng, fb = call_steward_llm(
        [
            {"role": "system", "content": "你是 Kairoden 管家，请只回复四个字：管家在线。不要输出任何其他内容。"},
            {"role": "user", "content": "连通性检测"},
        ],
        max_tokens=40,
    )
    return {
        "ok": True,
        "engine_used": eng,
        "duration_sec": round(time.time() - t0, 1),
        "reply": txt[:120],
        "fallback_note": fb,
    }
