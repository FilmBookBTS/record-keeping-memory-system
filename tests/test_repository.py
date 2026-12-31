#!/usr/bin/env python3
"""Repository-level tests: checks that span more than one distributable component (Codex RK-066).

The plugin suite (plugins/rk-guard/tests/) and the starter suite (starter-template/records/tools/tests/) each need
only their own folder, so they pass from their standalone ZIPs. Everything that compares components with each
other, or the documentation with the code, lives here:

  - the three skills are identical in the plugin and the chat edition, and both carry the REG-016 rule;
  - the validator shipped in the plugin and in the starter are byte-identical;
  - every regression row in plugins/rk-guard/REGRESSIONS.md names a test that exists;
  - one version, 1.0.5, everywhere a version is stated;
  - docs/COMPATIBILITY.md matches the hook's host matrix (RK-040);
  - the README graphics, the walkthrough page and the demo session build with no docs/archive/ (RK-060);
  - docs/examples/test-results-candidate.json lists exactly the tests that exist, all passing (RK-075), for this
    version and build of the plugin (REG-069), and the published records, one for each release, never change (REG-056);
  - a records repository made from the starter passes the starter's own checks once it is in use (REG-060), also in a
    clone on Windows (REG-076);
  - on GitHub the tools of the base branch judge a pull request in such a repository, not only its own (REG-061);
  - the plugin's hook runs those checks before each git commit in such a repository (REG-058);
  - every tool reads question ids by the one rule in rk_validate.py (REG-066);
  - a release says which build its plugin is, and an installed copy can be compared with it (REG-064).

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
VERSION = "1.0.5"
CANDIDATE = "docs/examples/test-results-candidate.json"
# The records published with each release, as in its tag, oldest first. Written out here, not read from the tool that this
# checks.
PUBLISHED = {
    "docs/examples/test-results-1.0.3.json": "cf8231300beb928ab6f2a06a357efdbc8726f19b7d2bb7f192396d8c75455c8b",
    "docs/examples/test-results-1.0.4.json": "d2747bde27992987756b3394b994da9bd06d38ad8424d848e04038b04fe32909",
    "docs/examples/test-results-1.0.5.json": "220a42f7a45683b7cab7886f0680b1b4d3df237c990243477d6e18e97f94c722",
}
NEWEST = list(PUBLISHED)[-1]
# The build of the plugin in that release, as tools/check_installed.py names it for the published ZIP.
RELEASED_BUILD = "5e1d29e4cd01ab7a0543f7cc7d093aa9bf413061d93fe0d5a2b26472ed432950"
SKILLS = ("record-keeping", "verify-facts", "roast")


def run(*cmd, cwd=ROOT, env=None, timeout=600):
    return subprocess.run(list(cmd), cwd=str(cwd), capture_output=True, text=True, env=env, timeout=timeout)


# A clone as Git for Windows makes it unless its owner chose otherwise: with CR LF in every text file.
CLONE_ON_WINDOWS = ("git", "clone", "-q", "-c", "core.autocrlf=true")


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

    def test_reg075_the_marketplace_installs_the_release(self):
        """The entry led to the folder in this repository, so an install got whatever main held, under the number of the
        last release. claude.ai takes this kind of source as well, but no ZIP (kind "archive")."""
        market = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text(encoding="utf-8"))
        self.assertEqual([p["source"] for p in market["plugins"]], [{
            "source": "git-subdir", "url": "https://github.com/FilmBookBTS/record-keeping-memory-system.git",
            "path": "plugins/rk-guard", "ref": f"v{VERSION}"}])

    def test_reg075_a_checkout_has_the_same_bytes_everywhere(self):
        """A marketplace copies the plugin out of a checkout. On Windows not one of its files was that of the release."""
        with tempfile.TemporaryDirectory(prefix="rk_bytes_") as tmp:
            source, clone = Path(tmp, "source"), Path(tmp, "clone")
            files = [f for f in repo_files() if (ROOT / f).is_file()]
            for file in files:
                (source / file).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ROOT / file, source / file)
            for cmd in (("git", "init", "-q"), ("git", "add", "-A"),
                        ("git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "x"),
                        (*CLONE_ON_WINDOWS, ".", str(clone))):
                p = run(*cmd, cwd=source)
                self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual([f for f in files if (clone / f).read_bytes() != (ROOT / f).read_bytes()], [])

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


class TestReg065Capabilities(unittest.TestCase):
    """REG-065: LIMITATIONS.md says of every check how strict it is. What it says of the hook is compared with it."""

    LEVELS = {"enforced", "soft", "advisory", "guidance", "experimental", "unverified"}

    def setUp(self):
        doc = (ROOT / "docs/LIMITATIONS.md").read_text(encoding="utf-8")
        part = re.search(r"^## What is enforced, at a glance[^\n]*\n(.*?)^## ", doc, re.M | re.S)
        self.assertIsNotNone(part, "LIMITATIONS.md has no table of what is enforced")
        table = part.group(1).split("| What | Status | Where | Code |\n|---|---|---|---|\n")
        self.assertEqual(len(table), 2)
        self.rows = [[cell.strip() for cell in line.strip("|").split(" | ")]
                     for line in table[1].split("\n\n")[0].strip().splitlines()]

    def test_reg065_every_capability_has_a_status(self):
        self.assertGreaterEqual(len(self.rows), 20)
        for row in self.rows:
            self.assertEqual(len(row), 4, row)
            self.assertIn(row[1].strip("*"), self.LEVELS, row)
            self.assertTrue(row[0] and row[2], row)
        self.assertEqual({row[1].strip("*") for row in self.rows}, self.LEVELS)

    def test_reg065_soft_gates_match_limitations(self):
        p = run(sys.executable, "-I", "plugins/rk-guard/hooks/rk_guard.py", "--compat",
                env={k: v for k, v in os.environ.items() if not k.startswith("RK_")})
        self.assertEqual(p.returncode, 0, p.stderr)
        gates, start = json.loads(p.stdout)["gates"], ROOT / "plugins/rk-guard/hooks/rk_start.sh"
        gates["enforced"] = gates.pop("hard") + re.findall(r"RK_GUARD\[(\w+)\]", start.read_text(encoding="utf-8"))
        named = {}
        for _, status, _, codes in self.rows:
            named.setdefault(status.strip("*"), []).extend(re.findall(r"`([A-Z_]+)`", codes))
        self.assertEqual({level: sorted(codes) for level, codes in named.items() if codes},
                         {level: sorted(codes) for level, codes in gates.items()})


class TestReg065Guides(unittest.TestCase):
    """REG-065: the guides name the settings, the commands and the versions that the plugin has."""

    def setUp(self):
        self.install = (ROOT / "docs/INSTALL.md").read_text(encoding="utf-8")
        self.plugin = ROOT / "plugins/rk-guard"

    def test_reg065_the_guide_names_every_setting_of_the_hook(self):
        code = "".join(p.read_text(encoding="utf-8") for p in self.plugin.glob("hooks/rk_*.py"))
        part = re.search(r"^## \d\. Settings[^\n]*\n(.*)", self.install, re.M | re.S)
        self.assertIsNotNone(part, "INSTALL.md has no list of the settings")
        named = [name for line in part.group(1).splitlines() if line.startswith("| ")
                 for name in re.findall(r"`(RK_[A-Z_]+)", line.split(" | ")[0])]
        self.assertEqual(sorted(named), sorted(set(re.findall(r'"(RK_[A-Z_]+)"', code))))

    def test_reg065_the_guides_give_commands_that_work_for_this_plugin(self):
        market = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text(encoding="utf-8"))
        name, repo = market["plugins"][0]["name"], market["plugins"][0]["source"]["url"].split("github.com/")[1][:-4]
        full, one_line = f"{name}@{market['name']}", f"install {name} --marketplace {repo}"
        works = {one_line, f"install {full}", f"marketplace add {repo}", f"update {full}", f"disable {full}",
                 f"disable {full} --scope local", f"uninstall {full}", f"marketplace update {market['name']}",
                 f"marketplace remove {market['name']}"}
        for guide in ("docs/INSTALL.md", "plugins/rk-guard/README.md", "README.md"):
            text = (ROOT / guide).read_text(encoding="utf-8")
            with self.subTest(guide):
                given = {command.strip() for command in re.findall(r"claude plugin ([^`\n]+)", text)}
                self.assertEqual(given - works, set())
                if guide != "README.md":
                    self.assertIn(one_line, given)

    def test_reg065_the_guide_says_what_the_plugin_needs(self):
        manifest = json.loads((self.plugin / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))
        start = (self.plugin / "hooks/rk_start.py").read_text(encoding="utf-8")
        python = ".".join(re.search(r"version_info < \((\d+), (\d+)\)", start).groups())
        for needed in (f"Claude Code {manifest['engines']['claude-code'].strip('>=')} or later", f"Python {python} or later"):
            self.assertTrue(needed in self.install, needed)

    def test_reg065_a_worker_thread_binds_itself(self):
        doc = (ROOT / "docs/PROMPT_TEMPLATES.md").read_text(encoding="utf-8")
        a, c = doc[doc.index("## Template A"):doc.index("## Template B")], doc[doc.index("## Template C"):]
        for name, template in (("A", a), ("C", c)):
            self.assertTrue(".rk_scope" in template.split("```text\n")[1].split("```")[0], f"Template {name}")
        self.assertIn(".rk_scope", (ROOT / "starter-template/.gitignore").read_text(encoding="utf-8").split())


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
    def test_results_picture_dots_start_clear_of_each_count(self):
        # Owner report, 2026-12-31: the first dots covered the end of "445 of 445". A bold 20 px digit or letter
        # is at most about 0.62 of the font size wide, so a count ends before x + 0.62 * 20 * its length.
        picture = (ROOT / "docs/images/readme/results.svg").read_text(encoding="utf-8")
        counts = re.findall(r'<text x="([\d.]+)" y="([\d.]+)"[^>]*font-size="20"[^>]*>(\d+ of \d+)</text>', picture)
        self.assertTrue(counts, "no counts found in results.svg")
        dots = [(float(x), float(y), float(r)) for x, y, r in
                re.findall(r'<circle class="[^"]+" cx="([\d.]+)" cy="([\d.]+)" r="([\d.]+)"', picture)]
        for x, y, text in counts:
            row = [cx - r for cx, cy, r in dots if abs(cy - (float(y) - 5)) < 1]
            self.assertTrue(row, f"no dots beside {text}")
            end = float(x) + 0.62 * 20 * len(text)
            self.assertGreaterEqual(min(row) - end, 12, f'dots start at {min(row)}, "{text}" may end at {end:.0f}')

    def test_walkthrough_page_closes_every_div_it_opens(self):
        page = (ROOT / "docs/index.html").read_text(encoding="utf-8")
        for section in re.findall(r"<section\b.*?</section>", page, flags=re.S):
            name = re.search(r'id="([^"]+)"', section)
            self.assertEqual(section.count("<div"), section.count("</div>"), name and name[1])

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

    def test_every_row_of_a_table_has_the_cells_of_its_header(self):
        """GitHub leaves out what goes beyond the header: the ledger did not show the tests of its later rows."""
        for name in (f for f in repo_files() if f.endswith(".md")):
            text = re.sub(r"^```.*?^```", "", (ROOT / name).read_text(encoding="utf-8"), flags=re.S | re.M)
            for table in re.findall(r"(?:^\|.*\n)+", text + "\n", re.M):
                sizes = {len(re.findall(r"(?<!\\)\|", row)) for row in table.splitlines()}
                self.assertEqual(len(sizes), 1, f"{name}: {table[:100]}")

    def test_readme_test_counts_match_the_published_results(self):
        data = json.loads((ROOT / NEWEST).read_text(encoding="utf-8"))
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


class ResultsCase(unittest.TestCase):
    """A copy of what tools/record_results.py needs."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rk_results_"))
        self.addCleanup(shutil.rmtree, str(self.tmp), ignore_errors=True)
        self.copy = self.tmp / "repo"
        for rel in repo_files():
            if rel.startswith(("docs/examples/", "plugins/rk-guard/")) or rel.endswith(".py"):
                if (ROOT / rel).is_file():
                    (self.copy / rel).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(ROOT / rel, self.copy / rel)

    def check(self, *flags):
        return run(sys.executable, "-I", "tools/record_results.py", "--check", *flags, cwd=self.copy)

    def record(self, more="", code=0, args=()):
        """Runs the tool's real main() with ARGS. Its suites are stubbed, because running them here would run this test
        again; MORE is what the stub does besides, with PATH as the suite's file and RESULTS as its answer."""
        stub = ("import importlib.util, subprocess, sys\n"
                "spec = importlib.util.spec_from_file_location('rr', 'tools/record_results.py')\n"
                "rr = importlib.util.module_from_spec(spec); spec.loader.exec_module(rr)\n"
                "def run_suite(path, cwd):\n"
                "    results = [(n, 'pass') for n in rr.inventory(path)]\n"
                f"    {more or 'pass'}\n"
                "    return results, int(any(r != 'pass' for _, r in results))\n"
                "rr.run_suite = run_suite\n"
                f"sys.argv = ['record_results.py', *{args!r}]\n"
                "rr.main()\n")
        p = run(sys.executable, "-I", "-c", stub, cwd=self.copy)
        self.assertEqual(p.returncode, code, p.stdout + p.stderr)
        return p.stdout + p.stderr

    def both_checks(self, code, says=""):
        for flags in ((), ("--inventory-only",)):
            p = self.check(*flags)
            self.assertEqual((p.returncode, p.stderr), (code, ""), p.stdout)
            self.assertIn(says, p.stdout)


class TestPublishedResultsAreFrozen(ResultsCase):
    """REG-056: recording results for unreleased code rewrote the published 1.0.3 record."""

    def test_reg056_the_published_record_is_the_released_one(self):
        for path, digest in PUBLISHED.items():
            self.assertEqual(hashlib.sha256((ROOT / path).read_bytes()).hexdigest(), digest, path)
        there = {p.relative_to(ROOT).as_posix() for p in (ROOT / "docs/examples").glob("test-results-*.json")}
        self.assertEqual(there, {CANDIDATE, *PUBLISHED})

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
        for path, digest in PUBLISHED.items():
            self.assertEqual(hashlib.sha256((self.copy / path).read_bytes()).hexdigest(), digest, path)
        data = json.loads((self.copy / CANDIDATE).read_text(encoding="utf-8"))
        self.assertIs(data["published"], False)
        p = self.check()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def test_reg056_check_fails_when_the_published_record_changes_or_is_missing(self):
        for rel in PUBLISHED:
            path = self.copy / rel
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

    def test_reg056_each_release_gets_a_record_of_its_own(self):
        """The results of 1.0.3 had the only place, so those of the next release would have taken it."""
        manifest, tool = self.copy / "plugins/rk-guard/.claude-plugin/plugin.json", self.copy / "tools/record_results.py"
        new, newest = self.copy / "docs/examples/test-results-9.9.9.json", re.search(r"results-(.+)\.json", NEWEST)[1]

        def publish(code, says):
            said = self.record(code=code, args=("--publish",))
            self.assertIn(says, said)
            return said

        def version(old, now):
            manifest.write_text(manifest.read_text(encoding="utf-8").replace(f'"{old}"', f'"{now}"'), encoding="utf-8")

        version(VERSION, newest)  # while a release is prepared, its version has no record yet
        self.record()
        publish(1, f"{NEWEST} exists")
        version(newest, "9.9.9")
        publish(1, "the candidate record is about ")
        self.record("results[0] = (results[0][0], 'fail')", code=1)
        publish(1, "not passing")
        self.assertFalse(new.exists())
        self.record()
        said = publish(0, "test-results-9.9.9.json")
        text = new.read_text(encoding="utf-8")
        got, candidate = json.loads(text), json.loads((self.copy / CANDIDATE).read_text(encoding="utf-8"))
        self.assertIs(got["published"], True)
        self.assertEqual([got[k] for k in ("version", "build", "suites")], [candidate[k] for k in ("version", "build", "suites")])
        # The tool has to know its digest, or a change of it would not be seen
        self.both_checks(1, "test-results-9.9.9.json")
        line = f'    "9.9.9": "{hashlib.sha256(new.read_bytes()).hexdigest()}",\n'
        self.assertIn(line, said)
        # Without its line there no ZIP of the release can be built
        self.assertRegex(said, r"tools/release/ALLOWLIST:\n +\+ docs/examples/test-results-9\.9\.9\.json\n")
        source = tool.read_text(encoding="utf-8")
        tool.write_text(re.sub(r"^(RELEASES = \{.*?)^\}", lambda m: m[1] + line + "}", source, flags=re.S | re.M), encoding="utf-8")
        self.both_checks(0)
        publish(1, "test-results-9.9.9.json exists")
        self.assertEqual(new.read_text(encoding="utf-8"), text)
        # The picture and the page show the results of the newest release
        for name in ("readme_art.py", "build_site.py"):
            p = run(sys.executable, "-I", f"tools/{name}", cwd=self.copy)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        picture = (self.copy / "docs/images/readme/results.svg").read_text(encoding="utf-8")
        self.assertIn("9.9.9", picture)
        self.assertNotIn(VERSION, picture)
        tests = sum(len(suite["tests"]) for suite in got["suites"])
        self.assertEqual(picture.count("<circle class="), tests)
        # The dots appear one after the other, over and over. With many tests the last ones came after the end of a round
        self.assertLess(max(float(x) for x in re.findall(r"\{0%,([\d.]+)%\{opacity:0", picture)), 50)
        page = (self.copy / "docs/index.html").read_text(encoding="utf-8")
        self.assertIn("in rk-guard 9.9.9: ", page)
        self.assertEqual(re.findall(r"test-results-[^\"<]*", page), ["test-results-9.9.9.json"] * 2)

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


class TestReg069ResultsNameTheirBuild(ResultsCase):
    """REG-069: the record of the test results did not say which code was tested. A change of the hook after the last
    recording left a record that still said that everything passes."""

    def test_reg069_the_record_names_the_version_and_the_build(self):
        self.record()
        self.both_checks(0)
        path = self.copy / CANDIDATE
        good = json.loads(path.read_text(encoding="utf-8"))
        p = run(sys.executable, "-I", "plugins/rk-guard/hooks/rk_guard.py", "--compat", cwd=self.copy)
        self.assertEqual((good.get("version"), good.get("build")), (VERSION, json.loads(p.stdout)["build"]["digest"]))
        without = {k: v for k, v in good.items() if k not in ("version", "build")}
        for name, data in {"another version": dict(good, version="1.0.2"), "another build": dict(good, build="0" * 64),
                           "neither": without, "no version": dict(without, build=good["build"]),
                           "no build": dict(without, version=VERSION)}.items():
            with self.subTest(name):
                path.write_text(json.dumps(data), encoding="utf-8")
                self.both_checks(1, "the candidate record is about ")
        path.write_text(json.dumps(good), encoding="utf-8")
        for rel, code in (("plugins/rk-guard/README.md", 0), ("plugins/rk-guard/hooks/rk_git.py", 1)):
            with self.subTest(changed=rel):
                with open(self.copy / rel, "a", encoding="utf-8") as f:
                    f.write("\n")
                self.both_checks(code)

    def test_reg069_one_recording_is_enough(self):
        path = self.copy / CANDIDATE
        data = json.loads(path.read_text(encoding="utf-8"))
        data["suites"][0]["tests"].pop()
        path.write_text(json.dumps(data), encoding="utf-8")
        self.both_checks(1)
        # the repository's suite looks at the record while it is being made
        self.record("if path == 'tests/test_repository.py' and subprocess.run([sys.executable, '-I', "
                    "'tools/record_results.py', '--check', '--inventory-only']).returncode: results[0] = ('x', 'fail')")
        self.both_checks(0)

    def test_reg069_a_recording_that_breaks_off_claims_nothing(self):
        self.record("if path.startswith('starter'): raise SystemExit(7)", code=7)
        data = json.loads((self.copy / CANDIDATE).read_text(encoding="utf-8"))
        self.assertEqual({r for suite in data["suites"][1:] for _, r in suite["tests"]}, {"not-run"})
        p = self.check()
        self.assertEqual(p.returncode, 1, p.stdout)
        self.assertIn("records starter: not passing", p.stdout)

    def test_reg069_the_plugin_may_not_change_while_its_tests_run(self):
        said = self.record("if path.startswith('starter'): open('plugins/rk-guard/hooks/rk_git.py', 'a').write('#')", 1)
        self.assertIn("the plugin changed while the tests ran", said)
        self.both_checks(1, "the candidate record is about ")


class TestReg064Release(unittest.TestCase):
    """REG-064: a release says which build its plugin is, and an installed copy can be compared with it from outside."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="rk_build_"))
        cls.addClassCleanup(shutil.rmtree, str(cls.tmp), ignore_errors=True)
        cls.env = {k: v for k, v in os.environ.items() if not k.startswith("RK_") and k != "CLAUDE_CONFIG_DIR"}
        cls.dist = cls.tmp / "dist"
        cls.zip = cls.dist / "rk-guard.zip"
        p = run(sys.executable, "-I", "tools/build_release.py", "--out", str(cls.dist), env=cls.env)
        if p.returncode:
            raise AssertionError(p.stdout + p.stderr)
        cls.said = p.stdout
        with zipfile.ZipFile(cls.zip) as z:
            cls.content = {n: z.read(n) for n in z.namelist()}

    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="home_", dir=self.tmp))
        self.release = ("--release", self.zip, "--sums", self.dist / "SHA256SUMS")

    def make_zip(self, name, content):
        path = self.home / name
        with zipfile.ZipFile(path, "w") as z:
            for file, data in content.items():
                z.writestr(file, data)
        return path

    def install(self, where, content=None):
        folder = self.home / where
        for file, data in (content or self.content).items():
            (folder / file).parent.mkdir(parents=True, exist_ok=True)
            (folder / file).write_bytes(data)
        return folder

    def check(self, *args, code=0, **env):
        p = run(sys.executable, "-I", "tools/check_installed.py", *map(str, args),
                env=dict(self.env, HOME=str(self.home), **env))
        self.assertEqual((p.returncode, p.stderr), (code, ""), p.stdout)
        return p.stdout

    def test_reg064_the_zip_carries_the_list_of_its_files(self):
        runs = sorted(n for n in self.content if n.split("/")[0] in (".claude-plugin", "hooks", "skills", "validator"))
        listing = "".join(f"{hashlib.sha256(self.content[n]).hexdigest()}  {n}\n" for n in runs)
        self.assertEqual(self.content.get("FILES.sha256", b"").decode("utf-8"), listing)
        build = hashlib.sha256(listing.encode("utf-8")).hexdigest()
        self.assertIn(build, self.said)
        for plugin in (ROOT / "plugins/rk-guard", self.install("new")):
            p = run(sys.executable, "-I", str(plugin / "hooks/rk_guard.py"), "--compat", env=self.env)
            said = json.loads(p.stdout)["build"]
            self.assertEqual((said["digest"], said["files"]), (build, len(runs)))
        self.assertEqual((said["release_list"], said["differs"]), (True, []))

    def test_reg064_the_repository_carries_the_list_of_the_release(self):
        """A marketplace copies the plugin from the tag of a release, so its list must be in the repository as well. It
        stays as it is while the work goes on: an unreleased plugin has to say that it is not the released one."""
        plugin = ROOT / "plugins/rk-guard"
        self.assertTrue((plugin / "FILES.sha256").is_file(), "no list")
        rk_build = runpy.run_path(str(plugin / "hooks/rk_build.py"))
        listed = rk_build["own_list"](str(plugin))
        self.assertIsNotNone(listed, "the list is damaged")
        if re.search(r"^## Unreleased$", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), re.M):
            self.assertEqual(rk_build["digest"](listed), RELEASED_BUILD, f"not the list of rk-guard {VERSION}")
        else:
            self.assertEqual(listed, rk_build["files"](str(plugin)),
                             "take the list out of the new ZIP: unzip -p rk-guard.zip FILES.sha256")

    def test_reg064_a_zip_without_a_true_list_is_refused(self):
        fault = runpy.run_path(str(ROOT / "tools/verify_release.py"))["list_fault"]
        self.assertIsNone(fault(str(self.zip)))
        without = {n: d for n, d in self.content.items() if n != "FILES.sha256"}
        for name, content in {
                "no list": without,
                "an empty list": {**self.content, "FILES.sha256": b""},
                "a list that ends too early": {**self.content, "FILES.sha256": self.content["FILES.sha256"][:-1]},
                "a changed file": {**self.content, "hooks/rk_git.py": b"x"},
                "a missing file": {n: d for n, d in self.content.items() if n != "hooks/rk_git.py"},
                "one more file": {**self.content, ".mcp.json": b"{}"}}.items():
            with self.subTest(name):
                self.assertIn("FILES.sha256", fault(str(self.make_zip("x.zip", content))))

    def test_reg064_an_installed_copy_is_compared_with_the_release(self):
        copy = self.install("copy")
        self.install("copy", {".in_use/7": b"", ".orphaned_at": b"", "skills/.DS_Store": b"", "README.md": b"mine"})
        said = self.check(*self.release, copy)
        build = hashlib.sha256(self.content["FILES.sha256"]).hexdigest()
        self.assertEqual(said.count(build), 2)
        self.assertIn("the same files as the release", said)
        self.assertNotIn("compiled", said)
        self.install("copy", {"hooks/__pycache__/rk_git.cpython-38.pyc": b"x"})
        self.assertIn("not compared: 1 compiled file in __pycache__", self.check(*self.release, copy))
        # nothing of the copy runs while it is compared
        mark = self.home / "mark"
        self.install("copy", {"hooks/rk_build.py": f"open({str(mark)!r}, 'w')\n".encode(), "hooks/rk_git.py": b"x",
                              ".mcp.json": b"{}", "bin/a": b"", "bin/b": b""})
        (copy / "hooks/rk_shell.py").unlink()
        said = self.check(*self.release, copy, code=1)
        for line in ("DIFFERENT", "changed: hooks/rk_build.py, hooks/rk_git.py\n", "missing: hooks/rk_shell.py\n",
                     "not in the release: .mcp.json, bin/a, bin/b\n"):
            self.assertIn(line, said)
        self.assertFalse(mark.exists())
        # what stands in the copy cannot write lines of its own
        self.install("copy", {"hooks/x\nOK         y\x1b[2K": b"", ".claude-plugin/plugin.json":
                              b'{"name": "rk-guard", "version": "1.0.3\\nOK         z"}'})
        said = self.check(*self.release, copy, code=1)
        self.assertNotIn("\nOK ", said)
        self.assertIn("bin/b, hooks/x?OK         y?[2K\n", said)
        self.assertIn("rk-guard 1.0.3?OK         z, build ", said)

    def test_reg064_a_release_that_cannot_be_trusted_is_not_compared_with(self):
        copy = self.install("copy")
        without = {n: d for n, d in self.content.items() if n != "FILES.sha256"}
        said = self.check("--release", self.make_zip("old.zip", without), copy)  # as 1.0.3 is
        self.assertIn("has no FILES.sha256 of its own", said)
        self.assertIn("the same files as the release", said)
        (self.home / "text.zip").write_text("x", encoding="utf-8")
        (self.home / "sums").write_text("x\n", encoding="utf-8")
        changed = {**self.content, "hooks/rk_git.py": b"x"}
        twice = self.make_zip("twice.zip", {"hooks/rk_gix.py": b"x", **self.content})  # the last one is the good one
        twice.write_bytes(twice.read_bytes().replace(b"hooks/rk_gix.py", b"hooks/rk_git.py"))
        for name, args in {
                "a ZIP with two files of one name": ("--release", twice),
                "another ZIP than SHA256SUMS says": ("--release", self.make_zip(self.zip.name, self.content),
                                                     "--sums", self.dist / "SHA256SUMS"),
                "a ZIP that SHA256SUMS does not name": ("--release", self.zip, "--sums", self.home / "sums"),
                "a false list": ("--release", self.make_zip("false.zip", changed)),
                "no ZIP": ("--release", self.home / "text.zip"),
                "no file": ("--release", self.home / "none.zip"),
                "another ZIP of the release": ("--release", self.dist / f"chat-edition-{VERSION}.zip")}.items():
            with self.subTest(name):
                said = self.check(*args, copy, code=1)
                self.assertTrue(said.startswith("check_installed: "), said)
                self.assertNotIn("the same files", said)
        p = run(sys.executable, "-I", "tools/check_installed.py", "--sums", str(self.dist / "SHA256SUMS"), str(copy))
        self.assertEqual((p.returncode, p.stdout), (2, ""))

    def test_reg064_without_a_release_the_copy_is_compared_with_its_own_list(self):
        copy = self.install("copy")
        said = self.check(copy)
        self.assertIn("the same files as its own list FILES.sha256", said)
        self.assertIn("no proof", said)
        (copy / "hooks/rk_git.py").write_bytes(b"x")
        said = self.check(copy, code=1)
        self.assertIn("changed: hooks/rk_git.py\n", said)
        for text in (b"", b"x"):
            (copy / "FILES.sha256").write_bytes(text)
            self.assertIn("DIFFERENT", self.check(copy, code=1))
        (copy / "FILES.sha256").unlink()
        self.assertIn("no FILES.sha256", self.check(copy, code=1))
        for path in (self.home / "none", self.home):  # not there, and no plugin
            self.assertIn("is no copy of the plugin", self.check(*self.release, path, code=1))

    def test_reg064_installed_copies_are_found(self):
        self.assertIn("no installed copy of rk-guard found", self.check(code=1))
        synced = self.install(".claude/plugins/synced/some_account/rk-guard")
        cached = self.install(".claude/plugins/cache/record-keeping-memory-system/rk-guard/1.0.3")
        self.install(".claude/plugins/synced/some_account/another",
                     dict(self.content, **{".claude-plugin/plugin.json": b'{"name": "another", "version": "1.0.3"}'}))
        said = self.check(*self.release)
        self.assertEqual([said.count(text) for text in (str(synced), str(cached), "the same files as")], [1, 1, 2])
        self.assertNotIn("another", said)
        (cached / "hooks/rk_git.py").write_bytes(b"x")
        said = self.check(*self.release, code=1)
        self.assertEqual((said.count("OK "), said.count("DIFFERENT ")), (1, 1))
        self.assertEqual(self.check(*self.release, code=1, CLAUDE_CONFIG_DIR=str(self.home / ".claude")), said)
        self.assertIn("no installed copy", self.check(*self.release, code=1, CLAUDE_CONFIG_DIR=str(self.tmp)))
        # Claude Code leaves the old copy behind for some days when it updates a plugin
        (cached / ".orphaned_at").write_bytes(b"")
        said = self.check(*self.release)
        self.assertEqual((said.count("OK "), said.count("DIFFERENT "), said.count("NOT USED ")), (1, 0, 1))
        self.assertIn("changed: hooks/rk_git.py\n", said)
        self.assertIn("DIFFERENT ", self.check(*self.release, cached, code=1))  # asked for by name
        shutil.rmtree(synced)
        self.assertIn("NOT USED ", self.check(*self.release, code=1))  # no copy that is in use is the release

    def test_reg064_a_synced_copy_is_known_by_its_name_not_by_its_folder(self):
        """Claude Code calls the folder of a plugin from claude.ai by the plugin's name, or by an id when it comes from
        a marketplace that was added there. After an update the folder can end in ~g2."""
        account = self.home / ".claude/plugins/synced/some_account"
        ids = "6d0e4b1c-0000-4000-8000-000000000001", "6d0e4b1c-0000-4000-8000-000000000002~g2"
        copies = [str(self.install(account / name)) for name in (*ids, "rk-guard")]
        for name, manifest in {"another": b'{"name": "another", "version": "1.0.3"}', "no_name": b"{}", "a_list": b"[]",
                               "damaged": b"{", "no_text": b"\xff\xfe\x00"}.items():
            self.install(account / name, dict(self.content, **{".claude-plugin/plugin.json": manifest}))
        (account / "empty").mkdir()
        (account / "manifest.json").write_text('{"name": "rk-guard"}', encoding="utf-8")

        def found(said):
            return [(line[:9].strip(), line[11:]) for line in said.splitlines() if line[:1] not in " r"]

        self.assertEqual(found(self.check(*self.release)), [("OK", copy) for copy in copies])
        # a copy that lost its name is still looked at where the folder says what it was
        Path(copies[2], ".claude-plugin/plugin.json").write_bytes(b"{")
        self.assertEqual(found(self.check(*self.release, code=1)),
                         [("OK", copies[0]), ("OK", copies[1]), ("DIFFERENT", copies[2])])

    def repository(self):
        repo = self.home / "repo"
        for rel in repo_files():
            if (ROOT / rel).is_file():
                (repo / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ROOT / rel, repo / rel)
        return repo

    def test_reg064_every_file_has_the_date_of_the_release(self):
        """The date stood in two tools too, so a release could go out with the date of the one before. Python knows a
        compiled copy by the time and the size of its source. With an old date it may run the old code."""
        repo = self.repository()
        log = repo / "CHANGELOG.md"
        text = log.read_text(encoding="utf-8")
        heading, version = re.search(r"^## (\d+\.\d+\.\d+)\b.*$", text, re.M).group(0, 1)

        def build(date):
            log.write_text(text.replace(heading, f"## {version}{date}", 1), encoding="utf-8")
            dist = Path(tempfile.mkdtemp(prefix="dist_", dir=self.home))
            return dist, run(sys.executable, "-I", "tools/build_release.py", "--out", str(dist), cwd=repo, env=self.env)

        for date in ("", " — soon", " — 2031-02-30"):
            with self.subTest(date=date):
                p = build(date)[1]
                self.assertEqual((p.returncode, p.stdout), (1, ""))
                self.assertIn("CHANGELOG.md", p.stderr)
        dist, p = build(" — 2031-02-03")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        for path in sorted(dist.glob("*.zip")):
            with zipfile.ZipFile(path) as z:
                self.assertEqual({info.date_time for info in z.infolist()}, {(2031, 2, 3, 0, 0, 0)}, path.name)
        # The check of the ZIP files asks for that date
        scan = ("import sys; sys.path.insert(0, 'tools'); import verify_release; "
                "print(*(verify_release.scan_zip(path, [], [])[0]['timestamp'] for path in sys.argv[1:]))")
        p = run(sys.executable, "-I", "-c", scan, str(dist / "rk-guard.zip"), str(self.zip), cwd=repo, env=self.env)
        self.assertEqual((p.stdout, p.stderr), (f"0 {len(self.content)}\n", ""))

    def test_reg064_an_old_release_is_checked_against_its_tag(self):
        repo = self.repository()

        def git(*args):
            p = run("git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args, cwd=repo, env=self.env)
            self.assertEqual(p.returncode, 0, p.stderr)

        def verify(*args):
            p = run(sys.executable, "-I", "tools/verify_release.py", "--historical", VERSION, "--dist", str(dist), *args,
                    cwd=repo, env=self.env)
            return p.returncode, p.stdout + p.stderr

        git("init", "-q", "-b", "main")
        git("add", "-A")
        git("commit", "-q", "-m", "release")
        dist = self.home / "dist"
        shutil.copytree(self.dist, dist)
        code, said = verify()
        self.assertEqual(code, 1, said)
        self.assertIn(f"tag v{VERSION}", said)
        git("tag", f"v{VERSION}")
        (repo / "plugins/rk-guard/hooks/rk_git.py").write_text("later\n", encoding="utf-8")
        (repo / "tools/build_release.py").write_text("later\n", encoding="utf-8")
        git("commit", "-q", "-a", "-m", "later")
        code, said = verify()
        self.assertEqual(code, 0, said)
        assets = [{"name": p.name, "digest": "sha256:" + hashlib.sha256(p.read_bytes()).hexdigest()}
                  for p in sorted(dist.iterdir())]
        github = self.home / "release.json"
        github.write_text(json.dumps({"assets": assets}), encoding="utf-8")
        code, said = verify("--github-json", str(github))
        self.assertEqual(code, 0, said)
        for name, wrong in {"another digest": [dict(assets[0], digest="sha256:" + "0" * 64)] + assets[1:],
                            "no digest": [{"name": assets[0]["name"]}] + assets[1:], "one less": assets[1:],
                            "one more": assets + [dict(assets[0], name="more.zip")], "none": []}.items():
            with self.subTest(name):
                github.write_text(json.dumps({"assets": wrong}), encoding="utf-8")
                self.assertEqual(verify("--github-json", str(github))[0], 1)
        for path in sorted(dist.iterdir()):
            with self.subTest(changed=path.name):
                before = path.read_bytes()
                path.write_bytes(before + b"x")
                code, said = verify()
                self.assertEqual(code, 1, said)
                self.assertIn(f"FAIL  {path.name}", said)
                path.write_bytes(before)
        self.assertEqual(verify()[0], 0)
        self.assertEqual(run("git", "status", "--porcelain", cwd=repo, env=self.env).stdout, "")


class RecordsRepository(unittest.TestCase):
    """Records repositories as their owners make them: from the starter, and then used."""

    # What the guides tell you to run, in this order.
    CHECKS = ("bash records/tools/check_records.sh", "python3 -I records/tools/privacy_check.py",
              "python3 -I records/tools/tests/test_starter_tools.py")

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
                                               "LINT: rk_validate 1.0.3 PASS at 1a2b3c4\n"
                                               "RESULT: COMPLETE\nNEXT: 2027-02-12\n```\n")
        (records / "SEARCH_ALIASES.tsv").write_text("# subject\taliases\nsupplier\tAssam\n", encoding="utf-8")
        (records / "tools/sources.conf").write_text("uploads none this project has no uploads\n", encoding="utf-8")
        for cmd in (("rk_validate.py", "review", "--ledger", "RK-03", "--ref", "docs/supplier.md"),
                    ("route_answer.py", "ask", "tea-shop", "TEA-Q1", "--question", "Which blend comes first?"),
                    ("route_answer.py", "capture", "tea-shop", "TEA-Q1", "--answer", "Masala", "--ref", "msg-9"),
                    ("route_answer.py", "ask", "tea-shop", "TEA-Q2", "--question", "Which cups?")):
            self.do(repo, "python3", "-I", "records/tools/" + cmd[0], *cmd[1:])
        self.commit(repo, "a week of work")


class TestStarterRepositoryInUse(RecordsRepository):
    """REG-060: a records repository made from the starter failed the starter's own tests from its first day. They ran
    on a copy of its live records and expected the untouched examples, so its required GitHub check stayed red."""

    # Each of these guides names the CHECKS.
    GUIDES = ("docs/INSTALL.md", "starter-template/README.md", "starter-template/.github/workflows/records-ci.yml",
              "starter-template/records/ops/THREE_DAY_CHECK.md")
    SUITE = "starter-template/records/tools/tests/test_starter_tools.py"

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

    def test_reg076_a_clone_on_windows_passes_the_same_checks(self):
        """Its shell scripts broke at their first line, and no file had the checksum in records/SHA256SUMS."""
        repo, clone = self.new_repository("first"), self.tmp / "clone"
        self.do(repo, *CLONE_ON_WINDOWS, ".", str(clone))
        for cmd in self.CHECKS[:2]:
            self.do(clone, *cmd.split())

    def test_reg058_the_hook_checks_the_commits_of_an_adopted_copy(self):
        """The commit gate of the plugin with the tools that the starter ships, on what each commit will hold."""
        repo = self.new_repository("in-use")
        self.put_to_use(repo)
        ledger, token = "records/WORK_LEDGER.csv", "ghp" + "_" + "1234567890abcdefghijklmnopqrstuvwxyz1234"
        broken = f"echo 'RK-05,1,Print the menu,Done partial,Owner,x,2027-02-09' >> {ledger}; "
        sums = "bash records/tools/refresh_sums.sh > /dev/null; "
        for change, commit, code, words in [
                ("echo '# Menu' > docs/menu.md", "git add -A && git commit -qm 'the menu'", "", ""),
                ("echo '- Open at nine.' >> records/workstreams/tea-shop/STATE.md; " + sums,
                 "git commit -qam \"$(cat <<'EOF'\nOpening hours\n\nAs msg-9 says; git push later.\nEOF\n)\"",
                 "", ""),
                (broken, "git commit -am x", "RECORDS_CHECK_FAILED", "worktree"),
                (broken + sums, f"git -C docs commit -m x ../{ledger} ../records/SHA256SUMS",
                 "RECORDS_CHECK_FAILED", "RK-05"),
                (broken + sums + f"git add .; git show HEAD:{ledger} > {ledger}; " + sums, "git commit -m x",
                 "RECORDS_CHECK_FAILED", "RK-05"),
                (f"echo {token} > docs/key.md; git add docs; rm docs/key.md", "git commit -m x", "PRIVACY_CHECK_FAILED",
                 "docs/key.md:1"),
                (f"mkdir old; echo '# {token}' > old/rk_validate.py; git add old", "git commit -m x",
                 "PRIVACY_CHECK_FAILED", "old/rk_validate.py:1"),
                ("git rm -q records/tools/privacy_check.py; " + sums + "git add records", "git commit -m x",
                 "RECORDS_CHECK_MISSING", "privacy_check.py"),
                ("echo '# Prices' > docs/prices.md", sums + "git add -A; git commit -m x", "COMMIT_NOT_CHECKED",
                 "refresh_sums.sh")]:
            with self.subTest(change=change, commit=commit):
                self.do(repo, "bash", "-c", change)
                p = subprocess.run(
                    [sys.executable, str(ROOT / "plugins/rk-guard/hooks/rk_guard.py")], cwd=str(repo), text=True,
                    capture_output=True, timeout=60, env={**self.env, "RK_STATE_DIR": str(self.tmp / "state")},
                    input=json.dumps({"hook_event_name": "PreToolUse", "session_id": "commit", "cwd": str(repo),
                                      "tool_name": "Bash", "tool_input": {"command": commit}}))
                self.assertEqual(p.returncode, 2 if code else 0, p.stderr)
                self.assertIn(f"RK_GUARD[{code}]" if code else "", p.stderr)
                self.assertIn(words, p.stderr)
                self.assertNotIn(token, p.stderr)
                if not code:
                    self.do(repo, "bash", "-c", commit)
                self.do(repo, "bash", "-c", "git reset -q --hard && git clean -qfd")

    def test_reg066_one_question_id_rule_in_every_tool(self):
        """The same ids go through the validator with the registry, the router, the receipts and the dispatch gate. What
        is a question id of the workstream for one of them is one for all of them."""
        repo = self.new_repository("ids")
        registry = repo / "records/REGISTRY.md"
        routing = repo / "records/workstreams/example-store/QUESTION_ROUTING.csv"
        names, header = registry.read_text(encoding="utf-8"), routing.read_text(encoding="utf-8")
        self.assertIn("| `ST` |", names)

        def tool(name, *args):
            return run(sys.executable, "-I", "records/tools/" + name, *args, cwd=repo, env=self.env)

        def hook(send, text):
            p = subprocess.run([sys.executable, str(ROOT / "plugins/rk-guard/hooks/rk_guard.py")], text=True, timeout=60,
                               capture_output=True, cwd=str(repo), env={**self.env, "RK_STATE_DIR": str(self.tmp / "s")},
                               input=json.dumps({"hook_event_name": "PreToolUse", "session_id": "ids", "cwd": str(repo),
                                                 "tool_name": "mcp__hearthbot__" + send, "tool_input": {"text": text}}))
            return p.returncode

        for prefix, rest, valid in (
                ("ST", "-Q1", True), ("ST", "-Q01", True), ("ST", "-Q0", True), ("A", "-Q1", True), ("UI2", "-Q1", True),
                ("G3D", "-Q12", True), ("FY26", "-Q1", True), ("ABCDEFGH", "-Q1", True), ("ABCDEFGHI", "-Q1", False),
                ("REG", "-Q1", False), ("D", "-Q2", False), ("Q", "-Q1", False), ("BF", "-Q1", False), ("V", "-Q1", False),
                ("2B", "-Q1", False), ("st", "-Q1", False), ("ST", "-q1", False), ("ST", "-D1", False),
                ("ST", "-Q", False), ("ST", "-Q1a", False), ("ST", "-Q-1", False), ("", "Q-01", False)):
            qid = prefix + rest
            with self.subTest(id=qid):
                registry.write_text(names.replace("| `ST` |", f"| `{prefix or 'ST'}` |"), encoding="utf-8")
                routing.write_text(header, encoding="utf-8")
                asked = tool("route_answer.py", "ask", "example-store", qid, "--question", "Which one?")
                self.assertEqual(routing.read_text(encoding="utf-8") != header, asked.returncode == 0, asked.stderr)
                routing.write_text(header + f"{qid},1,Which one?,Open,,,2027-02-10\n", encoding="utf-8")
                found = json.loads(tool("rk_validate.py", "check", "--no-branches", "--json").stdout)["findings"]
                verdicts = {
                    "validator": not any(f["code"] == "ROUTING_ID" for f in found),
                    "router": asked.returncode == 0,
                    "receipt": hook("post_message", f"Reconciled. RECEIPT x/{qid} v1 RECONCILED msg-1") == 0}
                if rest in ("-Q1", "-Q2"):
                    verdicts["registry"] = not any("bad or reserved prefix" in f["message"] for f in found)
                if valid:
                    verdicts["dispatch"] = hook("message_thread", f"{qid}: yes. ZZ-Q9: no.") == 2
                self.assertEqual(verdicts, dict.fromkeys(verdicts, valid))

    def test_reg060_fixture_matches_the_template_examples(self):
        """The tool tests bring their own example records: the ones the starter ships, byte for byte."""
        shipped = {rel[len("records/"):]: path.read_bytes() for rel, path in self.starter_files()
                   if rel.startswith("records/") and not rel.startswith(("records/tools/", "records/SHA256SUMS"))}
        self.assertIn("workstreams/example-store/STATE.md", shipped)
        examples = runpy.run_path(str(ROOT / self.SUITE)).get("EXAMPLE_RECORDS", {})
        self.assertEqual(sorted(examples), sorted(shipped))
        self.assertEqual([name for name in shipped if examples[name].encode("utf-8") != shipped[name]], [],
                         f"starter-template/records/ and EXAMPLE_RECORDS in {self.SUITE} must stay the same")


class TestReg061RecordsCI(RecordsRepository):
    """REG-061: only the pull request's own copies of the checks judged it, so one that changed them graded itself.

    The scripts of records-ci.yml run here as GitHub runs them for a pull request: in a clone with every branch, on the
    merge of the pull request into main, with `bash -e`, one after the other until one fails."""

    WORKFLOW = "starter-template/.github/workflows/records-ci.yml"
    VALIDATOR = str(ROOT / "starter-template/records/tools/rk_validate.py")
    TOOLS = ("rk_validate.py", "privacy_check.py")

    def setUp(self):
        super().setUp()
        self.repo = self.new_repository("records")
        self.put_to_use(self.repo)

    def steps(self):
        """The steps that run a script: [{"name": ..., "if": ..., "env": {...}, "run": ...}]."""
        steps, part = [], ""
        text = (ROOT / self.WORKFLOW).read_text(encoding="utf-8")
        for line in text.split("\n    steps:\n")[1].splitlines():
            if line.startswith("      - "):
                steps.append({"name": "", "if": "", "env": {}, "run": ""})
                line = "        " + line[8:]
            if part == "run" and (line.startswith(" " * 10) or not line):
                steps[-1]["run"] += line[10:] + "\n"
            elif line.startswith(" " * 10) and part == "env":
                name, value = line.strip().split(": ", 1)
                steps[-1]["env"][name] = value
            elif re.match(r" {8}\w", line):
                part, _, value = line.strip().partition(":")
                if value.strip() not in ("", "|"):
                    steps[-1][part] = value.strip()
        return [step for step in steps if step["run"]]

    def save(self, repo, message):
        """A commit with fresh checksums. The tools in REPO do not make them: a test may have broken those."""
        self.do(repo, "python3", "-I", self.VALIDATOR, "refresh-sums")
        self.do(repo, "git", "add", "-A")
        self.do(repo, "git", "commit", "-q", "-m", message)

    def github(self, change, base="main", before="true"):
        """What GitHub finds in a pull request that makes CHANGE (a shell text), or in a push of it when BASE is "":
        (the name of the step that fails or "", what the steps printed). BEFORE runs in the clone in front of them."""
        clone = Path(tempfile.mkdtemp(prefix="run_", dir=str(self.tmp)))
        runner = Path(tempfile.mkdtemp(prefix="runner_", dir=str(self.tmp)))
        self.do(clone, "git", "clone", "-q", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                str(self.repo), ".")
        self.do(clone, "git", "checkout", "-q", "-b", "change")
        self.do(clone, "bash", "-ec", change)
        self.save(clone, "change")
        if base:
            self.do(clone, "git", "update-ref", "refs/remotes/origin/change", "change")
            self.do(clone, "git", "checkout", "-q", "--detach", "origin/main")
            self.do(clone, "git", "merge", "-q", "--no-ff", "-m", "merge", "change")
        self.do(clone, "git", "rm", "-r", "-q", "--cached", ".")
        self.do(clone, "git", "reset", "-q", "--hard")   # writes every file, as a fresh checkout does
        self.do(clone, "bash", "-ec", before)
        values = {"${{ github.base_ref }}": base}
        conditions = {"": True, "github.event_name == 'pull_request'": bool(base)}
        env, said = {**self.env, "RUNNER_TEMP": str(runner)}, ""
        for step in self.steps():
            if not conditions[step["if"]] or self.CHECKS[2] in step["run"]:
                continue   # test_reg060_starter_suite_passes_on_an_adopted_copy runs the suite
            for name in ("GITHUB_ENV", "GITHUB_PATH"):
                (runner / name).write_text("", encoding="utf-8")
                env[name] = str(runner / name)
            (runner / "step.sh").write_text(step["run"], encoding="utf-8")
            p = run("bash", "-e", str(runner / "step.sh"), cwd=clone,
                    env={**env, **{name: values[value] for name, value in step["env"].items()}})
            said += p.stdout + p.stderr
            if p.returncode:
                return step["name"], said
            # what a step writes into these files counts for the steps behind it
            env.update(line.split("=", 1) for line in (runner / "GITHUB_ENV").read_text(encoding="utf-8").splitlines())
            for folder in (runner / "GITHUB_PATH").read_text(encoding="utf-8").splitlines():
                env["PATH"] = folder + os.pathsep + env["PATH"]
        return "", said

    def test_reg061_records_ci_runs_the_base_branch_validator(self):
        marks = [f"this is the {name} of main" for name in self.TOOLS]
        for name, mark in zip(self.TOOLS, marks):
            path, line = self.repo / "records/tools" / name, "from __future__ import annotations\n"
            text = path.read_text(encoding="utf-8")
            self.assertEqual(text.count(line), 1)
            path.write_text(text.replace(line, f"{line}print({mark!r}, flush=True)\n"), encoding="utf-8")
        self.save(self.repo, "main has tools of its own")
        old_tools = "git checkout -q HEAD~1 -- records/tools"
        failed, said = self.github(old_tools)
        self.assertEqual(failed, "", said)
        self.assertEqual([mark for mark in marks if mark not in said], [], said)
        failed, said = self.github(old_tools, base="")
        self.assertEqual((failed, [mark for mark in marks if mark in said]), ("", []), said)
        first = self.steps()[0]["name"]
        failed, said = self.github(old_tools, before="git update-ref -d refs/remotes/origin/main")
        self.assertEqual(failed, first, said)

    def test_reg061_a_base_without_the_tools_is_named(self):
        """The pull request that brings the tools in has a base without them. The very first one brings the records
        as well, and no validator of main is there to judge them by older rules."""
        with_tools = self.do(self.repo, "git", "rev-parse", "HEAD").stdout.strip()
        validator, privacy = ("records/tools/" + name for name in self.TOOLS)
        for missing, named, together in (((validator, privacy), self.TOOLS, True), ((validator,), self.TOOLS[:1], True),
                                         ((privacy,), self.TOOLS[1:], False),
                                         (("records", ".github"), self.TOOLS, True)):
            with self.subTest(missing=missing):
                self.do(self.repo, "git", "reset", "-q", "--hard", with_tools)
                self.do(self.repo, "git", "rm", "-q", "-r", *missing)
                self.do(self.repo, "git", "commit", "-q", "-m", "main lacks them")
                for change, passes in (("", True), ("echo '- Open at nine.' >> records/workstreams/tea-shop/STATE.md",
                                                    together)):
                    failed, said = self.github(f"git checkout -q {with_tools} -- .; {change}")
                    self.assertEqual(failed, "" if passes else self.steps()[0]["name"], said)
                    self.assertEqual([line.split(":")[0] for line in said.splitlines() if line.startswith("COVERAGE ")],
                                     ["COVERAGE " + name for name in named], said)

    def test_reg061_a_stubbed_check_cannot_pass_failing_records(self):
        tools = "records/tools/"
        shell, python = "printf '#!/bin/sh\\nexit 0\\n' > ", "echo 'raise SystemExit(0)' > "
        stub = {"check": f"{shell}{tools}check_records.sh; ", "validator": f"{python}{tools}rk_validate.py; ",
                "privacy": f"{python}{tools}privacy_check.py; ",
                # the machine of the steps behind it gets a python3 that finds nothing
                "path": "mkdir bin; " + shell + "bin/python3; chmod +x bin/python3; "
                        f"echo 'echo \"$PWD/bin\" >> \"$GITHUB_PATH\"' > {tools}check_records.sh; "}
        stale = ("echo 'Darjeeling, 5 kg a month.' >> docs/supplier.md; ", "STALE_EVIDENCE: RK-03")
        key = (f"echo {'ghp' + '_' + '1234567890abcdefghijklmnopqrstuvwxyz1234'} > docs/key.md; ",
               "SECRET_DETECTED: docs/key.md:1")
        gone = ("grep -v ^RK-03, records/EVIDENCE.csv > new; mv new records/EVIDENCE.csv; ", "EVIDENCE_REMOVED: RK-03")
        for stubs, *faults in [
                (["check"], stale), (["validator"], stale), (["privacy"], key), (["path"], stale), (["path"], key),
                (["check"], gone), (["check", "validator", "privacy"], stale, key)]:
            with self.subTest(stubs=stubs, faults=[words for _, words in faults]):
                failed, said = self.github("".join([stub[name] for name in stubs] + [change for change, _ in faults]))
                self.assertEqual(failed, self.steps()[0]["name"], said)
                self.assertEqual([words for _, words in faults if words not in said], [], said)

    def test_reg061_tool_and_record_changes_are_separate(self):
        """The tools of main would judge records that follow the rules of the new ones."""
        tool = "echo '# a note' >> records/tools/route_answer.py; "
        record = "echo '- Open at nine.' >> records/workstreams/tea-shop/STATE.md; "
        other = "echo '# a note' >> .github/workflows/records-ci.yml; echo '# Prices' > docs/prices.md; "
        moved = "git mv records/SEARCH_ALIASES.tsv records/tools/SEARCH_ALIASES.tsv"
        renamed = "git mv records/SEARCH_ALIASES.tsv records/ALIASES.tsv"
        for change, both in [
                (tool, ()), (record, ()), (other, ()), (tool + other, ()), (record + other, ()),
                (tool + record, ("records/tools/route_answer.py", "records/workstreams/tea-shop/STATE.md")),
                (moved, ("records/tools/SEARCH_ALIASES.tsv", "records/SEARCH_ALIASES.tsv")),
                (tool + renamed, ("records/tools/route_answer.py", "records/SEARCH_ALIASES.tsv",
                                  "records/ALIASES.tsv"))]:
            with self.subTest(change=change):
                failed, said = self.github(change)
                self.assertEqual(failed, self.steps()[0]["name"] if both else "", said)
                self.assertEqual([name for name in both if name not in said.splitlines()], [], said)
        # what main got after the pull request was merged into it for this run is no change of the pull request
        failed, said = self.github(tool, before=f"""
            merged=$(git rev-parse HEAD)
            git checkout -q --detach origin/main
            {record}
            python3 -I '{self.VALIDATOR}' refresh-sums
            git commit -q -a -m 'main has moved on'
            git update-ref refs/remotes/origin/main HEAD
            git checkout -q --detach "$merged" """)
        self.assertEqual(failed, "", said)

    def test_reg061_the_committed_files_count(self):
        """A checkout can write other bytes than were committed, and only the committed ones get into main."""
        failed, said = self.github("echo '*.md text eol=crlf' >> .gitattributes",
                                   before="grep -q $'\r' docs/supplier.md")
        self.assertEqual(failed, "", said)

    def test_reg061_the_files_that_check_have_an_owner(self):
        """Nothing in a run can stop a pull request that takes a step out of the workflow, so a person has to look."""
        workflow = (ROOT / self.WORKFLOW).read_text(encoding="utf-8")
        self.assertIn("\n  pull_request:\n", workflow)
        self.assertNotIn("pull_request_target", workflow)   # it would run with a token that may write
        self.assertRegex(workflow, r"\npermissions:\n  contents: read\n\n")
        self.assertIn("persist-credentials: false", workflow)
        self.assertNotRegex(workflow, r"python3 (?!-I )")   # variables and files beside a script could change it
        owners = [line.split() for line in (ROOT / "starter-template/.github/CODEOWNERS").read_text(
            encoding="utf-8").splitlines() if line and not line.startswith("#")]
        paths = {path for path, *_ in owners}
        self.assertEqual(paths, {"/records/tools/", "/.github/", "/REVIEW.md"})
        # no account can have this name, so nobody owns the files of a new repository by accident
        self.assertEqual({tuple(names) for _, *names in owners}, {("@YOUR_GITHUB_NAME",)})
        review = (ROOT / "starter-template/REVIEW.md").read_text(encoding="utf-8")
        for name in ("`records/tools/`", "`.github/`"):
            self.assertIn(name, review)
        for guide in ("docs/INSTALL.md", "starter-template/README.md"):
            self.assertIn("CODEOWNERS", (ROOT / guide).read_text(encoding="utf-8"), guide)


if __name__ == "__main__":
    unittest.main(verbosity=2)
