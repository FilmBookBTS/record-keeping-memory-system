#!/usr/bin/env python3
"""rk_validate.py - the one canonical records validator (standard library only, Python 3.8+).

The same file ships in two places and must stay byte-identical (CI compares them):
  plugins/rk-guard/validator/rk_validate.py     used by the rk-guard commit gate
  starter-template/records/tools/rk_validate.py used by the records repository's own CI and by hand
check_records.sh, refresh_sums.sh, build_index.sh and mark_superseded.sh are thin wrappers around it.

Run from the records repository root (the folder that holds records/):
  rk_validate.py check [--snapshot worktree|index|tree:REV] [--compare-base REV] [--now UTC] [--json] [--strict]
                                                        --strict also fails for finished items without evidence that
                                                        this run can look up itself
  rk_validate.py init [--now UTC]                       start deadlines; records/rk-config.json initialized_utc
  rk_validate.py refresh-sums                           rebuild records/SHA256SUMS from the shared inventory
  rk_validate.py review --ledger ID --ref REF [--kind K] [--result R] [--note TEXT] [--now UTC]
                                                        record a human/agent review of one evidence reference
                                                        (--result retired --note WHY ends an association)
  rk_validate.py supersede FILE DECISION_ID "what it settled" [--date YYYY-MM-DD]
  rk_validate.py build-index [extra-dir ...]            rebuild records/ARTIFACT_INDEX.tsv
  rk_validate.py due [--now UTC]                        say whether the scheduled check has to run now
  rk_validate.py version

Snapshots: worktree (the files on disk), index (exactly what `git commit` would record) or tree:REV (a commit,
e.g. tree:HEAD in CI). Every result names the validator version, schema version, snapshot and a content
certificate: SHA-256 over every (path, content SHA-256) the check read. Two snapshots with the same content get
the same findings and the same certificate; different content cannot share a certificate.

Clock: --now or RK_NOW (YYYY-MM-DD or YYYY-MM-DDTHH:MMZ) replaces the system clock, so tests are reproducible.
Environment kept from check_records.sh: CHECK_BRANCHES (1), REMOTE (origin), BASE (main), LEGACY_QUOTES_WARN (0).

Exit codes: 0 = PASS (warnings allowed), 1 = FAIL, 2 = usage error, 3 = refused (nothing changed).
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile

VALIDATOR_VERSION = "1.0.3"
SCHEMA_VERSION = 1

R = "records"
CONFIG = R + "/rk-config.json"
SUMS = R + "/SHA256SUMS"
CHECK_LOG = R + "/ops/CHECK_LOG.md"

LEDGER_HEADER = ["id", "phase", "item", "status", "owner", "evidence", "verified_utc"]
EVIDENCE_HEADER = ["ledger_id", "workstream", "evidence_ref", "kind", "verified_digest", "verified_utc",
                   "verification_result", "review_note"]
ROUTING_HEADER = ["QID", "Version", "Question", "Status", "OwnerAnswer", "ReceiptRef", "Updated"]
STATUS_WORDS = ("Proposed", "Open", "In progress", "Blocked", "Decided", "Done", "Reported", "Unverified",
                "Dropped", "Accepted")
CLOSED_WORDS = ("Done", "Dropped")
EVIDENCE_KINDS = ("file", "section", "external", "commit", "manual")
EVIDENCE_RESULTS = ("confirmed", "changed", "pending", "unavailable", "retired")
# A replacing evidence row names the reference it replaces in its review_note: "replaces PATH" (REG-044).
REPLACES_RE = re.compile(r"\breplaces\s+(\S+)", re.I)
# Receipt lifecycle (Codex RK-024, RK-039, RK-040; REG-035). 1.0.3 Wave 1 statuses stay valid as legacy names.
ROUTING_LEGACY = ("Open", "Answered", "Accepted", "Superseded", "Withdrawn")
LIFECYCLE = ("ASKED", "CAPTURED", "DISPATCH_AUTHORIZED", "DELIVERED", "VISIBLY_RECORDED", "APPLIED", "RECONCILED")
LIFECYCLE_SIDE = ("FAILED", "UNVERIFIABLE", "SUPERSEDED", "WITHDRAWN")
ROUTING_STATUSES = ROUTING_LEGACY + LIFECYCLE + LIFECYCLE_SIDE
ROUTING_CLOSED = ("Superseded", "Withdrawn", "SUPERSEDED", "WITHDRAWN")
ROUTING_ACTIVE = tuple(x for x in ROUTING_STATUSES if x not in ROUTING_CLOSED)
ROUTING_DONE = ("Accepted", "RECONCILED")
ROUTING_OUTSTANDING = tuple(x for x in ROUTING_ACTIVE if x not in ROUTING_DONE)
ROUTING_NEEDS_ANSWER = ("Answered", "Accepted", "CAPTURED", "DISPATCH_AUTHORIZED", "DELIVERED", "FAILED",
                        "VISIBLY_RECORDED", "APPLIED", "RECONCILED")
ROUTING_ORDER = {"Open": 0, "Answered": 1, "Accepted": 6, "ASKED": 0, "CAPTURED": 1, "DISPATCH_AUTHORIZED": 2,
                 "DELIVERED": 3, "VISIBLY_RECORDED": 4, "APPLIED": 5, "RECONCILED": 6}
EVENTS_HEADER = ["EventID", "QID", "Version", "Status", "SourceKind", "SourceRef", "RecordedUTC", "Note"]
# An UNVERIFIABLE event says which record could not be read (REG-051): the owner's own answer (this withdraws the
# capture, at any stage before RECONCILED) or the delivery / owning thread (the capture stands).
OWNER_ANSWER_UNVERIFIABLE = "owner-answer-unverifiable"
OWNING_THREAD_UNVERIFIABLE = "owning-thread-unverifiable"
SOURCE_KINDS = ("owner-message", "owner-authorization", "transport-ack", "owning-thread-record", "evidence",
                "decision", OWNER_ANSWER_UNVERIFIABLE, OWNING_THREAD_UNVERIFIABLE, "none")
# Which kind of proof each stage accepts. A transport acknowledgment can show DELIVERED or FAILED, never more.
STAGE_KINDS = {
    "ASKED": ("none", "owning-thread-record"),
    "CAPTURED": ("owner-message",),
    "DISPATCH_AUTHORIZED": ("owner-authorization", "owner-message", "decision"),
    "DELIVERED": ("transport-ack", "owning-thread-record"),
    "FAILED": ("transport-ack", "none"),
    "VISIBLY_RECORDED": ("owning-thread-record",),
    "UNVERIFIABLE": (OWNER_ANSWER_UNVERIFIABLE, OWNING_THREAD_UNVERIFIABLE),
    "APPLIED": ("evidence", "decision", "none"),
    "RECONCILED": ("none", "owning-thread-record"),
    "SUPERSEDED": ("owner-message", "decision", "none"),
    "WITHDRAWN": ("owner-message", "decision"),
}
STAGE_NEXT = {
    None: ("ASKED", "CAPTURED"),
    "ASKED": ("CAPTURED", "UNVERIFIABLE", "WITHDRAWN", "SUPERSEDED"),
    "CAPTURED": ("DISPATCH_AUTHORIZED", "VISIBLY_RECORDED", "UNVERIFIABLE", "WITHDRAWN", "SUPERSEDED"),
    "DISPATCH_AUTHORIZED": ("DELIVERED", "FAILED", "UNVERIFIABLE", "WITHDRAWN", "SUPERSEDED"),
    "FAILED": ("DISPATCH_AUTHORIZED", "DELIVERED", "FAILED", "UNVERIFIABLE", "WITHDRAWN", "SUPERSEDED"),
    "DELIVERED": ("VISIBLY_RECORDED", "UNVERIFIABLE", "WITHDRAWN", "SUPERSEDED"),
    "UNVERIFIABLE": ("CAPTURED", "VISIBLY_RECORDED", "UNVERIFIABLE", "WITHDRAWN", "SUPERSEDED"),
    "VISIBLY_RECORDED": ("APPLIED", "UNVERIFIABLE", "SUPERSEDED"),
    "APPLIED": ("RECONCILED", "UNVERIFIABLE", "SUPERSEDED"),
    "RECONCILED": ("SUPERSEDED",),
    "SUPERSEDED": (),
    "WITHDRAWN": (),
}
# Where each kind of UNVERIFIABLE may follow (REG-051). The owner's answer can turn out unreadable at any stage
# before RECONCILED (a reconciled answer is corrected as a new version, never reopened); the delivery or the
# owning thread only while the answer waits for its visible record.
UNVERIFIABLE_AFTER = {
    OWNER_ANSWER_UNVERIFIABLE: ("ASKED", "CAPTURED", "DISPATCH_AUTHORIZED", "FAILED", "DELIVERED", "UNVERIFIABLE",
                                "VISIBLY_RECORDED", "APPLIED"),
    OWNING_THREAD_UNVERIFIABLE: ("CAPTURED", "DELIVERED", "UNVERIFIABLE"),
}


def routing_event_id(qid, version, status, kind, ref, occurrence=1):
    """Deterministic event identity: the same receipt recorded twice is the same event (idempotent). A receipt
    that is recorded again after an owner-answer invalidation is its next occurrence and gets its own id: the
    content plus '|#N' for occurrence N > 1 (REG-051)."""
    key = "|".join([qid.strip(), str(version).strip(), status.strip(), kind.strip(), ref.strip()])
    if occurrence > 1:
        key += f"|#{occurrence}"
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def invalidates_capture(status, kind):
    """An owner-answer UNVERIFIABLE event withdraws the captured answer (REG-051)."""
    return status == "UNVERIFIABLE" and kind == OWNER_ANSWER_UNVERIFIABLE


def receipt_stands(events, event):
    """True when an identical receipt is already in the chain and still stands, so recording it again changes
    nothing (REG-051). An owner-answer invalidation ends every receipt recorded before it; a later capture ends
    the invalidations before it. So the same owner message can be captured again once its capture was withdrawn,
    and the same invalidation can be recorded again after a new capture."""
    event = tuple(event)
    if invalidates_capture(event[0], event[1]):
        cut = max((i for i, e in enumerate(events) if e[0] == "CAPTURED"), default=-1)
    else:
        cut = max((i for i, e in enumerate(events) if invalidates_capture(e[0], e[1])), default=-1)
    return any(tuple(e) == event for e in events[cut + 1:])


# Stages that build on the owner's answer: each needs a captured owner answer standing in the chain (REG-043).
NEEDS_CAPTURED = ("DISPATCH_AUTHORIZED", "DELIVERED", "VISIBLY_RECORDED", "APPLIED", "RECONCILED")
REF_PLACEHOLDERS = {"tbd", "todo", "none", "null", "n/a", "na", "unknown", "pending", "missing", "owner", "ref"}
OWNER_REF_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/#@+-]{2,199}")


def valid_owner_ref(ref):
    """A plausible owner-message id: one token of 3-200 characters, not a placeholder (REG-043)."""
    r = (ref or "").strip()
    return bool(OWNER_REF_RE.fullmatch(r)) and r.lower() not in REF_PLACEHOLDERS


# Words that stand in for an answer: never an owner's verbatim answer (REG-051).
ANSWER_PLACEHOLDERS = {"unverifiable", "unknown", "tbd", "tba", "todo", "n/a", "na", "none", "null", "nil",
                       "pending", "missing", "placeholder", "?", "-", "--", "…"}


def placeholder_answer(text):
    """True when an answer is empty or only a reserved placeholder word ("TBD", "N/A", "<unknown>", "none", ...),
    ignoring case, spaces and wrapping brackets, quotes or full stops (REG-051)."""
    t = re.sub(r"\s+", " ", (text or "").strip()).strip("<>[](){}\"'`*_ .").lower()
    return not t or t in ANSWER_PLACEHOLDERS


def names_replacement(note, ref):
    """True when a review_note says this row replaces evidence reference REF (REG-044)."""
    return any(m.strip("`'\"").rstrip(".,;:)`'\"") == ref for m in REPLACES_RE.findall(note or ""))


def covered_parts(note, parts):
    """The PARTS of an item that a review_note names as 'covers: A1,A2', at its start or behind a semicolon (REG-063),
    and the piece of the note that does not count: another form, a part twice, or one that the item does not have."""
    named = set()
    for piece in (p.strip() for p in note.split(";")):
        if piece.startswith("covers:"):
            m = COVERS_RE.fullmatch(piece)
            more = [int(n) for n in PART_CITE_RE.findall(m.group(1))] if m else []
            if not more or len(set(more)) < len(more) or named & set(more) or not set(more) <= parts:
                return set(), piece
            named |= set(more)
    return named, ""


def check_event_chain(events):
    """events: [(status, kind, ref)] in file order for one (QID, Version). Returns a list of problems.

    REG-043: a stage after CAPTURED needs a captured owner answer (a CAPTURED owner-message event with a valid
    reference) that still stands. REG-051: an owner-answer UNVERIFIABLE event, at any stage before RECONCILED,
    withdraws that capture until a new CAPTURED event; a delivery or owning-thread UNVERIFIABLE event does not.
    A receipt that still stands is recorded once."""
    probs, prev, captured, seen = [], None, False, []
    for st, kind, ref in events:
        if st not in STAGE_NEXT or st not in STAGE_KINDS:
            probs.append(f"unknown status '{st}'")
            break
        if st not in STAGE_NEXT[prev] or (st == "UNVERIFIABLE" and prev not in UNVERIFIABLE_AFTER.get(kind, ())):
            probs.append(f"{prev or 'start'} -> {st}{' (' + kind + ')' if st == 'UNVERIFIABLE' else ''} is not "
                         "an allowed transition")
        if kind not in STAGE_KINDS[st]:
            probs.append(f"{st} cannot be shown by a '{kind}' source (needs {' or '.join(STAGE_KINDS[st])})")
        if kind not in ("none",) and not ref:
            probs.append(f"{st} has no SourceRef")
        if receipt_stands(seen, (st, kind, ref)):
            probs.append(f"{st} {kind}:{ref or '-'} repeats a receipt that still stands (it is recorded once)")
        if st == "CAPTURED":
            captured = kind == "owner-message" and valid_owner_ref(ref)
            if kind == "owner-message" and ref and not captured:
                probs.append(f"CAPTURED needs a valid owner-message reference (one message id), not '{ref}'")
        elif invalidates_capture(st, kind):
            captured = False
        elif st in NEEDS_CAPTURED and not captured:
            probs.append(f"{st} needs a captured owner answer first (a CAPTURED owner-message event with a valid "
                         "reference); an owner record that is missing or unverifiable cannot be built on")
        seen.append((st, kind, ref))
        prev = st
    return probs
REGISTRY_STATUSES = ("Template", "Active", "Paused", "Closed")
VARIANCE_STATUSES = ("Open", "Mitigated", "Closed")
VARIANCE_ORDER = {"Open": 0, "Mitigated": 1, "Closed": 2}
APPROVAL_TYPES = ("quote", "card-option")
WS_REQUIRED = ("STATE.md", "WORK_LEDGER.csv", "DECISION_LOG.md", "QUESTION_ROUTING.csv", "REGRESSIONS.md",
               "EXTERNAL_HASHES.tsv")
WS_REQUIRED_V1 = WS_REQUIRED + ("EVIDENCE.csv",)
STATE_WARN_BYTES = 2048   # RK-026: over this is a WARN (keep STATE.md a short summary)
STATE_MAX_BYTES = 4096    # over this is an ERROR
# A legacy (schema 0, no rk-config.json) repository is validated as advice only: findings that 1.0.2's own
# check_records.sh did not block on are reported as WARN, so upgrading the plugin never blocks an existing repo.
# These codes stay ERROR because 1.0.2 already blocked on them; CONFIG_REMOVED, because the repository is not legacy;
# DONE_NOT_PROVEN, because only a check with --strict looks for it.
LEGACY_BLOCKING = {"SECRET", "SUMS_MISMATCH", "SUMS_UNLISTED", "SUMS_SCHEMA", "CONFIG_REMOVED", "DONE_NOT_PROVEN"}
TEXT_SUFFIXES = (".md", ".csv", ".tsv", ".txt", ".json", ".py", ".sh", ".yml", ".yaml", ".conf")

# The scheduled check of the records (REG-062), see records/ops/THREE_DAY_CHECK.md.
CADENCE_DAYS = 3  # from a check to the date of the next one
WAIT_DAYS = 14    # from the last accepted check to the last day on which a report that waits for its merge helps
SKIP_HOURS = 66   # a complete check is not repeated earlier; not 72, because a report is written after its check began
LINT_RE = re.compile(r"rk_validate \d+\.\d+\.\d+ PASS at ([0-9a-f]{7,64})(?![0-9a-f])")
# What stands on the "Scheduled task:" line and names no task: one of these words alone (or only marks, or <...>), a
# text that begins with one of these, a text that calls the task switched off.
NO_TASK_ALONE = "on|off|ok|done|set|set up|daily|scheduled|active|enabled|later|soon|true|false"
NO_TASK_FIRST = ("none|tbd|tba|to-?do|to be|unknown|unverifiable|n/a|na|null|nil|pending|missing|placeholder|yes|no|not"
                 "|asked|waiting|planned")
NO_TASK_OFF = "paused|disabled|stopped|cancell?ed|deleted|on hold|(?:switched|turned) off"
NO_TASK_RE = re.compile(rf"[\W_]*(?:(?:{NO_TASK_ALONE})[\W_]*|<.*|(?:{NO_TASK_FIRST})(?![\w-]).*)?"
                        rf"|.*(?<![\w-])(?:{NO_TASK_OFF})(?![\w-]).*", re.I)

# The one rule for the ids of questions and decisions (REG-066). REGISTRY.md, the logs and the routing tables are read
# by it, route_answer.py writes by it, and the plugin's hook reads messages and receipts by it. `rk_validate.py grammar`
# prints it.
QID_GRAMMAR = "qid/1"
PREFIX = r"[A-Z][A-Z0-9]{0,7}"
RESERVED_PREFIXES = {"D", "Q", "BF", "V", "REG"}
ROOT_DECISION_RE = re.compile(r"^(D|BF|Q)-(\d+)$")
WS_DECISION_RE = re.compile(rf"^({PREFIX})-(D|Q)(\d+)$")
# What a reader of free text takes for a question id: any case, a second hyphen, and the hyphens that a text program
# puts in (see questions_in).
QID_TEXT_RE = re.compile(r"(?<![A-Za-z0-9])(?:([A-Za-z][A-Za-z0-9]{0,7})-[Qq]-?|[Qq]-)(\d+)(?![A-Za-z0-9])")
HYPHENS = dict.fromkeys(map(ord, "\u2010\u2011\u2012\u2013\u2212\ufe63\uff0d"), "-")
QUARTER_YEAR_RE = re.compile(r"(?:FY|CY|YE|YR|YEAR|Y|H)\d{1,4}|Q[1-4]")
QUARTER_WORDS = frozenset("PRE POST MID EARLY LATE START END BY FROM TO UNTIL TILL SINCE THRU THROUGH NON THIS LAST "
                          "NEXT".split())
MULTI_FINDING_RE = re.compile(r"\b([A-Z]{1,5}-\d+[a-z]?)\s*(?:,|;|\band\b)\s*([A-Z]{1,5}-\d+[a-z]?)\b", re.I)
PART_TAG_RE = re.compile(r"\[A(\d+)\]")
PART_CITE_RE = re.compile(r"\bA(\d+)\b")
COVERS_RE = re.compile(r"covers:\s*(A\d+(?:\s*,\s*A\d+)*)")
STATUS_RE = re.compile(r"^(" + "|".join(re.escape(w) for w in STATUS_WORDS) + r")((?: \S+)*)$")
DUE_TOKEN_RE = re.compile(r"^due:(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}Z)$")
PARTIAL_WORD_RE = re.compile(r"\b(partial|partially|remaining|not yet|half|todo)\b", re.I)
RECORDS_PATH_RE = re.compile(r"(?<![\w/.-])(records/[A-Za-z0-9_./-]*[A-Za-z0-9_/-])")
TEST_REF_RE = re.compile(r"([A-Za-z0-9_./-]+\.py)::([A-Za-z_][A-Za-z0-9_]*)")
SECRET_RE = re.compile(
    r"(ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|sk-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----|xox[abprs]-[A-Za-z0-9-]{10,}"
    r"|(?i:(?:password|passwd|api[_-]?key|secret|token)\s*[:=]\s*['\"]?[A-Za-z0-9/+_-]{12,}))"
)
SECRET_SCAN_SKIP = tuple(  # these hold the patterns and made-up secrets for their tests
    R + "/tools/" + name for name in ("check_records.sh", "privacy_check.py", "rk_validate.py",
                                      "tests/test_starter_tools.py"))


# ----------------------------------------------------------------------------------------------------- utilities

def sha256_hex(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def canonical_bytes(b: bytes) -> bytes:
    """Text content is compared with LF line endings, so a Windows checkout does not look like a change."""
    try:
        b.decode("utf-8")
    except UnicodeDecodeError:
        return b
    return b.replace(b"\r\n", b"\n")


def digest_of(b: bytes) -> str:
    return "sha256:" + sha256_hex(canonical_bytes(b))


def git(args, cwd, input_bytes=None):
    try:
        return subprocess.run(["git"] + list(args), cwd=cwd, input=input_bytes, capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return subprocess.CompletedProcess(["git"] + list(args), 127, b"", b"git unavailable")


def parse_utc(s: str):
    """Strict UTC parser: YYYY-MM-DD, YYYY-MM-DD HH:MM, YYYY-MM-DDTHH:MMZ, YYYY-MM-DDTHH:MM:SSZ.
    Returns (datetime, date_only) or None. Invalid calendar values (2026-02-30) return None."""
    s = (s or "").strip()
    for fmt, date_only in (("%Y-%m-%d", True), ("%Y-%m-%d %H:%M", False), ("%Y-%m-%dT%H:%MZ", False),
                           ("%Y-%m-%dT%H:%M:%SZ", False), ("%Y-%m-%d %H:%M UTC", False)):
        try:
            d = dt.datetime.strptime(s, fmt)
        except ValueError:
            continue
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}.*", s):
            return None
        return d.replace(tzinfo=dt.timezone.utc), date_only
    return None


def parse_now(s: str | None) -> dt.datetime:
    s = s or os.environ.get("RK_NOW", "")
    if not s:
        return dt.datetime.now(dt.timezone.utc)
    p = parse_utc(s)
    if not p:
        raise SystemExit(f"usage: --now/RK_NOW '{s}' is not YYYY-MM-DD or YYYY-MM-DDTHH:MMZ")
    return p[0]


def fmt_utc(d: dt.datetime) -> str:
    return d.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")


def version_tuple(v: str):
    nums = re.findall(r"\d+", v or "")
    return tuple(int(x) for x in nums[:3]) + (0,) * (3 - len(nums[:3]))


def md_cells(line: str):
    return [c.strip() for c in re.split(r"(?<!\\)\|", line.strip())[1:-1]]


def md_tables(text: str):
    """Every Markdown table: {'header': [...], 'rows': [(line_no, [cells])]}."""
    tables, lines, i = [], text.splitlines(), 0
    while i < len(lines):
        if lines[i].lstrip().startswith("|") and i + 1 < len(lines) and re.match(r"^\s*\|[\s:|-]+\|\s*$", lines[i + 1]):
            t = {"header": md_cells(lines[i]), "rows": [], "line": i + 1}
            i += 2
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                t["rows"].append((i + 1, md_cells(lines[i])))
                i += 1
            tables.append(t)
        else:
            i += 1
    return tables


def read_csv_text(text: str):
    return list(csv.reader(io.StringIO(text)))


def slugify(heading: str) -> str:
    s = heading.strip().lower()
    s = re.sub(r"[^a-z0-9 _-]", "", s)
    return re.sub(r"\s+", "-", s).strip("-")


def section_text(text: str, section_id: str):
    """Content of section_id: an explicit <!-- rk:section ID --> ... <!-- rk:end ID --> block, else a Markdown
    heading whose slug is section_id (to the next heading of the same or a higher level). None when absent."""
    m = re.search(r"<!--\s*rk:section\s+" + re.escape(section_id) + r"\s*-->(.*?)<!--\s*rk:end\s+"
                  + re.escape(section_id) + r"\s*-->", text, re.S)
    if m:
        return m.group(1)
    lines = text.split("\n")
    for i, ln in enumerate(lines):
        h = re.match(r"^(#{1,6})\s+(.*?)\s*#*\s*$", ln)
        if h and slugify(h.group(2)) == section_id:
            level, out = len(h.group(1)), [ln]
            for ln2 in lines[i + 1:]:
                h2 = re.match(r"^(#{1,6})\s", ln2)
                if h2 and len(h2.group(1)) <= level:
                    break
                out.append(ln2)
            return "\n".join(out)
    return None


def parse_decision_id(s: str):
    """Shared decision/question ID grammar. Returns (namespace, kind, number) or None.
    Root: D-nn, BF-nn, Q-nn (namespace 'root'). Workstream: <PREFIX>-Dnn, <PREFIX>-Qnn (namespace PREFIX)."""
    s = (s or "").strip().strip("`")
    m = ROOT_DECISION_RE.match(s)
    if m:
        return ("root", m.group(1), int(m.group(2)))
    m = WS_DECISION_RE.match(s)
    if m and m.group(1) not in RESERVED_PREFIXES:
        return (m.group(1), m.group(2), int(m.group(3)))
    return None


def canonical_qid(qid: str) -> str:
    """One spelling per question id: the number is compared, so ST-Q01 and ST-Q1 are one question (REG-049)."""
    pid = parse_decision_id(qid)
    if not pid:
        return qid
    return f"Q-{pid[2]}" if pid[0] == "root" else f"{pid[0]}-{pid[1]}{pid[2]}"


def valid_prefix(prefix: str) -> bool:
    return re.fullmatch(PREFIX, prefix) is not None and prefix not in RESERVED_PREFIXES


def question_prefix(qid: str):
    """The prefix of a workstream's question id written as the records write it (ST for ST-Q1), or None."""
    m = re.fullmatch(rf"({PREFIX})-Q\d+", qid)
    return m.group(1) if m and valid_prefix(m.group(1)) else None


def registered_prefixes(registry: str):
    """{workstream: its prefix} from the text of records/REGISTRY.md, with "" where the prefix is not a valid one. None
    when no table there has a Prefix column, as before 1.0.3."""
    found = None
    for tb in md_tables(registry or ""):
        hdr = [h.lower() for h in tb["header"]]
        if hdr and hdr[0] == "slug" and "prefix" in hdr:
            found = found or {}
            for _, cells in tb["rows"]:
                if len(cells) == len(hdr):
                    prefix = cells[hdr.index("prefix")].strip("` ")
                    found[cells[0].strip("` ")] = prefix if valid_prefix(prefix) else ""
    return found


def questions_in(text: str) -> list:
    """What looks like a question id in free text: [(namespace, the text of it, how sure)], in order. The namespace is
    the prefix in capitals, or "root". It is "sure" when written as the records write it, a reserved prefix included;
    "alike" in small letters or with a second hyphen; "doubtful" when it is rather a quarter of a year (mid-Q2,
    FY26-Q1, Q1-Q2) or a part of a link, a path or a longer name (docs/plan-q3.pdf, R&D-Q2)."""
    text, found = re.sub(r"\\[nrt]", "  ", text).translate(HYPHENS), []
    for m in QID_TEXT_RE.finditer(text):
        prefix, before, after = m.group(1) or "", text[max(0, m.start() - 200):m.start()], text[m.end():m.end() + 2]
        name, sure = prefix.upper(), "sure" if re.fullmatch(r"[A-Z0-9]+-Q\d+|Q-\d+", m.group(0)) else "alike"
        quarter = m.group(2) in ("1", "2", "3", "4") and (
            QUARTER_YEAR_RE.fullmatch(name) or sure != "sure" and name in QUARTER_WORDS)
        inside = before.endswith("&") if sure == "sure" and len(prefix) == 1 else sure != "sure" and (
            before[-1:] in tuple("/\\.@#&%+~$_-") or "://" in re.split(r"\s", before)[-1]
            or re.match(r"[/\\@#&%+~$_-]|\.[A-Za-z0-9]", after))
        found.append((name or "root", m.group(0), "doubtful" if quarter or inside else sure))
    return found


def is_quoted(s: str) -> bool:
    s = s.strip()
    return len(s) >= 3 and ((s[0] == '"' and s[-1] == '"') or (s[0] == "“" and s[-1] == "”")) \
        and bool(s[1:-1].strip())


# ----------------------------------------------------------------------------------------------------- snapshots

class Snapshot:
    """Read-only view of one candidate state of the repository. Paths are relative to the records repo root."""
    kind = "?"

    def __init__(self, root: str):
        self.root = root
        self.accessed = {}

    def files(self):  # sorted list of every path in the snapshot
        raise NotImplementedError

    def _read(self, path):
        raise NotImplementedError

    def read(self, path: str):
        b = self._read(path)
        if b is not None:
            self.accessed[path] = sha256_hex(b)
        return b

    def text(self, path: str):
        b = self.read(path)
        if b is None:
            return None
        try:
            return b.decode("utf-8").replace("\r\n", "\n")
        except UnicodeDecodeError:
            return None

    def exists(self, path: str) -> bool:
        return path in self._fileset()

    def _fileset(self):
        if not hasattr(self, "_fs"):
            self._fs = set(self.files())
        return self._fs

    def certificate(self) -> str:
        h = hashlib.sha256()
        for p in sorted(self.accessed):
            h.update(p.encode("utf-8") + b"\0" + self.accessed[p].encode() + b"\n")
        return "sha256:" + h.hexdigest()


SKIP_DIRS = {".git", "__pycache__", ".venv", "node_modules"}


class WorktreeSnapshot(Snapshot):
    kind = "worktree"

    def files(self):
        out = []
        for d, dirs, fns in os.walk(self.root):
            dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS)
            for fn in fns:
                if fn.endswith(".pyc"):
                    continue
                out.append(os.path.relpath(os.path.join(d, fn), self.root).replace(os.sep, "/"))
        return sorted(out)

    def _read(self, path):
        parts = path.split("/")
        if not {"", ".", ".."}.isdisjoint(parts):  # git has no such names, and ".." leads out of the repository
            return None
        fp = os.path.join(self.root, *parts)
        try:
            with open(fp, "rb") as f:
                return f.read()
        except OSError:
            return None


class GitSnapshot(Snapshot):
    """index = the staged tree `git commit` would record; tree:REV = the tree of a commit."""

    def __init__(self, root: str, spec: str):
        super().__init__(root)
        self.spec = spec
        self.kind = spec
        top = git(["rev-parse", "--show-toplevel"], root)
        if top.returncode:
            raise SystemExit(f"snapshot {spec}: not inside a git repository")
        self.top = top.stdout.decode().strip()
        self.prefix = git(["rev-parse", "--show-prefix"], root).stdout.decode().strip()
        self.blobs = {}
        if spec == "index":
            r = git(["ls-files", "-s", "-z", "--full-name"], self.top)
            for ent in r.stdout.decode("utf-8", "replace").split("\0"):
                if not ent:
                    continue
                meta, path = ent.split("\t", 1)
                mode, sha, stage = meta.split()
                if stage == "0" and not mode.startswith("160"):
                    self._add(path, sha)
        elif spec.startswith("tree:"):
            rev = spec[5:]
            r = git(["ls-tree", "-r", "-z", "--full-tree", rev], self.top)
            if r.returncode:
                raise SystemExit(f"snapshot {spec}: cannot read {rev}: {r.stderr.decode().strip()}")
            for ent in r.stdout.decode("utf-8", "replace").split("\0"):
                if not ent:
                    continue
                meta, path = ent.split("\t", 1)
                mode, typ, sha = meta.split()
                if typ == "blob":
                    self._add(path, sha)
        else:
            raise SystemExit(f"unknown snapshot '{spec}' (use worktree, index or tree:REV)")
        self._cache = {}

    def _add(self, path, sha):
        if self.prefix and not path.startswith(self.prefix):
            return
        rel = path[len(self.prefix):]
        if "/__pycache__/" in "/" + rel or rel.endswith(".pyc"):
            return
        self.blobs[rel] = sha

    def files(self):
        return sorted(self.blobs)

    def _read(self, path):
        sha = self.blobs.get(path)
        if sha is None:
            return None
        if sha not in self._cache:
            r = git(["cat-file", "blob", sha], self.top)
            self._cache[sha] = r.stdout if r.returncode == 0 else None
        return self._cache[sha]

    def preload(self, paths):
        """One batched `git cat-file --batch` for many blobs (avoids a process per file)."""
        want = [self.blobs[p] for p in paths if p in self.blobs and self.blobs[p] not in self._cache]
        if not want:
            return
        r = git(["cat-file", "--batch"], self.top, input_bytes=("\n".join(want) + "\n").encode())
        data, pos = r.stdout, 0
        for sha in want:
            nl = data.find(b"\n", pos)
            if nl < 0:
                break
            head = data[pos:nl].split()
            if len(head) < 3 or head[1] == b"missing":
                pos = nl + 1
                continue
            size = int(head[2])
            self._cache[sha] = data[nl + 1:nl + 1 + size]
            pos = nl + 1 + size + 1


def open_snapshot(root: str, spec: str) -> Snapshot:
    if spec in ("", "worktree"):
        return WorktreeSnapshot(root)
    s = GitSnapshot(root, spec)
    s.preload([p for p in s.files() if p.startswith(R + "/")])
    return s


def records_inventory(snap: Snapshot):
    """The one inventory used to generate AND verify SHA256SUMS: every file under records/ except the manifest
    itself and Python bytecode."""
    return [p for p in snap.files() if p.startswith(R + "/") and p != SUMS and "/__pycache__/" not in p
            and not p.endswith(".pyc")]


# ----------------------------------------------------------------------------------------------------- findings

class Findings:
    ORDER = ("ERROR", "WARN", "UNKNOWN", "MIGRATE", "INFO", "COVERAGE")  # COVERAGE names a check that did not run

    def __init__(self):
        self.items = []

    def add(self, sev, code, msg):
        self.items.append({"severity": sev, "code": code, "message": msg})

    def error(self, code, msg):
        self.add("ERROR", code, msg)

    def warn(self, code, msg):
        self.add("WARN", code, msg)

    def failed(self):
        return any(i["severity"] == "ERROR" for i in self.items)


# ----------------------------------------------------------------------------------------------------- checker

class Checker:
    def __init__(self, root, snap: Snapshot, now: dt.datetime, base: Snapshot | None = None,
                 check_branches: bool = True, strict: bool = False):
        self.root, self.snap, self.now, self.base = root, snap, now, base
        self.today = now.date()
        self.f = Findings()
        self.check_branches, self.strict = check_branches, strict
        self.in_git = git(["rev-parse", "--git-dir"], root).returncode == 0
        self.shallow = git(["rev-parse", "--is-shallow-repository"], root).stdout.strip() == b"true"
        self.config = None
        self.schema = 0
        self.legacy = False
        self.initialized = None
        self.registry = []          # [{'slug','prefix','status'}]
        self.ledger_rows = {}       # id -> {'loc','status','evidence','line','label','parts'}
        self.ledger_by_loc = {}     # loc -> set(ids)
        self.evidence = {}          # id -> [{'ref','kind','result','note','seen'}], 'seen': this run looked it up
        self.prefix_by_slug = {}
        self.question_ids = set()

    # -- small helpers
    def E(self, code, msg):
        self.f.error(code, msg)

    def W(self, code, msg):
        self.f.warn(code, msg)

    def strict_date(self, label, value, allow_empty=False):
        """Returns datetime or None; reports malformed and future values."""
        if not value.strip():
            if not allow_empty:
                self.E("BAD_DATE", f"{label}: empty date")
            return None
        p = parse_utc(value)
        if not p:
            self.E("BAD_DATE", f"{label}: '{value}' is not a valid calendar date/UTC time "
                               "(YYYY-MM-DD, YYYY-MM-DD HH:MM or YYYY-MM-DDTHH:MMZ)")
            return None
        d, date_only = p
        if (date_only and d.date() > self.today) or (not date_only and d > self.now + dt.timedelta(minutes=10)):
            self.E("FUTURE_DATE", f"{label}: '{value}' is in the future (now {fmt_utc(self.now)})")
        return d

    def ws_dirs(self):
        out = set()
        for p in self.snap.files():
            m = re.match(r"^records/workstreams/([^/]+)/", p)
            if m:
                out.add(m.group(1))
        return sorted(out)

    # -- 0. configuration and version
    @staticmethod
    def started(config):
        """The date that initialized_utc has in the text of a config, or None."""
        try:
            date = parse_utc(str(json.loads(config)["initialized_utc"]))
        except (ValueError, KeyError, TypeError):
            return None
        return date and date[0]

    def check_config(self):
        t = self.snap.text(CONFIG)
        before = self.base.text(CONFIG) if self.base is not None else None
        if t is None and before is not None:
            self.legacy = True
            self.E("CONFIG_REMOVED", f"{CONFIG} is in the base and missing here. Put it back: without it most errors "
                                     "are only advice")
            return
        if t is None:
            self.legacy = True
            self.f.add("MIGRATE", "LEGACY_REPOSITORY",
                       f"{CONFIG} missing: validating as a legacy (pre-1.0.3, schema 0) repository. Copy "
                       "records/rk-config.json from the 1.0.3 starter, add the Prefix column to REGISTRY.md, the "
                       "structured decision columns and EVIDENCE.csv files, then run `rk_validate.py init`. Until then "
                       "only checksums and secrets can fail this check, and no report in ops/CHECK_LOG.md counts as an "
                       "accepted check.")
            return
        try:
            cfg = json.loads(t)
        except ValueError as e:
            self.E("BAD_CONFIG", f"{CONFIG}: not valid JSON ({e})")
            return
        if not isinstance(cfg, dict):
            self.E("BAD_CONFIG", f"{CONFIG}: not a JSON object with settings")
            return
        self.config = cfg
        sv = cfg.get("schema_version")
        if not isinstance(sv, int) or sv < 1:
            self.E("BAD_CONFIG", f"{CONFIG}: schema_version must be a positive integer")
            return
        if sv > SCHEMA_VERSION:
            self.E("SCHEMA_TOO_NEW", f"{CONFIG} declares schema {sv}; this validator ({VALIDATOR_VERSION}) "
                                     f"supports schema {SCHEMA_VERSION}. Update rk-guard / records/tools.")
        self.schema = min(sv, SCHEMA_VERSION)
        mv = str(cfg.get("min_validator_version", ""))
        if not mv:
            self.E("BAD_CONFIG", f"{CONFIG}: min_validator_version missing")
        elif version_tuple(mv) > version_tuple(VALIDATOR_VERSION):
            self.E("VALIDATOR_TOO_OLD", f"{CONFIG} requires validator >= {mv}; this is {VALIDATOR_VERSION}")
        init = cfg.get("initialized_utc")
        was, now = self.started(before), self.started(t)
        if was and was <= self.now and (init in (None, "") or now and now > was):
            self.E("CLOCK_RESET", f"{CONFIG}: initialized_utc is {fmt_utc(was)} in the base. Put it back: an empty or "
                                  "later date would start every deadline again")
        if init in (None, ""):
            self.f.add("INFO", "UNINITIALIZED", "records not initialized yet: schedule and check-log deadlines "
                       "start when you run `python3 -I records/tools/rk_validate.py init`")
        else:
            d = self.strict_date(f"{CONFIG} initialized_utc", str(init))
            self.initialized = d
            if d is None:
                self.initialized = self.now  # malformed already reported; do not also start an expired clock

    @property
    def uninitialized(self):
        return self.schema >= 1 and self.initialized is None

    # -- 1. registry and workstream completeness (RK-020)
    def check_registry(self):
        path = R + "/REGISTRY.md"
        t = self.snap.text(path)
        dirs = self.ws_dirs()
        if t is None:
            if dirs:
                self.E("REGISTRY_MISSING", f"{path} missing but records/workstreams/ has {', '.join(dirs)}")
            return
        tables = [tb for tb in md_tables(t) if tb["header"] and tb["header"][0].lower() == "slug"]
        if not tables:
            self.E("REGISTRY_SCHEMA", f"{path}: no workstream table (first column 'Slug')")
            return
        tb = tables[0]
        hdr = [h.lower() for h in tb["header"]]
        has_prefix = "prefix" in hdr
        if self.schema >= 1 and not has_prefix:
            self.E("REGISTRY_SCHEMA", f"{path}: schema 1 needs a 'Prefix' column after 'Slug'")
        elif not has_prefix:
            self.f.add("MIGRATE", "REGISTRY_NO_PREFIX", f"{path}: no Prefix column; workstream ID prefixes "
                       "are not validated")
        idx = {h: n for n, h in enumerate(hdr)}
        seen_slug, seen_prefix = {}, {}
        for ln, cells in tb["rows"]:
            if len(cells) != len(hdr):
                self.E("REGISTRY_SCHEMA", f"{path} line {ln}: {len(cells)} cells, expected {len(hdr)}")
                continue
            slug = cells[idx["slug"]].strip("` ")
            if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", slug):
                self.E("REGISTRY_SCHEMA", f"{path} line {ln}: bad slug '{slug}'")
                continue
            if slug in seen_slug:
                self.E("REGISTRY_DUPLICATE", f"{path} line {ln}: workstream {slug} already registered on line "
                                             f"{seen_slug[slug]}")
                continue
            seen_slug[slug] = ln
            prefix = None
            if has_prefix:
                prefix = cells[idx["prefix"]].strip("` ")
                if not valid_prefix(prefix):
                    self.E("REGISTRY_SCHEMA", f"{path} {slug}: bad or reserved prefix '{prefix}'")
                    prefix = None
                elif prefix in seen_prefix:
                    self.E("REGISTRY_DUPLICATE", f"{path} {slug}: prefix {prefix} already used by "
                                                 f"{seen_prefix[prefix]}")
                    prefix = None
                else:
                    seen_prefix[prefix] = slug
            status = cells[idx["status"]].strip("` ") if "status" in idx else ""
            if status not in REGISTRY_STATUSES:
                self.E("REGISTRY_SCHEMA", f"{path} {slug}: status '{status}' must be one of "
                                          f"{', '.join(REGISTRY_STATUSES)}")
            folder_col = next((h for h in hdr if h.startswith("repo folder")), None)
            want = f"records/workstreams/{slug}/"
            if folder_col is not None and cells[idx[folder_col]].strip("` ") != want:
                self.E("REGISTRY_SCHEMA", f"{path} {slug}: Repo Folder must be `{want}`")
            self.registry.append({"slug": slug, "prefix": prefix, "status": status})
            if prefix:
                self.prefix_by_slug[slug] = prefix
            required = WS_REQUIRED_V1 if self.schema >= 1 else WS_REQUIRED
            missing = [fn for fn in required if not self.snap.exists(want + fn)]
            if missing:
                self.E("WORKSTREAM_INCOMPLETE", f"workstream {slug}: missing {', '.join(missing)}")
        for d in dirs:
            if d not in seen_slug:
                self.E("WORKSTREAM_UNREGISTERED", f"records/workstreams/{d}/ is not registered in {path}")

    # -- 2. ledgers (D-185 rules 1, 2, 4; RK-021, RK-022, RK-023, RK-004)
    def lint_ledger(self, path, label, loc, prefix):
        t = self.snap.text(path)
        ids = set()
        self.ledger_by_loc[loc] = ids
        if t is None:
            self.E("LEDGER_MISSING", f"{label} missing")
            return
        rows = read_csv_text(t)
        if not rows or rows[0] != LEDGER_HEADER:
            self.E("LEDGER_SCHEMA", f"{label} header must be: {','.join(LEDGER_HEADER)}")
            return
        first = {}
        for n, r in enumerate(rows[1:], start=2):
            if not any(c.strip() for c in r):
                continue
            if len(r) != len(LEDGER_HEADER):
                self.E("LEDGER_SCHEMA", f"{label} line {n}: {len(r)} fields, expected {len(LEDGER_HEADER)}")
                continue
            i, item, status, ev, ver = r[0].strip(), r[2].strip(), r[3].strip(), r[5].strip(), r[6].strip()
            if not re.fullmatch(r"[A-Z0-9]+(-[A-Za-z0-9]+)+", i):
                self.E("LEDGER_ID", f"{label} line {n}: bad id '{i}'")
            elif prefix and not i.startswith(prefix + "-"):
                self.E("LEDGER_ID", f"{label} line {n}: id '{i}' must use this workstream's prefix {prefix}-")
            if i in first:
                self.E("LEDGER_DUPLICATE", f"{label} line {n}: duplicate id {i} (first on line {first[i]})")
                continue
            if i in self.ledger_rows:
                self.E("LEDGER_DUPLICATE", f"{label} line {n}: id {i} is also used in "
                                           f"{self.ledger_rows[i]['label']}")
            first[i] = n
            ids.add(i)
            m = STATUS_RE.match(status)
            word, extras = (m.group(1), m.group(2).split()) if m else (None, [])
            dues, bad_extra = [], []
            for tok in extras:
                dm = DUE_TOKEN_RE.match(tok)
                if dm:
                    dues.append(dm.group(1))
                elif tok not in ("LIVE", "PASS"):
                    bad_extra.append(tok)
            if not m or bad_extra:
                if m and word == "Done" and PARTIAL_WORD_RE.search(status):
                    self.E("CONTRADICTORY_CLOSURE", f"{label} {i}: Done status contains partial wording "
                           f"('{status[:60]}'); close the delivered part and open a separate row for the "
                           "remaining work (D-185 rule 2)")
                else:
                    self.E("LEDGER_STATUS", f"{label} {i}: status '{status[:40]}' must be exactly one of "
                           f"{', '.join(STATUS_WORDS)}, optionally followed by due:YYYY-MM-DDTHH:MMZ, LIVE or PASS")
                word = word if m else None
            parts = {int(x) for x in PART_TAG_RE.findall(item)}
            self.ledger_rows[i] = {"loc": loc, "status": word or "", "evidence": ev, "label": label, "line": n,
                                   "parts": parts}
            closed = word in CLOSED_WORDS
            if not closed:
                mf = MULTI_FINDING_RE.search(item)
                if mf and mf.group(1).upper() != mf.group(2).upper():
                    self.E("D185_RULE1", f"{label} {i}: open row bundles multiple findings ({mf.group(1)} and "
                                         f"{mf.group(2)}); split one item per row (D-185 rule 1)")
            if word == "Done":
                if not ev or not ver:
                    self.E("D185_RULE2", f"{label} {i}: Done needs evidence and verified_utc")
                cited = {int(x) for x in PART_CITE_RE.findall(ev)}
                missing = sorted(parts - cited)
                if missing:
                    self.E("D185_RULE2", f"{label} {i}: Done missing evidence for acceptance part(s): "
                           f"{', '.join('A%d' % x for x in missing)} (D-185 rule 2)")
            if word == "Reported" and not ev:
                self.W("REPORTED_NO_POINTER", f"{label} {i}: Reported without a pointer to the owner's report")
            vdate = self.strict_date(f"{label} {i} verified_utc", ver, allow_empty=True) if ver else None
            if not closed:
                for due_s in dues:
                    p = parse_utc(due_s)
                    if not p:
                        self.E("BAD_DATE", f"{label} {i}: malformed due timestamp '{due_s}'")
                    elif self.now > p[0]:
                        self.E("D185_RULE4", f"{label} {i}: follow-up deadline {due_s} is overdue "
                                             "(D-185 rule 4 / §5.17)")
                if vdate is not None:
                    age = (self.today - vdate.date()).days
                    if ("LIVE" in extras or "PASS" in extras) and age > 3:
                        self.W("D185_RULE4_STALE", f"{label} {i}: says LIVE/PASS but not Done, unchanged {age} "
                               "days (D-185 rule 4)")
                    elif word == "In progress" and age > 7:
                        self.W("D185_RULE4_STALE", f"{label} {i}: In progress unchanged {age} days (D-185 rule 4)")
            for ref in RECORDS_PATH_RE.findall(ev):
                ref = ref.split("#", 1)[0].rstrip(".")
                if not (self.snap.exists(ref) or any(p.startswith(ref.rstrip("/") + "/") for p in self.snap.files())):
                    self.E("ORPHAN_REFERENCE", f"{label} {i}: evidence names {ref}, which does not exist")

    # -- 3. evidence identity (REG-017 / RK-003)
    def evidence_files(self):
        out = [(R + "/EVIDENCE.csv", "root", R + "/WORK_LEDGER.csv")]
        for ws in self.registry or [{"slug": s} for s in self.ws_dirs()]:
            base = f"records/workstreams/{ws['slug']}/"
            out.append((base + "EVIDENCE.csv", ws["slug"], base + "WORK_LEDGER.csv"))
        return out

    def current_digest(self, ref, kind):
        """('ok', digest) | ('missing', why) for file and section references."""
        path, _, sec = ref.partition("#")
        b = self.snap.read(path)
        if b is None:
            return "missing", f"{path} does not exist in this snapshot (deleted or renamed?)"
        if kind == "file":
            return "ok", digest_of(b)
        try:
            text = b.decode("utf-8").replace("\r\n", "\n")
        except UnicodeDecodeError:
            return "missing", f"{path} is not UTF-8 text, so it has no sections"
        if not sec:
            return "missing", f"section reference '{ref}' needs PATH#SECTION-ID"
        body = section_text(text, sec)
        if body is None:
            return "missing", f"section '{sec}' not found in {path}"
        return "ok", digest_of(body.encode("utf-8"))

    def base_evidence(self):
        """{(ledger_id, evidence_ref): (path, stripped row)} from the base's evidence manifests."""
        out = {}
        if self.base is None:
            return out
        for path, _, _ in self.evidence_files():
            bt = self.base.text(path)
            br = read_csv_text(bt) if bt else []
            if not br or br[0] != EVIDENCE_HEADER:
                continue
            for r in br[1:]:
                if len(r) == len(EVIDENCE_HEADER) and r[0].strip():
                    out.setdefault((r[0].strip(), r[2].strip()), (path, [c.strip() for c in r]))
        return out

    def check_evidence(self):
        present = False
        base_rows = self.base_evidence()
        cand_keys, cand_notes, cand_readable = set(), {}, True
        for path, ws, ledger_path in self.evidence_files():
            t = self.snap.text(path)
            if t is None:
                continue
            present = True
            rows = read_csv_text(t)
            if not rows or rows[0] != EVIDENCE_HEADER:
                self.E("EVIDENCE_SCHEMA", f"{path} header must be: {','.join(EVIDENCE_HEADER)}")
                cand_readable = False
                continue
            loc_ids = self.ledger_by_loc.get(ledger_path, set())
            seen = {}
            for n, r in enumerate(rows[1:], start=2):
                if not any(c.strip() for c in r):
                    continue
                if len(r) != len(EVIDENCE_HEADER):
                    self.E("EVIDENCE_SCHEMA", f"{path} line {n}: {len(r)} fields, expected {len(EVIDENCE_HEADER)}")
                    continue
                lid, wsv, ref, kind, digest, ver, result, note = [c.strip() for c in r]
                label = f"{path} line {n} ({lid} -> {ref})"
                if (lid, ref) in seen:
                    self.E("EVIDENCE_DUPLICATE", f"{label}: same reference already on line {seen[(lid, ref)]}")
                    continue
                seen[(lid, ref)] = n
                cand_keys.add((lid, ref))
                cand_notes.setdefault(lid, []).append(note)
                if lid not in loc_ids:
                    self.E("EVIDENCE_ORPHAN", f"{label}: ledger id {lid} is not in {ledger_path}")
                    continue
                if wsv != ws:
                    self.E("EVIDENCE_SCHEMA", f"{label}: workstream must be '{ws}' in this file")
                if kind not in EVIDENCE_KINDS:
                    self.E("EVIDENCE_SCHEMA", f"{label}: kind '{kind}' must be one of {', '.join(EVIDENCE_KINDS)}")
                    continue
                if result not in EVIDENCE_RESULTS:
                    self.E("EVIDENCE_SCHEMA", f"{label}: verification_result '{result}' must be one of "
                                              f"{', '.join(EVIDENCE_RESULTS)}")
                    continue
                row_status = self.ledger_rows.get(lid, {}).get("status", "")
                if kind in ("file", "section"):
                    target = ref.partition("#")[0]
                    name = target.rsplit("/", 1)[-1]
                    if target == SUMS or name in ("EVIDENCE.csv", "WORK_LEDGER.csv") or target == CONFIG:
                        self.E("EVIDENCE_SELF_REFERENCE", f"{label}: evidence may not be a ledger, evidence "
                               "manifest, checksum manifest or rk-config.json (its digest would depend on itself)")
                        continue
                if result in ("confirmed", "changed", "retired"):
                    if not ver:
                        self.E("EVIDENCE_SCHEMA", f"{label}: {result} needs verified_utc")
                    else:
                        self.strict_date(f"{label} verified_utc", ver)
                if result in ("changed", "unavailable") and not note:
                    self.E("EVIDENCE_REVIEW_NOTE", f"{label}: '{result}' needs a review_note explaining why the "
                                                   "work status stands")
                if result == "retired":  # REG-044: an ended association is history, kept with its reason
                    if not note:
                        self.E("EVIDENCE_REVIEW_NOTE", f"{label}: 'retired' needs a review_note saying why this "
                                                       "evidence no longer supports the item")
                    continue
                proof = {"ref": ref, "kind": kind, "result": result, "note": note, "seen": False}
                self.evidence.setdefault(lid, []).append(proof)
                if row_status == "Dropped":
                    continue  # historical evidence of dropped work is kept, not re-verified
                if result == "pending":
                    if row_status == "Done":
                        self.E("EVIDENCE_PENDING", f"{label}: Done row with evidence not yet reviewed")
                    else:
                        self.W("EVIDENCE_PENDING", f"{label}: evidence recorded but not yet reviewed")
                    continue
                if kind == "external" or result == "unavailable":
                    self.f.add("UNKNOWN", "EXTERNAL_EVIDENCE", f"{label}: cannot be verified offline; last "
                               f"result '{result}' at {ver or 'never'} (review it at the source)")
                    continue
                if kind == "manual":
                    if not note:
                        self.E("EVIDENCE_REVIEW_NOTE", f"{label}: manual evidence needs a review_note")
                    continue
                if kind == "commit":
                    if not re.fullmatch(r"[0-9a-f]{7,40}", ref):
                        self.E("EVIDENCE_SCHEMA", f"{label}: commit evidence must be a commit SHA")
                    elif not self.in_git or git(["cat-file", "-e", ref + "^{commit}"], self.root).returncode:
                        self.f.add("UNKNOWN", "COMMIT_NOT_AVAILABLE", f"{label}: commit not in this clone "
                                   "(shallow or not fetched); immutable once fetched")
                    else:
                        proof["seen"] = True
                    continue
                if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
                    self.E("EVIDENCE_SCHEMA", f"{label}: verified_digest must be sha256:<64 hex> "
                                              "(record it with `rk_validate.py review`)")
                    continue
                state, cur = self.current_digest(ref, kind)
                if state == "missing":
                    self.E("EVIDENCE_MISSING", f"{lid}: required evidence {ref}: {cur}; update the reference "
                           "and re-verify it with `rk_validate.py review`")
                    continue
                if cur != digest:
                    self.E("STALE_EVIDENCE", f"{lid}: {ref} changed since it was verified at {ver} "
                           f"(recorded {digest[:19]}..., now {cur[:19]}...); review it and record the result with "
                           f"`rk_validate.py review --ledger {lid} --ref {ref} --note ...`")
                proof["seen"] = cur == digest
                b = base_rows.get((lid, ref), (None, None))[1]
                if b is not None and b[4] != digest:
                    bv = parse_utc(b[5])
                    nv = parse_utc(ver)
                    if not note or not nv or (bv and nv[0] <= bv[0]):
                        self.E("REVIEW_RECORD_MISSING", f"{label}: verified_digest changed from the base without a "
                               "new verified_utc and a review_note; a checksum refresh cannot stand in for a review")
        # REG-044: an association in the base that is gone from an active item needs a record of why
        if cand_readable:
            for (lid, ref), (bpath, br) in sorted(base_rows.items()):
                item = self.ledger_rows.get(lid)
                if (lid, ref) in cand_keys or br[6] == "retired" or item is None or item["status"] == "Dropped":
                    continue
                if any(names_replacement(n, ref) for n in cand_notes.get(lid, ())):
                    continue
                self.E("EVIDENCE_REMOVED", f"{lid}: evidence {ref} (in the base's {bpath}) was removed while {lid} "
                       f"is {item['status'] or 'still open'}; keep the row with its reason "
                       f"(`rk_validate.py review --ledger {lid} --ref {ref} --result retired --note ...`) or say "
                       f"'replaces {ref}' in the review_note of the row that replaces it")
        # legacy prose evidence -> migration finding (never silently treated as verified)
        referenced = set()
        for path, ws, _ in self.evidence_files():
            t = self.snap.text(path)
            if t:
                for r in read_csv_text(t)[1:]:
                    if r and not (len(r) == len(EVIDENCE_HEADER) and r[6].strip() == "retired"):
                        referenced.add(r[0].strip())
        for lid, row in sorted(self.ledger_rows.items()):
            if row["evidence"] and row["status"] != "Dropped" and lid not in referenced:
                self.f.add("MIGRATE", "LEGACY_PROSE_EVIDENCE", f"{row['label']} {lid}: evidence is prose only "
                           "and is not automatically verified; add EVIDENCE.csv rows with `rk_validate.py review`")
        if self.schema >= 1 and not self.snap.exists(R + "/EVIDENCE.csv"):
            self.E("EVIDENCE_SCHEMA", f"{R}/EVIDENCE.csv missing (schema 1)")
        elif not present and self.schema == 0:
            pass

    def check_proof(self):
        """--strict: this run has looked up all the evidence of a finished item, and that names each part of the item
        (REG-063). What only its source or a person can confirm stays unknown, whatever its note says."""
        done = [(lid, row) for lid, row in sorted(self.ledger_rows.items()) if row["status"] == "Done"]
        proven = 0
        for lid, row in done:
            unseen, wrong, left = [], [], set(row["parts"])
            for one in self.evidence.get(lid, []):
                named, other = covered_parts(one["note"], row["parts"])
                if other:
                    wrong.append(f"'{other}' in the review_note of {one['ref']} does not count")
                if one["seen"]:
                    left -= named
                else:
                    hint = "; first run git fetch --unshallow" if one["kind"] == "commit" and self.shallow else ""
                    unseen.append(f"{one['ref']} ({one['kind']}, {one['result']}{hint})")
            lacks = [] if lid in self.evidence else ["it has no row in EVIDENCE.csv that counts"]
            lacks += ["this check cannot look up " + ", ".join(unseen)] * bool(unseen) + wrong
            if left:
                lacks.append("nothing that this check has looked up covers " + ", ".join(f"A{n}" for n in sorted(left)))
            if lacks:
                self.E("DONE_NOT_PROVEN", f"{row['label']} {lid}: " + "; ".join(lacks) + (
                    ". A review_note says which parts of the item its evidence shows, each one once, in the form "
                    "'covers: A1,A2'") * bool(wrong or left))
            proven += not lacks
        self.f.add("INFO", "STRICT", f"{proven} of {len(done)} finished items rest on evidence that this check has "
                                     "looked up")

    # -- 4. decisions (RK-017, RK-018, Family B)
    def lint_decisions(self, path, label, ns_prefix, required):
        t = self.snap.text(path)
        if t is None:
            if required:
                self.E("DECISIONS_MISSING", f"{label} missing")
            return {}
        quote_strict = os.environ.get("LEGACY_QUOTES_WARN", "0") != "1"
        found = {}
        for tb in md_tables(t):
            hdr = [h.lower() for h in tb["header"]]
            if not hdr:
                continue
            if hdr[0] in ("qid",):
                for ln, cells in tb["rows"]:
                    q = cells[0].strip("` ") if cells else ""
                    if not q:
                        continue
                    pid = parse_decision_id(q)
                    if not pid or pid[1] != "Q":
                        self.E("QUESTION_ID", f"{label} line {ln}: bad question id '{q}'")
                        continue
                    key = (pid[0], "Q", pid[2])
                    if key in found:
                        self.E("DECISION_DUPLICATE", f"{label} line {ln}: duplicate Q ids: {q}")
                    found[key] = ln
                    self.question_ids.add(q)
                continue
            if hdr[0] != "id":
                continue
            v1 = any("approval type" in h for h in hdr)
            if not v1:
                if self.schema >= 1:
                    self.E("DECISION_SCHEMA", f"{label}: schema 1 decision table needs columns ID | Date (UTC) | "
                           "Approval Type | Owner Words (Verbatim) | Source")
                else:
                    self.f.add("MIGRATE", "DECISION_LEGACY_TABLE", f"{label}: legacy decision table (no Approval "
                               "Type column); quotes are checked loosely")
            for ln, cells in tb["rows"]:
                raw = cells[0].strip("` ") if cells else ""
                if not raw:
                    continue
                pid = parse_decision_id(raw)
                if not pid:
                    self.E("DECISION_ID", f"{label} line {ln}: '{raw}' is not D-nn, BF-nn, Q-nn or <PREFIX>-Dnn")
                    continue
                if ns_prefix is None and pid[0] != "root":
                    self.E("DECISION_ID", f"{label} line {ln}: {raw} is a workstream id; log it in that "
                                          "workstream's DECISION_LOG.md")
                    continue
                if ns_prefix is not None and (pid[0] == "root" or (ns_prefix != "*" and pid[0] != ns_prefix)):
                    self.E("DECISION_ID", f"{label} line {ln}: {raw} must use this workstream's prefix "
                                          f"({ns_prefix if ns_prefix != '*' else '<PREFIX>'}-Dnn)")
                    continue
                key = pid
                if key in found:
                    self.E("DECISION_DUPLICATE", f"{label} line {ln}: duplicate {pid[1]} ids: {raw} (same id as line "
                                                 f"{found[key]})")
                    continue
                found[key] = ln
                if v1:
                    if len(cells) != len(hdr):
                        self.E("DECISION_SCHEMA", f"{label} {raw}: {len(cells)} cells, expected {len(hdr)}")
                        continue
                    self.strict_date(f"{label} {raw} date", cells[1])
                    atype, words, src = cells[2].strip("` ").lower(), cells[3], cells[4]
                    if atype not in APPROVAL_TYPES:
                        self.E("DECISION_SCHEMA", f"{label} {raw}: Approval Type must be quote or card-option")
                    if not is_quoted(words):
                        self.E("DECISION_NO_QUOTE", f"{label} {raw}: missing verbatim owner quote or decision-card "
                               "option (Owner Words must be the owner's exact words in quotation marks) (Family B)")
                    if not src.strip():
                        self.E("DECISION_SCHEMA", f"{label} {raw}: Source (message or card reference) is empty")
                elif pid[1] == "D":
                    row = " | ".join(cells[1:])
                    ok = ('"' in row) or ("“" in row) or ("option" in row.lower()) or ("card" in row.lower())
                    if not ok:
                        msg = f"{label} {raw}: missing verbatim owner quote or decision-card option (Family B)"
                        (self.E if quote_strict else self.W)("DECISION_NO_QUOTE", msg)
        return found

    # -- 5. routing (RK-024) and STATE.md (RK-026)
    def lint_routing(self, slug, prefix):
        path = f"records/workstreams/{slug}/QUESTION_ROUTING.csv"
        t = self.snap.text(path)
        if t is None:
            return None
        rows = read_csv_text(t)
        if not rows or rows[0] != ROUTING_HEADER:
            self.E("ROUTING_SCHEMA", f"{path} header must be: {','.join(ROUTING_HEADER)}")
            return None
        versions, outstanding = {}, 0
        parsed, spelled = {}, {}
        for n, r in enumerate(rows[1:], start=2):
            if not any(c.strip() for c in r):
                continue
            if len(r) != len(ROUTING_HEADER):
                self.E("ROUTING_SCHEMA", f"{path} line {n}: {len(r)} fields, expected {len(ROUTING_HEADER)}")
                continue
            qid, ver, q, st, ans, rcpt, upd = [c.strip() for c in r]
            pid = parse_decision_id(qid)
            if not pid or pid[1] != "Q" or (prefix and pid[0] != prefix):
                self.E("ROUTING_ID", f"{path} line {n}: QID '{qid}' must be {prefix or '<PREFIX>'}-Qnn")
                continue
            if not re.fullmatch(r"[1-9]\d*", ver):
                self.E("ROUTING_SCHEMA", f"{path} {qid}: Version '{ver}' must be a positive integer")
                continue
            key = (qid, int(ver))
            if key in parsed:
                self.E("ROUTING_DUPLICATE", f"{path} {qid} v{ver}: duplicate (QID, Version) row")
                continue
            canon = canonical_qid(qid)
            same = spelled.setdefault((canon, int(ver)), qid)
            if same != qid:
                self.E("ROUTING_DUPLICATE", f"{path} {qid} v{ver}: duplicate (QID, Version) row: {same} v{ver} is "
                                            "the same question (question ids compare by number)")
            parsed[key] = {"status": st, "answer": ans, "line": n}
            if st not in ROUTING_STATUSES:
                self.E("ROUTING_STATUS", f"{path} {qid} v{ver}: status '{st}' must be one of "
                                         f"{', '.join(ROUTING_STATUSES)}")
                continue
            if not q:
                self.E("ROUTING_SCHEMA", f"{path} {qid} v{ver}: Question is empty")
            if st in ROUTING_NEEDS_ANSWER:
                if not ans:
                    self.E("ROUTING_ANSWER", f"{path} {qid} v{ver}: {st} needs the owner's answer verbatim")
                elif placeholder_answer(ans):
                    self.E("ROUTING_ANSWER", f"{path} {qid} v{ver}: '{ans}' is a placeholder, not the owner's answer "
                                             "verbatim (REG-051)")
                if not rcpt:
                    self.E("ROUTING_RECEIPT", f"{path} {qid} v{ver}: {st} needs a ReceiptRef (the owning "
                                              "thread's visible record); a send or a commit is not a receipt")
            self.strict_date(f"{path} {qid} v{ver} Updated", upd)
            self.question_ids.add(qid)
            versions.setdefault(canon, []).append((int(ver), st, qid))
        for vs in versions.values():
            qid, spellings = vs[0][2], sorted({x[2] for x in vs})
            active = [v for v, s, _ in vs if s in ROUTING_ACTIVE]
            if len(active) > 1:
                also = (f" (spelled {', '.join(spellings)}; question ids compare by number)"
                        if len(spellings) > 1 else "")
                self.E("ROUTING_DUPLICATE_ACTIVE", f"{path} {qid}: {len(active)} active versions "
                       f"({', '.join('v%d' % v for v in sorted(active))}){also}; supersede the older ones")
            top = max(v for v, _, _ in vs)
            for v, s, spelling in vs:
                if s in ("Superseded", "SUPERSEDED") and v == top:
                    self.E("ROUTING_STATUS", f"{path} {spelling} v{v}: Superseded but no later version exists")
            outstanding += sum(1 for v, s, _ in vs if s in ROUTING_OUTSTANDING)
        recaptured = self.lint_routing_events(slug, parsed)
        if self.base is not None:
            bt = self.base.text(path)
            if bt:
                br = read_csv_text(bt)
                if br and br[0] == ROUTING_HEADER:
                    for r in br[1:]:
                        if len(r) != len(ROUTING_HEADER) or not r[0].strip():
                            continue
                        key = (r[0].strip(), int(r[1]) if r[1].strip().isdigit() else -1)
                        old_st = r[3].strip()
                        now_row = parsed.get(key)
                        if now_row is None:
                            self.E("ROUTING_TRANSITION", f"{path} {key[0]} v{key[1]}: row removed; routing rows "
                                   "are append-only (supersede or withdraw instead)")
                            continue
                        new_st = now_row["status"]
                        if old_st in ROUTING_CLOSED and new_st != old_st:
                            self.E("ROUTING_TRANSITION", f"{path} {key[0]} v{key[1]}: {old_st} cannot reopen")
                        elif old_st in ROUTING_ORDER and new_st in ROUTING_ORDER and \
                                ROUTING_ORDER[new_st] < ROUTING_ORDER[old_st] and key not in recaptured:
                            self.E("ROUTING_TRANSITION", f"{path} {key[0]} v{key[1]}: {old_st} -> {new_st} goes "
                                   "backwards")
                        elif old_st in ROUTING_DONE and new_st not in ROUTING_DONE + ROUTING_CLOSED:
                            self.E("ROUTING_TRANSITION", f"{path} {key[0]} v{key[1]}: {old_st} -> {new_st} reopens a "
                                   "reconciled answer; record the correction as a new version")
                        if old_st in ROUTING_DONE and r[4].strip() != now_row["answer"]:
                            self.E("ROUTING_TRANSITION", f"{path} {key[0]} v{key[1]}: an accepted answer was "
                                   "edited in place; record the correction as a new version")
        return outstanding

    def lint_routing_events(self, slug, parsed):
        """ROUTING_EVENTS.csv: the receipt trail behind each lifecycle status (REG-035). Returns the questions whose
        trail gained an owner-answer invalidation since the base: their status may move back to CAPTURED (REG-051)."""
        path = f"records/workstreams/{slug}/ROUTING_EVENTS.csv"
        t = self.snap.text(path)
        chains, chain_ids, recaptured = {}, {}, set()
        if t is not None:
            rows = read_csv_text(t)
            if not rows or rows[0] != EVENTS_HEADER:
                self.E("ROUTING_EVENTS_SCHEMA", f"{path} header must be: {','.join(EVENTS_HEADER)}")
                return recaptured
            ids, occurrences = set(), {}
            for n, r in enumerate(rows[1:], start=2):
                if not any(c.strip() for c in r):
                    continue
                if len(r) != len(EVENTS_HEADER):
                    self.E("ROUTING_EVENTS_SCHEMA", f"{path} line {n}: {len(r)} fields, expected {len(EVENTS_HEADER)}")
                    continue
                eid, qid, ver, st, kind, ref, when, _note = [c.strip() for c in r]
                if kind not in SOURCE_KINDS:
                    self.E("ROUTING_EVENTS_SCHEMA", f"{path} line {n}: SourceKind '{kind}' must be one of "
                                                    f"{', '.join(SOURCE_KINDS)}")
                    continue
                occ = occurrences[(qid, ver, st, kind, ref)] = occurrences.get((qid, ver, st, kind, ref), 0) + 1
                if eid != routing_event_id(qid, ver, st, kind, ref, occ):
                    self.E("ROUTING_EVENT_ID", f"{path} line {n}: EventID {eid} does not match its content "
                                               "(edited after it was recorded?)")
                if eid in ids:
                    self.E("ROUTING_EVENT_DUPLICATE", f"{path} line {n}: event {eid} recorded twice")
                    continue
                ids.add(eid)
                self.strict_date(f"{path} line {n} RecordedUTC", when)
                key = (qid, int(ver) if ver.isdigit() else -1)
                if key not in parsed:
                    self.E("ROUTING_EVENT_ORPHAN", f"{path} line {n}: {qid} v{ver} has no QUESTION_ROUTING.csv row")
                    continue
                chains.setdefault(key, []).append((st, kind, ref))
                chain_ids.setdefault(key, []).append(eid)
            if self.base is not None:
                bt = self.base.text(path)
                base_ids = {r[0].strip() for r in read_csv_text(bt)[1:] if r and r[0].strip()} if bt else set()
                for bid in sorted(base_ids - ids):
                    self.E("ROUTING_TRANSITION", f"{path}: event {bid} removed; the receipt trail is append-only")
                for key, chain in chains.items():
                    if any(invalidates_capture(st, kind) and chain_ids[key][i] not in base_ids
                           for i, (st, kind, _ref) in enumerate(chain)):
                        recaptured.add(key)
        for key, row in sorted(parsed.items()):
            st = row["status"]
            chain = chains.get(key)
            label = f"records/workstreams/{slug}/QUESTION_ROUTING.csv {key[0]} v{key[1]}"
            if chain is None:
                if st in LIFECYCLE + LIFECYCLE_SIDE and st != "ASKED":
                    self.E("ROUTING_NO_EVENTS", f"{label}: {st} has no receipt trail in ROUTING_EVENTS.csv "
                                                "(record each stage with route_answer.py)")
                continue
            for prob in check_event_chain(chain):
                self.E("ROUTING_LIFECYCLE", f"{label}: {prob}")
            if chain[-1][0] != st:
                self.E("ROUTING_EVENT_MISMATCH", f"{label}: status {st} but the last recorded event is "
                                                 f"{chain[-1][0]} (run route_answer.py repair)")
        return recaptured

    def lint_state(self, slug, outstanding):
        path = f"records/workstreams/{slug}/STATE.md"
        b = self.snap.read(path)
        if b is None:
            return
        if len(b) > STATE_MAX_BYTES:
            self.E("STATE_TOO_LARGE", f"{path} is {len(b)} UTF-8 bytes (hard limit {STATE_MAX_BYTES}); move "
                                      "detail into the ledger or decision log")
        elif len(b) > STATE_WARN_BYTES:
            self.W("STATE_OVER_BUDGET", f"{path} is {len(b)} UTF-8 bytes (budget {STATE_WARN_BYTES}, hard limit "
                                        f"{STATE_MAX_BYTES}); move detail into the ledger or decision log")
        t = b.decode("utf-8", "replace")
        m = re.search(r"Open Questions:\*{0,2}\s*`?(\d+)`?", t)
        if not m:
            self.W("STATE_COUNT", f"{path}: no 'Open Questions: `N`' line")
        elif outstanding is not None and int(m.group(1)) != outstanding:
            self.E("STATE_COUNT", f"{path} says {m.group(1)} open questions but QUESTION_ROUTING.csv has "
                                  f"{outstanding} outstanding (not yet reconciled, superseded or withdrawn)")

    # -- 6. regression ledgers (RK-027, RK-028)
    def lint_tier2(self, slug, prefix):
        path = f"records/workstreams/{slug}/REGRESSIONS.md"
        t = self.snap.text(path)
        if t is None:
            return
        tbs = [tb for tb in md_tables(t) if tb["header"] and tb["header"][0].lower() == "id"]
        if not tbs or len(tbs[0]["header"]) != 4:
            self.E("REGRESSION_SCHEMA", f"{path}: Tier 2 table must be | ID | Date | Rule (Never Repeat) | "
                                        "Verification Check |")
            return
        seen = set()
        for ln, cells in tbs[0]["rows"]:
            if len(cells) != 4:
                self.E("REGRESSION_SCHEMA", f"{path} line {ln}: {len(cells)} cells, expected 4")
                continue
            rid = cells[0].strip("` ")
            if not re.fullmatch(r"([A-Z][A-Z0-9]*)-REG-\d{3}", rid) or (prefix and not rid.startswith(prefix + "-")):
                self.E("REGRESSION_ID", f"{path} line {ln}: id '{rid}' must be {prefix or '<PREFIX>'}-REG-NNN")
            if rid in seen:
                self.E("REGRESSION_DUPLICATE", f"{path} line {ln}: duplicate id {rid}")
            seen.add(rid)
            self.strict_date(f"{path} {rid} date", cells[1])
            if not cells[2] or not cells[3]:
                self.E("REGRESSION_SCHEMA", f"{path} {rid}: Rule and Verification Check must not be empty")

    def lint_tier1(self):
        path = R + "/REGRESSIONS.md"
        t = self.snap.text(path)
        if t is None:
            return
        tbs = [tb for tb in md_tables(t) if tb["header"] and tb["header"][0].lower() == "id"]
        if not tbs:
            self.E("REGRESSION_SCHEMA", f"{path}: no regression table")
            return
        tb, seen = tbs[0], set()
        if len(tb["header"]) != 6:
            self.E("REGRESSION_SCHEMA", f"{path}: Tier 1 table must have 6 columns (ID | Date | Incident | "
                                        "Rule / Fix | Enforcement Tier | Automated Test / Check)")
            return
        py_files = [p for p in self.snap.files() if p.endswith(".py")]
        for ln, cells in tb["rows"]:
            if len(cells) != 6:
                self.E("REGRESSION_SCHEMA", f"{path} line {ln}: {len(cells)} cells, expected 6")
                continue
            rid = cells[0].strip("` ")
            if not re.fullmatch(r"REG-\d{3}", rid):
                self.E("REGRESSION_ID", f"{path} line {ln}: id '{rid}' must be REG-NNN")
            if rid in seen:
                self.E("REGRESSION_DUPLICATE", f"{path} line {ln}: duplicate id {rid}")
            seen.add(rid)
            self.strict_date(f"{path} {rid} date", cells[1])
            tier, tests = cells[4], cells[5]
            refs = TEST_REF_RE.findall(tests)
            for fname, tname in refs:
                cands = [p for p in py_files if p == fname or p.endswith("/" + fname.split("/")[-1])]
                ok = False
                for c in cands:
                    body = self.snap.text(c) or ""
                    if re.search(r"^\s*def " + re.escape(tname) + r"\s*\(", body, re.M):
                        ok = True
                        break
                if not ok:
                    self.E("REGRESSION_TEST_MISSING", f"{path} {rid}: test {fname}::{tname} does not exist")
            automated = re.search(r"BLOCKS|REFUSES", tier)
            if automated and not refs and not re.search(r"rk-guard:REG-\d{3}", tests):
                self.E("REGRESSION_TEST_MISSING", f"{path} {rid}: enforcement '{tier}' names no test "
                                                  "(file.py::test_name or rk-guard:REG-NNN)")

    # -- 7. variance log (RK-025)
    def lint_variance(self):
        path = R + "/ops/VARIANCE_LOG.md"
        t = self.snap.text(path)
        if t is None:
            self.W("VARIANCE_MISSING", "ops/VARIANCE_LOG.md missing")
            t = ""   # the rows of the base are missed below
        rows = {}
        for ln, line in enumerate(t.splitlines(), 1):
            if not re.match(r"^\|\s*V-\d+", line):
                continue
            cells = md_cells(line)
            vid = cells[0]
            if vid in rows:
                self.E("VARIANCE_DUPLICATE", f"VARIANCE_LOG: duplicate ids: {vid}")
                continue
            if len(cells) != 8:
                self.E("VARIANCE_SCHEMA", f"VARIANCE_LOG {vid}: {len(cells)} cells, expected 8")
                continue
            rows[vid] = cells
            self.strict_date(f"VARIANCE_LOG {vid} UTC", cells[1])
            if cells[7] not in VARIANCE_STATUSES:
                self.E("VARIANCE_SCHEMA", f"VARIANCE_LOG {vid}: status '{cells[7]}' must be Open, Mitigated or Closed")
            elif cells[7] == "Closed" and not cells[4]:
                self.E("VARIANCE_SCHEMA", f"VARIANCE_LOG {vid}: Closed needs evidence")
        if self.base is not None:
            bt = self.base.text(path) or ""
            for line in bt.splitlines():
                if re.match(r"^\|\s*V-\d+", line):
                    old = md_cells(line)
                    new = rows.get(old[0])
                    if new is None:
                        self.E("VARIANCE_TRANSITION", f"VARIANCE_LOG {old[0]}: row removed (append-only)")
                    elif len(old) == 8 and old[7] in VARIANCE_ORDER and new[7] in VARIANCE_ORDER \
                            and VARIANCE_ORDER[new[7]] < VARIANCE_ORDER[old[7]]:
                        self.E("VARIANCE_TRANSITION", f"VARIANCE_LOG {old[0]}: {old[7]} -> {new[7]} goes backwards")

    # -- 8. scheduled check log (RK-007, RK-008, RK-005) and schedule line (v1.5.1); what counts as a check: REG-062
    @staticmethod
    def parse_check_runs(text):
        runs, cur = [], None
        for ln, line in enumerate((text or "").splitlines(), 1):
            if line.startswith("CHECK "):
                cur = {"line": ln, "header": line, "fields": {}, "text": ""}
                runs.append(cur)
            elif cur is not None:
                if line.startswith("```"):
                    cur = None
                    continue
                for seg in line.split(" | "):  # 'OPEN: RK-01 | PENDING DECISIONS: Q-01' holds two fields
                    m = re.match(r"^([A-Z][A-Z /]+):\s*(.*)$", seg.strip())
                    if m:
                        cur["fields"].setdefault(m.group(1).strip(), m.group(2).strip())
            if cur is not None:
                cur["text"] += line.rstrip() + "\n"
        return runs

    def validate_run(self, run, label, report=True):
        """Returns {'n','date','next','result','done','lacks','fields'} or None when malformed. Only a check that is
        'done' counts; 'lacks' says what a COMPLETE one is missing for that: [(severity, code, text)]."""
        bad = []
        m = re.match(r"^CHECK (\d{4}-\d{2}-\d{2} \d{2}:\d{2}) UTC \| run #(\d+) \| prev: (.+)$", run["header"])
        when = parse_utc(m.group(1)) if m else None
        if not when:
            bad.append("header must be 'CHECK YYYY-MM-DD HH:MM UTC | run #N | prev: ...'")
        nxt_s = run["fields"].get("NEXT", "")
        nxt = parse_utc(nxt_s) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", nxt_s) else None
        if not nxt:
            bad.append(f"NEXT '{nxt_s}' must be a valid YYYY-MM-DD")
        if not run["fields"].get("SOURCE"):
            bad.append("SOURCE line missing")
        result = run["fields"].get("RESULT", "")
        if self.schema >= 1 and result not in ("COMPLETE", "INCOMPLETE"):
            bad.append("RESULT must be COMPLETE or INCOMPLETE")
        if when and when[0] > self.now + dt.timedelta(minutes=10):
            bad.append(f"run time {m.group(1)} UTC is in the future")
        if when and nxt and nxt[0].date() < when[0].date():
            bad.append("NEXT is before the run date")
        if bad:
            if report:
                self.E("CHECK_LOG_SCHEMA", f"{label} line {run['line']}: " + "; ".join(bad))
            return None
        lacks, due = [], when[0].date() + dt.timedelta(days=CADENCE_DAYS)
        if result == "COMPLETE" and nxt[0].date() != due:
            lacks.append(("ERROR", "CHECK_LOG_SCHEMA", f"NEXT must be {due}, {CADENCE_DAYS} days after the check"))
        if result == "COMPLETE" and not LINT_RE.match(run["fields"].get("LINT", "")):
            lacks.append(("WARN", "CHECK_NOT_ACCEPTED", "LINT must begin 'rk_validate <version> PASS at <commit>'"))
        return {"n": int(m.group(2)), "date": when[0], "next": nxt[0].date(), "result": result or "no RESULT",
                "text": run["text"].rstrip(),
                "done": self.schema >= 1 and result == "COMPLETE" and not lacks, "lacks": lacks,
                "fields": run["fields"]}

    @staticmethod
    def name_run(v):
        return f"run #{v['n']}, {v['date']:%Y-%m-%d %H:%M} UTC"

    def unknown_commit(self, v):
        """What is wrong with the commit that the report of a check names, or nothing. A shallow clone cannot tell."""
        commit = LINT_RE.match(v["fields"]["LINT"]).group(1) if v["done"] and not self.shallow else ""
        if commit and git(["cat-file", "-e", commit + "^{commit}"], self.root).returncode:
            return f"LINT names the commit {commit}, which this repository does not have"
        return ""

    def reports_elsewhere(self, here, n):
        """The reports with a number above N that only other branches have (HERE are the ones of this tree), the oldest
        first, each with its 'ref'. One counts where a pull request with its log could be merged: it names a commit that
        exists, and its log keeps the reports of this tree up to the last accepted one."""
        if not (self.in_git and self.check_branches):
            return []
        rem = os.environ.get("REMOTE", "origin")
        refs = git(["for-each-ref", "--format=%(refname:short)", f"refs/remotes/{rem}/"], self.root)
        prefix = git(["rev-parse", "--show-prefix"], self.root).stdout.decode().strip()
        known, found = {(v["n"], v["date"]) for v in here}, {}
        kept = {v["text"] for v in here[:1 + max((i for i, v in enumerate(here) if v["done"]), default=-1)]}
        for ref in refs.stdout.decode().split():
            if ref.endswith("/HEAD") or ref == rem:
                continue
            o = git(["show", f"{ref}:{prefix}{CHECK_LOG}"], self.root)
            raws = self.parse_check_runs(o.stdout.decode("utf-8", "replace"))
            whole = kept <= {raw["text"].rstrip() for raw in raws}
            for raw in raws:
                v = self.validate_run(raw, ref, report=False)
                one = v and (v["n"], v["date"])
                if not v or v["n"] <= n or one in known or one in found and (found[one]["done"] or not v["done"]):
                    continue
                wrong = "" if not v["done"] else self.unknown_commit(v) if whole else \
                    "the log of its branch changes or leaves out a report that is accepted here"
                if wrong:
                    v = {**v, "done": False, "lacks": [("WARN", "CHECK_NOT_ACCEPTED", wrong)]}
                found[one] = {**v, "ref": ref}
        return sorted(found.values(), key=lambda v: v["date"])

    def new_reports(self, runs):
        """The log is append-only: the reports of the base stay as they are, in their order. Returns the reports after
        them, and those that stand in the place of another one."""
        old, changed = self.parse_check_runs(self.base.text(CHECK_LOG)), []
        for i, was in enumerate(old):
            if i < len(runs) and runs[i]["text"].rstrip() == was["text"].rstrip():
                continue
            # a report that these rules do not let in may be put right, and the log of a legacy repository as well
            if self.base.text(CONFIG) is not None and self.validate_run(was, "", report=False):
                self.E("CHECK_LOG_REWRITTEN", f"CHECK_LOG: '{was['header'][:60]}' of the base is changed, moved or "
                                              "gone. Put it back as it was; a new check gets a new report below it")
                break
            changed += runs[i:i + 1]
        return runs[len(old):], changed

    def check_new_report(self, run, v):
        """A report that the base does not have was written on the day of its check."""
        tree = self.snap.kind.startswith("tree:")
        commits = f"{self.base.kind[5:]}..{self.snap.kind[5:] if tree else 'HEAD'}"
        head = " | ".join(run["header"].split(" | ")[:2])
        o = git(["log", "-m", "--format=%at", "-S" + head, commits, "--", CHECK_LOG], self.root)
        times = [int(t) for t in re.findall(rb"(?m)^\d+$", o.stdout)]
        written = min(times) if times else None if tree else self.now.timestamp()  # not committed yet: now
        late = (written - v["date"].timestamp()) / 86400 if written else 0
        if late > 1:
            self.E("CHECK_LOG_BACKDATED", f"CHECK_LOG: {self.name_run(v)}, was written {late:.1f} days later. A report "
                                          "has the time of its check and is written within a day; a check that was "
                                          "missed stays missed")

    def check_log(self):
        t = self.snap.text(CHECK_LOG)
        if t is None:
            (self.W if self.uninitialized else self.E)("CHECK_LOG_MISSING", "ops/CHECK_LOG.md missing")
        raws, runs = self.parse_check_runs(t), []
        # records that the base does not have at all came with their log from elsewhere: nothing here can tell how it
        # was written, so the newest report is looked at as it is without a base
        known = self.base is not None and any(self.base.text(name) is not None for name in (CONFIG, CHECK_LOG))
        new, changed = self.new_reports(raws) if known else (raws[-1:], [])
        for raw in raws:
            v = self.validate_run(raw, "CHECK_LOG")
            if not v:
                continue
            runs.append(v)
            is_new = any(raw is one for one in new)
            for sev, code, what in v["lacks"] * is_new:
                self.f.add(sev, code, f"CHECK_LOG line {raw['line']}: run #{v['n']} says COMPLETE and does not count: "
                                      f"{what}" + ("" if known else
                                                   ". If it is already merged, leave it and log a new check"))
            if is_new and known and not self.shallow:
                self.check_new_report(raw, v)
            if known and (is_new or any(raw is one for one in changed)) and self.unknown_commit(v):
                self.E("CHECK_LOG_SCHEMA", f"CHECK_LOG line {raw['line']}: {self.unknown_commit(v)}")
        for a, b in zip(runs, runs[1:]):
            if b["n"] != a["n"] + 1:
                self.E("CHECK_LOG_SCHEMA", f"CHECK_LOG: run #{b['n']} follows run #{a['n']} (numbers must "
                                           "increase by one)")
            if b["date"] < a["date"]:
                self.E("CHECK_LOG_SCHEMA", f"CHECK_LOG: run #{b['n']} is dated before run #{a['n']}")
        if runs:
            self.check_refs(runs[-1])
        if self.uninitialized:
            return
        # the last check that counts, and what was tried after it
        done, start = [v for v in runs if v["done"]], self.initialized
        best = done[-1] if done else None
        waiting = self.reports_elsewhere(runs, best["n"] if best else 0)
        if best:
            gap = f", {(best['date'].date() - done[-2]['date'].date()).days} days after run #{done[-2]['n']}" \
                if len(done) > 1 else ""
            self.f.add("INFO", "LAST_CHECK", f"last accepted check: {self.name_run(best)}{gap}. The next one is due "
                                             f"{best['next']} and overdue from {best['next'] + dt.timedelta(days=2)}")
        else:
            limit = f"; the first one is overdue from {fmt_utc(start + dt.timedelta(days=4))}" if start else ""
            self.f.add("INFO", "LAST_CHECK", "no accepted check yet" + limit)
        later = sorted((runs[runs.index(best) + 1:] if best else runs) + waiting, key=lambda v: v["date"])
        if later:
            which = (" since then" if best else "") + (f" (the last 5 of {len(later)})" if len(later) > 5 else "")
            self.f.add("INFO", "LATER_REPORTS", f"not accepted{which}: " + "; ".join(
                f"{self.name_run(v)}, {v['result']}" + "".join(f", but {what}" for _, _, what in v["lacks"])
                + (f", waiting on {v['ref']}" if "ref" in v else "") for v in later[-5:]))
        # a complete report that waits for its merge puts the error off for the days that a check is good for. The ones
        # that wait behind it add nothing, and WAIT_DAYS after the last accepted check none of them helps any more
        ready, waits = [v for v in waiting if v["done"]], ""
        if ready:
            last_day = (best["date"] if best else start or self.now).date() + dt.timedelta(days=WAIT_DAYS)
            until = min(ready[0]["next"], last_day)
            if self.today <= until:
                waits = f"run #{ready[-1]['n']} (NEXT {ready[-1]['next']}) is on {ready[-1]['ref']}, waiting for " \
                        f"merge. That counts until {until}"
        refused = "".join(f"Run #{v['n']} does not count: {'; '.join(what for _, _, what in v['lacks'])}. "
                          for v in [v for v in later if v["lacks"]][-1:])
        do_it = refused + (f"Merge run #{ready[-1]['n']}, which waits on {ready[-1]['ref']}"
                           if ready and (self.today - ready[-1]["next"]).days <= 1 else
                           "Do the check now, or have it done: records/ops/THREE_DAY_CHECK.md says how")
        if best is None:
            if start is None:
                self.W("CHECK_LOG_NONE", "CHECK_LOG: no scheduled check has run yet" if not runs else
                       "CHECK_LOG: the reports of a legacy repository are not accepted as checks")
            elif (self.now - start).days > 3:
                if waits:
                    self.W("CHECK_LOG_PENDING", f"CHECK_LOG: no completed check accepted here yet; {waits}")
                else:
                    self.E("CHECK_LOG_NONE", f"CHECK_LOG: no scheduled check was accepted since initialization "
                                             f"({fmt_utc(start)}). {do_it}")
            return
        late = (self.today - best["next"]).days
        if late > 1:
            if waits:
                self.W("CHECK_LOG_PENDING", f"CHECK_LOG: this tree's last report (run #{best['n']}) is stale, but "
                                            f"{waits}")
            else:
                self.E("CHECK_LOG_OVERDUE", f"CHECK_LOG: newest completed report (run #{best['n']}, this tree) said "
                                            f"NEXT {best['next']}; {late} days overdue. {do_it}")

    def check_refs(self, run):
        """Referential integrity of the newest report's OPEN, UNPROVEN and PENDING DECISIONS lines (RK-005)."""
        for field, known, what in (("OPEN", set(self.ledger_rows), "ledger"),
                                   ("UNPROVEN", set(self.ledger_rows), "ledger"),
                                   ("PENDING DECISIONS", self.question_ids, "question")):
            val = run["fields"].get(field, "")
            for tok, start in re.findall(r"\b(([A-Z][A-Z0-9]*-[A-Z]?\d+)(?:-[A-Za-z0-9]+)*)\b", val):
                if tok not in known and start not in known:  # "RK-99-1", and also "RK-01-as before"
                    self.E("ORPHAN_REFERENCE", f"CHECK_LOG run #{run['n']}: {field} names {tok}, which is not in "
                                               f"any {what} record")

    def check_schedule(self):
        t = self.snap.text(R + "/ops/THREE_DAY_CHECK.md")
        if t is None:
            if not self.uninitialized:
                self.E("SCHEDULE_LINE", "ops/THREE_DAY_CHECK.md missing: it says how the scheduled check is done and "
                                        "which task runs it")
            return
        m = re.search(r"^Scheduled task:(.*)$", t, re.M)
        if not m:
            self.E("SCHEDULE_LINE", "THREE_DAY_CHECK.md: missing 'Scheduled task:' line")
            return
        val = m.group(1).strip()
        shown = " ".join(val.split())[:60]
        if self.uninitialized:
            return
        if re.match(r"[\W_]*by hand\b", val, re.I):
            self.f.add("INFO", "SCHEDULE", "the records check is done by hand, no task is written down that starts it")
            return
        none = val.upper().startswith("NONE")
        if not none and not NO_TASK_RE.fullmatch(val):
            self.f.add("INFO", "SCHEDULE", f"'{shown}' is written down as the scheduled task: declared, not verified. "
                       "Only the platform that runs it can tell whether it exists and is switched on")
            return
        what = ("" if none else f"'{shown}' names no task. ") + (
            "Write the id of the task, BY HAND if nothing starts the check for you, or NONE (asked YYYY-MM-DD)")
        d = re.search(r"asked (\S+?)\)?$", val)
        if d:
            asked = parse_utc(d.group(1).rstrip(")"))
            if not asked or not asked[1]:
                self.E("BAD_DATE", f"THREE_DAY_CHECK.md: asked date '{d.group(1)}' is not a valid YYYY-MM-DD")
                return
            if asked[0].date() > self.today:
                self.E("FUTURE_DATE", f"THREE_DAY_CHECK.md: asked date {d.group(1)} is in the future")
                return
            age = (self.today - asked[0].date()).days
            if age > 3:
                self.E("SCHEDULE_MISSING", "THREE_DAY_CHECK.md: no scheduled check exists and owner was not "
                                           f"asked in the last 3 days. {what}")
            else:
                self.W("SCHEDULE_MISSING", f"THREE_DAY_CHECK.md: no scheduled check exists yet; owner asked "
                                           f"{asked[0].date()}")
            return
        start = self.initialized
        if start is not None and (self.now - start).days <= 3:
            self.W("SCHEDULE_MISSING", "THREE_DAY_CHECK.md: no scheduled check exists yet; ask the owner within 3 "
                                       f"days of initialization ({fmt_utc(start)}). {what}")
        else:
            self.E("SCHEDULE_MISSING", "THREE_DAY_CHECK.md: no scheduled check exists and owner was not asked in "
                                       f"the last 3 days. {what}")

    # -- 9. secrets, checksums, history, cross-branch IDs
    def check_secrets(self):
        for p in self.snap.files():
            if not p.startswith(R + "/") or p in SECRET_SCAN_SKIP:
                continue
            t = self.snap.text(p)
            if t is None:
                continue
            for n, line in enumerate(t.splitlines(), 1):
                if SECRET_RE.search(line):
                    self.E("SECRET", f"possible secret: {p[len(R) + 1:]}:{n} (value not shown)")

    def check_sums(self):
        raw = self.snap.read(SUMS)
        if raw is None:
            self.E("SUMS_MISSING", "SHA256SUMS missing (run bash records/tools/refresh_sums.sh)")
            return
        listed, bad_lines = {}, []
        for n, line in enumerate(raw.decode("utf-8", "replace").split("\n"), 1):
            if not line:
                continue
            m = re.match(r"^([0-9a-f]{64}) [ *](.+)$", line)
            if not m:
                bad_lines.append(n)
                continue
            listed[m.group(2)] = m.group(1)
        if bad_lines:
            self.E("SUMS_SCHEMA", f"SHA256SUMS: unparseable line(s) {bad_lines[:5]}")
        inv = records_inventory(self.snap)
        rel = {p[len(R) + 1:]: p for p in inv}
        mismatch = [k for k, h in listed.items() if k in rel and sha256_hex(self.snap.read(rel[k]) or b"") != h]
        gone = [k for k in listed if k not in rel]
        unlisted = [k for k in rel if k not in listed]
        if mismatch or gone:
            self.E("SUMS_MISMATCH", "SHA256SUMS: some files do not match (run: bash records/tools/refresh_sums.sh): "
                   + " ".join(sorted(mismatch + gone)[:10]))
        if unlisted:
            self.E("SUMS_UNLISTED", "SHA256SUMS: not listed: " + " ".join(sorted(unlisted)[:10]))

    def check_history(self):
        if self.shallow:
            self.W("SHALLOW_CLONE", "shallow clone (T10b): cross-branch checks may miss history, and when a new check "
                   "report was written is not looked up; run `git fetch --unshallow` (evidence freshness uses content "
                   "digests and is not affected)")

    def id_sources(self):
        srcs = {R + "/DECISION_LOG.md": "decisions", R + "/ops/VARIANCE_LOG.md": "variance",
                R + "/WORK_LEDGER.csv": "ledger"}
        for ws in self.registry or [{"slug": s} for s in self.ws_dirs()]:
            b = f"records/workstreams/{ws['slug']}/"
            srcs.update({b + "DECISION_LOG.md": "decisions", b + "QUESTION_ROUTING.csv": "routing",
                         b + "WORK_LEDGER.csv": "ledger"})
        return srcs

    @staticmethod
    def ids_in(text, kind):
        out = {}
        if kind == "decisions":
            for m in re.finditer(r"^\|\s*`?([A-Z][A-Z0-9]*-[A-Z]{0,2}\d+)`?\s*\|.*$", text, re.M):
                if parse_decision_id(m.group(1)):
                    out[m.group(1)] = m.group(0).strip()
        elif kind == "variance":
            for m in re.finditer(r"^\|\s*(V-\d+)\s*\|.*$", text, re.M):
                out[m.group(1)] = m.group(0).strip()
        else:
            rows = read_csv_text(text)
            for r in rows[1:]:
                if r and r[0].strip():
                    k = r[0].strip() + (f" v{r[1].strip()}" if kind == "routing" and len(r) > 1 else "")
                    out[k] = ",".join(c.strip() for c in r)
        return out

    def check_clashes(self):
        """R17: an ID added here and on another unmerged branch with different text."""
        if not (self.in_git and self.check_branches):
            return
        remote, base = os.environ.get("REMOTE", "origin"), os.environ.get("BASE", "main")
        bref = f"{remote}/{base}"
        if git(["rev-parse", "-q", "--verify", bref], self.root).returncode != 0:
            self.W("ID_CLASH_SKIPPED", f"ID clash check skipped: no {bref}")
            return
        prefix = git(["rev-parse", "--show-prefix"], self.root).stdout.decode().strip()
        out = git(["branch", "-r", "--no-merged", bref], self.root).stdout.decode()
        head = git(["rev-parse", "--abbrev-ref", "HEAD"], self.root).stdout.decode().strip()
        others = [b.strip().lstrip("* ") for b in out.splitlines()]
        others = [b for b in others if b and "->" not in b and b != f"{remote}/{head}"]
        for path, kind in sorted(self.id_sources().items()):
            mine_t = self.snap.text(path)
            if mine_t is None:
                continue
            bt = git(["show", f"{bref}:{prefix}{path}"], self.root)
            base_ids = self.ids_in(bt.stdout.decode("utf-8", "replace"), kind) if bt.returncode == 0 else {}
            mine = {k: v for k, v in self.ids_in(mine_t, kind).items() if k not in base_ids}
            if not mine:
                continue
            for b in others:
                ot = git(["show", f"{b}:{prefix}{path}"], self.root)
                if ot.returncode:
                    continue
                theirs = self.ids_in(ot.stdout.decode("utf-8", "replace"), kind)
                for k in sorted(set(mine) & set(theirs)):
                    if theirs[k] != mine[k]:
                        self.E("ID_CLASH", f"ID clash: {k} ({path}) is added here and on {b} with different text; "
                                           "renumber the later one")

    def name_skipped(self):
        """A pass says nothing about a check that did not run, so the result names it (REG-061)."""
        if not (self.in_git and self.check_branches):
            why = "switched off (--no-branches or CHECK_BRANCHES=0)" if self.in_git else "no Git repository here"
            self.f.add("COVERAGE", "OTHER_BRANCHES", f"{why}: an id that another open branch also gives, or a check "
                                                     "report that waits there, is not noticed")
        if self.base is None:
            self.f.add("COVERAGE", "NO_BASE", "not compared with an earlier state (--compare-base REV): settings, "
                                              "check reports, and rows of evidence, question routing or variances, may "
                                              "be gone or changed unnoticed")

    # -- run everything
    def run(self):
        if self.snap.text(R + "/README.md") is None and not any(p.startswith(R + "/") for p in self.snap.files()):
            self.E("NO_RECORDS", "no records/ folder here")
            return self.f
        self.check_config()
        self.check_registry()
        self.lint_ledger(R + "/WORK_LEDGER.csv", "ledger", R + "/WORK_LEDGER.csv", None)
        for ws in self.registry or [{"slug": s, "prefix": None} for s in self.ws_dirs()]:
            p = f"records/workstreams/{ws['slug']}/WORK_LEDGER.csv"
            if self.snap.exists(p):
                self.lint_ledger(p, f"workstreams/{ws['slug']}/WORK_LEDGER.csv", p, ws.get("prefix"))
        all_dec = {}
        sources = [(R + "/DECISION_LOG.md", "DECISION_LOG.md", None, True)]
        for ws in self.registry or [{"slug": s} for s in self.ws_dirs()]:
            sources.append((f"records/workstreams/{ws['slug']}/DECISION_LOG.md",
                            f"workstreams/{ws['slug']}/DECISION_LOG.md", ws.get("prefix") or "*", False))
        for path, label, ns, req in sources:
            for k, ln in self.lint_decisions(path, label, ns, req).items():
                if k in all_dec and all_dec[k][0] != label:
                    self.E("DECISION_DUPLICATE", f"{label} line {ln}: id also used in {all_dec[k][0]}")
                all_dec.setdefault(k, (label, ln))
        for ws in self.registry or [{"slug": s, "prefix": None} for s in self.ws_dirs()]:
            out = self.lint_routing(ws["slug"], ws.get("prefix"))
            self.lint_state(ws["slug"], out)
            self.lint_tier2(ws["slug"], ws.get("prefix"))
        self.lint_tier1()
        self.check_evidence()
        if self.strict:
            self.check_proof()
        self.lint_variance()
        self.check_log()
        self.check_schedule()
        self.check_secrets()
        self.check_history()
        self.check_clashes()
        self.check_sums()
        self.name_skipped()
        if self.legacy:
            n = 0
            for i in self.f.items:
                if i["severity"] == "ERROR" and i["code"] not in LEGACY_BLOCKING:
                    i["severity"], n = "WARN", n + 1
                    i["message"] += " [legacy repository: advisory until migrated]"
            if n:
                self.f.add("MIGRATE", "LEGACY_ADVISORY",
                           f"{n} finding(s) reported as WARN because this is a legacy repository; they become "
                           "ERROR once records/rk-config.json exists")
        return self.f


# ----------------------------------------------------------------------------------------------------- commands

def cmd_check(a):
    now = parse_now(a.now)
    snap = open_snapshot(a.root, a.snapshot)
    base_spec = a.compare_base or os.environ.get("RK_COMPARE_BASE", "")
    base = open_snapshot(a.root, "tree:" + base_spec) if base_spec else None
    check_branches = os.environ.get("CHECK_BRANCHES", "1") != "0" and not a.no_branches
    c = Checker(a.root, snap, now, base, check_branches, a.strict)
    f = c.run()
    status = "FAIL" if f.failed() else "PASS"
    result = {
        "validator_version": VALIDATOR_VERSION, "schema_version": c.schema, "snapshot": snap.kind,
        "certificate": snap.certificate(), "now": fmt_utc(now), "compare_base": base_spec or None,
        "status": status, "findings": f.items,
    }
    if a.strict:
        result["strict"] = True
    if a.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print(f"rk_validate {VALIDATOR_VERSION} | schema {c.schema} | snapshot {snap.kind} | "
              f"certificate {result['certificate']} | now {result['now']}" + " | strict" * a.strict)
        for sev in Findings.ORDER:
            for i in f.items:
                if i["severity"] == sev:
                    print(f"{sev:<5} {i['code']}: {i['message']}")
        print(status)
    return 1 if f.failed() else 0


def write_atomic(path, data: bytes):
    d = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".rk_tmp_")
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
    try:
        mode = os.stat(path).st_mode & 0o777
    except OSError:
        mode = 0o644
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def cmd_refresh_sums(a):
    snap = WorktreeSnapshot(a.root)
    inv = records_inventory(snap)
    lines = []
    for p in sorted(inv, key=lambda s: s.encode("utf-8")):
        rel = p[len(R) + 1:]
        if "\n" in rel or "\r" in rel:
            print(f"refusing a file name with a line break: {rel!r}", file=sys.stderr)
            return 3
        lines.append(f"{sha256_hex(snap.read(p))}  {rel}\n")
    write_atomic(os.path.join(a.root, *SUMS.split("/")), "".join(lines).encode("utf-8"))
    print(f"SHA256SUMS: {len(lines)} files")
    c = Checker(a.root, WorktreeSnapshot(a.root), parse_now(None), check_branches=False)
    c.check_sums()
    if c.f.failed():
        for i in c.f.items:
            print(i["message"], file=sys.stderr)
        return 1
    print("verify: OK")
    return 0


def cmd_init(a):
    p = os.path.join(a.root, *CONFIG.split("/"))
    try:
        cfg = json.load(open(p, encoding="utf-8"))
    except (OSError, ValueError) as e:
        print(f"cannot read {CONFIG}: {e}", file=sys.stderr)
        return 3
    if cfg.get("initialized_utc"):
        print(f"already initialized at {cfg['initialized_utc']}; nothing changed")
        return 0
    cfg["initialized_utc"] = fmt_utc(parse_now(a.now))
    write_atomic(p, (json.dumps(cfg, indent=2) + "\n").encode("utf-8"))
    print(f"initialized at {cfg['initialized_utc']}: ask the owner about the scheduled check within 3 days and run "
          "the first check within 3 days")
    return cmd_refresh_sums(a)


def find_ledger_location(root, ledger_id):
    snap = WorktreeSnapshot(root)
    locs = [(R + "/WORK_LEDGER.csv", "root", R + "/EVIDENCE.csv")]
    for p in snap.files():
        m = re.match(r"^records/workstreams/([^/]+)/WORK_LEDGER\.csv$", p)
        if m:
            locs.append((p, m.group(1), f"records/workstreams/{m.group(1)}/EVIDENCE.csv"))
    for lp, ws, ep in locs:
        t = snap.text(lp) or ""
        for r in read_csv_text(t)[1:]:
            if r and r[0].strip() == ledger_id:
                return ws, ep
    return None, None


def cmd_review(a):
    if a.result not in EVIDENCE_RESULTS:
        print(f"--result must be one of {', '.join(EVIDENCE_RESULTS)}", file=sys.stderr)
        return 2
    ws, ep = find_ledger_location(a.root, a.ledger)
    if ws is None:
        print(f"refused: ledger id {a.ledger} not found in any WORK_LEDGER.csv", file=sys.stderr)
        return 3
    full = os.path.join(a.root, *ep.split("/"))
    rows = [EVIDENCE_HEADER]
    if os.path.exists(full):
        rows = read_csv_text(open(full, encoding="utf-8").read())
        if not rows or rows[0] != EVIDENCE_HEADER:
            print(f"refused: {ep} header is not {','.join(EVIDENCE_HEADER)}", file=sys.stderr)
            return 3
    idx = next((i for i, r in enumerate(rows) if i and len(r) > 2 and r[0].strip() == a.ledger
                and r[2].strip() == a.ref), None)
    guess = "external" if re.match(r"^[a-z][a-z0-9+.-]*://", a.ref) else ("section" if "#" in a.ref else "file")
    kind = a.kind or (rows[idx][3].strip() if idx else guess)
    if kind not in EVIDENCE_KINDS:
        print(f"--kind must be one of {', '.join(EVIDENCE_KINDS)}", file=sys.stderr)
        return 2
    digest = ""
    if a.result == "retired":
        if not a.note:
            print("refused: --result retired needs --note saying why the association ends", file=sys.stderr)
            return 3
        digest = rows[idx][4].strip() if idx else ""  # the digest last verified; a retired row is history
    elif kind in ("file", "section"):
        c = Checker(a.root, WorktreeSnapshot(a.root), parse_now(a.now), check_branches=False)
        state, cur = c.current_digest(a.ref, kind)
        if state != "ok":
            print(f"refused: {cur}", file=sys.stderr)
            return 3
        digest = cur
    old_digest = rows[idx][4].strip() if idx else ""
    if idx and old_digest and digest and old_digest != digest and not a.note:
        print("refused: the evidence changed since its last review; say what you reviewed with --note",
              file=sys.stderr)
        return 3
    if a.result in ("changed", "unavailable") and not a.note:
        print(f"refused: --result {a.result} needs --note", file=sys.stderr)
        return 3
    row = [a.ledger, ws, a.ref, kind, digest, fmt_utc(parse_now(a.now)), a.result, a.note or ""]
    if idx:
        rows[idx] = row
    else:
        rows.append(row)
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerows(rows)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    write_atomic(full, buf.getvalue().encode("utf-8"))
    print(f"reviewed: {a.ledger} -> {a.ref} ({kind}, {a.result}, {digest or 'no digest'}) in {ep}; "
          "run refresh_sums.sh before committing")
    return 0


def cmd_supersede(a):
    """Mark a project-files draft as superseded by a decision (R15). Accepts D-nn, BF-nn, Q-nn and
    <PREFIX>-Dnn; the id must exist in the decision log that owns its namespace."""
    pid = parse_decision_id(a.decision_id)
    if not pid or pid[1] == "Q" and pid[0] != "root":
        print(f"not a decision id: {a.decision_id}", file=sys.stderr)
        return 2
    d = a.date or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    p = parse_utc(d)
    if not p or not p[1]:
        print(f"bad date: {d}", file=sys.stderr)
        return 2
    f = a.file
    if not os.path.isfile(f):
        print(f"no such file: {f}", file=sys.stderr)
        return 2
    norm = f.replace(os.sep, "/")
    if norm.startswith("records/") or "/records/" in norm:
        print("refusing a file under records/: the records are not drafts", file=sys.stderr)
        return 2
    raw = open(f, "rb").read()
    if b"\0" in raw:
        print("not a text file: mark it in its index instead", file=sys.stderr)
        return 2
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        print("not a UTF-8 text file: mark it in its index instead", file=sys.stderr)
        return 2
    if pid[0] == "root":
        log = R + "/DECISION_LOG.md"
    else:
        known = registered_prefixes(WorktreeSnapshot(a.root).text(R + "/REGISTRY.md")) or {}
        slug = next((s for s, prefix in known.items() if prefix == pid[0]), None)
        if not slug:
            print(f"refused: prefix {pid[0]} is not registered in records/REGISTRY.md", file=sys.stderr)
            return 3
        log = f"records/workstreams/{slug}/DECISION_LOG.md"
    log_text = WorktreeSnapshot(a.root).text(log) or ""
    known = False
    for tb in md_tables(log_text):
        for _, cells in tb["rows"]:
            if cells and parse_decision_id(cells[0]) == pid:
                known = True
    if not known:
        print(f"refused: {a.decision_id} is not in {log}", file=sys.stderr)
        return 3
    if re.search(r"SUPERSEDED [0-9-]+ by ([A-Z0-9]+-[A-Z]?[0-9]+, )*" + re.escape(a.decision_id) + r"\b", text):
        print(f"already marked: {f} ({a.decision_id})")
        return 0
    note = (f"> SUPERSEDED {d} by {a.decision_id}: {a.what.rstrip('.')}. Read {log}, not this draft, "
            "for current state.")
    lines = text.split("\n")
    i = 1 if lines and lines[0].startswith("#") else 0
    if i and len(lines) > 1 and lines[1] == "":
        lines[1:1] = ["", note]
    else:
        lines[i:i] = (["", note, ""] if i else [note, ""])
    write_atomic(f, "\n".join(lines).encode("utf-8"))
    print(f"marked: {f} ({a.decision_id}, {d})")
    return 0


def cmd_build_index(a):
    """Rebuild records/ARTIFACT_INDEX.tsv with one batched `git ls-tree` + `git cat-file --batch` per branch.
    Rows of a store whose scan did not complete are carried forward unchanged (RK-054, RK-055)."""
    root = a.root
    out_path = os.path.join(root, R, "ARTIFACT_INDEX.tsv")
    branches = os.environ.get("BRANCHES", "main").split()
    skip = re.compile(os.environ.get("SKIP_PATTERN", "^records/"))
    globs = os.environ.get("EXTRA_GLOBS", "*.md *.csv *.pdf").split()
    now = fmt_utc(parse_now(None))
    header = ["store", "ref", "path", "sha256", "bytes", "indexed_utc"]
    prev = []
    if os.path.exists(out_path):
        prev = [r.split("\t") for r in open(out_path, encoding="utf-8").read().splitlines()[1:] if r]
    rows, scanned = [], set()
    default = branches[0] if branches else "main"

    def resolve(b):
        for ref in ("origin/" + b, b):
            if git(["rev-parse", "-q", "--verify", ref + "^{commit}"], root).returncode == 0:
                return ref
        return None

    dref = resolve(default)
    default_ids = {}
    if dref:
        for ent in git(["ls-tree", "-r", "-z", dref], root).stdout.decode("utf-8", "replace").split("\0"):
            if ent:
                meta, path = ent.split("\t", 1)
                default_ids[path] = meta.split()[2]
    github_ok = True
    for b in branches:
        ref = resolve(b)
        if not ref:
            print(f"skip: no branch {b}", file=sys.stderr)
            github_ok = False
            continue
        commit = git(["rev-parse", "--short=12", ref], root).stdout.decode().strip()
        snap = GitSnapshot(root, "tree:" + ref)
        paths = [p for p in snap.files() if not skip.search(p)
                 and not (b != default and default_ids.get(p) == snap.blobs[p])]
        snap.preload(paths)
        for p in paths:
            data = snap.read(p)
            if data is None:
                github_ok = False
                continue
            rows.append(["github", f"{b}@{commit}", p, sha256_hex(data), str(len(data)), now])
    if github_ok:
        scanned.add("github")
    import fnmatch
    for d in a.extra:
        store = os.path.basename(os.path.normpath(d))
        if not os.path.isdir(d):
            print(f"skip: no dir {d}", file=sys.stderr)
            continue
        ok = True
        found = []
        for dp, dirs, fns in os.walk(d, onerror=lambda e: None):
            dirs.sort()
            for fn in sorted(fns):
                if ".bak-" in fn or not any(fnmatch.fnmatch(fn, g) for g in globs):
                    continue
                fp = os.path.join(dp, fn)
                try:
                    data = open(fp, "rb").read()
                except OSError:
                    ok = False
                    continue
                found.append([store, "-", os.path.relpath(fp, d).replace(os.sep, "/"), sha256_hex(data),
                              str(len(data)), now])
        rows.extend(found)
        if ok:
            scanned.add(store)
        else:
            rows = [r for r in rows if r[0] != store]
            print(f"incomplete scan of {d}: previous rows for '{store}' kept", file=sys.stderr)
    for r in prev:
        if len(r) != 6:
            continue
        if r[0] not in scanned or (r[0] == "github" and skip.search(r[2])):
            rows.append(r)
    data = "\t".join(header) + "\n" + "".join("\t".join(r) + "\n" for r in rows)
    write_atomic(out_path, data.encode("utf-8"))
    print(f"rows: {len(rows)}  -> {R}/ARTIFACT_INDEX.tsv")
    return 0


def cmd_due(a):
    """Whether the scheduled check has to run now (records/ops/THREE_DAY_CHECK.md, REG-062)."""
    now = parse_now(a.now)
    c = Checker(a.root, WorktreeSnapshot(a.root), now, check_branches=os.environ.get("CHECK_BRANCHES", "1") != "0")
    c.check_config()
    here = [v for v in (c.validate_run(raw, "", False) for raw in c.parse_check_runs(c.snap.text(CHECK_LOG))) if v]
    done = [v for v in here + c.reports_elsewhere(here, 0) if v["done"]]
    if not done:
        print("DUE: there is no accepted check yet")
        return 0
    last = max(done, key=lambda v: v["date"])
    start = last["date"] + dt.timedelta(hours=SKIP_HOURS)
    print(f"{'DUE' if now >= start else 'SKIP'}: the last complete check is {c.name_run(last)}"
          + (f", waiting on {last['ref']}" if "ref" in last else "")
          + f". The next one starts {SKIP_HOURS} hours after it, from {start:%Y-%m-%d %H:%M} UTC on")
    return 0


def cmd_grammar(a):
    """The rule for question ids, so that another tool can use the same one and check that it still does (REG-066)."""
    rule = {
        "grammar": QID_GRAMMAR, "validator_version": VALIDATOR_VERSION, "prefix": PREFIX,
        "reserved_prefixes": sorted(RESERVED_PREFIXES), "workstream_question": rf"{PREFIX}-Q\d+",
        "root_question": r"Q-\d+", "same_question": "the same prefix and the same number: ST-Q01 is ST-Q1",
    }
    if a.json:
        print(json.dumps(rule, indent=2, sort_keys=True))
    else:
        print("\n".join(f"{key}: {', '.join(v) if isinstance(v, list) else v}" for key, v in rule.items()))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="rk_validate.py", description="Canonical record-keeping validator")
    ap.add_argument("--root", default=".", help="records repository root (default: current directory)")
    sub = ap.add_subparsers(dest="cmd")
    c = sub.add_parser("check")
    c.add_argument("--snapshot", default="worktree")
    c.add_argument("--compare-base", default="", help="REV whose records the candidate must evolve from")
    c.add_argument("--now", default=None)
    c.add_argument("--json", action="store_true")
    c.add_argument("--no-branches", action="store_true", help="same as CHECK_BRANCHES=0")
    c.add_argument("--strict", action="store_true",
                   help="also fail for each Done item whose evidence this run cannot look up itself")
    i = sub.add_parser("init")
    i.add_argument("--now", default=None)
    sub.add_parser("refresh-sums")
    rv = sub.add_parser("review")
    rv.add_argument("--ledger", required=True)
    rv.add_argument("--ref", required=True)
    rv.add_argument("--kind", default="")
    rv.add_argument("--result", default="confirmed")
    rv.add_argument("--note", default="")
    rv.add_argument("--now", default=None)
    sp = sub.add_parser("supersede")
    sp.add_argument("file")
    sp.add_argument("decision_id")
    sp.add_argument("what")
    sp.add_argument("--date", default="")
    bi = sub.add_parser("build-index")
    bi.add_argument("extra", nargs="*")
    du = sub.add_parser("due", help="say whether the scheduled check of the records has to run now")
    du.add_argument("--now", default=None)
    gr = sub.add_parser("grammar", help="print the rule for question ids")
    gr.add_argument("--json", action="store_true")
    sub.add_parser("version")
    a = ap.parse_args(argv)
    a.root = os.path.abspath(a.root)
    if a.cmd is None:
        ap.print_help()
        return 2
    if a.cmd == "version":
        print(f"rk_validate {VALIDATOR_VERSION} (schema {SCHEMA_VERSION})")
        return 0
    if a.cmd not in ("check", "grammar") and not os.path.isdir(os.path.join(a.root, R)):
        print("no records/ folder here; run this from the root of the records repository", file=sys.stderr)
        return 3
    return {"check": cmd_check, "init": cmd_init, "refresh-sums": cmd_refresh_sums, "review": cmd_review,
            "supersede": cmd_supersede, "build-index": cmd_build_index, "due": cmd_due,
            "grammar": cmd_grammar}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
