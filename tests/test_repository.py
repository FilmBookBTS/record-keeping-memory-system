#!/usr/bin/env python3
"""Repository-level tests: checks that span more than one distributable component (Codex RK-066).

The plugin suite (plugins/rk-guard/tests/) and the starter suite (starter-template/records/tools/tests/) each need
only their own folder, so they pass from their standalone ZIPs. Everything that compares components with each
other, or the documentation with the code, lives here:

  - the three skills are identical in the plugin and the chat edition, and both carry the REG-016 rule;
  - the validator shipped in the plugin and in the starter are byte-identical;
  - every regression row in plugins/rk-guard/REGRESSIONS.md names a test that exists;
  - one version, 1.0.3, everywhere a version is stated;
  - docs/COMPATIBILITY.md matches the hook's host matrix (RK-040);
  - the README graphics, the walkthrough page and the demo session build with no docs/archive/ (RK-060);
  - docs/examples/test-results-candidate.json lists exactly the tests that exist, all passing (RK-075), and the
    published record, docs/examples/test-results-1.0.3.json, never changes (REG-056);
  - a records repository made from the starter passes the starter's own checks once it is in use (REG-060).

Standard library only. Run from anywhere: python3 -I tests/test_repository.py
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = "1.0.3"
PUBLISHED = "docs/examples/test-results-1.0.3.json"
CANDIDATE = "docs/examples/test-results-candidate.json"
# The record as published with release 1.0.3 (tag v1.0.3). Written out here, not read from the tool it checks.
PUBLISHED_SHA256 = "cf8231300beb928ab6f2a06a357efdbc8726f19b7d2bb7f192396d8c75455c8b"
SKILLS = ("record-keeping", "verify-facts", "roast")


def run(*cmd, cwd=ROOT, env=None, timeout=600):
    return subprocess.run(list(cmd), cwd=str(cwd), capture_output=True, text=True, env=env, timeout=timeout)


class TestCrossEditionParity(unittest.TestCase):
    def test_reg016_negative_answer_rule_in_both_skills(self):
        for path in (ROOT / "plugins/rk-guard/skills/record-keeping/SKILL.md",
                     ROOT / "chat-edition/record-keeping/SKILL.md"):
            text = path.read_text(encoding="utf-8")
            self.assertIn("near-match", text, path)
            self.assertIn("date window", text, path)

    def test_reg055_live_state_rule_in_both_skills(self):
        for path in (ROOT / "plugins/rk-guard/skills/record-keeping/SKILL.md",
                     ROOT / "chat-edition/record-keeping/SKILL.md"):
            text = path.read_text(encoding="utf-8")
            self.assertIn("Live state beats records", text, path)
            self.assertIn("one-way actions", text, path)

    def test_reg080_the_skill_works_without_a_records_repository(self):
        text = (ROOT / "chat-edition/record-keeping/SKILL.md").read_text(encoding="utf-8")
        route, chat = text.index("## 0. Find the records first"), text.index("## 4. One-File Records")
        self.assertLess(route, text.index("## 1. Boot & Recovery"), "the routing table comes before any repository rule")
        self.assertIn("RECORDS.md", text[route:text.index("## 1. Boot & Recovery")])
        one_file = text[chat:]
        for needed in ("SOURCE: RECORDS.md", "Not saved yet. Put this in RECORDS.md:", "Saved to RECORDS.md",
                       "owner's exact words", "not checked yet", "each part was checked", "## Status", "## Decisions", "## Open questions"):
            self.assertIn(needed, one_file)
        for absent in ("records/tools/", "Standing Records Thread", "workstreams/<slug>"):
            self.assertNotIn(absent, one_file, "the one-file section must not send a chat user to a repository")

    def test_reg080_skill_frontmatter_is_accepted_by_claude_ai(self):
        for name in SKILLS:
            text = (ROOT / "chat-edition" / name / "SKILL.md").read_text(encoding="utf-8")
            front = text.split("---\n")[1]
            desc = re.search(r"^description: (.+)$", front, re.M).group(1)
            self.assertEqual(re.search(r"^name: (.+)$", front, re.M).group(1), name)
            self.assertLessEqual(len(desc), 1024, name)
            self.assertNotRegex(desc, r"[<>]", name)
        self.assertNotIn("08_MINIMAL", (ROOT / "chat-edition/record-keeping/SKILL.md").read_text(encoding="utf-8"))

    def test_reg081_skills_use_only_the_fields_of_the_agent_skills_format(self):
        allowed = {"name", "description", "license", "allowed-tools", "metadata", "compatibility"}
        for name in SKILLS:
            front = (ROOT / "chat-edition" / name / "SKILL.md").read_text(encoding="utf-8").split("---\n")[1]
            self.assertLessEqual(set(re.findall(r"^([\w-]+):", front, re.M)), allowed, name)

    def test_reg081_each_skill_has_a_zip_that_is_ready_to_upload(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "dist"
            r = run(sys.executable, "-I", "tools/build_release.py", "--out", str(out))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            sums = (out / "SHA256SUMS").read_text(encoding="utf-8")
            for name in SKILLS:
                zname = f"skill-{name}.zip"
                self.assertIn(zname, sums)
                with zipfile.ZipFile(out / zname) as z:
                    self.assertEqual(sorted(z.namelist()), [f"{name}/LICENSE", f"{name}/SKILL.md"])
                    self.assertEqual(z.read(f"{name}/SKILL.md"), (ROOT / "chat-edition" / name / "SKILL.md").read_bytes())

    def test_reg082_download_links_name_files_the_release_build_writes(self):
        """GitHub serves releases/latest/download/<file>, so a page can link to the newest file only if its name never changes."""
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "dist"
            r = run(sys.executable, "-I", "tools/build_release.py", "--out", str(out))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            built = {p.name for p in out.iterdir()}
        self.assertEqual(built, {"SHA256SUMS", "public-release.zip", "rk-guard.zip", "records-starter.zip",
                                 "chat-edition.zip"} | {f"skill-{name}.zip" for name in SKILLS})
        for rel in ("README.md", "chat-edition/README.md", "docs/INSTALL.md", "docs/index.html"):
            text = (ROOT / rel).read_text(encoding="utf-8")
            linked = re.findall(r"/releases/latest/download/([^\s)\"'<>]+)", text)
            self.assertLessEqual(set(linked), built, rel)
            if rel != "docs/index.html":
                self.assertTrue(linked, f"{rel} links to no download")
            self.assertNotRegex(text, r"(?:rk-guard|records-starter|chat-edition)-\d+\.\d+\.\d+\.zip", rel)

    def test_reg081_chat_edition_readme_links_work_from_its_own_zip(self):
        text = (ROOT / "chat-edition/README.md").read_text(encoding="utf-8")
        for target in re.findall(r"\]\(([^)#]+)\)", text):
            if not target.startswith("https://"):
                self.assertNotIn("..", target)
                self.assertTrue((ROOT / "chat-edition" / target).is_file(), target)

    def test_skills_identical_in_plugin_and_chat_edition(self):
        for name in SKILLS:
            a = (ROOT / "plugins/rk-guard/skills" / name / "SKILL.md").read_bytes()
            b = (ROOT / "chat-edition" / name / "SKILL.md").read_bytes()
            self.assertEqual(a, b, f"{name}: plugin and chat-edition SKILL.md differ")

    def test_shipped_validator_is_the_plugin_validator(self):
        self.assertEqual((ROOT / "plugins/rk-guard/validator/rk_validate.py").read_bytes(),
                         (ROOT / "starter-template/records/tools/rk_validate.py").read_bytes())

    def test_every_regression_row_names_a_real_test(self):
        p = run(sys.executable, "-I", "tools/check_regression_refs.py")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


class TestVersionsAndCompatibility(unittest.TestCase):
    def test_one_version_everywhere(self):
        plugin = json.loads((ROOT / "plugins/rk-guard/.claude-plugin/plugin.json").read_text(encoding="utf-8"))
        market = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text(encoding="utf-8"))
        self.assertEqual(plugin["version"], VERSION)
        self.assertEqual([p["version"] for p in market["plugins"]], [VERSION])
        for rel, pattern in (("plugins/rk-guard/validator/rk_validate.py", r'VALIDATOR_VERSION = "([^"]+)"'),
                             ("plugins/rk-guard/hooks/rk_guard.py", r'HOOK_VERSION = "([^"]+)"'),
                             ("plugins/rk-guard/hooks/rk_guard.py", r'COMPAT_MATRIX_VERSION = "([^"]+)"'),
                             ("starter-template/records/rk-config.json", r'"min_validator_version": "([^"]+)"'),
                             ("plugins/rk-guard/README.md", r"^# rk-guard (\S+)"),
                             ("CHANGELOG.md", r"^## (?:\[)?(\d+\.\d+\.\d+)"),
                             ("README.md", r"version-rk--guard_(\d+\.\d+\.\d+)")):
            m = re.search(pattern, (ROOT / rel).read_text(encoding="utf-8"), re.M)
            self.assertIsNotNone(m, f"no version in {rel}")
            self.assertEqual(m.group(1), VERSION, rel)

    def test_compatibility_doc_matches_the_hook_matrix(self):
        p = run(sys.executable, "-I", "plugins/rk-guard/hooks/rk_guard.py", "--compat",
                env={k: v for k, v in os.environ.items() if not k.startswith("RK_")})
        self.assertEqual(p.returncode, 0, p.stderr)
        data = json.loads(p.stdout)
        doc = (ROOT / "docs/COMPATIBILITY.md").read_text(encoding="utf-8")
        self.assertIn(f"matrix version {data['matrix_version']}", doc)
        rows = {m.group(1): m.group(2) for m in re.finditer(r"^\| `([a-z-]+)` \|[^|]*\| \*\*([a-z-]+)\*\* \|", doc, re.M)}
        self.assertEqual(rows, {k: v["status"] for k, v in data["hosts"].items()})
        for key, host in data["hosts"].items():
            self.assertIn(host["name"].split(" (")[0], doc, key)
        self.assertNotRegex((ROOT / "plugins/rk-guard/README.md").read_text(encoding="utf-8"),
                            r"(?i)local codex cli \(`v0\.173\+`\)")


class TestPromptTemplates(unittest.TestCase):
    def test_template_a_is_1200_to_1500_characters_and_states_its_size(self):
        doc = (ROOT / "docs/PROMPT_TEMPLATES.md").read_text(encoding="utf-8")
        m = re.search(r"## Template A[^\n]*\((\d[\d,]*) characters\).*?```text\n(.*?)```", doc, re.S)
        self.assertIsNotNone(m)
        n = len(m.group(2))
        self.assertTrue(1200 <= n <= 1500, n)
        self.assertEqual(int(m.group(1).replace(",", "")), n)

    def test_templates_b_and_c_keep_the_verbatim_packet_out_of_git(self):
        doc = (ROOT / "docs/PROMPT_TEMPLATES.md").read_text(encoding="utf-8")
        c = doc[doc.index("## Template C"):]
        self.assertIn("PRIVATE INTAKE (no Git)", c)
        self.assertIn("REVIEW:", c)
        self.assertNotIn("HANDOFF_YYYY-MM-DD.md", doc)


def repo_files():
    """Paths of the repository's files: from Git in a clone, or every file in an unpacked release ZIP."""
    if (ROOT / ".git").exists():
        p = run("git", "ls-files", "-z", "--cached", "--others", "--exclude-standard")
        if p.returncode == 0:
            return [f for f in p.stdout.split("\0") if f]
    out = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in (".git", "__pycache__")]
        for name in filenames:
            if not name.endswith(".pyc"):
                out.append(os.path.relpath(os.path.join(dirpath, name), ROOT).replace(os.sep, "/"))
    return sorted(out)


class TestDocsBuildWithoutArchive(unittest.TestCase):
    def test_docs_graphics_and_site_build_without_archive(self):
        files = repo_files()
        tmp = Path(tempfile.mkdtemp(prefix="rk_noarchive_"))
        try:
            copy = tmp / "repo"
            for rel in files:
                if not rel or rel.startswith("docs/archive/"):
                    continue
                src = ROOT / rel
                if src.is_file():
                    (copy / rel).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, copy / rel)
            self.assertFalse((copy / "docs/archive").exists())
            env = {k: v for k, v in os.environ.items() if not k.startswith("RK_")}
            for tool in ("record_demo.py", "readme_art.py", "build_site.py"):
                p = run(sys.executable, "-I", f"tools/{tool}", "--check", cwd=copy, env=env)
                self.assertEqual(p.returncode, 0, f"{tool}: {p.stdout}{p.stderr}")
            for rel in ("tools", "docs/index.html", "docs/examples", "docs/images", "README.md"):
                for path in ([copy / rel] if (copy / rel).is_file() else (copy / rel).rglob("*")):
                    if path.is_file() and path.suffix in (".py", ".html", ".txt", ".svg", ".md", ".json"):
                        self.assertNotIn("docs/archive", path.read_text(encoding="utf-8"), path)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_readme_test_counts_match_the_published_results(self):
        data = json.loads((ROOT / PUBLISHED).read_text(encoding="utf-8"))
        want = [(len(su["tests"]), len(su["tests"])) for su in data["suites"]]
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        got = [(int(a), int(b)) for a, b in re.findall(r"\*\*(\d+) of (\d+) pass\*\*", readme)]
        self.assertEqual(got, want)
        total = sum(n for n, _ in want)
        self.assertIn(f"offline_tests-{total}_of_{total}", readme)
        self.assertNotRegex(readme, r"\b(13|14|15|24|62) of \1 pass")

    def test_recorded_test_results_list_exactly_the_tests_that_exist(self):
        p = run(sys.executable, "-I", "tools/record_results.py", "--check", "--inventory-only")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


class TestPublishedResultsAreFrozen(unittest.TestCase):
    """REG-056: recording results for unreleased code rewrote the published 1.0.3 record."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rk_results_"))
        self.addCleanup(shutil.rmtree, str(self.tmp), ignore_errors=True)
        self.copy = self.tmp / "repo"
        for rel in repo_files():
            if rel.startswith("docs/examples/") or rel.endswith(".py"):
                if (ROOT / rel).is_file():
                    (self.copy / rel).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(ROOT / rel, self.copy / rel)

    def check(self, *flags):
        return run(sys.executable, "-I", "tools/record_results.py", "--check", *flags, cwd=self.copy)

    def test_reg056_the_published_record_is_the_released_one(self):
        self.assertEqual(hashlib.sha256((ROOT / PUBLISHED).read_bytes()).hexdigest(), PUBLISHED_SHA256)

    def test_reg056_recording_writes_the_candidate_and_never_the_published_record(self):
        # Runs the tool's real main() with the suites stubbed: running them here would run this test again.
        stub = ("import importlib.util, sys\n"
                "spec = importlib.util.spec_from_file_location('rr', 'tools/record_results.py')\n"
                "rr = importlib.util.module_from_spec(spec); spec.loader.exec_module(rr)\n"
                "rr.run_suite = lambda path, cwd: ([(n, 'pass') for n in rr.inventory(path)], 0)\n"
                "sys.argv = ['record_results.py']\n"
                "rr.main()\n")
        (self.copy / CANDIDATE).unlink(missing_ok=True)
        p = run(sys.executable, "-I", "-c", stub, cwd=self.copy)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(hashlib.sha256((self.copy / PUBLISHED).read_bytes()).hexdigest(), PUBLISHED_SHA256)
        data = json.loads((self.copy / CANDIDATE).read_text(encoding="utf-8"))
        self.assertIs(data["published"], False)
        p = self.check()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def test_reg056_check_fails_when_the_published_record_changes_or_is_missing(self):
        path = self.copy / PUBLISHED
        original = path.read_bytes()
        for flags in ((), ("--inventory-only",)):
            path.write_bytes(original + b"\n")
            p = self.check(*flags)
            self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
            self.assertIn("published", p.stdout)
            path.unlink()
            p = self.check(*flags)
            self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
            self.assertIn("published", p.stdout)
            path.write_bytes(original)

    def test_reg056_check_fails_when_the_candidate_is_not_marked_unpublished(self):
        path = self.copy / CANDIDATE
        data = json.loads(path.read_text(encoding="utf-8"))
        for value in (True, None, 0):
            data["published"] = value
            path.write_text(json.dumps(data), encoding="utf-8")
            p = self.check("--inventory-only")
            self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
            self.assertIn("unpublished", p.stdout)

    def test_reg057_check_fails_when_the_candidate_is_not_exactly_the_three_suites(self):
        path = self.copy / CANDIDATE
        good = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(self.check("--inventory-only").returncode, 0)
        suites = good["suites"]
        first = suites[0]
        cases = {
            "no suites": [],
            "a suite left out": suites[:-1],
            "an extra suite": suites + [{"suite": "x", "path": "x.py", "tests": [["test_fake", "fail"]]}],
            "a suite twice": suites + [first],
            "suites in another order": suites[::-1],
            "a suite under another name": [dict(first, suite="x")] + suites[1:],
            "a suite with another path": [dict(first, path="x.py")] + suites[1:],
            "a suite that is not an object": ["x"] + suites[1:],
            "no tests key": [{"suite": first["suite"], "path": first["path"]}] + suites[1:],
            "a test without a result": [dict(first, tests=[[n] for n, _ in first["tests"]])] + suites[1:],
            "a test twice": [dict(first, tests=first["tests"][:1] + first["tests"])] + suites[1:],
            "suites is not a list": None,
        }
        texts = {name: json.dumps(dict(good, suites=value)) for name, value in cases.items()}
        texts["not an object"] = "[]"
        texts["not JSON"] = "{"
        for name, text in texts.items():
            for flags in ((), ("--inventory-only",)):
                with self.subTest(case=name, flags=flags):
                    path.write_text(text, encoding="utf-8")
                    p = self.check(*flags)
                    self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
                    self.assertIn("record_results:", p.stdout)
                    self.assertEqual(p.stderr, "")
        path.unlink()
        p = self.check("--inventory-only")
        self.assertEqual((p.returncode, p.stderr), (1, ""), p.stdout)
        self.assertIn("missing", p.stdout)


class TestStarterRepositoryInUse(unittest.TestCase):
    """REG-060: a records repository made from the starter failed the starter's own tests from its first day. They ran
    on a copy of its live records and expected the untouched examples, so its required GitHub check stayed red."""

    # What each of these guides tells you to run, in this order.
    CHECKS = ("bash records/tools/check_records.sh", "python3 -I records/tools/privacy_check.py",
              "python3 -I records/tools/tests/test_starter_tools.py")
    GUIDES = ("docs/INSTALL.md", "starter-template/README.md", "starter-template/.github/workflows/records-ci.yml",
              "starter-template/records/ops/THREE_DAY_CHECK.md")
    SUITE = "starter-template/records/tools/tests/test_starter_tools.py"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rk_in_use_"))
        self.addCleanup(shutil.rmtree, str(self.tmp), ignore_errors=True)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("RK_")}
        self.env.update(RK_NOW="2027-02-10T09:00Z")

    def starter_files(self):
        """(path inside the starter, file) for every file the starter ships."""
        return [(rel[len("starter-template/"):], ROOT / rel) for rel in repo_files()
                if rel.startswith("starter-template/") and (ROOT / rel).is_file()]

    def do(self, repo, *cmd):
        p = run(*[sys.executable if c == "python3" else c for c in cmd], cwd=repo, env=self.env)
        self.assertEqual(p.returncode, 0, f"{repo.name}: {' '.join(cmd)}\n{p.stdout[-3000:]}{p.stderr[-3000:]}")
        return p

    def commit(self, repo, message):
        self.do(repo, "bash", "records/tools/refresh_sums.sh")
        self.do(repo, "git", "add", "-A")
        self.do(repo, "git", "commit", "-q", "-m", message)

    def new_repository(self, name):
        """A records repository made from the starter and initialized, as docs/INSTALL.md says."""
        repo = self.tmp / name
        for rel, path in self.starter_files():
            (repo / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, repo / rel)
        self.do(repo, "git", "init", "-q", "-b", "main")
        self.do(repo, "git", "config", "user.name", "Test")
        self.do(repo, "git", "config", "user.email", "test@example.invalid")
        self.commit(repo, "starter")
        self.do(repo, "python3", "-I", "records/tools/rk_validate.py", "init")
        self.commit(repo, "initialized")
        return repo

    def put_to_use(self, repo):
        """Replace the example workstreams with a real one, as the starter's README says, and record some work."""
        def edit(path, *changes, add=""):
            text = path.read_text(encoding="utf-8")
            for old, new in changes:
                self.assertIn(old, text, path)
                text = text.replace(old, new)
            path.write_text(text + add, encoding="utf-8")

        records = repo / "records"
        shop = records / "workstreams/tea-shop"
        shutil.rmtree(records / "workstreams/example-podcast")
        (records / "workstreams/example-store").rename(shop)
        for name in ("DECISION_LOG.md", "REGRESSIONS.md", "STATE.md", "WORK_LEDGER.csv"):
            edit(shop / name, *[c for c in (("example-store", "tea-shop"), ("Example Store", "Tea Shop"), ("ST-", "TEA-"))
                                if c[0] in (shop / name).read_text(encoding="utf-8")])
        registry = [ln for ln in (records / "REGISTRY.md").read_text(encoding="utf-8").splitlines()
                    if not ln.startswith("| `example-")]
        registry.append("| `tea-shop` | `TEA` | Tea Shop | Active | `thread-tea` | `menu v3` | "
                        "`records/workstreams/tea-shop/` | `CloudDrive/tea-shop/` |")
        (records / "REGISTRY.md").write_text("\n".join(registry) + "\n", encoding="utf-8")
        (repo / "docs").mkdir()
        (repo / "docs/supplier.md").write_text("# Supplier\n\nAssam, 20 kg a month.\n", encoding="utf-8")
        header = "| Owner Words (Verbatim) | Source |\n|---|---|---|---|---|\n"
        edit(records / "DECISION_LOG.md", (header, header + '| D-01 | 2027-02-08 | quote | "Buy from Assam" | msg-7 |\n'))
        edit(records / "WORK_LEDGER.csv", add="RK-03,1,Choose a tea supplier,Done,Owner,docs/supplier.md,2027-02-08\n"
                                              "RK-04,1,Open the shop,Open,Owner,,\n")
        edit(records / "ops/THREE_DAY_CHECK.md", ("Scheduled task: NONE (not yet asked)", "Scheduled task: task-tea-1"))
        edit(records / "ops/CHECK_LOG.md", add="\n```text\nCHECK 2027-02-09 09:00 UTC | run #1 | prev: none\n"
                                               "SOURCE: records@main:abc1234\nOPEN: RK-04, TEA-01\n"
                                               "RESULT: COMPLETE\nNEXT: 2027-02-12\n```\n")
        (records / "SEARCH_ALIASES.tsv").write_text("# subject\taliases\nsupplier\tAssam\n", encoding="utf-8")
        (records / "tools/sources.conf").write_text("uploads none this project has no uploads\n", encoding="utf-8")
        for cmd in (("rk_validate.py", "review", "--ledger", "RK-03", "--ref", "docs/supplier.md"),
                    ("route_answer.py", "ask", "tea-shop", "TEA-Q1", "--question", "Which blend comes first?"),
                    ("route_answer.py", "capture", "tea-shop", "TEA-Q1", "--answer", "Masala", "--ref", "msg-9"),
                    ("route_answer.py", "ask", "tea-shop", "TEA-Q2", "--question", "Which cups?")):
            self.do(repo, "python3", "-I", "records/tools/" + cmd[0], *cmd[1:])
        self.commit(repo, "a week of work")

    def test_reg060_starter_suite_passes_on_an_adopted_copy(self):
        for guide in self.GUIDES:
            text = (ROOT / guide).read_text(encoding="utf-8")
            for cmd in self.CHECKS:
                self.assertIn(cmd, text, guide)
        day_one, in_use = self.new_repository("day-one"), self.new_repository("in-use")
        self.put_to_use(in_use)
        *checks, suite = (cmd.split() for cmd in self.CHECKS)
        for repo in (day_one, in_use):
            for cmd in checks:
                self.do(repo, *cmd)
        count = len(re.findall(r"^    def test_", (ROOT / self.SUITE).read_text(encoding="utf-8"), re.M))
        with ThreadPoolExecutor(2) as pool:   # the whole suite, twice, side by side
            results = list(pool.map(lambda repo: run(sys.executable, *suite[1:], cwd=repo, env=self.env),
                                    (day_one, in_use)))
        for state, p in zip(("on its first day", "in use"), results):
            with self.subTest(repository=state):
                failed = sorted(set(re.findall(r"^(?:FAIL|ERROR): (\w+)", p.stderr, re.M)))
                self.assertEqual(failed, [], f"{len(failed)} of the starter's {count} tests fail in a repository {state}")
                self.assertRegex(p.stderr[-200:], rf"\nRan {count} tests in [\d.]+s\n\nOK\n$")   # and none is skipped
                self.assertEqual(p.returncode, 0)

    def test_reg060_fixture_matches_the_template_examples(self):
        """The tool tests bring their own example records: the ones the starter ships, byte for byte."""
        shipped = {rel[len("records/"):]: path.read_bytes() for rel, path in self.starter_files()
                   if rel.startswith("records/") and not rel.startswith(("records/tools/", "records/SHA256SUMS"))}
        self.assertIn("workstreams/example-store/STATE.md", shipped)
        examples = runpy.run_path(str(ROOT / self.SUITE)).get("EXAMPLE_RECORDS", {})
        self.assertEqual(sorted(examples), sorted(shipped))
        self.assertEqual([name for name in shipped if examples[name].encode("utf-8") != shipped[name]], [],
                         f"starter-template/records/ and EXAMPLE_RECORDS in {self.SUITE} must stay the same")


if __name__ == "__main__":
    unittest.main(verbosity=2)
