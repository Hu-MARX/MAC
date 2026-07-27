import json
import io
import sys

from mac import cli


def test_cli_main_forces_utf8_for_unicode_results(monkeypatch):
    buffer = io.BytesIO()
    stdout = io.TextIOWrapper(buffer, encoding="ascii", errors="strict")
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(cli, "execute", lambda _args: {"review": "✓ 通过"})

    assert cli.main(["models"]) == 0
    stdout.flush()
    assert "✓ 通过" in buffer.getvalue().decode("utf-8")


def test_create_command_uses_safe_structured_defaults(monkeypatch):
    captured = {}

    def fake_request(base_url, method, path, body=None):
        captured.update(
            base_url=base_url, method=method, path=path, body=body)
        return {"id": "goal_test"}

    monkeypatch.setattr(cli, "request", fake_request)
    args = cli.build_parser().parse_args(["create", "demo", "--project", "."])

    assert cli.execute(args) == {"id": "goal_test"}
    assert captured["path"] == "/api/v2/goals"
    assert captured["body"]["mode"] == "cautious"
    assert captured["body"]["cost_profile"] == "balanced"
    assert captured["body"]["workspace_mode"] == "auto"


def test_plan_command_reads_utf8_json(tmp_path, monkeypatch):
    plan_file = tmp_path / "plan.json"
    plan_file.write_text(json.dumps({
        "summary": "计划",
        "steps": [{"title": "验证"}],
    }, ensure_ascii=False), encoding="utf-8")
    captured = {}

    def fake_request(_base_url, method, path, body=None):
        captured.update(method=method, path=path, body=body)
        return {"ok": True}

    monkeypatch.setattr(cli, "request", fake_request)
    args = cli.build_parser().parse_args(
        ["plan", "goal_1", str(plan_file)])

    assert cli.execute(args) == {"ok": True}
    assert captured["body"]["summary"] == "计划"
    assert captured["body"]["steps"][0]["title"] == "验证"


def test_models_command_lists_routable_profiles(monkeypatch):
    captured = {}

    def fake_request(_base_url, method, path, body=None):
        captured.update(method=method, path=path, body=body)
        return []

    monkeypatch.setattr(cli, "request", fake_request)
    args = cli.build_parser().parse_args(["models"])
    assert cli.execute(args) == []
    assert captured["path"] == "/api/model-profiles"


def test_model_probe_command(monkeypatch):
    captured = {}

    def fake_request(_base_url, method, path, body=None):
        captured.update(method=method, path=path, body=body)
        return {"ok": True}

    monkeypatch.setattr(cli, "request", fake_request)
    args = cli.build_parser().parse_args(
        ["test-model", "hermes-ark-glm52"])
    assert cli.execute(args) == {"ok": True}
    assert captured["method"] == "POST"
    assert captured["path"].endswith("/hermes-ark-glm52/test")


def test_resume_command_uses_structured_resume_endpoint(monkeypatch):
    captured = {}

    def fake_request(_base_url, method, path, body=None):
        captured.update(method=method, path=path, body=body)
        return {"ok": True}

    monkeypatch.setattr(cli, "request", fake_request)
    args = cli.build_parser().parse_args(["resume", "goal_1"])

    assert cli.execute(args) == {"ok": True}
    assert captured == {
        "method": "POST",
        "path": "/api/v2/goals/goal_1/resume",
        "body": {},
    }


def test_request_budget_command_creates_approval(monkeypatch):
    captured = {}

    def fake_request(_base_url, method, path, body=None):
        captured.update(method=method, path=path, body=body)
        return {"ok": True}

    monkeypatch.setattr(cli, "request", fake_request)
    args = cli.build_parser().parse_args([
        "request-budget", "goal_1",
        "--max-tokens", "200000",
        "--max-runs", "12",
        "--reason", "review needs one bounded retry",
    ])

    assert cli.execute(args) == {"ok": True}
    assert captured == {
        "method": "POST",
        "path": "/api/v2/goals/goal_1/budget/request",
        "body": {
            "max_calls": 12,
            "max_tokens": 200000,
            "reason": "review needs one bounded retry",
        },
    }


def test_budget_command_returns_only_limits_and_usage(monkeypatch):
    def fake_request(_base_url, _method, _path, body=None):
        return {
            "goal": {"id": "goal_1", "max_tokens": 200000, "max_calls": 12},
            "budget": {"tokens": 45000, "calls": 3, "api_calls": 7},
            "runs": [{"id": "should_not_be_repeated"}],
        }

    monkeypatch.setattr(cli, "request", fake_request)
    args = cli.build_parser().parse_args(["budget", "goal_1"])

    assert cli.execute(args) == {
        "goal_id": "goal_1",
        "limits": {"max_tokens": 200000, "max_calls": 12},
        "usage": {"tokens": 45000, "calls": 3, "api_calls": 7},
    }


def test_doctor_command_requests_live_system_status(monkeypatch):
    captured = {}

    def fake_request(_base_url, method, path, body=None):
        captured.update(method=method, path=path, body=body)
        return {"app": {"commit": "abc123"}, "unreal": {
            "connected": True}}

    monkeypatch.setattr(cli, "request", fake_request)
    args = cli.build_parser().parse_args(["doctor"])

    assert cli.execute(args)["unreal"]["connected"] is True
    assert captured == {
        "method": "GET",
        "path": "/api/system/status?live=true",
        "body": None,
    }


def test_update_command_checks_or_applies_release(monkeypatch):
    calls = []

    def fake_request(_base_url, method, path, body=None):
        calls.append((method, path, body))
        return {"update_available": True}

    monkeypatch.setattr(cli, "request", fake_request)

    check = cli.build_parser().parse_args(["update", "--check"])
    assert cli.execute(check) == {"update_available": True}
    apply = cli.build_parser().parse_args(["update"])
    assert cli.execute(apply) == {"update_available": True}
    assert calls == [
        ("GET", "/api/system/update", None),
        ("POST", "/api/system/update", {}),
    ]


def test_update_command_checks_or_applies_release(monkeypatch):
    calls = []

    def fake_request(_base_url, method, path, body=None):
        calls.append((method, path, body))
        return {"update_available": True}

    monkeypatch.setattr(cli, "request", fake_request)

    check = cli.build_parser().parse_args(["update", "--check"])
    assert cli.execute(check) == {"update_available": True}
    apply = cli.build_parser().parse_args(["update"])
    assert cli.execute(apply) == {"update_available": True}
    assert calls == [
        ("GET", "/api/system/update", None),
        ("POST", "/api/system/update", {}),
    ]
