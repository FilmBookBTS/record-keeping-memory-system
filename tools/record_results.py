#!/usr/bin/env python3
"""Record which tests exist in this copy of the code and whether they pass (Codex RK-075).

Usage: python3 -I tools/record_results.py          run the three suites, write
                                                    docs/examples/test-results-candidate.json
       python3 -I tools/record_results.py --check  without running anything: exit 1 if the candidate is not about
                                                    the version and the build of the plugin in this copy (REG-069), if
                                                    it does not list exactly the three suites and their test methods,
                                                    if any recorded result is not a pass (--inventory-only: without
                                                    that; used by tests/test_repository.py, itself one of the suites),
                                                    or if a published record below is not the released one
       python3 -I tools/record_results.py --publish  for a release: make the candidate the record of this version. Only
                                                    if it passes --check and the version has no record yet
The records (REG-056):
  docs/examples/test-results-X.Y.Z.json      the results published with release X.Y.Z. Frozen: this tool never changes
                                             one, and --check compares its SHA-256 with RELEASES below. The README, its
                                             graphic and the walkthrough page show the newest one.
  docs/examples/test-results-candidate.json  the tests in this copy of the code, marked "published": false.
One recording is enough. The candidate is written first with every test as "not-run", because the repository suite looks
at it while it runs. A recording that breaks off therefore claims nothing.

The suites: the rk-guard plugin (plugins/rk-guard/tests/test_rk_guard.py), the records starter
(starter-template/records/tools/tests/test_starter_tools.py) and the repository-level checks
(tests/test_repository.py). Standard library only.
"""
import ast
import hashlib
import json
import os
import re
import subprocess
import sys

sys.dont_write_bytecode = True
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tools"))
from check_installed import MANIFEST, rk_build, version  # noqa: E402
PLUGIN = os.path.join(REPO, "plugins", "rk-guard")
EXAMPLES = os.path.join(REPO, "docs", "examples")
OUT = os.path.join(EXAMPLES, "test-results-candidate.json")
# The SHA-256 of the record of each release, as in its tag, oldest first
RELEASES = {
    "1.0.3": "cf8231300beb928ab6f2a06a357efdbc8726f19b7d2bb7f192396d8c75455c8b",
    "1.0.4": "d2747bde27992987756b3394b994da9bd06d38ad8424d848e04038b04fe32909",
    "1.0.5": "220a42f7a45683b7cab7886f0680b1b4d3df237c990243477d6e18e97f94c722",
}


def record_of(version):
    return os.path.join(EXAMPLES, f"test-results-{version}.json")


NEWEST = record_of(list(RELEASES)[-1])
SUITES = [
    ("rk-guard plugin", "plugins/rk-guard/tests/test_rk_guard.py", "plugins/rk-guard"),
    ("records starter", "starter-template/records/tools/tests/test_starter_tools.py", "starter-template"),
    ("repository", "tests/test_repository.py", "."),
]


def inventory(path):
    tree = ast.parse(open(os.path.join(REPO, path), encoding="utf-8").read())
    names = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            names += [f.name for f in node.body if isinstance(f, ast.FunctionDef) and f.name.startswith("test_")]
    return sorted(names)


RUNNER = r"""
import importlib.util, json, sys, unittest
path, out = sys.argv[1], sys.argv[2]
spec = importlib.util.spec_from_file_location("suite_under_test", path)
mod = importlib.util.module_from_spec(spec)
sys.modules["suite_under_test"] = mod
spec.loader.exec_module(mod)
res = {}
class R(unittest.TextTestResult):
    def addSuccess(self, t): super().addSuccess(t); res[t._testMethodName] = "pass"
    def addFailure(self, t, e): super().addFailure(t, e); res[t._testMethodName] = "fail"
    def addError(self, t, e): super().addError(t, e); res[getattr(t, "_testMethodName", str(t))] = "error"
    def addSkip(self, t, r): super().addSkip(t, r); res[t._testMethodName] = "skipped"
suite = unittest.defaultTestLoader.loadTestsFromModule(mod)
ok = unittest.TextTestRunner(resultclass=R, verbosity=1).run(suite).wasSuccessful()
json.dump(res, open(out, "w"))
sys.exit(0 if ok else 1)
"""


def run_suite(path, cwd):
    import tempfile
    env = {k: v for k, v in os.environ.items() if not k.startswith("RK_")}
    fd, out = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    try:
        p = subprocess.run([sys.executable, "-I", "-c", RUNNER, os.path.join(REPO, path), out],
                           cwd=os.path.join(REPO, cwd), capture_output=True, text=True, env=env, timeout=1800)
        with open(out, encoding="utf-8") as f:
            results = json.load(f) if os.path.getsize(out) else {}
    finally:
        os.unlink(out)
    if p.returncode != 0:
        sys.stderr.write(p.stderr[-4000:])
    return sorted(results.items()), p.returncode


def this_build():
    """The version and the build of the plugin in this copy (REG-069)."""
    with open(os.path.join(PLUGIN, MANIFEST), "rb") as f:
        return {"version": version(f.read()), "build": rk_build.digest(rk_build.files(PLUGIN))}


def sha256(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def published_problem():
    """Why a published record is not the released one, or None."""
    for version, digest in RELEASES.items():
        rel = os.path.relpath(record_of(version), REPO)
        try:
            if sha256(record_of(version)) != digest:
                return f"the published record {rel} was changed; restore it from tag v{version}"
        except OSError:
            return f"the published record {rel} is missing; restore it from tag v{version}"
    known = {os.path.basename(record_of(version)) for version in RELEASES}
    for name in sorted(os.listdir(EXAMPLES)):
        if re.fullmatch(r"test-results-\d.*\.json", name) and name not in known:
            return f"RELEASES in tools/record_results.py does not know the published record {name}"
    return None


def candidate_problems(inventory_only):
    """(problems, number of tests recorded) for the candidate record: exactly SUITES, in order (REG-057)."""
    rel = os.path.relpath(OUT, REPO)
    try:
        with open(OUT, encoding="utf-8") as f:
            data = json.load(f)
    except OSError:
        return [f"the candidate record {rel} is missing"], 0
    except ValueError:
        return [f"the candidate record {rel} is not valid JSON"], 0
    if not isinstance(data, dict) or not isinstance(data.get("suites"), list):
        return [f"the candidate record {rel} has no list of suites"], 0
    problems = []
    if data.get("published") is not False:
        problems.append("the candidate record is not marked unpublished (\"published\": false)")
    is_about, here = (f"rk-guard {told.get('version', '?')}, build {told.get('build', '?')}"
                      for told in (data, this_build()))
    if is_about != here:
        problems.append(f"the candidate record is about {is_about}, but this copy is {here}")
    want = [(label, path) for label, path, _cwd in SUITES]
    got = [(s.get("suite"), s.get("path")) if isinstance(s, dict) else None for s in data["suites"]]
    if got != want:
        problems.append("the candidate record must list exactly these suites, in this order: "
                        + ", ".join(label for label, _path in want))
        return problems, 0
    total = 0
    for (label, path, _cwd), rec in zip(SUITES, data["suites"]):
        tests = rec.get("tests")
        if not isinstance(tests, list) or not all(
                isinstance(t, list) and len(t) == 2 and all(isinstance(x, str) for x in t) for t in tests):
            problems.append(f"{label}: tests must be a list of [name, result] pairs")
            continue
        total += len(tests)
        if [n for n, _ in tests] != inventory(path):
            problems.append(f"{label}: recorded tests differ from the test methods in {path}")
        bad = [n for n, r in tests if r != "pass"]
        if bad and not inventory_only:
            problems.append(f"{label}: not passing: {', '.join(bad)}")
    return problems, total


def write(record, path=OUT):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(record, f, indent=1)
        f.write("\n")


def publish():
    """The candidate becomes the record of its version, which nothing changes from then on."""
    version = this_build()["version"]
    path = record_of(version)
    rel = os.path.relpath(path, REPO)
    problems, _total = candidate_problems(False)
    if os.path.exists(path):
        problems.append(f"{rel} exists already, and a published record never changes")
    for p in problems:
        print("record_results:", p)
    if problems:
        sys.exit(1)
    with open(OUT, encoding="utf-8") as f:
        record = json.load(f)
    record.update(published=True, note=f"The results published with release {version}, written by tools/record_results.py.")
    write(record, path)
    print(f"wrote {rel}\nThree files have to name it now.\nRELEASES in tools/record_results.py, and with the same digest "
          f"PUBLISHED in tests/test_repository.py:\n    \"{version}\": \"{sha256(path)}\",\n"
          f"tools/release/ALLOWLIST:\n    + {rel}")


def main():
    if "--publish" in sys.argv[1:]:
        return publish()
    if "--check" in sys.argv[1:]:
        frozen = published_problem()
        if frozen:
            print("record_results:", frozen)
            sys.exit(1)
        problems, total = candidate_problems("--inventory-only" in sys.argv[1:])
        for p in problems:
            print("record_results:", p)
        if problems:
            print("record_results: run python3 -I tools/record_results.py")
            sys.exit(1)
        print("record_results: %d tests recorded, %s" % (
            total, "names only" if "--inventory-only" in sys.argv[1:] else "all passing"))
        return
    about = this_build()
    out = {"published": False,
           "note": "Unpublished candidate, written by tools/record_results.py from this copy of the code. "
                   f"The published results are in {os.path.basename(NEWEST)}.",
           **about,
           "suites": [{"suite": label, "path": path, "tests": [(n, "not-run") for n in inventory(path)]}
                      for label, path, _cwd in SUITES]}
    write(out)
    failed = False
    for suite, (label, path, cwd) in zip(out["suites"], SUITES):
        tests, rc = run_suite(path, cwd)
        missing = sorted(set(inventory(path)) - {n for n, _ in tests})
        tests += [(n, "not-run") for n in missing]
        failed |= rc != 0 or bool(missing)
        suite["tests"] = sorted(tests)
        print(f"{label}: {sum(1 for _, r in tests if r == 'pass')} of {len(tests)} pass")
    write(out)
    print("wrote", os.path.relpath(OUT, REPO))
    if this_build() != about:
        print("record_results: the plugin changed while the tests ran; record again")
        failed = True
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
