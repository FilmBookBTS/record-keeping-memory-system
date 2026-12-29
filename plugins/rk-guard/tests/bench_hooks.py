#!/usr/bin/env python3
"""Measure rk-guard hook latency per event (Codex RK-068): median and p95 over N timed runs after a warm-up.

Usage: python3 -I tests/bench_hooks.py [--runs 30] [--json]

Each run starts hooks/rk_start.sh with a synthetic event, as Claude Code does, in a throwaway records folder with a
private state directory. That runs the hook with the python3 on the PATH. The numbers include Python start-up and depend
on the machine; report them with the machine they came from. Standard library only.
"""
from __future__ import annotations

import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

START = Path(__file__).resolve().parent.parent / "hooks" / "rk_start.sh"


def events(repo: Path) -> dict:
    return {
        "PreToolUse Read (ordinary file)": {"hook_event_name": "PreToolUse", "tool_name": "Read",
                                            "tool_input": {"file_path": str(repo / "README.md")}},
        "PostToolUse Read (ordinary file)": {"hook_event_name": "PostToolUse", "tool_name": "Read",
                                             "tool_input": {"file_path": str(repo / "README.md")},
                                             "tool_response": {"type": "text", "file": {"content": "x"}}},
        "PostToolUse Read (records file)": {"hook_event_name": "PostToolUse", "tool_name": "Read",
                                            "tool_input": {"file_path": str(repo / "records" / "STATE.md")},
                                            "tool_response": {"type": "text", "file": {"content": "x"}}},
        "PreToolUse Bash (only reads)": {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                                         "tool_input": {"command": "git status --short && ls records | head -5"}},
        "SessionStart (fresh)": {"hook_event_name": "SessionStart", "source": "startup"},
        "PreToolUse WebFetch (not handled)": {"hook_event_name": "PreToolUse", "tool_name": "WebFetch",
                                              "tool_input": {"url": "https://example.invalid"}},
    }


def pct(values: list, p: float) -> float:
    s = sorted(values)
    k = max(0, min(len(s) - 1, int(round(p / 100.0 * len(s) + 0.5)) - 1))
    return s[k]


def measure(runs: int = 30) -> dict:
    tmp = Path(tempfile.mkdtemp(prefix="rk_bench_"))
    try:
        repo = tmp / "repo"
        (repo / "records").mkdir(parents=True)
        (repo / "records" / "STATE.md").write_text("# STATE\n\n## DONE\n", encoding="utf-8")
        (repo / "README.md").write_text("x\n", encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if not k.startswith("RK_") and k != "CLAUDE_CODE_REMOTE"}
        env["RK_STATE_DIR"] = str(tmp / "state")
        out = {}
        for name, ev in events(repo).items():
            ev = dict(ev, session_id="bench", cwd=str(repo))
            data = json.dumps(ev)
            times = []
            for i in range(runs + 3):
                t0 = time.perf_counter()
                subprocess.run(["sh", str(START), ev["hook_event_name"]], input=data, capture_output=True, text=True,
                               cwd=str(repo), env=env, timeout=30, check=True)
                if i >= 3:  # warm-up runs are not counted
                    times.append((time.perf_counter() - t0) * 1000.0)
            out[name] = {"median_ms": round(statistics.median(times), 1), "p95_ms": round(pct(times, 95), 1),
                         "runs": runs}
        return {"python": platform.python_version(), "platform": platform.platform(), "events": out}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    runs = 30
    if "--runs" in sys.argv:
        runs = int(sys.argv[sys.argv.index("--runs") + 1])
    res = measure(runs)
    if "--json" in sys.argv:
        print(json.dumps(res, indent=2))
        return 0
    print(f"rk-guard hook latency, {runs} runs per event after 3 warm-up runs, Python {res['python']}, "
          f"{res['platform']}")
    for name, r in res["events"].items():
        print(f"  {name:36s} median {r['median_ms']:7.1f} ms   p95 {r['p95_ms']:7.1f} ms")
    return 0


if __name__ == "__main__":
    sys.exit(main())
