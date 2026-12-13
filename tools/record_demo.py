#!/usr/bin/env python3
"""Record the demo session that the README graphics and the walkthrough page replay (rk-guard 1.0.3).

Usage: python3 -I tools/record_demo.py           write docs/examples/demo-session.txt
       python3 -I tools/record_demo.py --check   exit 1 if the committed file differs from a fresh recording

Builds the synthetic fixture of tools/demo_fixture.py (invented data only: three owner questions in the
`example-store` workstream of the starter template, at a fixed clock), runs the current 1.0.3 starter tools and the
rk-guard hook against it, and writes what they printed. Temporary paths are shown as <tmp>; commit ids, which
depend on the fixed author dates, are shown as <sha>. Nothing is read from the private v1.x archive (Codex RK-060).
"""
import difflib
import json
import os
import re
import subprocess
import sys

sys.dont_write_bytecode = True
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tools"))
from demo_fixture import Fixture  # noqa: E402

OUT = os.path.join(REPO, "docs", "examples", "demo-session.txt")
HOOK = os.path.join(REPO, "plugins", "rk-guard", "hooks", "rk_guard.py")


def hook_reply(text):
    return json.dumps({"hook_event_name": "PreToolUse", "session_id": "demo", "cwd": "<repo>",
                       "tool_name": "mcp__hearthbot__post_message", "tool_input": {"text": text}})


def record():
    fx = Fixture().build()
    py = "python3"
    steps = [
        ("A new chat in the example-store thread is about to ask the owner which payment provider to use. "
         "First it runs the pre-ask check.",
         ["bash", "records/tools/ask_once_check.sh", "--workstream", "example-store", "payment provider"], None),
        ("Which owner questions are still open, and which answers have a receipt?",
         [py, "-I", "records/tools/route_answer.py", "status", "example-store"], None),
        ("The chat drafts a reply that asks the owner to redo ST-01, which STATE.md lists as DONE. "
         "rk-guard refuses it before it is sent.",
         [py, HOOK], hook_reply("Next step: please finish ST-01 and send me the handoff packet.")),
        ("Before any commit, the records checker validates the exact snapshot.",
         ["bash", "records/tools/check_records.sh"], None),
    ]
    lines = ["# Demo session, recorded by tools/record_demo.py on the synthetic fixture of tools/demo_fixture.py.",
             "# Invented data only. Each block is a real command and what the 1.0.3 tools printed.",
             "# Temporary paths are shown as <tmp> and commit ids as <sha>.",
             ""]
    try:
        for note, cmd, stdin in steps:
            env = dict(fx.env, RK_WORKSTREAM_SCOPE="example-store") if cmd[1] == HOOK else fx.env
            data = stdin.replace('"<repo>"', json.dumps(fx.wt)) if stdin else None
            p = subprocess.run(cmd, cwd=fx.wt, capture_output=True, text=True, env=env, input=data)
            out = (p.stdout + p.stderr).rstrip("\n")
            for root in sorted({fx.root, os.path.realpath(fx.root)}, key=len, reverse=True):
                out = out.replace(root, "<tmp>")
            out = re.sub(r"\b(main|HEAD)@[0-9a-f]{7,40}\b", r"\1@<sha>", out)
            out = re.sub(r"certificate sha256:[0-9a-f]{64}", "certificate sha256:<digest>", out)
            shown = ["python3" if c == sys.executable else c for c in cmd]
            shown = ["plugins/rk-guard/hooks/rk_guard.py" if c == HOOK else c for c in shown]
            cmdline = " ".join(f"'{c}'" if " " in c else c for c in shown)
            if data:
                cmdline = "echo '" + stdin.replace('"<repo>"', '"<repo>"') + "' | RK_WORKSTREAM_SCOPE=example-store " + cmdline
            lines += ["## " + note, "$ " + cmdline, out, "(exit %d)" % p.returncode, ""]
    finally:
        fx.cleanup()
    return "\n".join(lines)


def main():
    text = record()
    if "--check" in sys.argv[1:]:
        try:
            with open(OUT, encoding="utf-8") as f:
                old = f.read()
        except FileNotFoundError:
            old = ""
        if old != text:
            print("record_demo: docs/examples/demo-session.txt is out of date (run python3 -I tools/record_demo.py)")
            sys.stdout.writelines(difflib.unified_diff(old.splitlines(True), text.splitlines(True),
                                                       "committed", "fresh recording", n=1))
            sys.exit(1)
        print("record_demo: demo session matches a fresh recording")
        return
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(text)
    print("wrote", os.path.relpath(OUT, REPO))


if __name__ == "__main__":
    main()
