"""从各 CLI 原生命令发现供应商与模型列表（带 5 分钟缓存）。

只返回 id / base_url / has_credential，绝不下发密钥明文。
"""
import asyncio
import json
import re
import time

from .adapter import (detect_kind, opencode_credential,
                      resolve_executable, strip_ansi)

_cache: dict[str, tuple[float, dict]] = {}
CACHE_TTL = 300


def mask_key(key: str) -> str:
    """脱敏显示：ark-698b…4242。"""
    if not key:
        return ""
    if len(key) <= 12:
        return key[:3] + "…"
    return f"{key[:8]}…{key[-4:]}"


async def _run(argv: list[str], timeout: int = 30) -> str:
    proc = await asyncio.create_subprocess_exec(
        *resolve_executable(argv),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    return strip_ansi(out.decode("utf-8", errors="replace"))


def hermes_provider_env_key(provider_id: str) -> str:
    """该 hermes 供应商在 models.dev 目录中声明的 API key 环境变量名。"""
    import os
    catalog_path = os.path.expanduser(
        r"~\AppData\Local\hermes\models_dev_cache.json")
    try:
        with open(catalog_path, encoding="utf-8") as f:
            catalog = json.load(f)
        env_vars = (catalog.get(provider_id) or {}).get("env") or []
        return env_vars[0] if env_vars else ""
    except (OSError, ValueError):
        return ""


async def discover(cli: str) -> dict:
    """返回 {kind, current: {...}, providers: [...], models: [...]}。"""
    kind = detect_kind(cli)
    if kind in _cache and time.time() - _cache[kind][0] < CACHE_TTL:
        return _cache[kind][1]
    try:
        if kind == "kimi":
            result = await _discover_kimi()
        elif kind == "hermes":
            result = await _discover_hermes()
        elif kind == "opencode":
            result = await _discover_opencode()
        else:
            result = {"kind": kind, "current": {}, "providers": [], "models": []}
    except Exception as e:
        result = {"kind": kind, "current": {}, "providers": [], "models": [],
                  "error": str(e)}
    result["kind"] = kind
    _cache[kind] = (time.time(), result)
    return result


async def _discover_kimi() -> dict:
    raw = await _run(["kimi", "provider", "list", "--json"])
    data = json.loads(raw)
    providers = []
    for pid, p in (data.get("providers") or {}).items():
        providers.append({
            "id": pid,
            "base_url": p.get("baseUrl", ""),
            "has_credential": bool(p.get("apiKey")) or bool(p.get("oauth")),
            "key_hint": mask_key(p.get("apiKey", "")) or ("OAuth 托管" if p.get("oauth") else ""),
        })
    models = []
    for alias, m in (data.get("models") or {}).items():
        models.append({"id": alias, "provider": m.get("provider", ""),
                       "label": m.get("displayName", alias)})
    return {"kind": "kimi", "current": {}, "providers": providers, "models": models}


async def _discover_hermes() -> dict:
    providers, models = [], []
    raw = await _run(["hermes", "config", "get", "providers"])
    current_pid = None
    for line in raw.splitlines():
        m = re.match(r"^(\S[^:]*):\s*$", line)          # 顶级 key = provider id
        if m:
            current_pid = m.group(1).strip()
            providers.append({"id": current_pid, "base_url": "",
                              "has_credential": False, "key_hint": ""})
        else:
            m2 = re.match(r"^\s+api:\s*(\S+)", line)
            if m2 and providers:
                providers[-1]["base_url"] = m2.group(1)
            mk = re.match(r"^\s+api_key:\s*(\S+)", line)
            if mk and providers:
                providers[-1]["has_credential"] = True
                providers[-1]["key_hint"] = mask_key(mk.group(1))
            m3 = re.match(r"^\s{4}(\S+):\s*$", line)     # models 下的模型 id
            if m3 and current_pid and "models" not in m3.group(1):
                models.append({"id": m3.group(1), "provider": current_pid,
                               "label": m3.group(1)})
    current = {}
    try:
        raw2 = await _run(["hermes", "config", "get", "model"])
        md = re.search(r"default:\s*(\S+)", raw2)
        mp = re.search(r"provider:\s*(\S+)", raw2)
        if md:
            current["model"] = md.group(1)
        if mp:
            current["provider"] = mp.group(1).split(":", 1)[-1]
    except Exception:
        pass

    # 合并 models.dev 目录（hermes 选择器用的完整供应商库，本地缓存）
    import os
    catalog_path = os.path.expanduser(
        r"~\AppData\Local\hermes\models_dev_cache.json")
    known_providers = {p["id"] for p in providers}
    try:
        with open(catalog_path, encoding="utf-8") as f:
            catalog = json.load(f)
        for pid, entry in catalog.items():
            if pid in known_providers:
                continue
            env_vars = entry.get("env") or []
            providers.append({
                "id": pid,
                "base_url": entry.get("api", ""),
                "has_credential": False, "key_hint": "",
                "env_key": env_vars[0] if env_vars else "",
                "label": entry.get("name", pid),
            })
            for mid in (entry.get("models") or {}):
                models.append({"id": mid, "provider": pid, "label": mid})
    except (OSError, ValueError):
        pass
    providers.sort(key=lambda p: (not p["has_credential"], p["id"]))
    return {"kind": "hermes", "current": current,
            "providers": providers, "models": models}


async def _discover_opencode() -> dict:
    providers = []
    raw = await _run(["opencode", "providers", "list"])
    for line in raw.splitlines():
        m = re.search(r"●\s+(.+?)\s*(?:api)?$", line)
        if m:
            # 显示名（如 "OpenCode Go"）规范化为 id（opencode-go）
            pid = m.group(1).strip().lower().replace(" ", "-")
            providers.append({"id": pid, "base_url": "",
                              "has_credential": True, "key_hint": ""})
    # auth.json 里的密钥做脱敏提示，opencode.json 里的端点一并展示
    for p in providers:
        cred = opencode_credential(p["id"])
        if cred["key"]:
            p["key_hint"] = mask_key(cred["key"])
        if cred["base_url"]:
            p["base_url"] = cred["base_url"]
    models = []
    raw2 = await _run(["opencode", "models"])
    for line in raw2.splitlines():
        line = line.strip()
        if "/" in line and " " not in line:
            pid = line.split("/", 1)[0]
            models.append({"id": line, "provider": pid, "label": line})
    return {"kind": "opencode", "current": {},
            "providers": providers, "models": models}
