#!/usr/bin/env python3
"""Fail when the canonical regression register names a test that does not exist (Codex RK-028, REG-026).

Reads plugins/rk-guard/REGRESSIONS.md. In its last column a bare `test_name` must be a test method in
plugins/rk-guard/tests/test_rk_guard.py, `starter: test_name` one in
starter-template/records/tools/tests/test_starter_tools.py and `repo: test_name` one in tests/test_repository.py
(checks that span components, Codex RK-066). IDs must be unique REG-NNN.
Also checks that the validator shipped in the plugin and the starter template are byte-identical.
Run from the repository root. Exit 0 = OK, 1 = problems found.
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REG = ROOT / "plugins/rk-guard/REGRESSIONS.md"
PLUGIN_TESTS = ROOT / "plugins/rk-guard/tests/test_rk_guard.py"
STARTER_TESTS = ROOT / "starter-template/records/tools/tests/test_starter_tools.py"
REPO_TESTS = ROOT / "tests/test_repository.py"
VALIDATORS = (ROOT / "plugins/rk-guard/validator/rk_validate.py", ROOT / "starter-template/records/tools/rk_validate.py")


def defs(path):
    return set(re.findall(r"^\s*def (test_\w+)\s*\(", path.read_text(encoding="utf-8"), re.M))


def main():
    problems, seen, checked = [], set(), 0
    suites = {"": defs(PLUGIN_TESTS), "starter": defs(STARTER_TESTS), "repo": defs(REPO_TESTS)}
    for line in REG.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^\|\s*(REG-\d+)\s*\|", line)
        if not m:
            continue
        rid = m.group(1)
        if not re.fullmatch(r"REG-\d{3}", rid) or rid in seen:
            problems.append(f"{rid}: bad or duplicate id")
        seen.add(rid)
        last = line.strip().split("|")[-2]
        for prefix, name in re.findall(r"`(?:(starter|repo):\s*)?(test_\w+)`", last):
            checked += 1
            if name not in suites[prefix]:
                problems.append(f"{rid}: {prefix + ' ' if prefix else ''}test {name} does not exist")
    a, b = (p.read_bytes() for p in VALIDATORS)
    if a != b:
        problems.append("plugins/rk-guard/validator/rk_validate.py and starter-template/records/tools/rk_validate.py differ")
    for p in problems:
        print("ERROR", p)
    print(f"{len(seen)} regression rows, {checked} test references, validator copies identical: {a == b}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
