"""Deterministic CLI used to exercise the public structured REST workflow."""
import argparse
import json
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--role", required=True)
    parser.add_argument("--prompt", default="")
    parser.add_argument("--usage", default="")
    args = parser.parse_args()
    if args.usage:
        Path(args.usage).write_text(json.dumps({
            "input_tokens": 1200,
            "output_tokens": 300,
            "cache_read_tokens": 700,
            "cache_write_tokens": 20,
            "reasoning_tokens": 30,
            "total_tokens": 2220,
            "api_calls": 3,
            "model": "fake-observed-model",
            "estimated_cost_usd": 0.012,
        }), encoding="utf-8")

    if args.role == "master":
        print(json.dumps({
            "summary": "实现并独立审查边界安全的加法函数",
            "complexity": "risky",
            "steps": [
                {
                    "title": "实现安全加法",
                    "description": "创建 result.py 和 test_result.py",
                    "role": "executor",
                    "risk": "important",
                    "model_profile_id": "fake-code-profile",
                    "selection_reason": "测试显式模型路由",
                    "acceptance_criteria": [
                        {"type": "file_exists", "path": "result.py"},
                        {"type": "git_diff_scope"},
                    ],
                    "allowed_paths": ["result.py", "test_result.py"],
                    "verification_commands": [
                        ["python", "-m pytest -q"],
                    ],
                },
                {
                    "title": "独立审查",
                    "description": "审查实现与测试",
                    "role": "reviewer",
                    "risk": "safe",
                },
            ],
        }, ensure_ascii=False))
    elif args.role == "executor":
        Path("result.py").write_text(
            "def safe_add(a, b):\n"
            "    if not isinstance(a, int) or not isinstance(b, int):\n"
            "        raise TypeError('integers required')\n"
            "    return a + b\n",
            encoding="utf-8")
        Path("test_result.py").write_text(
            "import pytest\n"
            "from result import safe_add\n\n"
            "def test_adds_integers():\n"
            "    assert safe_add(2, 3) == 5\n\n"
            "def test_rejects_non_integers():\n"
            "    with pytest.raises(TypeError):\n"
            "        safe_add('2', 3)\n",
            encoding="utf-8")
        print("implementation complete")
    else:
        print("MAC_REVIEW: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
