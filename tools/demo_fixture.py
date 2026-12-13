#!/usr/bin/env python3
"""Synthetic 1.0.3 demo fixture (Codex RK-060): a throwaway records repository with invented data only.

It copies starter-template/ into a new temporary Git repository, initializes it at a fixed clock and records three
invented owner questions in the `example-store` workstream with the starter's own tools:

  ST-Q1  "Which payment provider should checkout use?"  answered, recorded as decision ST-D01, RECONCILED
  ST-Q2  "Should the launch email go out on Friday?"    answered in chat, CAPTURED, not yet delivered
  ST-Q3  "Which photo goes on the about page?"          ASKED, no answer yet

and marks ledger item ST-01 DONE in the workstream's STATE.md. Nothing here reads the private v1.x archive or any real record.
Used by tools/record_demo.py; standard library only.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STARTER = os.path.join(REPO, "starter-template")
NOW = "2026-12-12T15:00Z"   # fixed demo clock: the output is the same on every run
GIT_ENV = {"GIT_AUTHOR_NAME": "demo", "GIT_AUTHOR_EMAIL": "demo@example.invalid",
           "GIT_COMMITTER_NAME": "demo", "GIT_COMMITTER_EMAIL": "demo@example.invalid",
           "GIT_AUTHOR_DATE": "2026-12-12T15:00:00Z", "GIT_COMMITTER_DATE": "2026-12-12T15:00:00Z"}

QUESTIONS = [
    # (qid, question, owner answer or None, owner message id, reconcile?)
    ("ST-Q1", "Which payment provider should checkout use?", "Keep the provider we already have", "msg-demo-102", True),
    ("ST-Q2", "Should the launch email go out on Friday?", "Yes, Friday morning", "msg-demo-104", False),
    ("ST-Q3", "Which photo goes on the about page?", None, None, False),
]


class Fixture:
    def __init__(self):
        # realpath: on macOS the temporary folder is a symlink (/var -> /private/var) and the tools print the real path
        self.root = os.path.realpath(tempfile.mkdtemp(prefix="rk_demo_"))
        self.wt = os.path.join(self.root, "records-repo")
        self.pf = os.path.join(self.root, "project-files")   # invented project files; never the host's folders
        self.env = dict(os.environ, RK_NOW=NOW, CHECK_BRANCHES="0", NO_FETCH="1", PF_DIR=self.pf,
                        CHECK_RUN_BY="demo", RK_STATE_DIR=os.path.join(self.root, "hook-state"), **GIT_ENV)
        for k in list(self.env):
            if k in ("RK_WORKSTREAM_SCOPE", "RK_SCOPE_ROLE", "GIT_DIR", "GIT_WORK_TREE", "OWNER_INDEX",
                     "UPLOADS_DIR", "FROZEN_DIR", "SOURCES_CONF", "CLAUDE_CODE_REMOTE", "RK_HOST"):
                self.env.pop(k, None)

    def run(self, *cmd, check=True):
        p = subprocess.run(list(cmd), cwd=self.wt, env=self.env, capture_output=True, text=True)
        if check and p.returncode != 0:
            raise RuntimeError(f"fixture step failed ({p.returncode}): {' '.join(cmd)}\n{p.stdout}{p.stderr}")
        return p

    def tool(self, name, *args):
        return self.run(sys.executable, "-I", f"records/tools/{name}", *args)

    def commit(self, msg):
        self.run("git", "add", "-A")
        self.run("git", "commit", "-q", "-m", msg)

    def build(self):
        shutil.copytree(STARTER, self.wt, ignore=shutil.ignore_patterns("__pycache__", ".git"))
        os.makedirs(os.path.join(self.pf, "uploads"))
        with open(os.path.join(self.pf, "launch-notes.md"), "w", encoding="utf-8") as f:
            f.write("# Launch notes (invented)\n\nThe store opens after the payment provider is confirmed.\n")
        self.run("git", "init", "-q", "-b", "main")
        self.commit("starter")
        self.tool("rk_validate.py", "init")
        ws = "example-store"
        for qid, question, answer, ref, reconcile in QUESTIONS:
            n = qid.split("Q")[-1]
            self.tool("route_answer.py", "ask", ws, qid, "--question", question, "--ref", f"msg-demo-10{int(n) * 2 - 1}")
            if answer:
                self.tool("route_answer.py", "capture", ws, qid, "--answer", answer, "--ref", ref)
            if reconcile:
                path = os.path.join(self.wt, "records", "workstreams", ws, "DECISION_LOG.md")
                with open(path, "a", encoding="utf-8") as f:
                    f.write(f'| ST-D01 | 2026-12-12 | quote | "{answer}" | owner-message:{ref} |\n')
                self.tool("route_answer.py", "authorize", ws, qid, "--ref", ref, "--kind", "owner-message")
                self.tool("route_answer.py", "delivered", ws, qid, "--ref", "thread-demo-store",
                          "--kind", "owning-thread-record")
                self.tool("route_answer.py", "recorded", ws, qid, "--ref", "msg-demo-201")
                self.tool("route_answer.py", "applied", ws, qid, "--ref", "ST-D01", "--kind", "decision")
                self.tool("route_answer.py", "reconcile", ws, qid)
        state = os.path.join(self.wt, "records", "workstreams", ws, "STATE.md")
        with open(state, "a", encoding="utf-8") as f:
            f.write("- ST-01: Seed example-store workstream from owner handoff packet "
                    "[aliases: handoff packet, seed the store]\n")
        self.run("bash", "records/tools/refresh_sums.sh")
        self.commit("demo: three invented questions")
        return self

    def cleanup(self):
        shutil.rmtree(self.root, ignore_errors=True)


if __name__ == "__main__":
    fx = Fixture().build()
    print(fx.wt)
