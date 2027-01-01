#!/usr/bin/env python3
"""
updater.py — Zero-server GitHub + Git remote version check & safe fast-forward updater.

- Zero third-party dependencies (pure Python stdlib urllib + git subprocess).
- Automatically discovers `owner/repo` from local `git remote get-url origin`, or uses
  user-configured `platform_config.update_repo`.
- Checks GitHub public Releases API (with Tags fallback) against local PLATFORM_VERSION.
- Safe one-click `git pull --ff-only`: refuses to clobber dirty uncommitted edits, and
  never touches ignored local user data (`data/`, `browser_profile/`).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import core

HERE = Path(__file__).resolve().parent
NO_WINDOW_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def parse_semver(version: str) -> tuple[int, int, int, int]:
    """Parse 2- to 4-segment semantic versions like 'v0.8.1.0', '0.8.1', '1.0.0' cleanly."""
    raw = (version or "").strip().lstrip("vV")
    nums = [int(x) for x in re.findall(r"\d+", raw)[:4]]
    while len(nums) < 4:
        nums.append(0)
    return (nums[0], nums[1], nums[2], nums[3])


def parse_github_repo(remote_url: str) -> str:
    """Extract 'owner/repo' from HTTPS or SSH GitHub remote URL."""
    s = (remote_url or "").strip()
    if not s:
        return ""
    m = re.search(r"github\.com[:/]([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?$", s, re.I)
    if m:
        return m.group(1)
    if re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", s):
        return s
    return ""


def _run_git(args: list[str], cwd: Path, timeout: int = 20) -> tuple[int, str, str]:
    git_exe = shutil.which("git")
    if not git_exe:
        return -1, "", "未检测到 git 命令行"
    try:
        r = subprocess.run(
            [git_exe, *args],
            cwd=str(cwd),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=NO_WINDOW_FLAGS,
        )
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except subprocess.TimeoutExpired:
        return -1, "", f"git 命令超时（>{timeout}s）"
    except OSError as exc:
        return -1, "", str(exc)


def get_local_git_info(platform_dir: Path | None = None) -> dict[str, Any]:
    cwd = platform_dir or HERE
    cfg_repo = parse_github_repo(str(core.get_platform_config().get("update_repo") or ""))
    git_exe = shutil.which("git") or ""
    if not git_exe:
        return {
            "git_installed": False,
            "is_git_repo": False,
            "branch": "",
            "commit": "",
            "dirty": False,
            "remote_url": "",
            "detected_repo": "",
            "configured_repo": cfg_repo,
            "effective_repo": cfg_repo,
        }
    rc, out, _ = _run_git(["rev-parse", "--is-inside-work-tree"], cwd)
    is_repo = rc == 0 and out.lower() == "true"
    if not is_repo:
        return {
            "git_installed": True,
            "is_git_repo": False,
            "branch": "",
            "commit": "",
            "dirty": False,
            "remote_url": "",
            "detected_repo": "",
            "configured_repo": cfg_repo,
            "effective_repo": cfg_repo,
        }
    _, branch, _ = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], cwd)
    _, commit, _ = _run_git(["rev-parse", "--short", "HEAD"], cwd)
    _, remote_url, _ = _run_git(["remote", "get-url", "origin"], cwd)
    _, status_out, _ = _run_git(["status", "--porcelain"], cwd)
    detected = parse_github_repo(remote_url)
    return {
        "git_installed": True,
        "is_git_repo": True,
        "branch": branch,
        "commit": commit,
        "dirty": bool(status_out.strip()),
        "remote_url": remote_url,
        "detected_repo": detected,
        "configured_repo": cfg_repo,
        "effective_repo": cfg_repo or detected,
    }


def _github_get_json(url: str, timeout: int = 12) -> Any:
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "Kairoden-Lab/0.8.1.0",
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def check_for_updates(
    current_version: str,
    repo: str = "",
    platform_dir: Path | None = None,
) -> dict[str, Any]:
    """Query GitHub Releases (falling back to Tags) with zero server infrastructure."""
    info = get_local_git_info(platform_dir)
    target_repo = parse_github_repo(repo) or info["effective_repo"]
    if not target_repo:
        return {
            "ok": False,
            "current_version": current_version,
            "git": info,
            "error": "尚未绑定 GitHub 仓库（推送到 GitHub 后自动识别，或在下方填写 owner/repo）",
        }

    latest_ver = ""
    release_notes = ""
    release_url = f"https://github.com/{target_repo}/releases"
    published_at = ""
    source = "releases"

    try:
        rel = _github_get_json(f"https://api.github.com/repos/{target_repo}/releases/latest")
        latest_ver = str(rel.get("tag_name") or rel.get("name") or "").strip().lstrip("vV")
        release_notes = str(rel.get("body") or "").strip()[:1600]
        release_url = str(rel.get("html_url") or release_url)
        published_at = str(rel.get("published_at") or "")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            # No formal Release yet (or private repo without auth) -> try public tags
            try:
                tags = _github_get_json(f"https://api.github.com/repos/{target_repo}/tags?per_page=15")
                if isinstance(tags, list) and tags:
                    best = max(tags, key=lambda t: parse_semver(str(t.get("name") or "")))
                    latest_ver = str(best.get("name") or "").strip().lstrip("vV")
                    release_url = f"https://github.com/{target_repo}/tags"
                    source = "tags"
                else:
                    return {
                        "ok": True,
                        "has_update": False,
                        "current_version": current_version,
                        "latest_version": current_version,
                        "repo": target_repo,
                        "git": info,
                        "note": "远程仓库尚无 Release 或版本标签。",
                    }
            except urllib.error.HTTPError as exc2:
                if exc2.code == 404:
                    return {
                        "ok": False,
                        "current_version": current_version,
                        "repo": target_repo,
                        "git": info,
                        "error": f"无法访问 GitHub 仓库 {target_repo}（若为私有仓库，本地 `git pull` 仍可正常更新，公开后即可在线检测 Release）",
                    }
                return {"ok": False, "current_version": current_version, "repo": target_repo, "git": info, "error": f"GitHub API HTTP {exc2.code}"}
            except Exception as exc2:
                return {"ok": False, "current_version": current_version, "repo": target_repo, "git": info, "error": f"连接 GitHub 失败：{exc2}"}
        elif exc.code == 403:
            return {"ok": False, "current_version": current_version, "repo": target_repo, "git": info, "error": "GitHub 匿名 API 请求频率暂达上限，请稍后再试或直接使用本地 Git 更新"}
        else:
            return {"ok": False, "current_version": current_version, "repo": target_repo, "git": info, "error": f"GitHub API 返回 HTTP {exc.code}"}
    except Exception as exc:
        return {"ok": False, "current_version": current_version, "repo": target_repo, "git": info, "error": f"无法连接 GitHub：{exc}"}

    has_update = bool(latest_ver) and parse_semver(latest_ver) > parse_semver(current_version)
    return {
        "ok": True,
        "has_update": has_update,
        "current_version": current_version,
        "latest_version": latest_ver or current_version,
        "repo": target_repo,
        "source": source,
        "release_notes": release_notes,
        "release_url": release_url,
        "published_at": published_at,
        "can_git_update": bool(info["is_git_repo"] and info["remote_url"] and not info["dirty"]),
        "git": info,
        "note": f"发现新版本 v{latest_ver}！" if has_update else f"当前已是最新版本（v{current_version}）。",
    }


def apply_git_update(platform_dir: Path | None = None) -> dict[str, Any]:
    """Safely fast-forward local Git repo without ever touching ignored user data (`data/`, `browser_profile/`)."""
    cwd = platform_dir or HERE
    info = get_local_git_info(cwd)
    if not info["git_installed"]:
        raise ValueError("本机未检测到 git 命令行，无法自动拉取更新")
    if not info["is_git_repo"]:
        raise ValueError("当前目录尚未初始化为 Git 仓库（请先 git clone 或 git init 绑定远程仓库）")
    if not info["remote_url"]:
        raise ValueError("当前 Git 仓库尚未配置 origin 远程地址")
    if info["dirty"]:
        raise ValueError("检测到源码目录有未提交的本地修改，为防覆盖已中止自动更新；请先 commit 或 stash 后重试")

    prev_commit = info["commit"]
    rc_f, _, err_f = _run_git(["fetch", "--tags", "origin"], cwd, timeout=40)
    if rc_f != 0:
        raise ValueError(f"拉取远程分支失败：{err_f or '请检查网络或 GitHub 凭据'}")
    rc_p, out_p, err_p = _run_git(["pull", "--ff-only"], cwd, timeout=40)
    if rc_p != 0:
        raise ValueError(f"快速合并更新失败（可能存在分叉提交）：{err_p or out_p}")
    after = get_local_git_info(cwd)
    updated = after["commit"] != prev_commit
    return {
        "ok": True,
        "updated": updated,
        "prev_commit": prev_commit,
        "new_commit": after["commit"],
        "output": out_p or "Already up to date.",
        "restart_required": updated,
        "note": (
            f"代码已从 {prev_commit} 安全升级至 {after['commit']}（个人数据与密钥未受影响），重启平台即可生效。"
            if updated else "代码已是远程最新提交，无需更新。"
        ),
    }
