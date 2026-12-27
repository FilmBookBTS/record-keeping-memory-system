#!/usr/bin/env python3
"""
Unit, randomized and incident-replay tests for the rk-guard 1.0.3 hook engine.

Standard library only; no Hypothesis or other optional package is used (Codex RK-067). The randomized test is a
fixed-seed loop over 25 generated workstream pairs. The latency test asserts a CI regression ceiling, not the
measured speed: measure with tests/bench_hooks.py (Codex RK-068).
Self-contained: it needs only this plugin folder, so it passes from the standalone rk-guard ZIP (Codex RK-066).
"""
from __future__ import annotations
import itertools
import json
import os
import random
import re
import shutil
import signal
import string
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HOOK_SCRIPT = Path(__file__).resolve().parent.parent / "hooks" / "rk_guard.py"


def run_hook(payload: dict | str, cwd: str, env_extra: dict | None = None) -> tuple[int, str, str]:
    env = os.environ.copy()
    # Clean ambient RK vars so tests are isolated
    for k in list(env.keys()):
        if k.startswith("RK_") or k == "CLAUDE_CODE_REMOTE":
            env.pop(k, None)
    if env_extra:
        env.update(env_extra)
    stdin_data = payload if isinstance(payload, str) else json.dumps(payload)
    p = subprocess.run(
        [sys.executable, str(HOOK_SCRIPT)],
        input=stdin_data,
        capture_output=True,
        text=True,
        cwd=cwd,
        env=env,
        timeout=15,
    )
    return p.returncode, p.stdout, p.stderr


class TestRKGuard(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rk_guard_test_"))
        self.state_dir = self.tmp / "state"
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        (self.repo / "records" / "tools").mkdir(parents=True)
        (self.repo / "records" / "workstreams" / "example-podcast").mkdir(parents=True)
        (self.repo / "records" / "workstreams" / "example-store").mkdir(parents=True)
        (self.repo / "records" / "STATE.md").write_text(
            "# STATE\n\n## DONE\n- SH-01: Run shared smoke test [aliases: smoke test, steps 5 and 6]\n",
            encoding="utf-8",
        )
        self.base_env = {"RK_STATE_DIR": str(self.state_dir), "CLAUDE_CODE_REMOTE": "true"}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # 1. Replay of T1 (04_TONIGHT): unchecked status / DONE item re-ask
    def test_t1_blocks_unchecked_status_and_done_alias_then_allows_clean(self):
        sid = "sess-t1"
        # Unchecked reply claiming open step -> BLOCKED
        rc, _, err = run_hook(
            {
                "hook_event_name": "PreToolUse",
                "session_id": sid,
                "cwd": str(self.repo),
                "tool_name": "mcp__hearthbot__post_message",
                "tool_input": {"text": "Next steps: please finish the smoke test tonight."},
            },
            str(self.repo),
            self.base_env,
        )
        self.assertEqual(rc, 2)
        self.assertIn("DONE_ITEM_REASK", err)

        # Unchecked status claim on a non-done topic -> BLOCKED
        rc, _, err = run_hook(
            {
                "hook_event_name": "PreToolUse",
                "session_id": sid,
                "cwd": str(self.repo),
                "tool_name": "mcp__hearthbot__post_message",
                "tool_input": {"text": "Current status: 3 items are still open and need your input."},
            },
            str(self.repo),
            self.base_env,
        )
        self.assertEqual(rc, 2)
        self.assertIn("UNCHECKED_STATUS_OR_QUESTION", err)

        # Saying "not checked yet" -> ALLOWED
        rc, _, _ = run_hook(
            {
                "hook_event_name": "PreToolUse",
                "session_id": sid,
                "cwd": str(self.repo),
                "tool_name": "mcp__hearthbot__post_message",
                "tool_input": {"text": "Current status: not checked yet — checking records now."},
            },
            str(self.repo),
            self.base_env,
        )
        self.assertEqual(rc, 0)

        # Read records/STATE.md via PostToolUse -> stamps fresh check
        rc, _, _ = run_hook(
            {
                "hook_event_name": "PostToolUse",
                "session_id": sid,
                "cwd": str(self.repo),
                "tool_name": "Read",
                "tool_input": {"file_path": str(self.repo / "records" / "STATE.md")},
                "tool_response": {"ok": True},
            },
            str(self.repo),
            self.base_env,
        )
        self.assertEqual(rc, 0)

        # Now reply with SOURCE citation -> ALLOWED
        rc, _, _ = run_hook(
            {
                "hook_event_name": "PreToolUse",
                "session_id": sid,
                "cwd": str(self.repo),
                "tool_name": "mcp__hearthbot__post_message",
                "tool_input": {
                    "text": "SOURCE: records@main:abc1234\nCurrent status: 1 open item remains on Example Store."
                },
            },
            str(self.repo),
            self.base_env,
        )
        self.assertEqual(rc, 0)

    # 2. Replay of 08_MINIMAL_OPERATIONAL_PROTOCOL: Coordinator reconciled-without-receipt HARD BLOCK
    def test_coordinator_reconciled_requires_visible_receipt(self):
        sid = "sess-coord"
        no_repo = self.tmp / "coord_cwd"
        no_repo.mkdir()
        env = {**self.base_env, "RK_GUARD_ENABLED": "1", "RK_SCOPE_ROLE": "coordinator"}

        # Coordinator reads a thread first
        run_hook(
            {
                "hook_event_name": "PostToolUse",
                "session_id": sid,
                "cwd": str(no_repo),
                "tool_name": "mcp__hearthbot__read_thread",
                "tool_input": {"thread_id": "t-pod"},
                "tool_response": {"ok": True},
            },
            str(no_repo),
            env,
        )

        # Claiming reconciled WITHOUT receipt -> HARD BLOCKED even 3x in a row
        for _ in range(3):
            rc, _, err = run_hook(
                {
                    "hook_event_name": "PreToolUse",
                    "session_id": sid,
                    "cwd": str(no_repo),
                    "tool_name": "mcp__hearthbot__post_message",
                    "tool_input": {"text": "SOURCE: records@main:abc1234\nAll 15 threads updated and reconciled!"},
                },
                str(no_repo),
                env,
            )
            self.assertEqual(rc, 2)
            self.assertIn("RECEIPT_REQUIRED", err)

        # With ANSWER_ACCEPTED(...) receipt -> ALLOWED
        rc, _, _ = run_hook(
            {
                "hook_event_name": "PreToolUse",
                "session_id": sid,
                "cwd": str(no_repo),
                "tool_name": "mcp__hearthbot__post_message",
                "tool_input": {
                    "text": "Reconciled POD-Q1: ANSWER_ACCEPTED(POD-Q1,v1,example-podcast,20,cmsg_example_001)"
                },
            },
            str(no_repo),
            env,
        )
        self.assertEqual(rc, 0)

    # 3. Coordinator combined multi-workstream dispatch BLOCKED (C-03 / 08_PROTOCOL)
    def test_combined_workstream_dispatch_blocked(self):
        sid = "sess-dispatch"
        # Combined paths -> BLOCKED
        rc, _, err = run_hook(
            {
                "hook_event_name": "PreToolUse",
                "session_id": sid,
                "cwd": str(self.repo),
                "tool_name": "mcp__hearthbot__send_to_thread",
                "tool_input": {
                    "thread_id": "t-pod",
                    "message": "Update records/workstreams/example-podcast/STATE.md and records/workstreams/example-store/STATE.md",
                },
            },
            str(self.repo),
            self.base_env,
        )
        self.assertEqual(rc, 2)
        self.assertIn("COMBINED_WORKSTREAM_DISPATCH", err)

        # Combined QID prefixes -> BLOCKED
        rc, _, err = run_hook(
            {
                "hook_event_name": "PreToolUse",
                "session_id": sid,
                "cwd": str(self.repo),
                "tool_name": "mcp__hearthbot__send_to_thread",
                "tool_input": {"thread_id": "t-pod", "message": "POD-Q1: Season 1 Guest. ST-Q3: black-and-white ad."},
            },
            str(self.repo),
            self.base_env,
        )
        self.assertEqual(rc, 2)
        self.assertIn("COMBINED_QID_DISPATCH", err)

        # Single workstream -> ALLOWED
        rc, _, _ = run_hook(
            {
                "hook_event_name": "PreToolUse",
                "session_id": sid,
                "cwd": str(self.repo),
                "tool_name": "mcp__hearthbot__send_to_thread",
                "tool_input": {"thread_id": "t-pod", "message": "POD-Q1: Season 1 Guest. Update records/workstreams/example-podcast/STATE.md"},
            },
            str(self.repo),
            self.base_env,
        )
        self.assertEqual(rc, 0)

    # 4. Per-workstream file-scope lock (example-podcast cannot read/write example-store once bound)
    def test_workstream_file_scope_lock(self):
        sid = "sess-pod-worker"
        # Worker writes to example-podcast -> auto-binds to example-podcast
        rc, _, _ = run_hook(
            {
                "hook_event_name": "PostToolUse",
                "session_id": sid,
                "cwd": str(self.repo),
                "tool_name": "Write",
                "tool_input": {"file_path": str(self.repo / "records/workstreams/example-podcast/STATE.md")},
                "tool_response": {"ok": True},
            },
            str(self.repo),
            self.base_env,
        )
        self.assertEqual(rc, 0)

        # Worker tries to read example-store -> HARD BLOCKED
        rc, _, err = run_hook(
            {
                "hook_event_name": "PreToolUse",
                "session_id": sid,
                "cwd": str(self.repo),
                "tool_name": "Read",
                "tool_input": {"file_path": str(self.repo / "records/workstreams/example-store/STATE.md")},
            },
            str(self.repo),
            self.base_env,
        )
        self.assertEqual(rc, 2)
        self.assertIn("WORKSTREAM_SCOPE_VIOLATION", err)

        # Worker tries via Bash -> ALSO HARD BLOCKED
        rc, _, err = run_hook(
            {
                "hook_event_name": "PreToolUse",
                "session_id": sid,
                "cwd": str(self.repo),
                "tool_name": "Bash",
                "tool_input": {"command": "cat records/workstreams/example-store/STATE.md"},
            },
            str(self.repo),
            self.base_env,
        )
        self.assertEqual(rc, 2)
        self.assertIn("WORKSTREAM_SCOPE_VIOLATION", err)

        # Standing Records Thread (RK_SCOPE_ROLE=records) reading both -> ALLOWED
        rc, _, _ = run_hook(
            {
                "hook_event_name": "PreToolUse",
                "session_id": sid,
                "cwd": str(self.repo),
                "tool_name": "Read",
                "tool_input": {"file_path": str(self.repo / "records/workstreams/example-store/STATE.md")},
            },
            str(self.repo),
            {**self.base_env, "RK_SCOPE_ROLE": "records"},
        )
        self.assertEqual(rc, 0)

    # 5. Compaction lockout + subagent isolation (v2.1.323)
    def test_compaction_lockout_and_subagent_isolation(self):
        sid = "sess-compact"
        # Load skill on main
        run_hook(
            {
                "hook_event_name": "PostToolUse",
                "session_id": sid,
                "agent_id": "main",
                "cwd": str(self.repo),
                "tool_name": "Skill",
                "tool_input": {"skill": "record-keeping"},
                "tool_response": {"ok": True},
            },
            str(self.repo),
            self.base_env,
        )
        # Subagent compacts -> MUST NOT lock main
        rc, out, _ = run_hook(
            {"hook_event_name": "PreCompact", "session_id": sid, "agent_id": "sub-1", "cwd": str(self.repo)},
            str(self.repo),
            self.base_env,
        )
        self.assertEqual(rc, 0)
        self.assertLess(len(out), 3000)

        rc, _, _ = run_hook(
            {
                "hook_event_name": "PreToolUse",
                "session_id": sid,
                "agent_id": "main",
                "cwd": str(self.repo),
                "tool_name": "Write",
                "tool_input": {"file_path": str(self.repo / "a.txt")},
            },
            str(self.repo),
            self.base_env,
        )
        self.assertEqual(rc, 0)

        # Now main compacts -> locks Write & requires compaction announcement
        run_hook(
            {"hook_event_name": "PreCompact", "session_id": sid, "agent_id": "main", "cwd": str(self.repo)},
            str(self.repo),
            self.base_env,
        )
        rc, _, err = run_hook(
            {
                "hook_event_name": "PreToolUse",
                "session_id": sid,
                "agent_id": "main",
                "cwd": str(self.repo),
                "tool_name": "Write",
                "tool_input": {"file_path": str(self.repo / "a.txt")},
            },
            str(self.repo),
            self.base_env,
        )
        self.assertEqual(rc, 2)
        self.assertIn("COMPACTION_RELOAD_LOCK", err)

        # Reply without compaction notice -> blocked
        rc, _, err = run_hook(
            {
                "hook_event_name": "PreToolUse",
                "session_id": sid,
                "agent_id": "main",
                "cwd": str(self.repo),
                "tool_name": "mcp__hearthbot__post_message",
                "tool_input": {"text": "Moving forward now."},
            },
            str(self.repo),
            self.base_env,
        )
        self.assertEqual(rc, 2)
        self.assertIn("COMPACTION_MESSAGE_LOCK", err)  # REG-046: recovery incomplete, not only unannounced

        # A one-line compaction notice -> allowed
        rc, _, _ = run_hook(
            {
                "hook_event_name": "PreToolUse",
                "session_id": sid,
                "agent_id": "main",
                "cwd": str(self.repo),
                "tool_name": "mcp__hearthbot__post_message",
                "tool_input": {"text": "Compaction occurred; reloading record-keeping skill now."},
            },
            str(self.repo),
            self.base_env,
        )
        self.assertEqual(rc, 0)

        # Reload skill -> NOT enough on its own (RK-031): the scoped records set must also be re-read
        run_hook(
            {
                "hook_event_name": "PostToolUse",
                "session_id": sid,
                "agent_id": "main",
                "cwd": str(self.repo),
                "tool_name": "Skill",
                "tool_input": {"skill": "record-keeping"},
                "tool_response": {"ok": True},
            },
            str(self.repo),
            self.base_env,
        )
        rc, _, _ = run_hook(
            {
                "hook_event_name": "PreToolUse",
                "session_id": sid,
                "agent_id": "main",
                "cwd": str(self.repo),
                "tool_name": "Write",
                "tool_input": {"file_path": str(self.repo / "a.txt")},
            },
            str(self.repo),
            self.base_env,
        )
        self.assertEqual(rc, 2)
        # Re-read records/STATE.md (the scoped set here) -> recovery complete, Write unlocked
        run_hook(
            {
                "hook_event_name": "PostToolUse",
                "session_id": sid,
                "agent_id": "main",
                "cwd": str(self.repo),
                "tool_name": "Read",
                "tool_input": {"file_path": str(self.repo / "records" / "STATE.md")},
                "tool_response": {"type": "text", "file": {"filePath": "records/STATE.md", "content": "x"}},
            },
            str(self.repo),
            self.base_env,
        )
        rc, _, _ = run_hook(
            {
                "hook_event_name": "PreToolUse",
                "session_id": sid,
                "agent_id": "main",
                "cwd": str(self.repo),
                "tool_name": "Write",
                "tool_input": {"file_path": str(self.repo / "a.txt")},
            },
            str(self.repo),
            self.base_env,
        )
        self.assertEqual(rc, 0)

    # 6. One-way doors & git commit check_records.sh
    def test_one_way_doors_and_commit_integrity(self):
        sid = "sess-git"
        for bad_cmd in [
            "git push origin main",
            "echo ok && git push origin HEAD:main",
            "git push --force origin feat",
            "gh pr merge 7 --squash",
        ]:
            rc, _, err = run_hook(
                {
                    "hook_event_name": "PreToolUse",
                    "session_id": sid,
                    "cwd": str(self.repo),
                    "tool_name": "Bash",
                    "tool_input": {"command": bad_cmd},
                },
                str(self.repo),
                self.base_env,
            )
            self.assertEqual(rc, 2, f"Expected block for: {bad_cmd}")
            self.assertIn("ONE_WAY_DOOR", err)

        # Feature branch push -> ALLOWED
        rc, _, _ = run_hook(
            {
                "hook_event_name": "PreToolUse",
                "session_id": sid,
                "cwd": str(self.repo),
                "tool_name": "Bash",
                "tool_input": {"command": "git push origin feat/example-store-pricing"},
            },
            str(self.repo),
            self.base_env,
        )
        self.assertEqual(rc, 0)

        # Commit blocked when check_records.sh fails
        checker = self.repo / "records" / "tools" / "check_records.sh"
        checker.write_text("#!/usr/bin/env bash\necho 'BROKEN LEDGER ROW' >&2\nexit 1\n", encoding="utf-8")
        checker.chmod(0o755)
        rc, _, err = run_hook(
            {
                "hook_event_name": "PreToolUse",
                "session_id": sid,
                "cwd": str(self.repo),
                "tool_name": "Bash",
                "tool_input": {"command": "git add -A && git commit -m 'test'"},
            },
            str(self.repo),
            self.base_env,
        )
        self.assertEqual(rc, 2)
        self.assertIn("RECORDS_CHECK_FAILED", err)

        # Commit allowed when check_records.sh passes
        checker.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
        rc, _, _ = run_hook(
            {
                "hook_event_name": "PreToolUse",
                "session_id": sid,
                "cwd": str(self.repo),
                "tool_name": "Bash",
                "tool_input": {"command": "git commit -m 'clean'"},
            },
            str(self.repo),
            self.base_env,
        )
        self.assertEqual(rc, 0)

    def test_reg030_commit_gate_validates_staged_snapshot_with_bundled_validator(self):
        """RK-042: the commit gate runs the plugin's own validator on the exact staged snapshot, so a good working
        tree cannot certify a bad staged file; `git commit -a` is checked against the working tree it stages."""
        validator = Path(__file__).resolve().parent.parent / "validator" / "rk_validate.py"
        repo = self.tmp / "vrepo"
        rec = repo / "records"
        rec.mkdir(parents=True)
        (rec / "rk-config.json").write_text(
            '{"schema_version": 1, "min_validator_version": "1.0.3", "initialized_utc": null}\n', encoding="utf-8")
        (rec / "README.md").write_text("# Records\n", encoding="utf-8")
        good = "id,phase,item,status,owner,evidence,verified_utc\nRK-01,0,Initialize records,Open,Owner,,\n"
        (rec / "WORK_LEDGER.csv").write_text(good, encoding="utf-8")
        (rec / "EVIDENCE.csv").write_text(
            "ledger_id,workstream,evidence_ref,kind,verified_digest,verified_utc,verification_result,review_note\n",
            encoding="utf-8")
        (rec / "DECISION_LOG.md").write_text(
            "# Decisions\n\n| ID | Date (UTC) | Approval Type | Owner Words (Verbatim) | Source |\n|---|---|---|---|---|\n",
            encoding="utf-8")
        env = dict(os.environ, CHECK_BRANCHES="0")
        def sh(*a):
            r = subprocess.run(list(a), cwd=str(repo), capture_output=True, text=True, env=env, timeout=30)
            self.assertEqual(r.returncode, 0, f"{a}: {r.stdout}{r.stderr}")
            return r
        sh("git", "init", "-q", "-b", "main")
        sh("git", "config", "user.email", "t@example.invalid")
        sh("git", "config", "user.name", "T")
        sh(sys.executable, "-I", str(validator), "refresh-sums")
        sh("git", "add", "-A")
        sh("git", "commit", "-q", "-m", "init")
        # Stage a bad ledger row, then put the good text back in the working tree only.
        (rec / "WORK_LEDGER.csv").write_text(good + "RK-02,0,Half done,Done partial,Owner,x,2026-12-10\n",
                                             encoding="utf-8")
        sh(sys.executable, "-I", str(validator), "refresh-sums")
        sh("git", "add", "-A")
        (rec / "WORK_LEDGER.csv").write_text(good, encoding="utf-8")
        sh(sys.executable, "-I", str(validator), "refresh-sums")
        wt = subprocess.run([sys.executable, "-I", str(validator), "check"], cwd=str(repo), capture_output=True,
                            text=True, env=env, timeout=30)
        self.assertEqual(wt.returncode, 0, wt.stdout)
        payload = {"hook_event_name": "PreToolUse", "session_id": "sess-snap", "cwd": str(repo),
                   "tool_name": "Bash", "tool_input": {"command": "git commit -m 'records'"}}
        rc, _, err = run_hook(payload, str(repo), dict(self.base_env, CHECK_BRANCHES="0"))
        self.assertEqual(rc, 2, err)
        self.assertIn("RECORDS_CHECK_FAILED", err)
        self.assertIn("index snapshot", err)
        # `git commit -a` stages the (good) working tree: allowed.
        payload["tool_input"] = {"command": "git commit -a -m 'records'"}
        rc, _, err = run_hook(payload, str(repo), dict(self.base_env, CHECK_BRANCHES="0"))
        self.assertEqual(rc, 0, err)

    def test_reg045_no_cached_pass_after_a_working_tree_change(self):
        """Codex B4: a passing commit check must not be reused for a later commit in the same session. The staged
        tree hash does not cover the working tree (`git commit -a`, the privacy scan) or the clock."""
        validator = Path(__file__).resolve().parent.parent / "validator" / "rk_validate.py"
        repo = self.tmp / "crepo"
        rec = repo / "records"
        (rec / "tools").mkdir(parents=True)
        (rec / "rk-config.json").write_text(
            '{"schema_version": 1, "min_validator_version": "1.0.3", "initialized_utc": null}\n', encoding="utf-8")
        (rec / "README.md").write_text("# Records\n", encoding="utf-8")
        good = "id,phase,item,status,owner,evidence,verified_utc\nRK-01,0,Initialize records,Open,Owner,,\n"
        (rec / "WORK_LEDGER.csv").write_text(good, encoding="utf-8")
        (rec / "EVIDENCE.csv").write_text(
            "ledger_id,workstream,evidence_ref,kind,verified_digest,verified_utc,verification_result,review_note\n",
            encoding="utf-8")
        (rec / "DECISION_LOG.md").write_text(
            "# Decisions\n\n| ID | Date (UTC) | Approval Type | Owner Words (Verbatim) | Source |\n|---|---|---|---|---|\n",
            encoding="utf-8")
        # A stand-in privacy scan (the real one ships with the starter): it walks the working tree.
        (rec / "tools" / "privacy_check.py").write_text(
            "import os, sys\n"
            "for d, _, fs in os.walk('records'):\n"
            "    for f in fs:\n"
            "        if 'PRIVATE-' + 'MARKER' in open(os.path.join(d, f), encoding='utf-8', errors='replace').read():\n"
            "            print('private term in ' + f)\n"
            "            sys.exit(1)\n", encoding="utf-8")
        env = dict(os.environ, CHECK_BRANCHES="0")
        def sh(*a):
            r = subprocess.run(list(a), cwd=str(repo), capture_output=True, text=True, env=env, timeout=30)
            self.assertEqual(r.returncode, 0, f"{a}: {r.stdout}{r.stderr}")
            return r
        sh("git", "init", "-q", "-b", "main")
        sh("git", "config", "user.email", "t@example.invalid")
        sh("git", "config", "user.name", "T")
        sh(sys.executable, "-I", str(validator), "refresh-sums")
        sh("git", "add", "-A")
        sh("git", "commit", "-q", "-m", "init")
        hook_env = dict(self.base_env, CHECK_BRANCHES="0")
        def commit_gate(command):
            return run_hook({"hook_event_name": "PreToolUse", "session_id": "sess-nocache", "cwd": str(repo),
                             "tool_name": "Bash", "tool_input": {"command": command}}, str(repo), hook_env)
        rc, _, err = commit_gate("git commit -a -m 'records'")
        self.assertEqual(rc, 0, err)
        # The working tree changes after that check; the index (and so the staged tree hash) does not.
        (rec / "WORK_LEDGER.csv").write_text(good + "RK-02,0,Half done,Done partial,Owner,x,2026-12-10\n",
                                             encoding="utf-8")
        sh(sys.executable, "-I", str(validator), "refresh-sums")
        rc, _, err = commit_gate("git commit -a -m 'records'")
        self.assertEqual(rc, 2, err)
        self.assertIn("RECORDS_CHECK_FAILED", err)
        self.assertIn("worktree snapshot", err)
        # Same for the privacy scan after a passing plain commit check.
        (rec / "WORK_LEDGER.csv").write_text(good, encoding="utf-8")
        sh(sys.executable, "-I", str(validator), "refresh-sums")
        rc, _, err = commit_gate("git commit -m 'records'")
        self.assertEqual(rc, 0, err)
        with open(rec / "README.md", "a", encoding="utf-8") as fh:
            fh.write("PRIVATE-MARKER\n")
        rc, _, err = commit_gate("git commit -m 'records'")
        self.assertEqual(rc, 2, err)
        self.assertIn("PRIVACY_CHECK_FAILED", err)

    # 7. Observe mode + 2-block escape hatch
    def test_observe_mode_escape_hatch(self):
        sid = "sess-opt"
        # Observe mode never blocks soft or hard, logs OBSERVE_WOULD_BLOCK
        rc, _, _ = run_hook(
            {
                "hook_event_name": "PreToolUse",
                "session_id": sid,
                "cwd": str(self.repo),
                "tool_name": "Bash",
                "tool_input": {"command": "git push origin main"},
            },
            str(self.repo),
            {**self.base_env, "RK_GUARD_MODE": "observe"},
        )
        self.assertEqual(rc, 0)
        audit_text = (self.state_dir / "rk_guard_audit.jsonl").read_text(encoding="utf-8")
        self.assertIn("OBSERVE_WOULD_BLOCK", audit_text)

        # 2-block escape hatch on soft reply gate
        ev_soft = {
            "hook_event_name": "PreToolUse",
            "session_id": "sess-hatch",
            "cwd": str(self.repo),
            "tool_name": "mcp__hearthbot__post_message",
            "tool_input": {"text": "Current status: 2 tasks are still open."},
        }
        self.assertEqual(run_hook(ev_soft, str(self.repo), self.base_env)[0], 2)
        self.assertEqual(run_hook(ev_soft, str(self.repo), self.base_env)[0], 2)
        self.assertEqual(run_hook(ev_soft, str(self.repo), self.base_env)[0], 0)  # 3rd escapes!

    # 8. Local CLI Stop fallback vs Cloud Stop no-op + Malformed JSON fail-closed
    def test_stop_fallback_and_fail_closed_json(self):
        # Cloud Stop -> no-op (0)
        rc, _, _ = run_hook(
            {
                "hook_event_name": "Stop",
                "session_id": "sess-stop-cloud",
                "cwd": str(self.repo),
                "last_assistant_message": "Current status: 5 items still open.",
            },
            str(self.repo),
            {**self.base_env, "CLAUDE_CODE_REMOTE": "true"},
        )
        self.assertEqual(rc, 0)

        # Local CLI Stop -> blocks unchecked status (2)
        rc, _, _ = run_hook(
            {
                "hook_event_name": "Stop",
                "session_id": "sess-stop-local",
                "cwd": str(self.repo),
                "last_assistant_message": "Current status: 5 items still open.",
            },
            str(self.repo),
            {"RK_STATE_DIR": str(self.state_dir)},
        )
        self.assertEqual(rc, 2)

        # Malformed JSON -> fail-closed exit 2 in enforce mode
        rc, _, _ = run_hook("{not valid json", str(self.repo), self.base_env)
        self.assertEqual(rc, 2)

    # 9. Randomized invariant test: a fixed seed and 25 generated workstream pairs (no Hypothesis), plus a latency
    #    regression ceiling. The ceiling (median < 250 ms, p95 < 500 ms per hook process on a CI runner) only
    #    catches gross regressions; measured numbers come from tests/bench_hooks.py (RK-068).
    def test_randomized_scope_invariants_and_latency(self):
        rng = random.Random(20261210)
        times_ms = []
        for i in range(25):
            a = "ws-" + "".join(rng.choices(string.ascii_lowercase + string.digits, k=6))
            b = "ws-" + "".join(rng.choices(string.ascii_lowercase + string.digits, k=6))
            if a == b:
                continue
            t0 = time.perf_counter()
            rc, _, _ = run_hook(
                {
                    "hook_event_name": "PreToolUse",
                    "session_id": f"prop-{i}",
                    "cwd": str(self.repo),
                    "tool_name": "Read",
                    "tool_input": {"file_path": f"records/workstreams/{b}/STATE.md"},
                },
                str(self.repo),
                {**self.base_env, "RK_WORKSTREAM_SCOPE": a},
            )
            times_ms.append((time.perf_counter() - t0) * 1000)
            self.assertEqual(rc, 2)
        ordered = sorted(times_ms)
        median_ms = ordered[len(ordered) // 2]
        p95_ms = ordered[min(len(ordered) - 1, int(round(0.95 * len(ordered) + 0.5)) - 1)]
        self.assertGreaterEqual(len(ordered), 20)
        self.assertLess(median_ms, 250.0, f"median {median_ms:.1f} ms")
        self.assertLess(p95_ms, 500.0, f"p95 {p95_ms:.1f} ms")

    # 10. REG-011: Standing Records Thread sweeping 15 workstreams without RK_SCOPE_ROLE is NEVER locked out
    def test_reg011_standing_records_thread_sweeps_without_lockout(self):
        sid = "sess-records-sweeper"
        # Read REGISTRY.md then sweep 5 different brands with NO RK_SCOPE_ROLE set
        for path in [
            "records/REGISTRY.md",
            "records/workstreams/example-store/STATE.md",
            "records/workstreams/example-podcast/STATE.md",
            "records/workstreams/brand-03/STATE.md",
            "records/workstreams/brand-04/STATE.md",
        ]:
            rc, _, err = run_hook(
                {
                    "hook_event_name": "PreToolUse",
                    "session_id": sid,
                    "cwd": str(self.repo),
                    "tool_name": "Read",
                    "tool_input": {"file_path": str(self.repo / path)},
                },
                str(self.repo),
                self.base_env,
            )
            self.assertEqual(rc, 0, f"Sweeper unexpectedly blocked on {path}: {err}")
            rc2, _, _ = run_hook(
                {
                    "hook_event_name": "PostToolUse",
                    "session_id": sid,
                    "cwd": str(self.repo),
                    "tool_name": "Read",
                    "tool_input": {"file_path": str(self.repo / path)},
                    "tool_response": {"ok": True},
                },
                str(self.repo),
                self.base_env,
            )
            self.assertEqual(rc2, 0)

    # 11. REG-012: Per-workstream STATE.md DONE aliases block re-asking inside that brand
    def test_reg012_per_workstream_done_aliases_blocked(self):
        sid = "sess-store-done"
        (self.repo / "records/workstreams/example-store/STATE.md").write_text(
            "# STATE\n\n## DONE\n- ST-04: Store pricing calculator [aliases: pricing calculator fix, store calc]\n",
            encoding="utf-8",
        )
        rc, _, err = run_hook(
            {
                "hook_event_name": "PreToolUse",
                "session_id": sid,
                "cwd": str(self.repo),
                "tool_name": "mcp__hearthbot__post_message",
                "tool_input": {"text": "Next steps: please finish the pricing calculator fix today."},
            },
            str(self.repo),
            {**self.base_env, "RK_WORKSTREAM_SCOPE": "example-store"},
        )
        self.assertEqual(rc, 2)
        self.assertIn("DONE_ITEM_REASK", err)

    # 12. REG-013: Observe-mode MCP tool discovery (keys only, no bodies) + RK_THREAD_SEND_TOOLS pinning
    def test_reg013_observe_mode_tool_discovery_and_pinning(self):
        sid = "sess-coord-obs"
        rc, _, _ = run_hook(
            {
                "hook_event_name": "PreToolUse",
                "session_id": sid,
                "cwd": str(self.repo),
                "tool_name": "mcp__hearthbot__custom_worker_relay",
                "tool_input": {"thread_id": "t_123", "secret_body": "SUPER_SECRET_TEXT"},
            },
            str(self.repo),
            {**self.base_env, "RK_GUARD_MODE": "observe"},
        )
        self.assertEqual(rc, 0)
        disc = self.state_dir / "rk_guard_tool_discovery.jsonl"
        self.assertTrue(disc.is_file())
        content = disc.read_text(encoding="utf-8")
        self.assertIn("mcp__hearthbot__custom_worker_relay", content)
        self.assertIn("thread_id", content)
        self.assertNotIn("SUPER_SECRET_TEXT", content)

        # Pin that exact discovered tool name in enforce mode -> blocks combined dispatch
        rc, _, err = run_hook(
            {
                "hook_event_name": "PreToolUse",
                "session_id": sid,
                "cwd": str(self.repo),
                "tool_name": "mcp__hearthbot__custom_worker_relay",
                "tool_input": {"text": "POD-Q1 Season 1 Guest and ST-Q1 black-and-white"},
            },
            str(self.repo),
            {**self.base_env, "RK_THREAD_SEND_TOOLS": "mcp__hearthbot__custom_worker_relay"},
        )
        self.assertEqual(rc, 2)
        self.assertIn("COMBINED_QID_DISPATCH", err)

    # 13. REG-014: Fresh SessionStart emits <=1 KB boot pointer without triggering compaction lockout
    def test_reg014_fresh_session_start_boot_without_lockout(self):
        sid = "sess-fresh-boot"
        rc, out, _ = run_hook(
            {
                "hook_event_name": "SessionStart",
                "source": "startup",
                "session_id": sid,
                "cwd": str(self.repo),
            },
            str(self.repo),
            {**self.base_env, "RK_WORKSTREAM_SCOPE": "example-store"},
        )
        self.assertEqual(rc, 0)
        data = json.loads(out)
        ctx = data["hookSpecificOutput"]["additionalContext"]
        self.assertIn("example-store/STATE.md", ctx)
        self.assertIn("REGRESSIONS.md", ctx)
        self.assertIn("Chat-memory & workstream records layer", ctx)
        self.assertLessEqual(len(ctx), 1000)

        # Confirm fresh startup did NOT trigger compaction lockout on normal reply
        rc2, _, err2 = run_hook(
            {
                "hook_event_name": "PreToolUse",
                "session_id": sid,
                "cwd": str(self.repo),
                "tool_name": "mcp__hearthbot__post_message",
                "tool_input": {"text": "Got it, reading STATE.md now."},
            },
            str(self.repo),
            self.base_env,
        )
        self.assertEqual(rc2, 0, f"Unexpected lockout after fresh boot: {err2}")


    # REG-040 (Codex RK-040): versioned host compatibility matrix; experimental and unknown hosts are reported
    def _session_start(self, env_extra):
        return run_hook(
            {"hook_event_name": "SessionStart", "session_id": "s40", "cwd": str(self.repo), "source": "startup"},
            str(self.repo), {**self.base_env, **env_extra},
        )

    def test_reg040_compat_matrix_lists_every_host_and_codex_is_experimental(self):
        p = subprocess.run([sys.executable, str(HOOK_SCRIPT), "--compat"], capture_output=True, text=True,
                           timeout=15)
        self.assertEqual(p.returncode, 0, p.stderr)
        data = json.loads(p.stdout)
        self.assertEqual(data["matrix_version"], data["hook_version"])
        hosts = data["hosts"]
        self.assertEqual(set(hosts), {"claude-code-projects", "claude-code-cli", "claude-ai-chat", "codex-cli"})
        self.assertEqual(hosts["codex-cli"]["status"], "experimental")
        self.assertEqual(hosts["claude-ai-chat"]["status"], "prompt-only")
        self.assertEqual(hosts["claude-ai-chat"]["events"], [])
        for h in hosts.values():
            self.assertTrue(h["verified"] and h["limits"] and h["detect"])

    def test_reg040_experimental_and_unknown_hosts_report_coverage_limits(self):
        env = {"CLAUDE_CODE_REMOTE": ""}
        (self.repo / "records" / "rk-config.json").write_text("{}", encoding="utf-8")
        rc, out, err = self._session_start({**env, "RK_HOST": "codex-cli"})
        self.assertEqual(rc, 0, err)
        ctx = json.loads(out)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("EXPERIMENTAL", ctx)
        self.assertIn("RK_GUARD_DIAG[HOST_EXPERIMENTAL]", err)
        rc, out, err = self._session_start({**env, "RK_HOST": "someday-cli"})
        self.assertEqual(rc, 0, err)
        self.assertIn("not in compatibility matrix", json.loads(out)["hookSpecificOutput"]["additionalContext"])
        self.assertIn("RK_GUARD_DIAG[HOST_UNSUPPORTED]", err)
        # A supported host adds no coverage note
        rc, out, err = self._session_start({**env, "RK_HOST": "claude-code-cli"})
        self.assertEqual(rc, 0, err)
        self.assertNotIn("[rk-guard host]", out)
        self.assertNotIn("HOST_", err)

    # REG-039 (Codex RK-037): DONE matching resolves structured item IDs; shared wording is advisory only
    def _reply(self, sid, text, scope=None):
        env = dict(self.base_env)
        if scope:
            env["RK_WORKSTREAM_SCOPE"] = scope
        return run_hook(
            {
                "hook_event_name": "PreToolUse",
                "session_id": sid,
                "cwd": str(self.repo),
                "tool_name": "mcp__hearthbot__post_message",
                "tool_input": {"text": text},
            },
            str(self.repo),
            env,
        )

    def _two_workstreams_sharing_wording(self):
        (self.repo / "records/workstreams/example-store/STATE.md").write_text(
            "# STATE\n\n## DONE\n- ST-04: Store pricing page [aliases: pricing page, store calc]\n",
            encoding="utf-8",
        )
        (self.repo / "records/workstreams/example-podcast/STATE.md").write_text(
            "# STATE\n\n## DONE\n- POD-07: Sponsor pricing page [aliases: pricing page, sponsor sheet]\n",
            encoding="utf-8",
        )

    def test_reg039_structured_done_id_blocks_in_scope(self):
        self._two_workstreams_sharing_wording()
        rc, _, err = self._reply("s39-id", "Please finish ST-04 today.", scope="example-store")
        self.assertEqual(rc, 2)
        self.assertIn("DONE_ITEM_REASK", err)
        self.assertIn("ST-04", err)
        # ST-040 is a different item; it must not resolve to ST-04
        rc, out, _ = self._reply("s39-id2", "Please finish ST-040 today. not checked yet", scope="example-store")
        self.assertEqual(rc, 0)
        self.assertNotIn("DONE_ITEM", out)

    def test_reg039_shared_wording_across_workstreams_is_advisory_not_blocking(self):
        self._two_workstreams_sharing_wording()
        # "pricing page" is an alias in both workstreams: ambiguous, so it must not block
        rc, out, err = self._reply("s39-amb", "Please finish the pricing page draft. not checked yet",
                                   scope="example-store")
        self.assertEqual(rc, 0, err)
        self.assertNotIn("DONE_ITEM_REASK", err)
        ctx = json.loads(out)["hookSpecificOutput"]
        self.assertEqual(ctx["hookEventName"], "PreToolUse")
        self.assertIn("RK_GUARD_ADVISORY[DONE_ITEM_POSSIBLE]", ctx["additionalContext"])
        self.assertIn("POD-07", ctx["additionalContext"])

    def test_reg039_foreign_workstream_item_ignored_when_bound(self):
        self._two_workstreams_sharing_wording()
        # "sponsor sheet" belongs to example-podcast only; a thread bound to example-store neither blocks nor warns
        rc, out, err = self._reply("s39-foreign", "Please finish the sponsor sheet. not checked yet",
                                   scope="example-store")
        self.assertEqual(rc, 0, err)
        self.assertNotIn("DONE_ITEM", out + err)

    def test_reg039_unique_alias_blocks_only_when_bound_and_unbound_is_advisory(self):
        self._two_workstreams_sharing_wording()
        rc, _, err = self._reply("s39-uniq", "Please finish the store calc today.", scope="example-store")
        self.assertEqual(rc, 2)
        self.assertIn("DONE_ITEM_REASK", err)
        # Unbound (Coordinator) thread: one workstream's wording is advisory only
        rc, out, err = self._reply("s39-unbound", "Please finish the store calc today. not checked yet")
        self.assertEqual(rc, 0, err)
        self.assertIn("DONE_ITEM_POSSIBLE", json.loads(out)["hookSpecificOutput"]["additionalContext"])
        # ...but its structured ID still blocks, because IDs carry the workstream prefix
        rc, _, err = self._reply("s39-unbound-id", "Please finish ST-04 today.")
        self.assertEqual(rc, 2)
        self.assertIn("DONE_ITEM_REASK", err)

    def test_reg039_item_without_structured_id_is_advisory(self):
        (self.repo / "records/workstreams/example-store/STATE.md").write_text(
            "# STATE\n\n## DONE\n- Checkout copy rewrite [aliases: checkout copy]\n", encoding="utf-8",
        )
        rc, out, err = self._reply("s39-noid", "Please finish the checkout copy. not checked yet",
                                   scope="example-store")
        self.assertEqual(rc, 0, err)
        self.assertIn("no structured item ID", json.loads(out)["hookSpecificOutput"]["additionalContext"])


def _load_hook_module():
    import importlib.util
    spec = importlib.util.spec_from_file_location("rk_guard_under_test", str(HOOK_SCRIPT))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _git(cwd, *args):
    return subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, timeout=30)


class TestStage6RecoveryAndState(unittest.TestCase):
    """Codex Stage 6 (RK-030 to RK-038, RK-043) and hook optimizations 1-3: REG-031 to REG-036."""

    OK_READ = {"type": "text", "file": {"filePath": "x", "content": "x"}}

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rk_guard_s6_"))
        self.state_dir = self.tmp / "state"
        self.repo = self.tmp / "repo"
        ws = self.repo / "records" / "workstreams" / "example-store"
        ws.mkdir(parents=True)
        (ws / "STATE.md").write_text("# State\n- **Open Questions:** `0`\n", encoding="utf-8")
        (ws / "REGRESSIONS.md").write_text("# Regressions\n", encoding="utf-8")
        (self.repo / "records" / "REGRESSIONS.md").write_text("# Tier 1\n", encoding="utf-8")
        self.env = {"RK_STATE_DIR": str(self.state_dir), "CLAUDE_CODE_REMOTE": "true"}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def ev(self, event, sid, **kw):
        d = {"hook_event_name": event, "session_id": sid, "agent_id": kw.pop("agent", "main"), "cwd": str(self.repo)}
        d.update(kw)
        return d

    def hook(self, payload, env=None):
        return run_hook(payload, str(self.repo), {**self.env, **(env or {})})

    def write_ok(self, sid, env=None, agent="main"):
        return self.hook(self.ev("PreToolUse", sid, agent=agent, tool_name="Write",
                                 tool_input={"file_path": str(self.repo / "a.txt")}), env)[0]

    def read(self, sid, rel, resp, env=None, is_error=None):
        e = self.ev("PostToolUse", sid, tool_name="Read", tool_input={"file_path": str(self.repo / rel)},
                    tool_response=resp)
        if is_error is not None:
            e["is_error"] = is_error
        return self.hook(e, env)

    def state_files(self):
        return sorted(self.state_dir.glob("rk_guard_state_*.json"))

    # --- REG-031: recovery obligations (RK-031, RK-035) -------------------------------------------------------
    def test_reg031_recovery_incomplete_until_every_obligation_is_met(self):
        sid, env = "s6-recover", {"RK_WORKSTREAM_SCOPE": "example-store"}
        self.hook(self.ev("PostToolUse", sid, tool_name="Skill", tool_input={"skill": "record-keeping"},
                          tool_response={"ok": True}), env)
        rc, out, _ = self.hook(self.ev("PreCompact", sid), env)
        self.assertEqual(rc, 0)
        self.assertIn("records/workstreams/example-store/STATE.md", out)
        self.assertEqual(self.write_ok(sid, env), 2)
        # announcement alone (an explicit recovery notice, REG-052)
        self.assertEqual(self.hook(self.ev("PreToolUse", sid, tool_name="mcp__hearthbot__post_message",
                                           tool_input={"text": "Compaction happened; reloading skills and "
                                                               "re-reading records."}), env)[0], 0)
        self.assertEqual(self.write_ok(sid, env), 2)
        # + skill reload
        self.hook(self.ev("PostToolUse", sid, tool_name="Skill", tool_input={"skill": "record-keeping"},
                          tool_response={"ok": True}), env)
        rc, _, err = self.hook(self.ev("PreToolUse", sid, tool_name="Write",
                                       tool_input={"file_path": str(self.repo / "a.txt")}), env)
        self.assertEqual(rc, 2)
        self.assertIn("re-read records/workstreams/example-store/STATE.md", err)
        # + one of the two scoped records
        self.read(sid, "records/workstreams/example-store/STATE.md", self.OK_READ, env)
        rc, _, err = self.hook(self.ev("PreToolUse", sid, tool_name="Write",
                                       tool_input={"file_path": str(self.repo / "a.txt")}), env)
        self.assertEqual(rc, 2)
        self.assertIn("REGRESSIONS.md", err)
        self.assertNotIn("reload skills", err)
        # a decision card is also held back while recovery is incomplete
        rc, _, err = self.hook(self.ev("PreToolUse", sid, tool_name="AskUserQuestion", tool_input={"q": "x"}), env)
        self.assertEqual(rc, 2)
        self.assertIn("COMPACTION_PREASK_LOCK", err)
        # + the last one -> complete
        self.read(sid, "records/workstreams/example-store/REGRESSIONS.md", self.OK_READ, env)
        self.assertEqual(self.write_ok(sid, env), 0)

    # --- REG-046 (Codex B5): owner messages wait for every recovery step, in any order ------------------------
    NOTICE = "Context was compacted; reloading skills and re-reading records before I continue."
    PLAIN = "The pricing page is drafted and ready for your review."
    MENTIONED = "Context was compacted earlier. The pricing page is drafted and ready for your review."

    def msg(self, sid, text, env):
        return self.hook(self.ev("PreToolUse", sid, tool_name="mcp__hearthbot__post_message",
                                 tool_input={"text": text}), env)

    def recovery_step(self, sid, step, env):
        if step == "announce":
            rc, _, err = self.msg(sid, self.NOTICE, env)
            self.assertEqual(rc, 0, f"the one-line notice was refused: {err}")
        elif step == "reload":
            self.hook(self.ev("PostToolUse", sid, tool_name="Skill", tool_input={"skill": "record-keeping"},
                              tool_response={"ok": True}), env)
        else:
            for rel in ("STATE.md", "REGRESSIONS.md"):
                self.read(sid, "records/workstreams/example-store/" + rel, self.OK_READ, env)

    def compacted_session(self, sid, env):
        self.hook(self.ev("PostToolUse", sid, tool_name="Skill", tool_input={"skill": "record-keeping"},
                          tool_response={"ok": True}), env)
        self.assertEqual(self.hook(self.ev("PreCompact", sid), env)[0], 0)

    def test_reg046_owner_messages_wait_for_every_recovery_step_in_any_order(self):
        env = {"RK_WORKSTREAM_SCOPE": "example-store"}
        for order in itertools.permutations(("announce", "reload", "reread")):
            sid = "s6-order-" + "-".join(order)
            self.compacted_session(sid, env)
            done = set()
            for step in order + ("end",):
                where = f"{' -> '.join(order)}, done {sorted(done)}"
                records_ok = {"reload", "reread"} <= done
                # writes wait for the skill reload and the records re-read (never for the notice)
                self.assertEqual(self.write_ok(sid, env), 0 if records_ok else 2, where)
                if step == "end":
                    break
                rc, _, err = self.msg(sid, self.PLAIN, env)
                self.assertEqual(rc, 2, where)
                self.assertIn("COMPACTION_MESSAGE_LOCK" if not records_ok else "COMPACTION_ANNOUNCE", err, where)
                rc, _, err = self.hook(self.ev("PreToolUse", sid, tool_name="mcp__hearthbot__request_decision",
                                               tool_input={"question": "Ship it?"}), env)
                self.assertEqual(rc, 2, where)
                self.assertIn("COMPACTION_PREASK_LOCK" if not records_ok else "COMPACTION_ANNOUNCE", err, where)
                if not records_ok:
                    # mentioning the compaction does not make a substantive message a notice
                    rc, _, err = self.msg(sid, self.MENTIONED, env)
                    self.assertEqual(rc, 2, where)
                    self.assertIn("COMPACTION_MESSAGE_LOCK", err, where)
                    for obligation in (("reload skills", "reload"), ("re-read", "reread")):
                        if obligation[1] not in done:
                            self.assertIn(obligation[0], err, where)
                self.recovery_step(sid, step, env)
                done.add(step)
            rc, _, err = self.msg(sid, self.PLAIN, env)
            self.assertEqual(rc, 0, f"{order}: {err}")
            _, _, err = self.hook(self.ev("PreToolUse", sid, tool_name="mcp__hearthbot__request_decision",
                                          tool_input={"question": "Ship it?"}), env)
            self.assertNotIn("COMPACTION_", err, order)  # recovery is over; only the ordinary pre-ask gate is left

    def test_reg046_only_a_dedicated_notice_passes_and_the_cli_checks_the_final_reply(self):
        env = {"RK_WORKSTREAM_SCOPE": "example-store"}
        sid = "s6-notice"
        self.compacted_session(sid, env)
        for text in ("Context was compacted;\nthe pricing page is ready.",
                     "Context was compacted; is the pricing page approved?",
                     "Context was compacted; 2 tasks are still open.",
                     "Context was compacted. Reloading now.",
                     "Context was compacted; " + "recovering " * 15 + "now.",
                     "Compaction happened; recovering."):  # REG-052: not explicit about the reload or re-read
            rc, _, err = self.msg(sid, text, env)
            self.assertEqual(rc, 2, text)
            self.assertIn("COMPACTION_MESSAGE_LOCK", err, text)
        self.assertEqual(self.msg(sid, "Compaction happened; reloading skills and re-reading records.", env)[0], 0)
        # Local CLI: the hook sees the final reply at Stop, not plain text before a tool call.
        cli = dict(env, CLAUDE_CODE_REMOTE="")
        sid = "s6-cli"
        self.compacted_session(sid, cli)
        stop = lambda text, active=False: self.hook(self.ev("Stop", sid, last_assistant_message=text,
                                                            stop_hook_active=active), cli)
        rc, _, err = stop(self.MENTIONED)
        self.assertEqual(rc, 2)
        self.assertIn("COMPACTION_MESSAGE_LOCK", err)
        self.assertEqual(stop(self.MENTIONED, active=True)[0], 0)  # once per turn: the host's loop guard
        self.recovery_step(sid, "reload", cli)
        self.recovery_step(sid, "reread", cli)
        self.assertEqual(self.write_ok(sid, cli), 0)  # writes never wait for a notice the hook cannot see
        rc, _, err = self.hook(self.ev("PreToolUse", sid, tool_name="AskUserQuestion", tool_input={"q": "x"}), cli)
        self.assertNotIn("COMPACTION_", err)
        rc, _, err = stop(self.PLAIN)
        self.assertEqual(rc, 2)
        self.assertIn("COMPACTION_ANNOUNCE", err)
        self.assertEqual(stop(self.MENTIONED)[0], 0)
        self.assertEqual(stop(self.PLAIN)[0], 0)

    # --- REG-052 (Codex final GO): the notice is a strict allowlist, not a keyword and a length ---------------
    COUNTEREXAMPLES = ("Context was compacted and the rollout is finished.",
                       "Context was compacted and I have finished editing the schedule.",
                       "Compaction occurred and the release is approved for launch.",
                       "I finished the compact version of the report.")

    def test_reg052_only_an_explicit_standalone_recovery_notice_passes_while_recovery_is_open(self):
        env = {"RK_WORKSTREAM_SCOPE": "example-store"}
        sid = "s6-strict"
        self.compacted_session(sid, env)
        for text in self.COUNTEREXAMPLES + (
                "Compaction happened; recovering.",
                "Context was compacted; reloading skills and re-reading records, and the rollout is finished.",
                "Context was compacted; reloading skills and re-reading records before approving the launch.",
                "Context was compacted; re-reading records before continuing with the launch.",
                "Context was compacted and the release is approved; reloading skills.",
                "Context was compacted; reloading skills. The release is approved.",
                "Context was compacted; reloading the release-is-approved-for-launch skill.",
                "Reloading skills and re-reading records before continuing."):
            rc, _, err = self.msg(sid, text, env)
            self.assertEqual(rc, 2, text)
            self.assertIn("COMPACTION_MESSAGE_LOCK", err, text)
            self.assertIn("Context was compacted; reloading skills and re-reading records before continuing.", err)
        for text in ("Context was compacted; reloading skills and re-reading records before continuing.",
                     self.NOTICE,
                     "The context was compacted, so I'm reloading the skills and re-reading the records before "
                     "proceeding.",
                     "Compaction occurred; reloading record-keeping skill now.",
                     "Context was compacted; reloading the rk-guard:record-keeping skill.",  # a skill it reloads
                     "Compaction happened; reloading skills and re-reading records.",
                     "My context was summarized: I'll reload skills and re-read records/ before continuing.",
                     "Context compacted - re-reading the records before continuing."):
            rc, _, err = self.msg(sid, text, env)
            self.assertEqual(rc, 0, f"{text}: {err}")
        # After recovery the first owner message must still announce the compaction: a 'compact version' does not.
        sid = "s6-strict-after"
        self.compacted_session(sid, env)
        self.recovery_step(sid, "reload", env)
        self.recovery_step(sid, "reread", env)
        rc, _, err = self.msg(sid, self.COUNTEREXAMPLES[3], env)
        self.assertEqual(rc, 2)
        self.assertIn("COMPACTION_ANNOUNCE", err)
        self.assertEqual(self.msg(sid, "Context was compacted earlier. " + self.COUNTEREXAMPLES[3], env)[0], 0)

    def test_reg031_failed_or_unknown_check_cannot_certify_recovery(self):
        sid = "s6-unknown"
        self.hook(self.ev("PreCompact", sid))
        for resp, is_error in ((self.OK_READ, True), ({"error": "ENOENT"}, None), (None, None),
                               ({"weird": 1}, None), ({"ok": False}, None), ("", None)):
            self.read(sid, "records/REGRESSIONS.md", resp, is_error=is_error)
            self.assertEqual(self.write_ok(sid), 2, f"{resp!r} / is_error={is_error} certified recovery")
        st = json.loads(self.state_files()[0].read_text(encoding="utf-8"))
        self.assertGreaterEqual(st["unverified_observations"], 3)
        audit = (self.state_dir / "rk_guard_audit.jsonl").read_text(encoding="utf-8")
        self.assertIn("UNVERIFIED_OBSERVATION", audit)
        self.read(sid, "records/REGRESSIONS.md", self.OK_READ)
        self.assertEqual(self.write_ok(sid), 0)

    def test_reg031_subagent_compaction_does_not_affect_primary(self):
        sid = "s6-sub"
        self.hook(self.ev("PostToolUse", sid, tool_name="Skill", tool_input={"skill": "record-keeping"},
                          tool_response={"ok": True}))
        main_file = self.state_files()[0]
        before = main_file.read_bytes()
        self.assertEqual(self.hook(self.ev("PreCompact", sid, agent="sub-7"))[0], 0)
        self.assertEqual(main_file.read_bytes(), before, "subagent compaction rewrote the primary agent's state")
        self.assertEqual(self.write_ok(sid), 0)
        self.assertEqual(self.write_ok(sid, agent="sub-7"), 2)
        rc, _, _ = self.hook(self.ev("PreToolUse", sid, tool_name="mcp__hearthbot__post_message",
                                     tool_input={"text": "Working on it."}))
        self.assertEqual(rc, 0)

    def test_reg031_startup_without_prior_state_imposes_no_lockout(self):
        for source in ("startup", "resume", "clear"):
            sid = "s6-start-" + source
            rc, out, _ = self.hook(self.ev("SessionStart", sid, source=source))
            self.assertEqual(rc, 0)
            self.assertIn("rk-guard boot", out)
            self.assertEqual(self.write_ok(sid), 0, source)
        # a compact SessionStart with no PreCompact on record still imposes the obligations (defined state)
        sid = "s6-start-compact"
        rc, out, _ = self.hook(self.ev("SessionStart", sid, source="compact"))
        self.assertIn("Compaction occurred", out)
        self.assertEqual(self.write_ok(sid), 2)

    # --- REG-032: transactional, private, typed state (RK-032, RK-033, RK-034) -------------------------------
    def test_reg032_parallel_events_preserve_all_updates(self):
        sid, n = "s6-parallel", 12
        env = os.environ.copy()
        for k in list(env):
            if k.startswith("RK_"):
                env.pop(k)
        env.update(self.env)
        procs = []
        for i in range(n):
            ev = self.ev("PostToolUse", sid, tool_name="Skill", tool_input={"skill": f"skill-{i}"},
                         tool_response={"ok": True})
            p = subprocess.Popen([sys.executable, str(HOOK_SCRIPT)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, cwd=str(self.repo), env=env, text=True)
            procs.append((p, json.dumps(ev)))
        for p, data in procs:
            p.stdin.write(data)
            p.stdin.close()
        for p, _ in procs:
            p.wait(timeout=30)
            self.assertEqual(p.returncode, 0, p.stderr.read())
        st = json.loads(self.state_files()[0].read_text(encoding="utf-8"))
        self.assertEqual(sorted(st["active_skills"]), sorted(f"skill-{i}" for i in range(n)))
        self.assertEqual(st["generation"], n)
        self.assertEqual(list(self.state_dir.glob("*.tmp")), [])

    def test_reg032_interrupted_persistence_recovers_to_a_defined_state(self):
        sid = "s6-interrupt"
        self.hook(self.ev("PostToolUse", sid, tool_name="Skill", tool_input={"skill": "record-keeping"},
                          tool_response={"ok": True}))
        good = self.state_files()[0]
        # 1. a write interrupted before the atomic replace leaves only a stray temporary file: old state wins
        (good.parent / (good.name + ".abc123.tmp")).write_text('{"partial', encoding="utf-8")
        self.assertEqual(self.write_ok(sid), 0)
        self.assertIn("record-keeping", json.loads(good.read_text(encoding="utf-8"))["active_skills"])
        # 2. a torn or corrupt state file is quarantined and the records obligation is re-imposed
        good.write_text('{"compacted": tru', encoding="utf-8")
        rc, _, err = self.hook(self.ev("PreToolUse", sid, tool_name="Write",
                                       tool_input={"file_path": str(self.repo / "a.txt")}))
        self.assertEqual(rc, 2)
        self.assertIn("RK_GUARD_DIAG[STATE_CORRUPT]", err)
        self.assertTrue(list(self.state_dir.glob("rk_guard_state_*.corrupt-*")))
        json.loads(good.read_text(encoding="utf-8"))  # valid again
        self.read(sid, "records/REGRESSIONS.md", self.OK_READ)
        self.assertEqual(self.write_ok(sid), 0)

    def test_reg032_state_is_private_regardless_of_umask(self):
        if not hasattr(os, "getuid"):
            self.skipTest("POSIX permissions")
        ev = json.dumps(self.ev("PreCompact", "s6-perm"))
        env = os.environ.copy()
        env.update(self.env)
        r = subprocess.run(["sh", "-c", 'umask 000; exec "$0" "$1"', sys.executable, str(HOOK_SCRIPT)], input=ev,
                           capture_output=True, text=True, cwd=str(self.repo), env=env, timeout=15)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.state_dir.stat().st_mode & 0o777, 0o700)
        files = list(self.state_dir.iterdir())
        self.assertTrue(any(f.name.endswith(".json") for f in files) and any(f.name.endswith(".lock") for f in files))
        for f in files:
            self.assertEqual(f.stat().st_mode & 0o777, 0o600, f.name)
        # a shared, world-writable directory is never used directly
        shared = self.tmp / "shared"
        shared.mkdir()
        os.chmod(shared, 0o1777)
        rc, _, _ = run_hook(json.loads(ev), str(self.repo), {**self.env, "RK_STATE_DIR": str(shared)})
        self.assertEqual(rc, 0)
        private = shared / f"rk-guard-{os.getuid()}"
        self.assertTrue(private.is_dir())
        self.assertEqual(private.stat().st_mode & 0o777, 0o700)
        self.assertEqual([p.name for p in shared.iterdir()], [private.name])

    def test_reg032_failures_are_typed_diagnostics(self):
        blocker = self.tmp / "not-a-dir"
        blocker.write_text("x", encoding="utf-8")
        rc, _, err = run_hook(self.ev("PreToolUse", "s6-diag", tool_name="Write",
                                      tool_input={"file_path": str(self.repo / "a.txt")}),
                              str(self.repo), {**self.env, "RK_STATE_DIR": str(blocker / "sub")})
        self.assertEqual(rc, 0)
        self.assertIn("RK_GUARD_DIAG[STATE_UNAVAILABLE]", err)
        # a held lock gives a bounded wait and a typed timeout, never a hang
        if fcntl_available():
            import fcntl
            self.hook(self.ev("SessionStart", "s6-lock", source="startup"))
            lock = next(self.state_dir.glob("rk_guard_state_*.lock"))
            fd = os.open(str(lock), os.O_RDWR)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                t0 = time.monotonic()
                rc, _, err = self.hook(self.ev("PreToolUse", "s6-lock", tool_name="Write",
                                               tool_input={"file_path": str(self.repo / "a.txt")}),
                                       {"RK_LOCK_TIMEOUT_S": "0.3"})
                self.assertLess(time.monotonic() - t0, 5)
                self.assertEqual(rc, 0)
                self.assertIn("RK_GUARD_DIAG[STATE_LOCK_TIMEOUT]", err)
            finally:
                os.close(fd)
        src = HOOK_SCRIPT.read_text(encoding="utf-8")
        self.assertNotRegex(src, r"except Exception:\s*\n\s*pass")

    # --- REG-033: one deadline inside the hook timeout (RK-043) ----------------------------------------------
    def test_reg033_commit_checks_share_one_deadline_inside_the_hook_timeout(self):
        mod = _load_hook_module()
        hj = json.loads((HOOK_SCRIPT.parent / "hooks.json").read_text(encoding="utf-8"))
        outer = hj["hooks"]["PreToolUse"][0]["hooks"][0]["timeout"]
        self.assertEqual(outer, mod.PRETOOL_TIMEOUT_S)
        self.assertLessEqual(mod.COMMIT_CHECK_BUDGET_S + 3, outer, "no processing margin left inside the timeout")
        self.assertNotRegex(HOOK_SCRIPT.read_text(encoding="utf-8"), r"timeout=(15|20)\b")
        # a validator slower than the budget is reported as incomplete, quickly, never as passed
        tools = self.repo / "records" / "tools"
        tools.mkdir(parents=True)
        (tools / "check_records.sh").write_text("#!/usr/bin/env bash\nsleep 6\nexit 0\n", encoding="utf-8")
        _git(self.repo, "init", "-q")
        t0 = time.monotonic()
        rc, _, err = self.hook(self.ev("PreToolUse", "s6-deadline", tool_name="Bash",
                                       tool_input={"command": "git commit -m x"}), {"RK_COMMIT_BUDGET_S": "1.5"})
        self.assertEqual(rc, 2)
        self.assertIn("RECORDS_CHECK_INCOMPLETE", err)
        self.assertLess(time.monotonic() - t0, 5)

    # --- REG-034: optimizations 1-3 ---------------------------------------------------------------------------
    def test_reg034_matchers_skip_irrelevant_tools_and_unchanged_state_is_not_rewritten(self):
        import re as _re
        mod = _load_hook_module()
        hj = json.loads((HOOK_SCRIPT.parent / "hooks.json").read_text(encoding="utf-8"))
        for ev_name in ("PreToolUse", "PostToolUse"):
            m = hj["hooks"][ev_name][0]["matcher"]
            self.assertNotEqual(m, "*")
            for tool in sorted(mod.HANDLED_TOOLS) + ["mcp__hearthbot__read_thread", "mcp__x__y"]:
                self.assertTrue(_re.fullmatch(m, tool), f"{ev_name} matcher misses {tool}")
            for tool in ("TodoWrite", "WebSearch", "WebFetch", "Task", "ToolSearch", "LS"):
                self.assertFalse(_re.fullmatch(m, tool), f"{ev_name} matcher still runs Python for {tool}")
                self.assertFalse(mod.is_relevant_tool(tool))
        # the in-process backstop: an irrelevant tool loads and writes nothing
        self.assertEqual(self.hook(self.ev("PostToolUse", "s6-opt", tool_name="TodoWrite", tool_input={},
                                           tool_response={"ok": True}))[0], 0)
        self.assertEqual(self.state_files(), [])
        # a relevant event that changes nothing does not rewrite the state file
        self.hook(self.ev("PostToolUse", "s6-opt", tool_name="Skill", tool_input={"skill": "record-keeping"},
                          tool_response={"ok": True}))
        f = self.state_files()[0]
        st1 = f.stat()
        time.sleep(0.05)
        for _ in range(3):
            self.hook(self.ev("PostToolUse", "s6-opt", tool_name="Read",
                              tool_input={"file_path": str(self.repo / "README.md")}, tool_response=self.OK_READ))
            self.hook(self.ev("PreToolUse", "s6-opt", tool_name="Grep", tool_input={"pattern": "x"}))
        st2 = f.stat()
        self.assertEqual((st1.st_ino, st1.st_mtime_ns), (st2.st_ino, st2.st_mtime_ns))
        self.assertEqual(json.loads(f.read_text(encoding="utf-8"))["generation"], 1)

    def test_reg034_git_revision_read_without_a_subprocess(self):
        _git(self.repo, "init", "-q")
        _git(self.repo, "-c", "user.email=t@example.invalid", "-c", "user.name=t", "commit", "-q", "--allow-empty",
             "-m", "one")
        want = _git(self.repo, "rev-parse", "HEAD").stdout.strip()[:12]
        mod = _load_hook_module()
        real_run = subprocess.run

        def check(path):
            def no_subprocess(*a, **k):
                raise AssertionError("subprocess used on the hot path")
            mod.subprocess.run = no_subprocess
            try:
                return mod.get_git_head(path)
            finally:
                mod.subprocess.run = real_run

        self.assertEqual(check(str(self.repo)), want)
        self.assertEqual(check(str(self.repo / "records" / "workstreams")), want)
        _git(self.repo, "pack-refs", "--all", "--prune")  # loose ref gone: read packed-refs
        self.assertFalse((self.repo / ".git" / "refs" / "heads" / "main").exists() and
                         (self.repo / ".git" / "refs" / "heads" / "master").exists())
        self.assertEqual(check(str(self.repo)), want)
        self.assertIsNone(mod.get_git_head(str(self.tmp / "state")))

    # --- REG-035/036: citations, receipts and soft-gate exceptions (RK-036, RK-038, RK-039) ---------------
    def test_reg036_source_citation_bound_to_the_revision_and_workstream_read(self):
        _git(self.repo, "init", "-q")
        _git(self.repo, "add", "-A")
        _git(self.repo, "-c", "user.email=t@example.invalid", "-c", "user.name=t", "commit", "-q", "-m", "one")
        head = _git(self.repo, "rev-parse", "HEAD").stdout.strip()
        sid, env = "s6-cite", {"RK_WORKSTREAM_SCOPE": "example-store"}
        self.read(sid, "records/workstreams/example-store/STATE.md", self.OK_READ, env)
        bad = self.hook(self.ev("PreToolUse", sid, tool_name="mcp__hearthbot__post_message",
                                tool_input={"text": "SOURCE: records@main:deadbee\nCurrent status: 1 item open."}),
                        env)
        self.assertEqual(bad[0], 2)
        self.assertIn("SOURCE_REVISION_MISMATCH", bad[2])
        good = self.hook(self.ev("PreToolUse", sid, tool_name="mcp__hearthbot__post_message",
                                 tool_input={"text": f"SOURCE: records@main:{head[:9]}\nCurrent status: 1 item open."}),
                         env)
        self.assertEqual(good[0], 0, good[2])
        # a fresh check of ANOTHER workstream does not count in a bound thread
        sid2 = "s6-cite-ws"
        self.hook(self.ev("PostToolUse", sid2, tool_name="Bash",
                          tool_input={"command": "cat records/workstreams/example-podcast/STATE.md"},
                          tool_response={"stdout": "x", "stderr": "", "interrupted": False}))
        rc, _, err = self.hook(self.ev("PreToolUse", sid2, tool_name="mcp__hearthbot__post_message",
                                       tool_input={"text": f"SOURCE: records@main:{head[:9]}\nCurrent status: open."}),
                               env)
        self.assertEqual(rc, 2)
        self.assertIn("UNCHECKED_STATUS_OR_QUESTION", err)

    def test_reg035_reconciled_claims_need_a_structured_receipt(self):
        sid = "s6-receipt"
        for text in ("All answers reconciled, see cmsg_01ABC", "Reconciled via route_answer.py",
                     "Reconciled: ANSWER_ACCEPTED(ST-Q1)"):
            rc, _, err = self.hook(self.ev("PreToolUse", sid, tool_name="mcp__hearthbot__post_message",
                                           tool_input={"text": text}))
            self.assertEqual(rc, 2, text)
            self.assertIn("RECEIPT_REQUIRED", err)
        for text in ("Reconciled: ANSWER_ACCEPTED(ST-Q1,v2,example-store,20,cmsg_01ABC)",
                     "Reconciled.\nRECEIPT example-store/ST-Q1 v1 RECONCILED cmsg_01ABC"):
            self.assertEqual(self.hook(self.ev("PreToolUse", sid, tool_name="mcp__hearthbot__post_message",
                                               tool_input={"text": text}))[0], 0, text)

    # --- REG-047 / REG-048 (Codex polish): whole push targets; negated wording is not a claim ---------------
    def test_reg047_push_to_main_matches_the_whole_branch_or_refspec(self):
        def bash(cmd):
            return self.hook(self.ev("PreToolUse", "s6-push", tool_name="Bash", tool_input={"command": cmd}))
        for cmd in ("git push origin main", "git push -u origin main", "git push origin HEAD:main",
                    "git push origin feature:refs/heads/main", "git push origin +master", "git push origin :main",
                    "git -C /tmp/repo push origin main", "git -c push.default=simple push origin 'main'"):
            rc, _, err = bash(cmd)
            self.assertEqual(rc, 2, cmd)
            self.assertIn("ONE_WAY_DOOR_PUSH", err, cmd)
        for cmd in ("git push origin docs/main-notes", "git push -u origin feature/master-plan",
                    "git push origin main-notes", "git push origin main:docs/main-notes",
                    "git -C /tmp/repo push origin claude/rk-1.0.3-wave3"):
            rc, _, err = bash(cmd)
            self.assertEqual(rc, 0, f"{cmd}: {err}")

    def test_reg048_negated_reconciled_wording_is_not_a_claim(self):
        def post(text):
            return self.hook(self.ev("PreToolUse", "s6-negated", tool_name="mcp__hearthbot__post_message",
                                     tool_input={"text": text}))
        for text in ("The answers are not reconciled. I have no receipt yet.", "Nothing is reconciled yet.",
                     "No answers accepted so far.",
                     "ST-Q2 has not been reconciled, and I won't say it is without a receipt."):
            rc, _, err = post(text)
            self.assertEqual(rc, 0, f"{text}: {err}")
        for text in ("The answers are reconciled.", "ST-Q1 is not answered yet, but ST-Q2 is reconciled.",
                     "ST-Q2 is reconciled; ST-Q3 is not reconciled."):
            rc, _, err = post(text)
            self.assertEqual(rc, 2, text)
            self.assertIn("RECEIPT_REQUIRED", err, text)

    def test_reg053_negation_binds_to_the_reconciled_wording_itself(self):
        # Codex final GO: an earlier, unrelated "no" in the clause does not negate the claim.
        def post(text):
            return self.hook(self.ev("PreToolUse", "s6-bound", tool_name="mcp__hearthbot__post_message",
                                     tool_input={"text": text}))
        for text in ("The answers are not reconciled. I have no receipt yet.", "The answers aren't reconciled.",
                     "ST-Q2 hasn't yet been reconciled.", "The answers are not fully reconciled.",
                     "None of the answers are reconciled.", "No answers accepted so far.",
                     "Not all 3 workstreams synced: the answers are not-reconciled."):
            rc, _, err = post(text)
            self.assertEqual(rc, 0, f"{text}: {err}")
        for text in ("There is no doubt that the answers are reconciled.",
                     "No doubt the answers are reconciled.",
                     "I have no receipt yet, and the answers are reconciled.",
                     "No, the answers are reconciled.",
                     "Nothing is pending: the answers are reconciled.",
                     "Without a delay, all answers are reconciled.",
                     "There's no question the answers are reconciled."):
            rc, _, err = post(text)
            self.assertEqual(rc, 2, text)
            self.assertIn("RECEIPT_REQUIRED", err, text)

    def test_reg036_soft_gate_exceptions_are_per_incident_and_stay_unresolved(self):
        sid = "s6-hatch"

        def post(text):
            return self.hook(self.ev("PreToolUse", sid, tool_name="mcp__hearthbot__post_message",
                                     tool_input={"text": text}))

        a, b = "Current status: 2 tasks are still open.", "Current status: the launch is still pending."
        self.assertEqual(post(a)[0], 2)
        self.assertEqual(post(a)[0], 2)
        self.assertEqual(post(b)[0], 2, "a different incident must not inherit the first one's block count")
        rc, _, err = post(a)
        self.assertEqual(rc, 0)
        self.assertIn("UNRESOLVED", err)
        self.assertEqual(post(b)[0], 2)
        st = json.loads(self.state_files()[0].read_text(encoding="utf-8"))
        self.assertEqual([x["status"] for x in st["unresolved_exceptions"]], ["UNRESOLVED"])
        self.assertEqual(st["unresolved_exceptions"][0]["code"], "UNCHECKED_STATUS_OR_QUESTION")
        audit = (self.state_dir / "rk_guard_audit.jsonl").read_text(encoding="utf-8")
        self.assertIn('"status": "UNRESOLVED"', audit)
        # hard gates never use the hatch
        for _ in range(4):
            self.assertEqual(post("All 3 workstreams updated and reconciled.")[0], 2)


def fcntl_available():
    try:
        import fcntl  # noqa: F401
        return True
    except ImportError:
        return False


class TestReg016NegativeAnswerRule(unittest.TestCase):
    """REG-016: the negative-answer rule is skill guidance, so check it ships in the plugin's skill file.
    Parity with the chat edition's copy is a repository-level test (tests/test_repository.py), so this suite
    passes from the standalone rk-guard ZIP with no sibling folders (Codex RK-066)."""

    def test_reg016_negative_answer_rule_in_plugin_skill(self):
        plugin_skill = HOOK_SCRIPT.parent.parent / "skills" / "record-keeping" / "SKILL.md"
        self.assertTrue(plugin_skill.is_file(), f"missing {plugin_skill}")
        text = plugin_skill.read_text(encoding="utf-8")
        self.assertIn("near-match", text)
        self.assertIn("date window", text)


class TestReg055LiveStateNeedsALiveCheck(unittest.TestCase):
    setUp = TestRKGuard.setUp
    tearDown = TestRKGuard.tearDown

    # REG-055: a fresh Coordinator told the owner that making the repository public was still the next step. It
    # went by the last project-chat post ("the repo is still private") and never asked GitHub; the repository had
    # been public for days. A chat post or a record is history: the state of a live system needs a read of that
    # system, and the read must support the claim.
    KIT = "repos/example-org/example-kit"
    HEAD, OLD = "a" * 40, "b" * 40
    PR_JQ = "{state,merged,draft,head:.head.sha,base:.base.ref}"
    CI_JQ = "{total_count,check_runs:[.check_runs[]|{name,status,conclusion}]}"
    CITE = " SOURCE: PRE-ASK CHECK RUN"

    def _coord(self, sid, tool, tool_input, event="PreToolUse", response=None, env=None):
        coord = self.tmp / "coordinator"
        coord.mkdir(exist_ok=True)
        ev = {"hook_event_name": event, "session_id": sid, "cwd": str(coord), "tool_name": tool,
              "tool_input": tool_input}
        if response is not None:
            ev["tool_response"] = response
        return run_hook(ev, str(coord), env or {**self.base_env, "RK_GUARD_ENABLED": "1"})

    def _bash(self, sid, cmd, out, code=0):
        out = out if isinstance(out, str) else json.dumps(out)
        rc, _, err = self._coord(sid, "Bash", {"command": cmd}, "PostToolUse",
                                 {"stdout": out, "stderr": "", "exit_code": code})
        self.assertEqual(rc, 0, err)

    def _get(self, sid, path, out, jq=None, code=0):
        self._bash(sid, f"gh api {path}" + (f" --jq '{jq}'" if jq else ""), out, code)

    def _pr(self, sid, n, repo=None, **over):
        self._get(sid, f"{repo or self.KIT}/pulls/{n}",
                  {"state": "open", "merged": False, "draft": False, "head": self.HEAD, "base": "main", **over},
                  self.PR_JQ)

    def _runs(self, sid, sha, conclusions, total=None, head=None):
        runs = [{"name": f"job {i}", "status": "completed" if c else "in_progress", "conclusion": c,
                 **({"head_sha": head} if head else {})} for i, c in enumerate(conclusions)]
        self._get(sid, f"{self.KIT}/commits/{sha}/check-runs",
                  {"total_count": len(runs) if total is None else total, "check_runs": runs},
                  self.CI_JQ.replace("conclusion}", "conclusion,head_sha}") if head else self.CI_JQ)

    def _reply(self, sid, text, blocked, why=""):
        rc, _, err = self._coord(sid, "mcp__hearthbot__post_message", {"text": text})
        if blocked:
            self.assertEqual(rc, 2, f"{text!r}: {err}")
            self.assertIn("RK_GUARD[LIVE_STATE_UNCHECKED]", err, text)
            self.assertIn(why, err, text)
        else:  # another gate may still want a records citation ("is open", "next step")
            self.assertNotIn("LIVE_STATE_UNCHECKED", err, text)
        return err

    INCIDENT_REPLY = ("Release 1.0.3 is merged to main, so the next step is the one only you can take: going public. "
                      "The repo is still private. SOURCE: project chat 2026-12-13 (PRE-ASK CHECK RUN).")

    def test_reg055_incident_replay_chat_read_is_not_a_live_check(self):
        sid = "sess-reg055-replay"
        rc, _, _ = self._coord(sid, "mcp__hearthbot__read_project_chat", {}, "PostToolUse",
                               {"content": [{"type": "text", "text": "2026-12-13: repo is still private"}]})
        self.assertEqual(rc, 0)
        self._reply(sid, self.INCIDENT_REPLY, True)
        # Even after the read, the reply is refused: the repository is public.
        self._get(sid, self.KIT, "false", ".private")
        self._reply(sid, "The next step is going public." + self.CITE, True, "says otherwise")

    def test_reg055_a_supporting_read_allows_the_claim(self):
        for i, (path, jq, out, text) in enumerate((
                (self.KIT, ".private", "false", "The repo is public (checked with gh api just now)."),
                (self.KIT, ".visibility", "public", "The example-kit repo is public."),
                (self.KIT, None, {"full_name": "example-org/example-kit", "private": True, "archived": False},
                 "The repo is still private and not archived."),
                (self.KIT + "/pulls/12", ".merged", "true", "PR 12 in example-kit is merged."),
                (self.KIT + "/pulls/12", "{state, merged}", {"state": "closed", "merged": True},
                 "[PR 12](https://github.com/example-org/example-kit/pull/12) is merged."),
                (self.KIT + "/pulls/12", "[.state,.draft]", ["open", True], "PR 12 is open and still a draft."),
                (self.KIT + "/pulls/12", None, {"number": 12, "state": "open", "merged": False,
                                                "base": {"ref": "main", "repo": {"full_name": "Example-Org/example-kit"}}},
                 "PR 12 is not merged yet."),
                (self.KIT + "/releases/tags/v1.0.3", "{tag_name,draft,published_at}",
                 {"tag_name": "v1.0.3", "draft": False, "published_at": "2026-12-13T00:00:00Z"},
                 "Release 1.0.3 is published."),
                (self.KIT + "/issues/7", ".state", "closed", "Issue 7 is closed."))):
            with self.subTest(text=text):
                self._get(f"sess-reg055-ok-{i}", path, out, jq)
                self._reply(f"sess-reg055-ok-{i}", text, False)

    # --- the thirteen cases of the plan

    def test_reg055_case01_a_read_of_another_repository(self):
        sid = "c1"
        self._get(sid, "repos/other-org/unrelated-repo", "unrelated-repo", ".name")
        self._reply(sid, "PR 12 in example-kit is merged.", True)
        sid = "c1b"  # the same number in another repository
        self._pr(sid, 12, repo="repos/other-org/unrelated-repo", merged=True, state="closed")
        for text in ("PR 12 in example-kit is merged.", "PR 12 is merged in example-kit.",
                     "example-org/example-kit#12 is merged.",
                     "https://github.com/example-org/example-kit/pull/12 is merged."):
            self._reply(sid, text, True, "nothing was read from")
        self._reply(sid, "PR 12 in unrelated-repo is merged.", False)
        self._pr(sid, 12)  # now two repositories were read, and the claim names neither
        self._reply(sid, "PR 12 is merged.", True, "name the repository")

    def test_reg055_case01_an_unnamed_repository_is_the_one_of_the_folder(self):
        coord = self.tmp / "coordinator"
        (coord / ".git").mkdir(parents=True)
        (coord / ".git" / "config").write_text(
            '[core]\n\tbare = false\n[remote "origin"]\n\turl = https://github.com/example-org/example-kit.git\n',
            encoding="utf-8")
        self._get("c1c", "repos/other-org/unrelated-repo", "false", ".private")
        self._reply("c1c", "The repo is public.", True, "example-org/example-kit")
        self._get("c1c", self.KIT, "false", ".private")
        self._reply("c1c", "The repo is public.", False)

    def test_reg055_case02_a_response_without_the_field(self):
        for i, (jq, out) in enumerate(((None, {}), (None, []), (None, ""), (None, {"title": "x"}),
                                       ("{merged}", {"merged": None}), (".merged", ""), (".title", "merged"),
                                       ("{state}", {"state": "closed"}), (".merged", "maybe"))):
            with self.subTest(jq=jq, out=out):
                self._get(f"c2-{i}", self.KIT + "/pulls/12", out, jq)
                self._reply(f"c2-{i}", "PR 12 is merged.", True)

    def test_reg055_case03_the_read_contradicts_the_claim(self):
        self._pr("c3", 1)
        self._reply("c3", "PR 1 is merged.", True, "says otherwise")
        self._reply("c3", "PR 1 is not merged yet, and it is open.", False)
        self._reply("c3", "PR 1 is closed.", True, "says otherwise")

    def test_reg055_case04_a_later_read_replaces_an_earlier_one(self):
        self._pr("c4", 1)
        self._reply("c4", "PR 1 is open.", False)
        self._pr("c4", 1, state="closed", merged=True)
        self._reply("c4", "PR 1 is open.", True, "says otherwise")
        self._reply("c4", "PR 1 is merged.", False)
        self._get("c4", self.KIT + "/pulls/1", "HTTP 404", ".merged", code=1)  # a failed later read
        self._reply("c4", "PR 1 is merged.", True)

    def test_reg055_case05_each_claim_in_a_sentence_needs_its_own_read(self):
        self._pr("c5", 1, state="closed", merged=True)
        self._reply("c5", "PR 1 is merged.", False)
        err = self._reply("c5", "PR 1 is merged and the release is published.", True)
        self.assertIn('"the release is published"', err)
        self.assertNotIn('"PR 1 is merged"', err)
        for text in ("PR 1 and PR 2 are merged.", "PRs 1 and 2 are merged.", "PR 1 is merged, and so CI is green.",
                     "PR 1 is merged; the repo is public.", "Merged PR 1 and PR 2."):
            self._reply("c5", text, True)

    def test_reg055_case06_an_implied_state_needs_a_read(self):
        text = "Next I'll delete the merged branch." + self.CITE
        self._reply("c6", text, True)
        self._pr("c6", 1)
        self._reply("c6", text, True, "says otherwise")
        self._pr("c6", 1, merged=True, state="closed")
        self._coord("c6", "mcp__hearthbot__read_thread", {}, "PostToolUse", {"content": [{"type": "text", "text": "x"}]})
        self._reply("c6", text, False)

    def test_reg055_case07_two_pull_requests_read_and_none_named(self):
        self._pr("c7", 1, merged=True, state="closed")
        self._reply("c7", "The PR is merged.", False)
        self._pr("c7", 2, merged=True, state="closed")
        self._reply("c7", "The PR is merged.", True, "name the one you mean")
        self._reply("c7", "PR 2 is merged.", False)

    def test_reg055_case08_a_repository_read_is_not_merge_proof(self):
        self._get("c8", self.KIT, {"full_name": "example-org/example-kit", "private": False, "archived": False})
        self._reply("c8", "PR 12 is merged.", True, "no read of pull request 12")
        self._reply("c8", "We merged the fix.", True)

    def test_reg055_case09_a_tag_read_is_not_proof_of_publication(self):
        self._get("c9", self.KIT + "/git/ref/tags/v1.0.3", self.HEAD, ".object.sha")
        for text in ("Release 1.0.3 is published.", "v1.0.3 is released.", "The tag v1.0.3 is published."):
            self._reply("c9", text, True, "no read of release")
        self._get("c9", self.KIT + "/releases/tags/v1.0.3", "true", ".draft")
        self._reply("c9", "v1.0.3 is released.", True, "says otherwise")

    def test_reg055_case10_ci_needs_every_check_run_of_the_current_head(self):
        ok = ["success"] * 6
        self._runs("c10", self.HEAD, ok)
        self._reply("c10", "CI is green.", True, "current commit is unknown")
        self._pr("c10", 1)
        for text in ("CI is green.", "PR 1 has 6 green checks.", "Checks on PR 1 passed.", "6 of 6 checks passed on PR 1."):
            self._reply("c10", text, False)
        self._reply("c10", "PR 1 has 7 green checks.", True)
        self._pr("c10", 1, head=self.OLD)  # the head moved; the runs belong to another commit
        self._reply("c10", "CI is green.", True, "current commit bbbbbbb")
        for i, (runs, total) in enumerate(((ok[:5], 6), (ok[:5] + ["failure"], None), (ok[:5] + [None], None),
                                           ([], None), (ok[:5] + ["skipped"], None))):
            with self.subTest(runs=runs, total=total):
                self._pr(f"c10-{i}", 1)
                self._runs(f"c10-{i}", self.HEAD, runs, total)
                self._reply(f"c10-{i}", "CI is green.", True)
        for query in ("?check_name=lint", "?status=completed", "?filter=all"):
            self._pr("c10-q" + query, 1)
            self._get("c10-q" + query, f"{self.KIT}/commits/{self.HEAD}/check-runs{query}",
                      {"total_count": 1, "check_runs": [{"status": "completed", "conclusion": "success"}]})
            self._reply("c10-q" + query, "CI is green.", True)

    def test_reg055_case11_a_read_from_before_compaction_is_forgotten(self):
        self._get("c11", self.KIT, "false", ".private")
        self._reply("c11", "The repo is public.", False)
        self._coord("c11", "", {}, "PreCompact")
        self._coord("c11", "mcp__hearthbot__read_thread", {}, "PostToolUse",
                    {"content": [{"type": "text", "text": "x"}]})
        self._reply("c11", "The context was compacted. The repo is public.", True)
        self._get("c11", self.KIT, "false", ".private")
        self._reply("c11", "The context was compacted. The repo is public.", False)

    def test_reg055_case12_a_qualifier_covers_only_its_own_clause(self):
        err = self._reply("c12", "PR 12 is merged and CI is green, not checked yet.", True)
        self.assertIn('"PR 12 is merged"', err)
        self.assertNotIn("CI is green", err)
        self._reply("c12", "PR 12 is merged and CI is green. The release notes: not checked yet.", True)
        self._reply("c12", "PR 12 is merged (not checked yet; going by STATE.md).", False)
        self._reply("c12", "The last chat post says the repo is still private; not checked yet.", False)
        self.assertNotIn("not checked yet", err)  # the gate never suggests a blanket qualifier

    def test_reg055_case13_the_third_try_passes_once_and_stays_unresolved(self):
        text = "PR 12 is merged."
        for expected in (2, 2, 0, 2):
            rc, _, err = self._coord("c13", "mcp__hearthbot__post_message", {"text": text})
            self.assertEqual(rc, expected, err)
        logged = [json.loads(ln) for ln in (self.state_dir / "rk_guard_audit.jsonl").read_text().splitlines()]
        passed = [r for r in logged if r["action"] == "ESCAPE_HATCH_BYPASS"]
        self.assertEqual([(r["code"], r["status"]) for r in passed], [("LIVE_STATE_UNCHECKED", "UNRESOLVED")])
        self.assertIn("no read" if "no read" in passed[0]["msg"] else "nothing was read", passed[0]["msg"])

    # --- what counts as a read, what counts as a claim

    def test_reg055_operations_that_establish_no_live_state(self):
        pub = json.dumps({"full_name": "example-org/example-kit", "private": False, "visibility": "public"})
        old = {"content": [{"type": "text", "text": pub}]}
        k = self.KIT
        cases = [("Bash", {"command": c}, {"stdout": pub, "stderr": "", "exit_code": 0}) for c in (
            "gh api --help", "gh repo list --limit 1", "gh issue list -R o/r --limit 1",
            "gh search repos rk-guard --limit 1", "echo remember to run gh api later", "git fetch --dry-run",
            "gh repo view --json visibility", "cat notes/release.md", f"echo gh api {k}", f"gh api {k} | cat",
            f"gh api {k} > out.json", f"gh api {k} && echo ok", f"gh api {k}; true", f"gh api $(echo {k})",
            f"gh api {k} -f private=false", f"gh api {k} -F private=false", f"gh api {k} --input body.json",
            f"gh api -X PATCH {k}", f"gh api --method=PATCH {k}", f"gh api {k} --cache 1h",
            f"gh api --hostname ghe.example.com {k}", f"gh api {k} --jq '\"false\"'", f"gh api {k} --jq '.private // false'",
            "gh api repos/{owner}/{repo}", "gh api user", f"GH_HOST=x gh api {k}", f"gh api {k} # note",
            f"gh api {k}\necho '{{}}'", f"gh api {k}/contents/records/STATE.md")]
        cases += [("mcp__github__get_file_contents", {"owner": "example-org", "repo": "example-kit",
                                                      "path": "records/STATE.md"}, old),
                  ("mcp__hearthbot__list_prs", {}, old), ("mcp__github__search_repositories", {"query": "x"}, old),
                  ("mcp__hearthbot__read_thread", {}, old)]
        for i, (tool, ti, resp) in enumerate(cases):
            with self.subTest(tool=tool, ti=ti):
                self._coord(f"nolive-{i}", tool, ti, "PostToolUse", resp)
                self._reply(f"nolive-{i}", "The repo is public.", True)

    def test_reg055_connector_reads_name_the_resource(self):
        body = {"number": 12, "state": "closed", "merged": True}
        resp = {"content": [{"type": "text", "text": json.dumps(body)}]}
        full = {"owner": "example-org", "repo": "example-kit", "pullNumber": 12}
        for i, (tool, ti, blocked) in enumerate((
                ("mcp__github__get_pull_request", full, False),
                ("mcp__github__pull_request_read", {**full, "method": "get"}, False),
                ("mcp__github__pull_request_read", {**full, "method": "get_comments"}, True),
                ("mcp__github__get_pull_request", {"pullNumber": 12}, True),
                ("mcp__github__get_pull_request", {**full, "pullNumber": 13}, True),
                ("mcp__notes__get_pull_request", full, True))):
            with self.subTest(tool=tool, ti=ti):
                self._coord(f"conn-{i}", tool, ti, "PostToolUse", resp)
                self._reply(f"conn-{i}", "PR 12 is merged.", blocked)
        env = {**self.base_env, "RK_GUARD_ENABLED": "1", "RK_LIVE_CHECK_TOOLS": "mcp__notes__get_pull_request"}
        self._coord("conn-env", "mcp__notes__get_pull_request", full, "PostToolUse", resp, env)
        self._reply("conn-env", "PR 12 is merged.", False)

    def test_reg055_a_write_to_github_makes_earlier_reads_stale(self):
        for i, (tool, ti) in enumerate((
                ("Bash", {"command": "git add -A && git commit -m x && git push -u origin feature"}),
                ("Bash", {"command": "gh pr close 1"}),
                ("Bash", {"command": f"gh api -X PATCH {self.KIT}/pulls/1 -f state=closed"}),
                ("Bash", {"command": f"gh api {self.KIT}/pulls/1 \\\n  -f state=closed"}),
                ("mcp__github__merge_pull_request", {"owner": "example-org", "repo": "example-kit", "pullNumber": 1}))):
            with self.subTest(tool=tool, ti=ti):
                self._pr(f"stale-{i}", 1)
                self._reply(f"stale-{i}", "PR 1 is open.", False)
                self._coord(f"stale-{i}", tool, ti, "PostToolUse", {"stdout": "ok", "exit_code": 0})
                self._reply(f"stale-{i}", "PR 1 is open.", True)

    def test_reg055_wording_table(self):
        claims = ("We merged the fix.", "main now has the fix.", "Checks on PR 1 passed.", "PR 1 has 6 green checks.",
                  "The release v1.0.3 exists.", "The rk-guard repository went public.",
                  "Version 1.0.3 was released on 2026-12-13 and is installed on the account.",
                  "Your records repo is private, which is right.", "PR 1 is \"merged\".", "PR 1: merged",
                  "CI: green", "| PR 1 | merged |", "**PR 1** is merged.", "PR 1 isn't merged.",
                  "PR 1 was checked. It is merged.", "The repo is no longer private.",
                  "None of the PRs are merged.", "PR 1, which fixes the hook, is merged.", "It was pushed to main.",
                  "The site is live.", "PR 1 is merged, right?", "If you agree, PR 1 is merged.",
                  "Please make the repo public.", "The deployment failed.", "CI is failing.",
                  "The PR has been squash-merged.", "Everything is merged.", "PR 1 \u2192 merged", "PR 1 has landed.",
                  "The fix is on main.", "PR 1's status is merged.", "example-kit is public.",
                  "The repository has already been made public.", "They're all merged: PR 1, PR 2.")
        others = ("If the PR is merged, I will update the notes.", "Is the repo public?",
                  "You wrote yesterday: \"the repo is still private\".",
                  "The repository name is rk-guard and the plugin is installed.", "The plugin was installed last week.",
                  "I drafted the lesson and the new rule.", "The plan is open to changes and the draft reads well.",
                  "Once PR 1 is merged, I will tag it.", "I will merge PR 1 tomorrow.", "PR 1 will be merged by you.",
                  "An open PR needs a review.", "I merged the two files.", "All 139 tests pass.",
                  "Open the PR and press Merge.", "The release notes are open in the editor.",
                  "The repo was private last week.", "> The repo is private.", "```\nPR 1 is merged\n```",
                  "The PR should be merged after your review.", "PR 1's title is wrong.", "The build is broken.",
                  "The two lists are merged.")
        for blocked, texts in ((True, claims), (False, others)):
            for i, text in enumerate(texts):
                with self.subTest(text=text):
                    rc, _, err = self._coord(f"words-{blocked}-{i}", "mcp__hearthbot__post_message", {"text": text})
                    self.assertEqual("LIVE_STATE_UNCHECKED" in err, blocked, err)

    def test_reg055_a_long_reply_is_checked_in_time(self):
        # The host stops a hook after 15 seconds, and a stopped hook checks nothing.
        for i, unit in enumerate(("PR 1, ", "- PR 1: ", " ", "\n", "x.y/", "[", "\n >", '"PR 1 is merged" ')):
            with self.subTest(unit=unit):
                text = unit * (30000 // len(unit)) + "\n\nPR 1 is merged"
                start = time.monotonic()
                self._reply(f"long-{i}", text, True)
                self.assertLess(time.monotonic() - start, 8)

    def test_reg055_a_huge_command_or_answer_does_not_stop_the_hook(self):
        for i, (cmd, out) in enumerate((("gh api " * 8000, "x"), ("git " * 15000, "x"),
                                        (f"gh api {self.KIT}/pulls/1", '{"a":' * 20000 + "1" + "}" * 20000))):
            with self.subTest(cmd=cmd[:40]):
                self._pr(f"huge-{i}", 1)
                start = time.monotonic()
                rc, _, err = self._coord(f"huge-{i}", "Bash", {"command": cmd}, "PostToolUse",
                                         {"stdout": out, "exit_code": 0})
                self.assertEqual(rc, 0, err[-300:])
                self.assertLess(time.monotonic() - start, 8)
        self._reply("huge-2", "PR 1 is open.", True)  # an answer nobody can read supports nothing

    # --- found by the outside review of 74e4088

    def test_reg055_repeated_words_do_not_stall_the_hook(self):
        for i, text in enumerate(("PR 1 is " + "both " * 40 + "very merged.", "PR 1: " + "both " * 40 + "very merged.",
                                  "It is " + "no longer still not " * 30 + "x merged.",
                                  "PR 1 is not " + "ever " * 40 + "x merged.",
                                  "PR 1 was closed without " + "ever " * 40 + "x being merged.")):
            with self.subTest(text=text[:30]):
                start = time.monotonic()
                self._coord(f"rep-{i}", "mcp__hearthbot__post_message", {"text": text})
                self.assertLess(time.monotonic() - start, 5)

    def test_reg055_a_filter_cannot_move_a_value_to_another_field(self):
        for i, (path, jq, out, claim) in enumerate((
                (self.KIT, "{x: .private, x: .archived}", {"x": False}, "The repository is public."),
                (f"{self.KIT}/pulls/1", "{x: .merged, x: .draft}", {"x": True}, "PR 1 is merged."),
                (f"{self.KIT}/pulls/1", "{x: .merged_at, x: .state}", {"x": "open"}, "PR 1 is merged."),
                (f"{self.KIT}/pulls/1", "{merged_at: .merged_at, merged_at: .title}", {"merged_at": "x"},
                 "PR 1 is merged."))):
            with self.subTest(jq=jq):
                self._get(f"dup-{i}", path, out, jq)
                self._reply(f"dup-{i}", claim, True)

    def test_reg055_deployment_states_are_told_apart(self):
        true_for = {"success": ("Deployment 42 succeeded.", "The site is live.", "The deployment has not failed.",
                                "The deployment is not pending."),
                    "failure": ("Deployment 42 failed.", "The deployment is not live."),
                    "error": ("The deployment failed.",),
                    "pending": ("The deployment is pending.", "The deployment has not failed."),
                    "in_progress": ("The deployment is pending.",)}
        false_for = {"success": ("Deployment 42 failed.", "The deployment is pending."),
                     "failure": ("The deployment is not failing.", "The site is live.", "The deployment is pending.",
                                 "Deployment 42 succeeded."),
                     "error": ("The deployment has not failed.",),
                     "pending": ("The deployment failed.", "The site is live."),
                     "made-up": ("The deployment failed.", "The site is live.", "The deployment is not live.")}
        for table, blocked in ((true_for, False), (false_for, True)):
            for state, texts in table.items():
                for i, text in enumerate(texts):
                    with self.subTest(state=state, text=text):
                        sid = f"dep-{state}-{blocked}-{i}"
                        self._get(sid, f"{self.KIT}/deployments/42/statuses", [{"state": state}])
                        self._reply(sid, text, blocked)

    def test_reg055_empty_or_odd_answers_prove_nothing(self):
        pr, rel = f"{self.KIT}/pulls/1", f"{self.KIT}/releases/tags/v1.0.3"
        for i, (path, jq, out, claim) in enumerate((
                (pr, ".merged_at", "", "PR 1 is not merged."), (pr, ".merged_at", "null", "PR 1 is not merged."),
                (pr, ".merged_at", "maybe", "PR 1 is merged."), (pr, "{merged_at}", {"merged_at": None},
                                                                "PR 1 is not merged."),
                (rel, ".draft", "", "The release v1.0.3 exists."),
                (rel, "{draft}", {"draft": None}, "The release v1.0.3 exists."),
                (rel, ".published_at", "maybe", "The release v1.0.3 exists."),
                (rel, "{draft,published_at}", {"draft": False, "published_at": "x"}, "The release v1.0.3 is published."),
                (self.KIT, "{private,visibility}", {"private": True, "visibility": "public"}, "The repo is public."),
                (f"{self.KIT}/actions/runs/123", "{status,conclusion}", {"status": "completed", "conclusion": None},
                 "Run 123 failed."))):
            with self.subTest(jq=jq, out=out):
                self._get(f"odd-{i}", path, out, jq)
                self._reply(f"odd-{i}", claim, True)
        self._get("odd-a", pr, {"state": "open", "merged_at": None}, "{state,merged_at}")
        self._reply("odd-a", "PR 1 is not merged.", False)
        self._get("odd-b", pr, "2026-12-26T20:11:54Z", ".merged_at")
        self._reply("odd-b", "PR 1 is merged.", False)
        self._get("odd-c", rel, "false", ".draft")
        self._reply("odd-c", "The release v1.0.3 exists.", False)

    def test_reg055_unnamed_ci_is_about_a_branch_or_pull_request(self):
        self._runs("ref-tag", "v1.0.3", ["success"])
        self._reply("ref-tag", "CI is green.", True)
        self._runs("ref-main", "main", ["success"], head=self.HEAD)
        self._reply("ref-main", "CI is green.", False)
        self._get("ref-main", f"{self.KIT}/branches/main", {"name": "main", "commit": {"sha": self.HEAD}})
        self._reply("ref-main", "CI is green.", False)
        self._pr("ref-bool", 1)
        self._get("ref-bool", f"{self.KIT}/commits/{self.HEAD}/check-runs",
                  {"total_count": True, "check_runs": [{"name": "x", "status": "completed", "conclusion": "success"}]},
                  self.CI_JQ)
        self._reply("ref-bool", "CI is green.", True)

    def test_reg055_true_replies_after_a_read_pass(self):
        self._get("true", self.KIT, "false", ".private")
        self._pr("true", 1)
        self._runs("true", self.HEAD, ["success"])
        for text in ("No need to make the repository public \u2014 it is already public.",
                     "You do not need to make the repo public.", "PR 1 is open for follow-up.",
                     "The repo is public for end-to-end testing.", "CI is green on self-hosted runners.",
                     "PR 1 is open in read-only mode.", "The repo is public for day-to-day work.",
                     "PR 1 in example-kit is open.", "CI is green for example-kit."):
            with self.subTest(text=text):
                self._reply("true", text, False)
        for text in ("PR 1 in other-kit is open.", "CI is green for other-kit.", "The repo is public in other-org/kit.",
                     "The next step is to make the repo public."):
            with self.subTest(text=text):
                self._reply("true", text, True)

    def test_reg055_a_condition_or_contraction_does_not_hide_a_claim(self):
        for i, text in enumerate((
                "I don't know if it helps but PR 1 is merged.", "I checked whether it works and PR 1 is merged.",
                "I am assuming the tests pass and PR 1 is merged.", "The release v1.0.4 doesn't exist.",
                "The branch feature-x doesn't exist.", "The checks didn't pass.", "CI doesn't pass.",
                "PR 1 didn't pass CI.", "The checks don\u2019t pass.")):
            with self.subTest(text=text):
                self._reply(f"hide-{i}", text, True)
        for i, text in enumerate(("If the PR is merged and CI is green, I will tag it.",
                                  "Tell me if PR 1 is merged and CI is green.", "CI doesn't need to pass first.",
                                  "If PR 1 is merged but CI is red, tell me.")):
            with self.subTest(text=text):
                self._reply(f"cond-{i}", text, False)

    def test_reg055_more_ways_to_write_to_github_make_reads_stale(self):
        for i, cmd in enumerate(("gh pr -R example-org/example-kit close 1", "gh pr revert 1",
                                 "gh -R example-org/example-kit pr merge 1", "gh pr --repo=example-org/example-kit reopen 1",
                                 "curl -X POST https://api.github.com/repos/example-org/example-kit/pulls",
                                 "curl https://api.github.com/repos/example-org/example-kit/pulls -d '{}'")):
            with self.subTest(cmd=cmd):
                self._pr(f"wr-{i}", 1)
                self._bash(f"wr-{i}", cmd, "ok")
                self._reply(f"wr-{i}", "PR 1 is open.", True)
        self._pr("wr-read", 1)
        self._bash("wr-read", "gh pr -R example-org/example-kit view 1", "ok")
        self._reply("wr-read", "PR 1 is open.", False)

    def test_reg055_counts_and_short_names_must_match(self):
        self._pr("cnt", 1)
        self._runs("cnt", self.HEAD, ["success"])
        self._reply("cnt", "PR 1 has 1 passing check run.", False)
        for text in ("PR 1 has 6 passing check runs.", "PR 1 has 6 green workflows."):
            self._reply("cnt", text, True)
        self._runs("cnt", self.HEAD, ["success", "success", "failure"])
        self._reply("cnt", "1 of 3 checks failed on PR 1.", False)
        for text in ("2 checks failed on PR 1.", "2 of 3 checks failed on PR 1."):
            self._reply("cnt", text, True)
        kit = self.tmp / "forked"
        (kit / ".git").mkdir(parents=True)
        (kit / ".git" / "config").write_text('[remote "origin"]\n\turl = https://github.com/example-org/example-kit.git\n')
        env = {**self.base_env, "RK_GUARD_ENABLED": "1"}
        for repo, blocked in (("other-org", True), ("example-org", False)):
            base = {"session_id": f"fork-{repo}", "cwd": str(kit)}
            run_hook({**base, "hook_event_name": "PostToolUse", "tool_name": "Bash",
                      "tool_input": {"command": f"gh api repos/{repo}/example-kit --jq .private"},
                      "tool_response": {"stdout": "false", "exit_code": 0}}, str(kit), env)
            for text in ("The example-kit repo is public.", "example-kit is public."):
                with self.subTest(repo=repo, text=text):
                    _, _, err = run_hook({**base, "hook_event_name": "PreToolUse",
                                          "tool_name": "mcp__hearthbot__post_message", "tool_input": {"text": text}},
                                         str(kit), env)
                    self.assertEqual("LIVE_STATE_UNCHECKED" in err, blocked, err)

    def test_reg055_ordinary_replies_are_not_claims(self):
        for i, text in enumerate((
                "main has a README.md and three test suites.", "main contains the starter kit.",
                "Before merging PR 1, make sure CI is green.", "Don't assume CI is green.", "Keep the repo private.",
                "The HTML tag exists in docs/index.html.", "A local git tag exists in this workspace.",
                "The checks in test_repository.py passed.", "The website layout is broken on mobile.")):
            with self.subTest(text=text):
                self._reply(f"plain-{i}", text, False)
        for i, text in enumerate(("main contains the fix.", "I made sure that CI is green.", "main has PR 1.",
                                  "I kept checking; the repo is private.",
                                  "Keep in mind PR 1 is merged.", "Check it yourself: PR 1 is merged.")):
            with self.subTest(text=text):
                self._reply(f"claim-{i}", text, True)

    # --- the second outside review of this gate (2026-12-27): every excuse must belong to the words it excuses

    def _facts(self, good=True, passed=None, failed=None, pending=0):
        """What reads of example-kit returned: all well (public, merged, green), or the opposite."""
        passed = (3 if good else 2) if passed is None else passed
        failed = (0 if good else 1) if failed is None else failed
        return self._read(("repo", "", {"public": good, "archived": False}),
                          self._one_pr(good, not good), ("release", "v1.0.3", {"published": good, "exists": True}),
                          ("ci", self.HEAD, {"total": passed + failed + pending, "passed": passed, "failed": failed,
                                             "pending": pending, "head": self.HEAD}))

    def _one_pr(self, merged, is_open, n="1"):
        return ("pr", n, {"merged": merged, "open": is_open, "draft": False, "head": self.HEAD, "base_ref": "main"})

    def _read(self, *rows):
        """What reads of example-kit returned: (kind, id, fields) for each resource read."""
        now, kit = self._hook().utc_iso(), "example-org/example-kit"
        return {"live_facts": {f"{kit}|{kind}|{rid}": {
            "repo": kit, "kind": kind, "id": rid, "path": "x", "utc": now,
            "fields": {k: [v, now] for k, v in fields.items()}} for kind, rid, fields in rows}}

    def _hook(self):
        cls = type(self)
        if not hasattr(cls, "_module"):
            cls._module = _load_hook_module()
        return cls._module

    def _table(self, facts, blocked, texts):
        for text in texts:
            with self.subTest(text=text):
                self.assertEqual(bool(self._hook().check_live_claims(text, facts, str(self.tmp))), blocked, text)

    def test_reg055_sentences_around_a_claim_never_excuse_it(self):
        pairs = (("PR 1 is merged", "PR 1 is not merged"), ("the repo is public", "the repo is still private"),
                 ("CI is green", "CI is not green"), ("we merged PR 1", "we have not merged PR 1"),
                 ("the release v1.0.3 is published", "the release v1.0.3 is not published yet"),
                 ("the checks on PR 1 passed", "the checks on PR 1 did not pass"), ("PR 1 is closed", "PR 1 is open"))
        leads = ("No problem", "Not a problem", "There is no doubt", "Without delay", "No need to wait",
                 "No blockers are left", "Make sure to update the docs", "Keep the README short",
                 "Ensure everything is clean", "Verify that tests run", "Check that the build works",
                 "Don't assume the worst", "Never claim victory early", "Leave the comments alone",
                 "I don't know if it helps", "I asked if the repo needs docs", "I looked when you asked",
                 "Any change that helps is welcome", "The docs are not finished", "The plan was wrong last week")
        joins = (", and ", ",", "; ", ": ", " \u2014 ", ". ", " and ", " but ", " - ")
        conditions = ("If you missed it", "When you asked", "After the review", "Once more", "Assuming nothing changed")
        around = (["{}."] + [lead + j + "{}." for lead in leads for j in joins]
                  + [c + j + "{}." for c in conditions for j in (", ", ": ", " \u2014 ", " ")]
                  + ["{}, no need to worry.", "{} without problems.", "{}, and I did not touch main.",
                     "{}, but the tag is not checked yet.", "{}, right?", "{} for customer-facing pages.",
                     "Which means {}.", "Should I tag it now that {}?", "The log you provided shows {}."])
        g, wrong, count = self._hook(), [], 0
        states = {True: self._facts(True), False: self._facts(False)}
        for said, denied in pairs:
            for frame in around:
                for good, claim in ((True, said), (False, denied)):
                    text = frame.format(claim)
                    count += 1
                    for facts, blocked in (({"live_facts": {}}, True), (states[good], False), (states[not good], True)):
                        if bool(g.check_live_claims(text, facts, str(self.tmp))) != blocked:
                            wrong.append((blocked, text))
        self.assertGreater(count, 2500)
        self.assertEqual(wrong, [], f"{len(wrong)} of {count} sentences")

    def test_reg055_a_name_made_of_ordinary_words_is_still_a_name(self):
        good = self._facts()
        for name in ("back-end", "pre-commit", "sign-in", "multi-agent", "read-docs", "cross-repo", "time-tracker",
                     "self-host", "high-score", "other_kit", "next.js", "docs-site"):
            self._table(good, True, [t.format(name) for t in (
                "PR 1 in {} is merged.", "PR 1 is merged in {}.", "PR 1 is merged, in {}.", "PR 1 ({}) is merged.",
                "PR 1 is merged ({}).", "{}: PR 1 is merged.", "{}'s PR 1 is merged.", "We merged {}'s PR 1.",
                "The {} PR is merged.", "{} CI is green.", "CI is green for {}.", "The repo is public in {}.",
                "The {} repo is public.", "The repo {} is public.", "{} is public.", "{}#1 is merged.",
                "The release v1.0.3 of {} is published.", "The checks on PR 1 in {} passed.")])
        self._table(good, True, ("PR 1 in backend is merged.", "The backend repo is public.",
                                 "The repo called backend is public."))
        self._table(good, False, (
            "PR 1 in example-kit is merged.", "example-kit's PR 1 is merged.", "PR 1 (example-kit) is merged.",
            "example-kit#1 is merged.", "CI is green for example-kit.", "PR 1 is merged for bug-fixing.",
            "The repo is public for code-review.", "CI is green for test-coverage.", "The follow-up PR 1 is merged.",
            "CI is green for customer-facing pages.", "PR 1 is merged in full.", "PR 1 is merged in time for you."))
        self._table({"live_facts": {}}, True, ("example-kit#1 is merged.", "example-kit is public."))

    def test_reg055_an_unrelated_no_does_not_excuse_going_public(self):
        self._table({"live_facts": {}}, True, (
            "There is no doubt that the next step is going public.", "No problem, the next step is making the repo public.",
            "There is no reason to wait: next step is going public.",
            "We have no blockers left, so the next step is going public.",
            "Not a problem \u2014 next step is going public.", "Without delay, make the repository public.",
            "No need to wait; make the repo public.", "I see no reason not to make the repo public.",
            "Don't wait to make the repo public.", "Don't forget to make the repo public.",
            "Before going public, get a review."))
        self._table({"live_facts": {}}, False, (
            "No need to make the repository public.", "You do not need to make the repo public.",
            "Don't make the repo public.", "There is no reason to make the repo public.",
            "Never make the repo public."))

    def test_reg055_an_instruction_excuses_only_its_own_state(self):
        self._table({"live_facts": {}}, True, (
            "Make sure to update the docs and PR 1 is merged.", "Keep the README short and PR 1 is merged.",
            "Ensure everything is clean and the repo is public.", "Verify that tests run and PR 1 is merged.",
            "Check that the build works and CI is green.", "Don't assume the worst and PR 1 is merged.",
            "Never claim victory early and the release v1.0.4 is published.", "Leave it, PR 1 is merged.",
            "Leave the comments alone and PR 1 is merged.", "Keep the plan since PR 1 is merged.",
            "Verify the docs because PR 1 is merged."))
        self._table({"live_facts": {}}, False, (
            "Make sure PR 1 and PR 2 are merged.", "Make sure that the repo is private.", "Ensure the repo stays private.",
            "Check that CI is green.", "Verify that PR 1 is merged.", "Keep PR 1 open.", "Leave PR 1 open.",
            "Don't say PR 1 is merged."))

    def test_reg055_checks_of_another_commit_do_not_count_for_a_branch(self):
        texts = ("CI is green.", "Checks on main passed.")

        def branch(sid, sha):
            self._get(sid, f"{self.KIT}/branches/main", {"name": "main", "commit": {"sha": sha}})

        for i, (steps, blocked) in enumerate((
                (("ci-a", "branch-b"), True), (("branch-b", "ci-a"), True), (("ci-a", "branch-a"), False),
                (("branch-a", "ci-a"), False), (("ci", "branch-a"), True), (("branch-a", "ci"), False),
                (("branch-a", "ci", "branch-b"), True), (("ci-mixed",), True), (("ci-a",), False))):
            sid = f"sha-{i}"
            for step in steps:
                if step == "ci-mixed":
                    self._get(sid, f"{self.KIT}/commits/main/check-runs", {"total_count": 2, "check_runs": [
                        {"head_sha": sha, "status": "completed", "conclusion": "success"}
                        for sha in (self.HEAD, self.OLD)]})
                elif step.startswith("ci"):
                    self._runs(sid, "main", ["success"], head=self.HEAD if step == "ci-a" else None)
                else:
                    branch(sid, self.HEAD if step == "branch-a" else self.OLD)
            for text in texts:
                with self.subTest(steps=steps, text=text):
                    self._reply(sid, text, blocked)

    def test_reg055_a_newer_branch_commit_outdates_the_pull_request(self):
        full = {"number": 1, "state": "open", "merged": False, "head": {"sha": self.HEAD, "ref": "fix/x"},
                "base": {"ref": "main"}}
        self._get("moved", f"{self.KIT}/pulls/1", full)
        self._runs("moved", self.HEAD, ["success"])
        self._reply("moved", "CI is green on PR 1.", False)
        self._get("moved", f"{self.KIT}/branches/fix/x", {"name": "fix/x", "commit": {"sha": self.OLD}})
        self._reply("moved", "CI is green on PR 1.", True)

    def test_reg055_check_counts_are_compared_with_the_read(self):
        self._table(self._facts(False), True, (
            "2 checks on PR 1 failed.", "2 checks failed on PR 1.", "Two checks on PR 1 failed.",
            "All checks on PR 1 failed.", "Every check on PR 1 failed.", "None of the checks on PR 1 passed.",
            "Not one check on PR 1 passed.", "3 checks on PR 1 passed.", "CI is 3/3 green.", "Checks: 3/3 passed.",
            "Nothing failed on PR 1.", "All six passed on PR 1.", "CI passed on 12/26."))
        self._table(self._facts(False), False, (
            "1 of 3 checks failed on PR 1.", "One check on PR 1 failed.", "Not all checks on PR 1 passed.",
            "Not every check on PR 1 passed.", "2 of the 3 checks on PR 1 passed.", "CI: 2/3 green."))
        self._table(self._facts(), False, (
            "CI passed on 12/26.", "PR 1 passed on 12/26.", "3/3 checks passed on PR 1.", "CI is green (3/3).",
            "PR 1 has zero failing checks.", "0 checks failed on PR 1.", "No checks failed on PR 1."))
        self._table(self._facts(True, 2, 0, 1), True, ("CI is green.", "No checks failed on PR 1."))
        self._table(self._facts(False, 0, 3), False, ("All checks failed on PR 1.", "None of the checks passed on PR 1."))

    def test_reg055_a_not_must_belong_to_the_state(self):
        self._table(self._facts(False), True, (
            "Not a problem, we merged PR 1.", "PR 1 is not big and is merged.", "PR 1, which is not big, is merged.",
            "PR 1 is not open but merged.", "The repo is not archived and is public.",
            "It is not true that PR 1 is open.", "I can't say PR 1 is open.", "PR 1 has not been left open.",
            "PR 1 is neither open nor draft.", "PR 1 doesn't seem to be open.", "No check on PR 1 is red."))
        self._table(self._facts(), True, (
            "PR 1 is neither merged nor closed.", "PR 1 isn't quite merged.", "PR 1 doesn't seem to be merged.",
            "PR 1 is anything but merged.", "PR 1 is far from merged.", "PR 1 is not even closed.",
            "No check on PR 1 is green.", "None of the three checks passed on PR 1."))
        self._table(self._facts(), False, (
            "PR 1 is not open.", "PR 1 isn't open anymore.", "The repo is no longer private.", "PR 1 is not a draft.",
            "PR 1 is neither open nor draft.", "No check on PR 1 is red.", "None of the three checks failed on PR 1.",
            "PR 1 is not (yet) open.", "PR 1 doesn't seem to be open.", "PR 1 is merged, not merely closed.", "I have not touched anything since PR 1 was merged."))

    def test_reg055_one_read_does_not_speak_for_all(self):
        self._table(self._facts(), True, (
            "All PRs are merged.", "Every PR is merged.", "There are no open PRs.", "We merged PRs 1, 2 and 3.",
            "Merged PRs 1, 2 and 3.", "PRs 1, 2 and 3 are merged.", "Open PRs: 1, 2", "All repos are public."))
        self._table(self._facts(), False, ("Both PRs are ready for you.", "PR 1 is merged, so nothing is open for you."))

    def test_reg055_a_question_list_or_condition_can_hold_a_claim(self):
        self._table({"live_facts": {}}, True, (
            "Should I tag it now that PR 1 is merged?", "Did you know that PR 1 is merged?",
            "Can I tag it: PR 1 is merged?", "Open: PR 1", "Open PRs: 1, 2", "Merged: PR 1.",
            "PR 1 is a change that is merged.", "Note if needed: PR 1 is merged.",
            "I checked when you asked: PR 1 is merged.", "Assuming local tests pass \u2014 PR 1 is merged.",
            "I asked if the repo needs docs and PR 1 is merged.", "If you have time (PR 1 is merged) look at it.",
            "After PR 1 was merged, I ran the tests.", "The screenshot you provided shows PR 1 is merged."))
        self._table({"live_facts": {}}, False, (
            "Is PR 1 merged?", "Quick question: is PR 1 merged?", "Tell me if you want PR 1 merged.",
            "If you see that PR 1 is merged, stop.", "Once the checks on PR 1 pass I will tell you.",
            "After PR 1 is merged CI runs again.", "When all six checks are green, press Merge.",
            "A PR that is merged cannot be reopened."))

    def test_reg055_other_words_for_a_state(self):
        texts = ("PR 1 is approved and merged.", "PR 1 was reviewed and then merged.", "PR 1 was marked as merged.",
                 "GitHub shows PR 1 as merged.", "PR 1 status: merged", "PR 1 is safely merged.", "PR 1 is in main.",
                 "The repo was switched to public.", "You switched the repo to public.", "The repository visibility: public",
                 "The repo is open to the public.", "CI came back green.", "CI finished green.", "All green on PR 1.",
                 "v1.0.3 is out.", "Release v1.0.3 has shipped.", "PR 1? Merged.", "PR 1 was closed yesterday.",
                 "The merged PR is PR 1.", "PR 1 is a merged PR.", "The main branch has PR 1.",
                 "GitHub Actions passed on PR 1.", "PR 1 [merged] is done.", "PR 1 has always been merged.",
                 "PR 1 seems to be merged.", "PR 1 appears merged.", "PR 1 turned out to be merged.", "PR 1 is, as far as I can see, merged.",
                 "PR 1 is, as the page shows, merged.", "PR 1 is \u2014 finally \u2014 merged.", "PR 1 is 100% merged.", "PR 1 is confirmed to be merged.",
                 "PR 1 is once again closed.", "PR 1 is done: merged.", "PR 1 must be merged by now.", "PR 1 shows as merged.",
                 "The repo is not non-public.", "example-kit: public", "Status: example-kit public")
        self._table({"live_facts": {}}, True, texts)
        self._table(self._facts(False), True, texts)
        self._table(self._facts(), False, texts)

    def test_reg055_more_ordinary_replies_are_not_claims(self):
        self._table({"live_facts": {}}, False, (
            "Our approval workflows passed.", "These local workflows are broken.", "The XML tag exists in feed.xml.",
            "The git tag exists locally.", "The local website is broken.", "The repo should be changed to private.",
            "The repo will be made public.", "PR 1 will be merged by you.", "Nothing merges without you.",
            "PR 1 is big, and open questions remain.", "The two failing tests are fixed.", "Don't merge PR 1 yet.",
            "It is an open question.", "PR 1 has one question open.", "The repo has a folder marked private.",
            "PR 1 is ready: keep the page open.", "PR 1 is in good shape.", "All 94 tests passed.",
            "main changes only through a pull request that passes its checks."))

    def test_reg055_contradictory_answers_and_uploads(self):
        for i, over in enumerate(({"merged": True, "state": "open"}, {"merged": False, "merged_at": "2026-12-26T20:11:54Z"},
                                  {"merged": True, "merged_at": None, "state": "closed"})):
            body = {"number": 1, "state": "closed", "head": {"sha": self.HEAD}, "base": {"ref": "main"}, **over}
            self._get(f"contra-{i}", f"{self.KIT}/pulls/1", body)
            for text in ("PR 1 is merged.", "PR 1 is not merged."):
                with self.subTest(over=over, text=text):
                    self._reply(f"contra-{i}", text, True)
        url = f"https://api.github.com/{self.KIT}/pulls/1"
        for i, (cmd, stale) in enumerate((
                (f"curl --upload-file body.json {url}", True), (f"curl -sT body.json {url}", True),
                (f"curl -sXPATCH {url}", True), (f"wget --method=PATCH --body-data=x {url}", True),
                (f"wget --post-file=body.json {url}", True), (f"curl -fsSL {url}", False))):
            with self.subTest(cmd=cmd):
                self._pr(f"up-{i}", 1)
                self._bash(f"up-{i}", cmd, "ok")
                self._reply(f"up-{i}", "PR 1 is open.", stale)

    # --- the third outside review of this gate (2026-12-27)

    def test_reg055_one_read_does_not_speak_for_every_branch_issue_or_deployment(self):
        merged = self._read(self._one_pr(True, False))
        for facts in ({"live_facts": {}}, merged, self._read(self._one_pr(False, True))):
            self._table(facts, True, (
                "All branches are merged.", "Every branch is merged.", "Both branches are merged.",
                "The branches are merged.", "All of the branches are merged.", "The branches have all been merged.",
                "Every feature branch is merged.", "All open branches have been merged.", "No branch is merged.",
                "None of the branches are merged.", "All branches were merged into main.", "We merged both branches.",
                "Every one of the branches is merged.", "There are unmerged branches."))
        self._table(merged, False, ("The branch is merged.", "The feature branch is merged."))
        for facts in ({"live_facts": {}}, self._facts(), self._facts(False)):
            self._table(facts, True, (
                "Every merged PR is closed.", "Each remaining PR is merged.", "Every repo is public.",
                "Every earlier PR is merged.", "Every docs PR is merged.", "No draft PR is open.",
                "CI is green on all PRs.", "CI is green on every PR.", "All checks passed on both PRs.",
                "CI is green on all branches."))
        for facts in ({"live_facts": {}}, self._read(("issue", "7", {"open": False})),
                      self._read(("issue", "7", {"open": True}))):
            self._table(facts, True, (
                "All issues are closed.", "There are no open issues.", "Every issue is closed.", "No issues are open.",
                "Both issues are closed.", "The issues are all closed.", "All GitHub issues are closed.",
                "We closed all issues.", "There are no open issues in example-kit.", "No open issues remain.",
                "There aren't any open issues.", "There are two open issues.", "I see two open issues on GitHub.",
                "The open issues are all closed.", "We closed both issues.",
                "I looked at all issues. They are closed."))
        for ok in (True, False):
            facts = self._read(("deployment", "5", {"published": ok, "passed": ok, "failed": not ok, "pending": False}))
            self._table(facts, True, (
                "All deployments succeeded.", "Every deployment succeeded.", "Both deployments failed.",
                "The deployments succeeded.", "No deployments failed.", "All three Vercel deployments succeeded."))
            self._table(facts, not ok, ("The deployment succeeded.", "Deployment 5 succeeded.",
                                        "The deployment did not fail."))
            self._table(facts, ok, ("The deployment did not succeed.", "The deployment failed."))
        self._table({"live_facts": {}}, True, ("All deployments succeeded.",))
        self._table({"live_facts": {}}, False, (
            "There are no open issues with the plan.", "The reviewer found no open issues in the plan.",
            "I will issue the card tomorrow.", "The bank's branches are closed today.",
            "The pricing issues are still open.",
            "There are two open issues: the domain and the logo.", "We have two open issues to settle.",
            "Closed issues stay searchable.", "All closed issues stay searchable.", "The open issues are fixed.",
            "I will look at the open issues next.", "The two open issues are listed in the plan.",
            "I fixed both open issues.", "I deleted the merged branches.", "The failed deployments are old.",
            "These issues are still open: the domain and the logo.",
            "Merged branches are deleted automatically.",
            "We use blue-green deployments.", "Deployments succeed once the token is set.",
            "I inspect live websites and external services and change nothing there."))

    def test_reg055_all_issues_or_branches_named_on_the_way_are_not_the_subject(self):
        closed, merged = self._read(self._one_pr(False, False)), self._read(self._one_pr(True, False))
        self._table(closed, False, (
            "The issues are fixed and PR 1 is closed.", "PR 1 fixes all issues and is closed.",
            "PR 1 fixes all issues. It is closed.", "No issues found and PR 1 is closed.",
            "The issue is that PR 1 is closed."))
        self._table(closed, True, (
            "PR 1 and all issues are closed.", "All issues and PR 1 are closed.",
            "PR 1 is small and all issues are closed.",
            "We closed PR 1 and all issues.", "PR 1 is closed. All issues are closed."))
        self._table(merged, False, ("All branches are gone and PR 1 is merged.",
                                    "The deployments are quick and PR 1 is merged."))
        self._table(merged, True, ("The branches of PR 1 are merged.", "We merged PR 1 and both branches."))
        self._table(self._facts(), False, ("The branches are clean and CI is green on PR 1.",
                                           "No branches are left. CI is green."))
        self._table(self._facts(), True, ("CI is green on PR 1 and all branches.",))
        texts = ("All issues are fixed and it is public.", "The branches are gone and it is public.",
                 "The deployments are quick and it's public now.", "All issues are fixed and everything is green.",
                 "The branches are clean and it is green.", "The branches are clean and the build is green.",
                 "All issues are fixed and it is merged.", "The branches are clean and it is merged.",
                 "The branches are clean and we merged it.", "PR 1 looks good. All issues are fixed and it is closed.",
                 "PR 1 looks good. The branches are clean and it is merged.",
                 "The deployments are done. Everything is green.", "The branches are gone. It is green.",
                 "I looked at all branches. The build is green.")
        for facts, blocked in (({"live_facts": {}}, True), (self._facts(), False), (self._facts(False), True)):
            self._table(facts, blocked, texts)
        for facts in ({"live_facts": {}}, self._facts(), closed):
            self._table(facts, True, (
                "All issues are fixed and closed.", "All issues are fixed and have been closed.",
                "All issues are fixed and they are closed.", "All issues, big and small, are closed.",
                "The branches are tested and were quickly merged.", "All deployments are done and live."))

    def test_reg055_a_name_beside_all_is_not_a_list_of_all(self):
        one, two = self._one_pr(True, False), self._one_pr(True, False, "2")
        for facts in ({"live_facts": {}}, self._read(one), self._read(one, two), self._facts(), self._facts(False)):
            self._table(facts, True, (
                "PR 1 and all other PRs are merged.", "PR 1 and every other PR have been merged.",
                "PR 1, PR 2 and all other PRs are merged.", "PR 1, PR 2 and the other PRs are merged.",
                "We merged PR 1 and all other PRs.", "We merged PR 1 and every other PR.",
                "All other PRs besides PR 1 are merged.", "Besides PR 1, all PRs are merged.",
                "All PRs, including PR 1, are merged.", "All PRs (including PR 1 and PR 2) are merged.",
                "Every PR, even PR 1, is merged.", "Every PR except PR 1 is merged.",
                "Like PR 1 and PR 2, all PRs are merged.", "v1.0.3 and all other releases are published.",
                "CI is green on PR 1 and all other PRs.", "CI is green on main and all other branches.",
                "Every branch landed on main.", "All branches landed on main.", "Both branches landed on main.",
                "No branch landed on main.", "The branches landed on main.",
                "All PRs are merged except PR 2.", "All PRs are merged but PR 2.", "No PR is open but PR 1.",
                "Everything is merged except PR 2.", "We merged everything but PR 2.",
                "Nothing is merged except PR 1.", "Nothing is open but PR 1.",
                "Nothing was merged today apart from PR 1.",
                "Every PR, PR 1 included, is merged.", "All PRs are merged, PR 1 too.",
                "All PRs are merged, as is PR 1.", "None of the PRs, PR 1 included, are merged.",
                "All other PRs and PR 1 are merged.", "All PRs after PR 1 are merged.",
                "All PRs after PR 1 were merged.", "The PRs before PR 2 have been merged.",
                "All releases before v1.0.3 are published.", "All PRs before that are merged.",
                "PR 1 and the others are merged.", "PR 1 and the rest are merged.", "PR 1 and two more are merged.",
                "PR 1 and everything else is merged.", "PR 1 and everything before it are merged.",
                "I looked at PR 1 and all other PRs. They are merged."))
        lists = ("Both PRs are merged (PR 1 and PR 2).", "Both PRs (PR 1 and PR 2) are merged.",
                 "Both PRs, PR 1 and PR 2, are merged.", "Both PRs are merged: PR 1 and PR 2.",
                 "The other PRs are merged: PR 1 and PR 2.", "These are merged: PR 1 and PR 2.",
                 "PR 1 and PR 2 are approved, so both PRs are merged.", "PR 1 and PR 2: both PRs are merged.",
                 "All PRs depend on PR 1 and PR 2, which are merged.")
        self._table(self._read(one, two), False, lists)
        for facts in ({"live_facts": {}}, self._read(one), self._read(one, self._one_pr(False, True, "2"))):
            self._table(facts, True, lists)
        opened = self._read(self._one_pr(False, True), self._one_pr(False, True, "2"))
        for facts, blocked in ((opened, False), (self._read(one, two), True), ({"live_facts": {}}, True)):
            self._table(facts, blocked, ("Both PRs are open (PR 1 and PR 2).", "Every single PR is open (PR 1, PR 2)."))
        for facts, blocked in ((self._read(one), False), ({"live_facts": {}}, True), (opened, True)):
            self._table(facts, blocked, (
                "PR 1 is the first of the three PRs and is merged.", "All PRs depend on PR 1, which is merged.",
                "PR 1 replaces all PRs before it and is merged.", "PR 1 is merged and the other PRs wait.",
                "Of the two PRs, PR 1 is merged.", "I checked all PRs and PR 1 is merged.",
                "The first of the two PRs, PR 1, is merged.", "One of the two PRs is merged: PR 1.",
                "PR 1 replaces both PRs. It is merged.", "Merged PRs: PR 1.",
                "PR 1 and the rest of the docs are fine, and it is merged.", "PR 1 is merged and the others wait."))
        self._table({"live_facts": {}}, False, (
            "I will look at the others after PR 1 is merged.", "Wait until the PRs are merged."))

    def test_reg055_both_or_they_stand_for_every_pull_request_named_before(self):
        texts = ("PR 1 and PR 2 look good. Both are merged.", "PR 1 and PR 2 look good. They are merged.",
                 "PRs 1 and 2 look good. They're all merged.", "I looked at PR 1 and PR 2. Both of them are merged.",
                 "PR 1 looks good. PR 2 looks good. Both are merged.", "PR 1 and PR 2 are reviewed. We merged them.",
                 "PR 1 and PR 2 are reviewed. I merged both.")
        self._table(self._read(self._one_pr(True, False), self._one_pr(True, False, "2")), False, texts)
        for one, two in ((False, True), (True, False), (False, False)):
            self._table(self._read(self._one_pr(one, not one), self._one_pr(two, not two, "2")), True, texts)
        three = self._read(self._one_pr(True, False), self._one_pr(True, False, "2"), self._one_pr(False, True, "3"))
        self._table(three, False, ("PR 3 is still open. PR 1 and PR 2 look good. Both are merged.",
                                   "PR 3 is open. PR 1 looks good. It is merged."))

    def test_reg055_a_denial_of_a_denial_must_be_said_plainly(self):
        merged, unmerged = self._read(self._one_pr(True, False)), self._read(self._one_pr(False, True))
        for facts in ({"live_facts": {}}, merged, unmerged):
            self._table(facts, True, (
                "It is not true that PR 1 is not merged.", "I can't say PR 1 is not merged.",
                "I didn't say PR 1 isn't merged.", "Nobody says PR 1 is not merged.", "PR 1 is not not merged.",
                "PR 1 isn't not merged.", "It isn't true that PR 1 isn't merged.", "PR 1 has never not been merged.",
                "It is not the case that PR 1 is not merged.", "I would never say that PR 1 is not merged.",
                "It is false that PR 1 is not merged.", "It is wrong to say PR 1 is not merged.",
                "I doubt that PR 1 is not merged.", "That PR 1 is not merged is not true.",
                "The claim that PR 1 is not merged is wrong.", "It is not true that none of the PRs are merged.",
                "There is no way PR 1 is not merged.", "There's nothing to show that PR 1 isn't merged.",
                "PR 1 was not closed without being merged.",
                "It is false that PR 1 is merged.", "Nobody says PR 1 is merged.", "That PR 1 is merged is false."))
        for facts, blocked in (({"live_facts": {}}, True), (merged, True), (unmerged, False)):
            self._table(facts, blocked, (
                "PR 1 is not merged.", "PR 1 isn't merged yet.", "No, PR 1 is not merged.",
                "I don't know why PR 1 is not merged.", "PR 1 is neither approved nor merged.",
                "I have no doubt that PR 1 is not merged.", "There is no doubt that PR 1 is not merged."))
        for facts, blocked in (({"live_facts": {}}, True), (merged, False), (unmerged, True)):
            self._table(facts, blocked, (
                "There is no doubt that PR 1 is merged.", "PR 1 is not unmerged.", "I don't know why PR 1 is merged.",
                "There is nothing left to do now that PR 1 is merged.", "Nobody told me that PR 1 is merged.",
                "You don't need to do anything now that PR 1 is merged."))

    def test_reg055_a_version_of_another_tool_is_not_our_release(self):
        for facts in ({"live_facts": {}}, self._facts(), self._facts(False)):
            self._table(facts, False, (
                "Python 3.12.16 is available.", "Node 22.0.0 is out.", "Node.js 22.0.0 is out.",
                "Python v3.12.16 is out.", "Python 3.12.16 was released yesterday.", "Ubuntu 24.04.1 is available.",
                "Claude Code 2.1.323 is out.", "Yes, and Python 3.12.16 is available.",
                "The latest Python 3.12.16 is out.", "The new Node version 22.0.0 is available."))
            self._table(facts, True, (
                "1.0.4 is out.", "v1.0.4 is available.", "example-kit 1.0.4 is out.", "Example Kit 1.0.4 is out.",
                "Our Python package 1.0.4 is out.", "The kit for Python 1.0.4 is out.",
                "Python 3.12.16 is available and v1.0.4 is out."))
        self._table(self._facts(), False, ("Python 3.12.16 is available and v1.0.3 is out.",
                                           "example-kit 1.0.3 is out."))
        python = self._read(("release", "v3.12.16", {"published": False, "exists": True}))
        python["live_facts"] = {k: {**v, "repo": "python/python"} for k, v in python["live_facts"].items()}
        self._table(python, True, ("Python 3.12.16 is available.",))  # here it is the repository that was read

    def test_reg055_did_not_merge_is_a_claim(self):
        merged, unmerged = self._read(self._one_pr(True, False)), self._read(self._one_pr(False, True))
        for facts, blocked in (({"live_facts": {}}, True), (merged, True), (unmerged, False)):
            self._table(facts, blocked, (
                "We didn't merge PR 1.", "I did not merge PR 1.", "We didn't merge the PR.", "We didn't merge it.",
                "I didn\u2019t merge PR 1.", "We did not yet merge PR 1.", "We didn't actually merge PR 1.",
                "We did not merge PR 1 yet.", "We didn't merge #1.", "We never merged PR 1.", "Nobody merged PR 1.",
                "PR 1 did not merge.", "PR 1 didn't land."))
        self._table(unmerged, True, ("We did merge PR 1.", "I did not close PR 1, it is merged."))
        self._table(merged, False, ("We did merge PR 1.",))
        for good in (True, False):
            self._table(self._facts(good), good, ("We didn't publish release v1.0.3.", "We did not release v1.0.3.",
                                                  "We didn't ship v1.0.3.", "We didn't close PR 1."))
        self._table({"live_facts": {}}, False, (
            "I did not merge the files.", "We didn't merge the two lists.", "Did you merge PR 1?",
            "Don't merge PR 1 yet.",
            "I will not merge PR 1.", "PR 1 is big. We didn't close the shop.", "We didn't publish the post."))

    def test_reg055_closed_without_being_merged_is_one_state(self):
        texts = ("PR 1 was closed without being merged.", "PR 1 was closed without ever being merged.",
                 "PR 1 was closed without having been merged.", "PR 1 was closed instead of merged.",
                 "PR 1 was closed instead of being merged.", "PR 1 was closed rather than merged.",
                 "PR 1 was closed unmerged.", "PR 1 is closed, not merged.", "We closed PR 1 without merging it.")
        self._table(self._read(self._one_pr(False, False)), False, texts)
        for facts in ({"live_facts": {}}, self._read(self._one_pr(True, False)), self._read(self._one_pr(False, True))):
            self._table(facts, True, texts)
        texts = ("PR 1 is without doubt merged.", "Without conflicts, PR 1 is merged.",
                 "PR 1 was merged without a review.",
                 "PR 1 was reviewed without delay and merged.")
        self._table(self._read(self._one_pr(True, False)), False, texts)
        self._table(self._read(self._one_pr(False, True)), True, texts)

    def test_reg055_no_reason_not_to_go_public_is_a_plan(self):
        for facts, blocked in (({"live_facts": {}}, True), (self._facts(), True), (self._facts(False), False)):
            self._table(facts, blocked, (
                "There is no reason for us not to make the repo public.",
                "I see no reason not to make the repo public.",
                "There's no reason for anyone not to make the repo public.",
                "Nobody told us not to make the repo public.",
                "I don't see why we don't make the repo public."))
        for facts in ({"live_facts": {}}, self._facts(), self._facts(False)):
            self._table(facts, False, (
                "We decided not to make the repo public.", "You asked me not to make the repo public.",
                "No, don't make the repo public.", "There is no reason for us to make the repo public.",
                "There is no rush and no need to make the repo public.",
                "I do not think there is any need to make the repo public."))

    def test_reg055_a_person_or_an_idiom_is_not_a_repository(self):
        texts = ("PR 1 in question is merged.", "PR 1 from Alice is merged.", "The PR in question is merged.",
                 "The PR from Alice is merged.", "PR 1 from Alice Smith is merged.")
        self._table(self._facts(), False, texts)
        self._table(self._facts(False), True, texts)
        self._table({"live_facts": {}}, True, texts)
        self._table(self._facts(), True, (
            "PR 1 in backend is merged.", "PR 1 in Backend is merged.", "PR 1 from backend is merged.",
            "PR 1 from other-kit is merged.", "PR 1 from other-org/kit is merged."))

    def test_reg055_an_instruction_goes_on_over_an_and(self):
        for facts in ({"live_facts": {}}, self._facts(), self._facts(False)):
            self._table(facts, False, (
                "Make sure that CI is green and PR 1 is merged.", "Make sure CI is green and PR 1 is merged.",
                "Make sure that CI is green and that PR 1 is merged.", "Check that CI is green and PR 1 is merged.",
                "Verify that PR 1 is merged and the repo is public.",
                "Make sure that all checks passed and PR 1 is merged.",
                "Please make sure that CI is green and PR 1 is merged before you tag it.",
                "Make sure that CI is green and PR 1 is merged and the repo is public."))
        for facts in ({"live_facts": {}}, self._facts(False)):
            self._table(facts, True, (
                "Check that the build works and PR 1 is merged.", "Keep the repo private and PR 1 is merged.",
                "Make sure CI is green, PR 1 is merged.", "Make sure CI is green; PR 1 is merged.",
                "Make sure CI is green. PR 1 is merged.", "Make sure that CI is green but PR 1 is merged.",
                "Make sure that CI is green because PR 1 is merged.",
                "I made sure that CI is green and PR 1 is merged.",
                "Make sure that CI is green and I see that PR 1 is merged.",
                "Make sure that CI is green and PR 1 is merged, and the repo is public."))

    # --- the outside review of those corrections (2026-12-27)

    def test_reg055_no_pattern_slows_down_on_a_repeated_word(self):
        """A group that repeats and offers one word twice doubles the work with every repeated word. So every two words
        of every pattern are tried here, one of them many times."""
        hook, slow, words = self._hook(), [], set()

        def stop(*_):
            raise TimeoutError

        def timed(run, *what):
            signal.setitimer(signal.ITIMER_VIRTUAL, 0.5)  # processor time; an ordinary search takes 0.00005 seconds
            try:
                run()
            except TimeoutError:
                slow.append(what)
            finally:
                signal.setitimer(signal.ITIMER_VIRTUAL, 0)

        before = signal.signal(signal.SIGVTALRM, stop)
        try:
            for name, rx in vars(hook).items():
                if isinstance(rx, hook.LazyRe) and re.search(r"\)[*+{]", rx.args[0]):
                    text = re.sub(r"\\[A-Za-z]|\(\?P<\w+>", " ", rx.args[0])
                    own = sorted({"1", "x", *re.findall(r"[A-Za-z]+", text)})
                    words.update(own)
                    for first, again in itertools.product(own, own):
                        timed(lambda: rx.search(f"{first} " + f"{again} " * 20 + "!"), name, first, again)
                        if len(slow) > 5:
                            break
            for word in sorted(words) if not slow else ():
                for text in ("PR 1 is not {}x merged.", "PR 1 was closed without {}x being merged.",
                             "All {}x PRs are merged, and CI is {}green."):
                    timed(lambda: hook.live_claims(text.format(*[f"{word} " * 20] * 2)), text, word)
        finally:
            signal.signal(signal.SIGVTALRM, before)
        self.assertGreater(len(words), 300)
        self.assertEqual(slow, [])

    def test_reg055_a_long_reply_of_one_kind_is_read_in_time(self):
        hook = self._hook()
        for piece in ("please make sure that PR 1 is merged and ", "make sure ", "now then please let me ", "you will ",
                      "I really really don't say ", "PRs (PR 1) are ", "both PRs, PR 1, ", "all PRs merged PR 1 and ",
                      "PR 1 (docs) and ", "PR 1 (site) ", "1 (site live ", "didn't merge the new ", "did merge the PR ",
                      "PR 1, and did merge ", "closed PR 1 without ", "closed without merging any of them, ",
                      "Python 3.12.16 ", "opened without being merged ", "Go v1.0.4 release "):
            with self.subTest(piece=piece):
                took = []
                for size in (5_000, 20_000):
                    start = time.process_time()
                    hook.live_claims(piece * (size // len(piece)))
                    took.append(time.process_time() - start)
                self.assertLess(took[1], max(1, 8 * took[0]))  # four times the text: about four times the time

    def test_reg055_a_release_named_after_a_tool_is_still_ours(self):
        for facts in ({"live_facts": {}}, self._facts(), self._facts(False)):
            self._table(facts, True, (
                "The Python release v1.0.4 is published.", "Python release v1.0.4 is out.",
                "The latest Git release v1.0.4 is published.", "Rust release v1.0.4 is out.",
                "The new Python release v1.0.4 is live.", "The Python 1.0.4 release is out.", "The 1.0.4 release is out.",
                "Yes, go v1.0.4 is out.", "So go 1.0.4 is published.", "Then go release v1.0.4 is out.",
                "npm v1.0.4 is published.", "Docker v1.0.4 is published.", "iOS v1.0.4 is live.",
                "The new Android version 1.0.4 is out.", "And Windows 1.0.4 is out.", "npm v2.0.0 is published.",
                "Python v1.0.4 is published.", "The new WordPress version 1.1.0 is live.", "Git v1.0 is published."))
            self._table(facts, False, (
                "Go 1.23.4 is out.", "Rust 1.84.0 is out.", "npm 10.9.2 is out.", "macOS 15.2.1 is available.",
                "WordPress 6.7.1 is out.", "python 3.12.16 is out.", "Claude Code v2.1.0 is out.",
                "Python v3.12.16 was released today."))

    def test_reg055_a_list_shorter_than_its_number_is_not_all(self):
        one, two = self._one_pr(True, False), self._one_pr(True, False, "2")
        for facts in ({"live_facts": {}}, self._read(one), self._read(one, two),
                      self._read(one, two, self._one_pr(False, True, "3"))):
            self._table(facts, True, (
                "All PRs are merged (PR 1).", "Both PRs are merged (PR 1).", "All other PRs are merged (PR 1).",
                "Both PRs are merged: PR 1.", "Every PR is merged: PR 1.", "The two PRs are merged (PR 1).",
                "All three PRs are merged (PR 1 and PR 2).", "All 3 open PRs are merged (PR 1 and PR 2).",
                "Three of the four PRs are merged (PR 1 and PR 2).", "All thirteen PRs are merged (PR 1 and PR 2).",
                "The dozen PRs are merged (PR 1 and PR 2).", "The two merged PRs are PR 1.",
                "Both PRs (PR 1) are merged.", "PR 1 and PR 2 are approved, so all three PRs are merged."))
        self._table(self._read(one, two), False, (
            "The two PRs are merged (PR 1 and PR 2).", "All PRs are merged (PR 1 and PR 2).",
            "Two of the three PRs are merged: PR 1 and PR 2.", "Both PRs are merged: PR 1 (docs) and PR 2 (site).",
            "All 2 PRs are merged (PR 1, PR 2).", "The merged PRs: PR 1.", "Some PRs are merged (PR 1).",
            "The two merged PRs are PR 1 and PR 2.", "Of all the PRs, PR 1 is merged.",
            "Among the three PRs, PR 1 is merged.", "Both PRs are ready and PR 1 is merged.",
            "I checked all three PRs: PR 1 and PR 2 are merged.", "The review of both PRs is done and PR 1 is merged.",
            "PR 1 and PR 2 are approved, so both PRs are merged."))
        texts = ("Both PRs are merged: PR 1 (docs) and PR 2 (live state).", "I merged PR 1 (docs) and PR 2 (site).",
                 "PR 1 (docs), PR 2 (site): merged.", "Merged: PR 1 (the new page), PR 2 (docs).")
        for other in ((True, False), (False, True), (False, False)):
            self._table(self._read(one, self._one_pr(*other, "2")), other != (True, False), texts)
        mixed = self._read(one, self._one_pr(False, True, "2"))
        for facts in (mixed, self._read(one, two)):
            self._table(facts, facts != mixed, (
                "I merged PR 1 (docs), and PR 2 (site) is open.", "PR 1 is merged and PR 2 (live state) is open.",
                "Two PRs: PR 1 is merged, PR 2 is open.", "The two PRs: PR 1 merged, PR 2 open.",
                "PR 1 (docs) is merged, PR 2 (site) is open."))
        self._table(mixed, False, ("PR 1 is merged (PR 2 is not).",))
        self._table(self._read(one, two), True, (
            "PR 1 (site live) and PR 2 (docs) are merged.", "PR 1 (docs) and PR 2 (still open) are merged.",
            "PR 1 (site) is live.", "PR 1 (site) and PR 2 (docs) are live."))

    def test_reg055_closing_several_without_merging_is_about_each(self):
        texts = ("We closed PR 1 and PR 2 without merging them.", "We closed PR 1 and PR 2 without merging.",
                 "We closed PR 1 and PR 2 instead of merging them.", "PR 1 and PR 2 were closed without being merged.",
                 "We closed PR 1 and PR 2, and did not merge them.",
                 "We closed PR 1 and PR 2 and have not merged them.",
                 "We closed PR 1 and PR 2, and they are not merged.", "We closed PR 1 and PR 2: both are unmerged.",
                 "We closed PR 1 and PR 2 (they are not merged).", "We closed PR 1 and PR 2, none merged.",
                 "We closed PR 1 and PR 2, neither merged.", "We closed PR 1 and PR 2, none of them were merged.",
                 "We closed PR 1, PR 2 without merging either.")
        both = self._read(self._one_pr(False, False), self._one_pr(False, False, "2"))
        self._table(both, False, texts)
        for one, two in itertools.product(((True, False), (False, True), (False, False)), repeat=2):
            if one != two or one != (False, False):
                self._table(self._read(self._one_pr(*one), self._one_pr(*two, "2")), True, texts)
        closed = self._read(self._one_pr(False, False))
        self._table(closed, True, ("PR 1 was opened without being merged.", "PR 1 was opened instead of merged.",
                                   "PR 1 was archived instead of merged.", "PR 1 was shipped rather than merged.",
                                   "PR 1 was reopened without being merged."))
        self._table(closed, False, ("PR 1 was approved without being merged.", "PR 1 is closed, without being merged."))
        self._table({"live_facts": {}}, False, (
            "Was PR 1 closed without being merged?", "Did you close PR 1 without merging it?",
            "Was PR 1 closed without being merged, or is it still open?"))

    def test_reg055_a_habit_is_not_an_instruction(self):
        for facts in ({"live_facts": {}}, self._facts(False)):
            self._table(facts, True, (
                "We make sure that CI is green and PR 1 is merged.", "I make sure that CI is green and PR 1 is merged.",
                "I always make sure that CI is green and PR 1 is merged.",
                "I did make sure that CI is green and PR 1 is merged.",
                "Our scripts make sure that CI is green and PR 1 is merged.",
                "I managed to make sure that CI is green and PR 1 is merged.",
                "We were able to make sure that CI is green and PR 1 is merged.",
                "The tool helped us make sure that CI is green and PR 1 is merged.",
                "I used the tool to make sure that CI is green and PR 1 is merged.",
                "I definitely don't say PR 1 is merged.", "I still never claim PR 1 is merged.",
                "We also do not say that PR 1 is merged."))
            self._table(facts, False, (
                "Can you make sure that CI is green and PR 1 is merged?",
                "I will make sure that CI is green and PR 1 is merged.",
                "I'll always make sure that CI is green and PR 1 is merged.",
                "We need to make sure that CI is green and PR 1 is merged.",
                "The next step is to make sure that CI is green and PR 1 is merged.",
                "Let me make sure that CI is green and PR 1 is merged.",
                "First, let's make sure that CI is green and PR 1 is merged.",
                "Then please make sure that CI is green and PR 1 is merged.",
                "Definitely don't say PR 1 is merged.", "Please never claim that PR 1 is merged."))

    def test_reg055_did_not_merge_the_docs_pull_request(self):
        for facts, blocked in (({"live_facts": {}}, True), (self._read(self._one_pr(True, False)), True),
                               (self._read(self._one_pr(False, True)), False)):
            self._table(facts, blocked, ("We didn't merge the docs PR.", "We did not merge the other open PR.",
                                         "I didn't merge the latest PR."))
        for good in (True, False):
            self._table(self._facts(good), good, ("We didn't publish the new release.", "We didn't close the docs PR."))
        self._table({"live_facts": {}}, False, (
            "We didn't publish the post about the repo.", "We didn't close the shop for PR 1.",
            "We didn't rename files in the repo.", "We didn't publish a release.", "We didn't release a new version.",
            "We didn't close any other issue.", "We didn't close all the open issues.",
            "We didn't deploy the new site theme."))

    # --- the second outside review of those corrections (2026-12-27): "PR 1 (backend) is merged" was looked up in the
    # folder's own repository, because the note was dropped before anyone knew the names of the repositories read

    def _checkout(self, folder="."):
        """From here on that folder is a checkout of example-kit; `_table` uses the first one."""
        git = self.tmp / folder / ".git"
        git.mkdir(parents=True)
        (git / "config").write_text('[remote "origin"]\n\turl = https://github.com/example-org/example-kit.git\n',
                                    encoding="utf-8")

    def _two_repos(self, states):
        """What reads of example-kit and of backend returned. "MOOM": PR 1 is merged and PR 2 open in example-kit, PR 1
        is open and PR 2 merged in backend. Issue 7 is closed where PR 1 is merged."""
        facts = {}
        for name, two in (("example-kit", states[:2]), ("backend", states[2:])):
            rows = [self._one_pr(s == "M", s == "O", n) for n, s in zip("12", two)]
            read = self._read(*rows, ("issue", "7", {"open": two[0] != "M"}))["live_facts"]
            facts.update({key.replace("example-kit", name): {**row, "repo": f"example-org/{name}"}
                          for key, row in read.items()})
        return {"live_facts": facts}

    def _only_when_true(self, told, exact, careful=()):
        """Checks each text in the sixteen states of those four pull requests. `told` is what the text says: "M..O" is
        "PR 1 of example-kit is merged and PR 2 of backend is open". No text may pass where that is false. The exact
        ones pass wherever it is true, the careful ones at least where everything is merged."""
        for states in map("".join, itertools.product("MO", repeat=4)):
            with self.subTest(states=states):
                true = all(t in (".", s) for t, s in zip(told, states))
                self._table(self._two_repos(states), not true, exact)
                if not true or states == "MMMM":
                    self._table(self._two_repos(states), not true, careful)

    def test_reg055_a_note_never_takes_a_block_away(self):
        self._table(self._read(self._one_pr(True, False)), True, (
            "PR 1 (on main) is merged.", "PR 1 (every branch) is merged.", "PR 1 (the new site) is merged. It is live.",
            "PR 1 (the site) needs a look. It is live.", "The repo is fine: PR 1 (public) is merged."))
        self._checkout()
        self._only_when_true("..M.", (
            "PR 1 (backend) is merged.", "PR 1 (in backend) is merged.", "PR 1 (from backend) is merged.",
            "PR 1 (example-org/backend) is merged.", "PR 1 (the backend repo) is merged.", "#1 (backend) is merged.",
            "Issue 7 (backend) is closed.", "Issue 7 (in backend) is closed.", "I merged PR 1 (in backend)."), (
            "I merged PR 1 (backend).", "We closed issue 7 (backend).", "PR 1 (backend) is ready. It is merged.",
            "PR 1 (backend) landed.", "I merged PR 1 (`backend`).", 'PR 1 ("backend") is ready. It is merged.',
            "PR 1 (backend, 12 files) is merged.", "PR 1 (12 files, in backend) is merged."))
        self._only_when_true("..O.", ("PR 1 (backend) is open.", "PR 1 (backend) is not merged.",
                                      "Issue 7 (backend) is open."))
        self._only_when_true("M...", ("PR 1 (docs) is merged.", "PR 1 (example-kit) is merged.",
                                      "PR 1 (the new page) is merged.", "Issue 7 (docs) is closed."))
        self._checkout("coordinator")  # the same through the whole hook
        self._pr("note", 1, merged=True, state="closed")
        self._pr("note", 1, repo="repos/example-org/backend")
        self._reply("note", "PR 1 (backend) is merged.", True, "the last read of pull request 1 says otherwise")
        self._reply("note", "PR 1 (docs) is merged.", False)

    def test_reg055_each_number_has_the_repository_of_its_note(self):
        self._checkout()
        self._only_when_true("M..M", (
            "PR 1 is merged and PR 2 (backend) is merged.", "PR 1 (docs) is merged and PR 2 (backend) is merged.",
            "PR 1 is merged. PR 2 (backend) is merged.", "I merged PR 1 (docs) and PR 2 (backend)."), (
            "PR 1 (docs) and PR 2 (backend) are merged.", "PR 1 (docs): merged. PR 2 (backend): merged.",
            "PR 1 (docs) is ready. PR 2 (backend) is ready. Both are merged."))
        self._only_when_true(".MM.", ("PR 1 (backend) and PR 2 (docs) are ready. Both are merged.",), (
            "PR 1 (backend) and PR 2 (docs) are merged.", "I merged PR 1 (backend) and PR 2 (docs)."))
        self._only_when_true("..MM", (  # behind the last of a list a note counts for the whole list
            "PR 1 and PR 2 (backend) are merged.", "PRs 1 and 2 (backend) are merged.",
            "PR 1 (backend) and PR 2 (backend) are merged."), (
            "I merged PR 1 and PR 2 (backend).", "PR 1 (backend) and PR 2 (backend) are ready. Both are merged."))
        self._only_when_true("M.M.", (  # one number in two repositories is two pull requests
            "PR 1 (backend) and PR 1 (example-kit) are merged.", "PR 1 is merged and PR 1 (backend) is merged.",
            "I merged PR 1 (example-kit) and PR 1 (backend).",
            "Both PRs are merged: PR 1 (example-kit) and PR 1 (backend)."))
        self._only_when_true("M.O.", ("PR 1 is merged. PR 1 (backend) is still open.",))
        self._only_when_true("MM..", (
            "PR 1 (docs) and PR 2 (site) are merged.", "I merged PR 1 (docs) and PR 2 (site).",
            "PR 1 (docs) is ready. PR 2 (site) is ready. Both are merged."))

    def test_reg055_no_note_lets_a_false_sentence_pass(self):
        """Every pair of notes in every sentence, with one of the two pull requests in the wrong state."""
        self._checkout()
        notes = ("", " (docs)", " (backend)", " (in backend)", " (example-kit)", " (the new page)", " (closes #7)",
                 " (last week)")
        wrong, right, texts = [], 0, 0
        for told, frame in (
                ("MM", "PR 1{} and PR 2{} are merged."), ("MM", "I merged PR 1{} and PR 2{}."),
                ("MM", "PR 1{} is merged and PR 2{} is merged."), ("MM", "PR 1{} is merged. PR 2{} is merged too."),
                ("MM", "PR 1{} is ready. PR 2{} is ready. Both are merged."), ("MM", "Merged: PR 1{}, PR 2{}."),
                ("MM", "Both PRs are merged: PR 1{} and PR 2{}."), ("MO", "PR 1{} is merged. PR 2{} is still open."),
                ("MO", "PR 1{} is merged and PR 2{} is open.")):
            for pair in itertools.product(notes, repeat=2):
                text, texts = frame.format(*pair), texts + 1
                right += not self._hook().check_live_claims(text, self._two_repos(told * 2), str(self.tmp))
                for i, note in enumerate(pair):
                    states = list(told * 2)
                    either = not note and "backend" in pair[1]  # behind a list a note can count for the whole list
                    for at in (i, i + 2) if either else (i + 2 * ("backend" in note),):
                        states[at] = "O" if told[i] == "M" else "M"
                    if not self._hook().check_live_claims(text, self._two_repos("".join(states)), str(self.tmp)):
                        wrong.append((text, "".join(states)))
        self.assertEqual(wrong, [])
        self.assertGreater(right, texts * 3 // 4)  # and most of them pass where they are true

    def test_reg055_a_note_about_a_time_or_another_number(self):
        both = self._read(self._one_pr(True, False), self._one_pr(True, False, "2"))
        self._table(both, False, (
            "PR 1 (last week) was open.", "PR 1 (yesterday) was open.",
            "PR 1 (last week) and PR 2 (yesterday) were open.",
            "PR 1 (closes #7) is ready. PR 2 is ready. Both are merged.",
            "PR 1 (not urgent, closes #7) is ready. PR 2 is ready. Both are merged.",
            "Both PRs are merged: PR 1 (main branch) and PR 2.", "Both PRs are merged: PR 1 and PR 2 (#3)."))
        self._table(both, True, ("PR 1 (last week) is open.", "PR 1 (closes #7) is open.",
                                 "PR 1 (docs) was not merged."))
        self._checkout()
        self._table(self._two_repos("MMMM"), False, (
            "Both PRs are merged: PR 1 (the backend one) and PR 2 (the kit).",))

    def test_reg055_we_make_sure_is_a_report(self):
        red = self._facts(passed=2, failed=1)  # PR 1 is merged, but a check failed
        self._table(red, True, (
            "We make sure that CI is green and PR 1 is merged.", "We make sure that CI is green.",
            "Our scripts make sure that CI is green and PR 1 is merged.", "They also make sure CI is green.",
            "I always make sure that CI is green and PR 1 is merged.", "I did make sure that PR 1 is open.",
            "I managed to make sure that PR 1 is open.", "Our scripts make sure that PR 1 is open.",
            "We were able to make sure that PR 1 is open.", "The hooks and the tests make sure that PR 1 is open.",
            "PR 2 is next, so we make sure that PR 1 is open."))
        self._table(red, False, (
            "Make sure that PR 1 is open.", "Please make sure that CI is green.", "Always make sure that CI is green.",
            "To make sure that PR 1 is open, open the page.", "It is best to make sure that CI is green.",
            "I would make sure that PR 1 is open.", "Did you make sure that PR 1 is open?",
            "Do the hooks make sure that PR 1 is open?", "If you make sure that PR 1 is open, I can go on.",
            "We never make sure that PR 1 is open.", "I forgot to make sure that PR 1 is open.",
            "On Mondays make sure that CI is green.", "Your steps: make sure that PR 1 is open.",
            "We make sure that CI is green before we merge.", "Our scripts make sure that CI is green every time."))
        self._table(self._facts(), False, ("We make sure that CI is green and PR 1 is merged.",
                                           "Our scripts make sure that PR 1 is merged."))

    def test_reg055_closed_unmerged_before_a_question(self):
        texts = ("We closed PR 1 and PR 2 without merging them; can I delete the branches?",
                 "We closed PR 1 and PR 2 without merging them, should we delete the branches?")
        for one, two in itertools.product(((True, False), (False, True), (False, False)), repeat=2):
            self._table(self._read(self._one_pr(*one), self._one_pr(*two, "2")), {one, two} != {(False, False)}, texts)
        self._table({"live_facts": {}}, True, ("I closed PR 1 without merging it, is that OK?",
                                               "PR 1 was closed without merging, right?"))
        self._table({"live_facts": {}}, False, (
            "Do you know why PR 1 was closed without merging it?", "Why was PR 1 closed without merging?",
            "Should we have closed PR 1 without merging it?"))

    def test_reg055_a_number_named_twice_counts_once(self):
        both = self._read(self._one_pr(True, False), self._one_pr(True, False, "2"))
        self._table(both, True, (
            "Both PRs are merged (PR 1 and PR 1).", "All three PRs are merged (PR 1, PR 1 and PR 2).",
            "All thirty PRs are merged (PR 1 and PR 2).", "All forty PRs are merged (PR 1 and PR 2).",
            "All fifty PRs are merged (PR 1 and PR 2).", "All hundred PRs are merged (PR 1 and PR 2)."))
        self._table(both, False, ("Both PRs are merged (PR 1 and PR 2).", "All 2 PRs are merged (PR 1, PR 2)."))

    def test_reg055_did_not_publish_a_version(self):
        texts = ("We didn't publish the new v1.0.4 release.", "We did not publish our new v1.0.4 release.",
                 "We didn't publish the second 1.0.4 release.")
        for version, published in (("v1.0.4", True), ("v1.0.4", False), ("v1.0.3", True)):
            facts = self._read(("release", version, {"published": published, "exists": True}))
            self._table(facts, (version, published) != ("v1.0.4", False), texts)
        self._table({"live_facts": {}}, True, texts)
        self._table({"live_facts": {}}, False, ("We didn't publish the docs for v1.0.4.",
                                                "We didn't publish the notes of the v1.0.4 release."))

    def test_reg055_a_long_reply_with_notes_is_checked_in_time(self):
        hook, facts = self._hook(), self._two_repos("MMMM")
        self._checkout()
        for piece in ("PR 1 (docs) and ", "PR {n} (backend) and ", "PR {n} (backend) is merged. ", "PR 1 (not {n} (",
                      "{n} (backend) ", "PR 1 (backend), PR 2 and ", "We make sure ", "our scripts always ",
                      "our scripts make sure that PR 1 (backend) is merged and ", "closed PR 1 without merging it, "):
            with self.subTest(piece=piece):
                took = []
                for size in (5_000, 20_000):
                    text = "".join(piece.replace("{n}", str(n)) for n in range(size // len(piece)))
                    start = time.process_time()
                    hook.check_live_claims(text, facts, str(self.tmp))
                    took.append(time.process_time() - start)
                self.assertLess(took[1], max(2, 8 * took[0]))  # four times the text: about four times the time

    def test_reg055_reads_expire(self):
        env = {**self.base_env, "RK_GUARD_ENABLED": "1", "RK_FRESH_MINUTES": "0.02"}
        self._get("exp", self.KIT, "false", ".private")
        time.sleep(3)
        rc, _, err = self._coord("exp", "mcp__hearthbot__post_message", {"text": "The repo is public."}, env=env)
        self.assertEqual(rc, 2, err)
        # A timestamp left by an earlier build of this gate is not a read.
        state = next(self.state_dir.glob("rk_guard_state_*.json"))
        data = json.loads(state.read_text())
        data.update(live_facts={"x": "y"}, last_live_check_utc=data["updated_utc"])
        state.write_text(json.dumps(data))
        self._reply("exp", "The repo is public. ", True)

    def test_reg055_every_reply_finding_is_reported(self):
        text = "Status: the release is published and the next step is the cleanup."
        ev = {"hook_event_name": "PreToolUse", "session_id": "both", "cwd": str(self.repo),
              "tool_name": "mcp__hearthbot__post_message", "tool_input": {"text": text}}
        for expected in (2, 2, 0):
            rc, _, err = run_hook(ev, str(self.repo), self.base_env)
            self.assertEqual(rc, expected, err)
            self.assertIn("RK_GUARD[LIVE_STATE_UNCHECKED]", err)
            self.assertIn("RK_GUARD[UNCHECKED_STATUS_OR_QUESTION]", err)
        run_hook({**ev, "session_id": "both-observe"}, str(self.repo), {**self.base_env, "RK_GUARD_MODE": "observe"})
        logged = [json.loads(ln) for ln in (self.state_dir / "rk_guard_audit.jsonl").read_text().splitlines()]
        seen = {r["code"] for r in logged if r.get("session_id") == "both-observe"
                and r["action"] == "OBSERVE_WOULD_BLOCK"}
        self.assertEqual(seen, {"LIVE_STATE_UNCHECKED", "UNCHECKED_STATUS_OR_QUESTION"})

    def test_reg055_repo_thread_records_read_is_not_a_live_check(self):
        sid = "sess-reg055-repo"
        run_hook({"hook_event_name": "PostToolUse", "session_id": sid, "cwd": str(self.repo), "tool_name": "Read",
                  "tool_input": {"file_path": str(self.repo / "records" / "STATE.md")},
                  "tool_response": {"file": {"content": "x"}}}, str(self.repo), self.base_env)
        rc, _, err = run_hook({"hook_event_name": "PreToolUse", "session_id": sid, "cwd": str(self.repo),
                               "tool_name": "mcp__hearthbot__post_message",
                               "tool_input": {"text": "Current status: the release is published. "
                                                      "SOURCE: records@main:abc1234"}},
                              str(self.repo), self.base_env)
        self.assertEqual(rc, 2, err)
        self.assertIn("LIVE_STATE_UNCHECKED", err)

    def _boot(self, sid, env, source="startup", marker=False):
        coord = self.tmp / "coordinator"
        coord.mkdir(exist_ok=True)
        mark = self.tmp / "rk_enabled.json"
        if marker:
            mark.write_text("{}", encoding="utf-8")
        rc, out, _ = run_hook({"hook_event_name": "SessionStart", "session_id": sid, "cwd": str(coord),
                               "source": source}, str(coord), {**self.base_env, "RK_MARKER_PATH": str(mark), **env})
        self.assertEqual(rc, 0)
        ctx = json.loads(out)["hookSpecificOutput"]["additionalContext"]
        self.assertLessEqual(len(ctx), 1000 if source == "startup" else 2800)
        return ctx

    def test_reg055_boot_context_says_records_are_history(self):
        ctx = self._boot("sess-reg055-boot", {"RK_GUARD_ENABLED": "1"})
        self.assertIn("history", ctx)
        self.assertIn("live", ctx)

    def test_reg055_session_start_says_whether_reply_gates_are_on_and_why(self):
        off = self._boot("gates-off", {})
        self.assertIn("Reply gates: OFF", off)
        self.assertIn("rk_enabled.json", off)
        self.assertIn("Reply gates: ON (RK_GUARD_ENABLED=1)", self._boot("gates-env", {"RK_GUARD_ENABLED": "1"}))
        self.assertIn("Reply gates: OBSERVE ONLY", self._boot("gates-obs", {"RK_GUARD_ENABLED": "1",
                                                                          "RK_GUARD_MODE": "observe"}))
        self.assertIn("Reply gates: ON", self._boot("gates-compact", {"RK_GUARD_ENABLED": "1"}, "compact"))
        self.assertIn("Reply gates: ON (the marker file", self._boot("gates-mark", {}, marker=True))

    def test_reg055_live_state_rule_in_plugin_skill(self):
        text = (HOOK_SCRIPT.parent.parent / "skills" / "record-keeping" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("Live state beats records", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)

