"""CLI agent adapter: argv templating and output cleanup."""
from dataclasses import dataclass
import json
import re
import shutil
import sys

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]|\x1b\].*?\x07|\r")


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text)


# ---------- CLI 类型识别与结构化配置翻译 ----------

def detect_kind(cli: str) -> str:
    """从 CLI 命令名推断受支持的 agent 类型。"""
    name = cli.replace("\\", "/").rsplit("/", 1)[-1].lower()
    for kind in ("codex", "kimi", "hermes", "opencode"):
        if name.startswith(kind):
            return kind
    return "custom"


# opencode 供应商 -> API key 环境变量名的常见映射
_OPENCODE_KEY_ENV = {
    "openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY",
    "google": "GEMINI_API_KEY", "gemini": "GEMINI_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY", "moonshot": "MOONSHOT_API_KEY",
    "kimi": "MOONSHOT_API_KEY", "xai": "XAI_API_KEY",
    "groq": "GROQ_API_KEY", "mistral": "MISTRAL_API_KEY",
    "openrouter": "OPENROUTER_API_KEY", "zai": "ZAI_API_KEY",
    "glm": "ZAI_API_KEY", "volcengine": "ARK_API_KEY",
    "ark": "ARK_API_KEY", "doubao": "ARK_API_KEY",
    "kimi-code": "KIMI_API_KEY", "opencode-go": "OPENCODE_API_KEY",
    "opencode": "OPENCODE_API_KEY",
}


def opencode_credential(provider_id: str, home=None) -> dict:
    """读取 opencode 本地已保存的凭证（auth.json）和端点（opencode.json）。

    返回 {"key": str, "base_url": str}，找不到则为空字符串。
    """
    import json as _j
    import os as _os
    from pathlib import Path as _P
    key, base_url = "", ""
    norm = provider_id.lower().replace(" ", "-")
    home_path = _P(home) if home is not None else _P.home()
    auth_path = home_path / ".local" / "share" / "opencode" / "auth.json"
    try:
        with open(auth_path, encoding="utf-8") as f:
            auth = _j.load(f)
        for pid, cred in auth.items():
            if isinstance(cred, dict) and pid.lower().replace(" ", "-") == norm:
                key = cred.get("key") or cred.get("apiKey") or ""
                base_url = (
                    cred.get("base_url") or cred.get("baseURL") or
                    cred.get("url") or "")
    except (OSError, ValueError):
        pass
    for cfg_path in (
        home_path / ".config" / "opencode" / "opencode.json",
        home_path / ".local" / "share" / "opencode" / "opencode.json",
    ):
        try:
            with open(cfg_path, encoding="utf-8") as f:
                cfg = _j.load(f)
            prov = (cfg.get("provider") or {}).get(norm)
            if prov:
                opts = prov.get("options") or {}
                base_url = (
                    opts.get("baseURL") or opts.get("base_url") or
                    prov.get("baseURL") or prov.get("base_url") or base_url)
                break
        except (OSError, ValueError):
            continue
    return {"key": key, "base_url": base_url}


def apply_structured_config(agent: dict, argv: list[str], env: dict) -> list[str]:
    """把 agent 的 provider/model/api_key/base_url/effort 翻译成 CLI 参数或环境变量。

    kimi 走 KIMI_MODEL_* 环境变量（官方通道，无需改 config.toml）；
    hermes 走 -m/--provider 参数 + 标准 OPENAI_* 环境变量；
    opencode 走 -m provider/model + --variant + 供应商环境变量。
    """
    kind = detect_kind(agent["cli"])
    provider = (agent.get("provider") or "").strip()
    model = (agent.get("model") or "").strip()
    api_key = (agent.get("api_key") or "").strip()
    base_url = (agent.get("base_url") or "").strip()
    effort = (agent.get("effort") or "").strip()

    if kind == "codex":
        options = []
        if model:
            options += ["-m", model]
        if effort:
            options += ["-c", f'model_reasoning_effort="{effort}"']
        if env.get("MAC_RUN_MCP_TOKEN"):
            python = json.dumps(sys.executable)
            args = json.dumps(["-m", "mac.task_gateway"])
            options += [
                "-c", f"mcp_servers.mac-task-gateway.command={python}",
                "-c", f"mcp_servers.mac-task-gateway.args={args}",
            ]
        insert_at = len(argv) - 1 if argv and argv[-1] == "-" else len(argv)
        argv[insert_at:insert_at] = options
    elif kind == "kimi":
        if model and api_key:
            # 自带 Key 的自定义端点：KIMI_MODEL_* 合成临时 provider
            env["KIMI_MODEL_NAME"] = model
            env["KIMI_MODEL_API_KEY"] = api_key
            if provider:
                env["KIMI_MODEL_PROVIDER_TYPE"] = provider
            if base_url:
                env["KIMI_MODEL_BASE_URL"] = base_url
        elif model:
            # 无 Key：用 -m 选择 config.toml 里已有的模型别名（含 OAuth 托管服务）
            argv += ["-m", model]
        if effort:
            env["KIMI_MODEL_THINKING_EFFORT"] = effort
    elif kind == "hermes":
        if model:
            argv += ["-m", model]
            if provider:  # hermes: --provider 必须与 -m 成对出现
                argv += ["--provider", provider]
        if api_key:
            env["OPENAI_API_KEY"] = api_key
        if base_url:
            env["OPENAI_BASE_URL"] = base_url
    elif kind == "opencode":
        if model:
            full = f"{provider}/{model}" if provider and "/" not in model else model
            argv += ["-m", full]
        if effort:
            argv += ["--variant", effort]
        if provider:
            key_env = _OPENCODE_KEY_ENV.get(provider.lower(),
                                            f"{provider.upper()}_API_KEY")
            if api_key:
                env[key_env] = api_key
                if base_url:
                    env[f"{provider.upper()}_BASE_URL"] = base_url
            else:
                # 用户未填 Key：回退到 opencode 本地已保存的凭证/端点
                cred = opencode_credential(provider)
                if cred["key"]:
                    env[key_env] = cred["key"]
                url = base_url or cred["base_url"]
                if url:
                    env[f"{provider.upper()}_BASE_URL"] = url
    else:  # custom：只注入通用环境变量，不动参数
        if api_key:
            env["OPENAI_API_KEY"] = api_key
        if base_url:
            env["OPENAI_BASE_URL"] = base_url
    return argv


def resolve_executable(argv: list[str]) -> list[str]:
    """Windows CreateProcess 不认无扩展名命令，也无法直接执行 .cmd/.bat。"""
    resolved = shutil.which(argv[0])
    if resolved:
        argv = [resolved, *argv[1:]]
        if resolved.lower().endswith((".cmd", ".bat")):
            argv = ["cmd.exe", "/c", *argv]
        elif resolved.lower().endswith(".ps1"):
            powershell = (
                shutil.which("pwsh") or shutil.which("powershell.exe")
                or "powershell.exe")
            argv = [
                powershell, "-NoProfile", "-ExecutionPolicy", "Bypass",
                "-File", *argv,
            ]
    return argv


def build_argv(agent: dict, prompt: str, workspace: str,
               usage_path: str = "", env: dict | None = None) -> list[str]:
    argv = [agent["cli"]]
    for part in agent["args"]:
        argv.append(part.replace("{prompt}", prompt)
                      .replace("{workspace}", workspace)
                      .replace("{usage}", usage_path))
    # 结构化字段（provider/model/api_key/base_url/effort）按 CLI 类型翻译
    argv = apply_structured_config(agent, argv, env if env is not None else {})
    return resolve_executable(argv)


def tail_lines(text: str, n: int) -> str:
    lines = text.splitlines()
    return "\n".join(lines[-n:])


def cap_text(text: str, max_chars: int = 20000) -> str:
    if len(text) <= max_chars:
        return text
    return text[: max_chars // 2] + "\n...[truncated]...\n" + text[-max_chars // 2 :]


# ---------- token usage / result extraction ----------

import json as _json
from pathlib import Path as _Path


def estimate_usage(text: str) -> dict:
    return {"input": 0, "output": 0, "total": max(1, len(text) // 4),
            "cache_read": 0, "cache_write": 0, "reasoning": 0,
            "api_calls": 0,
            "estimated": True, "model": "", "cost": None}


def parse_run_output(agent: dict, log_text: str, usage_path: str = ""):
    """Return (result_text, usage_dict) for a finished run."""
    fmt = agent.get("format") or ""
    if fmt == "hermes":
        return _parse_hermes(log_text, usage_path)
    if fmt == "opencode":
        return _parse_opencode(log_text)
    if fmt == "codex":
        return _parse_codex(log_text)
    return cap_text(log_text), estimate_usage(log_text)


def _parse_hermes(log_text: str, usage_path: str):
    usage = None
    if usage_path and _Path(usage_path).exists():
        try:
            d = _json.loads(_Path(usage_path).read_text(encoding="utf-8"))
            usage = {
                "input": d.get("input_tokens", 0),
                "output": d.get("output_tokens", 0),
                "total": d.get("total_tokens", 0),
                "cache_read": d.get("cache_read_tokens", 0),
                "cache_write": d.get("cache_write_tokens", 0),
                "reasoning": d.get("reasoning_tokens", 0),
                "api_calls": d.get("api_calls", 0),
                "estimated": False,
                "model": d.get("model", ""),
                "cost": d.get("estimated_cost_usd"),
            }
        except (ValueError, OSError):
            pass
    result = cap_text(log_text)
    return result, usage or estimate_usage(log_text)


def _parse_opencode(log_text: str):
    texts, tin, tout, ttot, cost = [], 0, 0, 0, 0.0
    for line in log_text.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = _json.loads(line)
        except ValueError:
            continue
        part = ev.get("part") or {}
        if ev.get("type") == "text" and part.get("text"):
            texts.append(part["text"])
        elif ev.get("type") == "step_finish":
            tk = part.get("tokens") or {}
            tin += tk.get("input", 0)
            tout += tk.get("output", 0)
            ttot += tk.get("total", 0)
            cost += part.get("cost") or ev.get("cost") or 0
    result = cap_text("\n".join(texts)) if texts else cap_text(log_text)
    if ttot:
        return result, {"input": tin, "output": tout, "total": ttot,
                        "cache_read": 0, "cache_write": 0, "reasoning": 0,
                        "estimated": False, "model": "", "cost": cost}
    return result, estimate_usage(log_text)


def _parse_codex(log_text: str):
    messages, tin, tout = [], 0, 0
    for line in log_text.splitlines():
        try:
            event = _json.loads(line)
        except ValueError:
            continue
        item = event.get("item") or {}
        if (event.get("type") == "item.completed"
                and item.get("type") == "agent_message"
                and item.get("text")):
            messages.append(item["text"])
        usage = event.get("usage") or {}
        tin += usage.get("input_tokens", 0)
        tout += usage.get("output_tokens", 0)
    result = cap_text("\n".join(messages)) if messages else cap_text(log_text)
    total = tin + tout
    if total:
        return result, {
            "input": tin, "output": tout, "total": total,
            "cache_read": 0, "cache_write": 0, "reasoning": 0,
            "estimated": False, "model": "", "cost": None,
        }
    return result, estimate_usage(log_text)


# ---------- unified adapter interface ----------

@dataclass(frozen=True)
class ProbeResult:
    kind: str
    available: bool
    executable: str
    controlled_mcp: bool
    detail: str = ""


class AgentAdapter:
    """Stable interface used by the dispatcher and future task isolation.

    Existing functional helpers remain available during the migration.  This
    interface lets each CLI evolve independently without spreading kind checks
    across the orchestrator.
    """

    kind = "custom"
    controlled_mcp = False

    def probe(self, agent: dict) -> ProbeResult:
        executable = shutil.which(agent["cli"]) or ""
        return ProbeResult(
            kind=self.kind,
            available=bool(executable),
            executable=executable,
            controlled_mcp=self.controlled_mcp,
            detail="" if executable else f"CLI 不在 PATH 中：{agent['cli']}",
        )

    def validate_config(self, agent: dict) -> list[str]:
        errors = []
        if not agent.get("cli"):
            errors.append("缺少 CLI 命令")
        if not isinstance(agent.get("args", []), list):
            errors.append("args 必须是数组")
        return errors

    def build_command(self, agent: dict, prompt: str, workspace: str,
                      usage_path: str, env: dict) -> list[str]:
        return build_argv(agent, prompt, workspace, usage_path, env)

    def parse_output(self, agent: dict, log_text: str,
                     usage_path: str = ""):
        return parse_run_output(agent, log_text, usage_path)

    def classify_error(self, exit_code: int | None, output: str) -> str:
        text = output.lower()
        if any(x in text for x in ("rate limit", "too many requests", "429")):
            return "rate_limited"
        if any(x in text for x in ("quota", "insufficient credit", "额度")):
            return "quota_exhausted"
        if any(x in text for x in ("unauthorized", "invalid api key", "401")):
            return "authentication"
        if any(x in text for x in ("model not found", "model unavailable")):
            return "model_unavailable"
        if any(x in text for x in (
                "connection error", "connection_error", "connect eacces",
                "network is unreachable", "failed to fetch")):
            return "connection_failed"
        if exit_code is None:
            return "launch_failed"
        return "agent_failed"


class CodexAdapter(AgentAdapter):
    kind = "codex"
    controlled_mcp = True


class KimiAdapter(AgentAdapter):
    kind = "kimi"
    controlled_mcp = True


class HermesAdapter(AgentAdapter):
    kind = "hermes"
    controlled_mcp = True


class OpenCodeAdapter(AgentAdapter):
    kind = "opencode"
    controlled_mcp = True


class GenericAdapter(AgentAdapter):
    pass


_ADAPTERS = {
    "codex": CodexAdapter(),
    "kimi": KimiAdapter(),
    "hermes": HermesAdapter(),
    "opencode": OpenCodeAdapter(),
    "custom": GenericAdapter(),
}


def get_adapter(agent_or_cli: dict | str) -> AgentAdapter:
    cli = agent_or_cli["cli"] if isinstance(agent_or_cli, dict) else agent_or_cli
    return _ADAPTERS[detect_kind(cli)]
