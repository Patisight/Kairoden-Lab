#!/usr/bin/env python3
"""
updater.py — Zero-server GitHub + Git remote version check & channel-safe updater.

Design guarantees (v0.8.2.0-beta.4):
- Zero third-party dependencies (pure Python stdlib urllib + git subprocess).
- Channel-isolated update plans: `check_for_updates()` returns an immutable plan
  bound to `(repo, channel, current_commit, target_tag, target_commit)`.
- `apply_git_update()` NEVER blindly pulls a branch tip (`git pull`); it requires
  a valid approved plan matching the active channel & repo, blocks prereleases on
  the `stable` channel, refuses dirty trees or active jobs, and installs the exact
  verified tag/commit only.
-CLI helper (`python updater.py --check` / `--apply`) returns strict exit codes
  so `update.bat` / `update.sh` never report success on failure.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import core

HERE = Path(__file__).resolve().parent
NO_WINDOW_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
UPDATE_USER_AGENT = "Kairoden-Lab/0.8.2.0-beta.4"

_PRERELEASE_RE = re.compile(r"[-+](alpha|beta|preview|rc)(?:[.-]?(\d+))?", re.I)
_PRE_STAGE_ORDER = {"alpha": 1, "beta": 2, "preview": 3, "rc": 4}
_VALID_TAG_RE = re.compile(r"^v?\d+\.\d+\.\d+(?:\.\d+)?(?:-(?:alpha|beta|preview|rc)\.\d+)?$", re.I)


def is_prerelease(version: str) -> bool:
    """Return True for Early Access / pre-release tags such as v0.8.2.0-beta.4 or v0.9.0-rc.1."""
    return bool(_PRERELEASE_RE.search((version or "").strip()))


def parse_semver(version: str) -> tuple[int, int, int, int, int, int, int]:
    """Parse 2- to 4-segment versions with pre-release ordering:
    0.8.1.1 < 0.8.2.0-alpha.1 < 0.8.2.0-beta.1 < 0.8.2.0-beta.4 < 0.8.2.0-rc.1 < 0.8.2.0."""
    raw = (version or "").strip().lstrip("vV")
    core_part = raw.split("-", 1)[0].split("+", 1)[0]
    nums = [int(x) for x in re.findall(r"\d+", core_part)[:4]]
    while len(nums) < 4:
        nums.append(0)
    pm = _PRERELEASE_RE.search(raw)
    if not pm:
        return (nums[0], nums[1], nums[2], nums[3], 1, 0, 0)
    stage = _PRE_STAGE_ORDER.get(pm.group(1).lower(), 0)
    pre_num = int(pm.group(2) or 0)
    return (nums[0], nums[1], nums[2], nums[3], 0, stage, pre_num)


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
            "commit_full": "",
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
            "commit_full": "",
            "dirty": False,
            "remote_url": "",
            "detected_repo": "",
            "configured_repo": cfg_repo,
            "effective_repo": cfg_repo,
        }
    _, branch, _ = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], cwd)
    _, commit_full, _ = _run_git(["rev-parse", "HEAD"], cwd)
    _, remote_url, _ = _run_git(["remote", "get-url", "origin"], cwd)
    _, status_out, _ = _run_git(["status", "--porcelain"], cwd)
    detected = parse_github_repo(remote_url)
    return {
        "git_installed": True,
        "is_git_repo": True,
        "branch": branch,
        "commit": commit_full[:7],
        "commit_full": commit_full,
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
            "User-Agent": UPDATE_USER_AGENT,
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _build_plan(
    *,
    repo: str,
    channel: str,
    current_version: str,
    info: dict[str, Any],
    target_version: str,
    target_tag: str,
    target_commit: str,
    has_update: bool,
    source: str,
) -> dict[str, Any]:
    now = time.time()
    raw = json.dumps(
        {
            "repo": repo,
            "channel": channel,
            "current_version": current_version,
            "current_commit": info.get("commit_full") or info.get("commit") or "",
            "target_version": target_version,
            "target_tag": target_tag,
            "target_commit": target_commit,
            "has_update": bool(has_update),
            "source": source,
        },
        sort_keys=True,
    )
    pid = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    return {
        "plan_id": pid,
        "repo": repo,
        "channel": channel,
        "current_version": current_version,
        "current_commit": info.get("commit_full") or info.get("commit") or "",
        "target_version": target_version,
        "target_tag": target_tag,
        "target_commit": target_commit,
        "target_is_prerelease": is_prerelease(target_tag or target_version),
        "has_update": bool(has_update),
        "source": source,
        "created_at": now,
        "expires_at": now + 1800.0,
    }


def _resolve_remote_tag_sha(target_tag: str, remote_url: str, cwd: Path) -> str:
    if not target_tag or not remote_url:
        return ""
    rc, out, _ = _run_git(["ls-remote", "--tags", remote_url, f"refs/tags/{target_tag}", f"refs/tags/{target_tag}^{{}}"], cwd, timeout=15)
    if rc != 0 or not out:
        return ""
    peeled = ""
    raw_sha = ""
    for line in out.splitlines():
        parts = line.strip().split("\t")
        if len(parts) != 2:
            continue
        sha, ref = parts[0].strip(), parts[1].strip()
        if ref == f"refs/tags/{target_tag}^{{}}":
            peeled = sha
        elif ref == f"refs/tags/{target_tag}":
            raw_sha = sha
    return peeled or raw_sha


def _check_via_git_remote(
    current_version: str,
    target_repo: str,
    info: dict[str, Any],
    platform_dir: Path | None = None,
    api_reason: str = "",
    channel: str = "stable",
) -> dict[str, Any] | None:
    """Fallback using `git ls-remote --tags --heads` (strictly tag-based; never treats branch tip as stable update!)."""
    if not info.get("git_installed"):
        return None
    cwd = platform_dir or HERE
    remote_target = info["remote_url"] if info.get("is_git_repo") and info.get("remote_url") else f"https://github.com/{target_repo}.git"
    rc, out, _ = _run_git(["ls-remote", "--tags", "--heads", remote_target], cwd, timeout=18)
    if rc != 0 or not out:
        return None

    include_pre = (channel or "stable").strip().lower() == "beta"
    eff_channel = "beta" if include_pre else "stable"
    tag_map: dict[str, tuple[str, str]] = {}  # clean_ver -> (raw_tag, sha)
    peeled_map: dict[str, str] = {}
    head_sha = ""
    branch = info.get("branch") or "main"
    branch_ref = f"refs/heads/{branch}"

    for line in out.splitlines():
        parts = line.strip().split("\t")
        if len(parts) != 2:
            continue
        sha, ref = parts[0].strip(), parts[1].strip()
        if ref == branch_ref:
            head_sha = sha
        elif ref.startswith("refs/tags/"):
            is_peel = ref.endswith("^{}")
            tname = ref[len("refs/tags/"):]
            if is_peel:
                tname = tname[:-3]
            tname = tname.strip()
            if not _VALID_TAG_RE.fullmatch(tname):
                continue
            clean = tname.lstrip("vV")
            if not include_pre and is_prerelease(clean):
                continue
            if is_peel:
                peeled_map[clean] = sha
                if clean in tag_map:
                    tag_map[clean] = (tag_map[clean][0], sha)
            else:
                tag_map[clean] = (tname, peeled_map.get(clean) or sha)

    latest_ver = max(tag_map.keys(), key=parse_semver) if tag_map else ""
    target_tag = tag_map[latest_ver][0] if latest_ver else ""
    target_sha = tag_map[latest_ver][1] if latest_ver else ""
    has_tag_update = bool(latest_ver) and parse_semver(latest_ver) > parse_semver(current_version)
    # Channel isolation (KL-01): NEVER treat unverified branch HEAD commits as updates.
    has_update = has_tag_update

    if has_tag_update:
        tag_lbl = "抢先体验版" if is_prerelease(latest_ver) else "正式版"
        note = f"发现新{tag_lbl} v{latest_ver}（经 Git 远程标签检测）。"
    else:
        note = f"当前 {eff_channel} 通道已是最新可用版本（v{current_version}，无更新）。"
    if api_reason:
        note += f" [API 回退：{api_reason}]"

    plan = _build_plan(
        repo=target_repo,
        channel=eff_channel,
        current_version=current_version,
        info=info,
        target_version=latest_ver or current_version,
        target_tag=target_tag if has_update else "",
        target_commit=target_sha if has_update else "",
        has_update=has_update,
        source="git-ls-remote",
    )
    return {
        "ok": True,
        "has_update": has_update,
        "current_version": current_version,
        "latest_version": latest_ver or current_version,
        "target_tag": target_tag if has_update else "",
        "target_commit": target_sha if has_update else "",
        "latest_is_prerelease": is_prerelease(latest_ver or current_version),
        "channel": eff_channel,
        "remote_commit": head_sha[:7],
        "repo": target_repo,
        "source": "git-ls-remote",
        "release_notes": "",
        "release_url": f"https://github.com/{target_repo}/tags",
        "published_at": "",
        "can_git_update": bool(has_update and info.get("is_git_repo") and info.get("remote_url") and not info.get("dirty")),
        "plan": plan,
        "git": info,
        "note": note,
    }


def check_for_updates(
    current_version: str,
    repo: str = "",
    platform_dir: Path | None = None,
    channel: str = "",
) -> dict[str, Any]:
    """Query GitHub Releases (respecting stable vs beta/early-access channel), falling back to `git ls-remote`."""
    info = get_local_git_info(platform_dir)
    cfg_channel = str(core.get_platform_config().get("update_channel") or "stable").strip().lower()
    eff_channel = (channel or cfg_channel or "stable").strip().lower()
    if eff_channel not in ("stable", "beta"):
        eff_channel = "stable"
    include_pre = eff_channel == "beta"
    target_repo = parse_github_repo(repo) or info["effective_repo"]
    if not target_repo:
        return {
            "ok": False,
            "has_update": False,
            "current_version": current_version,
            "channel": eff_channel,
            "git": info,
            "error": "尚未绑定 GitHub 仓库（推送到 GitHub 后自动识别，或在下方填写 owner/repo）",
        }

    latest_ver = ""
    target_tag = ""
    release_notes = ""
    release_url = f"https://github.com/{target_repo}/releases"
    published_at = ""
    source = "releases"
    api_err = ""

    try:
        if include_pre:
            rels = _github_get_json(f"https://api.github.com/repos/{target_repo}/releases?per_page=15")
            if isinstance(rels, list) and rels:
                valid_rels = [
                    r for r in rels
                    if not r.get("draft") and _VALID_TAG_RE.fullmatch(str(r.get("tag_name") or "").strip())
                ]
                if valid_rels:
                    rel = max(valid_rels, key=lambda r: parse_semver(str(r.get("tag_name") or r.get("name") or "")))
                    target_tag = str(rel.get("tag_name") or "").strip()
                    latest_ver = target_tag.lstrip("vV")
                    release_notes = str(rel.get("body") or "").strip()[:1600]
                    release_url = str(rel.get("html_url") or release_url)
                    published_at = str(rel.get("published_at") or "")
        else:
            rel = _github_get_json(f"https://api.github.com/repos/{target_repo}/releases/latest")
            cand_tag = str(rel.get("tag_name") or "").strip()
            if cand_tag and not is_prerelease(cand_tag) and _VALID_TAG_RE.fullmatch(cand_tag):
                target_tag = cand_tag
                latest_ver = cand_tag.lstrip("vV")
                release_notes = str(rel.get("body") or "").strip()[:1600]
                release_url = str(rel.get("html_url") or release_url)
                published_at = str(rel.get("published_at") or "")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            try:
                tags = _github_get_json(f"https://api.github.com/repos/{target_repo}/tags?per_page=15")
                if isinstance(tags, list) and tags:
                    cand_tags = [str(t.get("name") or "").strip() for t in tags]
                    cand_tags = [t for t in cand_tags if t and _VALID_TAG_RE.fullmatch(t) and (include_pre or not is_prerelease(t))]
                    if cand_tags:
                        target_tag = max(cand_tags, key=parse_semver)
                        latest_ver = target_tag.lstrip("vV")
                        release_url = f"https://github.com/{target_repo}/tags"
                        source = "tags"
                if not latest_ver:
                    return {
                        "ok": True,
                        "has_update": False,
                        "current_version": current_version,
                        "latest_version": current_version,
                        "channel": eff_channel,
                        "repo": target_repo,
                        "git": info,
                        "can_git_update": False,
                        "note": "远程仓库尚无符合当前通道的 Release 或版本标签（无更新）。",
                    }
            except urllib.error.HTTPError as exc2:
                api_err = f"HTTP {exc2.code}"
            except Exception as exc2:
                api_err = str(exc2)
        elif exc.code == 403:
            api_err = "GitHub 匿名 API 限频 (HTTP 403)"
        else:
            api_err = f"GitHub API HTTP {exc.code}"
    except Exception as exc:
        api_err = str(exc)

    if api_err:
        fb = _check_via_git_remote(
            current_version, target_repo, info,
            platform_dir=platform_dir, api_reason=api_err, channel=eff_channel,
        )
        if fb is not None:
            return fb
        return {
            "ok": False,
            "has_update": False,
            "current_version": current_version,
            "channel": eff_channel,
            "repo": target_repo,
            "git": info,
            "error": f"检查远程更新失败：{api_err}",
        }

    has_update = bool(latest_ver) and parse_semver(latest_ver) > parse_semver(current_version)
    target_commit = ""
    if has_update and info.get("is_git_repo") and info.get("remote_url"):
        target_commit = _resolve_remote_tag_sha(target_tag, info["remote_url"], platform_dir or HERE)

    plan = _build_plan(
        repo=target_repo,
        channel=eff_channel,
        current_version=current_version,
        info=info,
        target_version=latest_ver or current_version,
        target_tag=target_tag if has_update else "",
        target_commit=target_commit if has_update else "",
        has_update=has_update,
        source=source,
    )
    tag_lbl = "抢先体验版" if is_prerelease(latest_ver) else "正式版"
    return {
        "ok": True,
        "has_update": has_update,
        "current_version": current_version,
        "latest_version": latest_ver or current_version,
        "target_tag": target_tag if has_update else "",
        "target_commit": target_commit if has_update else "",
        "latest_is_prerelease": is_prerelease(latest_ver or current_version),
        "channel": eff_channel,
        "repo": target_repo,
        "source": source,
        "release_notes": release_notes,
        "release_url": release_url,
        "published_at": published_at,
        "can_git_update": bool(has_update and info["is_git_repo"] and info["remote_url"] and not info["dirty"]),
        "plan": plan,
        "git": info,
        "note": (
            f"发现新{tag_lbl} v{latest_ver}！"
            if has_update
            else f"当前 {eff_channel} 通道已是最新版本（v{current_version}，无更新）。"
        ),
    }


def apply_git_update(
    platform_dir: Path | None = None,
    *,
    plan: dict[str, Any] | None = None,
    channel: str = "",
    active_jobs: int = 0,
) -> dict[str, Any]:
    """Install ONLY an approved, channel-verified target tag/commit (never blindly `git pull` a branch tip!)."""
    if int(active_jobs or 0) > 0:
        raise ValueError(f"当前有 {active_jobs} 个运行中的调度任务，请等待完成或停止后再更新。")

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

    if not isinstance(plan, dict):
        raise ValueError("缺少经通道校验的更新计划（plan）；请先在当前通道检查版本，无更新时禁止直接拉取分支。")

    cfg_channel = str(core.get_platform_config().get("update_channel") or "stable").strip().lower()
    eff_channel = (channel or str(plan.get("channel") or "") or cfg_channel or "stable").strip().lower()
    if eff_channel not in ("stable", "beta"):
        eff_channel = "stable"

    plan_channel = str(plan.get("channel") or "").strip().lower()
    if plan_channel and plan_channel != eff_channel:
        raise ValueError(f"更新计划通道不匹配（plan={plan_channel} != 当前通道={eff_channel}），已拒绝安装。")

    if not plan.get("has_update"):
        raise ValueError(f"当前 {eff_channel} 通道没有可安装的更新版本（no update available）。")

    exp = plan.get("expires_at")
    if isinstance(exp, (int, float)) and time.time() > float(exp):
        raise ValueError("更新计划已过期，请重新检查远程版本后再安装。")

    plan_repo = parse_github_repo(str(plan.get("repo") or ""))
    remote_repo = info.get("detected_repo") or ""
    if plan_repo and remote_repo and plan_repo.lower() != remote_repo.lower():
        raise ValueError(f"仓库不匹配（plan={plan_repo} != origin={remote_repo}），已中止更新。")

    target_tag = str(plan.get("target_tag") or "").strip()
    target_ver = str(plan.get("target_version") or "").strip()
    if not target_tag or not _VALID_TAG_RE.fullmatch(target_tag):
        raise ValueError(f"更新计划缺少合法目标版本标签：{target_tag!r}（拒绝直接拉取未标记分支提交）。")

    if eff_channel == "stable" and (
        bool(plan.get("target_is_prerelease")) or is_prerelease(target_tag) or is_prerelease(target_ver)
    ):
        raise ValueError(f"stable 正式通道禁止安装预发布/Beta 版本（{target_tag}）。")

    prev_commit = info["commit"]
    rc_f, _, err_f = _run_git(["fetch", "--tags", "origin"], cwd, timeout=40)
    if rc_f != 0:
        raise ValueError(f"获取远程标签失败：{err_f or '请检查网络或 GitHub 凭据'}")

    rc_t, tag_sha, err_t = _run_git(["rev-parse", f"refs/tags/{target_tag}^{{commit}}"], cwd, timeout=15)
    if rc_t != 0 or not tag_sha:
        raise ValueError(f"本地未找到目标标签 {target_tag} 的提交：{err_t}")

    expected_sha = str(plan.get("target_commit") or "").strip().lower()
    if expected_sha and not tag_sha.lower().startswith(expected_sha[:7]):
        raise ValueError(f"目标标签 {target_tag} 提交哈希不一致（预期 {expected_sha[:10]}，实际 {tag_sha[:10]}），已拒绝安装。")

    # Fast-forward if possible; otherwise pin HEAD cleanly at the exact verified release tag.
    rc_anc, _, _ = _run_git(["merge-base", "--is-ancestor", "HEAD", tag_sha], cwd, timeout=15)
    if rc_anc == 0 and info.get("branch") and info["branch"] != "HEAD":
        rc_m, out_m, err_m = _run_git(["merge", "--ff-only", tag_sha], cwd, timeout=40)
        method = "ff-only"
    else:
        rc_m, out_m, err_m = _run_git(["checkout", "--detach", target_tag], cwd, timeout=40)
        method = "detached-tag"

    if rc_m != 0:
        raise ValueError(f"切换至目标版本 {target_tag} 失败：{err_m or out_m}")

    after = get_local_git_info(cwd)
    if after["commit_full"] != tag_sha:
        raise RuntimeError(f"更新后 HEAD ({after['commit']}) 与目标提交 ({tag_sha[:7]}) 不一致！")
    updated = after["commit"] != prev_commit
    return {
        "ok": True,
        "updated": updated,
        "channel": eff_channel,
        "target_tag": target_tag,
        "method": method,
        "prev_commit": prev_commit,
        "new_commit": after["commit"],
        "output": out_m or f"Checked out {target_tag}",
        "restart_required": updated,
        "note": (
            f"已按 {eff_channel} 通道精准升级至 {target_tag}（{prev_commit} → {after['commit']}，{method}），个人数据未受影响；重启平台生效。"
            if updated
            else f"当前已在目标版本 {target_tag}（{after['commit']}），无需更新。"
        ),
    }


def _read_current_version() -> str:
    srv_py = HERE / "server.py"
    if srv_py.is_file():
        m = re.search(r'PLATFORM_VERSION\s*=\s*"([^"]+)"', srv_py.read_text(encoding="utf-8", errors="replace"))
        if m:
            return m.group(1)
    return "0.0.0.0"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Kairoden Lab channel-safe updater CLI")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", action="store_true", help="Check updates for the active channel.")
    g.add_argument("--apply", action="store_true", help="Check and install approved target tag safely.")
    ap.add_argument("--channel", choices=["stable", "beta"], default="", help="Override update channel.")
    ap.add_argument("--repo", default="", help="Override GitHub owner/repo.")
    args = ap.parse_args(argv)

    core.init_db()
    ver = _read_current_version()
    chk = check_for_updates(ver, repo=args.repo, channel=args.channel)
    if args.check:
        print(json.dumps(chk, ensure_ascii=False, indent=2))
        return 0 if chk.get("ok") else 1
    if not chk.get("ok"):
        print(f"[ERROR] {chk.get('error') or 'Check failed'}", file=sys.stderr)
        return 1
    if not chk.get("has_update"):
        print(f"[OK] {chk.get('note')}")
        return 0
    try:
        res = apply_git_update(plan=chk.get("plan"), channel=chk.get("channel") or args.channel)
        print(f"[OK] {res['note']}")
        return 0
    except Exception as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
