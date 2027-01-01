"""Read desktop model settings at dispatch time. Never expose provider secrets to the UI."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import tomllib


def dsh_probe(custom_path: str = ""):
    candidates: list[str] = []
    for raw in (custom_path, os.getenv("KAIRODEN_BIN_DSH"), os.getenv("STARHEAVEN_BIN_DSH")):
        p = str(raw or "").strip().strip('"')
        if p:
            candidates.append(p)
    w = shutil.which("dsh")
    if w:
        candidates.append(w)
    if os.name == "nt":
        candidates.append(str(Path.home() / "AppData/Local/Programs/DeepSeek Harness/resources/runtime/cli/bin/dsh.cmd"))
        local_app = os.environ.get("LOCALAPPDATA", "")
        if local_app:
            candidates.append(os.path.join(local_app, "Programs", "DeepSeek Harness", "resources", "runtime", "cli", "bin", "dsh.cmd"))
    else:
        candidates.extend([
            "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh",
            str(Path.home() / ".local/bin/dsh"),
            "/usr/local/bin/dsh",
        ])
    path = next((c for c in candidates if c and os.path.isfile(c)), "")
    return {"available": bool(path), "path": path, "reason": "" if path else "未找到 DeepSeek Harness (dsh) 命令行"}


def codex_go(home=None, provider=""):
    base = Path(home or os.getenv("CODEX_HOME") or Path.home()/".codex")
    cfg = tomllib.loads((base/"config.toml").read_text("utf-8-sig"))
    choices = {k:v for k,v in cfg.get("model_providers",{}).items()
               if re.search(r"opencode[-_ ]?go", k+" "+v.get("name",""), re.I) and v.get("wire_api","responses")=="responses"}
    key = provider or cfg.get("model_provider","")
    if key not in choices:
        if provider or len(choices) != 1:
            raise ValueError("请在 Codex 配置中确认唯一或当前启用的 OpenCode Go Responses 供应商")
        key = next(iter(choices))
    path = Path(cfg.get("model_catalog_json") or "opencode-go-catalog.json").expanduser()
    if not path.is_absolute():
        path = base/path
    data = json.loads(path.read_text("utf-8-sig"))
    models = [{"id":m["slug"],"name":m.get("display_name") or m["slug"],
               "efforts":[x["effort"] for x in m.get("supported_reasoning_levels",[])],
               "default_effort":m.get("default_reasoning_level","")} for m in data["models"] if m.get("slug")]
    if not models:
        raise ValueError("OpenCode Go 模型目录为空")
    default = cfg.get("model","")
    if default not in {m["id"] for m in models}:
        default = ""
    env = choices[key].get("env_key")
    return {"models":models, "provider":key,"default_model":default,
            "default_effort":cfg.get("model_reasoning_effort",""),
            "warning":"当前进程未检测到供应商要求的环境变量" if env and not os.getenv(env) else ""}, path


def _field(section, name):
    match = re.search(r'(?m)^    '+name+r''': +["']?([\w./:+-]+)''', section)
    return match[1] if match else ""


def _dsh_credential_keys(base: Path) -> set[str]:
    """Return ONLY key names present under refs: with non-empty entries. Never read/return values."""
    cred_path = base / ".credentials.yaml"
    if not cred_path.is_file():
        return set()
    keys: set[str] = set()
    in_refs = False
    try:
        for raw in cred_path.read_text("utf-8-sig", errors="replace").splitlines():
            if re.match(r"^[A-Za-z0-9_-]+:\s*$", raw):
                in_refs = raw.strip().rstrip(":") == "refs"
                continue
            if not in_refs:
                continue
            m = re.match(r"^\s{2,4}([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.*)$", raw)
            if m:
                val = m.group(2).strip()
                if val and val not in ("''", '""', "null", "~"):
                    keys.add(m.group(1))
    except OSError:
        return set()
    return keys


def _parse_dsh_models(overlay: str) -> list[dict]:
    models: list[dict] = []
    current = ""
    cur_model: dict | None = None
    in_efforts = False
    for line in overlay.splitlines():
        if line.startswith("- id: "):
            current = "deepseek" if line == "- id: llm-deepseek" else ""
            cur_model = None
            in_efforts = False
            continue
        prov = re.fullmatch(r"      ([\w.-]+):\s*", line)
        if prov:
            current = prov[1]
            cur_model = None
            in_efforts = False
            continue
        match = re.match(r'''^ +\- id: +["']?([\w./:+-]+)''', line)
        if match and current:
            cur_model = {"id": current + "/" + match[1], "name": match[1] + " · " + current, "efforts": []}
            models.append(cur_model)
            in_efforts = False
            continue
        if cur_model is not None:
            if re.match(r"^ +reasoningEfforts:\s*$", line):
                in_efforts = True
                continue
            if in_efforts:
                em = re.match(r"^ {14,}([a-zA-Z0-9_-]+):\s*(.*)$", line)
                if em:
                    eff_k = em.group(1).lower()
                    eff_v = em.group(2).strip().lower()
                    if eff_k != "off" and eff_v not in ("null", "~") and eff_k not in cur_model["efforts"]:
                        cur_model["efforts"].append(eff_k)
                elif not line.startswith("              "):
                    in_efforts = False
    return models


def dsh_desktop(home=None):
    # Only these model plug-ins are shared between the desktop and headless profiles.
    # Enable @deepseek-ai/dsh-credentials-local in headless overlay so DSH resolves its own credential vault natively.
    # Keep provider-specific options intact. Do not load UI, permissions or workspace overrides.
    base = Path(home or os.getenv("DSH_HOME") or Path.home()/".dsh")
    text = (base/"profiles/desktop/cordis.patch.yml").read_text("utf-8-sig")
    parts = {m[1]:m[0] for m in re.finditer(r"(?ms)^- id: ([\w-]+)\s*\n.*?(?=^- id: |\Z)",text)}
    selected = parts.get("agent-default-model","")
    provider = _field(selected,"provider")
    model = _field(selected,"model")
    effort = _field(selected,"reasoningEffort")
    if not model or not provider:
        raise ValueError("无法识别 Harness 桌面默认模型，请在软件中选择并保存模型")
    overlay = "".join(parts[k].rstrip()+"\n" for k in ("llm-pi-ai","llm-deepseek") if k in parts)
    if re.search(r"(?im)^\s*(apiKey|token|authorization|password|secret|headers)\s*:|!!js",overlay):
        raise ValueError("模型配置含内联凭证或脚本，请改用软件的环境变量或凭据库配置")
    models = _parse_dsh_models(overlay)
    active = provider+"/"+model
    if active not in {m["id"] for m in models}:
        models.insert(0,{"id":active,"name":active,"efforts":[]})
    warning = ""
    cred_keys = _dsh_credential_keys(base)
    block = re.search(r"(?ms)^      "+re.escape(provider)+r": *\n(.*?)(?=^      [\w.-]+:|^- id:|\Z)",overlay)
    if block:
        env_name = re.search(r"(?m)^        apiKeyEnv: +([A-Za-z0-9_]+)",block[1])
        if env_name:
            kname = env_name[1]
            if not os.getenv(kname) and kname not in cred_keys:
                warning = f"环境变量与 DSH 凭据库均未检测到 {kname}，请在 Harness 软件的「模型」页配置密钥"
    elif provider == "deepseek" and not os.getenv("DEEPSEEK_API_KEY") and "DEEPSEEK_API_KEY" not in cred_keys:
        warning = "未检测到 DEEPSEEK_API_KEY，请在 Harness 软件中登录或配置密钥"
    return {"models":models,"default_model":active,"provider":provider,"default_effort":effort,"warning":warning}, overlay


def catalog(engine):
    try:
        return (dsh_desktop() if engine=="dsh" else codex_go())[0]
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return {"models":[], "warning":str(exc) if type(exc) is ValueError else "本机模型配置不可读或格式已变化"}


def resolve(member):
    engine = member["engine"]
    if engine == "codex_go":
        cat, path = codex_go()
    else:
        cat, overlay = dsh_desktop()
    selected = member.get("model") or cat["default_model"]
    item = next((x for x in cat["models"] if x["id"]==selected),None)
    if not item:
        raise ValueError("所选模型已不在软件目录内，请在成员设置中重新选择")
    effort = member.get("effort") or (cat["default_effort"] if selected==cat["default_model"] else "") or item.get("default_effort","")
    if engine=="codex_go":
        if effort and item["efforts"] and effort not in item["efforts"]:
            raise ValueError("模型不支持当前思考强度，请重新选择")
        args = ["-c","model_provider="+json.dumps(cat["provider"]),"-c","model_catalog_json="+json.dumps(str(path),ensure_ascii=False)]
        return selected, effort, args
    if effort and item.get("efforts") and effort not in item["efforts"]:
        raise ValueError(f"模型 {selected} 不支持思考强度 {effort}，请重新选择")
    provider, model = selected.split("/",1)
    # Enable DSH's official local credential vault plugin (disabled by default in headless profile).
    overlay += '- id: credentials\n  disabled: false\n'
    overlay += '- id: agent-default-model' + '\n  name: "@deepseek-ai/dsh-agent-default-model"\n  config:\n'
    overlay += f"    provider: {json.dumps(provider)}\n    model: {json.dumps(model)}\n"
    if effort:
        overlay += f"    reasoningEffort: {json.dumps(effort)}\n"
    return selected, effort, overlay
