#!/usr/bin/env python3
"""Blocking privacy & secrets scanner for records/ repositories.

Positive allowlist (RK-058): a private records repository holds reviewed text only. Every file must have an
allowed text extension (or be one of the allowed extensionless names), decode as UTF-8 and contain no NUL bytes.
Anything else - images, audio, video, PDFs, office documents, archives, keys, unknown or opaque formats - belongs
in external storage, with its SHA-256 recorded in records/workstreams/<slug>/EXTERNAL_HASHES.tsv.

Refuses (exit 1) if the repository contains:
- Credentials, API tokens, OAuth bearer strings, or private keys
- Forbidden private archive files (OWNER_MESSAGES.jsonl, raw transcript dumps)
- Any file outside the allowlist above, or a text file over 5 MB
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

FORBIDDEN_FILENAMES = {
    "owner_messages.jsonl",
    "owner_messages.watermark.json",
}
ALLOWED_SUFFIXES = (".md", ".csv", ".tsv", ".txt", ".json", ".py", ".sh", ".yml", ".yaml", ".conf", ".toml",
                    ".cfg", ".ini")
ALLOWED_NAMES = {"SCOPE", "SHA256SUMS", "LICENSE", "CODEOWNERS", ".gitignore", ".gitattributes", ".rk_scope",
                 ".editorconfig"}
MAX_FILE_BYTES = 5 * 1024 * 1024

SECRET_RE = re.compile(
    r"(ghp_[A-Za-z0-9]{30,}"
    r"|github_pat_[A-Za-z0-9_]{30,}"
    r"|sk-ant-[A-Za-z0-9_-]{15,}"
    r"|sk-[A-Za-z0-9_-]{24,}"
    r"|AKIA[0-9A-Z]{16}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|xox[abprs]-[A-Za-z0-9-]{10,}"
    r"|Bearer\s+[A-Za-z0-9._-]{24,})"
)

SKIP_DIRS = {".git", "__pycache__", ".venv", "node_modules"}
SKIP_SELF = {"privacy_check.py", "check_records.sh", "test_starter_tools.py", "rk_validate.py"}


def allowed_name(fn: str) -> bool:
    return fn in ALLOWED_NAMES or fn.lower().endswith(ALLOWED_SUFFIXES)


def scan_repo(root: Path) -> list[str]:
    issues: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for fn in sorted(filenames):
            fp = Path(dirpath) / fn
            rel = fp.relative_to(root).as_posix()
            low = fn.lower()
            if low.endswith(".pyc"):
                continue
            if low in FORBIDDEN_FILENAMES:
                issues.append(f"FORBIDDEN_FILE: {rel} (owner message index must stay in Drive/Mac, never Git)")
                continue
            if fp.is_symlink():
                issues.append(f"UNAPPROVED_CONTENT: {rel} (symbolic link; commit the reviewed text itself)")
                continue
            if not allowed_name(fn):
                issues.append(f"UNAPPROVED_CONTENT: {rel} (not an allowed text format; keep it in external storage "
                              "and record its SHA-256 in EXTERNAL_HASHES.tsv)")
                continue
            try:
                sz = fp.stat().st_size
            except OSError:
                continue
            if sz > MAX_FILE_BYTES:
                issues.append(f"OVERSIZED_FILE: {rel} ({sz} bytes > {MAX_FILE_BYTES}; store in Drive and record hash)")
                continue
            try:
                raw = fp.read_bytes()
            except OSError:
                continue
            if b"\0" in raw:
                issues.append(f"UNAPPROVED_CONTENT: {rel} (binary data under a text name)")
                continue
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                issues.append(f"UNAPPROVED_CONTENT: {rel} (not UTF-8 text)")
                continue
            if fn in SKIP_SELF:
                continue
            for n, line in enumerate(text.splitlines(), 1):
                if SECRET_RE.search(line):
                    issues.append(f"SECRET_DETECTED: {rel}:{n} (value redacted)")
            # Detect accidental raw JSONL transcript dump committed to Git
            if low.endswith(".jsonl") and '"thread_id"' in text and '"body"' in text:
                issues.append(f"RAW_TRANSCRIPT_IN_GIT: {rel} (store raw transcripts in Drive, never Git)")
    return issues


def main() -> int:
    root = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path.cwd()
    issues = scan_repo(root)
    if issues:
        for i in issues:
            print(f"PRIVACY_ERROR: {i}", file=sys.stderr)
        return 1
    print("PRIVACY CHECK: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
