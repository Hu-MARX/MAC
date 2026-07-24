"""Fake executor/reviewer agent for tests — zero tokens.

Usage: python fake_agent.py --role executor --prompt "..."
- executor: writes output.txt ("initial", or "fixed" if prompt mentions 修复)
- reviewer: PASS if output.txt contains "fixed", else FAIL
- sleeper: prints one line then sleeps (for stall/stop tests)
"""
import argparse
import sys
import time
from pathlib import Path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--role", default="executor")
    ap.add_argument("--prompt", default="")
    ap.add_argument("--sleep", type=float, default=0)
    args = ap.parse_args()

    if args.sleep:
        print("starting long silent task", flush=True)
        time.sleep(args.sleep)
        print("woke up", flush=True)
        return 0

    if args.role == "stdin":
        data = sys.stdin.read()
        print(f"STDIN-GOT:{data[:100]}", flush=True)
        return 0

    if args.role == "executor":
        content = "fixed" if "修复" in args.prompt else "initial"
        Path("output.txt").write_text(content, encoding="utf-8")
        for i in range(3):
            print(f"executing step {i + 1}/3", flush=True)
            time.sleep(0.05)
        print(f"executor wrote output.txt ({content})", flush=True)
    elif args.role == "reviewer":
        p = Path("output.txt")
        ok = p.exists() and "fixed" in p.read_text(encoding="utf-8")
        print(f"REVIEW VERDICT: {'PASS' if ok else 'FAIL'}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
