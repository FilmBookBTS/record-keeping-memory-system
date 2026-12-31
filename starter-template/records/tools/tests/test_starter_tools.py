#!/usr/bin/env python3
"""Automated regression suite for the record-keeping starter tools (rk-guard 1.0.5).

The suite tests the tools beside it (records/tools/) on a new repository made from EXAMPLE_RECORDS, the starter's own
example records. It never reads the records of the repository it is in, so it passes there however they grow
(REG-060); check_records.sh and privacy_check.py check those.
Every check runs against a controlled clock (RK_NOW), so results do not change with the calendar (RK-069).
The REG-NNN identifiers below are entries in the kit's canonical register, plugins/rk-guard/REGRESSIONS.md.

Stage 1 - reproducible starter (REG-022): fresh starter passes on 2026-12-12, 12-14, 12-15 and a year later;
  initialized records fail on their real deadlines; no orphaned references; no invented owner decisions.
Stage 2 - one canonical validator (REG-030): identical findings and certificate for worktree / index / tree
  snapshots of the same content; staged content that differs from the working tree cannot borrow its result;
  version in every result; legacy repositories reported; thin wrappers; shared SHA256SUMS inventory.
Stage 3 - evidence identity (REG-017): the 14 acceptance cases of the Codex audit, Section 5.1, Stage 3.
Stage 4 - pre-ask (REG-018): the 6 acceptance cases of Section 5.1 Stage 4, plus phrases and aliases,
  INDEX_MAX_AGE_MIN migration, per-source counts and a portable wrapper.
Stage 5 - schemas (REG-019, REG-021, REG-023 to REG-029): shared decision-ID parser, quotes, prefixed
  supersession, routing rows and receipts, [A10] vs [A1], strict dates, Tier 2 helper schema, regression test
  references, registry completeness, STATE.md size and counts, cross-branch ID clashes, privacy allowlist.
Stage 7 - receipt lifecycle (REG-037); Stage 8 - owner-message index (REG-038).
Sign-off fixes: REG-042 (coverage, provenance, per-thread freshness), REG-043 (receipts need a captured owner
  answer), REG-044 (removed evidence), REG-049 (question ids compare by number).
Kept from 1.0.2: D-185 rules 1, 2 and 4, T10b, T18, V-016, scheduled-task line, Family B, privacy, diff helper.
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import json
import os
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parents[1]
NOW = "2026-12-12T15:00Z"
TIER2_HEADER = "| ID | Date | Rule (Never Repeat) | Verification Check |"


def run(cmd, cwd, env_extra=None, now=NOW):
    env = os.environ.copy()
    for k in ("RK_NOW", "RK_COMPARE_BASE", "CHECK_BRANCHES", "LEGACY_QUOTES_WARN"):
        env.pop(k, None)
    if now:
        env["RK_NOW"] = now
    if env_extra:
        env.update(env_extra)
    return subprocess.run([str(c) for c in cmd], cwd=str(cwd), capture_output=True, text=True, env=env, timeout=60)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rk_starter_test_"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def ok(self, r):
        self.assertEqual(r.returncode, 0, r.args if not r.stdout and not r.stderr else r.stdout + r.stderr)
        return r

    def make_repo_copy(self, name="repo"):
        """A new records repository: EXAMPLE_RECORDS with the tools of the repository this suite is in."""
        dst = self.tmp / name
        # sources.conf is not a tool: it holds the settings of the repository it is in
        shutil.copytree(TOOLS_DIR, dst / "records" / "tools", ignore=shutil.ignore_patterns("__pycache__", "sources.conf"))
        for rel, text in EXAMPLE_RECORDS.items():
            path = dst / "records" / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        (dst / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
        self.ok(run(["git", "init", "-q", "-b", "main"], dst))
        self.ok(run(["git", "config", "user.email", "test@example.invalid"], dst))
        self.ok(run(["git", "config", "user.name", "Test"], dst))
        self.ok(run(["bash", "records/tools/refresh_sums.sh"], dst))
        self.ok(run(["git", "add", "."], dst))
        self.ok(run(["git", "commit", "-q", "-m", "init"], dst))
        return dst

    def check(self, repo, *extra, now=NOW, branches="0", env=None):
        e = {"CHECK_BRANCHES": branches}
        e.update(env or {})
        return run(["bash", "records/tools/check_records.sh", *extra], repo, e, now=now)

    def sums(self, repo):
        self.ok(run(["bash", "records/tools/refresh_sums.sh"], repo))

    def commit(self, repo, msg="change"):
        self.sums(repo)
        self.ok(run(["git", "add", "-A"], repo))
        self.ok(run(["git", "commit", "-q", "-m", msg], repo))

    def append(self, path: Path, text: str):
        path.write_text(path.read_text(encoding="utf-8") + text, encoding="utf-8")

    def findings(self, r):
        return [ln for ln in r.stdout.splitlines() if re.match(r"^(ERROR|WARN |UNKNOWN|MIGRATE|INFO ) ", ln)]


# ------------------------------------------------------------------------------------------- Stage 1 (REG-022)

class TestStage1ReproducibleStarter(Base):
    def test_fresh_starter_passes_on_any_date(self):
        repo = self.make_repo_copy()
        for now in ("2026-12-12", "2026-12-14", "2026-12-15", "2027-12-15T23:59Z"):
            r = self.check(repo, now=now)
            self.assertEqual(r.returncode, 0, f"{now}: {r.stdout}")
            self.assertIn("UNINITIALIZED", r.stdout)
            self.assertNotIn("ERROR", r.stdout)
        r = self.check(repo, now=None)  # the real clock, whatever today is
        self.assertEqual(r.returncode, 0, r.stdout)
        self.ok(run([sys.executable, "-I", "records/tools/privacy_check.py"], repo))

    def test_initialized_records_fail_on_their_real_deadlines(self):
        repo = self.make_repo_copy()
        self.ok(run([sys.executable, "-I", "records/tools/rk_validate.py", "init"], repo, now="2026-12-12T10:00Z"))
        cfg = json.loads((repo / "records" / "rk-config.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg["initialized_utc"], "2026-12-12T10:00Z")
        r = self.check(repo, now="2026-12-14T10:00Z")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("SCHEDULE_MISSING", r.stdout)
        r = self.check(repo, now="2026-12-16T11:00Z")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("ERROR SCHEDULE_MISSING", r.stdout)
        self.assertIn("ERROR CHECK_LOG_NONE", r.stdout)
        # Owner asked, a scheduled task exists and a complete run is logged: passes until NEXT + 1 day.
        tdc = repo / "records" / "ops" / "THREE_DAY_CHECK.md"
        tdc.write_text(tdc.read_text(encoding="utf-8").replace("Scheduled task: NONE (not yet asked)",
                                                               "Scheduled task: trig_example_0001"), encoding="utf-8")
        self.append(repo / "records" / "ops" / "CHECK_LOG.md", (
            "\n```text\nCHECK 2026-12-15 09:00 UTC | run #1 | prev: none\nSOURCE: records@main:abc1234\n"
            "OPEN: RK-01, RK-02 | PENDING DECISIONS: none\nLINT: rk_validate 1.0.3 PASS at 1a2b3c4\n"
            "RESULT: COMPLETE\nNEXT: 2026-12-18\n```\n"))
        self.sums(repo)
        self.assertEqual(self.check(repo, now="2026-12-19T12:00Z").returncode, 0)
        r = self.check(repo, now="2026-12-20T12:00Z")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("CHECK_LOG_OVERDUE", r.stdout)
        # Asking the owner restarts a 3-day window; an old ask fails.
        tdc.write_text(tdc.read_text(encoding="utf-8").replace("Scheduled task: trig_example_0001",
                                                               "Scheduled task: NONE (asked 2026-12-14)"), encoding="utf-8")
        self.sums(repo)
        self.assertIn("ERROR SCHEDULE_MISSING", self.check(repo, now="2026-12-18").stdout)
        # Running init again changes nothing.
        r = self.ok(run([sys.executable, "-I", "records/tools/rk_validate.py", "init"], repo, now="2027-01-01"))
        self.assertIn("already initialized", r.stdout)

    def test_check_log_runs_are_validated(self):
        repo = self.make_repo_copy()
        log = repo / "records" / "ops" / "CHECK_LOG.md"
        base = log.read_text(encoding="utf-8")
        cases = {
            "increase by one": ("CHECK 2026-12-10 09:00 UTC | run #1 | prev: none\nSOURCE: s\nRESULT: COMPLETE\nNEXT: 2026-12-13\n"
                            "CHECK 2026-12-11 09:00 UTC | run #3 | prev: 2026-12-10\nSOURCE: s\nRESULT: COMPLETE\nNEXT: 2026-12-14\n"),
            "RESULT": "CHECK 2026-12-10 09:00 UTC | run #1 | prev: none\nSOURCE: s\nNEXT: 2026-12-13\n",
            "NEXT": "CHECK 2026-12-10 09:00 UTC | run #1 | prev: none\nSOURCE: s\nRESULT: COMPLETE\nNEXT: 2026-02-30\n",
            "in the future": "CHECK 2027-01-10 09:00 UTC | run #1 | prev: none\nSOURCE: s\nRESULT: COMPLETE\nNEXT: 2027-01-13\n",
        }
        for word, block in cases.items():
            log.write_text(base + "\n" + block, encoding="utf-8")
            self.sums(repo)
            r = self.check(repo)
            self.assertEqual(r.returncode, 1, f"{word}: {r.stdout}")
            self.assertIn(word, r.stdout)

    def test_no_orphaned_example_references(self):
        repo = self.make_repo_copy()
        ledger = repo / "records" / "WORK_LEDGER.csv"
        self.append(ledger, "RK-03,0,Read the install guide,Open,Owner,docs/INSTALL.md and records/INSTALL.md,\n")
        self.sums(repo)
        r = self.check(repo)
        self.assertEqual(r.returncode, 1)
        self.assertIn("ORPHAN_REFERENCE", r.stdout)
        self.assertIn("records/INSTALL.md", r.stdout)
        repo2 = self.make_repo_copy("repo2")
        self.append(repo2 / "records" / "ops" / "CHECK_LOG.md", (
            "\n```text\nCHECK 2026-12-10 20:00 UTC | run #1 | prev: none\nSOURCE: records@main:bootstrap\n"
            "OPEN: RK-01, RK-02, RK-03 | PENDING DECISIONS: Q-01\nRESULT: COMPLETE\nNEXT: 2026-12-13\n```\n"))
        self.sums(repo2)
        r = self.check(repo2)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("OPEN names RK-03", r.stdout)
        self.assertIn("PENDING DECISIONS names Q-01", r.stdout)

    def test_reg063_an_id_of_three_parts_is_read_as_a_whole(self):
        """The ledgers accept RK-99-1. The report that named it failed, because RK-99 was not in any of them."""
        repo = self.make_repo_copy()
        self.append(repo / "records" / "WORK_LEDGER.csv", "RK-99-1,0,A part of a thing,Open,Claude,none,\n")
        log = repo / "records" / "ops" / "CHECK_LOG.md"
        empty = log.read_text(encoding="utf-8")
        for field, value, named in (("OPEN", "RK-01, RK-99-1", ""), ("UNPROVEN", "RK-99-1 (no page)", ""),
                                    ("OPEN", "RK-01-as before", ""), ("OPEN", "RK-99-2", "RK-99-2"),
                                    ("UNPROVEN", "RK-01, RK-98-1", "RK-98-1"), ("OPEN", "RK-99", "RK-99")):
            with self.subTest(field=field, value=value):
                log.write_text(empty + "\n```text\nCHECK 2026-12-10 20:00 UTC | run #1 | prev: none\nSOURCE: here"
                               f"\n{field}: {value}\nRESULT: INCOMPLETE\nNEXT: 2026-12-13\n```\n", encoding="utf-8")
                self.sums(repo)
                r = self.check(repo)
                self.assertEqual(re.findall(r"(?m)^ERROR ORPHAN_REFERENCE: .* names (\S+), which", r.stdout),
                                 [named] * bool(named), r.stdout)
                self.assertEqual(r.returncode, int(bool(named)), r.stdout)

    def test_no_invented_owner_decisions_or_records(self):
        records = self.make_repo_copy() / "records"
        for p in [records / "DECISION_LOG.md"] + sorted((records / "workstreams").glob("*/DECISION_LOG.md")):
            rows = [ln for ln in p.read_text(encoding="utf-8").splitlines()
                    if re.match(r"^\|\s*`?([A-Z][A-Z0-9]*-[A-Z]?\d+)", ln)]
            self.assertEqual(rows, [], f"{p} ships an owner decision nobody made")
        text = "\n".join(p.read_text(encoding="utf-8") for p in records.rglob("*.md"))
        self.assertNotIn("Owner approved", text)
        self.assertNotRegex((records / "ops" / "CHECK_LOG.md").read_text(encoding="utf-8"), r"(?m)^CHECK ")
        cfg = json.loads((records / "rk-config.json").read_text(encoding="utf-8"))
        self.assertIsNone(cfg["initialized_utc"])


# ------------------------------------------------------------------------------------------- Stage 2 (REG-030)

class TestStage2CanonicalValidator(Base):
    def test_equivalent_snapshots_give_identical_findings(self):
        repo = self.make_repo_copy()
        self.append(repo / "records" / "WORK_LEDGER.csv", "RK-03,1,Watch the store launch,Open LIVE,Owner,,2026-12-01\n")
        self.commit(repo)
        outs = {}
        for snap in ("worktree", "index", "tree:HEAD"):
            r = self.check(repo, "--snapshot", snap, "--json")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            j = json.loads(r.stdout)
            self.assertEqual(j["snapshot"], snap)
            outs[snap] = (j["findings"], j["certificate"])
        self.assertTrue(any(f["code"] == "D185_RULE4_STALE" for f in outs["worktree"][0]))
        self.assertEqual(outs["worktree"], outs["index"])
        self.assertEqual(outs["worktree"], outs["tree:HEAD"])

    def test_staged_content_cannot_borrow_the_working_tree_result(self):
        repo = self.make_repo_copy()
        ledger = repo / "records" / "WORK_LEDGER.csv"
        good = ledger.read_text(encoding="utf-8")
        ledger.write_text(good + "RK-03,1,Launch,Done partial,Owner,x,2026-12-10\n", encoding="utf-8")
        self.sums(repo)
        self.ok(run(["git", "add", "-A"], repo))
        ledger.write_text(good, encoding="utf-8")
        self.sums(repo)
        wt = self.check(repo, "--json")
        ix = self.check(repo, "--snapshot", "index", "--json")
        self.assertEqual(wt.returncode, 0, wt.stdout)
        self.assertEqual(ix.returncode, 1, ix.stdout)
        self.assertNotEqual(json.loads(wt.stdout)["certificate"], json.loads(ix.stdout)["certificate"])

    def test_validator_version_in_every_result(self):
        repo = self.make_repo_copy()
        for r in (self.check(repo), self.check(repo, "--json")):
            self.assertIn("1.0.5", r.stdout)
        self.append(repo / "records" / "WORK_LEDGER.csv", "RK-03,1,x,Opened,Owner,,\n")
        self.sums(repo)
        r = self.check(repo)
        self.assertEqual(r.returncode, 1)
        self.assertTrue(r.stdout.startswith("rk_validate 1.0.5 | schema 1 | snapshot worktree | certificate sha256:"))
        self.assertEqual(json.loads(self.check(repo, "--json").stdout)["validator_version"], "1.0.5")

    def test_legacy_and_version_mismatch_reported(self):
        repo = self.make_repo_copy()
        cfg = repo / "records" / "rk-config.json"
        cfg.write_text('{"schema_version": 1, "min_validator_version": "9.9.9", "initialized_utc": null}\n',
                       encoding="utf-8")
        self.sums(repo)
        r = self.check(repo)
        self.assertEqual(r.returncode, 1)
        self.assertIn("VALIDATOR_TOO_OLD", r.stdout)
        cfg.write_text('{"schema_version": 2, "min_validator_version": "1.0.5", "initialized_utc": null}\n',
                       encoding="utf-8")
        self.sums(repo)
        self.assertIn("SCHEMA_TOO_NEW", self.check(repo).stdout)
        cfg.unlink()
        self.sums(repo)
        r = self.check(repo)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("MIGRATE LEGACY_REPOSITORY", r.stdout)
        self.assertIn("schema 0", r.stdout)

    def test_legacy_repository_is_advisory_and_exits_zero(self):
        # A 1.0.2-shaped repository: no rk-config.json, legacy tables, plus problems that 1.0.3 blocks on.
        repo = self.make_repo_copy()
        (repo / "records" / "rk-config.json").unlink()
        self.append(repo / "records" / "WORK_LEDGER.csv",
                    "RK-09,1,Ship it,Done,Claude,records/README.md (see the plan section),2026-02-30\n")
        st = repo / "records" / "workstreams" / "example-store" / "STATE.md"
        st.write_text(st.read_text(encoding="utf-8") + "x" * 5000 + "\n", encoding="utf-8")
        self.sums(repo)
        for now in (NOW, "2027-12-15T15:00Z"):
            r = self.check(repo, now=now)
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertNotIn("\nERROR", "\n" + r.stdout)
            self.assertIn("MIGRATE LEGACY_REPOSITORY", r.stdout)
            self.assertIn("WARN  STATE_TOO_LARGE", r.stdout)
            self.assertIn("[legacy repository: advisory until migrated]", r.stdout)
            self.assertIn("MIGRATE LEGACY_ADVISORY", r.stdout)
            self.assertTrue(r.stdout.rstrip().endswith("PASS"))
        # Checks that 1.0.2 already blocked on still block: integrity and secrets.
        (repo / "records" / "notes.md").write_text("api_key = 'abcd1234efgh5678ijkl'\n", encoding="utf-8")
        self.sums(repo)
        r = self.check(repo)
        self.assertEqual(r.returncode, 1)
        self.assertIn("ERROR SECRET", r.stdout)
        (repo / "records" / "notes.md").unlink()
        self.sums(repo)
        (repo / "records" / "README.md").write_text("tampered\n", encoding="utf-8")
        r = self.check(repo)
        self.assertEqual(r.returncode, 1)
        self.assertIn("ERROR SUMS_MISMATCH", r.stdout)

    def test_wrappers_are_thin_and_sums_share_one_inventory(self):
        repo = self.make_repo_copy()
        direct = run([sys.executable, "-I", "records/tools/rk_validate.py", "check"], repo, {"CHECK_BRANCHES": "0"})
        self.assertEqual(direct.stdout, self.check(repo).stdout)
        for w in ("check_records.sh", "refresh_sums.sh", "build_index.sh", "mark_superseded.sh"):
            body = (TOOLS_DIR / w).read_text(encoding="utf-8")
            self.assertIn("rk_validate.py", body)
            self.assertLess(len(body.splitlines()), 20, w)
            for gnu in ("sha256sum", "comm ", "date -d", "stat -c", "readlink -f"):
                self.assertNotIn(gnu, body, w)
        spaced = repo / "records" / "evidence" / "notes with spaces.md"
        spaced.write_text("note\n", encoding="utf-8")
        self.sums(repo)
        self.assertEqual(self.check(repo).returncode, 0)
        spaced.write_text("note changed\n", encoding="utf-8")
        r = self.check(repo)
        self.assertEqual(r.returncode, 1)
        self.assertIn("notes with spaces.md", r.stdout)
        (repo / "records" / "evidence" / "new.md").write_text("x\n", encoding="utf-8")
        self.assertIn("not listed: evidence/new.md", self.check(repo).stdout)

    def test_build_index_batched_and_keeps_unscanned_stores(self):
        repo = self.make_repo_copy()
        (repo / "docs").mkdir()
        (repo / "docs" / "plan.md").write_text("plan\n", encoding="utf-8")
        self.ok(run(["git", "add", "-A"], repo))
        self.ok(run(["git", "commit", "-q", "-m", "docs"], repo))
        idx = repo / "records" / "ARTIFACT_INDEX.tsv"
        self.append(idx, "laptop\t-\told.pdf\t" + "a" * 64 + "\t10\t2026-12-01T00:00Z\n")
        self.ok(run(["bash", "records/tools/build_index.sh"], repo))
        rows = idx.read_text(encoding="utf-8").splitlines()
        self.assertTrue(any("\tdocs/plan.md\t" in r for r in rows), rows)
        self.assertTrue(any(r.startswith("laptop\t") for r in rows), "unscanned store dropped")
        self.assertFalse(any("\trecords/" in r for r in rows))


# ------------------------------------------------------------------------------------------- Stage 3 (REG-017)

class TestStage3EvidenceIdentity(Base):
    """Codex audit Section 5.1, Stage 3: the 14 acceptance cases."""

    PLAN = ("# Store plan\n\n## Pricing\n\nStarter package: 49.\n\n## Launch\n\nLaunch in spring.\n\n"
            "<!-- rk:section faq -->\nFAQ v1\n<!-- rk:end faq -->\n")

    def review(self, repo, ledger, ref, note="", result="confirmed", now=NOW, expect=0):
        cmd = [sys.executable, "-I", "records/tools/rk_validate.py", "review", "--ledger", ledger, "--ref", ref,
               "--result", result]
        if note:
            cmd += ["--note", note]
        r = run(cmd, repo, now=now)
        self.assertEqual(r.returncode, expect, r.stdout + r.stderr)
        return r

    def fixture(self, name="repo"):
        repo = self.make_repo_copy(name)
        ws = repo / "records" / "workstreams" / "example-store"
        (ws / "evidence").mkdir()
        (ws / "evidence" / "plan.md").write_text(self.PLAN, encoding="utf-8")
        (ws / "evidence" / "copy.md").write_text("Hero copy v1\n", encoding="utf-8")
        self.append(ws / "WORK_LEDGER.csv",
                    "ST-02,1,Set starter pricing,Open,Claude,,\nST-03,1,Publish hero copy,Done,Claude,"
                    "records/workstreams/example-store/evidence/copy.md,2026-12-11\n")
        ev = "records/workstreams/example-store/evidence/"
        self.review(repo, "ST-01", ev + "plan.md")
        self.review(repo, "ST-01", ev + "copy.md")
        self.review(repo, "ST-02", ev + "plan.md#pricing")
        self.review(repo, "ST-03", ev + "copy.md")
        self.commit(repo, "evidence")
        r = self.check(repo)
        self.assertEqual(r.returncode, 0, r.stdout)
        return repo, ws

    def test_01_evidence_changed_row_unreviewed_fails(self):
        repo, ws = self.fixture()
        self.append(ws / "evidence" / "plan.md", "New section added.\n")
        self.sums(repo)  # a checksum refresh is not a review
        r = self.check(repo)
        self.assertEqual(r.returncode, 1)
        self.assertIn("ERROR STALE_EVIDENCE: ST-01: records/workstreams/example-store/evidence/plan.md changed", r.stdout)

    def test_02_editing_a_different_row_does_not_resolve_it(self):
        repo, ws = self.fixture()
        self.append(ws / "evidence" / "copy.md", "Hero copy v2\n")
        self.review(repo, "ST-03", "records/workstreams/example-store/evidence/copy.md", note="v2 approved")
        led = ws / "WORK_LEDGER.csv"
        led.write_text(led.read_text(encoding="utf-8").replace("Set starter pricing,Open", "Set starter pricing,Blocked"),
                       encoding="utf-8")
        self.sums(repo)
        r = self.check(repo)
        self.assertEqual(r.returncode, 1)
        self.assertIn("STALE_EVIDENCE: ST-01: records/workstreams/example-store/evidence/copy.md", r.stdout)
        self.assertNotIn("STALE_EVIDENCE: ST-03", r.stdout)

    def test_03_changed_and_explicitly_reviewed_passes(self):
        repo, ws = self.fixture()
        self.append(ws / "evidence" / "plan.md", "More.\n")
        self.review(repo, "ST-01", "records/workstreams/example-store/evidence/plan.md", expect=3)  # needs a note
        self.review(repo, "ST-01", "records/workstreams/example-store/evidence/plan.md",
                    note="Read the new section; seeding still pending")
        self.sums(repo)
        self.assertEqual(self.check(repo).returncode, 0)

    def test_04_open_status_kept_after_legitimate_review_passes(self):
        repo, ws = self.fixture()
        self.append(ws / "evidence" / "plan.md", "More.\n")
        self.review(repo, "ST-01", "records/workstreams/example-store/evidence/plan.md", result="changed",
                    note="Plan grew; the seeding task is still open")
        self.sums(repo)
        r = self.check(repo)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("ST-01,0,Seed example-store workstream from owner handoff packet,Open",
                      (ws / "WORK_LEDGER.csv").read_text(encoding="utf-8"))

    def test_05_two_changes_within_one_day_detected(self):
        repo, ws = self.fixture()
        ref = "records/workstreams/example-store/evidence/plan.md"
        self.append(ws / "evidence" / "plan.md", "Morning edit.\n")
        self.review(repo, "ST-01", ref, note="morning edit read", now="2026-12-12T09:00Z")
        self.append(ws / "evidence" / "plan.md", "Afternoon edit.\n")
        self.sums(repo)
        r = self.check(repo, now="2026-12-12T16:00Z")
        self.assertEqual(r.returncode, 1)
        self.assertIn("STALE_EVIDENCE: ST-01", r.stdout)

    def test_06_multi_file_evidence_one_changed_detected(self):
        repo, ws = self.fixture()
        self.append(ws / "evidence" / "copy.md", "tweak\n")
        self.sums(repo)
        r = self.check(repo)
        self.assertIn("STALE_EVIDENCE: ST-01: records/workstreams/example-store/evidence/copy.md", r.stdout)
        self.assertNotIn("STALE_EVIDENCE: ST-01: records/workstreams/example-store/evidence/plan.md", r.stdout)

    def test_07_identical_content_after_rebase_passes(self):
        repo, ws = self.fixture()
        self.ok(run(["git", "checkout", "-q", "-b", "feature"], repo))
        (repo / "notes.txt").write_text("feature work\n", encoding="utf-8")
        self.ok(run(["git", "add", "-A"], repo))
        self.ok(run(["git", "commit", "-q", "-m", "feature"], repo))
        self.ok(run(["git", "checkout", "-q", "main"], repo))
        (repo / "other.txt").write_text("main work\n", encoding="utf-8")
        self.ok(run(["git", "add", "-A"], repo))
        self.ok(run(["git", "commit", "-q", "-m", "main"], repo))
        self.ok(run(["git", "checkout", "-q", "feature"], repo))
        self.ok(run(["git", "rebase", "-q", "main"], repo))
        r = self.check(repo, "--snapshot", "tree:HEAD")
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_08_fresh_clone_and_09_shallow_clone_pass(self):
        repo, ws = self.fixture()
        for name, extra in (("fresh", []), ("shallow", ["--depth", "1"])):
            dst = self.tmp / name
            self.ok(run(["git", "clone", "-q", *extra, f"file://{repo}", str(dst)], self.tmp))
            r = self.check(dst)
            self.assertEqual(r.returncode, 0, f"{name}: {r.stdout}")
            self.assertNotIn("STALE_EVIDENCE", r.stdout)
            if name == "shallow":
                self.assertIn("shallow clone (T10b)", r.stdout)

    def test_10_required_evidence_deleted_fails(self):
        repo, ws = self.fixture()
        (ws / "evidence" / "copy.md").unlink()
        self.sums(repo)
        r = self.check(repo)
        self.assertEqual(r.returncode, 1)
        self.assertIn("EVIDENCE_MISSING: ST-03", r.stdout)

    def test_11_renamed_without_reference_update_fails(self):
        repo, ws = self.fixture()
        self.ok(run(["git", "mv", "records/workstreams/example-store/evidence/plan.md",
                     "records/workstreams/example-store/evidence/plan-v2.md"], repo))
        self.sums(repo)
        r = self.check(repo, "--snapshot", "worktree")
        self.assertEqual(r.returncode, 1)
        self.assertIn("EVIDENCE_MISSING: ST-01: required evidence records/workstreams/example-store/evidence/plan.md", r.stdout)
        self.assertIn("deleted or renamed", r.stdout)

    def test_12_unrelated_section_change_passes_related_fails(self):
        repo, ws = self.fixture()
        plan = ws / "evidence" / "plan.md"
        led = ws / "EVIDENCE.csv"
        # Only ST-02 is scoped to #pricing; drop ST-01's whole-file reference to isolate the section rule.
        led.write_text("\n".join(ln for ln in led.read_text(encoding="utf-8").splitlines()
                                 if not ln.startswith("ST-01,example-store,records/workstreams/example-store/evidence/plan.md,"))
                       + "\n", encoding="utf-8")
        plan.write_text(plan.read_text(encoding="utf-8").replace("Launch in spring.", "Launch in summer."), encoding="utf-8")
        self.sums(repo)
        r = self.check(repo)
        self.assertEqual(r.returncode, 0, r.stdout)
        plan.write_text(plan.read_text(encoding="utf-8").replace("Starter package: 49.", "Starter package: 59."),
                        encoding="utf-8")
        self.sums(repo)
        r = self.check(repo)
        self.assertEqual(r.returncode, 1)
        self.assertIn("STALE_EVIDENCE: ST-02: records/workstreams/example-store/evidence/plan.md#pricing", r.stdout)
        # Marker-delimited sections work too, and a missing section is an error.
        self.review(repo, "ST-02", "records/workstreams/example-store/evidence/plan.md#pricing", note="59 approved")
        self.review(repo, "ST-02", "records/workstreams/example-store/evidence/plan.md#faq")
        self.sums(repo)
        self.assertEqual(self.check(repo).returncode, 0)
        plan.write_text(plan.read_text(encoding="utf-8").replace("<!-- rk:section faq -->", ""), encoding="utf-8")
        self.sums(repo)
        self.assertIn("section 'faq' not found", self.check(repo).stdout)

    def test_13_external_evidence_is_explicit_unknown(self):
        repo, ws = self.fixture()
        self.review(repo, "ST-01", "https://shop.example.invalid/launch", result="unavailable", note="site offline")
        r = run([sys.executable, "-I", "records/tools/rk_validate.py", "review", "--ledger", "ST-02",
                 "--ref", "https://shop.example.invalid/pricing", "--kind", "external"], repo)
        self.ok(r)
        self.sums(repo)
        r = self.check(repo)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("UNKNOWN EXTERNAL_EVIDENCE", r.stdout)
        self.assertEqual(r.stdout.count("UNKNOWN EXTERNAL_EVIDENCE"), 2)

    def test_14_uninitialized_legacy_record_is_a_migration_finding(self):
        repo = self.make_repo_copy()
        self.append(repo / "records" / "WORK_LEDGER.csv",
                    "RK-03,1,Draft launch plan,Open,Claude,records/README.md (see the plan section),\n")
        self.sums(repo)
        r = self.check(repo)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("MIGRATE LEGACY_PROSE_EVIDENCE", r.stdout)
        self.assertIn("RK-03", r.stdout)

    def test_review_record_required_against_base_and_no_self_reference(self):
        repo, ws = self.fixture()
        evf = ws / "EVIDENCE.csv"
        rows = list(csv.reader(io.StringIO(evf.read_text(encoding="utf-8"))))
        self.append(ws / "evidence" / "copy.md", "v2\n")
        import hashlib
        new = "sha256:" + hashlib.sha256((ws / "evidence" / "copy.md").read_bytes()).hexdigest()
        for r in rows[1:]:
            if r[2].endswith("copy.md"):
                r[4] = new  # digest swapped in with no new verified_utc and no note: an automatic refresh
        buf = io.StringIO()
        csv.writer(buf, lineterminator="\n").writerows(rows)
        evf.write_text(buf.getvalue(), encoding="utf-8")
        self.sums(repo)
        self.assertEqual(self.check(repo).returncode, 0)  # without a base there is nothing to compare
        r = self.check(repo, "--compare-base", "HEAD")
        self.assertEqual(r.returncode, 1)
        self.assertIn("REVIEW_RECORD_MISSING", r.stdout)
        self.review(repo, "ST-01", "records/SHA256SUMS", expect=0)
        self.sums(repo)
        self.assertIn("EVIDENCE_SELF_REFERENCE", self.check(repo).stdout)

    def test_done_row_with_pending_evidence_fails(self):
        repo, ws = self.fixture()
        r = run([sys.executable, "-I", "records/tools/rk_validate.py", "review", "--ledger", "ST-03", "--ref",
                 "https://example.invalid/proof", "--kind", "external", "--result", "pending"], repo)
        self.sums(repo)
        r = self.check(repo)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("EVIDENCE_PENDING", r.stdout)

    def test_reg044_removed_evidence_needs_a_retirement_or_replacement_record(self):
        """REG-044 (Codex B3): under --compare-base, an evidence association that disappears from an active
        ledger item fails unless it is kept as 'retired' with a note or a replacing row names it."""
        repo, ws = self.fixture()
        ev = "records/workstreams/example-store/evidence/"
        evf, led = ws / "EVIDENCE.csv", ws / "WORK_LEDGER.csv"
        # The hero copy changes (ST-01 and the Done ST-03 cite it). Instead of a review, both rows are deleted;
        # ST-02 is dropped together with its evidence row.
        self.append(ws / "evidence" / "copy.md", "Hero copy v2\n")
        led.write_text(led.read_text(encoding="utf-8").replace("ST-02,1,Set starter pricing,Open,",
                                                                 "ST-02,1,Set starter pricing,Dropped,"),
                       encoding="utf-8")
        evf.write_text("".join(ln for ln in evf.read_text(encoding="utf-8").splitlines(keepends=True)
                               if not (ln.startswith(("ST-01,", "ST-03,")) and "/evidence/copy.md," in ln)
                               and not ln.startswith("ST-02,")), encoding="utf-8")
        self.sums(repo)
        r = self.check(repo)
        self.assertEqual(r.returncode, 0, r.stdout)  # the candidate alone looks clean
        r = self.check(repo, "--compare-base", "HEAD")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("EVIDENCE_REMOVED: ST-03: evidence " + ev + "copy.md", r.stdout)
        self.assertIn("EVIDENCE_REMOVED: ST-01: evidence " + ev + "copy.md", r.stdout)
        self.assertNotIn("EVIDENCE_REMOVED: ST-02", r.stdout)  # a dropped item's evidence may go
        # A retirement needs a note; a retired row is history, so its changed digest is not checked again.
        self.review(repo, "ST-03", ev + "copy.md", result="retired", expect=3)
        self.review(repo, "ST-03", ev + "copy.md", result="retired", note="hero copy retired with the launch")
        # A new row alone does not account for the removed one: it must say what it replaces.
        (ws / "evidence" / "copy-v2.md").write_text("Hero copy v2\n", encoding="utf-8")
        self.review(repo, "ST-01", ev + "copy-v2.md", note="new hero copy")
        self.sums(repo)
        r = self.check(repo, "--compare-base", "HEAD")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertNotIn("EVIDENCE_REMOVED: ST-03", r.stdout)
        self.assertNotIn("STALE_EVIDENCE: ST-03", r.stdout)
        self.assertIn("EVIDENCE_REMOVED: ST-01: evidence " + ev + "copy.md", r.stdout)
        self.review(repo, "ST-01", ev + "copy-v2.md", note="replaces " + ev + "copy.md (new hero copy)")
        self.sums(repo)
        r = self.check(repo, "--compare-base", "HEAD")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertNotIn("EVIDENCE_REMOVED", r.stdout)
        # Once the retirement itself is in the base, the retired row may leave.
        self.commit(repo, "retire and replace")
        evf.write_text("".join(ln for ln in evf.read_text(encoding="utf-8").splitlines(keepends=True)
                               if ",retired," not in ln), encoding="utf-8")
        self.sums(repo)
        r = self.check(repo, "--compare-base", "HEAD")
        self.assertEqual(r.returncode, 0, r.stdout)


# ------------------------------------------------------------------------------------------- Stage 5 schemas

class TestStage5Schemas(Base):
    def add_decision(self, repo, ws, row):
        p = repo / "records" / "workstreams" / ws / "DECISION_LOG.md" if ws else repo / "records" / "DECISION_LOG.md"
        t = p.read_text(encoding="utf-8")
        hdr = "| ID | Date (UTC) | Approval Type | Owner Words (Verbatim) | Source |\n|---|---|---|---|---|\n"
        p.write_text(t.replace(hdr, hdr + row + "\n", 1), encoding="utf-8")

    def test_prefixed_decisions_duplicates_and_quotes(self):
        repo = self.make_repo_copy()
        self.add_decision(repo, "example-store", '| ST-D01 | 2026-12-11 14:00 | quote | "Use the blue theme." | msg-1 |')
        self.sums(repo)
        self.assertEqual(self.check(repo).returncode, 0)
        self.add_decision(repo, "example-store", '| ST-D1 | 2026-12-11 15:00 | quote | "Use red." | msg-2 |')
        self.add_decision(repo, "example-store", "| ST-D02 | 2026-12-11 16:00 | quote | Paraphrased choice | msg-3 |")
        self.add_decision(repo, "example-store", '| POD-D01 | 2026-12-11 16:00 | quote | "x" | msg-4 |')
        self.add_decision(repo, None, "| D-99 | 2026-12-10 12:00 | quote | Paraphrased decision with zero verbatim words | chat |")
        self.sums(repo)
        r = self.check(repo)
        self.assertEqual(r.returncode, 1)
        self.assertRegex(r.stdout, r"duplicate D ids: ST-D0?1 \(same id as line")
        self.assertIn("ST-D02: missing verbatim owner quote", r.stdout)
        self.assertIn("D-99: missing verbatim owner quote", r.stdout)
        self.assertIn("POD-D01 must use this workstream's prefix", r.stdout)

    def test_prefixed_supersession(self):
        repo = self.make_repo_copy()
        self.add_decision(repo, "example-store", '| ST-D01 | 2026-12-11 14:00 | card-option | "Option B" | card-7 |')
        draft = self.tmp / "draft.md"
        draft.write_text("# Draft\n\nOpen point: theme colour.\n", encoding="utf-8")
        r = self.ok(run(["bash", "records/tools/mark_superseded.sh", str(draft), "ST-D01", "theme chosen",
                         "--date", "2026-12-12"], repo))
        self.assertIn("marked", r.stdout)
        self.assertIn("SUPERSEDED 2026-12-12 by ST-D01: theme chosen. Read records/workstreams/example-store/"
                      "DECISION_LOG.md", draft.read_text(encoding="utf-8"))
        self.assertIn("already marked", self.ok(run(["bash", "records/tools/mark_superseded.sh", str(draft),
                                                     "ST-D01", "theme chosen"], repo)).stdout)
        self.assertEqual(run(["bash", "records/tools/mark_superseded.sh", str(draft), "ST-D09", "x"], repo).returncode, 3)
        self.assertEqual(run(["bash", "records/tools/mark_superseded.sh", str(draft), "ZZ-D01", "x"], repo).returncode, 3)
        self.assertEqual(run(["bash", "records/tools/mark_superseded.sh", str(draft), "nonsense", "x"], repo).returncode, 2)

    def test_question_routing_rows(self):
        repo = self.make_repo_copy()
        qr = repo / "records" / "workstreams" / "example-store" / "QUESTION_ROUTING.csv"
        state = repo / "records" / "workstreams" / "example-store" / "STATE.md"
        self.append(qr, 'ST-Q1,1,Which theme?,Accepted,"Blue",thread-msg-9,2026-12-11\n'
                        "ST-Q2,1,Launch date?,Open,,,2026-12-11\n")
        state.write_text(state.read_text(encoding="utf-8").replace("`0`", "`1`"), encoding="utf-8")
        self.sums(repo)
        self.assertEqual(self.check(repo).returncode, 0, self.check(repo).stdout)
        bad = qr.read_text(encoding="utf-8") + ("ST-Q2,2,Launch date (again)?,Open,,,2026-12-12\n"
                                                 'ST-Q3,1,Price?,Answered,"49",,2026-12-11\n'
                                                 "ST-Q4,1,Font?,Pending,,,2026-12-11\n")
        qr.write_text(bad, encoding="utf-8")
        self.sums(repo)
        r = self.check(repo)
        self.assertEqual(r.returncode, 1)
        self.assertIn("ROUTING_DUPLICATE_ACTIVE", r.stdout)
        self.assertIn("ST-Q3 v1: Answered needs a ReceiptRef", r.stdout)
        self.assertIn("ROUTING_STATUS", r.stdout)
        self.assertIn("STATE_COUNT", r.stdout)

    def test_reg049_question_ids_compare_by_number(self):
        """REG-049 (Codex polish): ST-Q1 and ST-Q01 are one question, so two active rows are duplicates."""
        repo = self.make_repo_copy()
        qr = repo / "records" / "workstreams" / "example-store" / "QUESTION_ROUTING.csv"
        state = repo / "records" / "workstreams" / "example-store" / "STATE.md"
        state.write_text(state.read_text(encoding="utf-8").replace("`0`", "`2`"), encoding="utf-8")
        header = qr.read_text(encoding="utf-8")
        for rows, codes in (("ST-Q1,1,Launch date?,Open,,,2026-12-11\n"
                             "ST-Q01,2,Launch date (again)?,Open,,,2026-12-12\n", ("ROUTING_DUPLICATE_ACTIVE",)),
                            ("ST-Q1,1,Launch date?,Open,,,2026-12-11\n"
                             "ST-Q01,1,Launch date?,Open,,,2026-12-11\n",
                             ("ROUTING_DUPLICATE_ACTIVE", "ROUTING_DUPLICATE:"))):
            qr.write_text(header + rows, encoding="utf-8")
            self.sums(repo)
            r = self.check(repo)
            self.assertEqual(r.returncode, 1, r.stdout)
            for code in codes:
                self.assertIn(code, r.stdout, rows)
            self.assertIn("ST-Q01", r.stdout)
        # ST-Q1 and ST-Q10 are different questions
        qr.write_text(header + "ST-Q1,1,Launch date?,Open,,,2026-12-11\nST-Q10,1,Price?,Open,,,2026-12-11\n",
                      encoding="utf-8")
        self.sums(repo)
        r = self.check(repo)
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_routing_transitions_against_base(self):
        repo = self.make_repo_copy()
        qr = repo / "records" / "workstreams" / "example-store" / "QUESTION_ROUTING.csv"
        self.append(qr, 'ST-Q1,1,Which theme?,Accepted,"Blue",thread-msg-9,2026-12-11\n')
        self.commit(repo)
        qr.write_text(qr.read_text(encoding="utf-8").replace('Accepted,"Blue"', 'Open,"Blue"'), encoding="utf-8")
        state = repo / "records" / "workstreams" / "example-store" / "STATE.md"
        state.write_text(state.read_text(encoding="utf-8").replace("`0`", "`1`"), encoding="utf-8")
        self.sums(repo)
        r = self.check(repo, "--compare-base", "HEAD")
        self.assertEqual(r.returncode, 1)
        self.assertIn("goes backwards", r.stdout)

    def test_acceptance_tokens_status_enum_and_strict_dates(self):
        repo = self.make_repo_copy()
        led = repo / "records" / "WORK_LEDGER.csv"
        self.append(led, '"RK-03",1,"[A1] Update copy","Done",Claude,"Verified [A10]",2026-12-10\n'
                         "RK-04,1,Ship,Opened,Claude,,\n"
                         "RK-05,1,Check,Open,Claude,,2026-02-30\n"
                         "RK-06,1,Watch,Open due:2026-02-30T10:00Z,Claude,,\n"
                         "RK-07,1,Future,Open,Claude,,2027-01-01\n")
        self.add_decision(repo, None, '| D-01 | 2026-13-01 10:00 | quote | "Yes" | msg |')
        self.sums(repo)
        r = self.check(repo)
        self.assertEqual(r.returncode, 1)
        self.assertIn("RK-03: Done missing evidence for acceptance part(s): A1", r.stdout)
        self.assertIn("RK-04: status 'Opened' must be exactly one of", r.stdout)
        self.assertIn("RK-05 verified_utc: '2026-02-30' is not a valid calendar date", r.stdout)
        self.assertIn("RK-06: malformed due timestamp '2026-02-30T10:00Z'", r.stdout)
        self.assertIn("RK-07 verified_utc: '2027-01-01' is in the future", r.stdout)
        self.assertIn("D-01 date: '2026-13-01 10:00' is not a valid", r.stdout)

    def test_regression_helper_writes_the_shipped_tier2_schema(self):
        repo = self.make_repo_copy()
        log = repo / "records" / "workstreams" / "example-store" / "REGRESSIONS.md"
        draft, final = self.tmp / "draft.txt", self.tmp / "final.txt"
        draft.write_text("Get a free store consultation today!\n", encoding="utf-8")
        final.write_text("Book an included store consultation with your starter package.\n", encoding="utf-8")
        r = self.ok(run([sys.executable, "-I", "records/tools/diff_to_regression.py", "--draft", draft, "--final",
                         final, "--log", log, "--rule", "Never call starter-package consultations 'free'",
                         "--check", "Search draft for 'free' before publishing"], repo))
        self.assertIn("ST-REG-002", r.stdout)
        rows = [ln for ln in log.read_text(encoding="utf-8").splitlines() if ln.startswith("| ST-REG-")]
        cells = [c.strip() for c in rows[-1].strip().split("|")[1:-1]]
        self.assertEqual(cells, ["ST-REG-002", "2026-12-12", "Never call starter-package consultations 'free'",
                                 "Search draft for 'free' before publishing"])
        self.sums(repo)
        self.assertEqual(self.check(repo).returncode, 0, self.check(repo).stdout)
        # A file that is not a Tier 2 ledger is refused, untouched.
        other = self.tmp / "OTHER.md"
        other.write_text("| Date | What | Rule | Check |\n|---|---|---|---|\n", encoding="utf-8")
        self.assertEqual(run([sys.executable, "-I", "records/tools/diff_to_regression.py", "--draft", draft,
                              "--final", final, "--log", other, "--rule", "r", "--check", "c", "--prefix", "ST"],
                             repo).returncode, 3)

    def test_every_automated_regression_reference_resolves(self):
        repo = self.make_repo_copy()
        reg = repo / "records" / "REGRESSIONS.md"
        self.append(reg, "| REG-001 | 2026-12-11 | Bundled row | Split rows | `CI-BLOCKS` | "
                         "`test_starter_tools.py::test_d185_rule1_multi_finding_blocked` |\n")
        self.sums(repo)
        self.assertEqual(self.check(repo).returncode, 0, self.check(repo).stdout)
        self.append(reg, "| REG-002 | 2026-12-11 | X | Y | `CI-BLOCKS` | `test_starter_tools.py::test_does_not_exist` |\n"
                         "| REG-003 | 2026-12-11 | X | Y | `HOOK-BLOCKS` | manual |\n"
                         "| REG-004 | 2026-12-11 | X | Y | `HOOK-BLOCKS` | `rk-guard:REG-006` |\n")
        self.sums(repo)
        r = self.check(repo)
        self.assertEqual(r.returncode, 1)
        self.assertIn("REG-002: test test_starter_tools.py::test_does_not_exist does not exist", r.stdout)
        self.assertIn("REG-003: enforcement", r.stdout)
        self.assertNotIn("REG-004", r.stdout)

    def test_registry_completeness(self):
        repo = self.make_repo_copy()
        ws = repo / "records" / "workstreams"
        (ws / "example-store" / "STATE.md").unlink()
        shutil.copytree(ws / "example-podcast", ws / "rogue")
        reg = repo / "records" / "REGISTRY.md"
        reg.write_text(reg.read_text(encoding="utf-8").replace("| `example-podcast` | `POD` |", "| `example-podcast` | `ST` |"),
                       encoding="utf-8")
        self.sums(repo)
        r = self.check(repo)
        self.assertEqual(r.returncode, 1)
        self.assertIn("workstream example-store: missing STATE.md", r.stdout)
        self.assertIn("records/workstreams/rogue/ is not registered", r.stdout)
        self.assertIn("prefix ST already used by example-store", r.stdout)

    def test_state_md_byte_limit(self):
        repo = self.make_repo_copy()
        st = repo / "records" / "workstreams" / "example-store" / "STATE.md"
        base = st.read_text(encoding="utf-8")

        def grow_to(n_bytes):
            pad = n_bytes - len(base.encode("utf-8")) - len("- note \n".encode("utf-8"))
            text = base + "- note " + "é" * (pad // 2) + "x" * (pad % 2) + "\n"
            st.write_text(text, encoding="utf-8")
            self.assertEqual(len(text.encode("utf-8")), n_bytes)
            self.sums(repo)
            return self.check(repo)

        r = grow_to(2048)                    # at the budget: silent
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertNotIn("STATE_OVER_BUDGET", r.stdout)
        for n in (2049, 4096):               # over 2,048 UTF-8 bytes: WARN only (Codex RK-026)
            r = grow_to(n)
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertIn(f"WARN  STATE_OVER_BUDGET: records/workstreams/example-store/STATE.md is {n} UTF-8 bytes",
                          r.stdout)
            self.assertNotIn("STATE_TOO_LARGE", r.stdout)
        r = grow_to(4097)                    # over 4,096: hard ERROR
        self.assertEqual(r.returncode, 1)
        self.assertIn("ERROR STATE_TOO_LARGE: records/workstreams/example-store/STATE.md is 4097 UTF-8 bytes",
                      r.stdout)

    def test_state_md_count_contradiction_is_error_even_when_small(self):
        repo = self.make_repo_copy()
        st = repo / "records" / "workstreams" / "example-store" / "STATE.md"
        t = st.read_text(encoding="utf-8")
        self.assertRegex(t, r"Open Questions:\*{0,2}\s*`?0`?")
        st.write_text(re.sub(r"(Open Questions:\*{0,2}\s*`?)0", r"\g<1>3", t, count=1), encoding="utf-8")
        self.sums(repo)
        r = self.check(repo)
        self.assertEqual(r.returncode, 1)
        self.assertIn("ERROR STATE_COUNT: records/workstreams/example-store/STATE.md says 3 open questions", r.stdout)

    def test_r17_cross_branch_id_clash_in_workstream_log(self):
        bare = self.tmp / "origin.git"
        self.ok(run(["git", "init", "-q", "--bare", str(bare)], self.tmp))
        repo = self.make_repo_copy()
        self.ok(run(["git", "remote", "add", "origin", str(bare)], repo))
        self.ok(run(["git", "push", "-q", "-u", "origin", "main"], repo))
        self.ok(run(["git", "checkout", "-q", "-b", "claude/a"], repo))
        self.add_decision(repo, "example-store", '| ST-D01 | 2026-12-11 14:00 | quote | "Blue." | msg-1 |')
        self.commit(repo)
        self.ok(run(["git", "push", "-q", "-u", "origin", "claude/a"], repo))
        self.ok(run(["git", "checkout", "-q", "main"], repo))
        self.ok(run(["git", "checkout", "-q", "-b", "claude/b"], repo))
        self.add_decision(repo, "example-store", '| ST-D01 | 2026-12-11 15:00 | quote | "Red." | msg-2 |')
        self.commit(repo)
        self.ok(run(["git", "fetch", "-q", "origin"], repo))
        r = self.check(repo, branches="1")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("ID clash: ST-D01", r.stdout)

    def test_privacy_positive_allowlist(self):
        repo = self.make_repo_copy()
        for name, data in (("records/evidence/shot.png", b"\x89PNG\r\n\x1a\n"), ("records/evidence/brief.docx", b"PK"),
                           ("records/evidence/blob.md", b"text\x00binary"), ("records/evidence/latin.txt", b"caf\xe9")):
            p = repo / name
            p.write_bytes(data)
            r = run([sys.executable, "-I", "records/tools/privacy_check.py"], repo)
            self.assertEqual(r.returncode, 1, name)
            self.assertIn("UNAPPROVED_CONTENT", r.stderr)
            p.unlink()
        (repo / "records" / "evidence" / "ok.md").write_text("reviewed text\n", encoding="utf-8")
        self.ok(run([sys.executable, "-I", "records/tools/privacy_check.py"], repo))
        for name in ("a.yml a.yaml a.conf a.toml a.cfg a.ini a.json A.TXT LICENSE CODEOWNERS .gitattributes .rk_scope "
                     ".editorconfig").split():
            (repo / "docs").mkdir(exist_ok=True)
            (repo / "docs" / name).write_text("reviewed text\n", encoding="utf-8")
        self.ok(run([sys.executable, "-I", "records/tools/privacy_check.py"], repo))

    def test_privacy_check_knows_what_belongs_in_external_storage(self):
        repo = self.make_repo_copy()
        limit = 5 * 1024 * 1024
        for name, size, said in (("docs/export.txt", limit, ""), ("docs/export.txt", limit + 1, "OVERSIZED_FILE: "),
                                 ("OWNER_MESSAGES.watermark.json", 3, "FORBIDDEN_FILE: "),
                                 ("docs/owner_messages.jsonl", 3, "FORBIDDEN_FILE: ")):
            with self.subTest(name=name, size=size):
                path = repo / name
                path.parent.mkdir(exist_ok=True)
                path.write_text("a" * size, encoding="utf-8")
                r = run([sys.executable, "-I", "records/tools/privacy_check.py"], repo)
                self.assertEqual(r.stderr.partition(name)[0], f"PRIVACY_ERROR: {said}" if said else "")
                self.assertEqual(r.returncode, 1 if said else 0)
                path.unlink()

    def test_reg058_privacy_check_reads_the_tools_too(self):
        """No name of a file keeps a secret out of the scan, and no tool needs an exception."""
        repo = self.make_repo_copy()
        fake_token = "ghp" + "_" + "1234567890abcdefghijklmnopqrstuvwxyz1234"
        for name in ("records/tools/privacy_check.py", "records/tools/rk_validate.py", "records/tools/check_records.sh",
                     "records/tools/tests/test_starter_tools.py", "docs/rk_validate.py", "check_records.sh"):
            with self.subTest(name=name):
                p = repo / name
                before = p.read_bytes() if p.exists() else b""
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(before + f"\n# {fake_token}\n".encode())
                r = run([sys.executable, "-I", "records/tools/privacy_check.py"], repo)
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertIn(f"SECRET_DETECTED: {name}:", r.stderr)
                p.write_bytes(before)
        self.ok(run([sys.executable, "-I", "records/tools/privacy_check.py"], repo))

    def test_reg058_only_the_tools_themselves_are_left_out(self):
        """The validator left out every file with the name of a tool, wherever it was."""
        repo = self.make_repo_copy()
        for name, left_out in (("notes/rk_validate.py", False), ("workstreams/example-store/check_records.sh", False),
                               ("tools/old/privacy_check.py", False), ("tools/tests/rk_validate.py", False),
                               ("tools/test_starter_tools.py", False), ("tools/tests/test_starter_tools.py", True)):
            with self.subTest(name=name):
                p = repo / "records" / name
                before = p.read_bytes() if p.exists() else b""
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(before + b"\n# pass" + b"word = superSecretWords123\n")
                self.sums(repo)
                r = self.check(repo)
                self.assertEqual(r.returncode, 0 if left_out else 1, r.stdout)
                self.assertEqual(f"ERROR SECRET: possible secret: {name}:" in r.stdout, not left_out, r.stdout)
                p.write_bytes(before) if before else p.unlink()

    def test_reg078_privacy_check_reads_every_file_that_git_keeps(self):
        """It left out the folders that tools fill, also when their files were committed."""
        repo = self.make_repo_copy()
        fake_token = "ghp" + "_" + "1234567890abcdefghijklmnopqrstuvwxyz1234"
        scan = [sys.executable, "-I", "records/tools/privacy_check.py"]
        secret, not_text = "SECRET_DETECTED: {}:1", "UNAPPROVED_CONTENT: {} "
        for name, said in (("node_modules/a/notes.txt", secret), ("docs/.venv/key.md", secret),
                           ("records/__pycache__/x.md", secret), ("node_modules/a/b.js", not_text),
                           ("records/tools/old.pyc", not_text), ("caf\u00e9/node_modules/a b.md", secret)):
            with self.subTest(name=name):
                path = repo / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(fake_token + "\n", encoding="utf-8")
                self.ok(run(scan, repo))   # only on this computer: no part of the records
                self.ok(run(["git", "add", "-f", name], repo))
                for command, folder in ((scan, repo), ([*scan[:2], repo / scan[2], repo], self.tmp)):
                    r = run(command, folder)
                    self.assertEqual(r.returncode, 1, r.stdout)
                    self.assertEqual(r.stderr.count("PRIVACY_ERROR"), 1, r.stderr)
                    self.assertIn(said.format(name), r.stderr)
                path.unlink()
                self.ok(run(scan, repo))   # a commit of what is in the folder now would take it out
                self.ok(run(["git", "rm", "-q", "--cached", name], repo))
        link = repo / "docs" / "all"
        link.symlink_to("../records")   # a link to a folder is no file, but Git keeps it like one
        self.ok(run(["git", "add", "docs/all"], repo))
        r = run(scan, repo)
        self.assertEqual((r.returncode, r.stderr.count("PRIVACY_ERROR")), (1, 1), r.stderr)
        self.assertIn("UNAPPROVED_CONTENT: docs/all (symbolic link", r.stderr)
        link.unlink()
        broken = self.tmp / "bin" / "git"
        broken.parent.mkdir()
        broken.write_text("#!/bin/sh\nexit 128\n", encoding="utf-8")
        broken.chmod(0o755)
        for path, said in ((os.environ["PATH"], ""), (f"{broken.parent}{os.pathsep}{os.environ['PATH']}", "COVERAGE")):
            self.assertEqual(self.ok(run(scan, repo, {"PATH": path})).stdout.partition(" COMMITTED_FILES: ")[0],
                             said or "PRIVACY CHECK: PASS\n")
        shutil.rmtree(repo / ".git")   # nothing is committed in a folder without Git
        self.assertEqual(self.ok(run(scan, repo)).stdout, "PRIVACY CHECK: PASS\n")


# ------------------------------------------------------------------------------------------- checks that did not run

class TestReg061SkippedChecks(Base):
    def test_reg061_a_check_that_did_not_run_is_named(self):
        """A pass said nothing about the checks that were left out."""
        repo = self.make_repo_copy()
        self.ok(run(["git", "update-ref", "refs/remotes/origin/main", "HEAD"], repo))
        plain = self.tmp / "plain"
        shutil.copytree(repo, plain, ignore=shutil.ignore_patterns(".git"))
        others, base = "COVERAGE OTHER_BRANCHES", "COVERAGE NO_BASE"
        against = ("--compare-base", "origin/main")
        for folder, extra, branches, expected in (
                (repo, against, "1", {}), (repo, (), "1", {base: "--compare-base"}),
                (repo, against, "0", {others: "CHECK_BRANCHES=0"}),
                (repo, ("--no-branches",), "1", {others: "--no-branches", base: "--compare-base"}),
                (plain, (), "1", {others: "Git", base: "--compare-base"})):
            with self.subTest(folder=folder.name, extra=extra, branches=branches):
                r = self.ok(self.check(folder, *extra, branches=branches))
                named = dict(ln.split(":", 1) for ln in r.stdout.splitlines() if ln.startswith("COVERAGE "))
                self.assertEqual(sorted(named), sorted(expected))
                self.assertEqual([word for code, word in expected.items() if word not in named[code]], [], named)
                self.assertTrue(r.stdout.endswith("\nPASS\n"))
        found = json.loads(self.check(repo, "--json").stdout)["findings"]
        self.assertEqual({i["code"] for i in found if i["severity"] == "COVERAGE"}, {"OTHER_BRANCHES", "NO_BASE"})


class TestReg077MissingFiles(Base):
    """Against a base a row may not go, but the whole file could, and without rk-config.json most errors are advice."""

    def setUp(self):
        super().setUp()
        self.repo = self.make_repo_copy()
        self.config = self.repo / "records" / "rk-config.json"

    def fails(self, *extra):
        """The codes of the errors against the first commit, or None for a pass."""
        self.sums(self.repo)
        r = self.check(self.repo, *(extra or ("--compare-base", "HEAD")))
        return re.findall(r"^ERROR (\w+)", r.stdout, re.M) if r.returncode else None

    def clock(self, text, **other):
        settings = {"schema_version": 1, "min_validator_version": "1.0.5", "initialized_utc": text, **other}
        self.config.write_text(json.dumps({k: v for k, v in settings.items() if v is not None}) + "\n",
                               encoding="utf-8")

    def test_reg077_the_settings_cannot_be_taken_away(self):
        self.append(self.repo / "records" / "WORK_LEDGER.csv", "RK-09,1,Ship it,Done partial,Claude,x,2026-12-12\n")
        self.assertEqual(self.fails(), ["CONTRADICTORY_CLOSURE"])
        self.config.unlink()
        self.assertEqual(self.fails(), ["CONFIG_REMOVED"])
        self.assertIsNone(self.fails("--snapshot", "worktree"))   # no base: a repository from before rk-config.json
        self.commit(self.repo)
        self.assertIsNone(self.fails())   # the base is one as well
        self.clock("")
        self.assertEqual(self.fails(), ["CONTRADICTORY_CLOSURE"])

    def test_reg077_the_clock_cannot_be_reset(self):
        """The deadlines count from initialized_utc, so a later or an empty one put them off."""
        first = self.ok(run(["git", "rev-parse", "HEAD"], self.repo)).stdout.strip()
        for base, now, refused in (
                ("2026-12-01T09:00Z", "2026-12-01T09:00Z", False), ("2026-12-01T09:00Z", "", True),
                ("2026-12-01T09:00Z", "2026-12-12T09:00Z", True), ("2026-12-01T09:00Z", "2026-12-01T09:01Z", True),
                ("2026-12-01T09:00Z", "2026-11-30T09:00Z", False), ("", "2026-12-12T09:00Z", False), ("", "", False),
                ("2027-12-01T09:00Z", "2026-12-12T09:00Z", False), ("soon", "2026-12-12T09:00Z", False),
                ("2026-12-01T09:00Z", None, True), ("2027-12-01T09:00Z", "", False)):
            with self.subTest(base=base, now=now):
                self.ok(run(["git", "reset", "-q", "--hard", first], self.repo))
                self.clock(base)
                self.commit(self.repo, "the base " + base)
                self.clock(now)
                self.assertEqual("CLOCK_RESET" in (self.fails() or []), refused)
        self.clock("2026-12-01T09:00Z")
        self.commit(self.repo)
        self.clock("soon")
        self.assertEqual(self.fails(), ["BAD_DATE"])

    def test_reg077_broken_settings_are_named(self):
        """A file that holds something else than settings ended the check with a Python error."""
        self.assertIsNone(self.fails())
        for broken in ("{", "[]", "null", "5"):
            with self.subTest(broken):
                self.config.write_text(broken + "\n", encoding="utf-8")
                self.assertEqual(self.fails()[:1], ["BAD_CONFIG"])
        for name, value in (("schema_version", "1"), ("schema_version", 0), ("schema_version", None),
                            ("min_validator_version", None)):
            with self.subTest(name=name, value=value):
                self.clock("", **{name: value})
                self.assertEqual(self.fails()[:1], ["BAD_CONFIG"])

    def test_reg077_the_tools_say_where_to_run_them(self):
        """Outside the root of the repository two of them ended with a Python error, one said that a check is due, and
        the privacy check passed without a word on what it had looked at."""
        tools = self.repo / "records" / "tools"
        validate = [sys.executable, "-I", tools / "rk_validate.py"]
        privacy = [sys.executable, "-I", tools / "privacy_check.py"]
        for folder in (self.repo / "records", self.repo.parent):
            for cmd in (["bash", tools / "refresh_sums.sh"], ["bash", tools / "build_index.sh"], [*validate, "init"],
                        [*validate, "due"], ["bash", tools / "mark_superseded.sh", "x.md", "D-01", "why"],
                        [*validate, "review", "--ledger", "ST-01", "--ref", "x"]):
                with self.subTest(folder=folder.name, cmd=str(cmd[1 if cmd[0] == "bash" else 3])):
                    r = run(cmd, folder)
                    self.assertEqual((r.returncode, r.stdout, r.stderr.count("\n")), (3, "", 1), r.stderr)
                    self.assertIn("no records/ folder here", r.stderr)
                    self.assertIn("root of the records repository", r.stderr)
            self.assertIn("COVERAGE NO_RECORDS", self.ok(run(privacy, folder)).stdout)
        self.assertEqual(self.ok(run(privacy, self.repo)).stdout, "PRIVACY CHECK: PASS\n")

    def test_reg077_a_log_cannot_go_with_its_rows(self):
        log = self.repo / "records" / "ops" / "VARIANCE_LOG.md"
        self.append(log, "| V-01 | 2026-12-12 | A | B | C | D | E | Open |\n")
        self.commit(self.repo)
        self.assertIsNone(self.fails())
        log.unlink()
        self.assertEqual(self.fails(), ["VARIANCE_TRANSITION"])
        self.assertIsNone(self.fails("--snapshot", "worktree"))
        self.assertIn("WARN  VARIANCE_MISSING", self.check(self.repo).stdout)
        self.commit(self.repo)
        log.write_text("| V-01 | 2026-12-12 | A | B | C | D | E | Open |\n", encoding="utf-8")
        self.assertIsNone(self.fails())   # the base has no such file

    def test_the_rows_of_the_variance_log(self):
        log = self.repo / "records" / "ops" / "VARIANCE_LOG.md"
        empty = log.read_text(encoding="utf-8")
        schema, moved = "VARIANCE_SCHEMA", "VARIANCE_TRANSITION"

        def row(status, cells="2026-12-12 | A | B | C | D | E"):
            return f"| V-01 | {cells} | {status} |\n"

        no_evidence, too_short = "2026-12-12 | A | B |  | D | E", "2026-12-12 | A | B | C | D"
        for before, now, found in (
                ("", row("Mitigated"), None), ("", row("Closed"), None), ("", row("Closed", no_evidence), [schema]),
                ("", row("Open", no_evidence), None), ("", row("Done"), [schema]),
                ("", row("Open", too_short), [schema]), ("", row("Open", "soon | A | B | C | D | E"), ["BAD_DATE"]),
                ("", row("Open") * 2, ["VARIANCE_DUPLICATE"]),
                (row("Open"), row("Closed"), None), (row("Mitigated"), row("Mitigated"), None),
                (row("Closed"), row("Mitigated"), [moved]), (row("Mitigated"), row("Open"), [moved]),
                (row("Open"), row("Done"), [schema]), (row("Done"), row("Open"), None),
                (row("Closed", too_short), row("Open"), None)):
            with self.subTest(before=before, now=now):
                if before:
                    log.write_text(empty + before, encoding="utf-8")
                    self.commit(self.repo)
                log.write_text(empty + now, encoding="utf-8")
                self.assertEqual(self.fails(), found)


# ------------------------------------------------------------------------------------------- the scheduled check

class TestReg063StrictEvidence(Base):
    """A finished item whose evidence nobody can look up from here passes the check. `check --strict` names each one."""

    PROOF = "records/ops/proof.md"
    OTHER = "records/ops/other.md"

    def finished(self, *items, parts=(), status="Done", name="repo", ws="root"):
        """A repository with one item for each of ITEMS, a list of (reference, kind, result, note) as its evidence. The
        ids are RK-11, RK-12, ..., in the workstream example-store ST-11, ST-12, ..."""
        repo = self.make_repo_copy(name)
        home, prefix = (repo / "records", "RK") if ws == "root" else (repo / "records" / "workstreams" / ws, "ST")
        text = "# Proof\n\n## Prices\n\nChecked on the page.\n"
        for rel in (self.PROOF, self.OTHER):
            (repo / rel).write_text(text, encoding="utf-8")
        what = " ".join(f"[A{n}] Part {n}" for n in parts) or "One thing"
        cites = " ".join(f"A{n}" for n in parts)
        digests = {kind: "sha256:" + hashlib.sha256(part.encode("utf-8")).hexdigest()
                   for kind, part in (("file", text), ("section", text.split("\n\n", 1)[1]))}
        for n, evidence in enumerate(items, 11):
            self.append(home / "WORK_LEDGER.csv",
                        f"{prefix}-{n},1,{what},{status},Claude,{cites} see the list,2026-12-11\n")
            for ref, kind, result, note in evidence:
                self.append(home / "EVIDENCE.csv", f"{prefix}-{n},{ws},{ref},{kind},{digests.get(kind, '')},"
                                                   f'2026-12-11T10:00Z,{result},"{note}"\n')
        self.sums(repo)
        return repo

    def named(self, repo, *extra, **kw):
        """{id: what --strict says about this finished item}. Without --strict the check passes and says nothing."""
        plain, strict = self.check(repo, *extra, **kw), self.check(repo, *extra, "--strict", **kw)
        self.assertEqual(plain.returncode, 0, plain.stdout + plain.stderr)
        self.assertNotRegex(plain.stdout.lower(), "strict|proven")
        found = dict(re.findall(r"(?m)^ERROR DONE_NOT_PROVEN: \S+ ([A-Z]+-\d+): (.*)", strict.stdout))
        self.assertEqual(strict.returncode, int(bool(found)), strict.stdout + strict.stderr)
        self.assertEqual(len(re.findall("(?m)^ERROR", strict.stdout)), len(found), strict.stdout)
        self.said = strict.stdout
        return found

    def test_reg063_strict_fails_done_rows_without_verifiable_evidence(self):
        """One file and two pages that could not be reached finished an item with three parts."""
        site = "https://shop.example.invalid/"
        repo = self.finished([(self.PROOF, "file", "confirmed", "covers: A1"),
                              (site + "hero", "external", "unavailable", "covers: A2"),
                              (site + "docs", "external", "confirmed", "covers: A3")], parts=(1, 2, 3))
        said = self.named(repo)["RK-11"]
        for word in (site + "hero", site + "docs", "A2, A3"):
            self.assertIn(word, said)
        self.assertNotIn(self.PROOF, said)
        self.assertEqual(self.said.count("UNKNOWN EXTERNAL_EVIDENCE"), 2)   # a note does not change what is unknown

    def test_reg063_what_can_be_looked_up(self):
        proof, page = (self.PROOF, "file", "confirmed", ""), ("https://a.example.invalid", "external", "confirmed", "")
        for status, cases in (
                ("Done", (
                    ("a file", [proof], ""), ("a section", [(self.PROOF + "#prices", "section", "confirmed", "")], ""),
                    ("a file that was reviewed again", [(self.PROOF, "file", "changed", "Read it again")], ""),
                    ("a file and a page that no longer counts", [proof, (*page[:2], "retired", "Moved")], ""),
                    ("a commit that is not here", [("0123abc", "commit", "confirmed", "")], "0123abc"),
                    ("a page", [page], page[0]), ("a file and a page", [proof, page], page[0]),
                    ("a file that nobody could open", [(self.PROOF, "file", "unavailable", "No access")], self.PROOF),
                    ("a note", [("call", "manual", "confirmed", "The owner said so")], "call"),
                    ("words in the ledger only", [], "EVIDENCE.csv"),
                    ("nothing that still counts", [(*proof[:2], "retired", "Moved")], "EVIDENCE.csv"))),
                ("Open", (("a page", [page], ""), ("a note", [("call", "manual", "confirmed", "Yes")], ""))),
                ("Reported", (("a page", [page], ""),)), ("Dropped", (("a page", [page], ""), ("nothing", [], "")))):
            repo = self.finished(*(rows for _, rows, _ in cases), status=status, name=status)
            found = self.named(repo)
            for n, (name, _, word) in enumerate(cases, 11):
                with self.subTest(status=status, evidence=name):
                    said = found.get(f"RK-{n}", "")
                    self.assertEqual(bool(said), bool(word), said)
                    self.assertIn(word, said)
                    self.assertNotIn("unshallow", said)
        repo = self.finished([], [(self.PROOF, "file", "unavailable", "No access")], name="commits")
        self.commit(repo, "one")
        here = self.ok(run(["git", "rev-parse", "HEAD"], repo)).stdout.strip()
        self.append(repo / "records" / "EVIDENCE.csv", f"RK-11,root,{here},commit,,2026-12-11T10:00Z,confirmed,\n")
        self.commit(repo, "two")
        self.assertEqual(list(self.named(repo)), ["RK-12"])
        shallow = self.tmp / "shallow"   # its history may have the commit. A file is not in there
        self.ok(run(["git", "clone", "-q", "--depth", "1", "file://" + str(repo), str(shallow)], self.tmp))
        found = self.named(shallow)
        self.assertEqual({name: "git fetch --unshallow" in said for name, said in found.items()},
                         {"RK-11": True, "RK-12": False})

    def test_reg063_a_path_out_of_the_repository_proves_nothing(self):
        """Files were read with ".." in their path, so that a file of this computer finished an item. In a commit no
        file has such a name, so the check of the pull request refused it."""
        repo = self.make_repo_copy()
        proof = b"# Proof\n"
        (self.tmp / "outside.md").write_bytes(proof)
        (repo / "records" / "ops" / "proof.md").write_bytes(proof)
        digest = "sha256:" + hashlib.sha256(proof).hexdigest()
        self.append(repo / "records" / "WORK_LEDGER.csv", "RK-11,1,One thing,Done,Claude,see the list,2026-12-11\n")
        rows = (repo / "records" / "EVIDENCE.csv").read_text(encoding="utf-8")
        for ref, there in (("records/ops/proof.md", True), ("../outside.md", False), ("./records/ops/proof.md", False),
                           ("records//ops/proof.md", False), ("records/ops/../ops/proof.md", False),
                           (str(self.tmp / "outside.md"), False)):
            (repo / "records" / "EVIDENCE.csv").write_text(
                rows + f"RK-11,root,{ref},file,{digest},2026-12-11T10:00Z,confirmed,\n", encoding="utf-8")
            self.commit(repo, ref)
            for snapshot in ("worktree", "index", "tree:HEAD"):
                with self.subTest(ref=ref, snapshot=snapshot):
                    r = self.check(repo, "--strict", "--snapshot", snapshot)
                    self.assertEqual(r.returncode, 0 if there else 1, r.stdout)
                    self.assertEqual("ERROR EVIDENCE_MISSING" in r.stdout, not there, r.stdout)

    def test_reg063_each_part_needs_a_row_that_names_it(self):
        """The writer says in the note which parts the evidence shows. A form that can be misread does not count."""
        def shows(*notes):
            return [(ref, "file", "confirmed", note) for ref, note in zip((self.PROOF, self.OTHER), notes)]
        good = [["covers: A1,A2"], ["covers: A1, A2"], ["covers:A2,A1"], ["Read both pages; covers: A1,A2"],
                ["covers: A1,A2; replaces records/ops/old.md"], ["covers: A1", "covers: A2"],
                ["covers: A1,A2", "covers: A2"], ["covers: A1; covers: A2"], ["Read it.", "covers: A1,A2"]]
        bad = [[""], ["covers: A1"], ["covers A1,A2"], ["Covers: A1,A2"], ["covers: a1,a2"], ["covers: 1,2"],
               ["covers: A1-A2"], ["covers: A1 and A2"], ["covers: A1 A2"], ["covers: A1,A2 once the site is up"],
               ["covers: A1,A2, see the site"], ["This no longer covers: A1,A2"], ["Read it, covers: A1,A2"],
               ["covers: A1,A1,A2"], ["covers: A1; covers: A1,A2"], ["covers: A1,A2,A3"],
               ["covers: A1,A2", "covers: A3"], ["covers: A1,A2", "covers:"], ["covers: A1,A2", "covers: all"]]
        repo = self.finished(*(shows(*notes) for notes in good + bad), parts=(1, 2))
        found = self.named(repo)
        for n, notes in enumerate(good + bad, 11):
            with self.subTest(notes=notes):
                self.assertEqual(f"RK-{n}" in found, notes in bad, found.get(f"RK-{n}"))
                if notes in bad:
                    self.assertIn("covers: A1,A2", found[f"RK-{n}"])   # the form that counts
        # an item without parts needs no such note, and one with a part that it does not have is a mistake
        found = self.named(self.finished(shows("Read it"), shows("covers: A1"), name="whole"))
        self.assertEqual(list(found), ["RK-12"])
        self.assertIn("A1", found["RK-12"])

    def test_reg063_the_result_says_that_it_was_strict(self):
        repo = self.finished([(self.PROOF, "file", "confirmed", "")], [], name="one")
        self.assertEqual(list(self.named(repo)), ["RK-12"])
        self.assertRegex(self.said, r"\Ark_validate .* \| strict\n")
        self.assertIn("1 of 2 finished items", self.said)
        for extra, strict in (((), False), (("--strict",), True)):
            found = json.loads(self.check(repo, "--json", *extra).stdout)
            self.assertEqual(found.get("strict", False), strict)
        # a new repository has no finished item, so nothing is missing
        self.assertEqual(self.named(self.make_repo_copy("fresh")), {})

    def test_reg063_every_ledger_and_every_repository(self):
        """The ledger of a workstream, and records from before rk-config.json, whose other errors are warnings."""
        proof, page = (self.PROOF, "file", "confirmed", ""), ("https://a.example.invalid", "external", "confirmed", "")
        for ws, prefix in (("root", "RK"), ("example-store", "ST")):
            for legacy in (False, True):
                with self.subTest(ledger=ws, legacy=legacy):
                    repo = self.finished([proof], [page], ws=ws, name=f"{ws}-{legacy}")
                    if legacy:
                        (repo / "records" / "rk-config.json").unlink()
                        self.sums(repo)
                    self.assertEqual(list(self.named(repo)), [prefix + "-12"])

    def test_reg063_the_scheduled_check_reports_what_is_not_proven(self):
        repo = self.finished([], name="report")
        plan, log = ((repo / "records" / "ops" / f).read_text(encoding="utf-8")
                     for f in ("THREE_DAY_CHECK.md", "CHECK_LOG.md"))
        for word in ("rk_validate.py check --strict", "git fetch --unshallow", "`UNPROVEN:`"):
            self.assertIn(word, plan)
        self.assertIn("`UNPROVEN: ", log)
        report = "\n```text\nCHECK 2026-12-11 09:00 UTC | run #1 | prev: none\nSOURCE: records@main:1a2b3c4\n" \
                 "UNPROVEN: RK-11{}\nLINT: rk_validate 1.0.3 PASS at 1a2b3c4\nRESULT: COMPLETE\nNEXT: 2026-12-14\n```\n"
        for more, code in (("", 0), (", RK-77", 1)):
            (repo / "records" / "ops" / "CHECK_LOG.md").write_text(log + report.format(more), encoding="utf-8")
            self.sums(repo)
            r = self.check(repo)
            self.assertEqual(r.returncode, code, r.stdout)
            self.assertEqual("UNPROVEN names RK-77" in r.stdout, bool(code))


class TestReg062ScheduledCheck(Base):
    """What counts as a scheduled check of the records, and until when. The clocks start on January 1, 2027, 09:00."""

    ACCEPTED = "rk_validate 1.0.3 PASS at 1a2b3c4"

    def report(self, number, when, result="COMPLETE", **fields):
        """The report of a check. A field that is None is left out."""
        due = dt.date(*map(int, when[:10].split("-"))) + dt.timedelta(days=3)
        fields = {"SOURCE": "records@main:1a2b3c4", "LINT": self.ACCEPTED, "RESULT": result, "NEXT": due, **fields}
        lines = [f"CHECK {when} UTC | run #{number} | prev: none"]
        lines += [f"{name}: {value}" for name, value in fields.items() if value is not None]
        return "\n```text\n" + "\n".join(lines) + "\n```\n"

    def in_use(self, *reports, name="repo", task="trig_example_0001"):
        repo = self.make_repo_copy(name)
        self.log, self.plan = (repo / "records" / "ops" / f for f in ("CHECK_LOG.md", "THREE_DAY_CHECK.md"))
        self.empty = self.log.read_text(encoding="utf-8")
        self.ok(run([sys.executable, "-I", "records/tools/rk_validate.py", "init"], repo, now="2027-01-01T09:00Z"))
        self.schedule(task)
        self.write(repo, *reports)
        return repo

    def write(self, repo, *reports):
        self.log.write_text(self.empty + "".join(reports), encoding="utf-8")
        self.sums(repo)

    def schedule(self, value):
        text = self.plan.read_text(encoding="utf-8")
        line = f"Scheduled task: {value}".rstrip()
        self.plan.write_text(re.sub(r"(?m)^Scheduled task:.*$", lambda m: line, text), encoding="utf-8")

    def commit_at(self, repo, when, message="change"):
        self.sums(repo)
        self.ok(run(["git", "add", "-A"], repo))
        self.ok(run(["git", "commit", "-q", "-m", message], repo,
                    {"GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when}))

    def found(self, repo, now, *extra, branches="0"):
        """[the codes of the errors and warnings], after a look at the exit code."""
        self.said = self.check(repo, *extra, now=now, branches=branches)
        found = re.findall(r"(?m)^(ERROR|WARN) +(\w+):", self.said.stdout)
        self.assertEqual(self.said.returncode, int("ERROR" in dict(found)), self.said.stdout + self.said.stderr)
        return [code for _, code in found]

    def test_reg062_schedule_placeholders_are_not_a_schedule(self):
        """Any words but NONE counted as a scheduled task, and an empty line took the next paragraph for one."""
        repo = self.in_use(self.report(1, "2027-01-04 10:00"))
        start, late = "2027-01-04T10:00Z", "2027-01-05T09:00Z"
        for value in ("TBD", "todo", "TBA (ask the owner)", "paused", "Paused since January 4", "yes", "Yes, daily",
                      "no", "not yet", "pending", "Unknown", "n/a", "N/A.", "missing", "?", "-", "\u2014", "...", "",
                      "`TBD`", "**TODO**", "to be decided", "waiting for the owner", "asked", "<the id of the task>",
                      "trig_example_0001 (paused)", "trig_example_0001, disabled", "daily", "On", "none",
                      "**NONE**", "NONE (not yet asked)"):
            with self.subTest(value):
                self.schedule(value)
                self.sums(repo)
                self.assertEqual(self.found(repo, start), ["SCHEDULE_MISSING"])
                self.assertIn("WARN  SCHEDULE_MISSING", self.said.stdout)
                self.assertEqual(self.found(repo, late), ["SCHEDULE_MISSING"])
                self.assertIn("ERROR SCHEDULE_MISSING", self.said.stdout)
        for value in ("trig_example_0001", "task-0001", "Records check in the shop project", "no-store-check",
                      "todoist-77", "Daily records check", "paused-campaigns-check", "BY HAND",
                      "by hand (the scheduled task is paused)", "None (asked 2027-01-04)", "TBD (asked 2027-01-04)",
                      "asked 2027-01-04"):
            with self.subTest(value):
                self.schedule(value)
                self.sums(repo)
                self.found(repo, late)
                self.assertNotIn("ERROR", self.said.stdout)
        for value, code, words in (
                ("TBD (asked 2027-01-01)", "ERROR SCHEDULE_MISSING", "'TBD (asked 2027-01-01)' names no task. Write"),
                ("TBD", "ERROR SCHEDULE_MISSING", "last 3 days. 'TBD' names no task. Write the id of the task"),
                ("NONE", "ERROR SCHEDULE_MISSING", "last 3 days. Write the id of the task, BY HAND if"),
                ("nonesuch-task", "ERROR SCHEDULE_MISSING", "last 3 days. Write"),   # refused by 1.0.3 as well
                ("NONE (asked 2027-01-02)", "WARN  SCHEDULE_MISSING", "owner asked 2027-01-02"),
                ("NONE (asked 2027-02-30)", "ERROR BAD_DATE", "'2027-02-30' is not a valid YYYY-MM-DD"),
                ("NONE (asked 2027-01-04T10:00Z)", "ERROR BAD_DATE", "'2027-01-04T10:00Z' is not a valid YYYY-MM-DD"),
                ("NONE (asked 2027-01-06)", "ERROR FUTURE_DATE", "asked date 2027-01-06 is in the future")):
            with self.subTest(value):
                self.schedule(value)
                self.sums(repo)
                self.assertEqual(self.found(repo, late), code.split()[1:])
                self.assertIn(words, "".join(re.findall(f"(?m)^{code}: .*", self.said.stdout)))

    def test_reg062_a_task_that_is_written_down_is_not_a_task_that_runs(self):
        """The validator reads a line. It cannot see whether a task has this id, is switched on or paused."""
        repo = self.in_use(self.report(1, "2027-01-04 10:00"))
        for value, words in (("trig_example_0001", ("'trig_example_0001'", "declared, not verified")),
                             ("a task that nobody made", ("'a task that nobody made'", "declared, not verified")),
                             ("BY HAND", ("by hand",))):
            with self.subTest(value):
                self.schedule(value)
                self.sums(repo)
                self.assertEqual(self.found(repo, "2027-01-08T09:00Z"), [])
                line = "".join(re.findall(r"(?m)^INFO  SCHEDULE: .*", self.said.stdout))
                self.assertEqual([word for word in words if word not in line], [], line)
                # whoever or whatever runs it: the deadline is the same, and the error says what to do
                self.assertEqual(self.found(repo, "2027-01-09T00:00Z"), ["CHECK_LOG_OVERDUE"])
                self.assertRegex(self.said.stdout, "ERROR CHECK_LOG_OVERDUE: .*records/ops/THREE_DAY_CHECK.md")

    def test_reg062_an_accepted_check_counts_for_five_days(self):
        first, second, third = (self.report(1, "2027-01-01 23:50"), self.report(2, "2027-01-04 09:00", "INCOMPLETE"),
                                self.report(3, "2027-01-07 09:00", "INCOMPLETE"))
        repo = self.in_use(first)
        self.assertEqual(self.found(repo, "2027-01-01T23:50Z"), [])
        self.assertIn("last accepted check: run #1, 2027-01-01 23:50 UTC", self.said.stdout)
        self.assertIn("due 2027-01-04", self.said.stdout)
        self.assertIn("overdue from 2027-01-06", self.said.stdout)
        self.assertNotIn("LATER_REPORTS", self.said.stdout)
        self.write(repo, first, second)
        self.assertEqual(self.found(repo, "2027-01-05T23:59Z"), [])
        self.assertEqual(self.found(repo, "2027-01-06T00:00Z"), ["CHECK_LOG_OVERDUE"])
        self.write(repo, first, second, third)
        self.assertEqual(self.found(repo, "2027-01-07T10:00Z"), ["CHECK_LOG_OVERDUE"])
        # four facts, each by itself: what is scheduled, the last check that counts, the attempts since, how late it is
        said = self.said.stdout
        self.assertIn("INFO  SCHEDULE: ", said)
        self.assertIn("last accepted check: run #1, 2027-01-01 23:50 UTC", said)
        self.assertRegex(said, r"INFO  \w+: .*run #2, 2027-01-04 09:00 UTC, INCOMPLETE; "
                               r"run #3, 2027-01-07 09:00 UTC, INCOMPLETE")
        self.assertRegex(said, "ERROR CHECK_LOG_OVERDUE: .*3 days overdue")
        # a long row of attempts is cut, and the line says so
        self.write(repo, first, *(self.report(n, f"2027-01-0{n} 09:00", "INCOMPLETE") for n in range(2, 9)))
        self.assertEqual(self.found(repo, "2027-01-08T10:00Z"), ["CHECK_LOG_OVERDUE"])
        self.assertRegex(self.said.stdout,
                         r"LATER_REPORTS: not accepted since then \(the last 5 of 7\): run #4, .*; run #8, ")

    def test_reg062_before_the_first_accepted_check(self):
        fresh = self.make_repo_copy("fresh")   # the clocks do not run yet
        self.found(fresh, "2027-01-20T12:00Z")
        self.assertNotIn("ERROR", self.said.stdout)
        self.assertNotIn("LAST_CHECK", self.said.stdout)
        repo = self.in_use()
        self.assertEqual(self.found(repo, "2027-01-05T08:59Z"), [])
        self.assertIn("no accepted check yet; the first one is overdue from 2027-01-05T09:00Z", self.said.stdout)
        self.assertEqual(self.found(repo, "2027-01-05T09:00Z"), ["CHECK_LOG_NONE"])
        self.write(repo, *(self.report(n, f"2027-01-02 0{n}:00", "INCOMPLETE") for n in (1, 2)))
        self.assertEqual(self.found(repo, "2027-01-02T10:00Z"), [])
        self.assertRegex(self.said.stdout, "LATER_REPORTS: not accepted: run #1, 2027-01-02 01:00 UTC, INCOMPLETE; "
                                           "run #2, 2027-01-02 02:00 UTC, INCOMPLETE\n")

    def test_reg062_a_report_that_breaks_the_form_is_named(self):
        """Such a report never counts, the error says what is wrong with it, and nothing else stops at it."""
        good, day = self.report(1, "2027-01-04 10:00"), "2027-01-05 10:00"
        header = "header must be 'CHECK YYYY-MM-DD HH:MM UTC | run #N | prev: ...'"
        repo, now = self.in_use(good), "2027-01-05T12:00Z"
        for broken, words in (
                (self.report(2, day).replace("run #2", "run two"), header),
                (self.report(2, day).replace(day, "2027-02-30 10:00"), header),
                (self.report(2, day).replace(day, "2027-01-05 25:61"), header),
                (self.report(2, day, NEXT=None), "NEXT '' must be a valid YYYY-MM-DD"),
                (self.report(2, day, NEXT="2027-01-08 10:00"), "NEXT '2027-01-08 10:00' must be a valid YYYY-MM-DD"),
                (self.report(2, day, NEXT="2027-01-04"), "NEXT is before the run date"),
                (self.report(2, day, SOURCE=None), "SOURCE line missing"),
                (self.report(2, day, None), "RESULT must be COMPLETE or INCOMPLETE"),
                (self.report(2, day, "HALF"), "RESULT must be COMPLETE or INCOMPLETE"),
                (self.report(2, "2027-01-05 12:11"), "run time 2027-01-05 12:11 UTC is in the future"),
                (self.report(2, "2027-01-04 09:59"), None)):
            with self.subTest(broken):
                self.write(repo, good, broken)
                self.assertEqual(self.found(repo, now), ["CHECK_LOG_SCHEMA"])
                errors = re.findall(r"(?m)^ERROR CHECK_LOG_SCHEMA: CHECK_LOG(?: line \d+)?: (.*)", self.said.stdout)
                self.assertEqual(errors, [words or "run #2 is dated before run #1"])
                if words:
                    self.assertIn("last accepted check: run #1", self.said.stdout)
                    due = self.ok(run([sys.executable, "-I", "records/tools/rk_validate.py", "due"], repo, now=now))
                    self.assertRegex(due.stdout, "^SKIP: the last complete check is run #1")
        self.write(repo, good, self.report(2, "2027-01-05 12:10"))   # the clocks of two computers differ a little
        self.assertEqual(self.found(repo, now), [])
        # one that waits on another branch is no error here
        self.write(repo, good, self.report(2, day).replace("run #2", "run two"))
        self.commit(repo, "a broken report")
        self.ok(run(["git", "update-ref", "refs/remotes/origin/claude/check", "HEAD"], repo))
        self.write(repo, good)
        self.assertEqual([code for code in self.found(repo, now, branches="1") if code != "ID_CLASH_SKIPPED"], [])
        self.assertNotIn("LATER_REPORTS", self.said.stdout)

    def test_reg062_a_late_check_ends_the_delay_and_leaves_it_visible(self):
        repo = self.in_use(self.report(1, "2027-01-01 10:00"))
        self.assertEqual(self.found(repo, "2027-01-10T09:00Z"), ["CHECK_LOG_OVERDUE"])
        self.append(self.log, self.report(2, "2027-01-10 09:00",
                                          LINT=self.ACCEPTED + "; first check: ERROR CHECK_LOG_OVERDUE"))
        self.sums(repo)
        self.assertEqual(self.found(repo, "2027-01-10T09:05Z"), [])
        self.assertRegex(self.said.stdout, "last accepted check: run #2, 2027-01-10 09:00 UTC, 9 days after run #1")

    def test_reg062_next_is_three_days_after_the_check(self):
        """One report with a NEXT a month ahead kept every later delay quiet."""
        first = self.report(1, "2027-01-02 09:00")
        repo = self.in_use(first)
        for due, word in (("2027-02-04", "2027-01-08"), ("2027-01-09", "2027-01-08"), ("2027-01-07", "2027-01-08")):
            with self.subTest(due):
                far = self.report(2, "2027-01-05 09:00", NEXT=due)
                self.write(repo, first, far)
                self.assertEqual(self.found(repo, "2027-01-05T09:00Z"), ["CHECK_LOG_SCHEMA"])
                self.assertRegex(self.said.stdout, f"run #2.*NEXT must be {word}.*log a new check")
                # an older entry cannot be changed any more: it is no error, but it does not count
                self.write(repo, first, far, self.report(3, "2027-01-06 09:00", "INCOMPLETE"))
                self.assertEqual(self.found(repo, "2027-01-06T09:00Z"), [])
                self.assertEqual(self.found(repo, "2027-01-07T09:00Z"), ["CHECK_LOG_OVERDUE"])
                self.assertIn("last accepted check: run #1", self.said.stdout)
        self.write(repo, first, self.report(2, "2027-01-05 09:00", "INCOMPLETE", NEXT="2027-02-04"))
        self.assertEqual(self.found(repo, "2027-01-05T09:00Z"), [])
        self.assertEqual(self.found(repo, "2027-01-07T09:00Z"), ["CHECK_LOG_OVERDUE"])

    def test_reg062_complete_needs_a_check_that_passed(self):
        """COMPLETE counted by itself. Now its LINT line says which validator passed, and on which commit."""
        repo = self.in_use()
        now = "2027-01-05T10:00Z"
        for lint in (None, "", "PASS", "check_records PASS", "rk_validate 1.0.3 FAIL at 1a2b3c4",
                     "rk_validate 1.0.3 PASS", "rk_validate PASS at 1a2b3c4", "rk_validate 1.0.3 PASS at main",
                     "rk_validate 1.0.3 PASS at 1a2b3c",
                     "rk_validate 1.0.3 PASS at " + "a" * 65, "not run; rk_validate 1.0.3 PASS at 1a2b3c4"):
            with self.subTest(lint):
                self.write(repo, self.report(1, "2027-01-05 09:00", LINT=lint))
                self.assertEqual(self.found(repo, now), ["CHECK_LOG_NONE", "CHECK_NOT_ACCEPTED"])
                self.assertIn("no scheduled check was accepted since initialization", self.said.stdout)
                self.assertIn("rk_validate <version> PASS at <commit>", self.said.stdout)
                self.assertIn("no accepted check yet", self.said.stdout)
        for lint in (self.ACCEPTED, "rk_validate 1.0.12 PASS at " + "a" * 40, self.ACCEPTED + "; privacy_check PASS",
                     self.ACCEPTED + ", first check: WARN SHALLOW_CLONE"):
            with self.subTest(lint):
                self.write(repo, self.report(1, "2027-01-05 09:00", LINT=lint))
                self.assertEqual(self.found(repo, now), [])
        # checksums that match say nothing about the rows, and each broken row is named, each time
        rows = "".join(f"RK-1{n},1,Broken {n},Finished,Claude,,\n" for n in range(6))
        for add in ("", "".join(f"RK-2{n},1,Good {n},Open,Claude,,\n" for n in range(9))):
            self.append(repo / "records" / "WORK_LEDGER.csv", rows + add)
            rows = ""
            self.sums(repo)
            self.assertEqual(set(self.found(repo, now)), {"LEDGER_STATUS"})
            self.assertEqual(len(re.findall("ERROR LEDGER_STATUS", self.said.stdout)), 6)

    def test_reg062_the_error_names_the_report_that_does_not_count(self):
        """The hook shows only the error. After an update it has to say what the reports of 1.0.3 lack."""
        first, old = self.report(1, "2027-01-01 10:00"), self.report(2, "2027-01-04 10:00", LINT="check_records PASS")
        lint = "LINT must begin 'rk_validate <version> PASS at <commit>'"
        repo = self.in_use()
        for reports, code, words in (
                ([first, old], "CHECK_LOG_OVERDUE", f"Run #2 does not count: {lint}. "),
                ([first, old, self.report(3, "2027-01-05 10:00", "INCOMPLETE")], "CHECK_LOG_OVERDUE",
                 f"Run #2 does not count: {lint}. "),
                ([self.report(1, "2027-01-04 10:00", LINT=None, NEXT="2027-02-04")], "CHECK_LOG_NONE",
                 f"Run #1 does not count: NEXT must be 2027-01-07, 3 days after the check; {lint}. "),
                ([first, self.report(2, "2027-01-04 10:00", "INCOMPLETE")], "CHECK_LOG_OVERDUE", ""),
                ([], "CHECK_LOG_NONE", "")):
            with self.subTest(code=code, words=words):
                self.write(repo, *reports)
                self.assertIn(code, self.found(repo, "2027-01-06T10:00Z"))
                line = "".join(re.findall(f"(?m)^ERROR {code}: .*", self.said.stdout))
                self.assertIn(f"{words}Do the check now", line)
                self.assertEqual("does not count" in line, bool(words), line)

    def test_reg062_a_log_that_is_gone_is_an_error(self):
        """A missing check log was a warning, and then nothing said that a check was overdue."""
        for name, code in (("CHECK_LOG.md", "CHECK_LOG_MISSING"), ("THREE_DAY_CHECK.md", "SCHEDULE_LINE")):
            with self.subTest(name):
                repo = self.in_use(self.report(1, "2027-01-04 10:00"), name="with" + name)
                (repo / "records" / "ops" / name).unlink()
                self.sums(repo)
                self.assertIn(code, self.found(repo, "2027-01-04T12:00Z"))
                self.assertIn(f"ERROR {code}", self.said.stdout)
                fresh = self.make_repo_copy("fresh" + name)
                (fresh / "records" / "ops" / name).unlink()
                self.sums(fresh)
                self.found(fresh, "2027-01-20T12:00Z")
                self.assertNotIn("ERROR", self.said.stdout)   # before `init` no deadline applies
        repo = self.in_use(name="unread")
        self.log.unlink()
        self.sums(repo)
        self.assertEqual(self.found(repo, "2027-01-05T10:00Z"), ["CHECK_LOG_MISSING", "CHECK_LOG_NONE"])

    def waiting(self, repo, main, mine, theirs, now, branch="claude/check"):
        """[the codes] in MAIN with the log MINE while the log THEIRS waits on a BRANCH."""
        self.ok(run(["git", "reset", "-q", "--hard", main], repo))
        self.write(repo, *theirs)
        self.commit(repo, "the reports")
        self.ok(run(["git", "update-ref", "refs/remotes/origin/" + branch, "HEAD"], repo))
        self.ok(run(["git", "reset", "-q", "--hard", main], repo))
        self.write(repo, *mine)
        return [code for code in self.found(repo, now, branches="1") if code != "ID_CLASH_SKIPPED"]

    def test_reg062_a_report_that_waits_counts_for_three_days(self):
        """A report on an unmerged branch kept an overdue check quiet, for as long as its own NEXT said. Then a branch
        that got a new report every three days kept it quiet for ever."""
        first = self.report(1, "2027-01-01 10:00")
        repo = self.in_use(first)
        self.commit(repo, "main")
        waits, overdue, none = ["CHECK_LOG_PENDING"], ["CHECK_LOG_OVERDUE"], ["CHECK_LOG_NONE"]
        main = self.ok(run(["git", "rev-parse", "HEAD"], repo)).stdout.strip()
        self.ACCEPTED = "rk_validate 1.0.3 PASS at " + main[:7]
        late, later = "2027-01-07 09:00", "2027-01-14 09:00"
        early, second = self.report(2, "2027-01-04 09:00"), self.report(3, "2027-01-07 09:00")
        for main_log, reports, now, found in (
                ([first], [self.report(2, late)], "2027-01-10T23:59Z", waits),
                ([first], [self.report(2, late)], "2027-01-11T00:00Z", overdue),
                ([first], [self.report(2, late, NEXT="2027-02-28")], "2027-01-08T09:00Z", overdue),
                ([first], [self.report(2, late, LINT=None)], "2027-01-08T09:00Z", overdue),
                ([first], [self.report(2, late, "INCOMPLETE")], "2027-01-08T09:00Z", overdue),
                ([], [self.report(1, late)], "2027-01-10T23:59Z", waits),
                ([], [self.report(1, late)], "2027-01-11T00:00Z", none),
                # one that waits behind another one adds nothing
                ([first], [early, second], "2027-01-07T23:59Z", waits),
                ([first], [early, second], "2027-01-08T00:00Z", overdue),
                # and one that is written anew each time does not help for ever
                ([first], [self.report(2, later)], "2027-01-15T23:59Z", waits),
                ([first], [self.report(2, later)], "2027-01-16T00:00Z", overdue),
                ([], [self.report(1, later)], "2027-01-15T23:59Z", waits),
                ([], [self.report(1, later)], "2027-01-16T00:00Z", none)):
            with self.subTest(main=len(main_log), reports=reports, now=now):
                self.assertEqual(self.waiting(repo, main, main_log, main_log + reports, now), found)
                self.assertRegex(self.said.stdout, r"run #\d, 2027-01-\d\d 09:00 UTC, \w+.* on origin/claude/check")
                self.assertIn("last accepted check: run #1" if main_log else "no accepted check yet", self.said.stdout)
                if reports[-1:] == [second] and found == overdue:
                    self.assertIn("Merge run #3, which waits on origin/claude/check", self.said.stdout)

    def test_reg062_only_a_report_that_can_be_merged_waits(self):
        """One on a branch counted without a look at the commit that it names, and also where the branch had taken the
        reports of main away. In a pull request both are refused."""
        first = self.report(1, "2027-01-01 10:00")
        repo = self.in_use(first)
        self.commit(repo, "main")
        main, now = self.ok(run(["git", "rev-parse", "HEAD"], repo)).stdout.strip(), "2027-01-07T10:00Z"
        good, bogus = (self.report(2, "2027-01-06 09:00", LINT="rk_validate 1.0.3 PASS at " + commit)
                       for commit in (main[:7], "0123abc"))
        waits, overdue = ["CHECK_LOG_PENDING"], ["CHECK_LOG_OVERDUE"]
        for what, theirs, found, word in (
                ("a commit that is not there", [first, bogus], overdue, "names the commit 0123abc"),
                ("the reports of main are gone", [good], overdue, "changes or leaves out"),
                ("a report of main is another one", [first.replace("main:1", "main:2"), good], overdue,
                 "changes or leaves out"),
                ("as a pull request may have it", [first, good], waits, "waiting on origin/claude/check")):
            with self.subTest(what):
                self.assertEqual(self.waiting(repo, main, [first], theirs, now), found)
                self.assertIn(word, self.said.stdout)
                r = self.ok(run([sys.executable, "-I", "records/tools/rk_validate.py", "due"], repo, now=now))
                self.assertEqual(r.stdout.split(":")[0], "SKIP" if found == waits else "DUE")
        # the same report on another branch, whose log is as it should be
        self.assertEqual(self.waiting(repo, main, [first], [good], now, "claude/a"), waits)
        shallow = self.tmp / "shallow"   # a clone without the history cannot look the commit up
        self.waiting(repo, main, [first], [first, bogus], now)
        self.ok(run(["git", "branch", "-q", "check", "refs/remotes/origin/claude/check"], repo))
        self.ok(run(["git", "clone", "-q", "--depth", "1", "--no-single-branch", "file://" + str(repo), str(shallow)],
                    self.tmp))
        self.assertIn("CHECK_LOG_PENDING", self.found(shallow, now, branches="1"))

    def test_reg062_every_report_is_listed_once(self):
        """The same report stands on many branches, and an old branch can have another report with an old number."""
        done, tried = self.report(1, "2027-01-02 10:00"), self.report(2, "2027-01-04 10:00", "INCOMPLETE")
        repo = self.in_use(done, tried)
        self.commit(repo, "main")
        here = self.ok(run(["git", "rev-parse", "HEAD"], repo)).stdout.strip()
        for branches, reports in ((["claude/a", "claude/b", "main"], [done, tried,
                                                                     self.report(3, "2027-01-04 12:00", "INCOMPLETE")]),
                                  (["claude/old"], [self.report(1, "2027-01-01 10:00", "INCOMPLETE")])):
            self.write(repo, *reports)
            self.commit(repo, "the reports of " + branches[0])
            for name in branches:
                self.ok(run(["git", "update-ref", "refs/remotes/origin/" + name, "HEAD"], repo))
            self.ok(run(["git", "reset", "-q", "--hard", here], repo))
        # a clone has this one as well. It is another name for a branch, not a branch
        self.ok(run(["git", "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main"], repo))
        self.found(repo, "2027-01-05T10:00Z", branches="1")
        self.assertEqual(re.findall("(?m)^INFO  LATER_REPORTS: (.*)", self.said.stdout), [
            "not accepted since then: run #2, 2027-01-04 10:00 UTC, INCOMPLETE; "
            "run #3, 2027-01-04 12:00 UTC, INCOMPLETE, waiting on origin/claude/a"])

    def test_reg062_the_log_is_append_only(self):
        first, second = self.report(1, "2027-01-01 10:00"), self.report(2, "2027-01-04 10:00", "INCOMPLETE")
        repo = self.in_use(first, second)
        self.commit(repo, "the base")
        base, now = ("--compare-base", "HEAD"), "2027-01-04T12:00Z"
        rewritten = ["CHECK_LOG_REWRITTEN"]
        for what, reports, found in (
                ("the same", [first, second], []),
                ("a new one", [first, second, self.report(3, "2027-01-04 11:00", "INCOMPLETE", LINT=None)], []),
                ("INCOMPLETE turned into COMPLETE", [first, self.report(2, "2027-01-04 10:00")], rewritten),
                ("another date", [self.report(1, "2027-01-02 10:00"), second], rewritten),
                ("another LINT", [self.report(1, "2027-01-01 10:00", LINT=self.ACCEPTED + "!"), second], rewritten),
                ("the last one gone", [first], rewritten),
                ("other words around them", ["\nHow to read this log.\nNOTE: the newest one is the last.\n",
                                             first.replace("```text", "```"),
                                             second.replace("\n", "  \n")], [])):
            with self.subTest(what):
                self.write(repo, *reports)
                self.assertEqual(self.found(repo, now, *base), found)
        self.log.unlink()
        self.sums(repo)
        self.assertIn("CHECK_LOG_REWRITTEN", self.found(repo, now, *base))
        # an entry that no check of these rules would have let in may be put right, and only that one
        self.write(repo, first, second.replace("INCOMPLETE", "HALF"))
        self.commit(repo, "a broken base")
        for reports, found in (([first, second], []), ([second.replace("#2", "#1")], rewritten)):
            self.write(repo, *reports)
            self.assertEqual(self.found(repo, now, *base), found)
        # and the log of a repository without settings, which had no rules, when it gets its settings
        config = repo / "records" / "rk-config.json"
        settings = config.read_text(encoding="utf-8")
        config.unlink()
        self.write(repo, first, second.replace("#2", "#5"))
        self.commit(repo, "a legacy base")
        config.write_text(settings, encoding="utf-8")
        self.sums(repo)
        self.assertEqual(self.found(repo, now, *base), ["CHECK_LOG_SCHEMA"])
        self.write(repo, first, second)
        self.assertEqual(self.found(repo, now, *base), [])

    def test_reg062_a_report_is_dated_when_it_is_written(self):
        """Reports for the days that were missed could be added later, with the dates of those days."""
        repo = self.in_use(self.report(1, "2027-01-01 10:00"))
        self.commit_at(repo, "2027-01-01T10:05:00Z", "main")
        here = self.ok(run(["git", "rev-parse", "--short", "HEAD"], repo)).stdout.strip()
        passed, old = f"rk_validate 1.0.3 PASS at {here}", ["CHECK_LOG_BACKDATED"]
        self.ok(run(["git", "checkout", "-q", "-b", "claude/check"], repo))
        base, tree = ("--compare-base", "main"), ("--snapshot", "tree:HEAD", "--compare-base", "main")

        # not committed yet: the clock says when it is written
        for when, found in (("2027-01-07 10:00", []), ("2027-01-06 13:00", []), ("2027-01-06 11:00", old)):
            with self.subTest(when, committed=False):
                self.write(repo, self.report(1, "2027-01-01 10:00"), self.report(2, when, LINT=passed))
                self.assertEqual(self.found(repo, "2027-01-07T12:00Z", *base), found)
        # committed: the commit says it, also when it is checked again days later
        for when, found in (("2027-01-07 10:00", []), ("2027-01-04 10:00", old)):
            with self.subTest(when, committed=True):
                self.ok(run(["git", "reset", "-q", "--hard", "main"], repo))
                self.append(self.log, self.report(2, when, LINT=passed))
                self.commit_at(repo, "2027-01-07T12:00:00Z", "the report")
                for extra in (base, tree):
                    self.assertEqual(self.found(repo, "2027-01-08T09:00Z", *extra), found)
        # also from another branch. A tree without a commit does not say when it was written
        self.ok(run(["git", "checkout", "-q", "main"], repo))
        for rev, found in (("claude/check", old), ("claude/check^{tree}", [])):
            self.assertEqual(self.found(repo, "2027-01-08T09:00Z", "--snapshot", "tree:" + rev, *base), found)
        self.ok(run(["git", "checkout", "-q", "claude/check"], repo))
        # a commit on main that came after an honest report does not turn it into an old one
        self.ok(run(["git", "reset", "-q", "--hard", "main"], repo))
        self.append(self.log, self.report(2, "2027-01-04 10:00", LINT=passed))
        self.commit_at(repo, "2027-01-04T10:05:00Z", "the report")
        self.ok(run(["git", "checkout", "-q", "main"], repo))
        (repo / "docs").mkdir()
        (repo / "docs" / "menu.md").write_text("# Menu\n", encoding="utf-8")
        self.commit_at(repo, "2027-01-07T08:00:00Z", "a menu")
        self.ok(run(["git", "checkout", "-q", "claude/check"], repo))
        day = {"GIT_AUTHOR_DATE": "2027-01-07T09:00:00Z", "GIT_COMMITTER_DATE": "2027-01-07T09:00:00Z"}
        self.ok(run(["git", "merge", "-q", "--no-edit", "main"], repo, day))
        for extra in (base, tree):
            self.assertEqual(self.found(repo, "2027-01-07T10:00Z", *extra), [])
        # and when main got a report with the same number, this one takes the next number in the merge
        self.ok(run(["git", "checkout", "-q", "main"], repo))
        other, mine = self.report(2, "2027-01-04 09:00", LINT=passed), self.report(2, "2027-01-04 10:00", LINT=passed)
        self.append(self.log, other)
        self.commit_at(repo, "2027-01-04T09:05:00Z", "the other report")
        self.ok(run(["git", "checkout", "-q", "claude/check"], repo))
        self.assertEqual(run(["git", "merge", "-q", "--no-edit", "main"], repo, day).returncode, 1)
        self.write(repo, self.report(1, "2027-01-01 10:00"), other, mine.replace("#2", "#3"))
        self.commit_at(repo, "2027-01-05T09:00:00Z", "merge main")
        for extra in (base, tree):
            self.assertEqual(self.found(repo, "2027-01-07T10:00Z", *extra), [])

    def test_reg062_a_report_names_a_commit_that_exists(self):
        repo = self.in_use(self.report(1, "2027-01-01 10:00"))   # what the base has is not looked up
        self.commit(repo, "main")
        here = self.ok(run(["git", "rev-parse", "HEAD"], repo)).stdout.strip()
        for commit, result, found in ((here, "COMPLETE", []), (here[:7], "COMPLETE", []), ("0123abc", "INCOMPLETE", []),
                                      ("0123abc", "COMPLETE", ["CHECK_LOG_SCHEMA"])):
            with self.subTest(commit=commit, result=result):
                self.write(repo, self.report(1, "2027-01-01 10:00"),
                           self.report(2, "2027-01-04 10:00", result, LINT="rk_validate 1.0.3 PASS at " + commit))
                self.assertEqual(self.found(repo, "2027-01-04T11:00Z", "--compare-base", "HEAD"), found)
                if found:
                    self.assertIn("0123abc", self.said.stdout)
        # nor may one that is put right in its place, while the log of a legacy repository moves over, name another one
        config = repo / "records" / "rk-config.json"
        settings = config.read_text(encoding="utf-8")
        config.unlink()
        self.write(repo, self.report(1, "2027-01-01 10:00", "HALF"))
        self.commit(repo, "a legacy base")
        config.write_text(settings, encoding="utf-8")
        for commit, found in ((here, []), ("0123abc", ["CHECK_LOG_SCHEMA"])):
            with self.subTest(put_right=commit):
                self.write(repo, self.report(1, "2027-01-01 10:00", LINT="rk_validate 1.0.3 PASS at " + commit))
                self.assertEqual(self.found(repo, "2027-01-04T11:00Z", "--compare-base", "HEAD"), found)
        self.write(repo, self.report(1, "2027-01-01 10:00"))
        self.commit(repo, "main again")
        shallow = self.tmp / "shallow"   # a clone without the history cannot tell
        self.ok(run(["git", "clone", "-q", "--depth", "1", "file://" + str(repo), str(shallow)], self.tmp))
        log = shallow / "records" / "ops" / "CHECK_LOG.md"
        log.write_text(log.read_text(encoding="utf-8") + self.report(2, "2027-01-02 10:00"), encoding="utf-8")
        self.sums(shallow)
        self.assertEqual(self.found(shallow, "2027-01-04T11:00Z", "--compare-base", "HEAD"), ["SHALLOW_CLONE"])

    def test_reg062_records_that_move_to_another_repository_bring_their_log(self):
        """Their reports were written elsewhere, days ago, and name commits of the repository they come from."""
        repo = self.in_use(self.report(1, "2027-01-01 10:00", LINT="rk_validate 1.0.3 PASS at 0123abc"),
                           self.report(2, "2027-01-04 10:00", LINT="rk_validate 1.0.3 PASS at 0123abd"))
        self.ok(run(["git", "rm", "-q", "-r", "--cached", "records"], repo))
        self.ok(run(["git", "commit", "-q", "-m", "a repository without records"], repo))
        base = self.ok(run(["git", "rev-parse", "HEAD"], repo)).stdout.strip()
        self.commit_at(repo, "2027-01-06T08:00:00Z", "the records")
        for now, found in (("2027-01-06T09:00Z", []), ("2027-01-09T09:00Z", ["CHECK_LOG_OVERDUE"])):
            for extra in (("--compare-base", base), ("--snapshot", "tree:HEAD", "--compare-base", base)):
                with self.subTest(now=now, extra=extra):
                    self.assertEqual(self.found(repo, now, *extra), found)
                    self.assertIn("last accepted check: run #2", self.said.stdout)
        # the newest one is read as strictly as without a base, and what comes after the move as any other report
        for lint, found in ((None, ["CHECK_NOT_ACCEPTED"]), ("rk_validate 1.0.3 PASS at 0123abe", [])):
            self.write(repo, self.report(1, "2027-01-04 10:00", LINT=lint))
            self.assertEqual(self.found(repo, "2027-01-05T00:00Z", "--compare-base", base), found)
        self.commit(repo, "moved")
        self.append(self.log, self.report(2, "2027-01-05 10:00", LINT="rk_validate 1.0.3 PASS at 0123abf"))
        self.sums(repo)
        self.assertEqual(self.found(repo, "2027-01-07T09:00Z", "--compare-base", "HEAD"),
                         ["CHECK_LOG_BACKDATED", "CHECK_LOG_SCHEMA"])

    def test_reg062_a_check_is_due_after_66_hours(self):
        """The rule was words only: any report under 72 hours old put the next check off, also one that had failed. And
        a daily task that wrote its report some minutes after its start found it 71 hours old three days later."""
        def due(repo, now, branches="1"):
            r = self.ok(run([sys.executable, "-I", "records/tools/rk_validate.py", "due"], repo,
                            {"CHECK_BRANCHES": branches}, now=now))
            self.assertEqual(len(r.stdout.splitlines()), 1, r.stdout)
            self.assertIn(r.stdout.split(":")[0], ("DUE", "SKIP"))
            self.said = r
            return r.stdout.startswith("DUE:")

        repo = self.in_use()
        self.assertTrue(due(repo, "2027-01-01T10:00Z"))
        first = self.report(1, "2027-01-04 09:20")
        self.write(repo, first)
        for now, expected in (("2027-01-04T09:20Z", False), ("2027-01-06T09:07Z", False), ("2027-01-07T03:19Z", False),
                              ("2027-01-07T03:20Z", True), ("2027-01-07T09:07Z", True), ("2027-01-20T09:07Z", True)):
            with self.subTest(now):
                self.assertIs(due(repo, now), expected)
                self.assertIn("run #1, 2027-01-04 09:20 UTC", self.said.stdout)
        # a check that failed is tried again the next day
        for second in (self.report(2, "2027-01-07 09:20", "INCOMPLETE"), self.report(2, "2027-01-07 09:20", LINT=None)):
            self.write(repo, first, second)
            self.assertTrue(due(repo, "2027-01-08T09:07Z"))
        # a complete report that waits for its merge is not repeated either
        here = self.ok(run(["git", "rev-parse", "HEAD"], repo)).stdout.strip()
        self.write(repo, first, self.report(2, "2027-01-07 09:20", LINT="rk_validate 1.0.3 PASS at " + here))
        self.commit(repo, "the report")
        self.ok(run(["git", "update-ref", "refs/remotes/origin/claude/check", "HEAD"], repo))
        self.write(repo, first)
        self.assertFalse(due(repo, "2027-01-08T09:07Z"))
        self.assertIn("origin/claude/check", self.said.stdout)
        self.assertTrue(due(repo, "2027-01-08T09:07Z", branches="0"))
        self.assertTrue(due(repo, "2027-01-10T09:07Z"))

    def test_reg062_a_legacy_log_is_no_accepted_check(self):
        """Records without rk-config.json pass on their checksums alone, and the result did not say so."""
        repo = self.in_use(self.report(1, "2027-01-11 10:00"))
        config = repo / "records" / "rk-config.json"
        settings = config.read_text(encoding="utf-8")
        config.unlink()
        self.append(repo / "records" / "WORK_LEDGER.csv", "RK-10,1,Broken,Finished,Claude,,\n")
        self.sums(repo)
        self.found(repo, "2027-01-12T10:00Z")
        self.assertEqual(self.said.returncode, 0)
        line = re.search("(?m)^MIGRATE LEGACY_REPOSITORY: .*", self.said.stdout).group()
        self.assertRegex(line, r"[Oo]nly .*checksums.*secrets.* can fail")
        self.assertNotIn("last accepted check", self.said.stdout)
        self.assertIn("no accepted check yet", self.said.stdout)
        # what its log and its schedule lack is advice
        old = self.report(1, "2027-01-11 10:00", None)
        for task, reports, words in (
                ("NONE", [old], ["reports of a legacy repository are not accepted as checks",
                                 "2027-01-11 10:00 UTC, no RESULT\n", "WARN  SCHEDULE_MISSING"]),
                ("BY HAND", [], ["WARN  CHECK_LOG_NONE: CHECK_LOG: no scheduled check has run yet"])):
            self.schedule(task)
            self.write(repo, *reports)
            self.found(repo, "2027-01-12T10:00Z")
            self.assertEqual((self.said.returncode, self.said.stderr), (0, ""))
            self.assertEqual([word for word in words if word not in self.said.stdout], [])
        # it becomes a repository with deadlines by its settings, and its first new check counts
        config.write_text(settings.replace("2027-01-01T09:00Z", "2027-01-12T09:00Z"), encoding="utf-8")
        ledger = repo / "records" / "WORK_LEDGER.csv"
        ledger.write_text(ledger.read_text(encoding="utf-8").replace(",Finished,", ",Open,"), encoding="utf-8")
        self.write(repo, self.report(1, "2026-12-11 10:00", LINT="check_records PASS"))
        self.assertEqual(self.found(repo, "2027-01-16T08:00Z"), ["CHECK_NOT_ACCEPTED"])
        self.append(self.log, self.report(2, "2027-01-16 08:00"))
        self.sums(repo)
        self.assertEqual(self.found(repo, "2027-01-16T10:00Z"), [])
        self.assertIn("last accepted check: run #2", self.said.stdout)

    def test_reg062_the_form_in_the_log_is_the_form_that_counts(self):
        """A report written as CHECK_LOG.md says is accepted."""
        text = EXAMPLE_RECORDS["ops/CHECK_LOG.md"]
        form = " ".join(re.search(r"(?s)\n(- `CHECK .*?)\n\n", text).group(1).split())
        lines = [line for line in re.findall("`([^`]*)`", form) if ":" in line and not line.startswith("RESULT: IN")]
        report = "\n".join(lines)
        for old, new in (("CHECK YYYY-MM-DD HH:MM", "CHECK 2027-01-04 09:20"), ("#N", "#1"),
                         ("YYYY-MM-DD", "2027-01-07"), ("<version>", "1.0.3"), ("<commit>", "1a2b3c4"),
                         ("<sha>", "1a2b3c4")):
            self.assertIn(old, report)
            report = report.replace(old, new)
        report = re.sub("<[^<>]*>", "none", report)
        self.assertEqual([name for name in ("SOURCE", "LINT", "COVERAGE", "OPEN", "RESULT", "NEXT")
                          if not re.search(f"(?m)(?:^| ){name}: ", report)], [], report)
        repo = self.in_use("\n```text\n" + report + "\n```\n")
        self.assertEqual(self.found(repo, "2027-01-04T10:00Z"), [])
        self.assertIn("last accepted check: run #1, 2027-01-04 09:20 UTC", self.said.stdout)
        rules, how = runpy.run_path(str(TOOLS_DIR / "rk_validate.py")), EXAMPLE_RECORDS["ops/THREE_DAY_CHECK.md"]
        self.assertEqual(rules["CADENCE_DAYS"], 3)
        self.assertRegex(" ".join(how.split()), "due three days after .* overdue five days after")
        self.assertIn(f"{rules['SKIP_HOURS']} hours", how)


# ------------------------------------------------------------------------------------------- kept from 1.0.2

class TestKeptChecks(Base):
    def test_d185_rule1_multi_finding_blocked(self):
        repo = self.make_repo_copy()
        self.append(repo / "records" / "WORK_LEDGER.csv", "AUD-03,1,Fix PR-9 and PR-6 together,Open,Claude,audit,2026-12-10\n")
        self.sums(repo)
        r = self.check(repo)
        self.assertEqual(r.returncode, 1)
        self.assertIn("D-185 rule 1", r.stdout)

    def test_d185_rule2_parts_and_partial_done(self):
        repo = self.make_repo_copy()
        self.append(repo / "records" / "WORK_LEDGER.csv",
                    'RK-12,1,"[A1] Update hero copy and [A2] Fix pricing calc",Done partial,Claude,"Verified [A1] only",2026-12-10\n'
                    'RK-13,1,"[A1] Update hero copy and [A2] Fix pricing calc",Done,Claude,"Verified [A1] only",2026-12-10\n')
        self.sums(repo)
        r = self.check(repo)
        self.assertEqual(r.returncode, 1)
        self.assertIn("RK-12: Done status contains partial wording", r.stdout)  # an error now (RK-023)
        self.assertIn("RK-13: Done missing evidence for acceptance part(s): A2", r.stdout)

    def test_t10b_due_overdue_by_controlled_clock(self):
        repo = self.make_repo_copy()
        self.append(repo / "records" / "WORK_LEDGER.csv", "AUD-07,1,48-hour live check,Open due:2026-12-20T12:00Z,Claude,,2026-12-11\n")
        self.sums(repo)
        self.assertEqual(self.check(repo, now="2026-12-20T11:59Z").returncode, 0)
        r = self.check(repo, now="2026-12-20T12:01Z")
        self.assertEqual(r.returncode, 1)
        self.assertIn("is overdue", r.stdout)

    def test_t18_truncation_detected_and_replaced(self):
        idx = self.tmp / "OWNER_MESSAGES.jsonl"
        cut_page, full_page = self.tmp / "page_cut.json", self.tmp / "page_full.json"
        msg = {"id": "cmsg_example_002", "created_at": "2026-12-10T10:00:00Z", "author": "user"}
        page = {"thread_id": "t_1", "project_id": "myproj", "cursor": None, "next_cursor": None, "has_more": False}
        cut_page.write_text(json.dumps({**page, "messages": [dict(
            msg, body="Approve option A [... +8921 bytes truncated — re-fetch with full_bodies=true]")]}), encoding="utf-8")
        tool = TOOLS_DIR / "owner_message_index.py"
        r1 = run([sys.executable, "-I", tool, "--index", idx, "--project", "myproj", cut_page], self.tmp)
        self.assertEqual(r1.returncode, 3, r1.stdout + r1.stderr)
        self.assertTrue(json.loads(idx.read_text(encoding="utf-8").strip())["truncated"])
        r_bad = run([sys.executable, "-I", tool, "--index", idx, "--project", "other-proj", cut_page], self.tmp)
        self.assertEqual(r_bad.returncode, 2)
        full_page.write_text(json.dumps({**page, "messages": [dict(
            msg, body="Approve option A in full with all details intact.")]}), encoding="utf-8")
        r2 = run([sys.executable, "-I", tool, "--index", idx, "--project", "myproj", full_page], self.tmp)
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        row2 = json.loads(idx.read_text(encoding="utf-8").strip())
        self.assertFalse(row2["truncated"])
        self.assertIn("prev_sha256", row2)
        self.assertIn("all details intact", row2["body"])

    def test_v016_multi_branch_check_freshness(self):
        bare = self.tmp / "origin.git"
        self.ok(run(["git", "init", "-q", "--bare", str(bare)], self.tmp))
        repo = self.make_repo_copy()
        self.ok(run([sys.executable, "-I", "records/tools/rk_validate.py", "init"], repo, now="2026-12-01T09:00Z"))
        tdc = repo / "records" / "ops" / "THREE_DAY_CHECK.md"
        tdc.write_text(tdc.read_text(encoding="utf-8").replace("Scheduled task: NONE (not yet asked)",
                                                               "Scheduled task: trig_example_0001"), encoding="utf-8")
        self.ok(run(["git", "remote", "add", "origin", str(bare)], repo))
        clog = repo / "records" / "ops" / "CHECK_LOG.md"
        base = clog.read_text(encoding="utf-8")
        run1 = ("CHECK 2026-12-02 12:00 UTC | run #1 | prev: none\nSOURCE: records@main:a\nOPEN: RK-01\n"
                "LINT: rk_validate 1.0.3 PASS at 1a2b3c4\nRESULT: COMPLETE\nNEXT: 2026-12-05\n")
        clog.write_text(base + "\n" + run1, encoding="utf-8")
        self.commit(repo, "stale main")
        here = self.ok(run(["git", "rev-parse", "--short", "HEAD"], repo)).stdout.strip()
        self.ok(run(["git", "push", "-q", "-u", "origin", "main"], repo))
        self.ok(run(["git", "checkout", "-q", "-b", "claude/check-run"], repo))
        clog.write_text(base + "\n" + run1 + "CHECK 2026-12-10 12:00 UTC | run #2 | prev: 2026-12-02\n"
                        f"SOURCE: records@main:b\nLINT: rk_validate 1.0.3 PASS at {here}\n"
                        "RESULT: COMPLETE\nNEXT: 2026-12-13\n", encoding="utf-8")
        self.commit(repo, "fresh check branch")
        self.ok(run(["git", "push", "-q", "-u", "origin", "claude/check-run"], repo))
        self.ok(run(["git", "checkout", "-q", "main"], repo))
        self.ok(run(["git", "fetch", "-q", "origin"], repo))
        r_ok = self.check(repo, branches="1", now="2026-12-12T12:00Z")
        self.assertEqual(r_ok.returncode, 0, r_ok.stdout)
        self.assertIn("waiting for merge", r_ok.stdout)
        self.assertEqual(self.check(repo, branches="0", now="2026-12-12T12:00Z").returncode, 1)
        # An INCOMPLETE run on a branch is not accepted as fresh.
        self.ok(run(["git", "checkout", "-q", "claude/check-run"], repo))
        clog.write_text(clog.read_text(encoding="utf-8").replace("RESULT: COMPLETE\nNEXT: 2026-12-13",
                                                                 "RESULT: INCOMPLETE\nNEXT: 2026-12-13"), encoding="utf-8")
        self.commit(repo, "incomplete")
        self.ok(run(["git", "push", "-q", "origin", "claude/check-run"], repo))
        self.ok(run(["git", "checkout", "-q", "main"], repo))
        self.ok(run(["git", "fetch", "-q", "origin"], repo))
        self.assertEqual(self.check(repo, branches="1", now="2026-12-12T12:00Z").returncode, 1)

    def test_scheduled_task_line_enforced(self):
        repo = self.make_repo_copy()
        tdc = repo / "records" / "ops" / "THREE_DAY_CHECK.md"
        self.ok(run([sys.executable, "-I", "records/tools/rk_validate.py", "init"], repo, now="2026-11-01"))
        tdc.write_text(tdc.read_text(encoding="utf-8").replace("Scheduled task: NONE (not yet asked)",
                                                               "Scheduled task: NONE (asked 2026-11-01)"), encoding="utf-8")
        self.sums(repo)
        r = self.check(repo)
        self.assertEqual(r.returncode, 1)
        self.assertIn("no scheduled check exists", r.stdout)
        tdc.write_text(re.sub(r"(?m)^Scheduled task:.*$", "", tdc.read_text(encoding="utf-8")), encoding="utf-8")
        self.sums(repo)
        self.assertIn("missing 'Scheduled task:' line", self.check(repo).stdout)

    def test_privacy_check_blocks_leaks(self):
        repo = self.make_repo_copy()
        fake_token = "ghp" + "_" + "1234567890abcdefghijklmnopqrstuvwxyz1234"
        (repo / "records" / "leak.txt").write_text(f"token = {fake_token}\n", encoding="utf-8")
        r = run([sys.executable, "-I", "records/tools/privacy_check.py"], repo)
        self.assertEqual(r.returncode, 1)
        self.assertIn("SECRET_DETECTED", r.stderr)
        (repo / "records" / "leak.txt").unlink()
        (repo / "records" / "OWNER_MESSAGES.jsonl").write_text('{"id":"m1"}\n', encoding="utf-8")
        r2 = run([sys.executable, "-I", "records/tools/privacy_check.py"], repo)
        self.assertEqual(r2.returncode, 1)
        self.assertIn("FORBIDDEN_FILE", r2.stderr)


# ------------------------------------------------------------------------------- Stage 7 (REG-035) receipts

class TestStage7ReceiptLifecycle(Base):
    """Codex Section 5.1 Stage 7 acceptance tests: the minimum durable receipt lifecycle (RK-024, RK-039, RK-040)."""

    def ra(self, repo, *args, code=0):
        r = run([sys.executable, "-I", "records/tools/route_answer.py", *args], repo)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return r

    def full_lifecycle(self, repo, ws, qid, n):
        self.ra(repo, "capture", ws, qid, "--answer", f"Answer {n}", "--ref", f"cmsg_owner_{n}")
        self.ra(repo, "authorize", ws, qid, "--ref", f"cmsg_go_{n}")
        self.ra(repo, "delivered", ws, qid, "--ref", f"ack_{n}")
        self.ra(repo, "recorded", ws, qid, "--ref", f"cmsg_ws_{n}")
        self.ra(repo, "applied", ws, qid, "--ref", f"ST-0{n}" if n < 10 else f"ST-{n}", "--kind", "evidence")
        return self.ra(repo, "reconcile", ws, qid)

    def open_count(self, repo, ws):
        t = (repo / "records" / "workstreams" / ws / "STATE.md").read_text(encoding="utf-8")
        return int(re.search(r"Open Questions:\*{0,2}\s*`?(\d+)", t).group(1))

    def ws_bytes(self, repo, ws):
        d = repo / "records" / "workstreams" / ws
        return {p.name: p.read_bytes() for p in sorted(d.iterdir())}

    def test_five_accepted_answers_reduce_owning_count_25_to_20_and_leave_others_alone(self):
        repo = self.make_repo_copy()
        for i in range(1, 26):
            self.ra(repo, "ask", "example-store", f"ST-Q{i}", "--question", f"Store question {i}?")
        for i in range(1, 4):
            self.ra(repo, "ask", "example-podcast", f"POD-Q{i}", "--question", f"Podcast question {i}?")
        self.commit(repo, "ask")
        self.assertEqual((self.open_count(repo, "example-store"), self.open_count(repo, "example-podcast")), (25, 3))
        podcast_before = self.ws_bytes(repo, "example-podcast")
        for n in range(1, 6):
            r = self.full_lifecycle(repo, "example-store", f"ST-Q{n}", n)
            self.assertIn(f"RECEIPT example-store/ST-Q{n} v1 RECONCILED cmsg_ws_{n}", r.stdout)
            self.assertIn(f"ANSWER_ACCEPTED(ST-Q{n},v1,example-store,{25 - n},cmsg_ws_{n})", r.stdout)
        self.assertEqual(self.open_count(repo, "example-store"), 20)
        self.assertEqual(self.ws_bytes(repo, "example-podcast"), podcast_before)
        st = json.loads(self.ra(repo, "status", "--json").stdout)
        self.assertEqual((st["example-store"]["outstanding"], st["example-podcast"]["outstanding"]), (20, 3))
        self.assertEqual(st["example-store"]["by_status"], {"ASKED": 20, "RECONCILED": 5})
        self.commit(repo, "five answers")
        r = self.check(repo, "--compare-base", "HEAD~1")
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_transport_acknowledgment_alone_cannot_establish_reconciliation(self):
        repo = self.make_repo_copy()
        ws = "example-store"
        self.ra(repo, "ask", ws, "ST-Q1", "--question", "Launch?")
        self.ra(repo, "capture", ws, "ST-Q1", "--answer", "Yes", "--ref", "cmsg_owner")
        self.ra(repo, "authorize", ws, "ST-Q1", "--ref", "cmsg_go")
        self.ra(repo, "delivered", ws, "ST-Q1", "--ref", "ack_transport")
        before = self.ws_bytes(repo, ws)
        r = self.ra(repo, "reconcile", ws, "ST-Q1", code=3)
        self.assertIn("DELIVERED -> RECONCILED is not an allowed transition", r.stderr)
        r = self.ra(repo, "applied", ws, "ST-Q1", "--ref", "ST-01", code=3)
        self.assertEqual(self.ws_bytes(repo, ws), before, "a refused stage changed files")
        self.assertEqual(self.open_count(repo, ws), 1)
        # forging the trail by hand: the validator rejects it
        sys.path.insert(0, str(TOOLS_DIR))
        import rk_validate as rv
        ev = repo / "records" / "workstreams" / ws / "ROUTING_EVENTS.csv"
        rid = rv.routing_event_id("ST-Q1", "1", "RECONCILED", "transport-ack", "ack_transport")
        self.append(ev, f"{rid},ST-Q1,1,RECONCILED,transport-ack,ack_transport,2026-12-12T14:00Z,\n")
        qr = repo / "records" / "workstreams" / ws / "QUESTION_ROUTING.csv"
        qr.write_text(qr.read_text(encoding="utf-8").replace(",DELIVERED,", ",RECONCILED,"), encoding="utf-8")
        st = repo / "records" / "workstreams" / ws / "STATE.md"
        st.write_text(st.read_text(encoding="utf-8").replace("`1`", "`0`"), encoding="utf-8")
        self.sums(repo)
        r = self.check(repo)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("DELIVERED -> RECONCILED is not an allowed transition", r.stdout)
        self.assertIn("RECONCILED cannot be shown by a 'transport-ack' source", r.stdout)
        # and a lifecycle status with no trail at all
        qr.write_text(qr.read_text(encoding="utf-8") + "ST-Q2,1,Other?,RECONCILED,Yes,cmsg_x,2026-12-12\n",
                      encoding="utf-8")
        self.sums(repo)
        self.assertIn("ROUTING_NO_EVENTS", self.check(repo).stdout)

    def test_answer_correction_supersedes_the_previous_revision_visibly(self):
        repo = self.make_repo_copy()
        ws = "example-store"
        self.ra(repo, "ask", ws, "ST-Q1", "--question", "Price?")
        self.full_lifecycle(repo, ws, "ST-Q1", 1)
        self.commit(repo, "v1 reconciled")
        r = self.ra(repo, "capture", ws, "ST-Q1", "--answer", "Different", "--ref", "cmsg_2", code=3)
        self.assertIn("use 'correct' for a new version", r.stderr)
        self.ra(repo, "correct", ws, "ST-Q1", "--answer", "$25, not $20", "--ref", "cmsg_owner_fix")
        rows = list(csv.reader(io.StringIO((repo / "records" / "workstreams" / ws / "QUESTION_ROUTING.csv")
                                           .read_text(encoding="utf-8"))))
        self.assertEqual([(r[1], r[3], r[4]) for r in rows[1:]],
                         [("1", "SUPERSEDED", "Answer 1"), ("2", "CAPTURED", "$25, not $20")])
        events = (repo / "records" / "workstreams" / ws / "ROUTING_EVENTS.csv").read_text(encoding="utf-8")
        self.assertIn("ST-Q1,1,SUPERSEDED,owner-message,cmsg_owner_fix", events)
        self.assertIn("corrected by v2", events)
        self.assertEqual(self.open_count(repo, ws), 1)
        self.commit(repo, "correction")
        r = self.check(repo, "--compare-base", "HEAD~1")
        self.assertEqual(r.returncode, 0, r.stdout)
        # editing the reconciled answer in place instead is refused by the validator
        qr = repo / "records" / "workstreams" / ws / "QUESTION_ROUTING.csv"
        qr.write_text(qr.read_text(encoding="utf-8").replace("Answer 1", "Answer one"), encoding="utf-8")
        self.sums(repo)
        r = self.check(repo, "--compare-base", "HEAD~1")
        self.assertIn("edited in place", r.stdout)

    def test_a_repeated_receipt_is_idempotent(self):
        repo = self.make_repo_copy()
        ws = "example-store"
        self.ra(repo, "ask", ws, "ST-Q1", "--question", "Colour?")
        self.ra(repo, "capture", ws, "ST-Q1", "--answer", "Blue", "--ref", "cmsg_o")
        self.ra(repo, "authorize", ws, "ST-Q1", "--ref", "cmsg_go")
        self.ra(repo, "delivered", ws, "ST-Q1", "--ref", "ack")
        self.ra(repo, "recorded", ws, "ST-Q1", "--ref", "cmsg_ws")
        before = self.ws_bytes(repo, ws)
        for _ in range(3):
            r = self.ra(repo, "recorded", ws, "ST-Q1", "--ref", "cmsg_ws")
            self.assertIn("ALREADY RECORDED", r.stdout)
            r = self.ra(repo, "capture", ws, "ST-Q1", "--answer", "Blue", "--ref", "cmsg_o")
            self.assertIn("ALREADY RECORDED", r.stdout)
        self.assertEqual(self.ws_bytes(repo, ws), before)
        events = (repo / "records" / "workstreams" / ws / "ROUTING_EVENTS.csv").read_text(encoding="utf-8")
        self.assertEqual(events.count(",VISIBLY_RECORDED,"), 1)
        # a duplicated line written by hand is caught
        line = [ln for ln in events.splitlines() if ",VISIBLY_RECORDED," in ln][0]
        self.append(repo / "records" / "workstreams" / ws / "ROUTING_EVENTS.csv", line + "\n")
        self.sums(repo)
        self.assertIn("ROUTING_EVENT_DUPLICATE", self.check(repo).stdout)

    def test_missing_or_unverifiable_owner_record_remains_incomplete(self):
        repo = self.make_repo_copy()
        ws = "example-store"
        self.ra(repo, "ask", ws, "ST-Q1", "--question", "Budget?")
        self.ra(repo, "ask", ws, "ST-Q2", "--question", "Venue?")
        r = self.ra(repo, "capture", ws, "ST-Q1", "--answer", "10k", code=3)
        self.assertIn("owner's own message id", r.stderr)
        self.ra(repo, "capture", ws, "ST-Q1", "--answer", "10k", "--unverifiable", "owner message not readable")
        r = self.ra(repo, "reconcile", ws, "ST-Q1", code=3)
        self.ra(repo, "capture", ws, "ST-Q2", "--answer", "Hall", "--ref", "cmsg_o2")
        self.ra(repo, "authorize", ws, "ST-Q2", "--ref", "cmsg_go2")
        self.ra(repo, "delivered", ws, "ST-Q2", "--ref", "ack2")
        self.ra(repo, "recorded", ws, "ST-Q2", "--unverifiable", "owning thread cannot be read")
        self.ra(repo, "applied", ws, "ST-Q2", "--none", "x", code=3)
        st = self.ra(repo, "status", ws)
        self.assertIn("INCOMPLETE ST-Q1 v1 UNVERIFIABLE", st.stdout)
        self.assertIn("INCOMPLETE ST-Q2 v1 UNVERIFIABLE", st.stdout)
        self.assertIn("outstanding 2", st.stdout)
        self.assertEqual(self.open_count(repo, ws), 2)
        self.commit(repo)
        self.assertEqual(self.check(repo).returncode, 0)
        # once the owner record is found, the same question can still be captured and finished
        self.ra(repo, "capture", ws, "ST-Q1", "--answer", "10k", "--ref", "cmsg_o1")
        self.assertIn("outstanding 2", self.ra(repo, "status", ws).stdout)

    def test_reg043_no_receipt_without_a_captured_owner_answer(self):
        repo = self.make_repo_copy()
        ws = "example-store"
        d = repo / "records" / "workstreams" / ws
        self.ra(repo, "ask", ws, "ST-Q1", "--question", "Budget?")
        self.ra(repo, "capture", ws, "ST-Q1", "--unverifiable", "owner message not readable")
        before = self.ws_bytes(repo, ws)
        # an unverifiable owner record cannot be stepped over: no visible record, so no reconcile and no receipt
        r = self.ra(repo, "recorded", ws, "ST-Q1", "--ref", "cmsg_ws", code=3)
        self.assertIn("needs a captured owner answer", r.stderr)
        self.assertNotIn("ANSWER_ACCEPTED", r.stdout)
        # a placeholder or a phrase is not an owner-message reference
        for bad in ("TBD", "?", "n/a", "two words"):
            r = self.ra(repo, "capture", ws, "ST-Q1", "--answer", "10k", "--ref", bad, code=3)
            self.assertIn("valid owner-message reference", r.stderr)
        self.assertEqual(self.ws_bytes(repo, ws), before, "a refused stage changed files")
        # the tool refuses to reconcile when the row has lost its owner answer, and prints no receipt
        self.ra(repo, "ask", ws, "ST-Q2", "--question", "Venue?")
        self.ra(repo, "capture", ws, "ST-Q2", "--answer", "Hall", "--ref", "cmsg_o2")
        self.ra(repo, "authorize", ws, "ST-Q2", "--ref", "cmsg_go2")
        self.ra(repo, "delivered", ws, "ST-Q2", "--ref", "ack2")
        self.ra(repo, "recorded", ws, "ST-Q2", "--ref", "cmsg_ws2")
        self.ra(repo, "applied", ws, "ST-Q2", "--ref", "ST-01")
        qr = d / "QUESTION_ROUTING.csv"
        qr.write_text(qr.read_text(encoding="utf-8").replace(",APPLIED,Hall,", ",APPLIED,,"), encoding="utf-8")
        r = self.ra(repo, "reconcile", ws, "ST-Q2", code=3)
        self.assertIn("no captured owner answer", r.stderr)
        self.assertNotIn("ANSWER_ACCEPTED", r.stdout)
        qr.write_text(qr.read_text(encoding="utf-8").replace(",APPLIED,,", ",APPLIED,Hall,"), encoding="utf-8")
        # forging the trail by hand past an unverifiable owner record: the validator rejects it, status gives no receipt
        sys.path.insert(0, str(TOOLS_DIR))
        import rk_validate as rv
        for st, kind, ref in (("VISIBLY_RECORDED", "owning-thread-record", "cmsg_ws"), ("APPLIED", "none", ""),
                              ("RECONCILED", "none", "")):
            self.append(d / "ROUTING_EVENTS.csv",
                        f"{rv.routing_event_id('ST-Q1', '1', st, kind, ref)},ST-Q1,1,{st},{kind},{ref},"
                        "2026-12-12T14:00Z,\n")
        qr.write_text(re.sub(r"^ST-Q1,1,Budget\?,UNVERIFIABLE,,,", "ST-Q1,1,Budget?,RECONCILED,10k,cmsg_ws,",
                             qr.read_text(encoding="utf-8"), flags=re.M), encoding="utf-8")
        state = d / "STATE.md"
        state.write_text(state.read_text(encoding="utf-8").replace("`2`", "`1`"), encoding="utf-8")
        self.sums(repo)
        r = self.check(repo)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("VISIBLY_RECORDED needs a captured owner answer", r.stdout)
        st = self.ra(repo, "status", ws)
        self.assertNotIn("RECEIPT example-store/ST-Q1", st.stdout)
        self.assertIn("ST-Q1 v1 RECONCILED without a verified receipt", st.stdout)

    def test_reg051_an_unverifiable_owner_answer_invalidates_the_capture_at_any_stage(self):
        # Codex B2 re-check: the owner's answer can become unverifiable after CAPTURED, DISPATCH_AUTHORIZED,
        # DELIVERED, VISIBLY_RECORDED or APPLIED. Each time the capture is withdrawn: nothing is recorded, applied,
        # reconciled or receipted until the answer is captured again, and the same owner message can be captured
        # again (a new event, never ALREADY RECORDED).
        repo = self.make_repo_copy()
        ws = "example-store"
        steps = [("authorize", "--ref", "cmsg_go"), ("delivered", "--ref", "ack"), ("recorded", "--ref", "cmsg_ws"),
                 ("applied", "--ref", "ST-01")]
        for n in range(1, 6):
            qid = f"ST-Q{n}"
            self.ra(repo, "ask", ws, qid, "--question", f"Question {n}?")
            self.ra(repo, "capture", ws, qid, "--answer", f"Answer {n}", "--ref", f"cmsg_o{n}")
            for cmd, *args in steps[:n - 1]:
                self.ra(repo, cmd, ws, qid, *args)
            if n == 5:
                self.commit(repo, "applied")  # the base for the --compare-base check below
            r = self.ra(repo, "capture", ws, qid, "--unverifiable", "owner message deleted")
            self.assertIn(f"{qid} v1 UNVERIFIABLE owner-answer-unverifiable:owner message deleted", r.stdout)
            before = self.ws_bytes(repo, ws)
            for cmd, *args in (("recorded", "--ref", "cmsg_ws"), ("applied", "--ref", "ST-01"), ("reconcile",)):
                r = self.ra(repo, cmd, ws, qid, *args, code=3)
                self.assertNotIn("RECEIPT", r.stdout)
                self.assertNotIn("ANSWER_ACCEPTED", r.stdout)
            # a different answer is a correction (a new version), never an in-place replacement
            r = self.ra(repo, "capture", ws, qid, "--answer", "Another answer", "--ref", f"cmsg_new{n}", code=3)
            self.assertIn("use 'correct'", r.stderr)
            self.assertEqual(self.ws_bytes(repo, ws), before, f"{qid}: a refused stage changed files")
            self.assertIn(f"INCOMPLETE {qid} v1 UNVERIFIABLE", self.ra(repo, "status", ws).stdout)
            r = self.ra(repo, "capture", ws, qid, "--answer", f"Answer {n}", "--ref", f"cmsg_o{n}")
            self.assertNotIn("ALREADY RECORDED", r.stdout)
            self.assertIn(f"RECORDED example-store/{qid} v1 CAPTURED owner-message:cmsg_o{n}", r.stdout)
            if n == 5:  # a capture after an invalidation is not a step backwards against the base
                self.sums(repo)
                r = self.check(repo, "--compare-base", "HEAD")
                self.assertEqual(r.returncode, 0, r.stdout)
            self.ra(repo, "recorded", ws, qid, "--ref", "cmsg_ws")
            self.ra(repo, "applied", ws, qid, "--ref", "ST-01")
            r = self.ra(repo, "reconcile", ws, qid)
            self.assertIn(f"RECEIPT example-store/{qid} v1 RECONCILED cmsg_ws", r.stdout)
            r = self.ra(repo, "capture", ws, qid, "--answer", f"Answer {n}", "--ref", f"cmsg_o{n}")
            self.assertIn("ALREADY RECORDED", r.stdout)  # the standing capture is idempotent again
        self.commit(repo)
        r = self.check(repo)
        self.assertEqual(r.returncode, 0, r.stdout)
        # a reconciled answer is not reopened: a later problem with it is a correction (a new version)
        self.ra(repo, "capture", ws, "ST-Q1", "--unverifiable", "owner message deleted", code=3)

    def test_reg051_owning_thread_problems_keep_the_capture_and_placeholders_are_not_answers(self):
        repo = self.make_repo_copy()
        ws = "example-store"
        d = repo / "records" / "workstreams" / ws
        # an unreadable owning thread is not an unreadable owner answer: the capture stands
        self.ra(repo, "ask", ws, "ST-Q1", "--question", "Colour?")
        self.ra(repo, "capture", ws, "ST-Q1", "--answer", "Blue", "--ref", "cmsg_o1")
        self.ra(repo, "authorize", ws, "ST-Q1", "--ref", "cmsg_go1")
        self.ra(repo, "delivered", ws, "ST-Q1", "--ref", "ack1")
        r = self.ra(repo, "recorded", ws, "ST-Q1", "--unverifiable", "owning thread cannot be read")
        self.assertIn("UNVERIFIABLE owning-thread-unverifiable:owning thread cannot be read", r.stdout)
        self.ra(repo, "recorded", ws, "ST-Q1", "--ref", "cmsg_ws1")
        self.ra(repo, "applied", ws, "ST-Q1", "--ref", "ST-01")
        self.assertIn("RECEIPT example-store/ST-Q1 v1 RECONCILED cmsg_ws1",
                      self.ra(repo, "reconcile", ws, "ST-Q1").stdout)
        # reserved placeholder words are never captured as the owner's verbatim answer
        self.ra(repo, "ask", ws, "ST-Q2", "--question", "Budget?")
        before = self.ws_bytes(repo, ws)
        for bad in ("UNVERIFIABLE", "unknown", "TBD", "N/A", "None", " n/a ", "<TBD>", "?"):
            r = self.ra(repo, "capture", ws, "ST-Q2", "--answer", bad, "--ref", "cmsg_o2", code=3)
            self.assertIn("placeholder", r.stderr, bad)
        r = self.ra(repo, "correct", ws, "ST-Q1", "--answer", "NONE", "--ref", "cmsg_o9", code=3)
        self.assertIn("placeholder", r.stderr)
        self.assertEqual(self.ws_bytes(repo, ws), before, "a refused stage changed files")
        self.ra(repo, "capture", ws, "ST-Q2", "--answer", "Budget is 10k", "--ref", "cmsg_o2")
        # the owner answer of ST-Q3 becomes unverifiable after DELIVERED
        self.ra(repo, "ask", ws, "ST-Q3", "--question", "Venue?")
        self.ra(repo, "capture", ws, "ST-Q3", "--answer", "Hall", "--ref", "cmsg_o3")
        self.ra(repo, "authorize", ws, "ST-Q3", "--ref", "cmsg_go3")
        self.ra(repo, "delivered", ws, "ST-Q3", "--ref", "ack3")
        self.ra(repo, "capture", ws, "ST-Q3", "--unverifiable", "owner message edited away")
        self.commit(repo)
        self.assertEqual(self.check(repo).returncode, 0)
        # the validator agrees with the tool: a placeholder answer written by hand, and a visible record forged
        # past the invalidated capture, both fail
        qr = d / "QUESTION_ROUTING.csv"
        qr.write_text(qr.read_text(encoding="utf-8").replace("Budget is 10k", "TBD"), encoding="utf-8")
        sys.path.insert(0, str(TOOLS_DIR))
        import rk_validate as rv
        self.append(d / "ROUTING_EVENTS.csv",
                    f"{rv.routing_event_id('ST-Q3', '1', 'VISIBLY_RECORDED', 'owning-thread-record', 'cmsg_ws3')},"
                    "ST-Q3,1,VISIBLY_RECORDED,owning-thread-record,cmsg_ws3,2026-12-12T14:00Z,\n")
        qr.write_text(re.sub(r"^ST-Q3,1,Venue\?,UNVERIFIABLE,Hall,[^,]*,",
                             "ST-Q3,1,Venue?,VISIBLY_RECORDED,Hall,cmsg_ws3,",
                             qr.read_text(encoding="utf-8"), flags=re.M), encoding="utf-8")
        self.sums(repo)
        r = self.check(repo)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("ST-Q2 v1: 'TBD' is a placeholder", r.stdout)
        self.assertIn("VISIBLY_RECORDED needs a captured owner answer", r.stdout)

    def test_reg054_the_router_finds_a_question_under_any_spelling_of_its_number_before_writing(self):
        # Codex final GO: the validator compares question ids by number (REG-049: ST-Q1 is ST-Q01). The router
        # does the same before it writes, so a second spelling is refused and never becomes a second question.
        repo = self.make_repo_copy()
        ws = "example-store"
        d = repo / "records" / "workstreams" / ws
        self.ra(repo, "ask", ws, "ST-Q1", "--question", "Budget?")
        before = self.ws_bytes(repo, ws)
        for spelling in ("ST-Q01", "ST-Q001"):
            r = self.ra(repo, "ask", ws, spelling, "--question", "Budget again?", code=3)
            self.assertIn("already exists as ST-Q1", r.stderr)
            self.assertEqual(self.ws_bytes(repo, ws), before, f"{spelling}: a refused ask changed files")
        # every other command finds the question under any spelling and writes the stored one
        r = self.ra(repo, "capture", ws, "ST-Q01", "--answer", "Budget is 10k", "--ref", "cmsg_o1")
        self.assertIn("RECORDED example-store/ST-Q1 v1 CAPTURED owner-message:cmsg_o1", r.stdout)
        r = self.ra(repo, "capture", ws, "ST-Q001", "--answer", "Budget is 10k", "--ref", "cmsg_o1")
        self.assertIn("ALREADY RECORDED example-store/ST-Q1 v1 CAPTURED", r.stdout)
        r = self.ra(repo, "correct", ws, "ST-Q01", "--answer", "Budget is 12k", "--ref", "cmsg_o2")
        self.assertIn("RECORDED example-store/ST-Q1 v1 SUPERSEDED by v2 (CAPTURED)", r.stdout)
        for cmd, *args in (("authorize", "--ref", "cmsg_go"), ("delivered", "--ref", "ack"),
                           ("recorded", "--ref", "cmsg_ws"), ("applied", "--ref", "ST-01")):
            self.ra(repo, cmd, ws, "ST-Q01", *args)
        r = self.ra(repo, "reconcile", ws, "ST-Q0001")
        self.assertIn("ANSWER_ACCEPTED(ST-Q1,v2,example-store,0,cmsg_ws)", r.stdout)
        for name in ("QUESTION_ROUTING.csv", "ROUTING_EVENTS.csv"):
            self.assertNotRegex((d / name).read_text(encoding="utf-8"), r"ST-Q0", name)
        # ST-Q10 is another question
        self.ra(repo, "ask", ws, "ST-Q10", "--question", "Venue?")
        self.commit(repo)
        r = self.check(repo)
        self.assertEqual(r.returncode, 0, r.stdout)


# --------------------------------------------------------------------------- one question-id rule (REG-066)

class TestReg066QuestionIds(Base):
    """REG-066: rk_validate.py says what a question id is. route_answer.py wrote ids that check_records.sh then refused."""

    ra = TestStage7ReceiptLifecycle.ra
    ws_bytes = TestStage7ReceiptLifecycle.ws_bytes
    WS = "example-store"
    COMMANDS = (("ask", "--question", "Which?"), ("capture", "--answer", "Blue", "--ref", "cmsg_1"),
                ("authorize", "--ref", "cmsg_2"), ("withdraw", "--ref", "cmsg_3"))

    def refused(self, repo, qid, words="", code=2):
        """No command takes QID for the store, and none changes a file. The exit code is 2 for text that is no id of a
        workstream's question, and 3 for one that belongs to another workstream."""
        before = self.ws_bytes(repo, self.WS)
        for command, *more in self.COMMANDS:
            with self.subTest(qid=qid, command=command):
                r = run([sys.executable, "-I", "records/tools/route_answer.py", command, self.WS, qid, *more], repo)
                self.assertEqual(r.returncode, code, r.stdout + r.stderr)
                self.assertIn("REFUSED: ", r.stderr)
                self.assertIn(words, r.stderr)
                self.assertEqual(self.ws_bytes(repo, self.WS), before, "a refused command changed files")

    def test_reg066_router_refuses_ids_the_validator_rejects(self):
        repo = self.make_repo_copy()
        for qid in ("POD-Q9", "XX-Q5"):
            self.refused(repo, qid, "ST-Q", 3)    # it names the ids that belong to this workstream
        for qid in ("REG-Q1", "D-Q2", "Q-Q1", "BF-Q1", "V-Q1", "ABCDEFGHI-Q1", "st-q1", "Q-01", "ST-D1", "ST-Q1\n", " ST-Q1",
                    "`ST-Q1`", "ST-Q"):
            self.refused(repo, qid)
        self.ra(repo, "ask", self.WS, "ST-Q0", "--question", "Zero?")
        self.ra(repo, "ask", "example-podcast", "POD-Q9", "--question", "Which guest?")
        self.commit(repo)
        r = self.check(repo)
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_reg066_router_reads_the_prefix_from_the_registry(self):
        repo = self.make_repo_copy()
        registry = repo / "records" / "REGISTRY.md"
        text = registry.read_text(encoding="utf-8")
        for change, ids, words in (
                (("| `ST` |", "| `UI2` |"), ("ST-Q1",), "UI2-Q"),
                (("| `ST` |", "| `REG` |"), ("ST-Q1", "REG-Q1"), "REGISTRY.md"),       # a reserved prefix is none
                (("| `ST` |", "| |"), ("ST-Q1",), "REGISTRY.md"),
                (("| `example-store` | `ST` |", "| `another-store` | `ST` |"), ("ST-Q1",), "REGISTRY.md")):
            self.assertIn(change[0], text)
            registry.write_text(text.replace(*change), encoding="utf-8")
            for qid in ids:
                self.refused(repo, qid, *(() if qid == "REG-Q1" else (words, 3)))
        registry.write_text(text.replace("| `ST` |", "| `UI2` |"), encoding="utf-8")
        self.ra(repo, "ask", self.WS, "UI2-Q1", "--question", "Which colour?")
        # A registry from before 1.0.3 has no Prefix column, so any valid prefix may be right.
        registry.write_text("| Slug | Workstream | Status |\n|---|---|---|\n| `example-store` | Store | Active |\n",
                            encoding="utf-8")
        self.ra(repo, "ask", self.WS, "SHOP-Q1", "--question", "Which theme?")
        self.refused(repo, "REG-Q1")
        registry.unlink()
        self.ra(repo, "ask", self.WS, "SHOP-Q2", "--question", "Which font?")

    def test_reg066_ids_have_prefixes_that_the_registry_takes(self):
        """The registry took at most eight characters; decision and question ids took any number of them."""
        repo = self.make_repo_copy()
        sys.path.insert(0, str(TOOLS_DIR))
        try:
            import rk_validate as rv
        finally:
            sys.path.pop(0)
        for prefix, valid in (("A", True), ("ST", True), ("UI2", True), ("ABCDEFGH", True), ("ABCDEFGHI", False),
                              ("REG", False), ("D", False), ("2B", False), ("st", False), ("S_T", False)):
            with self.subTest(prefix=prefix):
                for kind in "DQ":
                    self.assertEqual(rv.parse_decision_id(f"{prefix}-{kind}7"), (prefix, kind, 7) if valid else None)
                registry = repo / "records" / "REGISTRY.md"
                text = registry.read_text(encoding="utf-8")
                registry.write_text(text.replace("| `POD` |", f"| `{prefix}` |") if prefix != "ST" else text, encoding="utf-8")
                self.sums(repo)
                r = self.check(repo)
                self.assertEqual("bad or reserved prefix" not in r.stdout, valid, r.stdout)
                registry.write_text(text, encoding="utf-8")

    def test_reg066_the_validator_prints_the_rule(self):
        r = self.ok(run([sys.executable, "-I", str(TOOLS_DIR / "rk_validate.py"), "grammar"], self.tmp))
        self.assertIn("qid/1", r.stdout)
        rule = json.loads(self.ok(run([sys.executable, "-I", str(TOOLS_DIR / "rk_validate.py"), "grammar", "--json"],
                                      self.tmp)).stdout)
        self.assertEqual(rule["grammar"], "qid/1")
        self.assertIn("REG", rule["reserved_prefixes"])


# ------------------------------------------------------------------------- Stage 8 (REG-037) owner-message index

class TestStage8OwnerMessageIndex(Base):
    """Codex Section 5.1 Stage 8 acceptance tests (RK-045 to RK-050)."""

    def setUp(self):
        super().setUp()
        self.idx = self.tmp / "pf" / "OWNER_MESSAGES.jsonl"
        self.n = 0

    def page(self, msgs, cursor=None, nxt=None, has_more=None, thread="t_1", project="myproj", **extra):
        self.n += 1
        d = {"thread_id": thread, "cursor": cursor, "next_cursor": nxt,
             "has_more": bool(nxt) if has_more is None else has_more, "messages": msgs, **extra}
        if project is not None:
            d["project_id"] = project
        p = self.tmp / f"page_{self.n}.json"
        p.write_text(json.dumps(d), encoding="utf-8")
        return p

    def msg(self, i, body=None, **kw):
        return {"id": f"cmsg_{i:03d}", "created_at": f"2026-12-1{i % 10}T10:00:00Z", "author": "user",
                "body": body if body is not None else f"owner message {i}", **kw}

    def omi(self, *args, env=None):
        return run([sys.executable, "-I", TOOLS_DIR / "owner_message_index.py", "--index", self.idx, *args], self.tmp,
                   env)

    def rows(self):
        return {r["id"]: r for r in (json.loads(x) for x in self.idx.read_text(encoding="utf-8").splitlines() if x)}

    def test_missing_intermediate_capture_pages_produce_incomplete_coverage(self):
        p1 = self.page([self.msg(1)], cursor=None, nxt="c2")
        p3 = self.page([self.msg(3)], cursor="c3", nxt=None)
        r = self.omi("--project", "myproj", p1, p3)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("missing page for cursor c2", r.stdout)
        self.assertIn("1 partial", r.stderr)
        cov = json.loads((self.tmp / "pf" / "OWNER_MESSAGES.coverage.json").read_text(encoding="utf-8"))
        self.assertEqual(cov["threads"]["t_1"]["status"], "partial")
        # a page with no pagination data at all is unknown coverage, never complete
        r = self.omi("--project", "myproj", self.page([self.msg(4)], thread="t_2", has_more=None, nxt=None,
                                                       cursor=None))
        self.assertEqual(r.returncode, 3)
        bare = self.tmp / "bare.json"
        bare.write_text(json.dumps({"thread_id": "t_3", "project_id": "myproj", "messages": [self.msg(5)]}),
                        encoding="utf-8")
        r = self.omi("--project", "myproj", bare)
        self.assertEqual(r.returncode, 3)
        self.assertIn("thread t_3: UNKNOWN", r.stdout)
        # the missing page arrives: t_1 closes, but t_3 (and nothing else) stays open
        p2 = self.page([self.msg(2)], cursor="c2", nxt="c3")
        r = self.omi("--project", "myproj", p2)
        self.assertIn("thread t_1: COMPLETE", r.stdout)
        self.assertEqual(r.returncode, 3)

    def test_complete_chain_exits_zero_and_truncated_messages_still_exit_3(self):
        p1 = self.page([self.msg(1)], nxt="c2")
        p2 = self.page([self.msg(2)], cursor="c2")
        r = self.omi("--project", "myproj", p1, p2)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.omi("--verify").returncode, 0)
        # cut marker, and source-provided completeness metadata without any marker (RK-050)
        for m in (self.msg(3, body="Approve [... +8921 bytes truncated — re-fetch with full_bodies=true]"),
                  self.msg(4, body="Approve option", truncated=True),
                  self.msg(5, body="Short", body_length=9000)):
            r = self.omi("--project", "myproj", self.page([m], thread="t_" + m["id"]))
            self.assertEqual(r.returncode, 3, m)
            self.assertIn("truncated message bodies remain", r.stderr)
            self.assertTrue(self.rows()[m["id"]]["truncated"])

    def test_full_body_replacement_preserves_prior_identity(self):
        cut = self.msg(7, body="Approve option A [... +8921 bytes truncated]")
        self.assertEqual(self.omi("--project", "myproj", self.page([cut])).returncode, 3)
        old_sha = self.rows()["cmsg_007"]["body_sha256"]
        full = self.msg(7, body="Approve option A in full.")
        r = self.omi("--project", "myproj", self.page([full]))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        row = self.rows()["cmsg_007"]
        self.assertEqual((row["id"], row["created_at"], row["thread_id"]), ("cmsg_007", cut["created_at"], "t_1"))
        self.assertEqual(row["prev_sha256"], old_sha)
        self.assertEqual(row["revisions"][-1]["body_sha256"], old_sha)
        self.assertEqual(row["revisions"][-1]["reason"], "truncated body completed")
        self.assertFalse(row["truncated"])
        # a cut copy arriving later never replaces the full body
        self.assertEqual(self.omi("--project", "myproj", self.page([cut])).returncode, 0)
        self.assertEqual(self.rows()["cmsg_007"]["body"], "Approve option A in full.")

    def test_corrections_preserve_revision_history(self):
        self.omi("--project", "myproj", self.page([self.msg(8, body="Budget is 10k")]))
        r = self.omi("--project", "myproj", self.page([self.msg(8, body="Budget is 12k")]))
        self.assertEqual(r.returncode, 0)
        self.assertIn("REVISION cmsg_008", r.stdout)
        self.omi("--project", "myproj", self.page([self.msg(8, body="Budget is 15k")]))
        row = self.rows()["cmsg_008"]
        self.assertEqual(row["body"], "Budget is 15k")
        self.assertEqual([x["body"] for x in row["revisions"]], ["Budget is 10k", "Budget is 12k"])
        self.assertEqual({x["reason"] for x in row["revisions"]}, {"edited"})
        self.assertEqual(len(self.rows()), 1)

    def test_foreign_or_ambiguous_project_data_requires_explicit_resolution(self):
        self.assertEqual(self.omi("--project", "myproj", self.page([self.msg(1)])).returncode, 0)
        ptr = (self.tmp / "pf" / "OWNER_MESSAGES.current.json").read_bytes()
        foreign = self.page([self.msg(2)], thread="t_other", project="someone-else")
        unnamed = self.page([self.msg(3)], thread="t_unnamed", project=None)
        for pg, word in ((foreign, "foreign"), (unnamed, "names no project")):
            r = self.omi("--project", "myproj", pg)
            self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
            self.assertIn(word, r.stderr)
            self.assertEqual((self.tmp / "pf" / "OWNER_MESSAGES.current.json").read_bytes(), ptr, "published anyway")
            self.assertNotIn("cmsg_002", self.rows())
        r = self.omi("--project", "myproj", foreign, unnamed, "--exclude-thread", "t_other", "--resolve",
                     "t_unnamed=myproj")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(sorted(self.rows()), ["cmsg_001", "cmsg_003"])
        self.assertEqual(self.rows()["cmsg_003"]["project"], "myproj")
        self.assertEqual(self.omi("--project", "other", self.page([self.msg(4)], project="other")).returncode, 2)

    def test_interrupted_import_retains_the_previous_valid_generation(self):
        self.assertEqual(self.omi("--project", "myproj", self.page([self.msg(1)])).returncode, 0)
        ptr_path = self.tmp / "pf" / "OWNER_MESSAGES.current.json"
        ptr = ptr_path.read_bytes()
        r = self.omi("--project", "myproj", self.page([self.msg(2)]), env={"RK_OMI_INTERRUPT_BEFORE_PUBLISH": "1"})
        self.assertEqual(r.returncode, 9)
        self.assertEqual(ptr_path.read_bytes(), ptr)
        v = self.omi("--verify")
        self.assertEqual(v.returncode, 0, v.stdout + v.stderr)
        self.assertIn("1 message(s)", v.stdout)
        self.assertEqual(sorted(self.rows()), ["cmsg_001"])
        # the next run publishes over the interrupted one; old generations are pruned to a bounded number
        for i in range(2, 9):
            self.assertEqual(self.omi("--project", "myproj", self.page([self.msg(i)])).returncode, 0)
        gens = [d for d in (self.tmp / "pf" / "OWNER_MESSAGES.generations").iterdir()]
        self.assertLessEqual(len(gens), 5)
        # tampering with the current generation is detected
        cur = json.loads(ptr_path.read_text(encoding="utf-8"))["generation"]
        f = self.tmp / "pf" / "OWNER_MESSAGES.generations" / cur / "index.jsonl"
        f.write_text(f.read_text(encoding="utf-8").replace("owner message 2", "owner message X"), encoding="utf-8")
        v = self.omi("--verify")
        self.assertEqual(v.returncode, 3)
        self.assertIn("does not match its manifest", v.stderr)

    def test_failed_input_makes_the_import_incomplete(self):
        bad = self.tmp / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        r = self.omi("--project", "myproj", self.page([self.msg(1)]), bad)
        self.assertEqual(r.returncode, 3)
        self.assertIn(f"INPUT {bad}: FAILED", r.stdout)
        self.assertIn("1 input(s) failed", r.stderr)

    def generation_manifest(self):
        cur = json.loads((self.tmp / "pf" / "OWNER_MESSAGES.current.json").read_text(encoding="utf-8"))
        gdir = self.tmp / "pf" / "OWNER_MESSAGES.generations" / cur["generation"]
        return json.loads((gdir / "MANIFEST.json").read_text(encoding="utf-8"))

    def test_reg042_failed_input_status_is_persisted_and_never_certified_complete(self):
        missing = self.tmp / "never-saved.json"
        r = self.omi("--project", "myproj", self.page([self.msg(1)]), missing)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        status = self.generation_manifest()["status"]
        self.assertFalse(status["coverage_complete"])
        self.assertEqual([f["path"] for f in status["failed_inputs"]], [str(missing)])
        v = self.omi("--verify")
        self.assertEqual(v.returncode, 3, v.stdout + v.stderr)
        self.assertIn(f"FAILED INPUT {missing}", v.stdout)
        # a later run that does not read it again stays incomplete
        r = self.omi("--project", "myproj", self.page([self.msg(2)], thread="t_2"))
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("1 input(s) failed", r.stderr)
        self.assertEqual(self.omi("--verify").returncode, 3)
        # reading it successfully clears it
        missing.write_text(json.dumps({"thread_id": "t_3", "project_id": "myproj", "cursor": None,
                                       "next_cursor": None, "has_more": False, "messages": [self.msg(3)]}),
                           encoding="utf-8")
        r = self.omi("--project", "myproj", missing)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(self.generation_manifest()["status"]["coverage_complete"])
        self.assertEqual(self.omi("--verify").returncode, 0)
        # an input that is given up on is cleared only explicitly, and the run says so
        gone = self.tmp / "deleted.json"
        self.assertEqual(self.omi("--project", "myproj", gone).returncode, 3)
        r = self.omi("--project", "myproj", self.page([self.msg(4)], thread="t_4"), "--forget-failed", str(gone))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"FORGOTTEN failed input {gone}", r.stdout)

    def test_reg042_message_provenance_must_match_its_page(self):
        self.assertEqual(self.omi("--project", "myproj", self.page([self.msg(1)])).returncode, 0)
        ptr = (self.tmp / "pf" / "OWNER_MESSAGES.current.json").read_bytes()
        for bad, word in ((self.msg(2, thread_id="t_9"), "thread t_9"),
                          (self.msg(3, project_id="someone-else"), "project someone-else"),
                          (self.msg(4, project="someone-else"), "project someone-else")):
            r = self.omi("--project", "myproj", self.page([self.msg(5), bad]))
            self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
            self.assertIn("contradicts its page", r.stderr)
            self.assertIn(word, r.stderr)
            self.assertEqual((self.tmp / "pf" / "OWNER_MESSAGES.current.json").read_bytes(), ptr, "published anyway")
            self.assertNotIn(bad["id"], self.rows())
            self.assertNotIn("cmsg_005", self.rows())
        # provenance on the message that agrees with its page is fine
        r = self.omi("--project", "myproj", self.page([self.msg(6, thread_id="t_1", project_id="myproj")]))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("cmsg_006", self.rows())

    def test_reg050_a_reused_message_id_never_moves_to_another_thread_or_project(self):
        # Codex B1 re-check: an id already indexed under one thread or project is never updated from another;
        # the run stops with exit 4 and publishes nothing, so a reused id cannot reach another workstream.
        self.assertEqual(self.omi("--project", "myproj", self.page([self.msg(1)], thread="t_1")).returncode, 0)
        ptr_path = self.tmp / "pf" / "OWNER_MESSAGES.current.json"
        ptr = ptr_path.read_bytes()
        r = self.omi("--project", "myproj", self.page([self.msg(2), self.msg(1, body="another thread's text")],
                                                      thread="t_2"))
        self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
        self.assertIn("cmsg_001", r.stderr)
        self.assertIn("thread t_1", r.stderr)
        self.assertEqual(ptr_path.read_bytes(), ptr, "published anyway")
        rows = self.rows()
        self.assertEqual((rows["cmsg_001"]["thread_id"], rows["cmsg_001"]["body"]), ("t_1", "owner message 1"))
        self.assertNotIn("cmsg_002", rows)
        # the same id on two threads of one import is refused as well
        r = self.omi("--project", "myproj", self.page([self.msg(7)], thread="t_3"),
                     self.page([self.msg(7, body="other text")], thread="t_4"))
        self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
        self.assertIn("cmsg_007", r.stderr)
        self.assertEqual(ptr_path.read_bytes(), ptr, "published anyway")
        self.assertNotIn("cmsg_007", self.rows())
        # an edit arriving on the message's own thread is still a revision
        r = self.omi("--project", "myproj", self.page([self.msg(1, body="edited by the owner")], thread="t_1"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("REVISION cmsg_001", r.stdout)
        self.assertEqual(self.rows()["cmsg_001"]["body"], "edited by the owner")
        # a 1.0.2 flat index: a row bound to another project is refused; a row with no known thread is adopted
        legacy = self.tmp / "pf2" / "OWNER_MESSAGES.jsonl"
        legacy.parent.mkdir()
        legacy.write_text(
            json.dumps({"id": "cmsg_008", "created_at": "2026-12-18T10:00:00Z", "where": "project chat",
                        "thread_id": "cmsg_008", "body": "owner message 8", "origin": "old"}) + "\n" +
            json.dumps({"id": "cmsg_009", "created_at": "2026-12-19T10:00:00Z", "where": "thread t_1",
                        "thread_id": "t_1", "project": "someone-else", "body": "owner message 9",
                        "origin": "old"}) + "\n", encoding="utf-8")

        def omi2(*pages):
            return run([sys.executable, "-I", TOOLS_DIR / "owner_message_index.py", "--index", legacy, "--project",
                        "myproj", *pages], self.tmp)
        r = omi2(self.page([self.msg(9)], thread="t_1"))
        self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
        self.assertIn("project someone-else", r.stderr)
        r = omi2(self.page([self.msg(8)], thread="t_1"))
        self.assertNotEqual(r.returncode, 4, r.stdout + r.stderr)
        adopted = {x["id"]: x for x in map(json.loads, legacy.read_text(encoding="utf-8").splitlines())}["cmsg_008"]
        self.assertEqual((adopted["thread_id"], adopted["project"]), ("t_1", "myproj"))

    def test_reg050_every_project_field_on_a_message_or_page_must_agree(self):
        # Codex B1 re-check: project_id, projectId and project are each compared; one agreeing field does not
        # outvote another that names a different project.
        self.assertEqual(self.omi("--project", "myproj", self.page([self.msg(1)])).returncode, 0)
        ptr_path = self.tmp / "pf" / "OWNER_MESSAGES.current.json"
        ptr = ptr_path.read_bytes()
        for bad in (self.msg(2, project_id="myproj", project="someone-else"),
                    self.msg(3, project="myproj", project_id="someone-else"),
                    self.msg(4, project_id="myproj", projectId="someone-else")):
            r = self.omi("--project", "myproj", self.page([self.msg(5), bad]))
            self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
            self.assertIn(bad["id"], r.stderr)
            self.assertIn("someone-else", r.stderr)
            self.assertEqual(ptr_path.read_bytes(), ptr, "published anyway")
            self.assertNotIn(bad["id"], self.rows())
            self.assertNotIn("cmsg_005", self.rows())
        mixed = self.tmp / "page_mixed.json"
        mixed.write_text(json.dumps({"thread_id": "t_1", "project_id": "myproj", "project": "someone-else",
                                     "cursor": None, "next_cursor": None, "has_more": False,
                                     "messages": [self.msg(6)]}), encoding="utf-8")
        r = self.omi("--project", "myproj", mixed)
        self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
        self.assertIn("someone-else", r.stderr)
        self.assertEqual(ptr_path.read_bytes(), ptr, "published anyway")
        # fields that all name this project are fine
        r = self.omi("--project", "myproj", self.page([self.msg(7, project_id="myproj", project="myproj",
                                                                projectId="myproj")]))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("cmsg_007", self.rows())


# ------------------------------------------------------------------------------------------- Stage 4 (REG-018)

class TestStage4PreAsk(Base):
    """Codex Section 5.1 Stage 4 acceptance tests (RK-009 to RK-016, RK-051): ask_once_check.sh / ask_once.py."""

    def setUp(self):
        super().setUp()
        self.repo = self.make_repo_copy()
        self.origin = self.tmp / "origin.git"
        self.ok(run(["git", "clone", "-q", "--bare", self.repo, self.origin], self.tmp))
        self.ok(run(["git", "remote", "add", "origin", self.origin], self.repo))
        self.ok(run(["git", "fetch", "-q", "origin"], self.repo))
        self.pf = self.tmp / "pf"
        (self.pf / "uploads").mkdir(parents=True)

    def ask(self, *terms, env=None, now=NOW):
        e = {"PF_DIR": str(self.pf)}
        for k in ("RK_WORKSTREAM_SCOPE", "RK_SCOPE_ROLE", "INDEX_MAX_AGE_H", "INDEX_MAX_AGE_MIN", "RECORDS_ONLY",
                  "NO_FETCH", "SHOW_LINES"):
            e[k] = ""
        e.update(env or {})
        return run(["bash", "records/tools/ask_once_check.sh", *terms], self.repo, e, now=now)

    def waive_owner(self):
        (self.repo / "records" / "tools" / "sources.conf").write_text(
            "owner none no owner-message capture in this test\n", encoding="utf-8")

    def ledger(self, slug):
        return self.repo / "records" / "workstreams" / slug / "WORK_LEDGER.csv"

    def hits(self, r):
        return [ln for ln in r.stdout.splitlines() if ln.startswith("HIT ")]

    def test_existing_st01_fixture_found(self):
        r = self.ask("ST-01", env={"RECORDS_ONLY": "1"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(any(h.startswith("HIT ST-01  example-store:") and "authoritative" in h for h in self.hits(r)),
                        r.stdout)
        self.assertIn("Seed example-store workstream", r.stdout)
        self.assertIn("COVERAGE: COMPLETE", r.stdout)
        self.assertRegex(r.stdout.splitlines()[0], r"^PRE-ASK CHECK RUN 2026-12-12T15:00Z \| by .* \| terms\(all\)")

    def test_ledger_only_branch_change_and_local_work_found(self):
        self.ok(run(["git", "checkout", "-q", "-b", "pod-ledger"], self.repo))
        self.append(self.ledger("example-podcast"), "POD-09,1,Approve sponsor read for episode 4,Open,Owner,,\n")
        self.ok(run(["git", "commit", "-qam", "ledger only"], self.repo))
        self.ok(run(["git", "push", "-q", "origin", "pod-ledger"], self.repo))
        self.ok(run(["git", "checkout", "-q", "-b", "unpushed", "main"], self.repo))
        self.append(self.ledger("example-store"), "ST-05,1,Confirm sponsor read wording,Open,Owner,,\n")
        self.ok(run(["git", "commit", "-qam", "local only"], self.repo))
        self.ok(run(["git", "checkout", "-q", "main"], self.repo))
        self.append(self.ledger("example-store"), "ST-06,1,Sponsor read draft for review,Open,Owner,,\n")
        r = self.ask("sponsor read", env={"RECORDS_ONLY": "1"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        hits = "\n".join(self.hits(r))
        self.assertRegex(hits, r"HIT POD-09  example-podcast: .*\[origin/pod-ledger@\w+ candidate\]")
        self.assertRegex(hits, r"HIT ST-05  example-store: .*\[local unpushed@\w+ \(not pushed\) candidate\]")
        self.assertRegex(hits, r"HIT ST-06  example-store: .*\[WORKTREE \(uncommitted\) candidate\]")
        self.assertIn("every record hit is on a candidate copy", r.stdout)
        # a branch that changes nothing searched is not listed as a copy
        self.ok(run(["git", "checkout", "-q", "-b", "docs-only"], self.repo))
        (self.repo / "NOTES.md").write_text("unrelated\n", encoding="utf-8")
        self.ok(run(["git", "add", "NOTES.md"], self.repo))
        self.ok(run(["git", "commit", "-qm", "docs"], self.repo))
        self.ok(run(["git", "checkout", "-q", "main"], self.repo))
        self.assertNotIn("docs-only", self.ask("sponsor read", env={"RECORDS_ONLY": "1"}).stdout)

    def test_missing_required_sources_produce_incomplete_coverage(self):
        shutil.rmtree(self.pf)
        r = self.ask("zebra crossing")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("pf       MISSING", r.stdout)
        self.assertIn("owner    MISSING", r.stdout)
        self.assertIn("This is not \"no record\"", r.stdout)
        self.assertIn("COVERAGE: INCOMPLETE", r.stdout)
        self.assertNotIn("NO RECORD FOUND", r.stdout)
        # records that could not be refreshed are stale, never verified
        (self.repo / ".git" / "rk_last_full_fetch").unlink()
        r = self.ask("zebra crossing", env={"RECORDS_ONLY": "1", "NO_FETCH": "1"})
        self.assertEqual(r.returncode, 3, r.stdout)
        self.assertIn("records  STALE", r.stdout)
        # a waiver with a reason is explicit coverage, not a silent skip
        (self.repo / "records" / "tools" / "sources.conf").write_text(
            "project_files none no project files in this repository\nuploads none no uploads\n"
            "owner none owner answers live in DECISION_LOG.md only\n", encoding="utf-8")
        r = self.ask("zebra crossing")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("pf       WAIVED     no project files in this repository", r.stdout)
        self.assertIn("COVERAGE: COMPLETE", r.stdout)

    def test_known_review_inside_the_date_window_appears(self):
        self.append(self.ledger("example-store"),
                    "ST-07,1,Security review of checkout flow,Done,Owner,,2026-12-05T10:00Z\n"
                    "ST-08,1,Security review of payments,Done,Owner,,2026-11-01T10:00Z\n")
        self.commit(self.repo, "reviews")
        self.ok(run(["git", "fetch", "-q", "origin"], self.repo))
        self.ok(run(["git", "push", "-q", "origin", "main"], self.repo))
        r = self.ask("security review", "--since", "2026-12-01", "--until", "2026-12-12", env={"RECORDS_ONLY": "1"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        ids = [h.split()[1] for h in self.hits(r)]
        self.assertIn("ST-07", ids)
        self.assertNotIn("ST-08", ids)
        self.assertIn("| window 2026-12-01..2026-12-12", r.stdout)
        self.assertEqual(self.ask("x", "--since", "2026-02-30", env={"RECORDS_ONLY": "1"}).returncode, 2)

    def test_negative_answer_includes_source_coverage_and_near_matches(self):
        self.append(self.ledger("example-store"),
                    "ST-07,1,Security review of checkout flow,Done,Owner,,2026-12-05T10:00Z\n"
                    "ST-08,1,Security audit of payments,Done,Owner,,2026-11-01T10:00Z\n")
        self.commit(self.repo, "reviews")
        self.ok(run(["git", "push", "-q", "origin", "main"], self.repo))
        r = self.ask("review|audit", "payments", "--since", "2026-12-01", env={"RECORDS_ONLY": "1"})
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(self.hits(r), [])
        self.assertIn("NO RECORD FOUND", r.stdout)
        self.assertIn("COVERAGE\n  records  VERIFIED", r.stdout)
        self.assertRegex(r.stdout, r"NEAR-MATCH example-store: ST-08 .*outside the date window \(2026-11-01\)")
        self.assertRegex(r.stdout, r"NEAR-MATCH example-store: ST-07 .*matched review\|audit; missing payments")
        self.assertIn("Near-matches: 2.", r.stdout)

    def test_authorized_workstream_search_returns_no_unrelated_private_content(self):
        self.waive_owner()
        self.append(self.ledger("example-podcast"), "POD-09,1,Sponsor ACME pays 4000 per read,Open,Owner,,\n")
        self.append(self.ledger("example-store"), "ST-05,1,Store banner refresh,Open,Owner,,\n")
        self.commit(self.repo, "rows")
        self.ok(run(["git", "push", "-q", "origin", "main"], self.repo))
        (self.pf / "workstreams" / "example-podcast").mkdir(parents=True)
        (self.pf / "workstreams" / "example-podcast" / "rates.txt").write_text("ACME rate card\n", encoding="utf-8")
        (self.pf / "workstreams" / "example-store").mkdir(parents=True)
        (self.pf / "workstreams" / "example-store" / "brief.txt").write_text("banner brief\n", encoding="utf-8")
        for env in ({"RK_WORKSTREAM_SCOPE": "example-store"}, {}):
            args = ("ACME",) if env else ("--workstream", "example-store", "ACME")
            r = self.ask(*args, env=env)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            # only the RUN and result lines may repeat the searched term itself
            body = "\n".join(ln for ln in r.stdout.splitlines()
                             if not ln.startswith(("PRE-ASK CHECK RUN", "NO RECORD FOUND for: ACME ")))
            for leak in ("ACME", "POD-", "4000", "rates.txt", "example-podcast"):
                self.assertNotIn(leak, body, leak)
            self.assertIn("scope: example-store", r.stdout)
            self.assertIn("searched 1", r.stdout)
        self.assertEqual(self.ask("--workstream", "example-store", "banner").returncode, 0)
        r = self.ask("ACME", env={"RK_SCOPE_ROLE": "coordinator"})
        self.assertEqual(r.returncode, 0)
        self.assertIn("HIT POD-09  example-podcast:", r.stdout)
        self.assertIn("HIT PF:workstreams/example-podcast/rates.txt:1", r.stdout)

    def test_phrases_alternatives_and_subject_aliases(self):
        self.append(self.ledger("example-store"), "ST-05,1,Read the sponsor terms,Open,Owner,,\n"
                                                  "ST-06,1,Refund policy wording,Open,Owner,,\n")
        self.commit(self.repo, "rows")
        self.ok(run(["git", "push", "-q", "origin", "main"], self.repo))
        r = self.ask("sponsor read", env={"RECORDS_ONLY": "1"})
        self.assertEqual(r.returncode, 1, r.stdout)  # a phrase is not two loose words
        self.assertRegex(self.ask("sponsor", "read", env={"RECORDS_ONLY": "1"}).stdout, r"HIT ST-05 ")
        self.assertEqual(self.ask("returns", env={"RECORDS_ONLY": "1"}).returncode, 1)
        (self.repo / "records" / "SEARCH_ALIASES.tsv").write_text("# subject\taliases\nreturns\trefund|money back\n",
                                                                  encoding="utf-8")
        r = self.ask("returns", env={"RECORDS_ONLY": "1"})
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("returns (aliases: refund, money back)", r.stdout)
        r = self.ask("--any", "zebra", "refund policy", env={"RECORDS_ONLY": "1"})
        self.assertRegex(r.stdout, r"HIT ST-06 ")

    def build_owner_index(self, pages, project="myproj", clock=None, extra=()):
        out = []
        for i, d in enumerate(pages):
            p = self.tmp / f"owner_page_{i}.json"
            p.write_text(json.dumps(dict(d, project_id=project)), encoding="utf-8")
            out.append(p)
        idx = self.pf / "evidence" / "owner-messages" / "OWNER_MESSAGES.jsonl"
        return run([sys.executable, "-I", TOOLS_DIR / "owner_message_index.py", "--index", idx, "--project", project,
                    *out, *extra], self.tmp, now=clock)

    def owner_clock(self, minutes, base=None):
        import datetime as _dt
        base = base or _dt.datetime.now(_dt.timezone.utc)
        return (base + _dt.timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%MZ")

    def owner_page(self, thread, mid, body):
        return {"thread_id": thread, "cursor": None, "next_cursor": None, "has_more": False,
                "messages": [{"id": mid, "created_at": "2026-12-10T10:00:00Z", "author": "user", "body": body}]}

    def test_reg042_owner_freshness_is_per_thread(self):
        import datetime as _dt
        base = _dt.datetime.now(_dt.timezone.utc)
        at = lambda minutes: self.owner_clock(minutes, base)
        a, b = self.owner_page("t_a", "cmsg_00a", "thread a"), self.owner_page("t_b", "cmsg_00b", "thread b")
        self.assertEqual(self.build_owner_index([b], clock=at(-24 * 60)).returncode, 0)
        self.assertEqual(self.build_owner_index([a], clock=at(0)).returncode, 0)
        # refreshing thread a must not make the day-old thread b look fresh
        r = self.ask("zebra", env={"RK_SCOPE_ROLE": "coordinator"}, now=at(5))
        self.assertEqual(r.returncode, 3, r.stdout)
        stale = [ln for ln in r.stdout.splitlines() if ln.startswith("  owner    STALE")]
        self.assertEqual(len(stale), 1, r.stdout)
        self.assertIn("t_b", stale[0])
        self.assertNotIn("t_a", stale[0])
        self.assertIn("COVERAGE: INCOMPLETE", r.stdout)
        # capturing b again makes both fresh
        self.assertEqual(self.build_owner_index([b], clock=at(1)).returncode, 0)
        r = self.ask("zebra", env={"RK_SCOPE_ROLE": "coordinator"}, now=at(5))
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("owner    VERIFIED", r.stdout)
        # a bound workstream needs every thread REGISTRY.md lists for it, each one captured
        reg = self.repo / "records" / "REGISTRY.md"
        reg.write_text(reg.read_text(encoding="utf-8").replace(
            "| `example-store` | `ST` | Example Online Store | Template | `TBD (create on launch)` |",
            "| `example-store` | `ST` | Example Online Store | Template | `t_a, t_c` |"), encoding="utf-8")
        r = self.ask("--workstream", "example-store", "zebra", now=at(5))
        self.assertEqual(r.returncode, 3, r.stdout)
        self.assertRegex(r.stdout, r"owner    PARTIAL .*never captured: t_c")

    def test_reg042_import_with_missing_input_then_verify_then_negative_search_is_incomplete(self):
        missing = self.tmp / "owner_page_lost.json"
        r = self.build_owner_index([self.owner_page("t_1", "cmsg_001", "use the blue logo")], extra=(missing,))
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        idx = self.pf / "evidence" / "owner-messages" / "OWNER_MESSAGES.jsonl"
        v = run([sys.executable, "-I", TOOLS_DIR / "owner_message_index.py", "--index", idx, "--verify"], self.tmp,
                now=None)
        self.assertEqual(v.returncode, 3, v.stdout + v.stderr)
        self.assertNotIn("COVERAGE: COMPLETE", v.stdout)
        r = self.ask("zebra", env={"RK_SCOPE_ROLE": "coordinator"}, now=self.owner_clock(5))
        self.assertEqual(r.returncode, 3, r.stdout)
        self.assertRegex(r.stdout, r"owner    PARTIAL .*1 input\(s\) failed")
        self.assertIn("COVERAGE: INCOMPLETE", r.stdout)
        self.assertNotIn("NO RECORD FOUND", r.stdout)

    def test_owner_capture_coverage_is_required_alongside_index_age(self):
        import datetime as _dt
        later = lambda minutes: (_dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(minutes=minutes)).strftime(
            "%Y-%m-%dT%H:%MZ")
        msg = {"id": "cmsg_001", "created_at": "2026-12-10T10:00:00Z", "author": "user", "body": "use the blue logo"}
        complete = {"thread_id": "t_1", "cursor": None, "next_cursor": None, "has_more": False, "messages": [msg]}
        self.assertEqual(self.build_owner_index([complete]).returncode, 0)
        r = self.ask("blue logo", env={"RK_SCOPE_ROLE": "coordinator"}, now=later(5))
        self.assertIn("owner    VERIFIED", r.stdout)
        self.assertIn("HIT MSG 2026-12-10T10:00:00Z", r.stdout)
        r = self.ask("zebra", env={"RK_SCOPE_ROLE": "coordinator"}, now=later(5))
        self.assertEqual(r.returncode, 1, r.stdout)
        # age alone: an old index is stale even though every thread was complete
        r = self.ask("zebra", env={"RK_SCOPE_ROLE": "coordinator"}, now=later(45))
        self.assertEqual(r.returncode, 3, r.stdout)
        self.assertIn("owner    STALE", r.stdout)
        self.assertIn("INDEX_MAX_AGE_MIN=30", r.stdout)
        # INDEX_MAX_AGE_H is migrated, never silently ignored; both names at once is an error
        r = self.ask("zebra", env={"RK_SCOPE_ROLE": "coordinator", "INDEX_MAX_AGE_H": "1"}, now=later(45))
        self.assertIn("MIGRATE INDEX_MAX_AGE_H=1 read as INDEX_MAX_AGE_MIN=60", r.stdout)
        self.assertEqual(r.returncode, 1, r.stdout)
        r = self.ask("zebra", env={"INDEX_MAX_AGE_H": "1", "INDEX_MAX_AGE_MIN": "30"})
        self.assertEqual(r.returncode, 2)
        # coverage alone: a fresh index with a missing page is partial, whatever its age
        partial = {"thread_id": "t_2", "cursor": None, "next_cursor": "c2", "has_more": True,
                   "messages": [dict(msg, id="cmsg_002", body="other")]}
        self.assertEqual(self.build_owner_index([partial]).returncode, 3)
        r = self.ask("zebra", env={"RK_SCOPE_ROLE": "coordinator"}, now=later(5))
        self.assertEqual(r.returncode, 3, r.stdout)
        self.assertRegex(r.stdout, r"owner    PARTIAL .*1 thread\(s\) partial or unknown \(t_2\)")
        # a bound thread with no thread id in REGISTRY.md cannot claim owner coverage
        r = self.ask("--workstream", "example-store", "zebra", now=later(5))
        self.assertEqual(r.returncode, 3)
        self.assertIn("no thread id for workstream example-store in REGISTRY.md", r.stdout)
        # a tampered generation is unverified, not searched as if valid
        gen = next((self.pf / "evidence" / "owner-messages" / "OWNER_MESSAGES.generations").iterdir())
        cur = json.loads((self.pf / "evidence" / "owner-messages" / "OWNER_MESSAGES.current.json").read_text())
        (self.pf / "evidence" / "owner-messages" / "OWNER_MESSAGES.generations" / cur["generation"] /
         "index.jsonl").write_text("{}\n", encoding="utf-8")
        r = self.ask("zebra", env={"RK_SCOPE_ROLE": "coordinator"}, now=later(5))
        self.assertIn("owner    UNVERIFIED current index generation failed verification", r.stdout)
        self.assertTrue(gen.exists())

    def test_project_file_counts_per_source(self):
        self.waive_owner()
        (self.pf / "drafts").mkdir()
        (self.pf / "drafts" / "plan.md").write_text("launch plan\n", encoding="utf-8")
        (self.pf / "drafts" / "blob.bin").write_bytes(b"\x00\x01\x02binary")
        (self.pf / "drafts" / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)
        r = self.ask("zebra")
        self.assertEqual(r.returncode, 3, r.stdout)
        self.assertIn("pf       PARTIAL    eligible 2, searched 1, skipped 0, failed 0, unsupported 1, media 1",
                      r.stdout)
        self.assertIn("NOT SEARCHED  project file unsupported: drafts/blob.bin (application/octet-stream)", r.stdout)
        (self.pf / "drafts" / "blob.bin").unlink()
        r = self.ask("launch plan")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("HIT PF:drafts/plan.md:1", r.stdout)
        self.assertNotIn("launch plan\n", r.stdout.split("\n", 1)[1])  # text only with SHOW_LINES=1
        self.assertIn("NOTE: no decision or ledger entry matched", r.stdout)

    def test_pre_ask_wrapper_is_thin_and_portable(self):
        body = (TOOLS_DIR / "ask_once_check.sh").read_text(encoding="utf-8")
        code = [ln for ln in body.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
        self.assertEqual(code, ['exec python3 -I "$(dirname "$0")/ask_once.py" "$@"'])
        src = (TOOLS_DIR / "ask_once.py").read_text(encoding="utf-8")
        for gnu in (r"date -d", r"stat -c", r"readlink -f", r"\[\"file\"", r"\bawk\b", r"\[\"sed\""):
            self.assertIsNone(re.search(gnu, src), gnu)


# ------------------------------------------------------------------------- the records every test starts from

# The starter's own example records (records/ as shipped, without tools/ and SHA256SUMS), all invented. The tests run
# on these, never on the records of the repository they are in, which are real and change every day (REG-060).
# tests/test_repository.py in the kit's repository keeps them identical to the starter's files.
EXAMPLE_RECORDS = {
    "ARTIFACT_INDEX.tsv": "store\tref\tpath\tsha256\tbytes\tindexed_utc\n",
    "DECISION_LOG.md": """\
# Decision Log

Owner decisions only, newest last. This starter ships with no decisions: add a row only when the owner has actually
decided something. Every row quotes the owner's own words (or the exact decision-card option) in quotation marks in
`Owner Words`, says which in `Approval Type` (`quote` or `card-option`) and names the message or card in `Source`.
`check_records.sh` fails a row that does not. Proposals and assistant advice never enter this table until approved.
Root IDs are `D-nn`; a workstream logs its own decisions as `<PREFIX>-Dnn` in its own `DECISION_LOG.md`.

| ID | Date (UTC) | Approval Type | Owner Words (Verbatim) | Source |
|---|---|---|---|---|

## Open Questions (v1.6 8-Column Ledger)

| QID | Workstream | Asked (UTC) | Question (Exact Wording) | Status | Owner Answer (Verbatim) | Receipt Ref | Remaining |
|---|---|---|---|---|---|---|---|
""",
    "EVIDENCE.csv":
        "ledger_id,workstream,evidence_ref,kind,verified_digest,verified_utc,verification_result,review_note\n",
    "README.md": """\
# Records Directory

**Purpose:** Durable, evidence-backed chat memory, workstream tracking, owner decisions, and two-tier regression ledgers.

## Top-Level Files
- `REGISTRY.md` — Active workstream threads, controlling source baselines, and storage paths.
- `REGRESSIONS.md` — Tier 1 system/coordination regression ledger (mapped to automated tests).
- `WORK_LEDGER.csv` — Master work ledger (enforced by `check_records.sh`).
- `DECISION_LOG.md` — Verbatim owner decisions + open-questions ledger.
- `ARTIFACT_INDEX.tsv` — Tracked record artifacts and SHA-256 hashes.
- `SHA256SUMS` — Integrity manifest refreshed via `records/tools/refresh_sums.sh` (file integrity only; it never acknowledges changed evidence).
- `EVIDENCE.csv` — Evidence identity for root ledger rows (`ledger_id`, `evidence_ref`, `kind`, SHA-256 `verified_digest`, `verified_utc`, `verification_result`: confirmed, changed, pending, unavailable or retired, `review_note`). Each workstream keeps its own. When an item has parts (`[A1]`, `[A2]`), the `review_note` says which of them the evidence shows: `covers: A1,A2`.
- `rk-config.json` — Schema version, minimum validator version and `initialized_utc` (set by `rk_validate.py init`).

## Subdirectories
- `ops/` — `THREE_DAY_CHECK.md` (the check that is due every three days), `CHECK_LOG.md` (its reports), `VARIANCE_LOG.md`.
- `evidence/` — `SCOPE`, `CAPTURE_MANIFEST.csv`.
- `workstreams/<slug>/` — One isolated folder per workstream (`example-store`, `example-podcast`, etc.), registered with a unique ID prefix in `REGISTRY.md`.
- `tools/` — Deterministic validation (`rk_validate.py` and its wrappers), privacy, indexing, and regression scripts.
""",
    "REGISTRY.md": """\
# Workstream Registry

Single source of truth for active workstream threads. Replace the two example rows below with your real workstreams.
Every row needs a unique `Prefix` (used in that workstream's IDs: `ST-01`, `ST-D01`, `ST-Q1`, `ST-REG-001`) and a folder
holding all seven workstream files. `check_records.sh` fails on a missing file, a duplicate slug or prefix, or a
`records/workstreams/` folder that is not listed here.

| Slug | Prefix | Workstream | Status | Thread ID | Controlling Baseline | Repo Folder | External Media Folder |
|---|---|---|---|---|---|---|---|
| `example-store` | `ST` | Example Online Store | Template | `TBD (create on launch)` | `UNVERIFIED (extract via Template B)` | `records/workstreams/example-store/` | `CloudDrive/Project-Chat-Records/example-store/` |
| `example-podcast` | `POD` | Example Podcast | Template | `TBD (create on launch)` | `UNVERIFIED (extract via Template B)` | `records/workstreams/example-podcast/` | `CloudDrive/Project-Chat-Records/example-podcast/` |
""",
    "REGRESSIONS.md": """\
# System & Coordination Regression Ledger (Tier 1 — Family J)

Your own record-keeping and coordination failures go here, one row each, mapped to the check that now catches them.
This starter ships empty: the kit's own incidents are kept in one canonical register, `plugins/rk-guard/REGRESSIONS.md`
in the rk-guard repository, and are cited here as `rk-guard:REG-NNN` when one of your rows depends on them.
Brand-specific copy/product regressions live in `records/workstreams/<slug>/REGRESSIONS.md` (Tier 2).

`check_records.sh` requires IDs `REG-NNN`, valid dates, and, for any row whose enforcement tier blocks or refuses
(`CI-BLOCKS`, `HOOK-BLOCKS`, `SCRIPT-REFUSES`), a test reference that exists: `path/to/test_file.py::test_name` in this
repository, or `rk-guard:REG-NNN`.

| ID | Date | Incident / What Went Wrong | Rule / Fix | Enforcement Tier | Automated Test / Check |
|---|---|---|---|---|---|
""",
    "WORK_LEDGER.csv": """\
id,phase,item,status,owner,evidence,verified_utc
RK-01,0,Initialize this records repository: run python3 -I records/tools/rk_validate.py init,Open,Owner,,
RK-02,0,Run the 60-second Coordinator go-turn isolation smoke test from the rk-guard README,Open,Owner,,
""",
    "evidence/CAPTURE_MANIFEST.csv":
        "source_id,platform,kind,scope,first_id,last_id,first_utc,last_utc,count,expected_count,truncated,end_has_more,archive_ref,archive_sha256,captured_utc,method,status,gaps\n",
    "evidence/SCOPE": """\
project: your-project-records
boundary: chat-memory-and-workstream-records-only
private_raw_backups: external-cloud-drive-only (never commit raw JSONL transcripts to Git)
""",
    "ops/CHECK_LOG.md": """\
# Scheduled Check Log (Append-Only)

No checks have run yet. Each scheduled check appends one block (inside a ```text fence) in this form, numbering runs
1, 2, 3, ... and naming only IDs that exist in the ledgers and question records:

- `CHECK YYYY-MM-DD HH:MM UTC | run #N | prev: <previous run's date, or none>`
- `SOURCE: records@<branch>:<sha>; open records PRs read: <list or none> | main merged: Y/N`
- `NEW/CHANGED:`, `MIRROR:`, `OPEN: <ledger ids>`, `UNPROVEN: <ids of finished items that --strict names, or none>`,
  `PENDING DECISIONS: <question ids>`, `STALE/RISK:`, `DREAMING:`, `COVERAGE: <the COVERAGE lines, or none>`,
  `VARIANCES:`, `TASK: <id of the scheduled task, BY HAND or NONE>`
- `LINT: rk_validate <version> PASS at <commit>; first check: <codes or none>`
- `RESULT: COMPLETE` (every step ran and the second check passed) or `RESULT: INCOMPLETE` (say what did not)
- `NEXT: YYYY-MM-DD` (three days after this check, in UTC)

The version is in the first line that `check_records.sh` prints, and `git rev-parse --short HEAD` gives the commit. A
report counts as a check only with `RESULT: COMPLETE`, a `LINT:` line that begins as above, and the right `NEXT:` date.

`check_records.sh` validates every block, and it fails when the last report that counts is five days old
([the dates](THREE_DAY_CHECK.md#dates)). A completed run waiting on an unmerged PR branch is reported as pending, not
accepted, for three days at most. The blocks that `main` has stay as they are: a pull request that changes, moves or
removes one fails, and so does one with a new block that was written more than a day after its time. Before
`rk_validate.py init`, no deadline applies.
""",
    "ops/THREE_DAY_CHECK.md": """\
# Three-Day Autonomous Records Check & Dreaming Audit

Scheduled task: NONE (not yet asked)

Put one of these in the place of `NONE (not yet asked)`:

- The id of the Cloud Scheduled Task that starts this check. The validator reads this line and cannot see whether the
  task exists or is switched on, so it says "declared, not verified". When reports stay away, look at the task itself.
- `BY HAND`, when nothing starts the check for you, for instance on a plan without scheduled tasks. Then you ask Claude
  for it, or follow the procedure yourself. The dates below stay the same.
- `NONE (asked YYYY-MM-DD)`, when you have asked the owner. This lasts for 3 days, until the answer is there.

A placeholder such as `TBD`, `yes` or `paused` counts as `NONE`.

## Dates

- A check is due three days after the last accepted one, and overdue five days after it (days in UTC). From then on
  `check_records.sh` fails until a new report is accepted. So up to five days can lie between two accepted checks.
- The clocks start with `python3 -I records/tools/rk_validate.py init`. Within 3 days after it, the line above needs an
  answer and the first check has to run; one day later `check_records.sh` fails. Before that, no deadline applies.
- A report counts when it is merged and has the form that [CHECK_LOG.md](CHECK_LOG.md) asks for. While a complete report
  waits in an open pull request, `check_records.sh` only warns, until three days after its check. More reports that wait
  behind it add nothing, so merge them in time.

## Procedure

- **Repository:** `your-org/your-project-records` (Branch Protection enabled on `main`). Without GitHub, leave out `git fetch`, `--compare-base origin/main` and the pull request.
- **Schedule:** Daily at `09:07` local time (avoids top-of-hour jitter). On most days no check is due, and the run ends with step 1.
- **Safety:** Read-only toward production systems, live websites and external services: it inspects them and changes nothing there. Its only writes are to this records repository, and only on a `claude/` branch: the `CHECK_LOG.md` entry, any report it writes, and `SHA256SUMS`, proposed through a pull request. It stops at "ready" (PR opened) and never merges or publishes without explicit owner approval.

1. **Is a check due?** Run `git fetch --prune origin`, then `python3 -I records/tools/rk_validate.py due`. When it says `SKIP`, stop here and write nothing: the last complete check is less than 66 hours old, on `main` or in an open pull request. A check that was not complete is repeated the next day.
2. **Branch:** When a report waits in an open pull request, go on in its branch and merge `origin/main` into it. Otherwise start a new `claude/` branch from `origin/main`.
3. **First Check:** Run `bash records/tools/check_records.sh` (with `CHECK_BRANCHES=1`), `python3 -I records/tools/privacy_check.py` and `python3 -I records/tools/tests/test_starter_tools.py`. Note the code of every `ERROR` and `WARN`, and the `COVERAGE` lines. An overdue log is an error at this point, and step 5 ends it: go on.
4. **Offline Dreaming Audit (Memory Consolidation):**
   - Find the finished items without proof: run `python3 -I records/tools/rk_validate.py check --strict`, before it `git fetch --unshallow` when `git rev-parse --is-shallow-repository` says `true`. It fails for each `Done` item whose evidence it cannot look up itself, such as a web page (`DONE_NOT_PROVEN`). Write their ids on the report's line `UNPROVEN:`, so that somebody looks at the source. They do not make this check fail.
   - Scan `records/workstreams/*/STATE.md` (flag any `STATE.md` exceeding `2 KB` for pruning).
   - Flag stale `Open` ledger rows, unanswered `QID`s older than 7 days, or unlogged variances.
   - Check `records/REGRESSIONS.md` and `records/workstreams/*/REGRESSIONS.md` for duplicate or unverified rules.
5. **Report:** Append a report to `records/ops/CHECK_LOG.md` in the form that the file asks for, worded as it will read when step 6 passes. It has the time at which this run began, in UTC, and the findings of step 3. Leave every older report as it is, and write none for a day that was missed.
6. **Second Check:** Run `bash records/tools/refresh_sums.sh`, then `bash records/tools/check_records.sh --compare-base origin/main`. The report keeps `RESULT: COMPLETE` only when this ends with `PASS` and every step before it ran. Otherwise change it to `RESULT: INCOMPLETE`, write `FAIL` and the codes into its `LINT:` line, say what did not run, and refresh the sums again.
7. **Pull Request:** Commit on the `claude/` branch and open a pull request, or push to the one from step 2. rk-guard refuses the commit while the records fail, for instance when the log is overdue and this check is not complete. Then no report is saved, so tell the owner what failed.
8. **External Mirror (<=3 MB files only):** Optionally mirror changed `records/` reports/CSVs to `CloudDrive/Project-Chat-Records/_backups/checks/YYYY-MM-DD/`; never delete or overwrite; list files >3 MB as GitHub-only.
""",
    "ops/VARIANCE_LOG.md": """\
# Variance Log (Append-Only HALT & Exception Record)

Status moves `Open` -> `Mitigated` -> `Closed`. Never delete rows.

| ID | UTC | Trigger | Item | Evidence | Impact | Proposed fix | Status |
|---|---|---|---|---|---|---|---|
""",
    "rk-config.json": """\
{
  "schema_version": 1,
  "min_validator_version": "1.0.5",
  "initialized_utc": null
}
""",
    "workstreams/example-podcast/DECISION_LOG.md": """\
# Example Podcast — Decision Log

Use workstream-prefixed IDs (`POD-D01`, `POD-D02`, ...). Quote the owner's own words verbatim, in quotation marks, and set `Approval Type` to `quote` or `card-option`.

| ID | Date (UTC) | Approval Type | Owner Words (Verbatim) | Source |
|---|---|---|---|---|
""",
    "workstreams/example-podcast/EVIDENCE.csv":
        "ledger_id,workstream,evidence_ref,kind,verified_digest,verified_utc,verification_result,review_note\n",
    "workstreams/example-podcast/EXTERNAL_HASHES.tsv": "path_or_drive_ref\tsha256\tbytes\tnotes\n",
    "workstreams/example-podcast/QUESTION_ROUTING.csv": "QID,Version,Question,Status,OwnerAnswer,ReceiptRef,Updated\n",
    "workstreams/example-podcast/REGRESSIONS.md": """\
# Example Podcast — Tier 2 Regression Ledger

Append one row whenever a mistake, correction, or draft-vs-final edit teaches a permanent rule for `example-podcast`.

| ID | Date | Rule (Never Repeat) | Verification Check |
|---|---|---|---|
| POD-REG-001 | 2026-12-10 | Never silently promote an unapproved candidate episode script as controlling | Verify controlling script version ID in STATE.md before edits |
""",
    "workstreams/example-podcast/STATE.md": """\
# Example Podcast — Current State (<=2 KB)

- **Workstream:** `example-podcast`
- **Status:** Template initialized (awaiting owner handoff packet)
- **Controlling Baseline:** `UNVERIFIED` (separate approved baselines from unpromoted candidates)
- **Open Questions:** `0`

## Next Authorized Step
1. Ingest workstream handoff packet and seed `DECISION_LOG.md`, `REGRESSIONS.md`, and `QUESTION_ROUTING.csv`.

## DONE
""",
    "workstreams/example-podcast/WORK_LEDGER.csv": """\
id,phase,item,status,owner,evidence,verified_utc
POD-01,0,Seed example-podcast workstream from owner handoff packet,Open,Owner,,
""",
    "workstreams/example-store/DECISION_LOG.md": """\
# Example Store — Decision Log

Use workstream-prefixed IDs (`ST-D01`, `ST-D02`, ...). Quote the owner's own words verbatim, in quotation marks, and set `Approval Type` to `quote` or `card-option`.

| ID | Date (UTC) | Approval Type | Owner Words (Verbatim) | Source |
|---|---|---|---|---|
""",
    "workstreams/example-store/EVIDENCE.csv":
        "ledger_id,workstream,evidence_ref,kind,verified_digest,verified_utc,verification_result,review_note\n",
    "workstreams/example-store/EXTERNAL_HASHES.tsv": "path_or_drive_ref\tsha256\tbytes\tnotes\n",
    "workstreams/example-store/QUESTION_ROUTING.csv": "QID,Version,Question,Status,OwnerAnswer,ReceiptRef,Updated\n",
    "workstreams/example-store/REGRESSIONS.md": """\
# Example Store — Tier 2 Regression Ledger

Append one row whenever a mistake, correction, or draft-vs-final edit teaches a permanent rule for `example-store`.

| ID | Date | Rule (Never Repeat) | Verification Check |
|---|---|---|---|
| ST-REG-001 | 2026-12-10 | Never claim an included service is 'free' in marketing copy | Search draft copy for 'free' before publishing |
""",
    "workstreams/example-store/STATE.md": """\
# Example Store — Current State (<=2 KB)

- **Workstream:** `example-store`
- **Status:** Template initialized (awaiting owner handoff packet)
- **Controlling Baseline:** `UNVERIFIED` (separate approved baselines from unpromoted candidates)
- **Open Questions:** `0`

## Next Authorized Step
1. Ingest workstream handoff packet and seed `DECISION_LOG.md`, `REGRESSIONS.md`, and `QUESTION_ROUTING.csv`.

## DONE
""",
    "workstreams/example-store/WORK_LEDGER.csv": """\
id,phase,item,status,owner,evidence,verified_utc
ST-01,0,Seed example-store workstream from owner handoff packet,Open,Owner,,
""",
}


if __name__ == "__main__":
    unittest.main(verbosity=2)
