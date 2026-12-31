#!/usr/bin/env python3
"""Verify the release ZIPs, each on its own, before they are published.

Usage:
  python3 -I tools/verify_release.py --dist DIR [--python PATH ...] [--deny-file FILE] [--allow TEXT ...]
                                     [--positive-control DIR] [--report FILE]
  python3 -I tools/verify_release.py --historical VERSION --dist DIR [--github-json FILE] [--report FILE]

DIR holds what tools/build_release.py wrote: public-release.zip, rk-guard.zip, records-starter.zip,
chat-edition.zip, one skill-<name>.zip per chat-edition skill, and SHA256SUMS. The checks:

 1. SHA256SUMS names exactly those seven ZIPs and every digest matches.
 2. Strict privacy scan of every ZIP: each file's full text, each file name and the ZIP metadata (archive and entry
    comments, extra fields, timestamps, file types and modes). A finding is a real-looking platform id or
    claude.ai link, an e-mail address outside the example domains, a named home folder, a Google Drive link, a
    token or private key, an unreviewed uploaded-attachment link, a path into the private v1.x archive, a file that
    is not UTF-8 text, a nested ZIP, a cache file, or any word from the deny list. The deny list comes from
    --deny-file (one word per line) or the PRIVACY_DENY variable (comma-separated) and is matched without regard
    to case; keep it out of the repository. --allow removes an approved public text (for example the public
    repository's address) before deny words are matched. Findings print as kind and location only.
 3. Each ZIP is unpacked into its own new, empty temporary folder outside the repository and tested there with
    every --python interpreter (default: the one running this script):
      rk-guard        FILES.sha256 is the list of its files, and its hook names the same build; its own test suite,
                      with nothing else present
      records-starter made into a fresh Git repository, then check_records.sh, privacy_check.py and its test
                      suite with the clock set to 2026-12-12, 2026-12-14, 2026-12-15 and 2027-12-15
      chat-edition    the three skills are present, well formed and identical to the plugin's
      skill-<name>    one top-level folder, named like the skill, holding only SKILL.md and LICENSE
      public-release  no archive folder; build_release.py rebuilds all the ZIPs byte for byte from the unpacked
                      files; the plugin, starter and repository suites, check_regression_refs.py, record_demo.py,
                      record_results.py, readme_art.py and build_site.py (each regenerated, then --check) pass
 4. --positive-control DIR runs the same text scan over a folder known to hold private data (for example the
    private archive) and fails unless it finds something, so a scanner that has gone blind cannot pass.

--historical checks files that were published earlier: the tag v<VERSION> of this clone, unpacked into a temporary
folder, must build every one of them again, byte for byte, with the build tool of that tag. --github-json compares them
also with what GitHub says about the release: gh api repos/OWNER/REPO/releases/tags/v<VERSION> > FILE. Nothing is
downloaded.

Exit 0 when everything passes, 1 otherwise. Standard library only; changes nothing in DIR or the repository.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from collections import Counter

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import privacy_check  # noqa: E402  (tools/privacy_check.py: the same base checks CI runs on the repository)
from check_installed import list_fault, read_release, rk_build  # noqa: E402

SKILLS = ("record-keeping", "verify-facts", "roast")
DATES = ["2026-12-12", "2026-12-14", "2026-12-15", "2027-12-15"]
EXTRA_CHECKS = [
    ("platform id", re.compile(r"\b(?:cmsg|chan|session|user|trig|msg|file|toolu)_[A-Za-z0-9]{20,}\b")),
    ("claude.ai link", re.compile(r"claude\.ai/(?:code/)?(?:project|session|chat|share|artifact)s?/[A-Za-z0-9_-]{8,}")),
    ("attachment link", re.compile(r"github\.com/user-attachments/|user-images\.githubusercontent\.com")),
    ("archive path", re.compile("docs" + r"/archive/v\d")),   # a path to a file in the private v1.x archive
]
BAD_NAME_PARTS = {"__pycache__", ".git", ".DS_Store", "node_modules"}

RESULTS = []


def say(ok, what):
    RESULTS.append((ok, what))
    print(f"{'PASS' if ok else 'FAIL'}  {what}", flush=True)
    return ok


# ---------------------------------------------------------------- scanning

def load_deny(path):
    words = []
    if path:
        with open(path, encoding="utf-8") as f:
            words += [w.strip() for w in f if w.strip() and not w.startswith("#")]
    words += [w.strip() for w in os.environ.get("PRIVACY_DENY", "").split(",") if w.strip()]
    return [w.lower() for w in words]


def scan_text(text, deny, allow):
    """Kinds found in one text (a file's content or a name)."""
    kinds = []
    for line in text.splitlines() or [""]:
        for kind, _ in privacy_check.scan_line(line, []):
            kinds.append(kind)
        cleaned = line
        for a in allow:
            cleaned = re.sub(re.escape(a), " ", cleaned, flags=re.I)
        for kind, rx in EXTRA_CHECKS:
            if rx.search(cleaned):
                kinds.append(kind)
        low = cleaned.lower()
        for w in deny:
            if w in low:
                kinds.append("deny word")
    return kinds


def scan_zip(path, deny, allow):
    from build_release import release_date  # here, because --historical works without today's build tool
    date = release_date()
    findings = Counter()
    where = {}

    def add(kind, loc):
        findings[kind] += 1
        where.setdefault(kind, loc)

    with zipfile.ZipFile(path) as z:
        if z.comment:
            add("zip comment", "(archive)")
        for info in z.infolist():
            name = info.filename
            parts = name.split("/")
            if name.endswith("/"):
                add("folder entry", name)
            if name.startswith("/") or ".." in parts or "\\" in name:
                add("unsafe path", name)
            if BAD_NAME_PARTS & set(parts) or name.endswith((".pyc", ".pyo")):
                add("cache or VCS file", name)
            if name.lower().endswith((".zip", ".tar", ".gz", ".tgz", ".7z")):
                add("nested archive", name)
            if info.comment:
                add("entry comment", name)
            if info.extra:
                add("extra field", name)
            if tuple(info.date_time) != date:
                add("timestamp", name)
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                add("symlink", name)
            elif stat.S_IMODE(mode) not in (0o644, 0o755) or not stat.S_ISREG(mode):
                add("file mode", name)
            for kind in scan_text(name, deny, allow):
                add(kind, name + " (file name)")
            data = z.read(info)
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                add("not UTF-8 text", name)
                continue
            if "\0" in text:
                add("binary content", name)
            for kind in scan_text(text, deny, allow):
                add(kind, name)
    return findings, where


def scan_folder(root, deny, allow):
    findings = Counter()
    files = 0
    for dirpath, dirnames, filenames in os.walk(root):
        for name in filenames:
            path = os.path.join(dirpath, name)
            files += 1
            for kind in scan_text(os.path.relpath(path, root), deny, allow):
                findings[kind] += 1
            if name.lower().endswith(".zip"):
                try:
                    with zipfile.ZipFile(path) as z:
                        for info in z.infolist():
                            text = z.read(info).decode("utf-8", "replace")
                            for kind in scan_text(text, deny, allow):
                                findings[kind] += 1
                except zipfile.BadZipFile:
                    pass
                continue
            with open(path, "rb") as f:
                text = f.read().decode("utf-8", "replace")
            for kind in scan_text(text, deny, allow):
                findings[kind] += 1
    return files, findings


# ---------------------------------------------------------------- running

def run(cmd, cwd, env, timeout=1800):
    p = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)
    return p.returncode, (p.stdout + p.stderr)


def tail(out, n=15):
    return "\n".join("      " + line for line in out.strip().splitlines()[-n:])


def unpack(zip_path, parent):
    dest = tempfile.mkdtemp(prefix=os.path.basename(zip_path).replace(".zip", "") + "_", dir=parent)
    if os.listdir(dest):
        raise SystemExit(f"temporary folder {dest} is not empty")
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            if info.filename.endswith("/"):
                continue
            out = os.path.join(dest, *info.filename.split("/"))
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with open(out, "wb") as f:
                f.write(z.read(info))
            os.chmod(out, stat.S_IMODE(info.external_attr >> 16) or 0o644)
    return dest


def base_env(python, scratch):
    """A clean environment whose python3 is the interpreter under test."""
    bindir = tempfile.mkdtemp(prefix="bin_", dir=scratch)
    os.symlink(python, os.path.join(bindir, "python3"))
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("RK_", "PYTHON", "GIT_", "CLAUDE")) and k not in ("PF_DIR", "OWNER_INDEX", "UPLOADS_DIR",
                                                                                  "CHECK_RUN_BY", "PRIVACY_DENY")}
    env["PATH"] = bindir + os.pathsep + env.get("PATH", "")
    env["HOME"] = tempfile.mkdtemp(prefix="home_", dir=scratch)
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    for k, v in (("user.name", "release-check"), ("user.email", "release-check@example.invalid"),
                 ("init.defaultBranch", "main")):
        subprocess.run(["git", "config", "--global", k, v], env=env, check=True)
    return env


def pyver(python):
    return subprocess.run([python, "-c", "import sys;print('%d.%d.%d' % sys.version_info[:3])"],
                          capture_output=True, text=True).stdout.strip()


def unittest_ok(rc, out):
    m = re.search(r"^Ran (\d+) tests?", out, re.M)
    n = int(m.group(1)) if m else 0
    ok = rc == 0 and n > 0 and re.search(r"^OK\b", out, re.M) and "skipped" not in out.split("Ran ")[-1]
    return bool(ok), n


def check_rk_guard(zpath, pythons, scratch):
    d = unpack(zpath, scratch)
    say(sorted(os.listdir(d)) == sorted([".claude-plugin", "LICENSE", "README.md", "REGRESSIONS.md", "hooks", "skills",
                                         "tests", "validator", rk_build.LIST]),
        f"rk-guard: top level is the plugin folder plus LICENSE and {rk_build.LIST}")
    fault = list_fault(zpath)
    want = {"digest": rk_build.digest(read_release(zpath)[0]), "release_list": True, "differs": []}
    say(not fault, f"rk-guard: {fault or rk_build.LIST + ' is the list of its files, build ' + want['digest']}")
    for py in pythons:
        env = base_env(py, scratch)
        rc, out = run([py, "-I", "hooks/rk_guard.py", "--compat"], d, env)
        told = json.loads(out)["build"] if rc == 0 else {}
        say({k: told.get(k) for k in want} == want, f"rk-guard: the hook names the same build (Python {pyver(py)})") \
            or print(tail(out))
        rc, out = run([py, "-I", "tests/test_rk_guard.py"], d, env)
        ok, n = unittest_ok(rc, out)
        say(ok, f"rk-guard: {n} tests, all pass on Python {pyver(py)} with no sibling folders") or print(tail(out))


def check_starter(zpath, pythons, scratch):
    d = unpack(zpath, scratch)
    env0 = base_env(pythons[0], scratch)
    for cmd in (["git", "init", "-q"], ["git", "add", "-A"], ["git", "commit", "-q", "-m", "records starter 1.0.5"]):
        subprocess.run(cmd, cwd=d, env=env0, check=True)
    for py in pythons:
        env = base_env(py, scratch)
        env["CHECK_BRANCHES"] = "0"
        v = pyver(py)
        for date in DATES:
            e = dict(env, RK_NOW=date)
            rc, out = run(["bash", "records/tools/check_records.sh"], d, e)
            say(rc == 0 and out.rstrip().endswith("PASS"), f"records-starter: check_records.sh PASS on {date} (Python {v})") \
                or print(tail(out))
            rc, out = run([py, "-I", "records/tools/privacy_check.py"], d, e)
            say(rc == 0, f"records-starter: privacy_check.py clean on {date} (Python {v})") or print(tail(out))
            rc, out = run([py, "-I", "records/tools/tests/test_starter_tools.py"], d, e)
            ok, n = unittest_ok(rc, out)
            say(ok, f"records-starter: {n} tests, all pass on {date} (Python {v})") or print(tail(out))
        rc, out = run(["git", "status", "--porcelain"], d, env)
        say(rc == 0 and not out.strip(), f"records-starter: the checks and tests left the repository unchanged (Python {v})") \
            or print(tail(out))


def frontmatter(text):
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    return dict(re.findall(r"^(\w+):\s*(.+)$", m.group(1), re.M)) if m else {}


def check_chat(zpath, rk_zip, scratch):
    d = unpack(zpath, scratch)
    with zipfile.ZipFile(rk_zip) as z:
        plugin_skills = {n: z.read(n) for n in z.namelist() if n.startswith("skills/") and n.endswith("SKILL.md")}
    for skill in SKILLS:
        p = os.path.join(d, skill, "SKILL.md")
        if not say(os.path.isfile(p), f"chat-edition: {skill}/SKILL.md present"):
            continue
        with open(p, "rb") as f:
            data = f.read()
        fm = frontmatter(data.decode("utf-8"))
        say(fm.get("name") == skill and len(fm.get("description", "")) > 20,
            f"chat-edition: {skill} has a name and a description")
        say(plugin_skills.get(f"skills/{skill}/SKILL.md") == data, f"chat-edition: {skill} is identical to the plugin's")
    say(os.path.isfile(os.path.join(d, "LICENSE")), "chat-edition: LICENSE present")


def check_skill_zip(zpath, skill, chat_zip):
    """The file a chat user uploads: the skill's folder at the top, as in the chat edition, and nothing else."""
    with zipfile.ZipFile(zpath) as z, zipfile.ZipFile(chat_zip) as chat:
        names = sorted(z.namelist())
        say(names == [f"{skill}/LICENSE", f"{skill}/SKILL.md"] and
            z.read(f"{skill}/SKILL.md") == chat.read(f"{skill}/SKILL.md"),
            f"skill-{skill}: holds only {skill}/SKILL.md, as in the chat edition, and LICENSE")


def check_public(zpath, dist, pythons, scratch):
    d = unpack(zpath, scratch)
    tops = os.listdir(d)
    if not say(len(tops) == 1, "public-release: one top-level folder"):
        return
    root = os.path.join(d, tops[0])
    say(not os.path.exists(os.path.join(root, "docs", "archive")), "public-release: no archive folder under docs/")
    with open(os.path.join(root, "LICENSE"), encoding="utf-8") as f:
        lic = f.read()
    say(lic.startswith("MIT License") and "Polyperchon LLC" in lic, "public-release: MIT license, Polyperchon LLC")

    env = base_env(pythons[0], scratch)
    rebuild = tempfile.mkdtemp(prefix="rebuild_", dir=scratch)
    os.rmdir(rebuild)
    rc, out = run([pythons[0], "-I", "tools/build_release.py", "--out", rebuild], root, env)
    if say(rc == 0, "public-release: build_release.py runs from the unpacked files") or print(tail(out)):
        with open(os.path.join(dist, "SHA256SUMS")) as a, open(os.path.join(rebuild, "SHA256SUMS")) as b:
            say(a.read() == b.read(), "public-release: rebuilds all the ZIPs byte for byte (same SHA256SUMS)")

    for i, py in enumerate(pythons):
        env = base_env(py, scratch)
        v = pyver(py)
        suites = [("rk-guard plugin", ["plugins/rk-guard/tests/test_rk_guard.py"], "."),
                  ("records starter", ["records/tools/tests/test_starter_tools.py"], "starter-template"),
                  ("repository", ["tests/test_repository.py"], ".")]
        for label, args, cwd in suites:
            rc, out = run([py, "-I"] + args, os.path.join(root, cwd), env)
            ok, n = unittest_ok(rc, out)
            say(ok, f"public-release: {label} suite, {n} tests, all pass (Python {v})") or print(tail(out))
        rc, out = run([py, "-I", "tools/check_regression_refs.py"], root, env)
        say(rc == 0, f"public-release: check_regression_refs.py (Python {v})") or print(tail(out))
        rc, out = run([py, "-I", "tools/record_demo.py", "--check"], root, env)
        say(rc == 0, f"public-release: record_demo.py --check (Python {v})") or print(tail(out))
        if i == 0:
            rc, out = run([py, "-I", "tools/record_results.py", "--check"], root, env)
            say(rc == 0, f"public-release: record_results.py --check, every recorded test exists and passes (Python {v})") \
                or print(tail(out))
        for tool in ("readme_art.py", "build_site.py"):
            rc, out = run([py, "-I", "tools/" + tool], root, env)
            rc2, out2 = run([py, "-I", "tools/" + tool, "--check"], root, env)
            say(rc == 0 and rc2 == 0, f"public-release: {tool} builds, then --check passes, with no archive folder (Python {v})") \
                or print(tail(out + out2))


# ---------------------------------------------------------------- an old release

def check_historical(version, dist, github, scratch):
    """The published files of an old release are what its tag builds, and what GitHub says they are."""
    tag = "v" + version
    packed = os.path.join(scratch, "tag.zip")
    p = subprocess.run(["git", "archive", "--format=zip", "-o", packed, tag], cwd=REPO, capture_output=True, text=True)
    if not (say(p.returncode == 0, f"tag {tag} is in this clone") or print(tail(p.stderr))):
        return
    out = os.path.join(scratch, "built")
    rc, text = run([sys.executable, "-I", "tools/build_release.py", "--out", out], unpack(packed, scratch),
                   base_env(sys.executable, scratch))
    if not (say(rc == 0, f"the build tool of tag {tag} runs") or print(tail(text))):
        return
    built = {}
    for name in sorted(os.listdir(out)):
        with open(os.path.join(out, name), "rb") as f:
            built[name] = f.read()
        published = os.path.join(dist, name)
        data = b""
        if os.path.isfile(published):
            with open(published, "rb") as f:
                data = f.read()
        say(data == built[name], f"{name}: published as tag {tag} builds it, sha256 {hashlib.sha256(data).hexdigest()}")
    say(sorted(n for n in os.listdir(dist) if n.endswith(".zip")) == sorted(n for n in built if n.endswith(".zip")),
        "no other ZIP in the folder")
    if github:
        with open(github, encoding="utf-8") as f:
            listed = {a["name"]: a.get("digest") for a in json.load(f)["assets"]}
        say(listed == {n: "sha256:" + hashlib.sha256(data).hexdigest() for n, data in built.items()},
            f"GitHub names exactly these {len(built)} files, with the same SHA-256 ({', '.join(sorted(listed))})")


# ---------------------------------------------------------------- main

def finish(report):
    failed = [w for ok, w in RESULTS if not ok]
    summary = f"{len(RESULTS) - len(failed)} of {len(RESULTS)} checks pass"
    print(summary)
    if report:
        with open(report, "w", encoding="utf-8") as f:
            f.write("\n".join(f"{'PASS' if ok else 'FAIL'}  {w}" for ok, w in RESULTS) + "\n" + summary + "\n")
    sys.exit(1 if failed else 0)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dist", required=True)
    ap.add_argument("--python", action="append", default=[], help="interpreter to test with (repeatable)")
    ap.add_argument("--deny-file")
    ap.add_argument("--allow", action="append", default=[], help="approved public text, removed before deny words match")
    ap.add_argument("--positive-control", help="folder known to hold private data; the scan must find something")
    ap.add_argument("--report", help="also write the PASS/FAIL lines to this file")
    ap.add_argument("--historical", metavar="VERSION", help="check published files of this release against its tag")
    ap.add_argument("--github-json", metavar="FILE", help="with --historical: the release as GitHub's API describes it")
    a = ap.parse_args(argv)

    dist = os.path.abspath(a.dist)
    if a.historical:
        scratch = tempfile.mkdtemp(prefix="rk_release_history_")
        try:
            check_historical(a.historical, dist, a.github_json, scratch)
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
        finish(a.report)
    pythons = [os.path.abspath(shutil.which(p) or p) for p in (a.python or [sys.executable])]
    deny = load_deny(a.deny_file)
    print(f"deny list: {len(deny)} words; approved public texts: {len(a.allow)}")

    # 1. checksums
    with open(os.path.join(dist, "SHA256SUMS"), encoding="utf-8") as f:
        sums = [line.split("  ", 1) for line in f.read().splitlines() if line]
    zips = {}
    for digest, name in sums:
        with open(os.path.join(dist, name), "rb") as f:
            actual = hashlib.sha256(f.read()).hexdigest()
        say(actual == digest, f"SHA256SUMS: {name}")
        zips[name] = os.path.join(dist, name)
    names = sorted(zips)
    expected = sorted(["public-release.zip", "rk-guard.zip", "records-starter.zip", "chat-edition.zip"] +
                      [f"skill-{s}.zip" for s in SKILLS])   # no version in a name: pages link to the latest download
    if not say(names == expected and len(sums) == len(expected),
               f"SHA256SUMS: names exactly the {len(expected)} ZIPs ({', '.join(names)})"):
        sys.exit(1)   # the checks below open these files by name
    on_disk = sorted(n for n in os.listdir(dist) if n.endswith(".zip"))
    say(on_disk == names, "SHA256SUMS: no other ZIP in the folder")

    # 2. strict scan
    for name in names:
        findings, where = scan_zip(zips[name], deny, a.allow)
        with zipfile.ZipFile(zips[name]) as z:
            count = len(z.infolist())
        detail = "; ".join(f"{k} x{v} (first: {where[k]})" for k, v in sorted(findings.items()))
        say(not findings, f"strict privacy scan: {name}, {count} files and their names and metadata: "
                          f"{sum(findings.values())} findings" + (f" [{detail}]" if detail else ""))

    # 4. positive control
    if a.positive_control:
        files, found = scan_folder(a.positive_control, deny, a.allow)
        kinds = ", ".join(f"{k} {v}" for k, v in sorted(found.items()))
        say(sum(found.values()) > 0, f"positive control: the same scan finds {sum(found.values())} hits in "
                                     f"{files} files of the private folder ({kinds or 'none'})")

    # 3. isolated tests
    scratch = tempfile.mkdtemp(prefix="rk_release_verify_")
    try:
        rk, chat = zips["rk-guard.zip"], zips["chat-edition.zip"]
        check_rk_guard(rk, pythons, scratch)
        check_starter(zips["records-starter.zip"], pythons, scratch)
        check_chat(chat, rk, scratch)
        for skill in SKILLS:
            check_skill_zip(zips[f"skill-{skill}.zip"], skill, chat)
        check_public(zips["public-release.zip"], dist, pythons, scratch)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)

    finish(a.report)


if __name__ == "__main__":
    main()
