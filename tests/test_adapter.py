import json

from mac.agents import adapter

OPENCODE_LOG = """\
{"type":"step_start","part":{"type":"step-start"}}
{"type":"text","part":{"type":"text","text":"审查结论：通过"}}
{"type":"step_finish","part":{"tokens":{"total":100,"input":80,"output":20},"cost":0.001}}
{"type":"step_finish","part":{"tokens":{"total":50,"input":40,"output":10},"cost":0.002}}
"""


def test_opencode_parsing():
    result, usage = adapter.parse_run_output({"format": "opencode"}, OPENCODE_LOG)
    assert result == "审查结论：通过"
    assert usage["total"] == 150 and usage["input"] == 120 and usage["output"] == 30
    assert usage["estimated"] is False
    assert abs(usage["cost"] - 0.003) < 1e-9


def test_hermes_parsing(tmp_path):
    usage_file = tmp_path / "u.json"
    usage_file.write_text(json.dumps({
        "input_tokens": 5646, "output_tokens": 3, "total_tokens": 16209,
        "model": "glm-5-2", "estimated_cost_usd": 0.0,
    }), encoding="utf-8")
    result, usage = adapter.parse_run_output(
        {"format": "hermes"}, "任务完成", str(usage_file))
    assert result == "任务完成"
    assert usage["total"] == 16209 and usage["model"] == "glm-5-2"
    assert usage["estimated"] is False


def test_estimate_fallback():
    result, usage = adapter.parse_run_output({"format": ""}, "x" * 400)
    assert usage["estimated"] is True and usage["total"] == 100


def test_build_argv_cmd_wrapping(monkeypatch):
    monkeypatch.setattr(adapter.shutil, "which",
                        lambda c: "C:\\tools\\opencode.cmd" if c == "opencode" else None)
    argv = adapter.build_argv({"cli": "opencode", "args": ["run", "{prompt}"]},
                              "hi", "C:\\ws", "C:\\ws\\u.json")
    assert argv[:2] == ["cmd.exe", "/c"]
    assert argv[2].endswith("opencode.cmd") and argv[3:] == ["run", "hi"]


def test_structured_kimi():
    agent = {"cli": "kimi", "args": ["-p", "{prompt}"], "provider": "kimi",
             "model": "kimi-for-coding", "api_key": "sk-x", "base_url": "",
             "effort": "high"}
    env = {}
    argv = adapter.build_argv(agent, "hi", "C:\ws", "", env)
    assert env["KIMI_MODEL_NAME"] == "kimi-for-coding"
    assert env["KIMI_MODEL_API_KEY"] == "sk-x"
    assert env["KIMI_MODEL_THINKING_EFFORT"] == "high"
    assert "-m" not in argv  # 有 Key 时走 env 合成 provider


def test_kimi_model_without_key_uses_flag():
    agent = {"cli": "kimi", "args": ["-p", "{prompt}"], "provider": "",
             "model": "kimi-code/k3", "api_key": "", "base_url": "", "effort": "max"}
    env = {}
    argv = adapter.build_argv(agent, "hi", "C:\ws", "", env)
    assert argv[-2:] == ["-m", "kimi-code/k3"]
    assert "KIMI_MODEL_NAME" not in env
    assert env["KIMI_MODEL_THINKING_EFFORT"] == "max"


def test_structured_hermes():
    agent = {"cli": "hermes", "args": ["-z", "{prompt}"], "provider": "volcark-plan",
             "model": "glm-4.5-air", "api_key": "sk-y", "base_url": "", "effort": ""}
    env = {}
    argv = adapter.build_argv(agent, "hi", "C:\ws", "", env)
    assert argv[-4:] == ["-m", "glm-4.5-air", "--provider", "volcark-plan"]
    assert env["OPENAI_API_KEY"] == "sk-y"


def test_structured_opencode():
    agent = {"cli": "opencode", "args": ["run", "{prompt}"], "provider": "openai",
             "model": "gpt-5", "api_key": "sk-z", "base_url": "", "effort": "high"}
    env = {}
    argv = adapter.build_argv(agent, "hi", "C:\ws", "", env)
    assert argv[-4:] == ["-m", "openai/gpt-5", "--variant", "high"]
    assert env["OPENAI_API_KEY"] == "sk-z"


def test_structured_empty_is_noop():
    agent = {"cli": "kimi", "args": ["-p", "{prompt}"], "provider": "",
             "model": "", "api_key": "", "base_url": "", "effort": ""}
    env = {}
    argv = adapter.build_argv(agent, "hi", "C:\ws", "", env)
    assert "KIMI_MODEL_NAME" not in env


def test_opencode_fallback_to_local_credential():
    # 不传 key 时应回退到本机 auth.json 里 deepseek 的凭证
    agent = {"cli": "opencode", "args": ["run", "{prompt}"], "provider": "deepseek",
             "model": "deepseek-chat", "api_key": "", "base_url": "", "effort": ""}
    env = {}
    argv = adapter.build_argv(agent, "hi", "C:\ws", "", env)
    assert argv[-2:] == ["-m", "deepseek/deepseek-chat"]
    assert env.get("DEEPSEEK_API_KEY", "").startswith("sk-")  # 来自 auth.json


def test_opencode_credential_reader():
    cred = adapter.opencode_credential("kimi-code")
    assert cred["key"].startswith("sk-")
    assert "kimi.com" in cred["base_url"]
