#!/usr/bin/env python3
"""Look for private data in the files Git tracks, before they are published.

Usage: python3 -I tools/privacy_check.py [--summary] [--warn]

Reads every tracked file, and the text files inside tracked .zip files, and reports lines that hold:
  - a real-looking Claude platform id (cmsg_01..., chan_01..., session_01..., user_01...); invented ids in
    the tests do not start with 01 and are not reported
  - an e-mail address outside the reserved example domains
  - a home folder of a named person (/Users/<name>, /home/<name>, C:\\Users\\<name>); the generic
    sandbox folders /home/user, /home/runner, /home/oai and /home/claude are allowed
  - a Google Drive or Google Docs link to a specific file or folder
  - an access token or private key
  - any word listed in the environment variable PRIVACY_DENY (comma-separated, matched without regard to
    case). Keep that list out of the repository: in GitHub Actions, store it as a repository secret.

Exit 0: nothing found. Exit 1: findings, one per line as path:line: kind: excerpt. --summary prints counts
per file and kind instead of every line. --warn reports the same findings as GitHub Actions warnings and exits 0;
CI uses it only until the scrub before the public release is done. Standard library only; reads files, changes nothing.
"""
import os
import re
import subprocess
import sys
import zipfile

sys.dont_write_bytecode = True
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

ALLOWED_HOMES = {"user", "runner", "oai", "claude", "<name>", "name", "you", "username"}
EXAMPLE_MAIL = re.compile(r"@(example\.(com|org|net|invalid)|[a-z0-9.-]+\.invalid|users\.noreply\.github\.com|anthropic\.com)$", re.I)
CHECKS = [
    ("platform id", re.compile(r"\b(?:cmsg|chan|session|user|trig|msg)_01[A-Za-z0-9]{18,}\b")),
    ("e-mail", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")),
    ("home folder", re.compile(r"(?:/Users/|/home/|[A-Za-z]:\\\\?Users\\\\?)([A-Za-z0-9._-]+)")),
    ("drive link", re.compile(r"(?:drive|docs)\.google\.com/[^\s)\"'>]*?/(?:d|folders)/[A-Za-z0-9_-]{15,}")),
    ("token", re.compile(r"\b(?:ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|sk-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}|xox[abp]-[A-Za-z0-9-]{10,})")),
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
]


def tracked():
    out = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, capture_output=True, check=True).stdout
    return [p for p in out.decode("utf-8", "replace").split("\0") if p]


def texts(path):
    """(label, text) for a file, or for each text member of a zip file."""
    full = os.path.join(REPO, path)
    if not os.path.isfile(full):
        return
    if path.lower().endswith(".zip"):
        try:
            with zipfile.ZipFile(full) as z:
                for info in z.infolist():
                    if info.is_dir():
                        continue
                    data = z.read(info)
                    if b"\0" in data[:4096]:
                        continue
                    yield f"{path}!{info.filename}", data.decode("utf-8", "replace")
        except zipfile.BadZipFile:
            yield path, ""
        return
    with open(full, "rb") as f:
        data = f.read()
    if b"\0" in data[:4096]:
        return
    yield path, data.decode("utf-8", "replace")


def scan_line(line, deny):
    found = []
    for kind, rx in CHECKS:
        for m in rx.finditer(line):
            if kind == "e-mail" and EXAMPLE_MAIL.search(m.group(0)):
                continue
            if kind == "home folder" and m.group(1).lower() in ALLOWED_HOMES:
                continue
            found.append((kind, m.group(0)))
    low = line.lower()
    for word in deny:
        if word in low:
            found.append(("deny-list word", word))
    return found


def main():
    summary = "--summary" in sys.argv[1:]
    warn = "--warn" in sys.argv[1:]
    deny = [w.strip().lower() for w in os.environ.get("PRIVACY_DENY", "").split(",") if w.strip()]
    me = os.path.relpath(os.path.abspath(__file__), REPO)
    findings = []
    for path in tracked():
        if path == me:
            continue
        for label, text in texts(path):
            for n, line in enumerate(text.splitlines(), 1):
                for kind, hit in scan_line(line, deny):
                    findings.append((label, n, kind, hit))
    if not findings:
        print("privacy_check: nothing found in %d tracked files%s" % (len(tracked()), " (deny list: %d words)" % len(deny) if deny else ""))
        return 0
    if summary:
        counts = {}
        for label, _n, kind, _hit in findings:
            counts[(label, kind)] = counts.get((label, kind), 0) + 1
        for (label, kind), c in sorted(counts.items()):
            line = f"{label}: {kind}: {c}"
            print(f"::warning file={label.split('!')[0]}::privacy_check: {kind}: {c} line(s)" if warn else line)
    else:
        for label, n, kind, hit in findings:
            # a deny-list word is printed as its kind only, so the list itself does not end up in a public log
            print(f"{label}:{n}: {kind}" + ("" if kind == "deny-list word" else f": {hit[:80]}"))
    print(f"privacy_check: {len(findings)} finding(s)" + (" (reported as warnings; --warn)" if warn else ""))
    return 0 if warn else 1


if __name__ == "__main__":
    sys.exit(main())
