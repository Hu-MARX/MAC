"""Fake master agent for e2e tests — scripted decisions from the snapshot.

Usage: python fake_master.py --prompt "<master tick prompt>"
Parses the embedded snapshot JSON and emits a deterministic action sequence:
no runs -> plan + dispatch executor; executor done -> dispatch reviewer;
review FAIL -> followup executor(修复); executor re-done -> reviewer again;
review PASS -> finish.
"""
import argparse
import json
import re
import sys


def extract_snapshot(prompt: str) -> dict:
    blocks = re.findall(r"```json\s*(\{.*?\})\s*```", prompt, re.S)
    # last json block in the prompt is the snapshot
    return json.loads(blocks[-1])


def emit(actions: list) -> None:
    print("fake master thinking...")
    print("```json")
    print(json.dumps({"actions": actions}, ensure_ascii=False))
    print("```")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--prompt", default="")
    args = ap.parse_args()

    if "无法解析" in args.prompt:  # correction prompt path
        emit([{"action": "note", "text": "收到纠正"}])
        return 0

    snap = extract_snapshot(args.prompt)
    runs = snap.get("runs", [])
    execs = [r for r in runs if r["role"] == "executor"]
    revs = [r for r in runs if r["role"] == "reviewer"]

    if not runs:
        emit([
            {"action": "update_plan", "text": "# 计划\n1. 执行\n2. 审查\n3. 完成"},
            {"action": "dispatch", "role": "executor",
             "title": "实现功能", "prompt": "请实现功能并写入 output.txt"},
        ])
        return 0

    last_exec = execs[-1] if execs else None
    last_rev = revs[-1] if revs else None

    if last_exec and last_exec["status"] != "done":
        emit([{"action": "note", "text": "执行仍在进行，等待"}])
    elif last_exec and (not last_rev or last_exec["created_at"] > last_rev["created_at"]):
        emit([{"action": "dispatch", "role": "reviewer",
               "title": "审查实现", "prompt": "请审查 output.txt 的质量"}])
    elif last_rev and last_rev["status"] != "done":
        emit([{"action": "note", "text": "审查仍在进行，等待"}])
    elif last_rev and "FAIL" in (last_rev.get("result") or ""):
        emit([
            {"action": "note", "text": "审查未通过，要求执行 agent 修复"},
            {"action": "followup", "run_id": last_exec["run_id"],
             "message": "审查未通过，请修复问题"},
        ])
    else:
        emit([{"action": "finish", "summary": "审查通过，目标完成"}])
    return 0


if __name__ == "__main__":
    sys.exit(main())
