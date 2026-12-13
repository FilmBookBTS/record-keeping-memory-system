#!/usr/bin/env python3
"""Diff-to-Regression helper (Layer-3 deterministic script).

Compares an AI draft file against the owner's final edited version, prints the exact unified diff, and appends
one row in the shipped Tier 2 schema to that workstream's REGRESSIONS.md:
  | ID | Date | Rule (Never Repeat) | Verification Check |
The ID is the next free <PREFIX>-REG-NNN in that ledger. The prefix comes from --prefix, else from the existing
rows, else from records/REGISTRY.md for records/workstreams/<slug>/REGRESSIONS.md.

Only use it for a correction the owner confirmed is a standing rule, not a one-time preference.

Usage:
  python3 -I records/tools/diff_to_regression.py \
      --draft draft.txt --final final.txt \
      --log records/workstreams/example-store/REGRESSIONS.md \
      --rule "Never call insurance-covered cleaning 'free'" \
      --check "Verify no 'free' claim on covered items before sending"
Exit 0 = appended (or no diff), 2 = usage error, 3 = refused (the log is not a Tier 2 ledger; nothing changed).
"""
from __future__ import annotations

import argparse
import datetime
import difflib
import os
import re
import sys
from pathlib import Path

TIER2_HEADER = "| ID | Date | Rule (Never Repeat) | Verification Check |"
TIER2_SEP = "|---|---|---|---|"
ID_RE = re.compile(r"^\|\s*`?([A-Z][A-Z0-9]*)-REG-(\d{3})`?\s*\|", re.M)


def clean_cell(s: str) -> str:
    return " ".join(s.replace("|", "/").split())


def registry_prefix(log_path: Path) -> str | None:
    parts = log_path.resolve().parts
    if "workstreams" not in parts:
        return None
    i = parts.index("workstreams")
    if i + 1 >= len(parts) or parts[i - 1] != "records":
        return None
    slug = parts[i + 1]
    reg = Path(*parts[:i]) / "REGISTRY.md"
    if not reg.is_file():
        return None
    for line in reg.read_text(encoding="utf-8").splitlines():
        cells = [c.strip().strip("`") for c in line.strip().split("|")[1:-1]]
        if len(cells) > 1 and cells[0] == slug and re.fullmatch(r"[A-Z][A-Z0-9]*", cells[1]):
            return cells[1]
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--draft", required=True, help="Path to AI draft file")
    ap.add_argument("--final", required=True, help="Path to owner's final edited file")
    ap.add_argument("--log", required=True, help="Path to the workstream's Tier 2 REGRESSIONS.md")
    ap.add_argument("--rule", required=True, help="Concise standing rule for next time")
    ap.add_argument("--check", required=True, help="How to verify this rule before sending/merging")
    ap.add_argument("--prefix", default="", help="Workstream ID prefix (e.g. ST) when it cannot be derived")
    ap.add_argument("--date", default="", help="Row date YYYY-MM-DD (default: today UTC, or RK_NOW)")
    a = ap.parse_args()

    if not clean_cell(a.rule) or not clean_cell(a.check):
        print("--rule and --check must not be empty", file=sys.stderr)
        return 2
    draft_lines = Path(a.draft).read_text(encoding="utf-8", errors="replace").splitlines()
    final_lines = Path(a.final).read_text(encoding="utf-8", errors="replace").splitlines()
    diff = list(difflib.unified_diff(draft_lines, final_lines, fromfile="draft", tofile="final", lineterm=""))
    if not diff:
        print("NO DIFF: draft and final are identical; nothing appended.")
        return 0

    log_path = Path(a.log)
    text = log_path.read_text(encoding="utf-8") if log_path.is_file() else ""
    existing = ID_RE.findall(text)
    prefixes = {p for p, _ in existing}
    prefix = a.prefix or (prefixes.pop() if len(prefixes) == 1 else None) or registry_prefix(log_path)
    if not prefix or not re.fullmatch(r"[A-Z][A-Z0-9]*", prefix):
        print("refused: cannot tell the workstream prefix; pass --prefix", file=sys.stderr)
        return 3
    if existing and any(p != prefix for p, _ in existing):
        print(f"refused: {log_path} holds IDs of another prefix", file=sys.stderr)
        return 3
    if text and TIER2_HEADER not in text:
        print(f"refused: {log_path} has no Tier 2 table ({TIER2_HEADER})", file=sys.stderr)
        return 3
    if not text:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        text = f"# Tier 2 Regression Ledger\n\n{TIER2_HEADER}\n{TIER2_SEP}\n"
    if a.date:
        try:
            datetime.date.fromisoformat(a.date)
        except ValueError:
            print(f"bad --date {a.date}", file=sys.stderr)
            return 2
        day = a.date
    else:
        day = (os.environ.get("RK_NOW", "")[:10]
               or datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d"))
    nxt = max([int(n) for _, n in existing] + [0]) + 1
    rid = f"{prefix}-REG-{nxt:03d}"
    row = f"| {rid} | {day} | {clean_cell(a.rule)} | {clean_cell(a.check)} |\n"
    if not text.endswith("\n"):
        text += "\n"
    tmp = log_path.with_name("." + log_path.name + ".tmp")
    tmp.write_text(text + row, encoding="utf-8")
    os.replace(str(tmp), str(log_path))

    print("DIFF CAPTURED:")
    for line in diff[:30]:
        print(line)
    print(f"APPENDED TO {log_path}: {row.strip()}")
    print("Run bash records/tools/refresh_sums.sh before committing.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
