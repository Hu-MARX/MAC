"""把 mac-orchestrator MCP server 注册进本机 kimi/hermes/opencode 的配置。

设计原则（面向开源分发）：
- 幂等：已注册且内容一致则跳过
- 安全：首次修改前自动备份为 <原文件>.mac-bak
- 可关闭：设置环境变量 MAC_DISABLE_MCP_SETUP=1 则完全不碰任何配置
- 可逆：卸载 = 删除配置中的 mac-orchestrator 条目（或从备份恢复）
"""
import json
import os
import shutil
import sys
from pathlib import Path

SERVER_NAME = "mac-orchestrator"
MAC_ROOT = Path(__file__).resolve().parent.parent.parent


def _server_entry() -> dict:
    return {
        "command": sys.executable,
        "args": ["-m", "mac.mcp_server"],
        "env": {
            "MAC_API_URL": os.environ.get("MAC_API_URL", "http://127.0.0.1:8420"),
            # CLI 可能从任意 cwd 拉起 server，必须显式给出包路径
            "PYTHONPATH": str(MAC_ROOT),
        },
    }


def _backup(path: Path) -> None:
    bak = path.with_suffix(path.suffix + ".mac-bak")
    if path.exists() and not bak.exists():
        shutil.copy2(path, bak)


def register_kimi() -> str:
    path = Path.home() / ".kimi-code" / "mcp.json"
    if not path.exists():
        return "kimi: mcp.json 不存在，跳过"
    data = json.loads(path.read_text(encoding="utf-8"))
    servers = data.setdefault("mcpServers", {})
    if servers.get(SERVER_NAME) == _server_entry():
        return "kimi: 已注册"
    _backup(path)
    servers[SERVER_NAME] = _server_entry()
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return "kimi: 注册完成"


def register_hermes() -> str:
    import yaml
    path = Path.home() / "AppData" / "Local" / "hermes" / "config.yaml"
    if not path.exists():
        return "hermes: config.yaml 不存在，跳过"
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    mcp = data.setdefault("mcp_servers", {})
    entry = _server_entry()
    changed = False
    # 清理早期版本误写入 mcp: 键的条目
    stray = data.get("mcp") or {}
    if isinstance(stray, dict) and SERVER_NAME in stray:
        stray.pop(SERVER_NAME, None)
        if not stray:
            data.pop("mcp", None)
        changed = True
    if mcp.get(SERVER_NAME) != entry:
        mcp[SERVER_NAME] = entry
        changed = True
    if not changed:
        return "hermes: 已注册"
    _backup(path)
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
                    encoding="utf-8")
    return "hermes: 注册完成"


def register_opencode() -> str:
    path = Path.home() / ".config" / "opencode" / "opencode.json"
    if not path.exists():
        return "opencode: opencode.json 不存在，跳过"
    data = json.loads(path.read_text(encoding="utf-8"))
    mcp = data.setdefault("mcp", {})
    entry = {"type": "local",
             "command": [_server_entry()["command"], *_server_entry()["args"]],
             "enabled": True,
             "environment": _server_entry()["env"]}
    if mcp.get(SERVER_NAME) == entry:
        return "opencode: 已注册"
    _backup(path)
    mcp[SERVER_NAME] = entry
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return "opencode: 注册完成"


def ensure_registered() -> list[str]:
    """启动时调用；返回每个 CLI 的注册结果描述。"""
    if os.environ.get("MAC_DISABLE_MCP_SETUP") == "1":
        return ["MCP 自动注册已禁用（MAC_DISABLE_MCP_SETUP=1），master 将使用 JSON 模式"]
    results = []
    for fn in (register_kimi, register_hermes, register_opencode):
        try:
            results.append(fn())
        except Exception as e:
            results.append(f"{fn.__name__}: 注册失败（{e}），master 将回退 JSON 模式")
    return results
