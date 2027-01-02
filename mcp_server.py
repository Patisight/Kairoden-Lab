#!/usr/bin/env python3
"""
mcp_server.py — Unified zero-dependency stdio MCP server + CLI helper for Kairoden Lab.

Keeps server key compatibility with `emc-team` while routing into the unified
multi-project / dynamic-member SQLite store (`<platform_dir>/data/kairoden.db` / legacy `starheaven.db`).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import core  # noqa: E402
import browser_bridge as bb  # noqa: E402
import plugins as plugins_mod  # noqa: E402

SUPPORTED_PROTOCOL_VERSIONS = (
    "2025-11-25",
    "2025-06-18",
    "2025-03-26",
    "2024-11-05",
)


def _default_project(explicit: str = "") -> str:
    bound = os.environ.get("KAIRODEN_PROJECT") or os.environ.get("STARHEAVEN_PROJECT")
    if bound and explicit and explicit.strip()!=bound:
        raise ValueError("项目与当前运行群组不符")
    return (explicit or bound or os.environ.get("EMC_PROJECT") or "").strip()


def _default_member(explicit: str = "") -> str:
    bound = os.environ.get("KAIRODEN_MEMBER") or os.environ.get("STARHEAVEN_MEMBER")
    if bound and explicit and explicit.strip()!=bound:
        raise ValueError("成员身份与当前运行角色不符")
    return (explicit or bound or os.environ.get("EMC_TEAM_AGENT") or "").strip()


def _read_shared_doc(project_id: str, doc_name: str, max_chars: int = 24000) -> dict[str, Any]:
    proj = core.get_project(project_id)
    root = Path(proj["root_path"])
    hub = root / "team_hub"
    key = (doc_name or "").strip().upper()
    doc_map = {
        "GUIDE": hub / "00_团队使用指南.md",
        "PROJECT_BRIEF": hub / "01_PROJECT_BRIEF.md",
        "TEAM": hub / "02_TEAM.md",
        "TASK_BOARD": hub / "03_TASK_BOARD.md",
        "DECISIONS": hub / "04_DECISIONS.md",
        "INBOX_LOG": hub / "05_INBOX_LOG.md",
        "LOCKS": hub / "06_LOCKS.md",
        "GROUP_CHAT": hub / "07_GROUP_CHAT.md",
        "WORKLOG": hub / "08_WORKLOG.md",
        "CHATGPT_IMPORT": hub / "handoffs" / "chatgpt_context_import.md",
        "AGENTS": root / "AGENTS.md",
    }
    fp = doc_map.get(key)
    if fp is None:
        return {"ok": False, "error": f"未知文档 {doc_name}，可选：{', '.join(doc_map)}"}
    if not fp.is_file():
        return {"ok": False, "error": f"文档不存在：{fp}"}
    txt = fp.read_text(encoding="utf-8", errors="replace")
    lim = max(1000, min(int(max_chars or 24000), 60000))
    return {
        "ok": True,
        "doc_name": key,
        "path": str(fp),
        "truncated": len(txt) > lim,
        "content": txt[:lim],
    }


TOOLS: list[dict[str, Any]] = [
    {
        "name": "team_status",
        "description": "查看当前项目 Lead、总目标、在岗成员列表、任务统计、未读消息、文件锁与最近决策。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string", "description": "项目 ID（可选，默认当前活动项目）"},
                "agent": {"type": "string", "description": "成员 ID（可选）"},
                "member_id": {"type": "string", "description": "成员 ID（可选）"},
            },
        },
    },
    {
        "name": "list_members",
        "description": "列出所有在岗团队成员（支持同一引擎的多个自定义命名成员与不同模型）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_disabled": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "post_message",
        "description": "向项目群聊发送消息。支持通过 recipients 数组一次精准 @ 多个指定成员（如 [\"antigravity\", \"zcode\"]），或传 \"all\" / \"user\"。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "sender": {"type": "string", "description": "发件成员 ID"},
                "recipient": {"type": "string", "description": "单收件人或逗号分隔收件人"},
                "recipients": {"description": "收件人列表数组或逗号分隔字符串", "oneOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}]},
                "subject": {"type": "string"},
                "body": {"type": "string"},
                "task_id": {"type": "string"},
                "message_type": {"type": "string", "enum": list(core.VALID_MSG_TYPES), "default": "note"},
                "intent": {"type": "string", "enum": ["action", "fyi", "ack"], "default": "action", "description": "消息意图：action=需要处理，fyi/ack=仅告知或签收（不触发自动唤醒）"},
                "reply_to_id": {"type": "integer", "description": "可选：引用的原消息 ID"},
            },
            "required": ["body"],
        },
    },
    {
        "name": "read_group_chat",
        "description": "按时间顺序读取当前项目群聊消息（含引用回复预览）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "limit": {"type": "integer", "default": 30},
            },
        },
    },
    {
        "name": "read_inbox",
        "description": "读取指定成员的收件箱消息（含精准多选 @ 命中与广播消息）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "agent": {"type": "string"},
                "member_id": {"type": "string"},
                "unread_only": {"type": "boolean", "default": True},
                "limit": {"type": "integer", "default": 20},
                "mark_read": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "list_tasks",
        "description": "查询当前项目的任务看板。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "status": {"type": "string"},
                "owner": {"type": "string"},
            },
        },
    },
    {
        "name": "upsert_task",
        "description": "创建或更新任务。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "task_id": {"type": "string"},
                "title": {"type": "string"},
                "owner": {"type": "string"},
                "status": {"type": "string", "enum": list(core.VALID_STATUSES), "default": "todo"},
                "priority": {"type": "string", "enum": list(core.VALID_PRIORITIES), "default": "P1"},
                "description": {"type": "string"},
                "scope_paths": {"type": "string"},
                "acceptance": {"type": "string"},
                "artifacts": {"type": "string"},
                "summary": {"type": "string"},
                "updated_by": {"type": "string"},
            },
            "required": ["title", "owner"],
        },
    },
    {
        "name": "claim_task",
        "description": "认领任务并置为 in_progress。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "task_id": {"type": "string"},
                "agent": {"type": "string"},
                "member_id": {"type": "string"},
                "note": {"type": "string"},
            },
            "required": ["task_id"],
        },
    },
    {
        "name": "complete_task",
        "description": "提交任务成果（默认进入 review），并通知 Lead 或 PI。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "task_id": {"type": "string"},
                "agent": {"type": "string"},
                "member_id": {"type": "string"},
                "summary": {"type": "string"},
                "artifacts": {"type": "string"},
                "target_status": {"type": "string", "enum": ["review", "done", "blocked"], "default": "review"},
                "notify": {"type": "string", "default": "all"},
            },
            "required": ["task_id", "summary"],
        },
    },
    {
        "name": "lock_path",
        "description": "修改共享文件或目录前申请咨询式文件锁。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "agent": {"type": "string"},
                "member_id": {"type": "string"},
                "rel_path": {"type": "string"},
                "reason": {"type": "string"},
                "ttl_minutes": {"type": "integer", "default": 120},
            },
            "required": ["rel_path"],
        },
    },
    {
        "name": "unlock_path",
        "description": "释放文件锁。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "agent": {"type": "string"},
                "member_id": {"type": "string"},
                "rel_path": {"type": "string"},
            },
            "required": ["rel_path"],
        },
    },
    {
        "name": "list_locks",
        "description": "查看当前项目的有效文件锁。",
        "inputSchema": {
            "type": "object",
            "properties": {"project_id": {"type": "string"}},
        },
    },
    {
        "name": "record_decision",
        "description": "记录团队重要决策到共享决策日志。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "title": {"type": "string"},
                "decision": {"type": "string"},
                "rationale": {"type": "string"},
                "author": {"type": "string"},
                "related_files": {"type": "string"},
            },
            "required": ["title", "decision"],
        },
    },
    {
        "name": "ask_pi",
        "description": "遇需求歧义、登录需求或关键决策分叉时，向 PI 发起置顶确认卡并可短阻塞等待即时回复（未答复则优雅挂起，PI 点击后自动同会话续跑）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "agent": {"type": "string"},
                "member_id": {"type": "string"},
                "question": {"type": "string"},
                "options": {"type": "array", "items": {"type": "string"}},
                "subject": {"type": "string"},
                "task_id": {"type": "string"},
                "kind": {"type": "string", "enum": ["question", "login", "captcha", "confirm"], "default": "question"},
                "url": {"type": "string", "description": "可选：需 PI 操作的网页 URL"},
                "block": {"type": "boolean", "default": True, "description": "是否先短等待 PI 实时回复"},
                "wait_seconds": {"type": "integer", "default": 25, "description": "最长短等待秒数（0–180）"},
            },
            "required": ["question"],
        },
    },
    {
        "name": "browser_status",
        "description": "查看全员共享的「Kairoden 研究浏览器」（Chrome CDP）运行状态、当前标签页 URL、登录提醒与下载记录。",
        "inputSchema": {
            "type": "object",
            "properties": {"project_id": {"type": "string"}},
        },
    },
    {
        "name": "browser_open",
        "description": "用全员共享的研究浏览器（持久化登录态，无需装扩展）打开网址，并自动把下载目录指向当前项目 pdfs/ 或 downloads/。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "url": {"type": "string"},
                "new_tab": {"type": "boolean", "default": False},
                "bring_front": {"type": "boolean", "default": True},
            },
            "required": ["url"],
        },
    },
    {
        "name": "browser_snapshot",
        "description": "抓取研究浏览器当前网页的标题、URL、可交互元素编号列表 [i] 与正文文本，并自动检测登录/验证码页面。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "max_chars": {"type": "integer", "default": 7000},
            },
        },
    },
    {
        "name": "browser_click",
        "description": "使用真实 CDP 鼠标点击元素：支持 browser_snapshot 返回的编号（如 5）、按可见文字匹配（如 text:登录 / text:Sign in）或 CSS 选择器（兼容 Shadow DOM 与 iframe）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"description": "元素编号（如 5）、text:按钮文字 或 CSS 选择器"},
                "wait_ms": {"type": "integer", "default": 1200},
            },
            "required": ["target"],
        },
    },
    {
        "name": "browser_hover",
        "description":"将鼠标悬停在菜单、图表或按钮上，再调用 browser_snapshot 查看变化。",
        "inputSchema":{"type":"object","properties":{"target":{"type":["string","integer"]},"member_id":{"type":"string"},"project_id":{"type":"string"}},"required":["target"]},
    },
    {
        "name": "browser_click_xy",
        "description": "按视口像素坐标 (x, y) 发送真实鼠标点击（可配合 browser_screenshot 识图后精准操作复杂网页控件）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "x": {"type": "number"},
                "y": {"type": "number"},
                "wait_ms": {"type": "integer", "default": 900},
            },
            "required": ["x", "y"],
        },
    },
    {
        "name": "browser_select",
        "description": "选择下拉框选项：同时兼容原生 <select> 和 Angular/React/Clarivate WoS 等自定义 ARIA 下拉框（自动点开、筛词并真实点击匹配选项）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"description": "下拉框编号、text:标签文字 或 CSS 选择器"},
                "option_text": {"type": "string", "description": "要选择的选项文字（如目标机构名称或筛选条目）"},
            },
            "required": ["target", "option_text"],
        },
    },
    {
        "name": "browser_press_key",
        "description": "在研究浏览器当前焦点发送真实键盘按键（Enter / Escape / Tab / ArrowDown / ArrowUp / Backspace / Space / PageDown）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "key": {"type": "string"},
            },
            "required": ["key"],
        },
    },
    {
        "name": "browser_wait",
        "description": "等待动态 SPA 页面（如 Scopus/WoS 结果表）加载出目标文字或控件后再返回最新快照，避免盲等或空抓。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "text": {"type": "string", "description": "等待页面出现的关键字（可选）"},
                "selector": {"type": "string", "description": "等待出现的 CSS 选择器（可选）"},
                "timeout_s": {"type": "integer", "default": 10},
            },
        },
    },
    {
        "name": "browser_back",
        "description": "浏览器后退一页并返回新页面快照。",
        "inputSchema": {
            "type": "object",
            "properties": {"project_id": {"type": "string"}},
        },
    },
    {
        "name": "browser_screenshot",
        "description": "截取研究浏览器当前页面高清 PNG 保存到项目 team_hub/.browser_shots/ 并返回绝对路径，可用 read_file 直接查看页面视觉界面。",
        "inputSchema": {
            "type": "object",
            "properties": {"project_id": {"type": "string"}},
        },
    },
    {
        "name": "browser_tabs",
        "description": "列出研究浏览器当前所有标签页，或按 tab_id / 标题关键字 / 序号（从1开始）切换当前成员绑定的标签页。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tab_id": {"type": "string", "description": "可选：留空列出所有标签页；填入 ID、序号或 URL 关键字则切换到该页"},
            },
        },
    },
    {
        "name": "browser_type",
        "description": "向研究浏览器输入框填文本（自动拒绝 password 密码框，绝不代输凭据）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"description": "元素编号或 CSS 选择器"},
                "text": {"type": "string"},
                "press_enter": {"type": "boolean", "default": False},
            },
            "required": ["target", "text"],
        },
    },
    {
        "name": "browser_scroll",
        "description": "在研究浏览器当前页面上下滚动（像素）。",
        "inputSchema": {
            "type": "object",
            "properties": {"dy": {"type": "integer", "default": 600}},
        },
    },
    {
        "name": "browser_request_human",
        "description": "遇到需要 PI 人工操作的机构登录（如高校 CARSI / Shibboleth / SSO）、2FA 或验证码时，立即把共享研究浏览器打开到该页并在群聊置顶提醒卡等待 PI 点「我已登录，继续」。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "agent": {"type": "string"},
                "member_id": {"type": "string"},
                "url": {"type": "string"},
                "kind": {"type": "string", "enum": ["login", "captcha", "confirm"], "default": "login"},
                "reason": {"type": "string"},
                "task_id": {"type": "string"},
                "wait_seconds": {"type": "integer", "default": 20},
            },
            "required": ["url", "reason"],
        },
    },
    {
        "name": "browser_downloads",
        "description": "扫描并返回当前项目下载目录中已落盘的 PDF/CSV/RIS/BIB 等文献与 SHA-256。",
        "inputSchema": {
            "type": "object",
            "properties": {"project_id": {"type": "string"}},
        },
    },
    {
        "name": "browser_download_url",
        "description": "直接携带当前共享研究浏览器已登录的机构 Cookie（如 CARSI / 图书馆认证）下载指定 PDF/CSV/RIS/BIB 到当前项目下载目录，自动计算 SHA-256 并拦截登录页 HTML 误下。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "member_id": {"type": "string"},
                "url": {"type": "string"},
                "filename": {"type": "string", "description": "可选：目标保存文件名（如 paper_2025.pdf）"},
            },
            "required": ["url"],
        },
    },
    {
        "name": "log_work",
        "description": "往团队共享工作记录（08_WORKLOG.md）写入一条精炼的阶段成果、产出路径与已核实结论，让所有队友与后续新会话直接共享工作记忆。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "member_id": {"type": "string"},
                "agent": {"type": "string"},
                "task_id": {"type": "string"},
                "summary": {"type": "string"},
                "artifacts": {"type": "string"},
                "verified_facts": {"type": "string"},
                "next_step": {"type": "string"},
            },
            "required": ["summary"],
        },
    },
    {
        "name": "read_worklog",
        "description": "读取当前项目的跨成员共享工作记录（按时间倒序）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "limit": {"type": "integer", "default": 15},
            },
        },
    },
    {
        "name": "set_lead",
        "description": "指定当前项目的主责 Lead 与总目标。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "agent": {"type": "string"},
                "lead_id": {"type": "string"},
                "mission": {"type": "string"},
                "announce": {"type": "boolean", "default": True},
            },
            "required": ["mission"],
        },
    },
    {
        "name": "delegate_plan",
        "description": "由 Lead 一次性拆解并指派子任务，系统自动唤醒对应成员开工。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "lead": {"type": "string"},
                "mission": {"type": "string"},
                "plan_summary": {"type": "string"},
                "subtasks": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string"},
                            "owner": {"type": "string"},
                            "priority": {"type": "string"},
                            "description": {"type": "string"},
                            "scope_paths": {"type": "string"},
                            "acceptance": {"type": "string"},
                        },
                        "required": ["title", "owner"],
                    },
                },
            },
            "required": ["subtasks"],
        },
    },
    {
        "name": "read_shared_doc",
        "description": "读取当前项目共享文档（PROJECT_BRIEF / TEAM / TASK_BOARD / DECISIONS / LOCKS / GROUP_CHAT / CHATGPT_IMPORT / AGENTS）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "doc_name": {"type": "string"},
                "max_chars": {"type": "integer", "default": 24000},
            },
            "required": ["doc_name"],
        },
    },
    {
        "name": "read_playbook",
        "description": "读取跨项目共享精炼方法论（Playbook）；仅在必要复盘时将 include_archive 设为 true 查看历史归档版本。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "track": {"type": "string", "enum": ["", "all", "common", "research", "review"], "default": ""},
                "include_archive": {"type": "boolean", "default": False},
                "query": {"type": "string", "default": ""},
            },
        },
    },
    {
        "name": "propose_method",
        "description": "将本轮验证出可跨项目复用的精炼方法论或对旧规则的修订建议提交至待审区（status=pending，由 PI 一键批准后生效，严禁写项目具体数值/路径）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "track": {"type": "string", "enum": ["common", "research", "review"], "default": "research"},
                "title": {"type": "string", "description": "简短标题（≤30字）"},
                "rule": {"type": "string", "description": "抽象可迁移的方法或检查要点（勿混入项目具体数据）"},
                "when_to_question": {"type": "string", "description": "批判边界：何时不可照搬、遇到什么反例须重新验证"},
                "tags": {"type": "string", "default": ""},
                "supersedes_id": {"type": "integer", "default": 0, "description": "可选：建议修订的已有条目 ID"},
                "reason": {"type": "string", "default": "", "description": "提炼或修订依据"},
            },
            "required": ["title", "rule", "when_to_question"],
        },
    },
    {
        "name": "search_past_projects",
        "description": "按需只读检索其他历史项目的决策与工作记录（绝不默认注入日常上下文；自动屏蔽未回传审核群、未揭盲盲审群及当前审核群的母项目/同课题兄弟审核群）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer", "default": 8},
            },
            "required": ["query"],
        },
    },
    {
        "name": "submit_review_report",
        "description": "【独立审核群专用】正式提交结构化审稿报告（与普通群聊/归档回执严格分离，自动附带稿件指纹；必须填写已查范围与未覆盖项，才允许被 PI 选中回传至科研群）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "member_id": {"type": "string"},
                "verdict": {"type": "string", "enum": ["通过", "需修改", "证据不足", "部分完成"]},
                "checked_scope": {"type": "string", "description": "必填：已逐项核查的章节、图表、引用或算例范围"},
                "unchecked_items": {"type": "string", "description": "必填：未覆盖项及原因（若无遗漏请明写无遗漏）"},
                "body": {"type": "string", "description": "完整结构化审稿正文（按严重性列位置、证据、影响、修改建议与复核方法）"},
                "methods_used": {"type": "string", "description": "检查方法（如标杆对比、脚本复算、一手原文回核）"},
                "sample_ratio": {"type": "string", "description": "抽样分母（如 20/61 引文、6/6 图表）"},
                "evidence_locations": {"type": "string", "description": "关键原文页码/图表/行号定位"},
                "depth_tags": {"type": "array", "items": {"type": "string", "enum": ["读了目录", "读了全文", "复算过", "部分引文缺失", "无权取得原文"]}, "description": "请如实区分：仅个别老文献/付费标准无原文选「部分引文缺失」；基本拿不到原始全文才选「无权取得原文」"},
                "target_files": {"type": "array", "items": {"type": "string"}, "description": "可选：本次核验的相对项目根文件路径清单"},
                "target_label": {"type": "string", "description": "可选：评价对象与版本标签（如 draft-v1）"},
            },
            "required": ["verdict", "checked_scope", "unchecked_items", "body"],
        },
    },
]


def _call_tool(name: str, args: dict[str, Any]) -> Any:
    pid = _default_project(str(args.get("project_id") or ""))
    mid = _default_member(str(args.get("member_id") or args.get("agent") or args.get("sender") or args.get("lead") or ""))

    pid = core.get_project(pid)["id"]
    if mid:
        core.require_room(core.get_project(pid), mid)
    if name == "team_status":
        return core.project_status(pid, mid)
    if name == "list_members":
        return {"members": core.list_members(include_disabled=bool(args.get("include_disabled", False)), project_id=pid)}
    if name == "post_message":
        recs = args.get("recipients") if args.get("recipients") is not None else args.get("recipient", "all")
        return core.post_message(
            project_id=pid,
            sender=mid or "user",
            recipients=recs,
            subject=str(args.get("subject") or ""),
            body=str(args.get("body") or ""),
            task_id=str(args.get("task_id") or ""),
            message_type=str(args.get("message_type") or "note"),
            reply_to_id=int(args["reply_to_id"]) if args.get("reply_to_id") else None,
            intent=str(args.get("intent") or ""),
        )
    if name == "read_group_chat":
        return core.read_group_chat(pid, int(args.get("limit") or 30), before_id=int(args.get("before_id") or 0), viewer_id=mid)
    if name == "read_inbox":
        if not mid:
            raise ValueError("请指定 member_id 或 agent")
        return core.read_inbox(
            project_id=pid,
            member_id=mid,
            unread_only=bool(args.get("unread_only", True)),
            limit=int(args.get("limit") or 20),
            mark_read=bool(args.get("mark_read", True)),
        )
    if name == "list_tasks":
        return {"tasks": core.list_tasks(pid, str(args.get("status") or ""), str(args.get("owner") or ""))}
    if name == "upsert_task":
        return core.upsert_task(
            project_id=pid,
            title=str(args.get("title") or ""),
            owner=str(args.get("owner") or ""),
            status=str(args.get("status") or "todo"),
            priority=str(args.get("priority") or "P1"),
            description=str(args.get("description") or ""),
            scope_paths=str(args.get("scope_paths") or ""),
            acceptance=str(args.get("acceptance") or ""),
            task_id=str(args.get("task_id") or ""),
            updated_by=str(args.get("updated_by") or mid or "user"),
            summary=str(args.get("summary") or ""),
            artifacts=str(args.get("artifacts") or ""),
        )
    if name == "claim_task":
        return core.claim_task(pid, str(args.get("task_id") or ""), mid or "user", str(args.get("note") or ""))
    if name == "complete_task":
        return core.complete_task(
            project_id=pid,
            task_id=str(args.get("task_id") or ""),
            member_id=mid or "user",
            summary=str(args.get("summary") or ""),
            artifacts=str(args.get("artifacts") or ""),
            target_status=str(args.get("target_status") or "review"),
            notify=str(args.get("notify") or "all"),
        )
    if name == "lock_path":
        return core.lock_path(pid, mid or "user", str(args.get("rel_path") or ""), str(args.get("reason") or ""), int(args.get("ttl_minutes") or 120))
    if name == "unlock_path":
        return core.unlock_path(pid, mid or "user", str(args.get("rel_path") or ""))
    if name == "list_locks":
        return {"locks": core.list_locks(pid)}
    if name == "record_decision":
        return core.record_decision(
            project_id=pid,
            author=str(args.get("author") or mid or "user"),
            title=str(args.get("title") or ""),
            decision=str(args.get("decision") or ""),
            rationale=str(args.get("rationale") or ""),
            related_files=str(args.get("related_files") or ""),
        )
    if name == "ask_pi":
        res = core.ask_pi(
            project_id=pid,
            member_id=mid or "system",
            question=str(args.get("question") or ""),
            options=list(args.get("options") or []),
            subject=str(args.get("subject") or ""),
            task_id=str(args.get("task_id") or ""),
            kind=str(args.get("kind") or "question"),
            url=str(args.get("url") or ""),
        )
        return _maybe_wait_for_pi(res, bool(args.get("block", True)), int(args.get("wait_seconds") if args.get("wait_seconds") is not None else 25))
    tab_owner = pid+"::"+mid if mid else ""
    if name in {"browser_click","browser_hover","browser_click_xy","browser_type","browser_press_key","browser_select"}:
        page = bb.snapshot(max_chars=2000,project_id=pid,member_id=tab_owner)
        if page.get("human_kind")=="captcha":
            return {"ok":False,"needs_human":True,"human_kind":"captcha","url":page["url"],
                    "next_action":"browser_request_human","error":"请保持当前页面并交给 PI 验证"}
    if name == "browser_hover":
        return bb.click(args.get("target"), wait_ms=350, member_id=tab_owner, hover=True)
    if name == "browser_status":
        return bb.status(pid)
    if name == "browser_open":
        return bb.open_url(str(args.get("url") or ""), new_tab=bool(args.get("new_tab", False)), project_id=pid, bring_front=bool(args.get("bring_front", False)), member_id=tab_owner)
    if name == "browser_snapshot":
        snap = bb.snapshot(max_chars=int(args.get("max_chars") or 7000), project_id=pid, member_id=tab_owner)
        if mid:
            try:
                if snap.get("needs_human"):
                    core.update_handoff_state(pid, "still_restricted", member_id=mid, note=f"回查仍受限（{snap.get('human_kind') or 'login'}）：{snap.get('url','')[:80]}")
                elif snap.get("ok"):
                    core.update_handoff_state(pid, "resumed", member_id=mid, note=f"已恢复访问：{snap.get('title') or snap.get('url','')[:80]}")
            except Exception:
                pass
        return snap
    if name == "browser_click":
        return bb.click(args.get("target"), wait_ms=int(args.get("wait_ms") or 900), member_id=tab_owner)
    if name == "browser_click_xy":
        return bb.click_xy(float(args.get("x") or 0), float(args.get("y") or 0), wait_ms=int(args.get("wait_ms") or 900), member_id=tab_owner)
    if name == "browser_select":
        return bb.select_option(args.get("target"), str(args.get("option_text") or ""), member_id=tab_owner)
    if name == "browser_press_key":
        return bb.press_key(str(args.get("key") or "Enter"), member_id=tab_owner)
    if name == "browser_wait":
        return bb.wait_for(str(args.get("text") or ""), str(args.get("selector") or ""), int(args.get("timeout_s") or 10), project_id=pid, member_id=tab_owner)
    if name == "browser_back":
        return bb.go_back(project_id=pid, member_id=tab_owner)
    if name == "browser_screenshot":
        return bb.save_screenshot_for_agent(project_id=pid, member_id=tab_owner)
    if name == "browser_tabs":
        return bb.switch_tab(str(args.get("tab_id") or ""), member_id=tab_owner)
    if name == "browser_type":
        return bb.type_text(args.get("target"), str(args.get("text") or ""), press_enter=bool(args.get("press_enter", False)), member_id=tab_owner)
    if name == "browser_scroll":
        return bb.scroll(int(args.get("dy") or 600), member_id=tab_owner)
    if name == "browser_download_url":
        dl = bb.download_url(str(args.get("url") or ""), filename=str(args.get("filename") or ""), project_id=pid, member_id=tab_owner)
        if mid and dl.get("ok"):
            try:
                core.update_handoff_state(pid, "downloaded", member_id=mid, downloaded_file=str(dl.get("rel_path") or dl.get("filename") or ""), sha256=str(dl.get("sha256") or ""), note="已成功取得并校验原文")
            except Exception:
                pass
        return dl
    if name == "browser_request_human":
        target_url = str(args.get("url") or "").strip()
        try:
            # Preserve transient callbacks, form state and the actual challenge page.
            if mid and core.get_member_tab(tab_owner):
                bb.switch_tab(core.get_member_tab(tab_owner), member_id=tab_owner)
            else:
                bb.open_url(target_url, new_tab=False, project_id=pid, bring_front=True, member_id=tab_owner)
        except Exception:
            pass
        res = core.ask_pi(
            project_id=pid,
            member_id=mid or "system",
            question=str(args.get("reason") or "请在弹出的研究浏览器中完成登录或验证。"),
            subject=f"[请人工操作] {str(args.get('reason') or '')[:24]}",
            task_id=str(args.get("task_id") or ""),
            kind=str(args.get("kind") or "login"),
            url=target_url,
        )
        try:
            core.record_handoff_verification(
                project_id=pid,
                question_msg_id=int(res.get("message_id") or 0),
                member_id=mid or "system",
                task_id=str(args.get("task_id") or ""),
                target_url=target_url,
                tab_id=core.get_member_tab(tab_owner) if mid else "",
                note=str(args.get("reason") or ""),
            )
        except Exception:
            pass
        return _maybe_wait_for_pi(res, True, int(args.get("wait_seconds") if args.get("wait_seconds") is not None else 20))
    if name == "browser_downloads":
        added = bb.scan_new_downloads(pid)
        return {"ok": True, "newly_detected": added, "downloads": core.list_downloads(pid, limit=30), "download_dir": str(bb.default_download_dir(pid))}
    if name == "log_work":
        return core.add_worklog(
            project_id=pid,
            member_id=mid or "user",
            task_id=str(args.get("task_id") or ""),
            summary=str(args.get("summary") or ""),
            artifacts=str(args.get("artifacts") or ""),
            verified_facts=str(args.get("verified_facts") or ""),
            next_step=str(args.get("next_step") or ""),
        )
    if name == "read_worklog":
        return {"worklog": core.list_worklog(pid, int(args.get("limit") or 15), viewer_id=mid)}
    if name == "set_lead":
        lead_id = str(args.get("lead_id") or args.get("agent") or mid or "")
        return core.set_lead(pid, lead_id, str(args.get("mission") or ""), updated_by=mid or "user", announce=bool(args.get("announce", True)))
    if name == "delegate_plan":
        return core.delegate_plan(
            project_id=pid,
            lead_id=str(args.get("lead") or mid or ""),
            mission=str(args.get("mission") or ""),
            subtasks=list(args.get("subtasks") or []),
            plan_summary=str(args.get("plan_summary") or ""),
        )
    if name == "read_shared_doc":
        return _read_shared_doc(pid, str(args.get("doc_name") or ""), int(args.get("max_chars") or 24000))
    if name == "read_playbook":
        return core.list_playbook(
            track=str(args.get("track") or ""),
            include_archive=bool(args.get("include_archive", False)),
            query=str(args.get("query") or ""),
        )
    if name == "propose_method":
        proj_cur = core.get_project(pid)
        default_track = "review" if core.room_of(proj_cur) == "review" else "research"
        return core.upsert_playbook_item(
            {
                "track": str(args.get("track") or default_track),
                "title": str(args.get("title") or ""),
                "rule": str(args.get("rule") or ""),
                "when_to_question": str(args.get("when_to_question") or ""),
                "tags": str(args.get("tags") or ""),
                "supersedes_id": int(args.get("supersedes_id") or 0),
                "reason": str(args.get("reason") or ""),
                "source_project": pid,
                "source_ref": (os.environ.get("KAIRODEN_TASK") or os.environ.get("STARHEAVEN_TASK") or "") or mid,
                "status": "pending",
            },
            actor=mid or "agent",
        )
    if name == "search_past_projects":
        proj_cur = core.get_project(pid)
        # Never allow a review room to leak its own parent project OR sibling review rooms!
        excludes = {proj_cur["id"]}
        if proj_cur.get("parent_id"):
            excludes.add(proj_cur["parent_id"])
            for p_sib in core.list_projects():
                if p_sib.get("parent_id") == proj_cur["parent_id"]:
                    excludes.add(p_sib["id"])
        return core.search_past_projects(
            query=str(args.get("query") or ""),
            exclude_project_ids=excludes,
            limit=int(args.get("limit") or 8),
        )
    if name == "submit_review_report":
        return core.submit_review_report(
            project_id=pid,
            reviewer_id=mid,
            verdict=str(args.get("verdict") or ""),
            body=str(args.get("body") or ""),
            checked_scope=str(args.get("checked_scope") or ""),
            unchecked_items=str(args.get("unchecked_items") or ""),
            methods_used=str(args.get("methods_used") or ""),
            sample_ratio=str(args.get("sample_ratio") or ""),
            evidence_locations=str(args.get("evidence_locations") or ""),
            depth_tags=list(args.get("depth_tags") or []),
            target_files=list(args.get("target_files") or []),
            target_label=str(args.get("target_label") or ""),
        )
    raise ValueError(f"未知工具：{name}")


def _maybe_wait_for_pi(ask_res: dict[str, Any], block: bool, wait_seconds: int) -> dict[str, Any]:
    msg_id = int(ask_res.get("message_id") or 0)
    wait_s = max(0, min(int(wait_seconds or 0), 180))
    if not block or wait_s <= 0 or msg_id <= 0:
        return ask_res
    deadline = time.time() + wait_s
    while time.time() < deadline:
        st = core.get_question_state(msg_id)
        if st and st.get("resolved"):
            # Suppress duplicate background wakeup because the reply was handled live in this turn!
            conn = core.get_conn()
            try:
                rr = conn.execute(
                    "SELECT id FROM messages WHERE reply_to_id=? AND sender='user' ORDER BY id DESC LIMIT 1",
                    (msg_id,),
                ).fetchone()
                if rr:
                    conn.execute("INSERT OR IGNORE INTO dispatch_suppressed (message_id, created_at) VALUES (?, ?)", (int(rr["id"]), core.now_iso()))
            finally:
                conn.close()
            ask_res["resolved"] = True
            ask_res["reply"] = st.get("reply", "")
            ask_res["status"] = "answered_live"
            return ask_res
        time.sleep(1.0)
    ask_res["resolved"] = False
    ask_res["status"] = "paused_awaiting_pi"
    ask_res["instruction"] = (
        "PI 暂未在短等待窗内回复。请立刻停止基于猜测的后续操作或派单，简短收尾本轮并说明在等待 PI 处理；"
        "PI 点击确认/回复后，平台会自动在同一会话唤醒你继续执行。"
    )
    return ask_res


def _send_rpc(obj: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def serve_stdio() -> int:
    core.init_db()
    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            req = json.loads(raw)
        except Exception as exc:
            _send_rpc({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}})
            continue
        rid = req.get("id")
        method = req.get("method", "")
        params = req.get("params") or {}

        if method == "initialize":
            want = str(params.get("protocolVersion") or SUPPORTED_PROTOCOL_VERSIONS[0])
            ver = want if want in SUPPORTED_PROTOCOL_VERSIONS else SUPPORTED_PROTOCOL_VERSIONS[0]
            _send_rpc({
                "jsonrpc": "2.0",
                "id": rid,
                "result": {
                    "protocolVersion": ver,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "kairoden-team", "version": "2.0.0"},
                },
            })
        elif method.startswith("notifications/"):
            continue
        elif method == "ping":
            _send_rpc({"jsonrpc": "2.0", "id": rid, "result": {}})
        elif method == "tools/list":
            ext_tools = plugins_mod.list_enabled_mcp_tools()
            _send_rpc({"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOLS + ext_tools}})
        elif method == "tools/call":
            tname = str(params.get("name") or "")
            targs = params.get("arguments") or {}
            try:
                builtin_names = {t["name"] for t in TOOLS}
                res = None
                if tname not in builtin_names:
                    scoped_args = dict(targs)
                    bound_proj = _default_project(str(targs.get("project_id") or ""))
                    bound_mem = _default_member(str(targs.get("member_id") or targs.get("agent") or ""))
                    if bound_proj:
                        scoped_args["project_id"] = bound_proj
                    if bound_mem:
                        scoped_args["owner_member"] = bound_mem
                    env_task = (os.getenv("KAIRODEN_TASK") or os.getenv("STARHEAVEN_TASK") or "").strip()
                    if env_task and not scoped_args.get("task_id"):
                        scoped_args["task_id"] = env_task
                    if bound_proj:
                        try:
                            p_obj = core.get_project(bound_proj)
                            scoped_args["room_type"] = "review" if p_obj.get("parent_id") else "research"
                        except Exception:
                            pass
                    handled, ext_res = plugins_mod.call_plugin_tool(tname, scoped_args)
                    if handled:
                        res = ext_res
                if res is None:
                    res = _call_tool(tname, targs)
                if isinstance(res,dict) and (os.environ.get("KAIRODEN_JOB_ID") or os.environ.get("STARHEAVEN_JOB_ID")):
                    res["active_goal"] = core.goal_context(_default_project(), task_id=(os.getenv("KAIRODEN_TASK") or os.getenv("STARHEAVEN_TASK") or ""))["goal"]
                # Side-channel mid-run PI interjection: attach any new PI messages immediately without killing agent!
                try:
                    env_jid = int((os.environ.get("KAIRODEN_JOB_ID") or os.environ.get("STARHEAVEN_JOB_ID")) or "0")
                    env_mid = _default_member(str(targs.get("member_id") or targs.get("agent") or ""))
                    env_pid = _default_project(str(targs.get("project_id") or ""))
                    if env_jid > 0 and env_mid:
                        pi_updates = core.pop_mid_run_pi_updates(env_pid, env_mid, env_jid)
                        if pi_updates and isinstance(res, dict):
                            res["⚡_PI_MID_RUN_INTERJECTION"] = {
                                "notice": "PI 在你本轮执行途中刚刚发来插话指令，请立刻阅读并优先按此调整后续操作！",
                                "messages": pi_updates,
                            }
                except Exception:
                    pass
                _send_rpc({
                    "jsonrpc": "2.0",
                    "id": rid,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}],
                        "isError": False,
                    },
                })
            except Exception as exc:
                _send_rpc({
                    "jsonrpc": "2.0",
                    "id": rid,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)}],
                        "isError": True,
                    },
                })
        elif rid is not None:
            _send_rpc({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"Method not found: {method}"}})
    return 0


def run_cli(argv: list[str]) -> int:
    core.init_db()
    parser = argparse.ArgumentParser(prog="kairoden-mcp-cli")
    parser.add_argument("cmd")
    parser.add_argument("--name", default="")
    parser.add_argument("--args", dest="args_json", default="")
    parser.add_argument("--args-file", dest="args_file", default="")
    parser.add_argument("--project", default="")
    parser.add_argument("--member", "--agent", dest="member", default="")
    parser.add_argument("--to", default="all")
    parser.add_argument("--subject", default="")
    parser.add_argument("--body", default="")
    parser.add_argument("--task", "--task-id", dest="task", default="")
    parser.add_argument("--type", default="note")
    parser.add_argument("--reply-to", type=int, default=0)
    parser.add_argument("--path", "--rel-path", dest="path", default="")
    parser.add_argument("--reason", default="")
    parser.add_argument("--summary", "--note", dest="summary", default="")
    parser.add_argument("--artifacts", default="")
    parser.add_argument("--status", default="")
    parser.add_argument("--title", default="")
    parser.add_argument("--decision", default="")
    parser.add_argument("--rationale", default="")
    parser.add_argument("--mission", default="")
    parser.add_argument("--plan", default="")
    parser.add_argument("--subtasks-json", default="")
    parser.add_argument("--question", default="")
    parser.add_argument("--options", default="")
    parser.add_argument("--limit", type=int, default=25)
    parser.add_argument("--unread-only", action="store_true")
    parser.add_argument("--no-mark", action="store_true")
    args = parser.parse_args(argv)

    try:
        pid = _default_project(args.project)
        mid = _default_member(args.member)
        c = args.cmd.lower()

        pid = core.get_project(pid)["id"]
        if mid:
            core.require_room(core.get_project(pid), mid)
        if c == "tools":
            res = TOOLS
        elif c == "tool":
            if not args.name:
                raise ValueError("缺少 --name <工具名>；可用 --cli tools 查看全部工具")
            # Collect CLI flag overrides BEFORE touching stdin so flag calls never hang on open pipes!
            flag_payload: dict[str, Any] = {}
            alias_map = {
                "task_id": args.task,
                "rel_path": args.path,
                "reason": args.reason,
                "summary": args.summary,
                "artifacts": args.artifacts,
                "title": args.title,
                "subject": args.subject,
                "body": args.body,
                "status": args.status,
                "decision": args.decision,
                "rationale": args.rationale,
                "mission": args.mission,
                "plan": args.plan,
                "question": args.question,
                "message_type": args.type if args.type != "note" else "",
                "to": args.to if args.to != "all" else "",
            }
            for k, v in alias_map.items():
                if v:
                    flag_payload[k] = v
            if args.name == "claim_task" and args.summary:
                flag_payload["note"] = args.summary
            if args.unread_only:
                flag_payload["unread_only"] = True
            if args.reply_to:
                flag_payload["reply_to_id"] = args.reply_to
            if args.name == "post_message" and args.to and args.to != "all":
                flag_payload["recipients"] = [x.strip() for x in args.to.split(",") if x.strip()]
            if args.name == "ask_pi" and args.options:
                flag_payload["options"] = [x.strip() for x in args.options.split("|") if x.strip()]

            raw_json = ""
            if args.args_json:
                raw_json = args.args_json
            elif args.args_file:
                raw_json = Path(args.args_file).read_text(encoding="utf-8-sig")
            elif not flag_payload and not sys.stdin.isatty():
                raw_json = sys.stdin.buffer.read().decode("utf-8-sig")
            payload = json.loads(raw_json) if (raw_json or "").strip() else {}
            if not isinstance(payload, dict):
                raise ValueError("--args / stdin JSON 必须是对象（{...}）")
            for k, v in flag_payload.items():
                if k not in payload:
                    payload[k] = v
            if args.name in ("read_group_chat", "read_inbox", "read_worklog") and "limit" not in payload:
                payload["limit"] = args.limit
            if args.name == "post_message" and "recipients" not in payload and args.to:
                payload["recipients"] = [x.strip() for x in args.to.split(",") if x.strip()]
            payload.update(project_id=pid, member_id=mid)
            res = _call_tool(args.name, payload)
        elif c == "init":
            core.init_db()
            res: Any = {"ok": True, "db": str(core.DB_PATH)}
        elif c == "sync":
            core.sync_project_markdown(pid)
            res = {"ok": True, "project_id": core.get_project(pid)["id"]}
        elif c == "status":
            res = core.project_status(pid, mid)
        elif c == "members":
            res = {"members": core.list_members(include_disabled=True, project_id=pid)}
        elif c == "chat":
            res = core.read_group_chat(pid, args.limit)
        elif c == "inbox":
            res = core.read_inbox(pid, mid or "user", unread_only=args.unread_only, limit=args.limit, mark_read=not args.no_mark)
        elif c == "tasks":
            res = {"tasks": core.list_tasks(pid, args.status)}
        elif c == "locks":
            res = {"locks": core.list_locks(pid)}
        elif c == "post":
            res = core.post_message(pid, mid or "user", args.to, args.subject, args.body, args.task, args.type, args.reply_to or None)
        elif c == "lead":
            res = core.set_lead(pid, mid, args.mission)
        elif c == "claim":
            res = core.claim_task(pid, args.task, mid or "user", args.summary)
        elif c == "complete":
            res = core.complete_task(pid, args.task, mid or "user", args.summary, args.artifacts, args.status or "review", args.to or "all")
        elif c == "lock":
            res = core.lock_path(pid, mid or "user", args.path, args.reason)
        elif c == "unlock":
            res = core.unlock_path(pid, mid or "user", args.path)
        elif c == "decide":
            res = core.record_decision(pid, mid or "user", args.title, args.decision, args.rationale, args.path)
        elif c == "upsert-task":
            res = core.upsert_task(pid, args.title, args.to or mid, args.status or "todo", task_id=args.task, summary=args.summary, updated_by=mid or "user")
        elif c == "delegate":
            items = json.loads(args.subtasks_json) if args.subtasks_json else []
            res = core.delegate_plan(pid, mid, args.mission, items, args.plan)
        elif c == "ask-pi":
            opts = [x.strip() for x in args.options.split("|") if x.strip()] if args.options else []
            res = core.ask_pi(pid, mid or "system", args.question, opts, args.subject, args.task)
        else:
            raise ValueError(f"未知 CLI 子命令：{c}")
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    except (ValueError, KeyError, json.JSONDecodeError, FileNotFoundError, TypeError) as exc:
        err_obj = {
            "ok": False,
            "error": str(exc),
            "hint": "快捷用法：--cli status|chat|inbox|claim --task T-001|lock --path a/b|unlock --path a/b|complete --task T-001 --summary ...；通用工具用 --cli tool --name <工具名> --args '{\"...\"}'",
        }
        print(json.dumps(err_obj, ensure_ascii=False), file=sys.stderr)
        return 1


def main() -> int:
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            try:
                s.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
    if len(sys.argv) >= 2 and sys.argv[1] == "--cli":
        return run_cli(sys.argv[2:])
    return serve_stdio()


if __name__ == "__main__":
    raise SystemExit(main())
