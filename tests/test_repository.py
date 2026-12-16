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
  - docs/examples/test-results-1.0.3.json lists exactly the tests that exist, all passing (RK-075).

Standard library only. Run from anywhere: python3 -I tests/test_repository.py
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = "1.0.3"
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

    def test_readme_test_counts_match_the_recorded_results(self):
        data = json.loads((ROOT / "docs/examples/test-results-1.0.3.json").read_text(encoding="utf-8"))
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
