#!/usr/bin/env python3
"""Build the release ZIPs and SHA256SUMS from the reviewed file allowlist.

Usage: python3 -I tools/build_release.py --out DIR

Reads tools/release/ALLOWLIST and writes into DIR (which must be empty or not exist yet, and outside the
repository):
  public-release.zip           every "+" file, under record-keeping-memory-system-<version>/
  rk-guard.zip                 plugins/rk-guard/ at the top level, plus LICENSE and FILES.sha256, the list of the files
                               that decide what the plugin does; its SHA-256 is the build that every session names
  records-starter.zip          starter-template/ at the top level, plus LICENSE
  chat-edition.zip             chat-edition/ at the top level, plus LICENSE
  skill-<name>.zip             one per chat-edition skill, with the skill's folder at the top level and LICENSE inside
                               it, ready to upload in the Claude app
  SHA256SUMS                   one "<sha256>  <file>" line per ZIP

The names carry no version, so https://github.com/<owner>/<repo>/releases/latest/download/<file> always serves the
newest release (REG-082). The version is in the release's tag, in plugin.json and in public-release.zip's folder name.

The build stops if a file in the repository is on neither list of ALLOWLIST, if a listed file is missing, or if
the version is not the same everywhere. The ZIPs are reproducible: entries are sorted, every timestamp is the date
of the newest version in CHANGELOG.md, file modes are 0644 or 0755, and there are no comments, extra fields or folder
entries. In a Git clone the candidate files come from Git (tracked and untracked, not ignored); in an unpacked
public-release.zip they are the files on disk, so the release can rebuild itself byte for byte. Standard library only.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import zipfile

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from check_installed import rk_build  # noqa: E402
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ALLOWLIST = os.path.join(REPO, "tools", "release", "ALLOWLIST")
COMPONENTS = [
    # (zip name, source prefix in the repository)
    ("rk-guard.zip", "plugins/rk-guard/"),
    ("records-starter.zip", "starter-template/"),
    ("chat-edition.zip", "chat-edition/"),
]

SKILL_ZIP = ("skill-{name}.zip", "chat-edition/")   # one per chat-edition/<name>/SKILL.md


def fail(msg):
    print(f"build_release: {msg}", file=sys.stderr)
    sys.exit(1)


def release_date():
    """When the newest version came out, as CHANGELOG.md says. Python knows a compiled copy by the time and the size of
    its source, so the files of two releases must not have the same date."""
    with open(os.path.join(REPO, "CHANGELOG.md"), encoding="utf-8") as f:
        heading = re.search(r"^## \d+\.\d+\.\d+(.*)$", f.read(), re.M)
    try:
        return (*time.strptime(heading.group(1), " — %Y-%m-%d")[:3], 0, 0, 0)
    except (AttributeError, ValueError):
        fail("CHANGELOG.md: the newest version needs its date, as in: ## 1.0.3 — 2026-12-12")


def read_allowlist(path=ALLOWLIST):
    plus, minus = [], []
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            line = line.rstrip("\n")
            if not line.strip() or line.startswith("#"):
                continue
            if line[:2] == "+ ":
                plus.append(line[2:])
            elif line[:2] == "- ":
                minus.append(line[2:])
            else:
                fail(f"ALLOWLIST line {n}: start it with '+ ', '- ' or '#'")
    if len(set(plus)) != len(plus):
        fail("ALLOWLIST lists a file twice")
    return plus, minus


def candidate_files():
    if os.path.exists(os.path.join(REPO, ".git")):
        p = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                           cwd=REPO, capture_output=True)
        if p.returncode == 0:
            return sorted(f for f in p.stdout.decode("utf-8").split("\0") if f)
    out = []
    for dirpath, dirnames, filenames in os.walk(REPO):
        dirnames[:] = [d for d in dirnames if d not in (".git", "__pycache__")]
        for name in filenames:
            if name.endswith(".pyc") or name == ".DS_Store":
                continue
            out.append(os.path.relpath(os.path.join(dirpath, name), REPO).replace(os.sep, "/"))
    return sorted(out)


def excluded(path, minus):
    return any(path == m or (m.endswith("/") and path.startswith(m)) for m in minus)


def versions():
    """Every place that states the release version; they must agree."""
    def rd(rel):
        with open(os.path.join(REPO, rel), encoding="utf-8") as f:
            return f.read()
    found = {
        "plugin.json": json.loads(rd("plugins/rk-guard/.claude-plugin/plugin.json"))["version"],
        "marketplace.json": json.loads(rd(".claude-plugin/marketplace.json"))["plugins"][0]["version"],
        "VALIDATOR_VERSION": re.search(r'^VALIDATOR_VERSION = "([^"]+)"', rd("plugins/rk-guard/validator/rk_validate.py"), re.M).group(1),
        "HOOK_VERSION": re.search(r'^HOOK_VERSION = "([^"]+)"', rd("plugins/rk-guard/hooks/rk_guard.py"), re.M).group(1),
        "CHANGELOG": re.search(r"^## (\d+\.\d+\.\d+)", rd("CHANGELOG.md"), re.M).group(1),
    }
    if len(set(found.values())) != 1:
        fail(f"versions differ: {found}")
    return found["plugin.json"]


def mode_of(rel):
    return 0o755 if os.access(os.path.join(REPO, rel), os.X_OK) else 0o644


def write_zip(path, entries):
    """entries: list of (name in zip, repository path), or the content itself as bytes instead of the path."""
    names = [n for n, _ in entries]
    if len(set(names)) != len(names):
        fail(f"{os.path.basename(path)}: duplicate entry")
    date = release_date()
    with zipfile.ZipFile(path, "w") as z:
        for name, rel in sorted(entries):
            info = zipfile.ZipInfo(name, date_time=date)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            written = isinstance(rel, bytes)
            info.external_attr = (0o100000 | (0o644 if written else mode_of(rel))) << 16
            if not written:
                with open(os.path.join(REPO, rel), "rb") as f:
                    rel = f.read()
            z.writestr(info, rel, compresslevel=9)
    return path


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def build(out):
    plus, minus = read_allowlist()
    files = candidate_files()
    unknown = [f for f in files if f not in plus and not excluded(f, minus)]
    if unknown:
        fail("not reviewed (add each to ALLOWLIST with '+' or '-'): " + ", ".join(unknown))
    listed_out = [f for f in plus if excluded(f, minus)]
    if listed_out:
        fail("listed as both published and left out: " + ", ".join(listed_out))
    missing = [f for f in plus if not os.path.isfile(os.path.join(REPO, f))]
    if missing:
        fail("listed but missing: " + ", ".join(missing))
    for f in plus:
        parts = f.split("/")
        if f.startswith("/") or ".." in parts or "__pycache__" in parts or f.endswith((".pyc", ".zip")):
            fail(f"not allowed in a release: {f}")
    if "LICENSE" not in plus:
        fail("LICENSE must be published")
    v = versions()

    out = os.path.abspath(out)
    if os.path.commonpath([out, REPO]) == REPO:
        fail("--out must be outside the repository")
    if os.path.exists(out) and os.listdir(out):
        fail(f"--out {out} is not empty")
    os.makedirs(out, exist_ok=True)

    built = []
    top = f"record-keeping-memory-system-{v}/"
    built.append(write_zip(os.path.join(out, "public-release.zip"), [(top + f, f) for f in plus]))
    for zname, prefix in COMPONENTS:
        entries = [(f[len(prefix):], f) for f in plus if f.startswith(prefix)]
        entries.append(("LICENSE", "LICENSE"))
        if prefix == "plugins/rk-guard/":
            runs = {name: sha256(os.path.join(REPO, rel)) for name, rel in entries if rk_build.counts(name)}
            entries = [e for e in entries if e[0] != rk_build.LIST]  # the repository's is that of the last release
            entries.append((rk_build.LIST, rk_build.listing(runs).encode("utf-8")))
        built.append(write_zip(os.path.join(out, zname), entries))
    pattern, prefix = SKILL_ZIP
    for name in sorted(f[len(prefix):-len("/SKILL.md")] for f in plus if f.startswith(prefix) and f.endswith("/SKILL.md")):
        entries = [(f[len(prefix):], f) for f in plus if f.startswith(f"{prefix}{name}/")]
        entries.append((f"{name}/LICENSE", "LICENSE"))
        built.append(write_zip(os.path.join(out, pattern.format(name=name)), entries))
    with open(os.path.join(out, "SHA256SUMS"), "w", encoding="utf-8", newline="\n") as f:
        for path in built:
            f.write(f"{sha256(path)}  {os.path.basename(path)}\n")
    for path in built:
        with zipfile.ZipFile(path) as z:
            print(f"{os.path.basename(path)}: {len(z.infolist())} files, {os.path.getsize(path)} bytes")
    print(f"SHA256SUMS: {len(built)} files; version {v}; {len(plus)} published, "
          f"{len([f for f in files if excluded(f, minus)])} left out")
    print(f"rk-guard {v}, build {rk_build.digest(runs)}")
    return built


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", required=True, help="empty folder outside the repository")
    a = ap.parse_args(argv)
    build(a.out)


if __name__ == "__main__":
    main()
