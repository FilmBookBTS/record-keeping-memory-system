#!/usr/bin/env python3
"""
rk-guard 1.0.5 — Deterministic PreToolUse / PostToolUse / PreCompact / SessionStart / UserPromptSubmit / Stop
guardrail for Claude Code Projects Beta (cloud worker threads + Project Coordinator) and Claude Code CLI. Codex CLI is
experimental (RK_HOST=codex-cli) until it has its own end-to-end tests; see HOSTS and `rk_guard.py --compat`.

Pure Python 3.8+ stdlib. Fail-closed on PreToolUse (exit 2 blocks before the tool runs).
The canonical records validator ships next to this file (../validator/rk_validate.py).

1.0.3 (Codex audit Stage 6, REG-031 to REG-036):
- Recovery after compaction is three separate obligations: announce the compaction, reload the skills that were
  active, and successfully re-read the scoped records set. A skill reload alone no longer clears the records lockout
  (RK-031). Only a positively successful observation counts; a failed or unknown tool result never certifies recovery
  (RK-035).
- State is updated as one transaction per event: a per-(session, agent) lock with a bounded wait, a unique temporary
  file, fsync and atomic replacement, and a generation counter (RK-032). The state directory is private (0700) and
  every state, lock and log file is created 0600, whatever the host umask is; old state expires and the audit log is
  rotated (RK-033). Failures are typed diagnostics (STATE_CORRUPT, STATE_UNAVAILABLE, STATE_LOCK_TIMEOUT,
  AUDIT_UNAVAILABLE, GIT_UNAVAILABLE) instead of silent `except: pass` (RK-034).
- Commit checks share one deadline inside the 25 s PreToolUse timeout (RK-043).
- A `SOURCE: records@<branch>:<sha>` citation must match the revision that was actually read, and a fresh check
  only counts in a bound thread when it read that workstream or shared records (RK-036). Reconciliation claims need a
  structured receipt, ANSWER_ACCEPTED(QID,version,owner,remaining,receipt_ref) or a route_answer.py RECEIPT line.
- The soft-gate escape hatch is counted per incident (gate + reply text) and every bypass stays on record as
  UNRESOLVED (RK-038).
- DONE re-ask matching resolves structured item IDs (`ST-04`) in scope; wording that several items or workstreams
  share, an unbound thread using one workstream's wording, or an item without an ID is an advisory
  (`RK_GUARD_ADVISORY[DONE_ITEM_POSSIBLE]` in additionalContext) and never blocks (RK-037).
- A versioned host compatibility matrix (HOSTS); an experimental or unknown host is reported at SessionStart (RK-040).
- Optimizations: hooks.json skips the results of tools that no tracker uses; state is written only when it changed; the
  git revision is read from .git files without a subprocess.

1.0.4:
- From a compaction until the skills are loaded and the records read again, only calls that read may run, in every agent
  of the session. Only the owner can end a recovery that cannot be finished (REG-059, rk_reads.py, rk_recovery.py).
- What was loaded during a compaction still counts when the compaction is over (REG-071).

1.0.5:
- In a project the owner's own words, typed or chosen on a card, open the merge of one pull request once (REG-084,
  rk_merge.py).
"""
from __future__ import annotations

import datetime
import functools
import hashlib
import importlib.util
import json
import os
import posixpath
import re
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path

try:  # POSIX advisory locks; Windows falls back to an exclusive lock file
    import fcntl  # type: ignore
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore

HOOK_VERSION = "1.0.5"
FRESH_SECONDS = int(float(os.environ.get("RK_FRESH_MINUTES", "10")) * 60)
MAX_SOFT_BLOCKS = 2  # soft gates: the third identical attempt passes and stays recorded as UNRESOLVED
STATE_TTL_DAYS = float(os.environ.get("RK_STATE_TTL_DAYS", "7"))
AUDIT_MAX_BYTES = int(os.environ.get("RK_AUDIT_MAX_BYTES", str(1024 * 1024)))
PRETOOL_TIMEOUT_S = 25.0   # hooks.json PreToolUse timeout
COMMIT_CHECK_BUDGET_S = float(os.environ.get("RK_COMMIT_BUDGET_S", "20"))  # one deadline for every commit check
MIN_STEP_S = 1.0           # a check that cannot get at least this much time is reported as incomplete

# How strict each gate is, by the code in its message. A hard one has no way around it. A soft one refuses the same text
# MAX_SOFT_BLOCKS times and then lets it through as UNRESOLVED. An advisory one only adds a note. A code that is missing
# here counts as hard. docs/LIMITATIONS.md lists them all, and a test compares the two lists (REG-065).
GATES = {
    "hard": ("COMPACTION_RELOAD_LOCK", "MAIN_AGENT_RECOVERY_LOCK", "COMPACTION_MESSAGE_LOCK", "COMPACTION_PREASK_LOCK",
             "COMPACTION_ANNOUNCE", "RECEIPT_REQUIRED", "COMBINED_WORKSTREAM_DISPATCH", "COMBINED_QID_DISPATCH",
             "DISPATCH_NOT_CHECKED", "WORKSTREAM_SCOPE_VIOLATION", "ONE_WAY_DOOR_PUSH", "ONE_WAY_DOOR_MERGE",
             "ONE_WAY_DOOR_SETTINGS", "ONE_WAY_DOOR_RM", "ONE_WAY_DOOR_UNREAD", "COMMIT_NOT_CHECKED",
             "RECORDS_CHECK_MISSING", "RECORDS_CHECK_FAILED", "RECORDS_CHECK_INCOMPLETE", "RECORDS_CHECK_ERROR",
             "PRIVACY_CHECK_FAILED"),
    "soft": ("UNCHECKED_STATUS_OR_QUESTION", "COORDINATOR_UNCHECKED_REPLY", "SOURCE_REVISION_MISMATCH",
             "LIVE_STATE_UNCHECKED", "DONE_ITEM_REASK", "PREASK_CHECK_REQUIRED"),
    "advisory": ("DONE_ITEM_POSSIBLE", "COMMIT_CHECK"),
}

# Tool matchers. The first entry for each event in hooks.json matches exactly these names plus mcp__.* (REG-034 keeps
# the two in step). Before every other tool the hook only looks whether a recovery is open.
# A tool that writes to the owner, or to the coordinator who passes it on -> the field with the text (REG-070)
MESSAGE_FIELDS = {"mcp__hearthbot__post_message": "text", "SendUserMessage": "message",
                  "mcp__hearthbot__edit_message": "text", "mcp__hearthbot__post_widget": "text",
                  "PushNotification": "message", "mcp__hearthbot__message_coordinator": "text"}
POST_MSG_TOOLS = {"mcp__hearthbot__post_message", "SendUserMessage"}  # these may carry the notice after a compaction
TO_COORDINATOR = "mcp__hearthbot__message_coordinator"
DECISION_TOOLS = {"mcp__hearthbot__request_decision", "AskUserQuestion"}
FILE_TOOLS = {"Read", "Write", "Edit", "MultiEdit", "Glob", "Grep"}
MUTATING_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
OTHER_TOOLS = {"Bash", "Skill"}
# Both run a command in the shell. Claude Code gives the one of Monitor, as a Bash call, to an entry in hooks.json that
# names Bash and not Monitor, but not when another entry with the same command line matches Monitor (REG-067).
SHELL_TOOLS = {"Bash", "Monitor"}
HANDLED_TOOLS = set(MESSAGE_FIELDS) | DECISION_TOOLS | FILE_TOOLS | MUTATING_TOOLS | OTHER_TOOLS | SHELL_TOOLS
READ_TOOLS = {"Read"}
REPORT_TOOLS = {"SubagentHandback", "StructuredOutput"}  # how an agent hands in its report in some sessions

THREAD_READ_RE = re.compile(
    r"(read_thread|list_threads|get_thread|read_project_chat|list_events|thread_status)",
    re.I,
)
THREAD_SEND_RE = re.compile(
    r"(send_to_thread|message_thread|post_to_thread|send_message|reply_to_thread|dispatch_thread|message_worker|send_thread)",
    re.I,
)
RECORD_FILE_RE = re.compile(
    r"(^|[/\\])records[/\\](STATE\.md|REGISTRY\.md|REGRESSIONS\.md|WORK_LEDGER\.csv|DECISION_LOG\.md|QUESTION_ROUTING\.csv|workstreams[/\\][a-z0-9_-]+[/\\](STATE\.md|REGRESSIONS\.md|WORK_LEDGER\.csv|DECISION_LOG\.md|QUESTION_ROUTING\.csv|ROUTING_EVENTS\.csv))",
    re.I,
)
# The same names as files, in records/ and in the folder of a workstream.
RECORD_NAMES = ("STATE.md", "REGISTRY.md", "REGRESSIONS.md", "WORK_LEDGER.csv", "DECISION_LOG.md",
                "QUESTION_ROUTING.csv")
WORKSTREAM_NAMES = ("STATE.md", "REGRESSIONS.md", "WORK_LEDGER.csv", "DECISION_LOG.md", "QUESTION_ROUTING.csv",
                    "ROUTING_EVENTS.csv")
RECORD_CMD_RE = re.compile(
    r"(checkpoint\.py|ask_once_check\.sh|ask_once\.py|route_answer\.py|check_records\.sh|rk_validate\.py|owner_message_index\.py|recover\.py|records/STATE\.md|records/WORK_LEDGER\.csv|records/DECISION_LOG\.md|records/QUESTION_ROUTING\.csv|records/REGISTRY\.md|records/REGRESSIONS\.md|records/workstreams/)",
    re.I,
)
# A workstream's folder in a path or a text, with a slash behind it or without one (REG-073). A file beside the folders,
# such as records/workstreams/README.md, is none.
WORKSTREAM_PATH_RE = re.compile(
    r"records[/\\]+workstreams[/\\]+([a-z0-9][a-z0-9_-]{1,63})(?![a-z0-9_-]|\.[a-z0-9])", re.I)

# Reply heuristics (Gate 2). RECONCILED_CLAIM_RE stays a short, conservative list on purpose: the durable answer to
# "was it reconciled?" is the receipt lifecycle in QUESTION_ROUTING.csv (route_answer.py), not a growing phrase list.
STATUS_CLAIM_RE = re.compile(
    r"\b(still open|remains open|is open|outstanding|next step|next steps|you need to|please finish|please complete|please run|please upload|not done yet|still pending|ready to merge|all \d+ threads|current status|where we are)\b",
    re.I,
)
RECONCILED_CLAIM_RE = re.compile(
    r"\b(reconciled|answers? accepted|all \d+ (threads|workstreams) (updated|moved forward|synced)|question count (updated|reduced|decremented))\b",
    re.I,
)
# A negated reconciled mention is not a claim (REG-048), and the negation must bind to the claim wording itself
# (REG-053). Reading back from the claim, only these words may stand between it and the negation ("not yet been
# reconciled", "none of the answers are reconciled"), at most NEGATION_REACH of them and at most one noun. Any other
# word or any punctuation ends the search, so "there is no doubt that the answers are reconciled" is a claim.
NEGATION_WORDS = frozenset("not never no none nothing nor neither cannot without".split())
NEGATION_BRIDGE = frozenset((
    "am is are was were be been being has have had do does did will would shall should can could may might must "
    "get gets got gotten yet fully completely entirely totally actually really ever still quite properly formally "
    "officially truly even already all the these those its their any each every both of one").split())
NEGATION_NOUNS = frozenset("answer answers question questions item items it they them qid qids".split())
NEGATION_REACH = 5
WORD_OR_MARK_RE = re.compile(r"[\w'\u2019-]+|[^\w\s]")
# Structured receipts only (RK-036/RK-039): a bare message id or a tool name is not a receipt. The first group is the
# question id, which rk_validate.py judges (REG-066).
ANSWER_ACCEPTED_RE = re.compile(
    r"ANSWER_ACCEPTED\(\s*([^,()\s]+)\s*,\s*v?\d+\s*,\s*[^,()\s][^,()]*,\s*\d+\s*,\s*[^,()\s][^,()]*\)"
)
ROUTE_RECEIPT_RE = re.compile(r"\bRECEIPT\s+[a-z0-9][a-z0-9_-]*/(\S+)\s+v\d+\s+RECONCILED\s+\S+")
SOURCE_CITATION_RE = re.compile(
    r"(SOURCE:\s*records@|PRE-ASK CHECK RUN|CHECKPOINT\b|RECOVERY PACKET|ANSWER_ACCEPTED\s*\()",
    re.I,
)
SOURCE_REF_RE = re.compile(r"SOURCE:\s*records@([^\s:]+):([0-9a-f]{4,40})\b", re.I)
# REG-052: an announcement says that the context was compacted or summarized, or that a compaction occurred. The
# word "compact" alone, as in "the compact version", is not one.
_ANNOUNCE = (r"(?:(?:the|my)\s+)?(?:context|conversation)\s+(?:was|has\s+been|got)\s+(?:just\s+)?"
             r"(?:compacted|summari[sz]ed)"
             r"|(?:(?:the|my)\s+)?(?:context|conversation)\s+compacted"
             r"|(?:(?:a|the)\s+)?(?:context\s+)?compaction\s+(?:just\s+)?(?:occurred|happened|ran|took\s+place)")
COMPACTION_ANNOUNCE_RE = re.compile(rf"\b(?:{_ANNOUNCE})\b", re.I)
# REG-046, REG-052: while recovery is open, the only owner message allowed is an explicit, standalone recovery
# notice, matched whole: the announcement, then reloading the skills and/or re-reading the records, optionally
# "now" and "before continuing" (or proceeding, resuming, going on, acting, I continue...), and nothing else.
_SKILL_NAME = r"[a-z0-9]+(?:[-:][a-z0-9]+)+"  # kebab-case or plugin:skill, e.g. record-keeping
_RELOAD = rf"(?:reloading|reload)\s+(?:(?:the|my)\s+)?(?:{_SKILL_NAME}(?:\s*,\s*{_SKILL_NAME})*\s+)?skills?"
_REREAD = r"(?:re-?reading|re-?read)\s+(?:(?:the|my)\s+)?records/?"
_SUBJECT = r"(?:(?:I\s+am|I'm|I\s+will|I'll)\s+(?:now\s+)?|now\s+)?"
_RECOVERY_ACTION = rf"{_SUBJECT}(?:{_RELOAD}|{_REREAD})"
_BEFORE = (r"(?:\s+before\s+(?:continuing|proceeding|resuming|going\s+on|acting"
           r"|I\s+(?:continue|proceed|resume|go\s+on|act)))?")
RECOVERY_NOTICE_RE = re.compile(
    rf"(?:{_ANNOUNCE})(?:\s*[;:,]\s*|\s+[-\u2013\u2014]\s+|\s+)(?:(?:so|and)\s+)?{_RECOVERY_ACTION}"
    rf"(?:(?:\s*,\s*(?:and\s+)?|\s+and\s+){_RECOVERY_ACTION})?(?:\s+now)?{_BEFORE}\s*[.!]?", re.I)
# A skill named in a notice must be one this agent loads (or record-keeping): a made-up name could carry a claim.
NOTICE_SKILL_NAMES_RE = re.compile(
    rf"\b(?:reloading|reload)\s+(?:(?:the|my)\s+)?({_SKILL_NAME}(?:\s*,\s*{_SKILL_NAME})*)\s+skills?\b", re.I)
NOTICE_MAX_CHARS = 160
NOTICE_EXAMPLE = "Context was compacted; reloading skills and re-reading records before continuing."

# One-way-door Bash patterns (Gate 6)
# A push command, also after `-C DIR` or `-c KEY=VALUE`. The pushed branches are whole tokens (REG-047). Each option can
# be read in one way only: with two ways the time doubles with every one of them.
GIT_PUSH_RE = re.compile(r"(?:^|[;&|\n`(\s])git\s+(?:-[Cc]\s+(?:[^-\s]\S*|-)\s+|-\S+\s+)*push\b")
GIT_PUSH_FORCE_RE = re.compile(
    GIT_PUSH_RE.pattern + r"[^\n;&|]*(\s--force\b|\s-f\b|\s--force-with-lease\b)")
PROTECTED_BRANCHES = ("main", "master")
GH_PR_MERGE_RE = re.compile(r"(?:^|[;&|\n`(\s])gh\s+pr\s+merge\b")
DANGEROUS_RM_RE = re.compile(r"(?:^|[;&|\n`(\s])rm\s+-[a-zA-Z]*r[a-zA-Z]*f[a-zA-Z]*\s+/(?:\s|$)")
# REG-067: a Bash call with one of these words, quotes left out, is read by rk_git.py (see check_one_way_doors). With the
# signs at the end the shell can put any word together.
DOOR_WORDS_RE = re.compile(r"git|\bgh\b|\bhub\b|curl|wget|\bhttps?\b|\bxhs?\b|\bapi\b|\brepo\b|push|merge|commit|\brm\b"
                           r"|[$`{\\]", re.I)


# ------------------------------------------------------------------------------------ host adapters (RK-040)

# The versioned host compatibility matrix. A host's tool names and payload shapes can change without a plugin
# release, so each host says what has actually been verified. `python3 rk_guard.py --compat` prints this as JSON;
# docs/COMPATIBILITY.md is checked against it by the repository tests.
COMPAT_MATRIX_VERSION = "1.0.5"
HOSTS = {
    "claude-code-projects": {
        "name": "Claude Code Projects Beta (cloud threads and Project Coordinator)",
        "status": "supported",
        "detect": "CLAUDE_CODE_REMOTE=true with CLAUDE_CODE_PROJECTS_SESSION set, or with CLAUDE_CODE_ENTRYPOINT "
                  "missing or remote_projects; or RK_HOST=claude-code-projects",
        "events": ["SessionStart", "UserPromptSubmit", "PreCompact", "PreToolUse", "PostToolUse"],
        "owner_messages": "tool",
        "verified": "Offline tests replay Claude Code hook payloads; the Coordinator's send and read tool names are "
                    "pinned with RK_THREAD_SEND_TOOLS / RK_THREAD_READ_TOOLS after observe-mode discovery",
        "limits": "Stop is skipped in cloud threads. A hook sees tool calls, not the context the server assembles "
                  "for a thread, so it cannot establish workstream isolation end to end.",
    },
    "claude-code-cli": {
        "name": "Claude Code CLI (local), and every other session that runs the hooks of a plugin",
        "status": "supported",
        "detect": "every session that is not one of a project: in a terminal, in an editor, in the cloud "
                  "(CLAUDE_CODE_ENTRYPOINT=remote), or a Claude chat with the unified experience; or "
                  "RK_HOST=claude-code-cli",
        "events": ["SessionStart", "UserPromptSubmit", "PreCompact", "PreToolUse", "PostToolUse", "Stop"],
        "owner_messages": "final-reply",
        "verified": "Offline tests replay Claude Code hook payloads, including the local Stop fallback",
        "limits": "Hooks load in new sessions only. The final reply is seen at Stop, after it is shown.",
    },
    "claude-ai-chat": {
        "name": "claude.ai chat without the unified Claude experience (chat-edition skills)",
        "status": "prompt-only",
        "detect": "not applicable: such a chat ignores the hooks of a plugin",
        "events": [],
        "owner_messages": "none",
        "verified": "Nothing is enforced by code; the chat-edition skills are instructions only",
        "limits": "No hooks, no Git, and no commands unless the chat has a code tool. Every rule is guidance.",
    },
    "codex-cli": {
        "name": "Codex CLI (local)",
        "status": "experimental",
        "detect": "RK_HOST=codex-cli (never inferred)",
        "events": ["SessionStart", "PreToolUse", "PostToolUse", "Stop"],
        "owner_messages": "final-reply",
        "verified": "Not verified: no end-to-end Codex install and integration test exists yet",
        "limits": "Codex tool names and payloads differ from Claude Code's, and no adapter maps them. No gate reads "
                  "apply_patch, which changes files there. Treat every gate as unverified until end-to-end tests pass.",
    },
}


def detect_host() -> str:
    """The host this hook runs under: RK_HOST when set (an unknown value is reported, never guessed). A session in the
    cloud is one of a project only when its environment says so, or says nothing (REG-070)."""
    explicit = os.environ.get("RK_HOST", "").strip().lower()
    if explicit:
        return explicit if explicit in HOSTS else "unknown:" + explicit[:40]
    if os.environ.get("CLAUDE_CODE_REMOTE") == "true" and (
            os.environ.get("CLAUDE_CODE_PROJECTS_SESSION")
            or os.environ.get("CLAUDE_CODE_ENTRYPOINT") in (None, "", "remote_projects")):
        return "claude-code-projects"
    return "claude-code-cli"


def owner_messages_are_tool_calls() -> bool:
    """True where every owner message is a tool call the hook sees before it is sent (owner_messages "tool").
    Elsewhere a reply is plain text the hook sees only at Stop, after it is shown (REG-046)."""
    return HOSTS.get(detect_host(), {}).get("owner_messages") == "tool"


def host_coverage_note(host: str) -> str:
    """Empty for a supported host; otherwise the coverage limit to report (RK-040)."""
    if host.startswith("unknown:"):
        return (f"[rk-guard host] RK_HOST={host[8:]} is not in compatibility matrix {COMPAT_MATRIX_VERSION} "
                f"(known: {', '.join(HOSTS)}). Gates run with Claude Code payload assumptions; coverage is unknown.")
    info = HOSTS[host]
    if info["status"] == "experimental":
        return (f"[rk-guard host] {info['name']} is EXPERIMENTAL in compatibility matrix {COMPAT_MATRIX_VERSION}: "
                f"{info['limits']}")
    if info["status"] == "prompt-only":
        return f"[rk-guard host] {info['name']} is prompt-only: {info['limits']}"
    return ""


# --------------------------------------------------------------------------------------------- diagnostics (RK-034)

class StateError(Exception):
    """A typed state failure: code is one of STATE_UNAVAILABLE, STATE_LOCK_TIMEOUT, STATE_DIR_UNSAFE."""

    def __init__(self, code: str, msg: str):
        super().__init__(msg)
        self.code = code


DIAGNOSTICS: list = []


def diag(code: str, msg: str) -> None:
    """Record a typed diagnostic. Printed to stderr at exit; never changes the gate decision by itself."""
    DIAGNOSTICS.append((code, msg))


ADVISORIES: list = []


def advise(code: str, msg: str, ev_meta: dict) -> None:
    """A non-blocking finding: logged, and on PreToolUse returned to Claude as additionalContext (RK-037)."""
    ADVISORIES.append(f"RK_GUARD_ADVISORY[{code}]: {msg}")
    log_audit({"action": "ADVISORY", "code": code, "msg": msg, **ev_meta})


def tell(msg: str) -> None:
    """Something that Claude should know after this event, on the same way."""
    ADVISORIES.append("rk-guard: " + msg)


def load_part(name: str, folder: Path | None = None):
    """Another file of this plugin as a module, from the folder of this one unless another FOLDER is given. A compiled
    copy that was cut off, as a full disk can leave one, does not count."""
    path = str((folder or Path(__file__).resolve().parent) / (name + ".py"))
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    try:
        code = spec.loader.get_code(name)
    except Exception:
        code = spec.loader.source_to_code(spec.loader.get_data(path), path)
    exec(code, module.__dict__)
    return module


@functools.lru_cache(maxsize=1)
def recovery_rules():
    """rk_recovery.py: what may go on while a recovery is open, and what ends it (REG-059)."""
    return load_part("rk_recovery")


@functools.lru_cache(maxsize=1)
def merge_rules():
    """rk_merge.py: which words of the owner let a merge through (REG-084)."""
    return load_part("rk_merge")


PARTS_NEEDED = ("The files rk_git.py, rk_shell.py, rk_commit.py, rk_reads.py, rk_recovery.py and rk_merge.py must be in "
                "the folder of rk_guard.py; install the plugin again when one is missing or damaged.")


def what_failed(error: Exception) -> str:
    """The kind of an error and the file it is about. Never its text, which may show a part of a command."""
    where = getattr(error, "filename", None)
    return f"({type(error).__name__}{': ' + os.path.basename(str(where)) if where else ''})"


def this_build(say: bool = False):
    """Which build of the plugin this is (REG-064), for `--compat` or as a sentence for the note at the start of a
    session. When that cannot be told, the note says so and nothing else changes."""
    plugin = Path(__file__).resolve().parent.parent
    try:
        part = load_part("rk_build")
        return part.spoken(HOOK_VERSION, plugin) if say else part.build(plugin)
    except Exception as error:  # a missing or damaged part included
        return f"rk-guard {HOOK_VERSION}, build unknown {what_failed(error)}." if say else {"error": what_failed(error)}


def flush_diagnostics() -> None:
    for code, msg in DIAGNOSTICS:
        print(f"RK_GUARD_DIAG[{code}]: {msg}", file=sys.stderr)


def utc_now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def utc_iso(dt: datetime.datetime | None = None) -> str:
    return (dt or utc_now()).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s: str | None) -> datetime.datetime | None:
    if not s:
        return None
    try:
        return datetime.datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
    except (TypeError, ValueError):
        return None


def is_fresh(ts: str | None) -> bool:
    dt = parse_iso(ts)
    if not dt:
        return False
    return (utc_now() - dt).total_seconds() <= FRESH_SECONDS


# ------------------------------------------------------------------------------------ private storage (RK-033)

def _uid():
    return os.getuid() if hasattr(os, "getuid") else None


def state_dir() -> Path:
    """The private state directory: RK_STATE_DIR, else $XDG_STATE_HOME/rk-guard, else ~/.local/state/rk-guard.

    A directory other users can write to (such as /tmp) is never used directly: a per-user 0700 subdirectory is.
    """
    raw = os.environ.get("RK_STATE_DIR", "").strip()
    if raw:
        base = Path(raw)
    else:
        xdg = os.environ.get("XDG_STATE_HOME", "").strip()
        base = (Path(xdg) if xdg else Path.home() / ".local" / "state") / "rk-guard"
    try:
        base.mkdir(parents=True, exist_ok=True, mode=0o700)
        st = base.stat()
        uid = _uid()
        if uid is not None and (st.st_uid != uid or st.st_mode & 0o022):
            base = base / f"rk-guard-{uid}"
            base.mkdir(exist_ok=True, mode=0o700)
            st = base.stat()
            if st.st_uid != uid:
                raise StateError("STATE_DIR_UNSAFE", f"{base} belongs to another user")
        if uid is not None and st.st_mode & 0o077:
            os.chmod(base, 0o700)
    except OSError as e:
        raise StateError("STATE_UNAVAILABLE", f"state directory {base}: {e}")
    return base


def as_utf8(text: str) -> bytes:
    """TEXT for a file. UTF-8 has no form for half an emoji, so that is written as its escape, \\ud83d (REG-065)."""
    return text.encode("utf-8", "backslashreplace")


def write_private_atomic(path: Path, data: bytes) -> None:
    """Unique temporary file (created 0600), fsync, atomic replace. An interrupted write leaves the old file."""
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, str(path))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def append_private(path: Path, line: str) -> None:
    if path.is_file() and path.stat().st_size > AUDIT_MAX_BYTES:
        os.replace(str(path), str(path) + ".1")  # keep one rotated generation
    fd = os.open(str(path), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        if hasattr(os, "fchmod"):
            os.fchmod(fd, 0o600)
        os.write(fd, as_utf8(line + "\n"))
    finally:
        os.close(fd)


def log_audit(record: dict) -> None:
    try:
        d = state_dir()
        append_private(d / "rk_guard_audit.jsonl", json.dumps({"utc": utc_iso(), **record}, ensure_ascii=False))
    except (StateError, OSError) as e:
        diag("AUDIT_UNAVAILABLE", f"audit log not written: {e}")


def log_tool_discovery(event: str, session_id: str, tool: str, ti: dict) -> None:
    """Record MCP tool names + top-level input keys only (no values/secrets) for live verification."""
    if not tool.startswith("mcp__"):
        return
    rec = {"utc": utc_iso(), "event": event, "session_id": session_id, "tool": tool,
           "input_keys": sorted(str(k) for k in ti.keys())[:30]}
    try:
        append_private(state_dir() / "rk_guard_tool_discovery.jsonl", json.dumps(rec, ensure_ascii=False))
    except (StateError, OSError) as e:
        diag("AUDIT_UNAVAILABLE", f"tool discovery log not written: {e}")


def mark_seen(event: str, source: str) -> None:
    """Keeps the day on which an event of this host last ran, for `rk_guard.py --seen` (REG-070): whether a host really
    runs a hook shows only there. Nothing else of the event is kept."""
    mark = {"host": detect_host(), "event": " ".join([event, *re.findall(r"[a-z]{1,20}", source)[:1]]),
            "day": utc_iso()[:10]}
    data = json.dumps(mark).encode("utf-8")
    name = re.sub(r"[^\w-]", "-", f"{mark['host']}_{mark['event']}")
    try:
        path = state_dir() / f"rk_guard_seen_{name}.json"
        if not path.is_file() or path.read_bytes() != data:
            write_private_atomic(path, data)
    except (StateError, OSError):
        pass  # the event itself reports a state folder that cannot be used


def seen_events() -> dict:
    """{host: {event: the day it last ran}}"""
    seen: dict = {}
    try:
        paths = sorted(state_dir().glob("rk_guard_seen_*.json"))
    except StateError as e:
        diag(e.code, str(e))
        return seen
    for path in paths:
        try:
            mark = json.loads(path.read_text(encoding="utf-8"))
            seen.setdefault(mark["host"], {})[mark["event"]] = mark["day"]
        except (OSError, ValueError, TypeError, KeyError) as e:
            diag("STATE_UNAVAILABLE", f"{path.name}: {e}")
    return seen


# ----------------------------------------------------------------------------------- transactional state (RK-032)

def state_key(session_id: str, agent_id: str) -> str:
    return hashlib.sha256(as_utf8(f"{session_id}::{agent_id}")).hexdigest()[:20]


def state_path(session_id: str, agent_id: str) -> Path:
    return state_dir() / f"rk_guard_state_{state_key(session_id, agent_id)}.json"


def default_state(session_id: str, agent_id: str) -> dict:
    return {
        "session_id": session_id,
        "agent_id": agent_id,
        "generation": 0,
        "updated_utc": None,
        # recovery obligations (RK-031): each is tracked and cleared on its own
        "compacted": False,
        "compaction_announced": True,
        "needs_reload": [],
        "records_required": [],
        "records_reread": [],
        "records_root": None,          # the folder that holds these records/ (REG-074)
        "recovery_why": "",            # why it asks for everything, when the compaction was not seen to begin
        "compaction_began_utc": None,  # PreCompact came, and the end of that compaction has not come yet (REG-071)
        "compaction_ended_utc": None,
        "refused": False,              # something was held back since the last step of this recovery
        "lost_sent": False,            # the owner was told what cannot be restored, and has not answered yet
        "shell_folder": None,          # where the last Bash call of this recovery starts
        "active_skills": [],
        "last_check_utc": None,
        "last_check_sha": None,
        "last_check_scope": None,
        "last_thread_read_utc": None,
        "live_facts": {},  # REG-055: what live reads returned, per resource and field
        "workstream_scope": None,
        "workstreams_read": [],
        "is_sweeper": False,
        "soft_blocks": {},
        "unresolved_exceptions": [],
        "unverified_observations": 0,
        "state_recovered": None,
        "merge_asks": [],  # the merges that the owner asked for or took back (REG-084, see rk_merge.py)
    }


def is_ask(entry) -> bool:
    """Whether this is an entry of merge_asks as rk_merge.py writes it."""
    kinds = {"number": str, "repo": str, "at": str, "left": int, "call": str}
    return (isinstance(entry, dict) and {name: type(value) for name, value in entry.items()} == kinds
            and parse_iso(entry["at"]) is not None)


def strange_field(data: dict) -> str:
    """The first field of a saved state that does not hold what this version writes there, or "" (REG-059)."""
    for key, value in default_state("", "").items():
        got = data.get(key, value)
        names = key in ("needs_reload", "records_required", "records_reread", "active_skills", "workstreams_read")
        if not isinstance(got, (str, type(None)) if value is None else type(value)) or (
                names and not all(isinstance(name, str) for name in got)) or (
                key == "merge_asks" and not all(map(is_ask, got))):
            return key
    return ""


class StateLock:
    """Per-(session, agent) exclusive lock with a bounded wait (fcntl, or an O_EXCL lock file without it)."""

    def __init__(self, path: Path, timeout: float):
        self.path = Path(str(path) + ".lock")
        self.timeout = timeout
        self.fd = None

    def __enter__(self):
        deadline = time.monotonic() + self.timeout
        if fcntl is not None:
            self.fd = os.open(str(self.path), os.O_RDWR | os.O_CREAT, 0o600)
            while True:
                try:
                    fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return self
                except OSError:
                    if time.monotonic() >= deadline:
                        os.close(self.fd)
                        self.fd = None
                        raise StateError("STATE_LOCK_TIMEOUT", f"could not lock {self.path.name} in {self.timeout}s")
                    time.sleep(0.005)
        while True:  # pragma: no cover - non-POSIX fallback
            try:
                self.fd = os.open(str(self.path), os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
                return self
            except FileExistsError:
                try:
                    if time.time() - self.path.stat().st_mtime > 30:
                        os.unlink(str(self.path))
                        continue
                except OSError:
                    pass
                if time.monotonic() >= deadline:
                    raise StateError("STATE_LOCK_TIMEOUT", f"could not lock {self.path.name} in {self.timeout}s")
                time.sleep(0.005)

    def __exit__(self, *exc):
        if self.fd is not None:
            if fcntl is not None:
                try:
                    fcntl.flock(self.fd, fcntl.LOCK_UN)
                except OSError:
                    pass
                os.close(self.fd)
            else:  # pragma: no cover
                os.close(self.fd)
                try:
                    os.unlink(str(self.path))
                except OSError:
                    pass
        return False


def lock_timeout(event: str) -> float:
    """How many seconds an event waits for the state. A gate has to answer in time. The other events may wait longer:
    what they cannot save has to be done again (REG-071)."""
    given = os.environ.get("RK_LOCK_TIMEOUT_S", "").strip()
    return float(given) if given else 3.0 if event in ("PreToolUse", "Stop") else 10.0


def read_state(path: Path) -> tuple:
    """(outcome, the saved state or None, what went wrong): fresh, loaded, expired, corrupt or unavailable. An open
    recovery does not expire (REG-059)."""
    try:
        data = json.loads(path.read_bytes().decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("state is not a JSON object")
        if strange_field(data):
            raise ValueError(f"the field {strange_field(data)} holds something else than it should")
    except FileNotFoundError:
        return "fresh", None, ""
    except OSError as e:
        return "unavailable", None, str(e)
    except ValueError as e:
        return "corrupt", None, str(e)
    updated = parse_iso(data.get("updated_utc"))
    if updated and (utc_now() - updated).total_seconds() > STATE_TTL_DAYS * 86400 and not any(outstanding(data)):
        return "expired", None, ""
    return "loaded", data, ""


class StateTxn:
    """Load -> modify -> save of one agent's state under its lock. Saves only when something changed."""

    def __init__(self, session_id: str, agent_id: str, timeout: float):
        self.session_id, self.agent_id, self.timeout = session_id, agent_id, timeout
        self.error = ""     # the code when the state could not be locked
        self.kept = False   # whether what this event changed is saved
        self.lock = None
        self.path = None
        self.st = default_state(session_id, agent_id)
        self.loaded_digest = None
        self.writable = False
        self.outcome = "fresh"

    def __enter__(self):
        try:
            self.path = state_path(self.session_id, self.agent_id)
            self.lock = StateLock(self.path, self.timeout)
            self.lock.__enter__()
            self.writable = True
        except StateError as e:
            self.lock, self.error = None, e.code
            diag(e.code, f"{e}; continuing read-only with the last saved state")
        if self.path is not None:
            self._load()
        self.loaded_digest = self._digest()
        return self

    def _load(self):
        p = self.path
        self.outcome, data, why = read_state(p)
        if self.outcome == "unavailable":
            diag("STATE_UNAVAILABLE", f"{p.name}: {why}")
        elif self.outcome == "corrupt":
            q = p.with_name(p.name + ".corrupt-" + utc_now().strftime("%Y%m%dT%H%M%SZ"))
            try:
                if self.writable:
                    os.replace(str(p), str(q))
            except OSError:
                pass
            diag("STATE_CORRUPT", f"{p.name} could not be parsed ({why}); quarantined as {q.name}; recovery "
                                  "obligations re-imposed")
            self.st["state_recovered"] = "corrupt"
        elif data:
            data.pop("last_records_check_tree", None)  # left by the old cache of commit checks; never read (REG-045)
            self.st.update(data)

    def _digest(self):
        return json.dumps(self.st, sort_keys=True, ensure_ascii=False)

    def __exit__(self, exc_type, exc, tb):
        try:
            self.kept = self._digest() == self.loaded_digest
            if exc_type is None and self.writable and not self.kept:
                self.st["generation"] = int(self.st.get("generation") or 0) + 1
                self.st["updated_utc"] = utc_iso()
                try:
                    write_private_atomic(self.path, as_utf8(json.dumps(self.st, ensure_ascii=False, indent=2)))
                    self.kept = True
                except OSError as e:
                    diag("STATE_UNAVAILABLE", f"state not saved: {e}")
        finally:
            if self.lock is not None:
                self.lock.__exit__(None, None, None)
        return False


def prune_state_dir() -> None:
    """Retention: drop expired state files, stray temporary files and lock files without a state. The state of an open
    recovery stays: a session that goes on after a long time is still where it was (REG-059)."""
    try:
        now, old, locks = time.time(), STATE_TTL_DAYS * 86400, []
        for p in state_dir().iterdir():
            n = p.name
            try:
                age = now - p.stat().st_mtime
            except OSError:
                continue
            if not n.startswith("rk_guard_state_"):
                continue
            if n.endswith(".lock"):
                locks += [p] * (age > old)
            elif n.endswith(".tmp") and age > 60 or age > old and (
                    ".corrupt-" in n or n.endswith(".json") and not any(outstanding(read_state(p)[1] or {}))):
                p.unlink()
        for p in locks:
            if not p.with_name(p.name[:-len(".lock")]).exists():
                p.unlink()
    except (StateError, OSError) as e:
        diag("STATE_UNAVAILABLE", f"state pruning skipped: {e}")


# ------------------------------------------------------------------------------------------------ host adapters

def observation(ev: dict):
    """Positive success contract for a PostToolUse event (RK-035): True, False, or None for an unknown shape.

    Only True may stamp a fresh check or satisfy a recovery obligation.
    """
    if ev.get("is_error") is True:
        return False
    return _result_ok(ev.get("tool_response"))


def _result_ok(resp):
    if isinstance(resp, dict):
        if resp.get("is_error") is True or resp.get("isError") is True or resp.get("error"):
            return False
        for k in ("exit_code", "exitCode", "returncode"):
            if k in resp and resp[k] not in (0, None):
                return False
        if resp.get("interrupted") is True or resp.get("success") is False or resp.get("ok") is False:
            return False
        if resp.get("success") is True or resp.get("ok") is True:
            return True
        if any(k in resp for k in ("file", "content", "filePath", "stdout", "structuredContent")):
            return True
        if resp.get("type") == "text":
            return True
        return None
    if isinstance(resp, list):
        if not resp:
            return None
        oks = [_result_ok(x) for x in resp]
        if any(o is False for o in oks):
            return False
        return True if all(o is not None for o in oks) else None
    if isinstance(resp, str):
        s = resp.strip()
        if not s:
            return None
        if s[:1] in "[{":
            try:
                return _result_ok(json.loads(s))
            except ValueError:
                pass
        return False if re.match(r"(error|failed)\b", s, re.I) else True
    return None


def env_tool_set(var_name: str) -> set:
    raw = os.environ.get(var_name, "").strip()
    if not raw:
        return set()
    return {x.strip() for x in raw.split(",") if x.strip()}


def is_thread_read_tool(tool: str) -> bool:
    return tool in env_tool_set("RK_THREAD_READ_TOOLS") or bool(THREAD_READ_RE.search(tool))


def is_thread_send_tool(tool: str) -> bool:
    return tool in env_tool_set("RK_THREAD_SEND_TOOLS") or bool(THREAD_SEND_RE.search(tool))


def is_relevant_tool(tool: str) -> bool:
    """Tools a gate or tracker uses. hooks.json filters on the same set; this is the in-process backstop."""
    return (tool in HANDLED_TOOLS or tool.startswith("mcp__") or tool in env_tool_set("RK_THREAD_READ_TOOLS")
            or tool in env_tool_set("RK_THREAD_SEND_TOOLS"))


def record_files(home: str):
    """The names of all records in the records/ folder of HOME, such as records/STATE.md."""
    base = Path(home) / "records"
    for name in RECORD_NAMES:
        if os.path.isfile(base / name):
            yield "records/" + name
    for folder in sorted(base.glob("workstreams/*")):
        for name in WORKSTREAM_NAMES:
            if os.path.isfile(folder / name):
                yield f"records/workstreams/{folder.name}/{name}"


def records_home(cwd: str) -> str:
    """The folder that holds the records/ of this session (REG-074). The folder of an event follows the shell, so after
    `cd src` the records are looked for upwards too, as far as the repository goes, and then where the session started.
    The nearest folder with a record in it counts. Without one it is the nearest with a records/ folder, or CWD.

    Every gate gets this folder as its cwd. Only what a command or a path means depends on where the shell is."""
    folders = []
    if cwd:
        here = Path(os.path.realpath(cwd))
        above = [here, *here.parents]
        top = next((k for k, folder in enumerate(above) if os.path.exists(folder / ".git")), 0)
        folders = above[:top + 1]
    started = os.environ.get("CLAUDE_PROJECT_DIR", "").strip()
    folders += [Path(started)] if started else []
    having = [folder for folder in folders if os.path.isdir(folder / "records")]
    return str(next((folder for folder in having if any(record_files(str(folder)))), having[0] if having else cwd))


def has_records_dir(cwd: str) -> bool:
    return bool(cwd) and os.path.isdir(os.path.join(cwd, "records"))


def enabled_by(cwd: str) -> str:
    """What turns the reply gates on here, or an empty string when nothing does."""
    for var in ("RK_GUARD_ENABLED", "RK_FORCE_ENABLE"):
        if os.environ.get(var) == "1":
            return f"{var}=1"
    if has_records_dir(cwd):
        return "a records/ folder"
    marker = Path(os.environ.get("RK_MARKER_PATH", "/mnt/project-files/rk_enabled.json"))
    return f"the marker file {marker.name}" if marker.is_file() else ""


def rk_enabled(cwd: str) -> bool:
    return bool(enabled_by(cwd))


def reply_gate_status(cwd: str) -> str:
    """One line for SessionStart: whether the reply gates run in this session, and why (REG-055)."""
    mode = os.environ.get("RK_GUARD_MODE", "enforce").strip().lower()
    why = enabled_by(cwd)
    if not why:
        return ("Reply gates: OFF (no records/ folder, no rk_enabled.json marker file, RK_GUARD_ENABLED not set), so "
                "no reply is checked here.")
    if mode in ("observe", "off"):
        return f"Reply gates: {'OBSERVE ONLY' if mode == 'observe' else 'OFF'} (RK_GUARD_MODE={mode})."
    return f"Reply gates: ON ({why})."


# ------------------------------------------------------------------------------------------ live state (REG-055)
#
# A claim about a live system is allowed only when a read of that same system, in this session, returned the field
# the claim is about with a value that supports it. Two halves:
#   live_reads_from_event()  turns a recognised read into facts: resource + field + value, the GET path, the time
#   check_live_claims()      splits a reply into clauses and finds a supporting fact for each claim
# Both fail closed. An unrecognised read stores nothing, and a claim that cannot be tied to one resource blocks.

class LazyRe:
    """A pattern compiled on first use: most hook events never read a reply, so they do not pay for these."""

    def __init__(self, pattern: str, flags: int = 0):
        self.args = (pattern, flags)

    def __getattr__(self, name):
        return getattr(re.compile(*self.__dict__["args"]), name)


LIVE_MAX_RESOURCES = 60
LIVE_MAX_WORD = 600       # characters; longer runs without a space are cut
LIVE_MAX_SENTENCE = 1000
LIVE_TAIL = 300           # how far before a state word its verb is looked for
_OWNER_REPO = r"([A-Za-z0-9][A-Za-z0-9-]*)/([A-Za-z0-9._-]+)"
_SHA_RE = LazyRe(r"[0-9a-f]{7,40}")
_FULL_SHA_RE = LazyRe(r"[0-9a-f]{40}")
# (kind, path below repos/OWNER/REPO). The group is the resource id. No other endpoint is a live read.
LIVE_PATHS = (
    ("repo", LazyRe(r"")),
    ("pr", LazyRe(r"/pulls/(\d+)")),
    ("issue", LazyRe(r"/issues/(\d+)")),
    ("branch", LazyRe(r"/branches/([A-Za-z0-9._/-]+)")),
    ("branch", LazyRe(r"/git/refs?/heads/([A-Za-z0-9._/-]+)")),
    ("tag", LazyRe(r"/git/refs?/tags/([A-Za-z0-9._/-]+)")),
    ("release", LazyRe(r"/releases/(?:latest|\d+|tags/([A-Za-z0-9._/-]+))")),
    ("ci", LazyRe(r"/commits/([A-Za-z0-9._/-]+)/check-runs")),
    ("run", LazyRe(r"/actions/runs/(\d+)")),
    ("deployment", LazyRe(r"/deployments/(\d+)/statuses")),
)
# field -> path in GitHub's answer
LIVE_FIELDS = {
    "repo": {"private": "private", "visibility": "visibility", "archived": "archived", "full_name": "full_name"},
    "pr": {"merged": "merged", "merged_at": "merged_at", "state": "state", "draft": "draft", "head": "head.sha",
           "head_ref": "head.ref", "base_ref": "base.ref", "number": "number", "repo": "base.repo.full_name"},
    "issue": {"state": "state", "number": "number"},
    "branch": {"commit": "commit.sha", "object": "object.sha"},
    "tag": {"object": "object.sha"},
    "release": {"tag": "tag_name", "draft": "draft", "published_at": "published_at"},
    "ci": {"total": "total_count", "runs": "check_runs"},
    "run": {"status": "status", "conclusion": "conclusion", "id": "id"},
    "deployment": {"state": "state"},
}
_JQ_PATH = r"\.[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*"
_JQ_ENTRY_RE = LazyRe(rf"([A-Za-z_]\w*)(?:\s*:\s*({_JQ_PATH}))?")
_JQ_RUNS_RE = LazyRe(
    r"\{total_count,check_runs:\[\.check_runs\[\]\|\{((?:name|status|conclusion|head_sha)"
    r"(?:,(?:name|status|conclusion|head_sha))*)\}\]\}")
CI_JQ = "{total_count,check_runs:[.check_runs[]|{name,status,conclusion}]}"
PR_JQ = "{state,merged,draft,head:.head.sha,base:.base.ref}"
# Anything that may change GitHub makes earlier reads stale: a push, a gh write, or a connector tool that writes.
_GH_FLAGS = r"(?:\s+-[^\s=]+(?:=\S+|\s+[^\s-]\S*)?){0,4}"  # gh pr -R OWNER/REPO close 1
LIVE_WRITE_CMD_RE = LazyRe(
    r"\bgh" + _GH_FLAGS + r"\s+(?:pr|release|repo|issue|run|workflow|variable|secret|ruleset)" + _GH_FLAGS + r"\s+(?:merge|revert|close|reopen|create|edit|"
    r"delete|ready|rename|archive|unarchive|upload|rerun|cancel|run|enable|disable|sync|review|lock|unlock|transfer|"
    r"update-branch|set)\b")
LIVE_WRITE_API_RE = LazyRe(r"\s-X|\s--method|\s-f|\s-F|\s--field|\s--raw-field|\s--input|\bgraphql\b")
LIVE_TOOL_PR_RE = LazyRe(r"^mcp__[^_]*github.*__(?:get_pull_request|pull_request_read)$", re.I)
LIVE_TOOL_RELEASE_RE = LazyRe(r"^mcp__[^_]*github.*__get_release_by_tag$", re.I)
LIVE_TOOL_READ_NAME_RE = LazyRe(r"^(?:get|list|search|read|view)_|_(?:read|get|list)$", re.I)


def split_simple_command(cmd: str) -> list | None:
    """The words of one plain command, or None when the shell would do anything else with it: an operator, a
    substitution, a redirect, a variable, a glob, a comment, an escape or an open quote."""
    words, cur, quote, started = [], [], "", False
    for ch in cmd.strip():
        if quote:
            if ch == quote:
                quote = ""
            elif quote == '"' and ch in "$`\\!":
                return None
            else:
                cur.append(ch)
        elif ch in "'\"":
            quote, started = ch, True
        elif ch in " \t":
            if started:
                words.append("".join(cur))
                cur, started = [], False
        elif ch in ";&|<>()$`\\\n\r{}*[]!~" or (ch == "#" and not started):
            return None
        else:
            cur.append(ch)
            started = True
    if quote:
        return None
    if started:
        words.append("".join(cur))
    return words


def parse_gh_api_get(cmd: str) -> tuple | None:
    """(path, jq filter or None) for a single `gh api` GET that names repos/OWNER/REPO, else None."""
    words = split_simple_command(cmd)
    if not words or words[:2] != ["gh", "api"]:
        return None
    path = jq = None
    i = 2
    while i < len(words):
        w = words[i]
        name, eq, val = w.partition("=") if w.startswith("--") else (w, "", "")
        if name in ("--jq", "-q", "--method", "-X", "--header", "-H"):
            if not eq:
                i += 1
                if i >= len(words):
                    return None
                val = words[i]
            if name in ("--jq", "-q"):
                if jq is not None:
                    return None
                jq = val
            elif name in ("--method", "-X"):
                if val.upper() != "GET":
                    return None
            elif not re.fullmatch(r"(?:Accept:\s*application/(?:vnd\.github\+)?json"
                                  r"|X-GitHub-Api-Version:\s*[\d-]+)", val, re.I):
                return None
        elif w.startswith("-") or path is not None:
            return None  # an option this parser does not know (-f, -F, --input, --cache, --hostname...)
        else:
            path = w
        i += 1
    return (path, jq) if path else None


def parse_live_path(path: str) -> tuple | None:
    """(owner/repo, kind, id or None) for a recognised GitHub path, else None."""
    path, _, query = path.lstrip("/").partition("?")
    if query and not re.fullmatch(r"per_page=\d+", query):
        return None  # a filter such as check_name= or status= hides part of the answer
    m = re.match(rf"repos/{_OWNER_REPO}(/.*)?$", path)
    if not m:
        return None
    for kind, rx in LIVE_PATHS:
        mm = rx.fullmatch(m.group(3) or "")
        if mm:
            return f"{m.group(1)}/{m.group(2)}".lower(), kind, (mm.group(1) if mm.groups() else None)
    return None


def _dig(obj, dotted: str):
    for part in dotted.split("."):
        if not isinstance(obj, dict) or part not in obj:
            return None
        obj = obj[part]
    return obj


def _plant(obj: dict, dotted: str, value) -> None:
    parts = dotted.split(".")
    for part in parts[:-1]:
        nxt = obj.get(part)
        if not isinstance(nxt, dict):
            nxt = obj[part] = {}
        obj = nxt
    obj[parts[-1]] = value


def decode_live_output(out: str, jq: str | None):
    """(answer, requested paths or None for the whole answer). None when the output cannot be tied to GitHub's own
    fields: only plain field filters are understood, so a filter cannot make up a value."""
    out = out.strip()
    if not out:
        return None
    try:
        if jq is None:
            return json.loads(out), None
        jq = jq.strip()
        if _JQ_RUNS_RE.fullmatch(re.sub(r"\s+", "", jq)):
            return json.loads(out), ["total_count", "check_runs"]
        if re.fullmatch(_JQ_PATH, jq):
            if "\n" in out:
                return None
            try:
                val = json.loads(out)
            except ValueError:
                val = out
            paths, vals = [jq[1:]], [val]
        elif jq[:1] == "{" and jq[-1:] == "}":
            ents = [_JQ_ENTRY_RE.fullmatch(x.strip()) for x in jq[1:-1].split(",")]
            data = json.loads(out)
            if not all(ents) or not isinstance(data, dict):
                return None
            paths = [(e.group(2) or "." + e.group(1))[1:] for e in ents]
            names = [e.group(1) for e in ents]
            if len(set(names)) != len(names) or set(names) != set(data):
                return None  # with a repeated name, jq keeps only the last value
            vals = [data[e.group(1)] for e in ents]
        elif jq[:1] == "[" and jq[-1:] == "]":
            paths = [x.strip() for x in jq[1:-1].split(",")]
            vals = json.loads(out)
            if not all(re.fullmatch(_JQ_PATH, x) for x in paths) or not isinstance(vals, list) \
                    or len(vals) != len(paths):
                return None
            paths = [x[1:] for x in paths]
        else:
            return None
        if len(set(paths)) != len(paths):
            return None
        obj: dict = {}
        for p, v in zip(paths, vals):
            _plant(obj, p, v)
        return obj, paths
    except (ValueError, RecursionError):
        return None


def _is_time(value) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", value))


def _run_state(run: dict) -> str | None:
    """passed, failed, pending or other for a check run or workflow run; None for an answer GitHub does not give."""
    status, end = run.get("status"), run.get("conclusion")
    if status in ("queued", "in_progress", "waiting", "requested", "pending"):
        return "pending"
    if status != "completed":
        return None
    return {"success": "passed", "failure": "failed", "timed_out": "failed", "cancelled": "failed",
            "action_required": "failed", "startup_failure": "failed", "stale": "failed", "neutral": "other",
            "skipped": "other"}.get(end)


def live_facts_from_answer(kind: str, rid: str | None, repo: str, answer, paths: list | None) -> tuple | None:
    """(id, {field: value}) from GitHub's answer, or None when the answer is not about the resource asked for.
    A requested field that is missing becomes None, so it replaces an older value instead of leaving it."""
    if kind == "deployment":  # newest status first
        if paths is not None or not isinstance(answer, list) or not answer:
            return None
        answer = answer[0]
    if not isinstance(answer, dict) or not answer:
        return None
    raw = {f: _dig(answer, p) for f, p in LIVE_FIELDS[kind].items() if paths is None or p in paths}
    if not raw or all(v is None for v in raw.values()) and paths is None:
        return None
    for name in ("full_name", "repo"):
        if raw.get(name) is not None and str(raw[name]).lower() != repo:
            return None  # a renamed or different repository answered
    for name in ("number", "id"):
        if raw.get(name) is not None and str(raw[name]) != str(rid):
            return None
    f: dict = {}
    if kind == "repo":
        if "private" in raw:
            f["public"] = (not raw["private"]) if isinstance(raw["private"], bool) else None
        if raw.get("visibility") is not None or "visibility" in raw and "private" not in raw:
            seen = {"public": True, "private": False, "internal": False}.get(raw["visibility"])
            f["public"] = seen if "private" not in raw or seen == f["public"] else None
        if "archived" in raw:
            f["archived"] = raw["archived"] if isinstance(raw["archived"], bool) else None
    elif kind == "pr":
        if "merged_at" in raw:  # empty proves "not merged" only next to a real state
            known = raw["merged_at"] is None and raw.get("state") in ("open", "closed")
            f["merged"] = True if _is_time(raw["merged_at"]) else False if known else None
        if "merged" in raw:
            f["merged"] = raw["merged"] if isinstance(raw["merged"], bool) else None
        if "state" in raw:
            f["open"] = {"open": True, "closed": False}.get(raw["state"])
        if f.get("merged") and f.get("open") or raw.get("merged") is False and raw.get("merged_at") or (
                raw.get("merged") is True and raw.get("merged_at") is None and "merged_at" in answer):
            f["merged"] = f["open"] = None  # GitHub never answers this
        if "draft" in raw:
            f["draft"] = raw["draft"] if isinstance(raw["draft"], bool) else None
        for k in ("head", "head_ref", "base_ref"):
            if k in raw:
                f[k] = raw[k] if isinstance(raw[k], str) and (k != "head" or _FULL_SHA_RE.fullmatch(raw[k])) else None
    elif kind == "issue":
        if "state" in raw:
            f["open"] = {"open": True, "closed": False}.get(raw["state"])
    elif kind in ("branch", "tag"):
        sha = raw.get("commit") or raw.get("object")
        f["head"] = sha if isinstance(sha, str) and _FULL_SHA_RE.fullmatch(sha) else None
        f["exists"] = True if f["head"] else None
    elif kind == "release":
        tag = raw.get("tag") or rid
        if not isinstance(tag, str) or (rid and tag != rid):
            return None
        rid = tag
        if "draft" in raw:
            f["published"] = (not raw["draft"]) if isinstance(raw["draft"], bool) else None
            if "published_at" in raw and f["published"] and not _is_time(raw["published_at"]):
                f["published"] = None
        f["exists"] = True if raw.get("tag") or isinstance(raw.get("draft"), bool) or _is_time(
            raw.get("published_at")) else None
    elif kind == "ci":
        runs, total = raw.get("runs"), raw.get("total")
        ok = (isinstance(runs, list) and type(total) is int and total == len(runs) > 0
              and all(isinstance(r, dict) and _run_state(r) for r in runs))
        if ok and _SHA_RE.fullmatch(rid or ""):
            ok = all(str(r.get("head_sha") or rid).startswith(rid) for r in runs)
        heads = {r.get("head_sha") for r in runs} if ok else set()
        head = heads.pop() if len(heads) == 1 else None
        if heads or head is not None and not (isinstance(head, str) and _FULL_SHA_RE.fullmatch(head)):
            ok = False  # check runs of more than one commit
        f["head"] = head if ok else None
        f["total"] = total if ok else None  # an incomplete list proves nothing
        for k in ("passed", "failed", "pending"):
            f[k] = sum(1 for r in runs if _run_state(r) == k) if ok else None
    elif kind == "run":
        if "status" in raw and "conclusion" in raw:
            now = _run_state(raw)
            f.update(total=1 if now else None, **{k: int(now == k) for k in ("passed", "failed", "pending")})
    elif kind == "deployment":
        now = {"success": "passed", "failure": "failed", "error": "failed", "inactive": "inactive",
               "pending": "pending", "queued": "pending", "in_progress": "pending"}.get(raw.get("state"))
        for k in ("passed", "failed", "pending"):
            f[k] = now == k if now else None
        f["published"] = f["passed"]
    return (rid, f) if f else None


def _tool_text(resp) -> str | None:
    """The single text body of a tool result, or None."""
    if isinstance(resp, str):
        return resp
    if isinstance(resp, dict):
        if "stdout" in resp:
            return resp["stdout"] if isinstance(resp["stdout"], str) else None
        if isinstance(resp.get("structuredContent"), dict):
            return json.dumps(resp["structuredContent"])
        if resp.get("type") == "text" and isinstance(resp.get("text"), str):
            return resp["text"]
        return _tool_text(resp.get("content"))
    if isinstance(resp, list) and len(resp) == 1:
        return _tool_text(resp[0])
    return None


def about_github(tool: str, ti: dict) -> bool:
    """Whether a connector's tool works on a repository. Some hosts call a connector by an id, not by its name."""
    return "github" in tool.lower() or "owner" in ti and "repo" in ti


def live_tool_target(tool: str, ti: dict) -> tuple | None:
    """(owner/repo, kind, id) of a connector read whose inputs name the owner, repository and number (or tag)."""
    owner, repo = ti.get("owner"), ti.get("repo")
    if not (isinstance(owner, str) and isinstance(repo, str) and re.fullmatch(_OWNER_REPO, f"{owner}/{repo}")):
        return None
    full = f"{owner}/{repo}".lower()
    named = tool in env_tool_set("RK_LIVE_CHECK_TOOLS")
    num = next((ti[k] for k in ("pullNumber", "pull_number", "number") if k in ti), None)
    if (named or LIVE_TOOL_PR_RE.search(tool)) and str(ti.get("method", "get")).lower() == "get" \
            and re.fullmatch(r"\d+", str(num)):
        return full, "pr", str(num)
    if LIVE_TOOL_RELEASE_RE.search(tool) and isinstance(ti.get("tag"), str) and ti["tag"]:
        return full, "release", ti["tag"]
    return None


def may_write_to_github(cmd: str) -> bool:
    """A push, a gh write or a `gh api` call with a method or fields, anywhere in a command."""
    cmd = re.sub(r"[ \t]+", " ", cmd.replace("\\\n", " "))
    if LIVE_WRITE_CMD_RE.search(cmd):
        return True
    for line in cmd.splitlines():
        api = re.search(r"\bgh api\b", line)
        if api and LIVE_WRITE_API_RE.search(line, api.end()):
            return True
        if "api.github.com" in line and re.search(
                r"\s(?:-[A-Za-z]*[XdFT]|--(?:request|data|json|form|upload-file|method|post|body))", line):
            return True  # curl or wget
        for part in re.split(r"[;&|]", line):
            git = re.search(r"\bgit\b", part)
            if git and re.compile(r"\bpush\b").search(part, git.end()):
                return True
    return False


def live_reads_from_event(tool: str, ti: dict, resp, ok, st: dict) -> None:
    """Record what a recognised live read returned. A read that failed, or whose answer cannot be understood,
    removes what was known about that resource; a write to GitHub removes everything."""
    facts = st.setdefault("live_facts", {})
    if tool in SHELL_TOOLS:
        cmd = str(ti.get("command") or "")
        call = parse_gh_api_get(cmd) if tool == "Bash" else None  # what a Monitor prints comes later, as a message
        target = parse_live_path(call[0]) if call else None
        if not target:
            if may_write_to_github(cmd):
                facts.clear()
            return
        path, jq = call
    elif tool.startswith("mcp__"):
        target = live_tool_target(tool, ti)
        if not target:
            if about_github(tool, ti) and not LIVE_TOOL_READ_NAME_RE.search(tool.rsplit("__", 1)[-1]):
                facts.clear()
            return
        path, jq = tool, None
    else:
        return
    repo, kind, rid = target
    text = _tool_text(resp) if ok else None
    dec = decode_live_output(text, jq) if text is not None else None
    got = live_facts_from_answer(kind, rid, repo, *dec) if dec else None
    if got is None:
        if kind == "release" and rid is None:  # releases/latest failed: which release it was about is unknown
            for k in [k for k in facts if k.startswith(f"{repo}|release|")]:
                del facts[k]
        facts.pop(f"{repo}|{kind}|{rid or ''}", None)
        return
    rid, fields = got
    key = f"{repo}|{kind}|{rid or ''}"
    now = utc_iso()
    ent = facts.pop(key, {"repo": repo, "kind": kind, "id": rid or "", "fields": {}})
    ent.update(path=path, utc=now)
    for name, value in fields.items():
        ent["fields"][name] = [value, now]
    facts[key] = ent
    while len(facts) > LIVE_MAX_RESOURCES:
        del facts[next(iter(facts))]


# --- the claims in a reply

_NOT_A_NAME = (
    "a an the this that these those its it our your my their his her project's any every each no some one both all "
    "main master whole entire same new other github gitlab public private archived merged unmerged open closed live "
    "published unpublished released unreleased draft green red passing failing failed pending renamed and or but so "
    "for from in of on to with by is are was were be been has have had not still now already also make made making "
    "making keep if when once while because since production general review progress total time place full fact short "
    "line order case use turn scope detail practice theory january february march april may june july august "
    "september october november december monday tuesday wednesday thursday friday saturday sunday today yesterday "
    "tomorrow question particular addition itself me you him them mine yours ours here there last").split()
_NOT_A_NAME = frozenset(_NOT_A_NAME)
_NOT_AFTER_THE = frozenset(  # "PR 1 in this project"
    "project plan list table thread chat meantime end session conversation round step phase sprint morning afternoon "
    "evening night week month".split())
# "release notes", "repo name", "PR description": the noun after the resource is the subject, not the resource.
_COMPOUND = (r"(?!\s+layouts?\b)(?!['\u2019]s\s+(?!merged|public|private|open|closed|live|green|red|archived|"
             r"published|released|still|"
             r"now|not|already|status|state))"
             r"(?!-|\s+-\w)(?!\s+(?:notes?|names?|descriptions?|titles?|bod(?:y|ies)|files?|pages?|templates?|links?|"
             r"urls?|"
             r"process|plans?|steps?|dates?|candidates?|folders?|settings|owners?|configs?|configuration|"
             r"history|comments?|reviews?|numbers?|protection|rules?|checklist|guide|scripts?|tests?|"
             r"instructions|messages?|work|manager|identity|checks?|jobs?|runs?|branch(?:es)?|text|badge|readme|"
             r"message|policy|preparation|prep|zips?|assets?)\b)")
# "issues" to settle, with the plan or in a text are problems, not GitHub issues.
_ISSUE = (r"\bissues?\b" + _COMPOUND + r"(?!\s+(?:to|with|about|around|tracke?rs?|tracking|lists?|tabs?|boards?|"
          r"labels?|forms?|sections?)\b)(?!\s+(?:in|on|of|from|for)\s+(?:(?:the|this|that|your|our|my|a)\s+)?"
          r"(?:PRs?|pull\s+requests?|plan|review|report|text|page|code|draft|design|document|docs?|file|list|"
          r"wording|side)\b)")
_VERSION = r"v?\d+\.\d+(?:\.\d+)*(?:-[A-Za-z0-9.]+)?"
_NAME = r"[A-Za-z0-9][\w.-]*(?:/[\w.-]+)?"
_NUMS = r"#?\d+(?:(?:\s*,\s*(?:and\s+)?|\s+(?:and|or)\s+|\s*&\s*)#?\d+(?!\w|\.\d))*"
MENTION_RE = LazyRe("|".join((
    rf"(?P<pr>\b(?:pull\s+requests?|PRs?)\b(?:\s*(?P<prnum>{_NUMS})(?!\w|\.\d))?{_COMPOUND})",
    r"(?P<prhash>(?<![\w/#])#(?P<hashnum>\d+)\b)",
    r"(?P<prref>\b(?!(?:issue|step|item|finding|fix|task|bug|no|number|section|case|point)#)"
    r"(?P<refrepo>[A-Za-z][\w-]*(?:/[\w.-]+)?)#(?P<refnum>\d+)\b)",
    rf"(?P<issue>\bissues?\s+(?P<issnum>{_NUMS})(?!\w|\.\d)|{_ISSUE})",
    rf"(?P<repo>(?:\b(?P<repopre>{_NAME})\s+)?\b(?:repo|repos|repository|repositories)\b"
    rf"(?:\s+(?P<repopost>[A-Za-z0-9][\w-]*/[\w.-]*\w))?{_COMPOUND})",
    rf"(?P<release>(?:\b(?:release|version)s?\s+(?P<relver>{_VERSION})\b"
    rf"|\b(?:new|latest|current)\s+version\b|\b(?P<barever>v\d+\.\d+(?:\.\d+)*(?:-[A-Za-z0-9.]+)?|"
    rf"(?<![\w.])\d+\.\d+\.\d+(?=\s+(?:is|was|has|went|release)\b))\b|\breleases?\b){_COMPOUND})",
    rf"(?P<tag>(?<!html )(?<!xml )(?<!image )(?<!docker )(?<!local )(?<!local git )"
    rf"\btags?\b(?:\s+(?P<tagver>{_VERSION})\b)?{_COMPOUND})",
    r"(?P<run>\b(?:workflow\s+|CI\s+)?run\s+#?(?P<runnum>\d{3,})\b)",
    r"(?P<deployment>\bdeployment\s+(?P<depnum>\d+)\b|(?<!local )\b(?:deploy|deployments?|"
    r"(?:web)?site)\b" + _COMPOUND + ")",
    r"(?P<ci>\bCI\b(?:\s+(?:checks?|jobs?|runs?|build))?|\b(?:status|GitHub|one|every|each|single|"
    r"required)\s+check\b|(?<=\bno )check\b|\bGitHub\s+Actions\b|\bActions\s+runs?\b|\btests\s+on\s+GitHub\b"
    r"|\bGitHub\s+tests\b"
    r"|\bcheck\s+runs?\b|(?<!approval )(?<!review )(?<!local )(?<!manual )(?<!editing )(?<!business )"
    r"\bworkflow(?:s|\s+runs?)\b"
    r"|\b(?<!local )(?:status\s+)?checks\b(?!\s+in\s+\S+\.(?:py|js|ts|sh|md|ya?ml|json|txt|rb|go|rs|html|css)\b))",
    rf"(?P<branch>\bbranch\s+(?P<brpost>[\w.-]*[/_-][\w./-]*\w|main|master)\b"
    rf"|(?:\b(?P<brpre>[\w./-]*\w)\s+)?\bbranch(?:es)?\b(?!\s+protection)"
    r"|(?<=\bon )(?P<bron>main|master)\b|^\s*(?P<brsub>main|master)\b)",
)), re.I)
# "Python 3.12.16 is out" is no claim about a release of this project. "The Python release 3.12.16 is out" can be one,
# and so can a version below 1.10, or below 10 where releases are published ("npm v2.0.0"). "So go v2.0.0 is out" has no
# tool in it: names that are ordinary words need their capital.
_TOOL_RE = LazyRe(
    r"(?:^|[.,;:(]|\b(?:and|or|but|so|that|because|since|while|also|then|yes|no)\b)\s*(?:the\s+)?"
    r"(?:(?:new|newest|latest|current)\s+)?("
    r"Python|Node(?:\.?js)?|pnpm|Deno|Java|Kotlin|PHP|Laravel|WordPress|WooCommerce|Elementor|TypeScript|Next\.?js|Vue|"
    r"Svelte|Tailwind|Vite|Playwright|Remotion|FFmpeg|Django|pytest|Git|Kubernetes|Terraform|nginx|OpenSSL|"
    r"Postgres(?:QL)?|MySQL|SQLite|Redis|Xcode|VS\s+Code|Claude\s+Code"
    r"|(?-i:Go|Rust|Ruby|Rails|Swift|React|Angular|Flask|Yarn|Bun|Apache)"
    r"|(?P<shop>npm|pip|Docker|Homebrew|macOS|iOS|iPadOS|Android|Windows|Linux|Ubuntu|Debian|Fedora|Chrome|Firefox|"
    r"Safari))\s+$", re.I)
_STATE_WORDS = {  # word -> (state, polarity)
    "public": ("public", True), "private": ("public", False), "archived": ("archived", True),
    "renamed": ("renamed", True), "shipped": ("published", True), "merged": ("merged", True),
    "landed": ("merged", True), "unmerged": ("merged", False),
    "released": ("published", True), "unreleased": ("published", False), "published": ("published", True),
    "unpublished": ("published", False), "deployed": ("published", True), "live": ("published", True),
    "open": ("open", True), "closed": ("open", False), "draft": ("draft", True), "exists": ("exists", True),
    "exist": ("exists", True), "green": ("passed", True), "passing": ("passed", True), "passed": ("passed", True),
    "passes": ("passed", True), "pass": ("passed", True), "succeeded": ("passed", True),
    "succeed": ("passed", True), "succeeds": ("passed", True),
    "successful": ("passed", True), "red": ("failed", True), "failing": ("failed", True),
    "failed": ("failed", True), "fails": ("failed", True), "fail": ("failed", True), "broken": ("failed", True),
    "pending": ("pending", True), "running": ("pending", True), "queued": ("pending", True),
}
STATE_RE = LazyRe(r"\b(?:" + "|".join(sorted(_STATE_WORDS, key=len, reverse=True)) + r")\b", re.I)
_KIND_STATES = {
    "repo": {"public", "archived", "renamed", "published"},
    "pr": {"merged", "open", "draft", "passed", "failed"},
    "issue": {"open"},
    "branch": {"merged", "exists", "passed", "failed"},
    "tag": {"published", "exists"},
    "release": {"published", "draft", "exists", "public"},
    "deployment": {"published", "passed", "failed", "pending"},
    "ci": {"passed", "failed", "pending"},
    "run": {"passed", "failed", "pending"},
}
_NUMBER_WORDS = {w: str(i) for i, w in enumerate(
    "one two three four five six seven eight nine ten eleven twelve".split(), 1)}
_MANY_RE = LazyRe(r"(?:PRs|pull\s+requests|issues|repos|repositories|releases|tags|deployments|branches)$", re.I)
_OF_THEM = (r"\s+(?:(?:the|of|these|those|our|your|my|its|their|other|remaining|open|closed|merged|unmerged|single|"
            r"more|new|old|last|github|\d+|" + "|".join(_NUMBER_WORDS) + r")\s+)*$")
_EVERY_RE = LazyRe(
    r"\b(?:all|every|each|both|no|any|neither|none\s+of|(?:there\s+(?:is|are|was|were)(?:n['\u2019]t|\s+not)|"
    r"n['\u2019]t\s+have)\s+an?)" + _OF_THEM, re.I)
_THE_RE = LazyRe(r"\b(?:the|these|those|our|your|my|its|their|has|have|had|got|there\s+(?:are|were)|\d+|"
                 + "|".join(_NUMBER_WORDS) + ")" + _OF_THEM, re.I)
# One word must match in one way only here: two ways per word double the work with every repeated word.
_ADV = (r"(?:(?:still|now|already|not|yet|been|just|also|all|both|never|no\s+longer|squash|being|again|indeed|very|"
        r"much|always|neither|\w+ly)\s+)*")
_COUNT = r"(?:(?:all\s+)?\d+\s*(?:/|(?:out\s+)?of)\s*(?:the\s+)?\d+\s+)?"  # "CI is 3/3 green"
_TURNED = (r"(?:(?:switched|changed|set|turned|flipped|made|marked|left|kept|declared|reported|listed|"
           r"shown)\s+(?:back\s+)?(?:(?:to|as)\s+)?(?:be(?:ing)?\s+)?)?")
_TURNED_TAIL_RE = LazyRe(r"\b(?=\w)" + _TURNED.rstrip("?") + "$", re.I)
_COPULA_RE = LazyRe(
    rf"(?:\b(?:is|are|was|were|been|has|have|had|got|gets|remains?|stays?|went|gone|made|looks?|seems?|became)\s+"
    rf"|n['\u2019]t\s+|['\u2019](?:s|re|ve)\s+|\b(?:came\s+back|turned|ended\s+up|finished|completed)\s*[:,]?\s+)"
    rf"{_ADV}{_TURNED}{_COUNT}$", re.I)
_MODAL_RE = LazyRe(
    r"(?:\b(?:will|would|should|can|could|may|might|must|shall|to|cannot|let['\u2019]s)|['\u2019](?:ll|d)|"
    r"n['\u2019]t)\s+"
    r"(?:(?:not|also|now|then|only|still|soon|never)\s+)*"
    r"(?:(?:be|get|become|stay|remain|go|have\s+been|keep(?:\s+\w+){0,3})\s+)?(?:(?:not|automatically)\s+)?$", re.I)
_ADJACENT_RE = LazyRe(rf"^\s*(?:(?:visibility|status|state)\s*)?[:;,]?\s*{_ADV}{_COUNT}$", re.I)
_ALSO_RE = LazyRe(  # "PR 1 is approved and merged"
    rf"^(?:\s*[:;]|[^;:]*?\b(?:is|are|was|were|been|got|has|have)\s)[^;:]*(?:,|\b(?:and|but|then|or|nor))\s+"
    rf"(?:(?:and|then)\s+)*{_ADV}$", re.I)
_LINK_RE = LazyRe(  # "PR 1 seems merged", "PR 1 is 100% merged", "PR 1: done, merged"
    r"^\s*[:;,(]|\b(?:is|are|was|were|been|got|has|have|became|become|remains?|stays?|seems?|appears?|looks?|shows?|"
    r"reads?|counts?|turned|turns|ended|finished|isn|aren|wasn|weren|hasn|haven|ain|must)\b", re.I)
_OTHER_SUBJECT_RE = LazyRe(  # "PR 1 has two questions open"
    r"\b(?:an?|the(?!\s+(?:moment|end)\b)|\d+(?!\d*\s*%)|its|my|your|our|their|another|some|any|with|that|which|"
    r"who|where|how|what|so(?!\s+far\b)|keep|" + "|".join(_NUMBER_WORDS) + r")\b", re.I)
_EVIDENT_RE = LazyRe(  # "seems to be merged" states something, "waits to be merged" does not
    rf"\b(?:seems?|appears?|turn(?:s|ed)\s+out|known|said|confirmed|believed|found|reported|shown|thought|"
    rf"considered)\s+to\s+(?:(?:have\s+been|be)\s+)?{_ADV}$", re.I)
_PREDICATE_END_RE = LazyRe(
    r"\s*(?:$|[.,;:!?)]|(?:and|but|or|now|already|on|in|at|for|by|to|into|with|without|unmerged|as|since|after|before|"
    r"today|yesterday|"
    r"again|too|so|because|while|which|yet|last|this)\b)", re.I)
_A_STATE_RE = LazyRe(rf"\b(?:is|are|was|were|remains?|stays?)\s+{_ADV}(?:an?|the|in|in\s+an?)\s+(?:only\s+)?$", re.I)
_STATE_NOUN_RE = LazyRe(
    r"\s*(?:$|[.,;:!?)]|(?:and|but|so|now|again|today)\b|(?:PRs?|pull\s+requests?|repo|repository|release|branch|"
    r"issue|one|state|mode)\b)", re.I)
_TURNED_TO_RE = LazyRe(r"\b(?:switched|changed|turned|flipped)\s+(?:[\w./-]+\s+){1,5}(?:back\s+)?to\s+$", re.I)
_TURNED_RE = LazyRe(r"\b(?:switched|changed|turned|flipped|made|marked|marks|shows?|showed|lists?|listed|reports?|"
                    r"reported)(?:\s+(?:the|our|your))?\s*$", re.I)
_NEG_RE = LazyRe(r"\b(?:not(?!\s+(?:only|merely|just(?!\s+yet))\b)|never|no\s+longer|neither|none|nor|cannot|"
                 r"anything\s+but|hardly|barely|scarcely|rarely|seldom|far\s+from|by\s+no\s+means|nowhere\s+near)\b|"
                 r"n['\u2019]t\b", re.I)
_NEG_STOP_RE = LazyRe(
    r"[,;:()\u2013\u2014]|\s-+\s|\b(?:and|but|so|because|since|while|although|though|whereas|when|as)\b", re.I)
_NEG_BOUND_RE = LazyRe(
    r"(?:\b(?:not(?!\s+(?:only|merely|just(?!\s+yet))\b)|never|no\s+longer|neither|nor|cannot|without)|"
    r"n['\u2019]t)\s+(?:(?:yet|been|be|being|having|getting|fully|actually|"
    r"currently|all|both|really|quite|even|still|officially|already|ever|now|entirely|completely|have|has|a|an|in|"
    r"the|so\s+far|at\s+all|in\s+fact|shown|marked|listed|seem|look|appear|to)\s+)*$", re.I)
_OTHER_VERB_RE = LazyRe(r"\b(?:(?:re)?opened|archived|shipped|published|released|deployed|landed)\b", re.I)
_NEG_BEFORE_RE = LazyRe(
    r"\b(?:none\s+of|neither(?:\s+of)?|no|not\s+(?:all|every|both|one)(?:\s+of)?)\s+(?:(?:the|of|these|those|our|"
    r"your|single|other|\d+|" + "|".join(_NUMBER_WORDS) + r")\s+)*"
    r"(?:(?:checks?|jobs?|runs?)\s+(?:on|of|for|in)\s+(?:the\s+)?)?$", re.I)
_NOBODY_RE = LazyRe(r"\b(?:nobody|no\s+one|nothing|none(?:\s+of\s+\w+)?)\s+(?:(?:is|are|was|were|has|have|been|"
                    r"yet)\s+)*$",
                    re.I)
_NEVER_RE = LazyRe(r"\b(?:never|nobody|no\s+one)\s+(?:(?:ever|yet|actually|even)\s+)*$", re.I)  # "nobody merged PR 1"
_DENY_RE = LazyRe(  # "nobody says that", "there is no way that", "it is false that", "I doubt that"
    r"\b(?:nobody|no\s+one|nothing)\s+(?:\w+\s+){0,3}(?:sa(?:y|ys|id)|claim(?:s|ed)?|th(?:ink|inks|ought)|"
    r"show(?:s|ed)?|believe[sd]?|mean(?:s|t)?|suggest(?:s|ed)?|prove[sd]?|confirm(?:s|ed)?)\b"
    r"|\bno\s+(?:way|chance|evidence|proof|sign|indication|truth|reason\s+to\s+(?:think|believe|say))\b"
    r"|\b(?:doubtful|unlikely|impossible|myth|lie)\b|\b(?:false|untrue|wrong|incorrect)\s+(?:that|to\s+\w+)\b"
    r"|(?:^\W*|\b(?:i|we|they|you)\s+(?:\w+\s+)?)doubt\b", re.I)
_LEAD_STOP_RE = LazyRe(r"\b(?:why|how|where|now\s+that|given\s+that|even\s+though)\b", re.I)
_DENIED_RE = LazyRe(  # "that PR 1 is merged is not true"
    r"\s+(?:is|was)(?:\s+(?:simply|just|plainly|actually|also))?(?:(?:\s+not|n['\u2019]t)\s+(?:true|correct|right|"
    r"accurate|the\s+case)|\s+(?:false|untrue|wrong|incorrect|a\s+mistake))\b", re.I)
_PRONOUN_RE = LazyRe(r"\b(?:it|this|that|they|these|those|both|which)\b", re.I)
_THEY_RE = LazyRe(r"(?:^|\s)(?:both|they|them|these|those|all)\b", re.I)
_EXISTS_RE = LazyRe(r"\b(?:there(?:\s+(?:is|are|was|were)(?:n['\u2019]t|\s+not)?|['\u2019]s)|has|have|got|with)\s+"
                    r"(?:still\s+|now\s+)?(?:no\s+)?$", re.I)
_THERE_ARE_RE = LazyRe(  # "there are two open issues", "no open issues"
    r"(?:\b(?:no|zero)|\b(?:there(?:\s+(?:is|are|was|were)(?:n['\u2019]t|\s+not)?|['\u2019]s)|has|have|got|with|sees?|"
    r"finds?|found|shows?|n['\u2019]t\s+any))\s+(?:(?:still|now|only|currently|about|any|no|some|several|many|an?|few|"
    r"single|\d+|" + "|".join(_NUMBER_WORDS) + r")\s+)*$", re.I)
_SOME_RE = LazyRe(  # "we closed all issues"
    r"\s+(?:all|both|every|each|no|any|these|those|its|their|some|\d+|" + "|".join(_NUMBER_WORDS) + r")\b", re.I)
_INDEFINITE_RE = LazyRe(r"\b(an?|any|every|each|no|some|another)\s+(?:\w+\s+)?$", re.I)
_GENERIC_THAT_RE = LazyRe(
    r"\b(?:an?|any|every|each|no|only)\s[^,;]*\b(?:that|which|whose)\s+(?:(?:has|have|is|are)\s+)?$", re.I)
_IMPERATIVE_RE = LazyRe(r"\W*(?:(?:please|then|now|and|just|next|first)\W+)*", re.I)
_NO_NEED_RE = LazyRe(
    r"(?:\b(?:no|any|without)\s+(?:need|reason)\s+(?:(?:for\s+)?(?:you|us|me|anyone)\s+)?(?:to|for)"
    r"|\b(?:(?:do|does|did)\s+not|(?:do|does|did)n['\u2019]t|never)\s+(?:(?:need|have)\s+to)?"
    r"|\binstead\s+of|(?<!reason )\bnot\s+(?:to|necessary\s+to|needed\s+to))\s*$", re.I)
_INSTRUCTION_RE = LazyRe(
    r"(?:\bmake\s+sure|(?<!\bi )(?<!\bwe )(?<!\bthey )(?<!\bwould )\b(?:do\s+not|don['\u2019]t|never)\s+"
    r"(?:assume|say|claim|report)"
    r"|^\W*(?:(?:please|then|now|and|just|next|first)\W+)?(?:ensure|check|verify|confirm|keep|leave))\s+(?:that\s+)?",
    re.I)
_HABIT_RE = LazyRe(r"\b(?:i|we|they)\s+(?:(?:still|also|just|even|always|now|then|\w+ly)\s+)+$", re.I)
_POLITE = r"(?:(?:please|just|now|then|next|first|also|always|kindly|finally|again)\s+)*"
_ASKS_RE = LazyRe(  # "[please] make sure", "can you make sure", "I need to make sure", but not "our scripts make sure"
    r"(?:(?:^|[.,;:!?(\u2013\u2014]|\s-+\s|\b(?:and|but|so|then)\b)\W*" + _POLITE + r"(?:let\s+(?:me|us)\s+" + _POLITE
    + r")?|(?:\b(?:you|will|should|shall|must|can|let['\u2019]s|(?:need|needs|want|wants|have|has|going|plan|plans|try|"
    r"remember|is|are)\s+to)|['\u2019]ll)\s+" + _POLITE + ")$", re.I)
_REPORTS_RE = LazyRe(  # "[We always] make sure", "[so our scripts] make sure", "[I managed to] make sure"
    r"(?:^|[.,;:!?(\u2013\u2014]|\s-+\s|\b(?:and|but|so|because|since)\b)\W*(?:(?:i|we|they)(?:['\u2019]ve|\s+have)?|"
    r"(?:(?!(?:to|if|when|once|before|after|until|unless|on|in|at|for|with|by|as|from|of|between|let|please|will|can|"
    r"could|would|may|might|must|shall|should|do|does|did|how|why|where|what|who|that|which|whether|always|sometimes|"
    r"now|then|next|also|not|never)\b)[\w'\u2019-]+\s+){0,4}(?!(?:always|sometimes|besides|perhaps|afterwards|yes|us|"
    r"this|thus|helps|lets|does|is|was|has|as|its|his)\b)[\w-]{2,}s)\s+(?:(?:still|also|just|even|always|all|both|do|"
    r"did|\w+ly)\s+)*(?:(?:managed|(?:was|were|been)\s+able)\s+to\s+)?$", re.I)
_CHECKED_IT_RE = LazyRe(  # "[The tool helped us] make sure", "[I read the page again to] make sure"
    r"\bhelped\s+(?:us|me|them|him|her|you)\s+(?:to\s+)?$|(?:^|[.,;:!(\u2013\u2014]|\s-+\s|\b(?:and|but|so|then)\b)\W*"
    r"(?:i|we|they)(?:['\u2019]ve|\s+have)?\s+(?:(?:also|just|then|even|now|already|\w+ly)\s+)*"
    r"(?:used(?!\s+to\b)|(?:re-?)?(?:ran|run|read|checked|tested|queried|fetched)|double-checked|looked)\b"
    r"(?:(?!\b(?:every|each|always|asked|told|plan)\b)[^.;:!?()\n]){0,80}?\s+to\s+$", re.I)
_PRACTICE_RE = LazyRe(  # "We make sure that CI is green before we merge" is about every merge
    r"[^.;!?\n]{0,200}?\b(?:before|whenever|when|until|every|each)\b", re.I)
_GOES_ON_RE = LazyRe(r"(?:\s+and|,?\s+and\s+that|,\s+that)\s+", re.I)
_SO_FAR_RE = LazyRe(r"\s*(?:$|[.,;:!?)]|and\b)", re.I)
_VERBAL = frozenset("pass passes passed fail fails failed succeed succeeds succeeded exists exist".split())
_ACTIVE = frozenset("merged published shipped released closed archived deployed renamed".split())
_DID = {"merge": "merged", "land": "landed", "publish": "published", "ship": "shipped", "release": "released",
        "close": "closed", "archive": "archived", "deploy": "deployed", "rename": "renamed"}
_DID_RE = LazyRe(r"\bdid(\s+not|n['\u2019]t)?\s+(?:(?:yet|actually|really|ever|even|also|already|indeed)\s+)*("
                 + "|".join(_DID) + r")\b", re.I)
_ARTICLES_RE = LazyRe(r"\s*(?:(?:the|this|that|these|those|our|your|my|any|all|both|every)\s+)*", re.I)
_ADJECTIVES_RE = LazyRe(
    r"(?!(?:to|into|in|on|with|by|for|at|from|of|as|before|after|about|and|or|but|so|because|until|if|when|that|"
    r"than)\b)[\w'\u2019-]+(?:\.\w+)*\s+", re.I)
_PAST_RE = LazyRe(r"\b(?:yesterday|ago|earlier|previously|at\s+the\s+time|back\s+then|last\s+\w+|until)\b", re.I)
_GO_PUBLIC_RE = LazyRe(
    r"\b(?:going|go|goes)\s+public\b|\b(?:make|making|flip|flipping|turn|turning|set|setting|switch|switching)\s+"
    r"(?:it|(?:[\w./-]+\s+){0,3}(?:repo|repository))\s+(?:to\s+)?public\b", re.I)
_TO_MAIN_RE = LazyRe(
    r"\b(?:merged|pushed|landed)\s+(?:(?:it|this|that|them)\s+)?(?:to|into|in|on)\s+(?:main|master)\b", re.I)
_MAIN_HAS_RE = LazyRe(
    r"\b(?:main|master)\s+(?:(?:branch|copy)\s+)?(?:(?:now|already)\s+(?:has|contains|includes)\b|(?:has|contains|"
    r"includes)\s+(?:[\w./#'\u2019-]+\s+){0,5}?"
    r"(?:fix(?:es)?|corrections?|changes?|work|updates?|patch(?:es)?|features?|commits?|merges?|code|versions?|"
    r"gates?|hooks?|rules?|PRs?|pull\s+requests?|it|them|this|these|those|both|everything)\b)"
    r"|(?:\b(?:(?:fix|change|work|code|update|patch|feature|it|commit)e?s?|PRs?\s*#?\d+)|#\d+)"
    r"(?:\s+in\s+[\w-]+/[\w.-]+)?\s+(?:(?:is|are)\s+(?:now\s+|"
    r"already\s+)?"
    r"(?:on|in|part\s+of)|went\s+(?:in)?to|reached|made\s+it\s+(?:in)?to)\s+(?:the\s+)?(?:main|master)\b", re.I)
_WORK_RE = LazyRe(r"\b(?:everything|all|fix(?:es)?|changes?|work|code|updates?|patch(?:es)?|features?|"
                  r"commits?)\b", re.I)
_MERGED_IT_RE = LazyRe(
    r"\bmerged\s+(?:the|this|that|our|your|these|those|both|it|them|all)\b(?!\s+(?:cells?|rows?|columns?|files?|"
    r"documents?|docs?|lists?|two\s+(?:files|docs|lists)))", re.I)
_QUALIFIER_RE = LazyRe(r"\bnot\s+checked\s+yet\b", re.I)
_QUALIFIER_ONLY_RE = LazyRe(
    r"(?:\W|\b(?:but|which|that|this|it|is|was|are|i|have|has|so|status|still|and|going\s+by\b.*|per\b.*|"
    r"according\s+to\b.*|source\b.*))*", re.I | re.S)
_QUESTION_START_RE = LazyRe(
    r"^\W*(?:(?:and|or|but|so|then|also)\s+)?(?:is|are|was|were|has|have|had|did|does|do|can|could|should|shall|will|"
    r"would|which|what|when|who|why|how|where)\b", re.I)
_TOLD_IN_QUESTION_RE = LazyRe(  # "Should I tag it now that PR 1 is merged?" says that PR 1 is merged
    r"\b(?:now\s+that|given\s+that|because|since|even\s+though|although|(?:know|see|notice|hear|mind|remember|fine|"
    r"okay|ok|good|great|happy|glad)\s+that)\b",
    re.I)
_COND_RE = LazyRe(r"\b(?:if|when|whenever|unless|whether|provided\s+that|(?<=, )provided|assuming|as\s+soon\s+as|"
                  r"in\s+case)\b", re.I)
_NOT_ITS_VERB = (  # "all PRs after PR 1 are merged", "everything before it are": no condition about PR 1
    r"(?!\s+(?:it|that|this|(?:(?:the|this|that)\s+)?"
    r"(?:(?:PR|pull\s+request|issue|release|version|tag|deployment|branch)\s*)?"
    rf"(?:#?\d+|{_VERSION}))\s+(?:are|were|have)\b)")
_COND_TIME_RE = LazyRe(r"\b(?:once(?!\s+(?:again|more)\b)|after|before|until|till)\b(?!\s*(?:[,;.]|and\b|but\b|$))"
                       + _NOT_ITS_VERB, re.I)
_EVENT_RE = LazyRe(  # "after PR 1 was merged" says that PR 1 was merged
    r"\b(?:when|once(?!\s+(?:again|more)\b)|after|before|until|till|as\s+soon\s+as)\b" + _NOT_ITS_VERB
    + r"(?=[^,;:.()]{0,200}?\b(?:was|were|got|"
    r"had\s+been)\s+(?:\w+\s+)?(?:merged|landed|released|published|closed|archived|deployed|shipped)\b)", re.I)
_WE_DID_RE = LazyRe(
    r"\b(?:we|i|you|they)\s+(?:(?:have|had|already|now|just|not|never)\s+|haven['\u2019]t\s+)*(?:"
    + "|".join(sorted(_ACTIVE)) + r")\b", re.I)
_LINKED_RE = LazyRe(  # words after which a condition goes on: "if you see that", "if the checks on"
    r"\b(?:on|of|for|in|from|and|or|that|whether|if|to|see|sees|saw|think|know|find|notice|believe|confirm|check|"
    r"say|says|"
    r"show|shows|agree|sure|means?|until|once|when|because|since)\s+(?:(?:the|all|both|every|each|this|your|our|my|"
    r"its|\d+)\s+)*$", re.I)
_SINCE = r"since(?!\s+(?:\d|(?:yesterday|today|then|this|last|\w+day)\b))"  # "since CI is red", not "since Friday"
_SEP_RE = LazyRe(
    r"(\s+(?=so\s+(?:is|are|was|were|has|have|had|did|does|do)\b)|"
    r",\s+|;\s*|:\s+|\s*[()]\s*|\s*[\u2013\u2014]\s*|\s+-+\s+|\s+(?:and|but|so(?!\s+far\b)|while|whereas|"
    rf"because|{_SINCE}|although|though|then|or|(?<!not\s)(?<!n['\u2019]t\s)yet)\s+)", re.I)
_GH_URL_RE = LazyRe(
    r"https?://(?:www\.)?github\.com/([A-Za-z0-9-]+/[\w.-]*\w)(?:/(pull|issues|releases/tag|actions/runs|tree|"
    r"commit)/"
    r"([^\s)#?>\]]*[\w]))?[^\s)>\]]*", re.I)


def _url_words(m) -> str:
    repo, what, rid = m.group(1), (m.group(2) or "").lower(), m.group(3)
    noun = {"pull": "PR", "issues": "issue", "releases/tag": "release", "actions/runs": "run",
            "tree": "branch"}.get(what)
    return f"{noun} {rid} in {repo}" if noun else f"the repo {repo}"


def _link_words(m) -> str:
    text, url = m.group(1), _GH_URL_RE.fullmatch(m.group(2).strip())
    if not url:
        return text
    words = _url_words(url)
    named = MENTION_RE.search(text)
    if named and re.search(r"\d", named.group(0)):
        return f"{text} in {url.group(1)}" if url.group(3) and re.search(
            rf"(?<!\d){re.escape(url.group(3).lstrip('v'))}(?!\d)", text) else f"{text} {words}"
    return f"{text} {words}" if url.group(2) else f"{text} in {url.group(1)}"


def _bounded(text: str) -> str:
    """Break up endless words, so that no pattern below can take a time that grows with the square of the reply."""
    return re.sub(rf"(\S{{{LIVE_MAX_WORD}}})(?=\S)", r"\1 ", text)


def _sentences(text: str):
    """Sentences, with an endless one cut into pieces at a space (same reason)."""
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text):
        while len(sentence) > LIVE_MAX_SENTENCE:
            cut = sentence.rfind(" ", LIVE_MAX_SENTENCE // 2, LIVE_MAX_SENTENCE)
            cut = cut if cut > 0 else LIVE_MAX_SENTENCE
            yield sentence[:cut]
            sentence = sentence[cut:]
        yield sentence


# What a read returned, as replies cite it: "PR 1 is open (`merged: false`)", "CI is green (failed: 0)".
_FIELD_RE = LazyRe(
    r"[\"'`]?\b(" + "|".join(_STATE_WORDS) + r")\b[\"'`*]*(?:\s*(?:==?|:)[\s\"'`*]*(true|yes|false|no)|"
    r"\s+(is\s+)?[\"'`*]*(true|false))\b[\"'`*]*(?=\s*(?:[^\s\w]|$|(?:and|but|or|so|with|on|at|in|for)\b))",
    re.I | re.M)
_FIELD_START_RE = LazyRe(  # where "merged is false" begins; "That PR 1 is merged is false" is a denial of a sentence
    r"(?:[^\w\s\"'`*]|\b(?:and|but|as|because|since|so|where|while|whose|its|field))[\s\"'`*]*$", re.I)
_STATE_FIELD_RE = LazyRe(  # "state: closed", "`state` = `open`"
    r"[\"'`]?\b(?:state|status)\b[\"'`*]*(?:\s*(?:==?|:)|\s)[\s\"'`*]*(open|closed|merged|draft)\b[\"'`*]*"
    r"(?=\s*(?:[^\s\w]|$|(?:and|but|or|so|with|on|at|in|for)\b))", re.I | re.M)
_NONE_RE = LazyRe(  # "failed: 0", "(passed 2, failed 0)"
    r"(?:[\"'`]?\b({0})\b[\"'`*]*\s*[:=][\s\"'`*]*|(?:(?<=\()|(?<=, ))({0})\s+)0\b[\"'`*]*"
    r"(?=\s*(?:[,;.)|}}]|$))".format("failed|failing|pending|queued|running"), re.I | re.M)
_NAMED_FIELD_RE = LazyRe(  # "merged_at: null" and "mergeable_state: clean" name no repository
    r"\b([a-z]+(?:_[a-z]+)*_(?:at|by|sha|ref|state|url|id|count|name|branch|comments|files|runs|reason|number|"
    r"reviewers))\b[\"'`*]*\s*[:=]\s*", re.I)


def _in_front(m) -> str:
    """What stands in front of a match on its line."""
    return m.string[max(0, m.start() - LIVE_TAIL):m.start()].rpartition("\n")[2]


def _field_words(m) -> str:
    """"merged" for "merged: true" and "not merged" for "merged: false", behind the words that it is about. "Open"
    alone can be a verb, "still open" cannot."""
    front = _in_front(m)
    if not re.search(r"\w", front) or m.group(3) and not _FIELD_START_RE.search(front):
        return m.group(0)
    if (m.group(2) or m.group(4)).lower() in ("false", "no"):
        return f"not {m.group(1)}"
    return "still open" if m.group(1).lower() == "open" else m.group(1)


def _state_words(m) -> str:
    """"closed" for "state: closed", behind the number that it is about."""
    if not re.search(r"(?:#|\b(?:PRs?|requests?|issues?)\s+)\d", _in_front(m), re.I):
        return m.group(0)
    return "still open" if m.group(1).lower() == "open" else m.group(1)


def _none_words(m) -> str:
    """"0 are pending" for "pending: 0", a claim about what stands in front of it."""
    return f"0 are {m.group(1) or m.group(2)}"


_NOTES_RE = LazyRe(  # "PR 1[ (backend (the second one))]", "PR 1[ (docs) (small)]"
    r"(?<=\d)([*_`]*)((?:[ \t]*\((?:[^()\n]|\([^()\n]*\)){1,200}\))+)")


def _one_note(m) -> str:
    """All that stands in brackets behind a number as one note: " (backend, the second one)", " (docs, small)". It
    stays as it is with "not checked yet" in it, or with another number."""
    marks, notes = m.groups()
    if notes.count("(") == 1 or re.search(r"\d", notes) or _QUALIFIER_RE.search(notes):
        return marks + notes
    parts = (part.strip(" ,;") for part in re.split(r"[()]", notes))
    return f"{marks} ({', '.join(part for part in parts if part)})"


def _clean_reply(text: str, known=frozenset()) -> str:
    """The reply without code blocks, quoted lines and Markdown marks, with GitHub links spelled out. KNOWN: the names
    of the repositories that can stand in front of a list's items."""
    text = re.sub(r"```.*?(?:```|\Z)", "\n", text, flags=re.S)
    lines = (" ".join(ln.split()) for ln in text.splitlines())
    text = _bounded("\n".join(ln for ln in lines if ln and not ln.startswith(">")))
    text = re.sub(r"\bPRE-ASK CHECK RUN\b", "", text, flags=re.I)  # of ask_once_check.sh, no check run of CI (REG-079)
    text = re.sub(r"!?\[([^\[\]\n]{0,300})\]\(([^()\n]{0,600})\)", _link_words, text)
    text = _GH_URL_RE.sub(_url_words, text)
    text = re.sub(r"\b(?:squash|auto|rebase)-(?=merged\b)", "", text, flags=re.I)
    text = re.sub(r"\[[ xX]?\]\s*", "", text).replace("[", "(").replace("]", ")")
    text = re.sub(r"\(((?:not\s+)?(?:yet|currently|still|finally|now|already|again))\)", r"\1", text, flags=re.I)
    text = _NOTES_RE.sub(_one_note, text)
    text = re.sub(r"\b(is|are|was|were|been|has|have|now)\s*[\u2013\u2014]\s*([^\u2013\u2014.;:!?\n]{1,60})[\u2013\u2014]\s*",
                  r"\1, \2, ", text, flags=re.I)  # "PR 1 is \u2014 finally \u2014 merged"
    text = re.sub(r"\bnon-public\b", "private", text, flags=re.I)
    text = re.sub(r"\bnon-(?=(?:draft|merged|open|closed|archived|private)\b)", "not ", text, flags=re.I)
    text = re.sub(r"\bun-(?=(?:merged|published|released)\b)", "un", text, flags=re.I)
    text = re.sub(r"\s*(?:\u2192|->|=>|\s=\s)\s*", ": ", text)
    text = _NONE_RE.sub(_none_words, _STATE_FIELD_RE.sub(_state_words, _FIELD_RE.sub(_field_words, text)))
    text = _NAMED_FIELD_RE.sub(r"\1 ", text)
    text = _APART_RE.sub(lambda m: _put_near(m, known), text)
    text = _FIRST_INSIDE_RE.sub(lambda m: f"({m.group(2)} in {m.group(1)}" if m.group(
        1).lower() in known or _like_a_name(m.group(1)) else m.group(0), text)
    text = _UNMERGED_RE.sub(lambda m: f"{m.group(1)} unmerged" if _above_its_list(m) else m.group(0), text)
    text = re.sub(r"(?m)^\s*(?:[-*+]|\d+[.)])\s+", "", _under_headings(text, known))
    text = re.sub(r"\b(?:did\s+not|didn['\u2019]t)\s+(?:yet\s+)?merge\b(?!\s+(?:it|the|them|"
                  r"PR))", "was not merged", text, flags=re.I)
    text = re.sub(r"(?<!squashed )(?<!rebased )\b(?:instead\s+of|rather\s+than)\s+(?:(?:being|getting)\s+)?"
                  r"(?=merged\b)", "without being ", text, flags=re.I)
    text = _UNMERGED_RE.sub(_not_merged, text)
    text = re.sub(r"\b(?:zero|0)\s+(?!of\b)(?=(?:\w+\s+){0,2}(?:PRs|pull\s+requests|issues|checks|jobs|runs|workflows|"
                  r"repos)\b)", "no ",
                  text, flags=re.I)
    text = re.sub(r"\b(open|merged|closed|draft)\s+(PRs?|pull\s+requests?|issues?)\s*:\s*(?:(?:PRs?|"
                  r"pull\s+requests?|issues?)\s*)?(?=#?\d)", r"\1: \2 ", text, flags=re.I)  # "Open PRs: 1, 2"
    text = re.sub(r"\bissues(?=\s*:(?!\s*(?:issues?\s*)?#?\d))", "matters", text,
                  flags=re.I)  # "Two open issues: the domain and the logo"
    text = re.sub(rf"\b((?:releases?|versions?|{_VERSION})\s+(?:is|are)\s+(?:(?:now|already|finally)\s+)?)(?:out|"
                  rf"available)\b(?!\s+of\b)",
                  r"\1published", text, flags=re.I)
    text = re.sub(r"\b(repo(?:sitory)?\s+(?:is|was)\s+(?:(?:now|still|already|not)\s+){0,2})(?:open|visible|"
                  r"available|accessible)\s+to\s+"
                  r"(?:the\s+public|everyone|everybody|anyone|all)\b", r"\1public", text, flags=re.I)
    text = re.sub(r"\b(site\s+(?:is|are)\s+(?:(?:now|already|back)\s+)?)up\b(?!\s+(?:to|"
                  r"for)\b)", r"\1live", text, flags=re.I)
    text = re.sub(r"[*`|\u2705\u2714\u2713\u274c]+|(?<!\w)_+|_+(?!\w)", " ", text)
    text = _SPOKEN_OF_RE.sub(lambda m: f"{m.group(1)}In {m.group(2)}, " if m.group(2).lower() in known or _said_place(
        m.group(2), known) else m.group(0), text)
    text = re.sub(r"(?<=\d):(?=\s+not\s+yet\b)", "", text, flags=re.I)  # "PR 1: not yet"
    text = re.sub(r"\bmake(?=\s+sure\b)", _made_sure, text, flags=re.I)
    return _DID_RE.sub(_did_words, text)


_FIRST_INSIDE_RE = LazyRe(  # "the site [(backend's PR 1], small)"
    r"\(([\w./-]*\w)['\u2019]s\s+((?:PRs?|pull\s+requests?|issues?)\s*#?\d+)(?=\s*(?:[),;:]|-|[\u2013\u2014]))", re.I)
_SPOKEN_OF_RE = LazyRe(  # "[backend: ]I merged PR 1"
    r"(?m)(^\W*|(?<=[.!?])\s+)([A-Za-z0-9][\w.-]*(?:/[\w.-]*)?\w)\s*(?::|\s-+|[\u2013\u2014])\s+"
    r"(?!(?:PRs?|pull\s+requests?|issues?)?\s*#?\d)(?=[^.!?\n]*\d)", re.I)
_APART_RE = LazyRe(  # "PR 1[, in backend], and PR 2", "the hook (PR 1)[ - from the backend repo -]", "PR 1[ - backend]"
    r"(?:(?<=\d)|(?<=\d\)))(?:,[ \t]+|[ \t]*[\u2013\u2014][ \t]*|[ \t]+-+[ \t]+)(?!of\s+course\b)"
    r"((?:in|of|from)[ \t]+)?((?:the|our)[ \t]+)?"
    r"([A-Za-z0-9][\w.-]*(?:/[\w.-]*)?\w)([ \t]+(?:repo|repository))?(?:[ \t]*[\u2013\u2014]|[ \t]+-+(?=[ \t])|"
    r"(?=[ \t]*(?:[,;:()|\n]|[.!?]+(?:\s|$)|$|(?:and|or|but)\b)))", re.I)


def _put_near(m, known) -> str:
    """" in backend" for ", in backend," and " - in backend - " behind a number. The name of a repository that was not
    read counts like one directly behind the number: "PR 1, in frontend," but not "PR 1, in short,". The bare name of
    one that was read becomes a note: " (backend)" for ", backend," and " - backend", unless it stands in front of the
    next number: "PR 1, backend: the docs (PR 2)"."""
    within, article, name, word = m.groups()
    if not within:
        inside = re.search(r"\([^()\d\n]*#?\d+$", m.string[max(0, m.start() - 200):m.start()]) and re.match(
            r"[^()\d\n]*\)", m.string[m.end():])  # "(PR 1, backend, small)", but not "(PR 1 - backend - and PR 2)"
        return (f" in {name}" if inside else f" ({name})") if name.lower() in known and not re.match(
            r"\s*(?::?\s*(?:PRs?\b|pull\b|#?\d)|:(?:(?!\s(?:-+|and|&|plus)\s)[^,;.!?\n\u2013\u2014]){0,80}?"
            r"(?:\bPRs?\s*#?|\bpull\s+requests?\s*#?|#)\d|"
            r",?\s*(?:is|are|was|were|has|have)\b|"
            r"(?:and|or|but)\b(?!\s+(?:PRs?\b|pull\b|#?\d)))", m.string[m.end():], re.I) else m.group(0)
    if re.match(r"\W*from\s+(?:[A-Z][a-z]+|dependabot|renovate)$", m.group(0).rstrip(" -\u2013\u2014")) or not (
            word or name.lower() in known or _like_a_name(name) or not article and name.lower() not in _NOT_A_NAME
            and not re.match(r"\d", name)):
        return m.group(0)
    return f" in {article or ''}{name}{word or ''}"


_BEFORE_STATE = frozenset(  # words of a heading: "The following two PRs are [merged]"
    "here is what which these those the following both all two three pr prs pull request requests issue issues ci "
    "check checks i we you they have ve has are was were been got already now still not no longer yet never none "
    "nothing currently just also newly finally recently done and today yesterday".split())
_BEHIND_STATE = frozenset(  # "[Merged] so far", "[Open] pull requests"
    "pr prs pull request requests issue issues now already yet today yesterday these the following both two three so "
    "far".split())
_WHEN_OR_WHERE = frozenset(  # "[Merged] on 27 December", "[Merged] in this session"
    "this last since in on by into to during before after for".split())
_PRS_RE = LazyRe(r"\b(?:PRs?|pull\s+requests?)\b", re.I)
_LIST_SIZE_RE = LazyRe(r"\s*(?:\(\d+\))?[\s:*_]*$")  # "Open PRs[ (3):]"
_ITEM_RE = LazyRe(r"\s*(?:[-*+\u2022\u2705\u2714\u2713]|\d+[.)])\s+")
_BOLD_RE = LazyRe(r"[*`]+|(?<!\w)_+|_+(?!\w)")
_ROW_RE = LazyRe(r"\| ?([^|]+)\|([^|]+)\|")
_WORDS_FIRST_RE = LazyRe(  # "- [the docs ]PR 2", "- [our ]PR 1", but not "- the review of PR 2"
    r"\W*(?:the|our|my|your|their|[\w-]+['\u2019]s)\s+(?:(?!(?:for|of|on|in|to|from|about|by|with|without|at|behind|"
    r"beside|besides|except|but|and|or|than|like|as)\b)[\w'\u2019-]+\s+){0,3}", re.I)
_NOT_NOW_RE = LazyRe(r"\b(?:if|once|when|until|unless|after|before|tomorrow|later|soon|next|not|never)\b|n['\u2019]t\b",
                     re.I)


def _tells_state(head: str) -> bool:
    """Whether a heading tells a state and nothing else: "Merged today", "Still open:", "The following PRs are merged:",
    "Merged on 27 December:"."""
    m = STATE_RE.search(head) if len(head) <= LIVE_TAIL else None
    if not m or any(w not in _BEFORE_STATE and not w.isdigit() for w in re.findall(r"\w+", head[:m.start()].lower())):
        return False
    free = 0  # how many more words the time or the place may have
    for word in re.findall(r"[\w.-]+", head[m.end():].lower()):
        if word == "unmerged" and m.group(0).lower() == "closed":
            continue
        if word in _WHEN_OR_WHERE:
            free = 5
        elif free < 1 and word not in _BEHIND_STATE and not word.isdigit():
            return False
        free -= 1
    return True


_INSIDE_RE = LazyRe(  # "the hook [(PR 1, small)]", but not "the hook (PR 1, PR 2)"
    r"\(((?:(?:PRs?|pull\s+requests?|issues?)\s*#?|[\w./-]*#)\d+(?:\s+(?:here|(?:in|of)\s+[\w./-]+))?)"
    r"(?:[,;:]|\s+-+|\s*[\u2013\u2014])\s+(?!(?:(?:and|&|plus)\s+)?(?:PRs?\b|pull\s+requests?\b|issues?\s*#?\d|"
    r"[\w./-]*#\d|\d+\b))([^()]+)\)", re.I)


def _place_behind(text: str, at: int, known):
    """The match of a repository's name at a place in the text: " in backend", " here"."""
    m = _HERE_RE.match(text, at) or _IN_THE_RE.match(text, at)
    named = m and (not m.re.groups or m.group(2) or m.group(1).lower() in known or _like_a_name(m.group(1)))
    return m if named else None


_RANGE_RE = LazyRe(  # "PRs 1[ - 3]", "PRs 1[ as well as 3]"
    r"(?:(?:\s*(?:[;:=]|-+>?|=>|[\u2013\u2014])\s*|\s+(?:plus|as\s+well\s+as|(?:along|together)\s+with)\s+)#?\d+)+"
    r"(?=\s*(?:\([^()]*\)\s*)?[.!?]*$)", re.I)


def _items_name(item: str, head: str, known) -> str:
    """The names that an item of a list is about: "[PR 1]: the starter fix", "the live check ([PR 2 and PR 4])", "the
    hook, [PR 3 in backend]". Empty for "PR 4 once CI is green", for an item that only mentions one and for "PR 1 broke
    the site" below "Open issues"."""
    named = [x for x in _mentions_in(item) if x["ids"]] if len(item) <= LIVE_MAX_SENTENCE else []
    other = "issue" if _PRS_RE.search(head) else "pr" if re.search(r"\bissues?\b", head, re.I) else ""
    if not named or _NOT_NOW_RE.search(item) or any(x["kind"] == other and not x["hash"] for x in named):
        return ""
    first = not re.search(r"\w", item[:named[0]["start"]])
    run = _run_of(named, item) if first else named[-1:]
    for x in reversed(named[:-1]) if not first else ():
        if not _joined(item[x["end"]:run[0]["start"]]):
            break
        run.insert(0, x)
    start, end = run[0]["start"], run[-1]["end"]
    more = _RANGE_RE.match(item, end)
    end = more.end() if more else end
    place = _place_behind(item, end, known)
    end = place.end() if place else end
    lead = item[:start].rstrip(" (")
    behind = lead[-1:] in tuple(":,-\u2013\u2014") or "(" in item[len(lead):start] or run[-1]["repo"] or (
        _WORDS_FIRST_RE.fullmatch(item[:start]))
    if behind:  # "the hook (PR 1)[ today]", "the hook (PR 1)[ in backend]", "the hook (PR 1)[ (small)]"
        after = end + (item[end:end + 1] == ")")
        place = _place_behind(item, after, known) if after > end else None
        note = None if place else re.compile(r"\s*\([^()]{1,200}\)").match(item, after)
        place = place or note and _place_behind(item, note.end(), known) or note
        behind = _SHORT_TAIL_RE.fullmatch(item, place.end() if place else after) or after > end and (
            _TAIL_RE.fullmatch(item, after) and not _VERB_RE.search(item, after))
    return item[start:end] if first or behind else ""


def _rest_of(name: str, item: str) -> str:
    """What stands behind the name of an item and its note: " today" for "PR 1 (docs) today" and "the docs (PR 1)
    today"."""
    return re.sub(r"^\)?(?:\s*\([^()]*\))?", "", item[item.find(name) + len(name):])


def _alone(name: str, item: str) -> bool:
    """Whether an item only names: "PR 1", "PR 1: the hook", "PR 1 today", but not "PR 1 broke the site"."""
    behind = _rest_of(name, item)
    return bool(name) and bool(re.match(r"\s*[:;,\u2013\u2014-]", behind) or _TAIL_RE.fullmatch(behind))


def _note_of(name: str, item: str) -> str:
    """The note behind the name of an item: "backend" for "PR 2 (backend): the docs"."""
    note = name[-1:].isdigit() and re.match(r"\)?\s*\(([^()]{1,200})\)", item[item.find(name) + len(name):])
    return note.group(1) if note else ""


def _noted_place(name: str, item: str, known) -> str:
    """The repository in the note behind the name of an item, or behind that note: " in backend" for "PR 2 (backend)",
    "PR 2 (docs) in backend" and "the docs (PR 2) in backend". A note that names it in another way stays as it is:
    " (the backend one)"."""
    note, rest = _note_of(name, item), _rest_of(name, item)
    repo = note and _note_repo(re.search(r"\d+$", name).group(0), note, known)
    if repo == _SOMEWHERE:
        return f" ({note})"
    if repo or item[item.find(name) + len(name):] == rest:
        return f" in {repo}" if repo else ""
    place, rest = _place_behind(rest, 0, known), rest.strip(" .!?")
    return place.group(0) if place else f" {rest}" if _IN_NAME_RE.fullmatch(rest) and _may_name(rest, known) else ""


_LIST_OVER_RE = LazyRe(  # "Merged: PR 1 and PR 2[, but] PR 3 is open"
    rf"(?<=[.!?])\s|[,;]?\s+(?:but|while|whereas|although|though|because|{_SINCE}|(?<!\bor\s)so(?!\s+far\b)|then|"
    r"and\s+(?:then\s+)?(?:i|we|you|it|they))\b|[,;]\s+(?:i|we|you|they)\b|[,;(\s]+not\s+checked\s+yet\W*$", re.I)


_ITEMS_RE = LazyRe(  # "PR 1 (docs, small)[, ]PR 2[, and also ]PR 3[ plus ]PR 4[ - ]PR 5", but not "PRs 1, 2 and 3"
    r"(?:[;,]\s+(?:(?:{0}|also)\s+)?|\s+{0}\s+|(?:\s+-+\s+|\s*[\u2013\u2014]\s*)(?=(?:(?:PRs?|pull\s+requests?|issues?)"
    r"\s*#?|#)\d))(?!\d|{0}\s)(?![^()]{{0,200}}\))".format(
        r"(?:and|&|plus|as\s+well\s+as|along\s+with|together\s+with|followed\s+by)(?:\s+also)?"), re.I)


def _items(told: str, head: str, known) -> list:
    """Where the items of a list on one line begin and end. "the question about PR 1 and PR 2" is one of them."""
    out: list = []
    at, about = 0, False
    for m in _ITEMS_RE.finditer(told):
        item = told[at:m.start()]
        if m.group()[0] not in ",;" and (about or not _items_name(item, head, known) and any(
                x["ids"] and x["kind"] in ("pr", "issue") for x in _mentions_in(item))):
            about = True
            continue
        out.append((at, m.start()))
        at, about = m.end(), False
    return [*out, (at, len(told))]


def _labelled(item: str, known) -> tuple:
    """An item without the repository in front of its names, and that repository: "PR 1, the docs" and " in backend" for
    "backend: PR 1, the docs" and "backend PR 1, the docs"."""
    m = re.match(rf"\W*({_OWNER_NAME})\s*:\s+", item)
    if m and m.group(1).lower() in known:
        return item[m.end():], f" in {m.group(1)}"  # "backend: the docs (PR 1)"
    m = _LABEL_RE.match(item)
    name = m.group(1) if m else ""
    if name.lower() not in known and not (_like_a_name(name) and (
            "/" in name or m.group(2).strip() in ("", "'s", "\u2019s") and not _ADJECTIVE_RE.fullmatch(name))):
        return item, ""  # "docs: PR 1", also "live-state: PR 1"
    return item[m.end():], f" in {name}"


_IN_NAME_PLACE_RE = LazyRe(r"\D*\d+(\s+(?:here|in|of)\b.*)", re.I | re.S)  # "PR 2[ in backend]"
_ITS_PLACE_RE = LazyRe(r"\d\s+(?:here|in|of)\b|(?<![\w./-])(?!(?:prs?|issues?|requests?)#)[\w./-]+#\d", re.I)


def _listed(names: list) -> str:
    """The names of a list as the end of its heading. An item that names no repository does not take that of the next
    one: "PR 1 here, PR 2 in backend"."""
    placed = [bool(_ITS_PLACE_RE.search(x) or x.endswith(")")) for x in names]
    return ", ".join(x if here or not any(placed) else f"{x} here" for x, here in zip(names, placed))


_BESIDE_RE = LazyRe(  # "PR 2[ (docs)] are next", "PR 2[ - a small one -] are next", "the hook (PR 2[)] are next"
    r"^(?:\)|\s*\([^()]*\)|\s*[-\u2013\u2014][^-\u2013\u2014]{1,80}[-\u2013\u2014](?=\s|$))+")


def _verb_behind(item: str) -> str:
    """Whether an item of a list ends in a verb for its number ("PR 3 waits for you", "is next" behind "PR 3, as you
    know,") or in one for several, which speaks of the item before it as well ("PR 3 wait for you"): "one", "several"
    or ""."""
    named = [x for x in _mentions_in(item) if x["ids"]]
    behind = _BESIDE_RE.sub("", item[_run_of(named, item)[-1]["end"]:] if named else f" {item}")
    return "several" if _VERBS_NEXT_RE.match(behind) else "one" if _VERB_NEXT_RE.match(behind) else ""


def _closed(name: str, item: str) -> bool:
    """Whether an item with a name says more than that: "PR 1 today", and not "PR 1 (docs)"."""
    return bool(name and re.search(r"\w", _BESIDE_RE.sub("", _rest_of(name, item))))


def _list_end(items, names) -> tuple:
    """How many items belong to the list behind a heading, and whether a statement ends it: "Merged: PR 1 today, PR 2,
    and PR 3 waits for you" has two, and so has "Merged: PR 1 today, PR 2, PR 3 and PR 4 wait for you"."""
    for i, (name, item) in enumerate(zip(names, items)):
        verb, behind = _verb_behind(item), _rest_of(name, item).strip(" :.!?") if name else ""
        label = (item[:item.find(name)] if name else item).rpartition(":")[0]
        if not (verb or label or _NOT_NOW_RE.search(item) or _tells_state(behind) or name and (
                not _alone(name, item) or re.search(r"\([^()]{201,}\)", item))):
            continue  # "Merged: PR 1, next: PR 2", "Merged: PR 1, PR 2: open"
        if verb and not any(x["ids"] for x in _mentions_in(item)):
            i = max((at for at in range(i) if names[at]), default=0)
        ended = bool(verb) or _tells_state(label)  # "Merged: PR 1, still open: PR 2"
        while verb == "several" and i > 1 and not _closed(names[i - 1], items[i - 1]):
            i -= 1
            verb = "" if names[i] else verb  # with one more number there are several
        return i, ended
    return len(items), False


def _share_places(told: str, spans, items, names, places, known) -> None:
    """Gives numbers that follow each other with nothing between them the repository behind the last: "PR 1, PR 2 in
    backend (docs)" names that of both. A note behind the last one may be about all of them or not, so it counts in both
    ways: "PR 1 and PR 2 (backend)"."""
    near = ""
    for i in reversed(range(len(places))):
        name, item = names[i], items[i].strip(" .!?")
        own = _IN_NAME_PLACE_RE.match(name)
        if near and name and not (own or places[i]) and item.endswith(name) and told[spans[i][1]] != ";":
            places[i] = near.replace("{}", name)
        else:
            note = "" if own or not name or not places[i] else _noted_place(name, items[i], known)
            near = own.group(1) if own else f"  here, {{}}{note}" if note and note == places[i] else ""  # see _TWICE
        near = near if name and item.startswith(name) else ""


def _read_list(told: str, head: str, known, on: str = "") -> tuple:
    """A list on one line below or behind a heading: where its items begin and end; the items that belong to it, their
    names and the repository of each name; whether they are nothing but names; whether a statement ends the list. ON:
    the repository of the names so far, as "backend: PR 1, PR 2, kit: PR 3" names the one of PR 2 as well."""
    spans = _items(told, head, known)
    whole = [told[at:end] for at, end in spans]
    items, labels = zip(*(_labelled(x, known) for x in whole))
    names = [_items_name(x, head, known) for x in items]
    size, ended = _list_end(items, names)
    places, plain = [], True
    for x, item, name, label in zip(whole[:size], items, names, labels):
        colon = ":" in x[:len(x) - len(item)]
        on = (label if colon else "") if label else on
        places.append("" if not name or _ITS_PLACE_RE.search(name) else label or _noted_place(name, item, known) or on)
        plain = plain and not colon and item.rstrip(" .!?") == name
    _share_places(told, spans, items, names, places, known)
    return spans, items[:size], names[:size], places, plain, ended


def _row(words: str, place: str, head: str, known) -> tuple:
    """The names in a line of a list, each with its repository, and what the line says behind them: "PR 3 is open" in
    "- the hook (PR 1) today, PR 2, PR 3 is open". PLACE: the repository in front of them."""
    over = _LIST_OVER_RE.search(words)
    told, after = (words[:over.start()], words[over.start():]) if over else (words, "")
    spans, _, names, places, plain, _ = _read_list(told, head, known, place)
    rest = ""
    if any(names) and not re.search(r"\bnot\s+checked\s+yet\b", after, re.I):
        rest = told[spans[len(names)][0]:] + after if len(names) < len(spans) else ""
        if not plain:
            return [x + y for x, y in zip(names, places) if x], rest
        words = ", ".join(told[at:end] for at, end in spans[:len(names)])
    name = _items_name(words, head, known)
    return [name + (place or _noted_place(name, words, known))] if name else [], rest


_HOW_LONG_RE = LazyRe(  # "[Both ]PRs are merged"
    r"\b(?:both|all|every|each|these|those|the|following|\d+|" + "|".join(_NUMBER_WORDS) + r")\b\s*", re.I)


def _on_one_line(line: str, lead: str, rest: str, known) -> str:
    """A LINE with a heading that tells a state and its list behind it: "Merged: the hook (PR 1) today and the docs (PR
    2), but PR 3 is not." becomes "Merged: PR 1, PR 2, but PR 3 is not."."""
    rest = _INSIDE_RE.sub(r"- \1 (\2)", rest)
    over = _LIST_OVER_RE.search(rest)
    told, after = (rest[:over.start()], rest[over.start():]) if over else (rest, "")
    spans, items, names, places, plain, ended = _read_list(told, lead, known)
    if not any(names):
        return line
    title, more = _LIST_SIZE_RE.sub("", lead), len(items) < len(spans)
    if more:
        after = f". {told[spans[len(items)][0]:]}{after}" if ended else ""
        told = told[:spans[len(items) - 1][1]]
        line, more = f"{lead}: {told}" if ended else line, not ended
        lead = title = _HOW_LONG_RE.sub("", title) if more else title  # not as long as "Both PRs are merged" says
    if title == lead and plain:
        return f"{line}\n" * more + f"{lead}: {', '.join(told[at:end] for at, end in spans[:len(items)])}{after}"
    left = [part for x, y in zip(names, items) if not (x and _noted_place(x, y, known)) for part in (
        [_note_of(x, y), _rest_of(x, y)] if x else [y]) if _left_beside(part, known)]
    if not more and len(left) < 40 and not any(_may_name(x.strip(" .!?-\u2013\u2014"), known) for x in left):
        line = told  # "Merged: PR 1 (other-kit), PR 2, the docs" is also read as it stands
    listed = _listed([x + y for x, y in zip(names, places) if x])
    return f"{line}\n{title}: {listed}{told[-1:] if told[-1:] in ('.', '!', '?') else ''}{after}"


def _under_headings(text: str, known) -> str:
    """The text with the names of a list drawn up to a heading that tells their state: "Merged today:", "- PR 1" and
    "- the live check (PR 2)" become "Merged today: PR 1, PR 2" above the list."""
    out: list = []
    lists: list = []  # line and words of each heading, and the names of its list
    drawn, marked = None, False  # the names of the list that goes on; its items have marks
    for line in text.split("\n"):
        row = _ROW_RE.fullmatch(line)
        if row and _tells_state(row.group(1)):
            line = f"{row.group(1).strip()}: {row.group(2).strip()}"  # "| Open | PR 4 |"
        mark = _ITEM_RE.match(line)
        words = _BOLD_RE.sub("", line[mark.end():] if mark else line)
        lead, colon, rest = words.partition(": ")
        if colon and _tells_state(lead):
            line = _on_one_line(line, lead, rest, known)
        if _tells_state(words) and not any(x["ids"] for x in _mentions_in(words)):
            drawn, marked = [], False
            lists.append((len(out), words, drawn))
        elif drawn is not None:
            words, place = _labelled(_INSIDE_RE.sub(r"- \1 (\2)", words), known)
            names, rest = _row(words, place, lists[-1][1], known)
            if not mark and (marked or not (len(names) > 1 and not rest) and not _alone(
                    _items_name(words, lists[-1][1], known), words)):
                drawn = None  # the list is over
            elif names:
                drawn += names
                line = rest or ("" if _shortened(words)[0] else line)  # "PR 2 today" is not said again
            marked = marked or bool(mark)
        out.append(line)
    earlier = False
    for at, title, drawn in lists:
        if drawn:
            title = re.sub(r"[()]", " ", _LIST_SIZE_RE.sub("", title))  # "Merged (today)"
            out[at] = f"{title}: {_listed(drawn)}"
        elif _ITEM_RE.match("".join(out[at + 1:at + 2])) and (
                title.rstrip().endswith(":") or earlier and _ITEM_RE.match(out[at - 1])):
            state = re.match(rf"\W*{_ADV}\w+", title, re.I).group(0)
            if STATE_RE.search(state) and not _mentions_in(title) and not re.search(r"\b(?:both|all)\b", title, re.I):
                out[at] = f"{state}:"  # "**Still open**" or "Merged this week:" above "- the logo"
        earlier = earlier or bool(drawn)
    return "\n".join(out)


_UNMERGED_RE = LazyRe(  # "[closed PR 1 without merging it]", "[closed unmerged]"
    r"(?<!not )(?<!never )(?<!n['\u2019]t )\b(closed\b(?:[^.;:!?\n]|\.(?=\w)){0,60}?)\s+"
    r"(?:unmerged|(?:without|instead\s+of|rather\s+than)\s+(?:(?:ever|actually|first|us|me|anyone|a|any)\s+)*(?:"
    r"merg(?:e|ing(?:\s+(?:it|them|that|either|both|any(?:\s+of\s+them)?))?)|"
    r"(?:(?:its|the)\s+\w+\s+)?(?:being|having\s+been|getting)\s+(?:ever\s+)?merged))"
    r"(?=[ *_`]*(?:[.,;:!)?]|$))", re.I | re.M)
_ITS_LIST_RE = LazyRe(  # "Closed without merging[: ]the hook (PR 1)", also with the list on lines of its own
    r"[ *_`]*(?::[ *_`]*(?:\n\s*{0})?|\n\s*{0})".format(
        r"(?:[-*+\u2022\u2705\u2714\u2713]|\d+[.)])\s+"))
_ONLY_NAMES_RE = LazyRe(  # "I closed both without merging them: [PR 1 (docs) and PR 2.]"
    r"(?:(?:^|\s*,\s*(?:and\s+)?|\s+(?:and|&|plus)\s+)(?:(?:PRs?|pull\s+requests?|issues?)\s*)?#?\d+"
    r"(?:\s*\([^()\n]*\))?)+[ *_`]*(?:[.;!?]|$)", re.I)


_NAMED_BEFORE_RE = LazyRe(r"\d|\b(?:it|they|them|both|all|these|those|this|that)\b", re.I)
_PLANNED_RE = LazyRe(  # "PR 1 [can be] closed unmerged", "[Leave PR 1] closed unmerged"
    r"(?:\b(?:will|would|should|can|could|may|might|must|shall|to|let|leave)|['\u2019]ll)\b[^,;]{0,60}$", re.I)


def _above_its_list(m) -> bool:
    """Whether "closed without merging" speaks of the list behind it, and not of a pull request named before: "PR 1 was
    closed without merging: PR 2 has it all", "I closed it without merging: see PR 2"."""
    lead = re.split(r"[.!?\n:;]", m.string[max(0, m.start() - 200):m.start()])[-1] + m.group(1)
    behind = _ITS_LIST_RE.match(m.string, m.end())
    if not behind or re.search(r"\d|\bit\b", lead, re.I):
        return False
    rest = m.string[behind.end():].split("\n", 1)[0]
    if re.search(r"\b(?:they|them|both|all|these|those|this|that)\b", lead, re.I):
        return bool(_ONLY_NAMES_RE.match(rest))
    return m.group(0).lower().endswith("unmerged") or bool(re.match(r".*\d|\W*(?:none|nothing)\b", rest, re.I))


def _not_merged(m) -> str:
    """"Closed without merging" as two statements. It stays as it is in a condition and in a question about it: "Was PR
    1 closed without merging?", but not "I closed PR 1 without merging it, is that fine?"."""
    lead = re.split(r"[.!?\n:;]", m.string[max(0, m.start() - 200):m.start()])[-1]
    if m.group(0).lower().endswith("unmerged") and (_above_its_list(m) or _PLANNED_RE.search(lead) or not (
            _NAMED_BEFORE_RE.search(lead + m.group(1)))):
        return m.group(0)  # "Closed unmerged: PR 1, PR 2" says both of the list
    behind = re.compile(r"[^.!?\n]{0,200}\??").match(m.string, m.end()).group(0)
    asked = behind[-1:] == "?" and _QUESTION_START_RE.search(lead) and not _TOLD_IN_QUESTION_RE.search(lead)
    told = lead + m.group(0) + behind
    if asked or len(re.findall(r"\bclosed\b", told, re.I)) == 1 and not re.search(
            r"\bclosed\b", _blank_conditions(told), re.I):
        return m.group(0)
    return m.group(1) + "; it was not merged"


def _made_sure(m) -> str:
    """"We make sure that CI is green" says that it is, like "we made sure". Every other "make sure" stays: it asks for
    a state or plans it."""
    line = m.string[max(0, m.start() - 200):m.start()].rsplit("\n", 1)[-1]
    if not _REPORTS_RE.search(line) and not _CHECKED_IT_RE.search(line) or _PRACTICE_RE.match(m.string, m.end()):
        return m.group(0)
    return "made"


def _did_words(m) -> str:
    """"We did not merge PR 1" as "We have not merged PR 1". Only when it is about a resource: "We didn't close the
    shop" stays as it is."""
    text, done = m.string, _DID[m.group(2).lower()]
    near, at = text[max(0, m.start() - 80):m.start()].rstrip(), _ARTICLES_RE.match(text, m.end())
    named = MENTION_RE.match(text, at.end())
    for _ in range(3 if re.fullmatch(r"\s*(?:the|this|that|these|those|our|your|my)\s+", at.group(0), re.I) else 0):
        at = at and _ADJECTIVES_RE.match(text, at.end())
        late = at and MENTION_RE.match(text, at.end())  # "the docs PR", but not "the new site theme"
        named = named or late and _PREDICATE_END_RE.match(text, late.end())
    if named or done == "merged" and _MERGED_IT_RE.match(done + text[m.end():m.end() + 80]) or any(
            x.end() == len(near) for x in MENTION_RE.finditer(near)):  # "PR 1 didn't land"
        return ("have not " if m.group(1) else "have ") + done
    return m.group(0)


def _drop_quoted_claims(sentence: str) -> str:
    """Someone else's words are not this reply's claim. Only a quotation that is a whole claim by itself is
    dropped: in 'PR 1 is "merged"' the quoted word still counts."""
    def sub(m):
        inner = m.group(1) or m.group(2)
        return " " if live_claims(inner, quoted=True) else f" {inner} "
    return re.sub(r"\"([^\"\n]+)\"|\u201c([^\u201d\n]+)\u201d", sub, sentence)


def _blank_conditions(s: str) -> str:
    """Remove the condition of a conditional sentence ("if the PR is merged, ..."), which states nothing."""
    s = _EVENT_RE.sub(",", s)
    while True:
        m, stop = _COND_RE.search(s), r"[,;:)\u2013\u2014]|\s-+\s|\bthen\b"
        t = _COND_TIME_RE.search(s)
        if t and (not m or t.start() < m.start()):
            m, stop = t, stop + r"|\b(?:and|but|so)\b"
        if not m:
            return s
        end = re.compile(stop, re.I).search(s, m.end())
        if m.re.pattern == _COND_RE.args[0] and not (end and re.fullmatch(r"\W*(?:\w+\W+)?", s[:m.start()])):
            # In mid-sentence ("I don't know if it helps but PR 1 is merged") a new statement ends the condition too.
            for w in re.finditer(r"\b(but|so|and)\b", s[m.end():end.start() if end else len(s)], re.I):
                if w.group(1).lower() == "but" or not _open_condition(s[m.end():m.end() + w.start()]):
                    end = re.compile(w.group(0)).search(s, m.end() + w.start())
                    break
        part, rest = s[m.end():end.start() if end else len(s)], s[end.start():] if end else ""
        new = _new_statement(part)
        if new is not None:
            part, rest = part[:new], f", {part[new:]}{rest}"
        for aside in re.findall(r"\(([^()]*)", part):  # "if you have time (PR 1 is merged)"
            if STATE_RE.search(aside) and _mentions_in(aside):
                rest += f"; {aside}"
        if re.match(r"before|until|till", m.group(0), re.I) and _GO_PUBLIC_RE.search(part):
            rest += "; going public"  # "before going public" says that the repository is still private
        s = s[:m.start()] + " " + rest


def _blank_instructed(s: str) -> str:
    """"Make sure that CI is green and (that) PR 1 is merged" asks for both. An instruction goes on over an "and" only
    from one whole state to the next; "make sure to update the docs and PR 1 is merged" reports a state."""
    named, cuts = None, []
    for m in _INSTRUCTION_RE.finditer(s):
        make, since = m.group(0)[:4].lower() == "make", max(0, m.start() - 200)
        if make and not _ASKS_RE.search(s, since, m.start()) or not make and _HABIT_RE.search(s, since, m.start()):
            continue  # "we make sure that ...", "I definitely don't say ..."
        named = _mentions_in(s) if named is None else named
        joined, end = None, _whole_state(s, m.end(), named)
        while end:
            if joined is not None and _SO_FAR_RE.match(s, end):
                cuts.append((joined, end))
            more = _GOES_ON_RE.match(s, end)
            joined, end = end, _whole_state(s, more.end(), named) if more else None
    for start, end in reversed(cuts):
        s = s[:start] + s[end:]
    return s


def _whole_state(s: str, at: int, named: list) -> int | None:
    """Where the statement ends that starts at `at` and says one resource's state: "CI is green"."""
    at, end = _ARTICLES_RE.match(s, at).end(), None
    for x in named:
        if x["start"] <= at < x["end"] and not s[x["start"]:at].strip() or end and re.fullmatch(
                r"\s*(?:,|&|\band\b|\bon\b|\bfor\b)?\s*(?:the\s+)?", s[end:x["start"]], re.I):
            end = x["end"]
    state = STATE_RE.search(s, end) if end else None
    if state and (re.fullmatch(rf"\s+(?:is|are|has|have|stays?|remains?)\s+{_ADV}", s[end:state.start()], re.I)
                  or state.group(0).lower() in _VERBAL and not s[end:state.start()].strip()):
        return state.end()
    return None


def _new_statement(part: str) -> int | None:
    """Where a statement starts after a condition that nothing closes: "after the review | PR 1 is merged", "if you
    missed it | we merged PR 1". In "after PR 1 is merged" and "if you see that PR 1 is merged" the state is the
    condition."""
    named, starts = _mentions_in(part), []
    for i, x in enumerate(named):
        state, end = STATE_RE.search(part, x["end"]), x["end"]
        for y in named[i + 1:]:  # "the checks on PR 1 passed": the verb follows the last name
            if re.fullmatch(r"\s+(?:on|of|for|in)\s+(?:the\s+)?", part[end:y["start"]], re.I):
                end = y["end"]
        if state and (_COPULA_RE.search(part[:state.start()]) or state.group(0).lower() in _VERBAL) and re.match(
                r"\s*(?:is|are|was|were|has|have|had|isn|aren|wasn|weren|hasn|haven|do|does|did|don|doesn|didn|all|"
                r"pass|passes|passed|fail|fails|failed|exists?)\b", part[end:], re.I):
            starts.append((x["start"], not x["ids"] and x["kind"] != "ci"))
    starts += [(m.start(), False) for m in _WE_DID_RE.finditer(part)]
    for start, plain in sorted(starts):
        lead = part[:start]
        words = [w for w in re.findall(r"[\w'\u2019-]+", lead) if w.lower() not in _NUMBER_WORDS and not re.fullmatch(
            r"the|a|an|all|both|every|each|any|this|that|these|those|your|our|my|its|new|latest|last|next|final|full|"
            r"required|nightly|remote|github|first|second|third|other|same|\d+", w, re.I)]
        if not words or len(words) == 1 and plain and lead.rstrip().endswith(words[0]) or _LINKED_RE.search(lead):
            return None
        return start
    return None


def _open_condition(part: str) -> bool:
    """Whether "and" after this part of a condition goes on with it: "if the PR [and CI are green]", "if PR 1 is merged
    [and CI is green]". After "if the repo needs docs" it starts a new statement."""
    named = _mentions_in(part)
    return bool(named) and (_attach_only(part) or bool(STATE_RE.search(part, named[0]["start"])))


def _mentions_in(clause: str) -> list:
    """The resources a clause names: dicts with span, kind, ids and repository name."""
    out = []
    for m in MENTION_RE.finditer(clause):
        kind = next(k for k in ("pr", "prhash", "prref", "issue", "repo", "release", "tag", "run", "deployment", "ci",
                                "branch") if m.group(k))
        g = m.groupdict()
        ids, repo, start, by_hash = [], None, m.start(), kind in ("prhash", "prref")
        if kind == "prhash":
            kind, ids = "pr", [g["hashnum"]]
        elif kind == "prref":
            kind, ids, repo = "pr", [g["refnum"]], g["refrepo"]
        elif kind in ("pr", "issue"):
            ids = re.findall(r"\d+", g["prnum"] or g["issnum"] or "")
        elif kind == "repo":
            pre = (g["repopre"] or "").rstrip(".")
            if pre and pre.lower() not in _NOT_A_NAME and pre.lower() not in _STATE_WORDS:
                repo = pre
            elif pre:
                start = m.start() + len(g["repopre"])
            if not g["repopre"] and clause[:start].endswith("-"):  # "cross-repo" is a name
                head = re.search(r"[\w./-]+$", clause[:start]).group(0)
                repo, start = head + m.group(0).split()[0], start - len(head)
            repo = g["repopost"] or repo
        elif kind == "release":
            ids = [x for x in (g["relver"], g["barever"]) if x]
        elif kind == "tag":
            ids = [g["tagver"]] if g["tagver"] else []
        elif kind == "run":
            ids = [g["runnum"]]
        elif kind == "deployment":
            if re.search(r"(?<!web)-$", clause[:start], re.I):
                continue  # "docs-site" is a name
            ids = [g["depnum"]] if g["depnum"] else []
        elif kind == "branch":
            pre = g["brpre"] or ""
            name = g["brpost"] or g["bron"] or g["brsub"]
            if not name and pre and (pre.lower() in ("main", "master") or (
                    pre.lower() not in _NOT_A_NAME and re.search(r"[/_-]", pre))):
                name = pre
            elif pre and not name:
                start = m.start() + len(pre)
            ids = [name] if name else []
        lead = clause[max(0, start - 200):start].rstrip() + " "
        short = re.sub(r"(?<![\w./-])[\w./-]+\s+$", "", lead) if kind != "issue" else lead  # "every docs PR"
        every = kind != "ci" and not ids and bool(_EVERY_RE.search(lead) or _EVERY_RE.search(short))
        plural = not ids and bool(_MANY_RE.search(m.group(0)))
        plain = not ids and (kind == "issue" or plural and kind in ("branch", "deployment"))
        if plain and not every and (not plural or not (_THE_RE.search(lead) or _THE_RE.search(short))
                                    or kind == "issue" and re.search(r"\bth[eo]se\s+(?:\w+\s+)?$", lead, re.I)):
            continue  # "the issue is that", "the pricing issues", "closed issues stay searchable", "these issues"
        tool = kind == "release" and ids and not re.search(
            r"\breleases?\b", clause[m.start():m.end() + 10], re.I) and _TOOL_RE.search(
            clause, max(0, m.start() - 60), m.start())
        if tool and [int(x[:6]) for x in re.findall(r"\d+", ids[0])] < ([10] if tool.group("shop") else [1, 10]):
            tool = None
        out.append({"start": start, "end": m.end(), "kind": kind, "ids": ids, "repo": repo, "hash": by_hash,
                    "many": plural or every, "every": every, "plain": plain,
                    "tool": tool.group(1).lower() if tool else None,
                    "text": clause[start:m.end()]})
    for x in out:  # so a list of links ("PR 1 in OWNER/NAME") reads like a list of numbers
        m = _IN_REPO_RE.match(clause, x["end"]) if x["ids"] and not x["repo"] else None
        if m and m.group(1).lower() not in _NOT_A_NAME and not re.match(r"\d", m.group(1)):
            x.update(end=m.end(), repo=m.group(1), text=clause[x["start"]:m.end()])
    for i in range(len(out) - 1, -1, -1):
        m = None if out[i]["many"] else _OTHERS_RE.match(clause, out[i]["end"])
        if m and (_THEY_ARE_RE.match(clause, m.end()) or _TAIL_RE.fullmatch(clause, m.end()) and any(
                w.group(0).lower() in _ACTIVE for w in STATE_RE.finditer(clause, 0, out[i]["start"]))):
            out.insert(i + 1, {**out[i], "start": m.start(1), "end": m.end(), "ids": [], "repo": None, "hash": False,
                               "many": True, "plain": False, "text": m.group(1)})
    return _say_which(out, clause)


_IN_REPO_RE = LazyRe(  # "PR 1 [in OWNER/NAME]", "PR 1 [in backend] and", but not "PR 1 in customer pages"
    r"\s+(?:in|of)\s+([A-Za-z0-9][\w-]*(?:/[\w.-]*\w|(?:\.[\w-]*\w)*"
    r"(?=\W*$|\s*[,;:()]|\s+(?:and|or|but|is|are|was|were|has|have|too|also|today|yesterday|now|already|still|"
    + STATE_RE.args[0].replace("\\b(?:", "(?:").replace(")\\b", ")") + r")\b)))", re.I)
_LIST_RE = LazyRe(  # "both PRs are merged: [PR 1 and PR 2]", "the two PRs are [PR 1 and PR 2]"
    r"(?:[:;,(\u2013\u2014]|\s-+|\w\W+and|(?<!\bas )(?<!\bso )\b(?:are|is|were|was|namely|being|i\.e\.))\s*"
    r"(?:(?:the|both)\s+)?$", re.I)
_TOO_RE = LazyRe(  # "every PR, PR 1 included"
    r"[\s,]*(?:included|excluded|excepted|aside|apart|too|also|as\s+well)\b", re.I)
_OTHERS_RE = LazyRe(  # "PR 1 and the others are merged"
    r"\s*,?\s*(?:and|or|plus|&|as\s+well\s+as)\s+((?:(?:all|both|the|its|our|my|your|any|\d+|"
    + "|".join(_NUMBER_WORDS) + r")\s+)*(?:others?|rest|more|siblings?)"
    r"|every(?:thing|one)\s+(?:else|(?:before|after)\s+(?:it|that)))\b", re.I)
_THEY_ARE_RE = LazyRe(r"\s+(?:(?:also|now|all|both)\s+)*(?:is|are|was|were|has|have|got|landed|merged)\b", re.I)
_BEYOND_RE = LazyRe(  # "all PRs, including PR 1"
    r"\b(?:includ(?:ing|es?)|even|except(?:ing)?|excluding|besides?|(?:un)?like|such\s+as|(?:other|rather)\s+than|"
    r"(?:apart|aside)\s+from|as\s+well\s+as|(?:along|together)\s+with|plus)\s+(?:\w+\s+){0,2}$", re.I)
_THOSE_RE = LazyRe(  # "PR 1 and PR 2 are approved, so both PRs are merged"
    r"\b(?:both|th[eo]se|the|\d+|" + "|".join(_NUMBER_WORDS) + r")\s+(?:(?:of|the|these|those|\d+|"
    + "|".join(_NUMBER_WORDS) + r")\s+)*$", re.I)
_ONE_OF_RE = LazyRe(  # "PR 1 is the first of the three PRs"
    r"(?<!every )(?<!each )\b(?:one|first|second|third|last|latest|next|part|some|most)\s+of\s+(?:\w+\s+){1,4}$",
    re.I)
_BOTH_OF_THEM_RE = LazyRe(  # "[both] PRs (PR 1) are merged", but not "of the two PRs, PR 1 is merged"
    r"\W*(?:(?:and|but|so|now|then|yes|no)\W+)*(?:all|both|every|each|the|these|those|our|my|your|\d+|"
    + "|".join(_NUMBER_WORDS) + r")\b", re.I)
_SO_THEY_ARE_RE = LazyRe(r"\W*(?:are|were|have|aren|weren|haven)\b", re.I)
_EXCEPT_RE = LazyRe(  # "nothing is open except PR 1", "everything is merged but PR 2"
    r"\b(?:but|except(?:ing)?|besides|save|(?:other|rather)\s+than|(?:apart|aside)\s+from)\s+(?:for\s+)?(?:the\s+)?$",
    re.I)
_JOIN_RE = LazyRe(r"\s*,?\s*(?:and|or|&|plus|with|as\s+well\s+as)\s+(?:\w+\s+){0,4}$", re.I)


_HOW_MANY_RE = LazyRe(  # "both PRs", "all three open PRs", "two of the three PRs"
    r"\b(both|\d+|\w+teen|(?:twen|thir|for|fif|six|seven|eigh|nine)ty(?:-\w+)?|dozen|hundred|thousand|"
    + "|".join(_NUMBER_WORDS) + r")\s+(?!(?:dozen|hundred|thousand)\b)(?:of\s+(?:\w+\s+){1,3})?(?:\w+\s+){0,2}$", re.I)


def _list_size(lead: str, every: bool, which: list, clause: str) -> tuple | None:
    """How long the words before a list say that it is ("2" for "both PRs", "" for "all PRs"), and the (repository,
    number) of all that it names and of those that follow each other. None when the words say nothing about it: "one of
    the three PRs"."""
    said = _HOW_MANY_RE.search(lead)
    if _ONE_OF_RE.search(lead) or not said and not every:
        return None
    return {**_NUMBER_WORDS, "both": "2"}.get(said.group(1).lower(), said.group(1)) if said else "", [
        [(y["repo"], n) for y in names for n in y["ids"]] for names in (which, _run_of(which, clause))]


def _too_short(size: tuple, one_name, twice) -> bool:
    """Whether a list names fewer than the words before it say: one after "both PRs" or "all PRs", two after "all three
    PRs". ONE_NAME gives (repository, number) in one form, so that "PR 1 (backend)" and "o/backend#1" are the same.
    TWICE holds the numbers that _share_places() wrote in two readings: each reading is counted by itself."""
    said, got = size[0], []
    for named in size[1]:
        first, again = [], []
        for x in named:
            one = one_name(x)
            if one[1] in again:
                again.remove(one[1])  # the second reading
                continue
            first.append(one)
            again += [one[1]] if x[1] in twice else []
        got += [str(len(set(first))), str(len({one_name(x) for x in named if x[1] not in twice}))]
    return said not in got if said else got[0] == "1"


def _say_which(out: list, clause: str) -> list:
    """Settles which ones "all PRs" or "both PRs" are when the clause also names some. In "both PRs are merged (PR 1
    and PR 2)" and "PR 1 and PR 2 are approved, so both PRs are merged" the names say which. "PR 1 and all other PRs",
    "all PRs, including PR 1" and "every branch landed on main" are about more than those names: such a plural stays,
    but counts only as the subject of the verb."""
    kinds, many, kept = {y["kind"] for y in out if y["ids"]}, [x["many"] for x in out], []

    def names(places, kind: str) -> list:
        """The names of that kind up to the next plural of it."""
        got = []
        for j in places:
            if out[j]["kind"] == kind:
                if many[j]:
                    break
                got += [out[j]] if out[j]["ids"] else []
        return got

    for i, x in enumerate(out):
        if many[i] and x["kind"] in kinds:
            lead = clause[max(0, x["start"] - 200):x["start"]].rstrip() + " "
            which, beyond, size = names(range(i + 1, len(out)), x["kind"]), False, None
            if which:
                gap = clause[x["end"]:which[0]["start"]]
                beyond = bool(_BEYOND_RE.search(gap[-200:]) or _TOO_RE.match(clause, which[-1]["end"]))
                if beyond or not _LIST_RE.search(gap[-200:]):
                    which = []
                elif STATE_RE.search(lead + gap) or _BOTH_OF_THEM_RE.match(lead) and not gap.strip(" ,(") and (
                        _SO_THEY_ARE_RE.match(clause, which[-1]["end"])):  # but not "the two PRs: PR 1 is merged"
                    size = _list_size(lead, x["every"], which, clause)
            elif _ONE_OF_RE.search(lead):
                continue
            else:
                which = names(range(i - 1, -1, -1), x["kind"])[::-1]
                if sum(len(y["ids"]) for y in which) < 2 or not _THOSE_RE.search(lead) or _JOIN_RE.fullmatch(
                        clause[which[-1]["end"]:x["start"]][:200]) or _BEYOND_RE.search(
                        clause[max(0, which[0]["start"] - 200):which[0]["start"]]):
                    which = []
                size = _list_size(lead, False, which, clause) if which else None
            if which:
                x.update(ids=[n for y in which for n in y["ids"]], many=False, plain=False, size=size)
            else:
                x.update(plain=True, loose=True, beyond=beyond)
        kept.append(x)
    return kept


# Whole words with a hyphen that are not repository names. Anything else with a hyphen is taken for a name, so an
# unknown one blocks. A name that could be a repository ("back-end", "sign-in", "pre-commit") is left out on purpose.
_COMPOUNDS = frozenset(
    "follow-up follow-ups end-to-end day-to-day self-hosted read-only read-write step-by-step long-term short-term "
    "real-time up-to-date side-by-side back-to-back one-time first-time third-party sign-off hand-over re-review "
    "re-reviews re-run re-runs bug-fixing code-review test-coverage cross-platform multi-platform high-level low-level "
    "post-merge pre-merge pre-release post-release non-blocking in-depth so-called well-known full-time part-time "
    "two-step one-step all-green to-do built-in re-check re-checks long-running last-minute high-risk low-risk "
    "well-tested double-check".split())
_ADJECTIVE_RE = LazyRe(  # "customer-facing pages": an adjective before a noun
    r"[\w-]+-(?:based|only|hosted|related|specific|ready|wide|level|facing|term|friendly|driven|side|"
    r"open|merged|public|private|green|red|closed)$", re.I)
_BEFORE_NOUN_RE = LazyRe(
    r"\s+(?!(?:is|are|was|were|has|have|had|and|or|but|so|now|still|already|yet|today|because|while|since|which|that|"
    r"not|as|at|on|in|with|by|for|from|to|after|before|too|also|again|yesterday|tonight|right|finally|here|there|"
    r"then|when|if|once|until|per|via|this|last|i|we|you|it|they|pass(?:es|ed)?|fail(?:s|ed)?|exists?|merged|public|"
    r"private|green|red|open|closed|live|published)\b)[A-Za-z]", re.I)
_FILE_RE = LazyRe(r"\.(?:py|md|sh|ya?ml|json|xml|txt|html|css|zip|png|svg|csv|pdf|docx?|toml|cfg|ini|log)$", re.I)
_OWNER_NAME = r"[A-Za-z0-9][\w.-]*(?:/[\w.-]*)?\w"
_HERE_RE = LazyRe(r"\s+(?:here|in\s+(?:this|our)\s+(?:repo|repository))\b", re.I)  # "PR 1[ here]"
_IN_THE_RE = LazyRe(  # "PR 1[ in the backend repo]", "PR 1[ in backend] this morning"
    rf"\s+(?:in|of)\s+(?:(?:the|our)\s+)?({_OWNER_NAME})(\s+(?:repo|repository)\b)?", re.I)


_LABEL_RE = LazyRe(  # "- [backend: ]PR 1", "- [backend's ]PR 1"
    rf"\W*({_OWNER_NAME})((?:['\u2019]s)?[\s:*_`(]+)(?=(?:PRs?|pull\s+requests?|issues?|#)\s*#?\d)", re.I)


def _like_a_name(word: str) -> bool:
    """Whether a word looks like a repository's name: OWNER/NAME, back-end, other_kit, next.js."""
    return bool(re.search(r"[A-Za-z][-_./]|[-_./][A-Za-z]", word)) and word.lower() not in _COMPOUNDS and not (
        _FILE_RE.search(word) or re.fullmatch(r"v?\d[\d.]*", word, re.I))


def _repo_hint(clause: str, mentions: list, known: set) -> str | None:
    """The repository a clause names, in any form: OWNER/NAME, "the NAME repo", "PR 12 in NAME", "NAME's PR 12",
    "NAME PR 12". `known` holds the names of the repositories that were read, and of the folder's origin. A name that
    was not read is returned too: a read of another repository must not support the claim."""
    earlier, mentions = mentions, [x for x in mentions if clause[x["start"]:x["end"]] == x["text"]]
    for m in mentions:
        if m["repo"]:
            return m["repo"]
    for x in mentions:
        m = re.match(rf"\s*[,;]?\s+(called\s+|named\s+)?({_OWNER_NAME})(?=[,;]?\s+(?:is|are|was|were|has|have)\b)",
                     clause[x["end"]:x["end"] + 200], re.I)
        if m and (x["ids"] or x["kind"] == "repo") and (
                m.group(1) or m.group(2).lower() in known or _like_a_name(m.group(2))):
            return m.group(2)  # "PR 1 (other-kit) is merged", "the repo called kit is public"
        m = re.search(rf"({_OWNER_NAME})(['\u2019]s|\s*:)?\s+$", clause[max(0, x["start"] - 200):x["start"]])
        if not m or x["kind"] == "repo" or x.get("plain"):
            continue
        name, at = m.group(1), x["start"] - len(m.group(0))
        article = re.search(r"\b(?:the|our|your|my|this|that|an?)\s+$", clause[max(0, at - 8):at], re.I)
        if name.lower() in known or _like_a_name(name) and (
                m.group(2) or not _ADJECTIVE_RE.fullmatch(name) or x["ids"] and not article):
            return name  # "NAME PR 12"
    for m in re.finditer(r"(?<![\w-])(in|of|from|for|on|at|under|within|inside)\s+((?:the|our|your|my|this|"
                         r"that)\s+)?([A-Za-z0-9][\w-]*(?:/[\w.-]*\w)?(?:\.[\w-]*\w)*)", clause, re.I):
        name, prep = m.group(3), m.group(1).lower()
        if name.lower() in _NOT_A_NAME or re.match(r"\d", name) or m.group(2) and name.lower() in _NOT_AFTER_THE or any(
                x["start"] <= m.start(3) < x["end"] for x in mentions):
            continue
        if name.lower() in known or "/" in name:
            return name
        if prep in ("in", "of", "from") and any(
                x["end"] == len(clause[:m.start()].rstrip()) and x["kind"] != "repo" for x in mentions):
            if prep == "from" and re.fullmatch(r"[A-Z][a-z]+|dependabot|renovate", name):
                continue  # "PR 1 from Alice"
            return name  # "PR 1 in NAME"
        if name.lower() in _COMPOUNDS or _ADJECTIVE_RE.fullmatch(name) and _BEFORE_NOUN_RE.match(clause, m.end()):
            continue
        if _like_a_name(name) or prep == "in" and STATE_RE.search(clause[max(0, m.start() - 12):m.start()]):
            return name
    return next((x["repo"] for x in earlier if x["repo"]), None)  # "PR 1 in NAME is merged. [CI is green.]"


_BARE_NAME_RE = LazyRe(rf"\W*(?:(?:the|our|your|status\s*:|status\s+of|state\s+of|visibility\s+of)\s+)*({_OWNER_NAME})"
                       r"(?=\s*[:;,(]|\s+(?:is|was|has|had|isn|wasn|hasn|remains|stays|seems|appears|looks|went|got|became|now|"
                       r"turned|shows?|reads|counts|must|doesn|didn|ain|"
                       r"still|already|status|state|visibility|public|private|archived)\b)", re.I)
_REPO_STATE_RE = LazyRe(r"\b(?:public|private|archived|renamed)\b(?=" + _PREDICATE_END_RE.args[0] + ")", re.I)


def _clause_claims(clause: str, ctx: list, joined: list | None, noted: bool = False) -> list:
    """The claims one clause makes: (mentions, state, wanted value, clause)."""
    mentions = _mentions_in(clause)
    if noted:  # "both PRs are merged: PR 1 and PR 2 (#3)": the names count and not the plural
        mentions = [x for x in mentions if "size" not in x]
    claims = []
    whole = clause
    name = _BARE_NAME_RE.match(clause)
    if name and _like_a_name(name.group(1)) and _REPO_STATE_RE.search(clause, name.end()) and not any(
            x["start"] < name.end() for x in mentions):  # "back-end: public"
        mentions.insert(0, {"start": name.start(1), "end": name.end(1), "kind": "repo", "ids": [], "many": False,
                            "repo": name.group(1), "hash": False, "text": name.group(1)})
    go = _GO_PUBLIC_RE.search(clause)
    if go:  # a public repository cannot still be made public
        if not _no_plan(clause[:go.start()]):
            repos = [m for m in mentions if m["kind"] == "repo"] or [{"kind": "repo", "ids": [], "repo": None}]
            claims.append((repos, "public", False))
        clause = _GO_PUBLIC_RE.sub(lambda m: " " * len(m.group(0)), clause)
    generic_pr = [{"kind": "pr", "ids": [], "repo": None}]
    prs = [m for m in mentions if m["kind"] == "pr" and not m.get("plain")]
    for m in STATE_RE.finditer(clause):
        word = m.group(0).lower()
        state, want = _STATE_WORDS[word]
        pre, post = clause[:m.start()], clause[m.end():]
        if any(x["start"] <= m.start() < x["end"] for x in mentions):
            continue  # part of a name
        if state == "exists" and re.match(r"\s+(?:only\s+)?(?:locally|on\s+(?:this|my|your)\s+(?:machine|computer|"
                                          r"disk))\b",
                                         post, re.I):
            continue  # not about GitHub
        to_main = _TO_MAIN_RE.match(clause, m.start())
        that = _GENERIC_THAT_RE.search(pre)
        if that and not (re.search(r"\b(?:is|was|are|were|has|have|contains|"
                                   r"includes)\s+(?:\w+\s+)?$", pre[:that.start()],
                                   re.I) and any(x["end"] <= that.start() for x in mentions)) or (
                word == "open" and _IMPERATIVE_RE.fullmatch(pre)
                and not re.match(r"\s*(?:(?:PRs?|pull\s+requests?|issues?|now|today|for\s+review|so\s+far)\s*)?:",
                                 post, re.I)):
            continue  # "a change that passes its checks", "Open PR 2 and press Merge"
        tail = pre[-LIVE_TAIL:]
        turned = _TURNED_TAIL_RE.search(tail) or _TURNED_TO_RE.search(tail) or _EVIDENT_RE.search(tail)
        # "was switched to public" is no plan, "should be made public" is one
        lead = tail[:turned.start()] if turned else tail
        if _MODAL_RE.search(lead) and not (re.search(r"\bmust\s+(?:\w+\s+)*$", lead, re.I) and re.match(
                r"\s+by\s+now\b", post, re.I)) and not re.search(  # "must be merged by now" states it
                r"\b(?:(?:has|have|is|was|are|were|ai)n['\u2019]t\s+(?:\w+\s+)*"
                r"|(?:do|does|did)n['\u2019]t\s+(?:(?:even|still|yet|actually|always|currently)\s+)*)$", lead, re.I):
            continue  # a plan or a wish, not a state
        if _is_instruction(pre, mentions):
            continue  # "make sure CI is green" asks for a state and does not report one
        before = _about([x for x in mentions if x["end"] <= m.start()], clause, m.start(), state)
        after = [x for x in mentions if x["start"] >= m.end()]
        if len(after) > 1 and after[0]["kind"] == "repo" and re.match(r"\s*:", clause[after[0]["end"]:]):
            after = after[1:]  # "Merged in the backend repo: PR 1"
        run = len(_run_of(after, clause))  # "all issues" further on is not what "merged PR 1" is about
        after = after[:run] + [x for x in after[run:] if not x.get("plain")]
        copula = bool(_COPULA_RE.search(tail)) or bool(
            before and _PREDICATE_END_RE.match(post) and _links(pre[before[-1]["end"]:])) or bool(
            before and _A_STATE_RE.search(tail) and _STATE_NOUN_RE.match(post))  # "PR 1 is an open PR"
        near = bool(before) and (bool(_ADJACENT_RE.search(clause[before[-1]["end"]:m.start()])) or bool(
            re.fullmatch(r"\s+(?:to|as|back\s+to)\s+", clause[before[-1]["end"]:m.start()], re.I)
            and _TURNED_RE.search(clause[:before[-1]["start"]])))  # "I switched the repo to public"
        subj, neg_from = [], 0
        on_it = state in ("passed", "failed", "pending") and bool(after) and after[0]["kind"] in ("pr", "branch") \
            and re.fullmatch(r"\s+(?:on|for|in|at)\s+(?:the\s+)?", clause[m.end():after[0]["start"]], re.I)
        listing = after and re.search(r"\s*:\s*(?:the\s+)?$", clause[m.end():after[0]["start"]], re.I)
        listing = listing and (not listing.start() or not before and _tells_state(
            clause[:m.end() + listing.start()]))  # "Merged [on 27 December]: PR 1"
        next_word_is_subject = listing or bool(after) and re.fullmatch(
            r"\s*(?:[\w./-]+\s+)?", clause[m.end():after[0]["start"]]) and not re.match(r"\s*(?:the|this|that|our|"
                r"your|my|a|an|it|to|into|in|on|and|or|by|with|for|at|from|of)\b",
                             post, re.I)
        if copula or near or (before and word in _VERBAL):
            subj, neg_from = before, before[-1]["end"] if before else 0
            if not before and next_word_is_subject:
                subj = after[:1] if noted else _run_of(after, clause)  # the list is read without the notes
        elif next_word_is_subject:
            some = _INDEFINITE_RE.search(pre)
            if some and not _EXISTS_RE.search(pre[:some.start()]) and some.group(1).lower() != "no":
                continue  # "an open PR needs a review" is about pull requests in general
            if after[0].get("plain") and not (_THERE_ARE_RE.search(pre) or _SOME_RE.match(post)):
                continue  # "the open issues are small", "I deleted the merged branches"
            subj, neg_from = _run_of(after, clause), 0 if word in _ACTIVE and _NEVER_RE.search(pre) else m.start()
            if some and some.group(1).lower() == "no" or _EXISTS_RE.search(pre) and re.search(r"\bno\s+$", pre, re.I):
                want = not want
            elif listing and neg_from:
                neg_from -= len(_NEG_STOP_RE.split(pre)[-1])  # "[Not] merged: PR 1"
        elif word in _ACTIVE and after and not re.search(
                r"(?<![\w-])(?:to|into|in|on|with|by|for|at|from|of|as|before|"
                r"after)(?![\w'\u2019-])", clause[m.end():after[0]["start"]], re.I):
            subj, neg_from = after, 0
        elif to_main or (word == "merged" and _MERGED_IT_RE.match(clause, m.start())):
            subj = before
        elif not on_it and not (joined and not before and (re.fullmatch(rf"\s*{_ADV}\s*", pre, re.I) or re.fullmatch(
                r"\W*none(?:\s+of\s+\w+)?(?:\s+yet)?\s+", pre, re.I) and sum(len(x["ids"]) for x in joined) > 1)):
            continue  # but "[we closed PR 1 and PR 2,] none merged" is about both
        fit = [x for x in subj if state in _KIND_STATES[x["kind"]]]
        if not fit and on_it:
            fit = _run_of(after, clause)
        if not fit and subj is before and after and word in _ACTIVE:
            fit = [x for x in after if state in _KIND_STATES[x["kind"]]]
        if not fit and (joined or ctx):
            plain = _same_subject(pre) or _THEY_RE.match(post)  # "they", "both", but not "it" or "the build"
            last, named = [_named([x for x in xs or [] if state in _KIND_STATES[x["kind"]] and (
                plain or not x.get("plain"))]) for xs in (joined, ctx)]
            if not before:
                fit = last
            if not fit and (not before or _PRONOUN_RE.search(pre)):
                fit = _named_before(named, not noted and (_THEY_RE.search(pre) or _THEY_RE.match(post)))
        if not fit:
            if state == "merged" and not (subj and not to_main and all(x["kind"] == "ci" for x in subj)):
                if not (before or after or to_main or _WORK_RE.search(pre) or _PRONOUN_RE.search(pre)
                        or _NOBODY_RE.search(pre)
                        or _MERGED_IT_RE.match(clause, m.start())):
                    continue
                fit = prs or generic_pr
            elif state == "public" and copula and not before:
                name = re.search(r"([A-Za-z0-9][\w.-]*[-_./][\w.-]+)\s+(?:\w+\s+){1,4}$", pre)
                fit = [{"kind": "repo", "ids": [], "repo": name.group(1) if name else None}]
            elif state == "passed" and word == "green" and copula and not before:
                fit = [{"kind": "ci", "ids": [], "repo": None}]
            else:
                continue
        if state == "public" and any(x["kind"] == "release" for x in fit):
            state = "published"
        if state == "published" and all(x["kind"] == "repo" for x in fit):
            state = "public"
        besides = bool(after) and any(x is after[0] for x in fit) and _EXCEPT_RE.search(
            clause[m.end():after[0]["start"]])
        flip = _negated(clause[neg_from if neg_from <= m.start() else 0:m.start()])
        lead, none = clause[:before[0]["start"]] if before else "", None
        if before:  # "none of the PRs", "not every check"
            none = _NEG_BEFORE_RE.search(lead) or re.match(
                r"(?:every|each|one|all|both)\b", clause[before[0]["start"]:], re.I) and re.search(
                r"\bnot\s+$", lead, re.I)
        if besides or flip is None or before and subj is before and _denied(
                lead[:none.start()] if none else lead) or _DENIED_RE.match(post):
            want = None  # two ways to read it, a denied statement ("it is not true that PR 1 is open") or an exception
        elif flip != bool(none):
            want = not want
        if (state in ("public", "open", "passed", "failed", "pending", "draft") and word != "closed"
                and _PAST_RE.search(clause)
                and re.search(rf"\b(?:was|were|had\s+been)\s+{_ADV}$", pre, re.I)):
            continue  # "the repo was private last week" says nothing about now
        claims.append((fit, state, want))
        if to_main:
            claims.append((fit, "base_main", True))
    if _MAIN_HAS_RE.search(clause) and not _MODAL_RE.search(clause[:_MAIN_HAS_RE.search(clause).start()]):
        claims += [(prs or generic_pr, "merged", True), (prs or generic_pr, "base_main", True)]
    elif not claims:
        m = re.search(r"\b(?:pushed|landed)\b", clause, re.I)
        if m and _TO_MAIN_RE.match(clause, m.start()) and not _MODAL_RE.search(clause[:m.start()]):
            claims += [(prs or generic_pr, "merged", True), (prs or generic_pr, "base_main", True)]
    return [(fit, state, want, whole, mentions) for fit, state, want in claims]


def _named(subjects: list) -> list:
    """Without "all issues", "the branches" or "both deployments" when something else is named. "All other PRs" stay."""
    return [x for x in subjects if not x.get("plain") or x.get("loose")] or subjects


# Words between a resource and its second verb: "all issues are fixed and [have now been] closed". Any other word there
# is a new subject: "all issues are fixed and [it] is public".
_CONJUNCTION_RE = LazyRe(r"[,;:]|\b(?:and|but|so|or|while|because|since)\b", re.I)
_SAME_SUBJECT = frozenset(
    "they them these those both all of is are was were has have had be been being do did got get isn aren wasn weren "
    "hasn haven hadn don didn s re ve t not no longer never neither now still already yet just also again then very "
    "always".split())


def _same_subject(words: str) -> bool:
    """Whether the words before a state word name no subject of their own: "they are", "and have now been"."""
    return all(w in _SAME_SUBJECT or w.endswith("ly") for w in re.findall(
        r"[a-z]+", _CONJUNCTION_RE.split(words)[-1].lower()))


def _about(before: list, clause: str, at: int, state: str) -> list:
    """The resources before a state word that it can be about. "All issues", "the branches" and "our deployments" are
    everyday words, so they count only as the subject of the verb, and only for a state they can have. "The branches
    are gone and PR 1 is merged" and "PR 1 fixes all issues and is closed" are about PR 1, "all issues are fixed and
    it is public" about neither. "All issues and PR 1 are closed" and "the branches of PR 1 are merged" are about
    both."""
    before = [x for x in before if not x.get("plain") or state in _KIND_STATES[x["kind"]]]
    if not any(x.get("plain") for x in before):
        return before
    gap, last = clause[before[-1]["end"]:at], len(before) - 1
    first = _CONJUNCTION_RE.search(gap)
    if first and gap[:first.start()].strip() and not _same_subject(gap):
        return [x for x in before if not x.get("plain")]
    verb = (re.findall(r"\b(?:is|was|has|are|were|have)\b|(?<=['\u2019])(?:s|re|ve)\b", gap, re.I) or [""])[-1].lower()
    one, they = verb in ("is", "was", "has", "s"), verb in ("are", "were", "have", "re", "ve")
    run = last  # where the resources joined to the last one start
    while run and _joined(clause[before[run - 1]["end"]:before[run]["start"]].replace(",", ";")):
        run -= 1
    several = sum(2 if x["many"] else len(x["ids"]) or 1 for x in before[run:] if not x.get("plain")) > 1
    whole = next((i for i, x in enumerate(before) if x.get("beyond") and _run_of(before[i + 1:], clause)[-1:]
                  == before[-1:]), last)  # "all PRs, including PR 1, are": the verb belongs to "all PRs"
    if whole < last:
        gap = re.sub(r"^\s*[,)]", "", gap)
    new = last and re.match(r"\s*(?:[,;:(]|(?:and|or|but|which|that)\b)", gap, re.I)
    return [x for i, x in enumerate(before) if not x.get("plain") or (
        not new if i in (last, whole) else not one if i >= run else they and not several)]


def _joined(gap: str) -> bool:
    """Whether the words between two resources join them: "PR 1 [and all other] PRs", "PR 1 [as well as] PR 2"."""
    return bool(re.fullmatch(
        r"(?:\s|[,&+]|\b(?:and|the|all|both|every|each|other|remaining|of|our|your|my|also|then|plus|"
        r"as\s+well\s+as)\b)*", gap, re.I))


def _named_before(named: list, they: bool) -> list:
    """What "it" or "both" stands for: the last resource named, or for a plural word all those of the last clause that
    named any, and of the one before when that was only one."""
    out: list = []
    for x in reversed(named):
        if out and (not they or x["clause"] != out[-1]["clause"] and len(
                {(y["kind"], y["repo"], i) for y in out for i in y["ids"] or [""]}) > 1):
            break
        out.append(x)
    return out[::-1]


def _no_plan(pre: str) -> bool:
    """Whether the words before "make the repo public" rule it out: "no need to", "don't". A denial of that, as in
    "no reason for us not to", does not."""
    m = _NO_NEED_RE.search(pre)
    return bool(m) and (m.group(0).lower().startswith(("any", "without", "instead")) or not re.search(
        r"\b(?:no|not|never|nothing|nobody|none|cannot|without|wrong|mistake|shame|pity)\b|n['\u2019]t\b",
        _NEG_STOP_RE.split(pre[:m.start()])[-1], re.I))


def _links(gap: str) -> bool:
    """Whether the words between a resource and a state word join the two, with no other subject in between."""
    if _ALSO_RE.search(gap):
        return True
    gap = gap[-LIVE_TAIL:]
    link = _LINK_RE.search(gap)
    if not link:
        return False
    rest = gap[link.end():]
    if re.fullmatch(rf"\s*[,:][^,;:]*[,:]\s*{_ADV}", rest, re.I):  # "PR 1 is, as the page shows, merged"
        return True
    rest = re.sub(rf":\s*{_ADV}$", "", rest, flags=re.I)  # "PR 1 is done: merged"
    return not re.search(r"[:;]", rest) and not _OTHER_SUBJECT_RE.search(rest)


def _negated(span: str) -> bool | None:
    """Whether the words before a state word deny it; None when a "not" is there and may belong to something else, or
    denies another one ("not not merged")."""
    tail = _NEG_STOP_RE.split(span)[-1]
    bound = _NEG_BOUND_RE.search(tail)
    if bound:
        without = bound.group(0).lower().startswith("without")
        if without and _OTHER_VERB_RE.search(tail[:bound.start()]):
            return None  # "PR 1 was opened without being merged"
        first = _NEG_RE if without else _NEG_BOUND_RE
        return None if first.search(tail[:bound.start()]) else True
    if _NOBODY_RE.search(tail):
        return True
    return None if _NEG_RE.search(tail if tail.strip() else span) else False


def _denied(lead: str) -> bool:
    """Whether the words before a statement deny it as a whole: "it is not true that", "nobody says", "I doubt that".
    "I don't know why PR 1 is open" and "nothing is left to do now that PR 1 is merged" do state it."""
    part = _LEAD_STOP_RE.split(_NEG_STOP_RE.split(lead)[-1])[-1]
    return bool(_NEG_RE.search(part) or _DENY_RE.search(part))


def _is_instruction(pre: str, mentions: list) -> bool:
    """Whether "make sure", "keep" or the like governs the state that follows `pre`: only the resource, its article
    and a form of "be" may stand between them. "Make sure to update the docs and PR 1 is merged" reports a state."""
    m = None
    for m in _INSTRUCTION_RE.finditer(pre):
        pass
    if not m or m.group(0)[:4].lower() != "make" and _HABIT_RE.search(pre, max(0, m.start() - 200), m.start()):
        return False
    named = [x for x in mentions if m.end() <= x["start"] and x["end"] <= len(pre)]
    rest = pre[m.end():]
    for x in reversed(named):
        rest = rest[:x["start"] - m.end()] + " @ " + rest[x["end"] - m.end():]
    return bool(re.fullmatch(
        r"\s*(?:(?:the|this|that|our|your|my|both|all|every)\s+)*"
        rf"(?:(?:@|it)\s*(?:(?:is|are|has|have|stays?|remains?)\s+)?"
        rf"|@(?:\s*,\s*(?:the\s+)?@)*\s*,?\s*and\s+(?:the\s+)?@\s*(?:(?:are|have|stay|"
        rf"remain)\s+)?){_ADV}", rest, re.I))


def _run_of(after: list, clause: str) -> list:
    """The first resource after a state word, and those joined to it ("merged PR 1 and PR 2", "closed PR 1 and all
    issues", "merged PR 1 and the docs fix PR 2")."""
    out = after[:1]
    for x in after[1:]:
        gap = _TIMED_RE.sub("", clause[out[-1]["end"]:x["start"]])
        if not _joined(gap) and not _CALLED_RE.fullmatch(gap):
            break
        out.append(x)
    return out


_WHEN = (r"(?:(?:earlier\s+|late\s+)?(?:today|yesterday)|last\s+\w+|this\s+(?:morning|afternoon|evening|week|month)|"
         r"just\s+now|earlier|(?:\w+\s+){1,2}ago|(?:at|around)\s+\d[\d:.]*(?:\s*(?:am|pm|utc|z)\b)?|"
         r"on\s+(?:mon|tues|wednes|thurs|fri|satur|sun)day)")
_TIMED_RE = LazyRe(rf"^\s+{_WHEN}(?=,?\s+and\b)", re.I)  # "I merged PR 1[ today] and PR 2"
_TIME_LAST_RE = LazyRe(rf"\s+{_WHEN}\W*$", re.I)  # "I merged PR 1[ today]"
_TAIL_RE = LazyRe(  # what may stand behind the last of a list: "I merged PR 1 and PR 2 [today]", "[into main]"
    r"\s*,?\s*(?:(?:" + _WHEN + r"|together|too|also|already|again|now|as\s+well|so\s+far|(?:in)?to|onto|without|via|"
    r"through|"
    r"since|during|within|after|before|from|because|(?!early|only|\w*ally\s+is)\w+ly|"
    r"with(?!\s+(?:you|them|the\s+(?:team|reviewers?))\b)|as(?!\s+for\b)|by(?!\s+(?:tomorrow|next)\b)|"
    r"on(?!\s+(?:hold|its|the\s+way|deck|ice|track)\b)|at(?!\s+risk\b)|"
    r"in(?!\s+(?:progress|review|draft|flight|place|question|the\s+(?:queue|works|making|pipeline))\b)|"
    r"for(?!\s+(?:later|review|now|next|tomorrow|you\s+to)\b))\b.*)?\W*", re.I | re.S)
_SHORT_TAIL_RE = LazyRe(  # what may stand behind any item of a list: "I merged PR 1 [today], PR 2 [into main], PR 3"
    r"(?:,?\s+(?:" + _WHEN + r"|together|too|also|already|again|now|first|so\s+far|"
    r"as\s+(?:well|planned|agreed|promised|discussed|you\s+\w+)|for\s+(?:you|us)|by\s+(?:hand|squash)|"
    r"(?:via|through)\s+the\s+api|in\s+(?:that|this)\s+order|"
    r"(?:with|without|at|on)\s+(?:(?:an?|your|my|our|any)\s+)?(?:merge\s+commit|squash(?:\s+(?:merge|commit))?|request|"
    r"conflicts?|problems?|trouble|issues)|(?:in)?to\s+(?:the\s+)?[\w./-]*\w(?:\s+branch)?))*\W*", re.I)
_VERB_RE = LazyRe(  # a segment with one of these is a statement of its own
    r"\b(?:is|are|was|were|has|have|had|will|would|can|could|should|must|(?<!\d )may(?! \d)|might|does|do|did|needs?|"
    r"waits?|follows?|comes?|goes|tomorrow|next)\b|['\u2019](?:s|re|ve|ll|d)\b|n['\u2019]t\b", re.I)  # not "3 May"
_AND_RE = LazyRe(r"\s*(?:(?:and|also|then|both|the|plus|&)\s+)*", re.I)
_JOINERS_RE = LazyRe(r"(?:\W|\b(?:and|also|then|but|yes|no)\b)*", re.I)
_CALLED_RE = LazyRe(  # "and [the live check] PR 2"
    r"\s*(?:(?:and|also|then|both|plus|&)\s+)*((?:the|our|your|my)\s+(?:(?!(?:for|of|in|on|from|with|to|by|about|"
    r"behind|after|before|as|at|that|which)\b)[\w'\u2019-]+\s+){1,4})", re.I)


def _last_named(clause: str) -> tuple:
    """The list at the very end of a clause, and the words before it: PR 1 and PR 2 of "merged: PR 1 and PR 2", nothing
    of "PR 1 is merged"."""
    clause = clause[-LIVE_TAIL:]
    told = _mentions_in(clause)
    if not told or clause[told[-1]["end"]:].strip(" ,.;:)"):
        return [], clause
    first = len(told) - 1
    while first and _joined(clause[told[first - 1]["end"]:told[first]["start"]]):
        first -= 1
    return told[first:], clause[:told[first]["start"]]


def _goes_on(seg: str, before: str) -> str:
    """The words with which a segment continues the list at the end of the clause before it: "I merged PR 1" and
    "[also] PR 2 today", "I merged PRs 1" and "2 today", "CI is green on PR 1" and "[on] PR 2". Empty when the segment
    says something of its own."""
    told, words = _last_named(_TIME_LAST_RE.sub("", before[-LIVE_TAIL:]))
    if not told:
        return ""
    start = _AND_RE.match(seg).end()
    at = re.search(r"\b(on|for|in)\s+(?:the\s+)?$", words, re.I)
    at = at and re.compile(at.group(1) + r"\s+(?:the\s+)?", re.I).match(seg, start)
    start = name = at.end() if at else start
    named, others = _mentions_in(seg), _OTHERS_RE.match("and " + seg[start:])
    called = named and _CALLED_RE.fullmatch(seg, 0, named[0]["start"])
    if called:
        start, name = called.start(1), named[0]["start"]
    if _VERB_RE.search(seg) or STATE_RE.search(seg, name):
        return ""
    number = re.compile(rf"{_NUMS}(?!\w|\.\d)").match(seg, name)
    if others and not called:
        end = start + others.end() - 4
    elif named and named[0]["start"] <= name:
        end = _run_of(named, seg)[-1]["end"] if named[0]["kind"] == told[-1]["kind"] else None
    else:
        end = number.end() if number and told[-1]["ids"] and told[-1]["kind"] in ("pr", "issue") else None
    return seg[start:] if end and _TAIL_RE.fullmatch(seg, end) else ""


_AND_SO_ON_RE = LazyRe(r"\W*(?:and|also|then|plus|&)\s", re.I)
_POINTS_BACK_RE = LazyRe(  # "and so [is PR 2]", "but [PR 2] is not yet", "the same goes for [PR 2]", "not [PR 2]"
    r"(?:\W|\b(?:and|but|while|whereas|so|as|just|like|is|are|was|were|has|have|had|been|did|does|do|be|got|isn|aren|"
    r"wasn|weren|hasn|haven|hadn|didn|doesn|don|ain|t|s|re|ve|not|never|neither|nor|either|yet|still|now|already|too|"
    r"also|well|likewise|ditto|same|the|goes|true|holds|for|on|both|though|although|then|by|of|this|morning|currently|"
    r"today|yesterday|sadly|unfortunately|yes|no)\b)*", re.I)
_NOT_RE = LazyRe(r"\b(?:not|never|neither|nor)\b|n['\u2019]t\b|:\s*no\b", re.I)
_BARE_VERB_RE = LazyRe(r"\b(?:is|are|was|were|has|have|had|did|does|do|got)\b|(?:n['\u2019]t|['\u2019]s)\b", re.I)
_ASKING_RE = LazyRe(r"\W*(?:(?:and|but|or)\s+)?(?:is|are|was|were|has|have|had|did|does|do)(?:n['\u2019]t)?\b", re.I)
_ALIKE_RE = LazyRe(
    r"\b(?:(?:so|as)\s+(?:is|are|was|were|has|have|had|did|does|do|well)|like|too|also|likewise|ditto|"
    r"(?<!do the )(?<!did the )(?<!does the )same)\b|:\s*yes\b", re.I)
_THE_OTHERS_RE = LazyRe(r"\bthe\s+(?:(?:\w+\s+)?others?|rest)\b", re.I)


def _shortened(clause: str) -> tuple:
    """How a clause leaves the state of the resources it names to the clause before it: "same" ("and so is PR 2", "PR 2
    too"), "not" ("but PR 2 is not", "nor is PR 2"), "is" ("PR 1 is not merged, [PR 2 is]"), "when" ("I merged PR 1
    today and [PR 2 yesterday]") or "" when it says something of its own; and those resources."""
    named, others = _mentions_in(clause), _THE_OTHERS_RE.search(clause)
    if not named and others:
        named = [{"start": others.start(), "end": others.end(), "kind": "", "ids": [], "repo": None, "hash": False,
                  "many": True, "every": False, "plain": False, "text": others.group(0)}]
    if not named:
        return "", []
    rest, behind = clause, clause[named[-1]["end"]:]
    for x in reversed(named):
        rest = rest[:x["start"]] + " " + rest[x["end"]:]
    head = rest[:len(rest) - len(behind)]
    if _AND_RE.fullmatch(head) and re.fullmatch(r"\W*" + _WHEN + r"\W*", behind, re.I):
        return "when", named
    if (_ALIKE_RE.search(head) or _NOT_RE.search(head)) and _TAIL_RE.fullmatch(behind):
        rest = head  # "and so is PR 2 since this morning"
    if not _POINTS_BACK_RE.fullmatch(rest) or _ASKING_RE.match(head):
        return "", []
    return ("not" if _NOT_RE.search(rest) else "same" if _ALIKE_RE.search(rest) else
            "is" if _BARE_VERB_RE.search(behind) else ""), named


_NEW_STATEMENT_RE = LazyRe(
    r"\W*(?:(?:and|but|so|because|since|while|whereas|although|though|then|which|who|yet)\b|"
    r"(?:it|they|we|i|you|that|this|there|both|its)\b"
    r"(?!\s+(?:think|believe|guess|hope|know|suppose|seems?|see)\b))", re.I)
_STATE_FIRST_RE = LazyRe(rf"\W*{_ADV}(?:" + STATE_RE.args[0] + ")", re.I)
_LIKE_RE = LazyRe(r"\W*(?:(?:and|but)\s+)?(?:just\s+)?(?:like|as)\b", re.I)


def _cut_here(parts: list, i: int, first: bool) -> bool:
    """Whether the segment at `i` is a shortened statement that is complete: "but PR 2 is not[, because its checks
    fail]". Not "PR 2 is[, as you know, open]", "also PR 2 [and PR 3 are open]" or "like PR 1[, PR 2 is merged]"."""
    seg = parts[i]
    how, named = _shortened(seg)
    if not how or _QUALIFIER_RE.search(seg):
        return False
    after = [j for j in range(i + 2, len(parts), 2)[:6] if parts[j].strip(" .!?")][:2]
    if after and _STATE_FIRST_RE.match(parts[after[0]]):
        return False
    if how == "when":
        return not first
    names_next = bool(after) and bool(_mentions_in(parts[after[0]]))
    verb = _BARE_VERB_RE.search(seg) or re.search(r"\d\s+not\s+yet\W*$", seg, re.I)
    if first and not verb or _LIKE_RE.match(seg) and (first or names_next):
        return False
    if not after or how == "same" and (verb or re.search(r"\w", seg[named[-1]["end"]:])):
        return True
    if not verb:  # "but not PR 2": more names may follow
        return not names_next
    return len(after) < 2 or any(  # an aside is followed by the rest: "PR 2 is, [as you know], [the big one]"
        _NEW_STATEMENT_RE.match(parts[j - 1] + parts[j]) or any(x["start"] < 5 for x in _mentions_in(parts[j]))
        for j in after)


def _attach_only(seg: str) -> bool:
    """A segment that only names more resources ("and PR 2") belongs to the clause before it."""
    ms = _mentions_in(seg)
    if not ms:
        return False
    rest = seg
    for m in reversed(ms):
        rest = rest[:m["start"]] + " " + rest[m["end"]:]
    return not re.sub(r"\b(?:the|all|both|every|each|other|remaining|of|our|your|my|also|too|as\s+well)\b|\W", "", rest,
                      flags=re.I)


_VERB_NEXT = (  # of one: "PR 1, the docs fix, [is merged]"
    rf"\s*{_ADV}(?:(?:is|was|has|does)(?:n['\u2019]t)?|needs|waits|follows|comes|goes|stays|remains|looks|seems|gets|"
    r"(?:(?:will|can|could|should|must|may|might|would)(?:n['\u2019]t|\s+not)?|won['\u2019]t|can['\u2019]t|cannot)\s+"
    r"(?:(?:still|also|just|now|\w+ly)\s+)*(?:be|wait|follow|come|need|stay|remain|take|get|land|have|go))\b")
_VERBS_NEXT = (  # of several: "PR 1 and PR 2, both small, [are merged]"
    rf"\s*{_ADV}(?:(?:are|were|have|do)(?:n['\u2019]t)?|need|wait|follow|come|go|stay|remain|look|seem|get)\b")
_VERB_NEXT_RE, _VERBS_NEXT_RE = LazyRe(_VERB_NEXT, re.I), LazyRe(_VERBS_NEXT, re.I)
_ANY_VERB_NEXT_RE = LazyRe(  # "PR 1 [needs] a review", "PR 1 [fixes] the docs"
    rf"{_VERB_NEXT}|{_VERBS_NEXT}|\s+{_ADV}[a-z]{{2,}}s\s+\w", re.I)
_LEAD_IN_RE = LazyRe(
    r"\W*(?:(?:and|but|so|while|whereas|because|since|although|though|then|also|yet|both|the)\s+)*", re.I)
_PAUSES = frozenset((",", ":", "(", ")", "-", "\u2013", "\u2014"))
_OBJECT_RE = LazyRe(r"\s+(?:(?:the|both|also)\s+)*(?:PRs?|pull|issues?|#?\d)", re.I)


def _behind_names(seg: str, lead: LazyRe = _AND_RE) -> str | None:
    """What stands behind the names with which a segment begins: " are merged" of "and PR 4 are merged". None when it
    does not begin with names."""
    told = _mentions_in(seg)
    if not told or told[0]["start"] > lead.match(seg).end():
        return None
    return seg[_run_of(told, seg)[-1]["end"]:]


def _own_state(names: str, words: str):
    """The match of a state with which WORDS begin, when the resources in NAMES can have it: "merged" for a pull
    request, but not "public"."""
    m = _STATE_FIRST_RE.match(words)
    state = m and _STATE_WORDS[STATE_RE.search(words).group(0).lower()][0]
    return m if m and any(state in _KIND_STATES[x["kind"]] for x in _mentions_in(names)) else None


def _run_ahead(parts: list, i: int, runs: dict) -> tuple:
    """What follows the names that begin with the segment at `i`, as in "PR 1[, PR 2 and PR 4 are merged]": "all" for a
    verb of several, "any" for one that does not tell ("landed"), "last" when the last name has a state or a verb for
    itself ("PR 2 (merged)", "PR 2, which is a draft, is next"), and "" for anything else. Then whether that tells a
    state, the segment with the last name, and what separates it from the one before. RUNS keeps the answers."""
    passed, how, state = [], "", None
    for j in range(i, len(parts), 2) if i not in runs else ():
        behind = _behind_names(parts[j], _LEAD_IN_RE if j == i else _AND_RE)
        marks = [x.strip().lower() for x in parts[j + 1:j + 4:2]]
        if behind is None:
            break
        if re.search(r"\w", behind):
            if passed and (_VERBS_NEXT_RE.match(behind) or _STATE_FIRST_RE.match(behind)):
                how, state = "all" if _VERBS_NEXT_RE.match(behind) else "any", STATE_RE.search(behind)
                passed.append(j)
            break
        passed.append(j)
        if not marks:
            break
        end = next((k for k in range(j + 3, min(j + 14, len(parts)), 2) if parts[k].strip() == ")"), 0) if (
            marks[0] == "(") else 0
        inside = parts[j + 2:end or j + 3:2]  # the parts of a note in brackets, or the next one
        state = marks[0] in _PAUSES and next((x for x in (_own_state(parts[j], y) for y in inside) if x), None)
        if state and not _OVER_RE.match(f"{marks[0]} {state.string}") and not _OBJECT_RE.match(
                state.string, state.end()):
            how = "last"  # "PR 2 (docs, open)", but not "PR 2, closed issue 3"
        elif len(marks) > 1 and (end or set(marks) <= _PAUSES) and _VERB_NEXT_RE.match(parts[(end or j + 3) + 1]) and (
                all(_behind_names(x) is None or not any(y["ids"] for y in _mentions_in(x)) for x in inside)):
            how = "last"  # "PR 2 (site) is open"
        if how or marks[0] not in (",", "and", "&", "or"):
            break
    runs.update((j, (how, bool(state), passed[-1], parts[passed[-1] - 1].strip().lower())) for j in passed)
    return runs.setdefault(i, ("", False, i, ""))


def _speaks(parts: list, i: int, before: str, runs: dict) -> bool:
    """Whether the names of the segment at `i` begin a statement of their own instead of continuing the list at the end
    of the clause BEFORE it: "PR 1[, PR 2 and PR 4 are merged]", "PR 2[: open]". What follows a heading such as
    "Merged:" is its list, unless it tells a state."""
    listed, first = bool(_last_named(before)[0]), parts[i - 1].strip() == ":"
    below = (first or ":" in before) and _tells_state(before.partition(":")[0]) or first and _tells_state(
        before.rpartition(":")[2]) and _plain_list(parts, i)  # "Status: merged: PR 1"
    how, state, last, mark = _run_ahead(parts, i, runs)
    if below and first:
        return False
    if how == "all" and (state or not below) or how == "any" and (not listed or mark == "and") or how == "last" and (
            not listed or i == last or parts[i - 1].strip() == ";" and parts[last + 1].strip() == ":"):
        return True  # also "I closed PR 3[; PR 1 and PR 2: open]"
    return not listed and i + 2 < len(parts) and bool(STATE_RE.search(parts[i + 2])) and not _OVER_RE.match(
        parts[i + 1].strip() + " " + parts[i + 2])


_SOMEONE_RE = LazyRe(  # "[I've just] merged PR 2", "[we have not yet] merged PR 2"
    r"\W*(?:(?:and|but|so|while|whereas|because|since|although|though|then|also|yet)\s+)*(?:i|we|you|they)"
    r"(?:['\u2019](?:ve|d))?\s+(?:(?:(?:have|had)(?:n['\u2019]t)?|not|never|yet|still|just|now|then|also|already|\w+ly)"
    r"\s+)*", re.I)
_DID_IT_RE = LazyRe(r"(?:" + "|".join(sorted(_ACTIVE)) + r")\s+(?:(?:both|also|the)\s+)*", re.I)
_DID_TO_RE = LazyRe(  # "I [looked at] PR 1"
    r"(?:\w+ed|wrote|read|sent|made|left|put|set|took|gave|found|began|built|kept|saw)\s+(?:\w+\s+){0,2}", re.I)
_WORKED_ON_RE = LazyRe(  # "I [updated] PR 1", with a verb that no sentence can follow, as one can follow "I confirmed"
    r"(?:(?:\w+\s+){1,4}?(?:at|on|to|into|through|for|with|over|about)|(?:re)?(?:viewed|opened|created|based|wrote|"
    r"worked|built|tested|started)|updated|fixed|changed|edited|pushed|improved|finished|prepared|touched|cleaned|"
    r"moved|sent|extended|split|approved|skipped)\s+(?:(?:the|both|also)\s+)*", re.I)
_CONJ_RE = LazyRe(r"\W*(?:and|but|so|while|whereas|because|since|although|though|yet)\b", re.I)


def _behind_note(parts: list, i: int) -> str | None:
    """What stands behind the names with which the segment at `i` begins, or behind the note of the last one: " is
    merged" of "and PR 2 (backend, small) is merged". A note with a state that no pull request has may speak of what was
    named before: "The repo is fine, PR 1 (public) is merged"."""
    behind = _behind_names(parts[i], _LEAD_IN_RE)
    if behind is not None and not re.search(r"\w", behind) and parts[i + 1:i + 2] and parts[i + 1].strip() == "(":
        end = next((k for k in range(i + 3, min(i + 14, len(parts)), 2) if parts[k].strip() == ")"), 0)
        if end and all(_STATE_WORDS[x.lower()][0] in _KIND_STATES["pr"] for x in STATE_RE.findall(
                " ".join(parts[i + 2:end:2]))):
            return parts[end + 1]
    return behind


def _its_list(head: str, seg: str) -> bool:
    """Whether what stands behind the colon of a heading is its list: "merged: [PR 2 today]", but not "merged: [PR 2
    tomorrow]" or "still open: [PR 2 needs a rebase]"."""
    behind = _behind_names(seg, _LEAD_IN_RE)
    return behind is not None and bool(_TAIL_RE.fullmatch(behind)) and not _NOT_NOW_RE.search(
        behind) and _tells_state(head[max(_LEAD_IN_RE.match(head).end(), head.rfind(":") + 1):])


def _plain_list(parts: list, i: int) -> bool:
    """Whether no note in the list that begins at `i` tells a state: "merged: [PR 2 (docs), PR 3]", but not "merged: [PR
    2 (docs, open)]", which contradicts itself."""
    inside = False
    for j in range(i + 1, len(parts) - 1, 2):
        mark = parts[j].strip()
        inside = mark == "(" or inside and mark != ")"
        if inside and STATE_RE.search(parts[j + 1]):
            return False
        if mark in (":", ";") and not inside:
            break
    return True


def _new_statement_at(parts: list, i: int, runs: dict) -> bool:
    """Whether a statement that tells no state ends before the segment at `i`: "PR 1 needs your review[, and] PR 2 is
    merged", "I looked at PR 1[, and] we merged PR 2", "PR 1 is next[;] still open: PR 2". Only where both have a
    subject and a verb of their own, or the second one is a heading with its list. "I confirmed PR 1 and PR 2 are
    merged" is one statement, and "I confirmed PR 1 and PR 2 is merged" may be one."""
    seg, who, mark = parts[i], _SOMEONE_RE.match(parts[i]), parts[i - 1].strip().lower()
    named, behind, own, clear = _mentions_in(seg), _behind_note(parts, i), True, True
    if not any(x["ids"] for x in named):
        new = parts[i + 1:i + 2] and parts[i + 1].strip() == ":" and _its_list(seg, parts[i + 2]) and _plain_list(
            parts, i + 2)
    elif behind is None:
        new = who and _DID_IT_RE.fullmatch(seg, who.end(), named[0]["start"])
    else:
        how, state, last = _run_ahead(parts, i, runs)[:3]
        tail, own = _behind_note(parts, last), mark == ";"
        numbers = (n for j in range(i, last + 1, 2) for x in _mentions_in(parts[j]) for n in x["ids"])
        several = next(numbers, "") and next(numbers, "")
        new = (several or not _VERBS_NEXT_RE.match(tail)) and (how and state or STATE_RE.search(behind) and (
            _VERB_NEXT_RE.match(behind) or _VERBS_NEXT_RE.match(behind)))
        clear = own or _VERB_NEXT_RE.match(tail) or several and mark != "and" and _CONJ_RE.match(mark + " " + seg)
    listed = False  # whether other names stand between: "I looked at PR 1 [and PR 2]"
    for j in range(i - 2, -1, -2) if new else ():
        named = _mentions_in(parts[j])
        if not named:
            continue
        behind, who = _behind_note(parts, j), _SOMEONE_RE.match(parts[j])
        if behind is not None and _ANY_VERB_NEXT_RE.match(behind):
            return not listed  # "PR 1 is next, PR 2 and PR 3 is merged" does not tell what PR 2 belongs to
        if not clear or not _SHORT_TAIL_RE.fullmatch(
                parts[j][_run_of(named, parts[j])[-1]["end"]:] if behind is None else behind):
            return False
        if behind is None:
            did = _WORKED_ON_RE.fullmatch(parts[j], who.end(), named[0]["start"]) or own and _DID_TO_RE.fullmatch(
                parts[j], who.end(), named[0]["start"]) if who else None
            return bool(did)
        if not own and not listed and not re.match(r"\W*and\b", f"{parts[j - 1] if j else ''} {parts[j]}", re.I):
            return False  # "I looked at PR 1, PR 2, and PR 3 is merged"
        listed = True
    return False


_IN_NAME_RE = LazyRe(rf"(?:in|of|from|for|on|at)\s+(?:(?:the|our|your|my)\s+)?{_OWNER_NAME}"
                     r"(?:\s+(?:repo|repository|project))?\W*", re.I)


_OVER_RE = LazyRe(  # "we closed PR 1 and [PR 2], and did not merge them": the list was over, and what follows is new
    r";|[,:(\u2013\u2014-]*\s*(?:both|they|neither|none)\b|,?\s*(?:(?:and|but|so|then|also|or|yet)\s+)+"
    r"(?:both|they|neither|none|i|we|you|it|have|has|had|did|do|does)\b", re.I)


_TOO_LAST_RE = LazyRe(  # "PR 1 is merged, PR 2[,] too"
    r",(?=\s+(?:too|as\s+well|also)\s*(?:[.!?,;:)]|$|(?:and|but)\b))", re.I)
_PLUS_RE = LazyRe(  # "PR 1[ plus ]PR 2", "PR 1 is merged[ as well as ]the docs (PR 2)"
    r"\s+(?:(plus|&|(?:as\s+well\s+as|(?:along|together)\s+with)(?=\s+#?\d))|"
    r"(?:as\s+well\s+as|(?:along|together)\s+with)(?:\s+also)?(?=\s[^\n]{0,60}\d))\s+", re.I)


def split_clauses(sentence: str) -> list:
    """Clauses of one sentence. A separator ends a clause only once the clause has a state word, so "PR 1 and PR 2
    are merged" stays whole while "PR 1 is merged and CI is green" becomes two."""
    parts = _SEP_RE.split(_PLUS_RE.sub(lambda m: " and " if m.group(1) else " and also ", _TOO_LAST_RE.sub(
        "", sentence)))
    out, buf, runs = [], "", {}
    for i in range(0, len(parts), 2):
        seg, sep = parts[i], parts[i + 1] if i + 1 < len(parts) else ""
        mark = parts[i - 1].strip() if i else ""
        fresh = _JOINERS_RE.fullmatch(buf)
        own = fresh and out and MENTION_RE.search(seg) and _speaks(parts, i, out[-1], runs)
        if not own and not buf.strip() and out and re.fullmatch(r"#?\d+\W*", seg) and re.search(
                rf"\b(?:PRs?|pull\s+requests?|issues?)\s*{_NUMS}$", out[-1], re.I):
            out[-1] += (", " if mark == "," else " and ") + re.sub(r"\W+$", "", seg)  # "merged PRs 1, 2 and 3"
            continue
        if not buf.strip() and out and (mark == "(" and re.fullmatch(_OWNER_NAME, seg) and _like_a_name(seg)
                                        or _IN_NAME_RE.fullmatch(seg)):
            out[-1] += f" in {seg}" if mark == "(" and " " not in seg else f" {seg}"  # "PR 1 is merged (other-kit)"
            continue
        if fresh and out and not own and _attach_only(seg):
            alone = _shortened(seg)[0] and not _last_named(out[-1])[0]
            out[-1] += (": " if mark == ":" else " except " if mark.lower() == "but" else " and ") + seg
            buf = ""
            if alone:  # "PR 1 is merged, PR 2 too"
                out.append(seg)
            continue
        if fresh and out and not own and mark not in (":", "(") and mark.lower() not in (
                "but", "while", "whereas", "because", "so", "although", "though", "since", "yet"):
            more = _goes_on(seg, out[-1]) if mark != ")" else ""
            if not more and sep.strip() in ("(", ",") and i + 2 < len(parts) and (
                    mark != ")" or _AND_SO_ON_RE.match(seg)) and not _NO_THING_RE.match(parts[i + 2]):
                more = _goes_on(f"{seg} {parts[i + 2]}", out[-1])  # "and [the docs fix (PR 2)]", "[the docs fix, PR 2]"
                parts[i + 2] = "" if more else parts[i + 2]
            if more:
                out[-1] += " and " + more
                buf = ""
                continue
        if fresh and out and mark == ":" and not own and _its_list(out[-1], seg) and _plain_list(parts, i):
            out[-1] += ": " + seg
            buf = ""
            continue
        if _cut_here(parts, i, not out) and (fresh or not _BARE_VERB_RE.search(buf) and not _mentions_in(buf)):
            out += [buf, seg] if buf.strip() else [seg]
            buf = ""
            continue
        if not fresh and _new_statement_at(parts, i, runs):
            out.append(buf)
            buf = ""
        buf += seg
        new = buf[-len(seg) - 200:]  # the rest was searched before
        if STATE_RE.search(new) or _QUALIFIER_RE.search(new) or _GO_PUBLIC_RE.search(new) or _MAIN_HAS_RE.search(new):
            out.append(buf)
            buf = ""
        else:
            mark = sep.strip()
            buf += f" {mark} " if mark.isalpha() else ": " if mark == ":" else ", " if mark in ",()" else "; "
    if buf.strip():
        out.append(buf)
    return out


_YES_RE = LazyRe(r"\W*(?:(?:yes|yep|yeah|correct|indeed)(?=\s*(?:[,.;:!]|$|(?:it|they|both|and|since)\b))|"
                 r"(?:it|they)\s+(?:is|are|was|were|has|have)(?=\s*(?:[,.;:!]|$)))", re.I)
_NO_RE = LazyRe(r"\W*(?:(?:no|nope)(?=\s*(?:[,.;:!]|$))|not\s+(?:yet|so\s+far)\b|(?:it|they)\s+(?:is|are|was|were|has|"
                r"have)(?:\s+not|n['\u2019]t)(?:\s+yet)?(?=\s*(?:[,.;:!]|$)))", re.I)


def _asks_for(claim: tuple) -> bool:
    """Whether a question asks for the state that it names: "Is PR 1 merged?", "Are there open PRs?", and not "Does
    [failing] CI block a merge?"."""
    clause, at = claim[3], min([x["start"] for x in claim[0] if "start" in x] or [0])
    state = list(STATE_RE.finditer(clause, 0, at))[-1:]
    if not state or not re.fullmatch(r"\s+(?:\w+\s+)?", clause[state[0].end():at]):
        return True
    there = re.search(r"\b(?:there|have|has|had|got|see|find|any)\s+(?:\w+\s+){0,3}$", clause[:state[0].start()], re.I)
    return bool(there or not re.search(r"\w", clause[max(x["end"] for x in claim[0] if "end" in x):]))


def _pointed_back(clause: str, last: list) -> list:
    """The claims of a shortened clause, which leaves the state to the clause before it: "PR 1 is merged, [and so is PR
    2]", "[but PR 2 is not]". LAST: the claims of that clause."""
    how, named = _shortened(clause) if last else ("", [])
    out = []
    for subjects, state, want, before, _ in last if how else ():
        if how == "when" and re.search(r"\b(?:is|are)\b", before, re.I) and not re.search(
                r"\b(?:yesterday|last|ago|earlier|now|morning)\b", clause, re.I):
            continue  # "PR 1 is merged, PR 2 today" is a plan
        some = [{**x, "kind": x["kind"] or subjects[0]["kind"], "beside": subjects[-1]["ids"]} for x in named]
        fit = [x for x in some if state in _KIND_STATES[x["kind"]]]
        if all(x["kind"] == "ci" for x in subjects) and all(x["kind"] in ("pr", "branch") for x in some):
            fit = subjects  # "CI is green on PR 1, [but not on PR 2]"
        if not fit or state == "base_main" and how not in ("same", "when"):
            continue
        good = {told for name, told in (_STATE_WORDS[w.lower()] for w in STATE_RE.findall(before)) if name == state}
        if how in ("is", "not"):
            want = None if len(good) > 1 else (how == "is") == (not good or good.pop())
        out.append((fit, state, want, clause, some))
    return out


def live_claims(text: str, quoted: bool = False) -> list:
    """Every live-state claim in a reply that its own clause does not mark "not checked yet"."""
    return _claims_of(_sentences(text if quoted else _clean_reply(text)), quoted)


_LIST_BEHIND_RE = LazyRe(  # "I [merged ]PR 1", "CI is [green on ]PR 1", "[Merged so far are ]PR 1"
    r"(?:" + STATE_RE.args[0] + r")\s+(?:(?:so\s+far|today|now|is|are|were|was|on|for|both|also)\s+)*(?=[\w(#])", re.I)
_NO_THING_RE = LazyRe(  # no item of a list: "I merged PR 1, [to unblock the site and PR 2]"
    r"(?:to|with|without|for|by|in|on|at|from|of|via|through|into|which|that|who|because|as|so|if|since|after|before|"
    r"when|while|where|but|or|not|no)\b", re.I)
_LEAD_WORDS_RE = LazyRe(r"[^\w#(]*(?:(?:and|also|then|both|finally|lastly|plus|&)\s+)*", re.I)


def _left_out(sentence: str, said: str, seen: set) -> list:
    """What a sentence says of those numbers of its lists that are not SEEN: "I merged PR 2" for "I merged PR 1 into
    main, the site, and the docs fix (PR 2)". split_clauses() reads a list as far as its numbers stand side by side.
    SAID: the sentence with its conditions, as "PR 2 once CI is green" is no item."""
    out, at = [], 0
    sentence, said = (_INSIDE_RE.sub(r"- \1 (\2)", x) for x in (sentence, said))
    while True:
        head = _LIST_BEHIND_RE.search(sentence, at)
        if not head:
            return out
        names, start, long, run = [], head.end(), False, 1  # RUN: how many names a verb of several cannot be about
        at, on = start, r"^on\s+|^for\s+" if re.search(r"\s(?:on|for)\s+$", head.group(), re.I) else r"^\s+"
        for sep in (*_ITEMS_RE.finditer(sentence, start), None):
            item = sentence[start:sep.start() if sep else None]
            item = re.sub(r"\s(?:and|&)\s*$", "", item[_LEAD_WORDS_RE.match(item).end():])  # "PR 1 and, as you asked,"
            item = re.sub(on, "", item, flags=re.I)
            name, joined = _items_name(item, "", ()), sep and sep.group()[0] not in ",;"
            rest = _rest_of(name, item) if name else ""
            short = bool(name) and bool(re.match(r"\s*[:\u2013\u2014-]", rest) or _SHORT_TAIL_RE.fullmatch(rest))
            if joined and not short and (name or _NO_THING_RE.match(item)):
                word = re.match(r"\s+\w+\s", rest)
                if not word or not re.match(r"\D{0,40}\d+" + word.group(), sentence[sep.end():], re.I):
                    continue  # "PR 1 for the docs[ and ]PR 2", but not "PR 1 for the docs[ and ]PR 2 for the site"
            if not name and re.match(r"(?:not|never|no)\b", item, re.I):
                names = names[:-1]  # "PR 2, not yet"
                break
            if _VERB_RE.search(item) or STATE_RE.search(item) or _THEN_DID_RE.match(item) or item not in said or not (
                    short or _alone(name, item) if name else not any(x["ids"] for x in _mentions_in(item))) or (
                    long and not rest.strip(" .!?")):
                names = names[:run] if _verb_behind(item) == "several" else names  # "PR 1, and PR 2 and PR 3 are"
                break
            if name:
                names.append(name)
                run = len(names) if _closed(name, item) else run
            long, start = bool(name) and not short, sep.end() if sep else len(sentence)
        told = re.sub(r"\bboth\s+$", "", sentence[:head.end()], flags=re.I)
        out += [told + name for name in names if not seen.issuperset(re.findall(r"\d+", name))]


def _numbered(claim: tuple) -> list:
    """The resources of a claim that have a number: PR 1 of "PR 1 is merged" and of "CI is green on PR 1"."""
    return claim[0] if any(x["ids"] for x in claim[0]) else claim[4]


def _claims_of(sentences, quoted: bool = False, noted: bool = False, shared=str) -> list:
    """The claims of clean sentences. With `noted` there are notes behind the numbers ("PR 1 (closes #7)"), and "both"
    stands only for the last number named, as nothing tells which numbers belong to a note. SHARED: _shared() for one
    clause, where the sentences have stand-ins."""
    claims, ctx, said = [], [], None  # said: the resources the last clause named, for "PR 1? Merged."
    last: list = []  # what the clause before claims, for "and so is PR 2", also when "not checked yet" excused it
    asked: list = []  # what a question would claim, for "Is PR 1 merged? Yes."
    for sentence in sentences:
        if not quoted:
            sentence = _drop_quoted_claims(sentence)
        asks = sentence.rstrip().endswith("?")
        found: list = []  # one list of claims per clause
        joined = said if re.fullmatch(rf"\W*{_ADV}(\w+)[^\w:]*", sentence, re.I) and STATE_RE.search(
            sentence) else None  # "Merged.", but not the heading "Still open:"
        yes = asked and (_YES_RE.match(sentence) or _NO_RE.match(sentence))
        if yes:
            no = _NO_RE.match(sentence)
            last = [(fit, state, want if not no else None if want is None else not want, whole, named)
                    for fit, state, want, whole, named in asked if state != "base_main" or not no]
            claims += last
        if sentence.strip():
            asked = []
        told, seen = _blank_instructed(_blank_conditions(sentence)), set()
        for clause in split_clauses(told):
            raw, clause = clause, shared(clause)
            if _QUALIFIER_RE.search(clause):
                if _QUALIFIER_ONLY_RE.fullmatch(_QUALIFIER_RE.sub(" ", clause)) and found:
                    found[-1] = []  # "..., not checked yet" excuses the clause right before it
                else:
                    last = _clause_claims(_QUALIFIER_RE.sub(" ", clause), ctx, joined, noted)
                continue
            if (asks and _QUESTION_START_RE.search(re.split(r"[:;]", clause)[-1])
                    and not _TOLD_IN_QUESTION_RE.search(clause)):
                last = _clause_claims(clause, ctx, joined, noted)
                asked = [c for c in last if _asks_for(c)]
                named = [{**m, "clause": (len(claims), len(found), clause)} for m in _mentions_in(clause)]
                said = joined = named or joined
                ctx = (ctx + named)[-12:]
                continue
            got = _clause_claims(clause, ctx, joined, noted) or ([] if asks else _pointed_back(clause, last))
            for c in got:  # its numbers, as they stand in the sentence
                said_as = dict(zip(re.findall(r"\d+", clause), re.findall(r"\d+", raw)))
                seen.update(said_as.get(n, n) for x in _numbered(c) for n in x["ids"])
            last = got or (last if (found or yes) and not _mentions_in(clause) or _attach_only(clause) else [])
            found.append(got)
            named = [{**m, "clause": (len(claims), len(found), clause)} for m in _mentions_in(clause)]
            said = joined = got[-1][0] if got else (named or joined)
            ctx = (ctx + (named or []))[-12:]
            for c in got:
                named = [x for x in ctx if x["kind"] in ("pr", "branch") and not x["plain"]]
                if not c[4]:
                    c[4].extend(named)
                elif not any(x["kind"] in ("pr", "branch") for x in c[4]) and any(x["kind"] == "ci" for x in c[0]):
                    c[4].extend(named[-1:])
        for line in [] if asks or noted or _QUALIFIER_RE.search(told) else _left_out(told, sentence, seen):
            found.append(_clause_claims(shared(split_clauses(line)[-1]), [], None, noted))
        claims += [c for got in found for c in got]
    return claims


def origin_repo(cwd: str) -> str | None:
    """OWNER/REPO of the folder's GitHub origin: what an unnamed "the repo" means there."""
    try:
        gd = _git_dir(cwd) if cwd else None
        if gd is None:
            return None
        cd = gd / "commondir"
        if cd.is_file():
            c = Path(cd.read_text(encoding="utf-8").strip())
            gd = c if c.is_absolute() else (gd / c).resolve()
        conf = (gd / "config").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    m = re.search(r'^\[remote "origin"\][^\[]*?^\s*url\s*=\s*\S*github\.com[:/]+([\w.-]+)/([\w.-]+?)(?:\.git)?/?\s*$',
                  conf, re.M)
    return f"{m.group(1)}/{m.group(2)}".lower() if m else None


_NUMBER_RE = LazyRe(  # "PR 1", "#1" and the "2" of "PRs 1 and 2", each with the note behind it: "(docs)"
    r"((?:\b(?:PRs?|pull\s+requests?|issues?)\s*#?|#|(?<=[\d)])\s*(?:,\s*(?:and\b|or\b|&)?|&|\band\b|\bor\b)\s*#?))"
    r"(\d+)\b((?:\s+(?:in|of)\s+[\w-]+/[\w.-]*\w)?)(?:\s*\((?!out\s+of\b|of\s+(?:(?:the|"
    r"these|those|all|our|my|your)\s+)*(?:\d|them\b|it\b|PRs?\b|pull\b|issues?\b|" + "|".join(
        rf"{x}\b" for x in _NUMBER_WORDS) + r"))([^()\n]{1,200})\))?", re.I)
_BETWEEN_RE = LazyRe(r"(?:\s|[,&+/]|\b(?:and|or|the|both|also|then|plus|as\s+well\s+as)\b)*", re.I)
_STAND_IN = 900_000_000_000  # no pull request has such a number
_UNCHECKED = "not checked yet"  # stands before the name of a stand-in's repository, or in its place
_REMARKED = "a remark"  # the same, until _shared() has looked at the whole list
_IN_FRONT = " "  # ends the name of a stand-in's repository when it stood in front of the number
_SOMEWHERE = "*"  # the repository of "PR 1 (the backend one)", which no plain words name
_TWICE = "\t"  # ends it when _share_places() wrote the number in two readings and this is the first


_REMARK_RE = LazyRe(  # "[ (docs)]", "[, a fix for the docs], and", "[ - a small one -] and"
    r"\s*\(((?:[^()\n]|\([^()\n]*\)){1,200})\)|"
    r",\s+((?:[^,;:()\n\u2013\u2014]|\([^()\n]*\)){1,200}?)(?=,(?:\s|$)|[;:]|\s*[.!?]*\s*$)|"
    r"\s*(?:[\u2013\u2014]|\s-+(?=\s))\s*((?:[^;:()\n\u2013\u2014]|\([^()\n]*\)){1,200}?)\s*"
    r"(?:[\u2013\u2014]|\s-+(?=[\s,.;:]|$)|(?=[;:]|[.!?]*\s*$))", re.I)
_DASHED_RE = LazyRe(  # "[ - a small one], and"
    r"\s*(?:[\u2013\u2014]|\s-+(?=\s))\s*((?:[^,;:()\n\u2013\u2014]|\([^()\n]*\)){1,200}?)(?=\s*,(?:\s|$))")
_NO_REMARK_RE = LazyRe(  # what is more than a remark, or no remark at all
    r"^(?:and|or|but|so|then|yet|also|plus|PRs?|issues?|pull|too|same|ditto|likewise|yes|now|next|i|we|you|he|she|it|"
    r"they|this|that|these|those|there)\b|^[#\d&+]|"
    r"\b(?:not?|never|neither|nor|none|nothing|nobody|without|if|once|when|whether|unless|until|while|should|would|"
    r"because|after|before|since|as\s+well)\b|n['\u2019]t\b|[?!]", re.I)
_THEN_DID_RE = LazyRe(  # "I merged PR 1, [updated] the docs, and ...", but not "PR 1, needed for the site, and PR 2"
    r"(?!(?:based|called|named|titled|needed|required|requested|planned)\b)(?:\w+ed|wrote|read|sent|made|left|put|set|"
    r"got|took|gave|found|ran|began|built|kept|cut|saw|did|had|went|came|told)\b(?!\s+(?:by|for|from|as)\b)", re.I)


_SAYS_PLACE_RE = LazyRe(  # "in other-kit", "the frontend repo", "repo: frontend", "OWNER/other#3"
    rf"(?:(in|of|from)\s+)?(?:(?:the|our|your|my)\s+)?(?:(repo|repository)(\s*:)?\s+)?({_OWNER_NAME})(?:#\d+)?"
    r"(\s+(?:repo|repository))?", re.I)


def _said_place(part: str, known) -> str:
    """The repository that a part of a note names in so many words, read or not: "in other-kit", "the frontend repo",
    "repo: frontend", and OWNER/other when one of that owner was read. Not "other-kit" alone, which can be a topic, and
    not "docs/site", which can be a branch."""
    m = _SAYS_PLACE_RE.fullmatch(part.strip(" '\"\u2018\u2019\u201c\u201d"))
    place, word, colon, name, behind = m.groups() if m else ("",) * 5
    owner, slash, _ = name.lower().partition("/")
    if owner in _NOT_A_NAME or re.match(r"\d", name) or not (colon or behind or (
            slash and any(x.startswith(f"{owner}/") for x in known)) or (
            not slash and (place or word) and _like_a_name(name))):
        return ""
    return name.lower()


_NO_NAME_RE = LazyRe(  # "CI/CD", "ABC-12"
    r"(?<![\w./-])(?:[A-Z]{1,4}(?:/[A-Z0-9]{1,4})+|[A-Z][A-Z0-9]{0,9}-\d+)(?![\w/-])")


_PLACE_HINT_RE = LazyRe(
    r"\b(?:in|of|from|for|on|at|under|within|inside|repo|repository)\b|[A-Za-z][-_./]|[-_./][A-Za-z]", re.I)


def _left_beside(part: str, known) -> bool:
    """Whether a PART of a list that names no pull request is to be looked at for a repository's name."""
    return bool(_PLACE_HINT_RE.search(part) or known.intersection(re.findall(r"[\w./-]*\w", part.lower())))


def _may_name(words: str, known) -> bool:
    """Whether the words behind a number may name a repository: "other-kit, small", "in frontend", "a fix for
    other-kit". They can also name a topic or a branch, so the sentence is read with them and without them."""
    words = _NO_NAME_RE.sub("it", words)
    parts = re.split(r"[,;]", words)
    alone = [f"PR 1, {words}, is merged", f"PR 1, {parts[0]}, is merged"]
    if _IN_NAME_RE.fullmatch(parts[0]):
        alone.append(f"PR 1 {parts[0]} is merged")
    return any(_said_place(x, known) for x in parts) or any(
        _repo_hint(x, _mentions_in(x), known) for x in dict.fromkeys(alone))


def _is_aside(words: str, known: set, note: bool, kinds) -> bool:
    """Whether WORDS behind a number are only a remark: no state, no number, no repository, no "not", and no resource of
    KINDS: in "PR 1 (the new site) is merged. It is live." the site is live."""
    words = words.strip()
    named = _mentions_in(words)
    if not words or _NO_REMARK_RE.search(words) or _VERB_NEXT_RE.match(words) or _VERBS_NEXT_RE.match(
            words) or STATE_RE.search(words) or _QUALIFIER_RE.search(words) or (
            _GO_PUBLIC_RE.search(words) or _MAIN_HAS_RE.search(words) or re.fullmatch(_WHEN, words, re.I)
            or known.intersection(re.findall(r"[\w./-]*\w", words.lower())) or any(
                x["ids"] or x["many"] or x["repo"] or x["kind"] in kinds
                or not note and x["text"] in (words, words[4:])  # ", the site,"
                for x in named)):
        return False
    return not _may_name(words, known)


def _note_repo(number: str, note: str, known) -> str:
    """The repository that the note behind a number names: "backend" for "PR 1 (backend)" and "PR 1 (backend, 12
    files)", nothing for "PR 1 (docs)", and _SOMEWHERE when the note holds the name of a repository in another way
    ("the backend one") or more than one."""
    named = set()  # what each part of the note that holds a name says
    for part in re.split(r"[,;]", note):
        place = _said_place(part, known)
        if place:
            named.add(place)
            known = known | {place}
        elif known.intersection(re.findall(r"[\w./-]*\w", part.lower())):
            alone = "PR {}, {}, is merged".format(number, part.strip(" '\"\u2018\u2019\u201c\u201d"))
            named.add((_repo_hint(alone, _mentions_in(alone), known) or "").lower())
    return "" if not named else named.pop() if len(named) == 1 and named <= known else _SOMEWHERE


def _state_beside(note: str, known) -> str | None:
    """What a note tells of a pull request beside the name of its repository: "still open" for "backend, still open" and
    for "still open in backend". None when it cannot be told apart ("backend: open")."""
    def names(part: str) -> bool:
        return bool(_said_place(part, known) or known.intersection(re.findall(r"[\w./-]*\w", part.lower())))

    def tells(part: str) -> bool:
        return any(_STATE_WORDS[x.lower()][0] in _KIND_STATES["pr"] for x in STATE_RE.findall(part))

    told = [x.strip() for x in re.split(r"[,;]", note) if tells(x) and not _QUALIFIER_RE.search(x)]
    told = [re.split(r"\s(?:in|of|from|on|at)\s", x)[0] if names(x) else x for x in told]
    return ", ".join(told) if all(tells(x) and not names(x) for x in told) else None


_STATE_NAME_RE = LazyRe(  # "I [force-merged] PR 1", "the [still-open] PR 1": no name, but what is told of the number
    r"(?:^|[-_./])(?:(?:un)?merged|closed|landed|(?:open|draft|green|red|pending|broken|pass(?:ed|ing)|"
    r"fail(?:ed|ing))$)(?=$|[-_./])", re.I)
_NAME_BEFORE_RE = LazyRe(  # "[backend ]PR 1", "[backend's ]PR 1", "[o/backend]#1"
    rf"(?<![\w./-])({_OWNER_NAME})(?:['\u2019]s\s+|\s+|(?=$))$")


def _place_of(sentence: str, m, at: int, known: set, default: str) -> dict:
    """The repository that the words at a number name, with the words, and START and END of what they and the number
    take: "PR 1[ in backend]", "[backend's ]PR 1", "[backend]#1". The repository is None when none is named. One that
    was not read counts when its name looks like one."""
    none = {"m": m, "start": m.start(), "end": m.end(2), "place": None, "repo": None, "words": ""}
    closed = _in_brackets(sentence, at, m, set())
    # "PR 1[ in backend] (docs)", "PR 1 (docs)[ in backend]", "the docs (PR 1)[ in backend]"
    for behind in dict.fromkeys((m.end(2), m.end(), closed or m.end())):
        place = _HERE_RE.match(sentence, behind) or _IN_THE_RE.match(sentence, behind)
        if place and behind == closed and _VERBS_NEXT_RE.match(sentence, place.end()):
            continue  # "the site (PR 1) and the docs (PR 2) in backend are merged": both are there
        if place and place.re.groups and not place.group(2) and place.group(
                1).lower() not in known and not _like_a_name(place.group(1)):
            place = _IN_REPO_RE.match(sentence, behind)
        if place:
            repo = place.group(1).lower() if place.re.groups else default
            return none if repo in _NOT_A_NAME or re.match(r"\d", repo) else {
                **none, "end": place.end(), "place": place.start(), "repo": repo, "words": place.group(0)}
    before = _NAME_BEFORE_RE.search(sentence, max(at, m.start() - 200), m.start())
    lead = sentence[max(0, before.start() - 9):before.start()] if before else ""
    if not before or re.search(r"\b(?:in|on|at)\s+$", lead, re.I):
        return none  # "in backend PR 1 is merged"
    name = before.group(1).lower()
    if name not in known:
        if _STATE_NAME_RE.search(name):
            return none
        article = re.search(r"\b(?:the|our|your|my|this|that|an?)\s+$", lead, re.I)
        alone = f"{article.group(0) if article else ''}{sentence[before.start():m.end(2)]} is merged"
        name = (_repo_hint(alone, _mentions_in(alone), known) or "").lower()
    return {**none, "start": before.start(), "repo": name, "words": f" in {name}"} if name else none


def _placed(sentence: str, known: set, default: str, own: dict, places: dict) -> str:
    """The sentence with a stand-in for each number whose repository it names, and without that name: "PR 1 in backend",
    "PR 1 in the backend repo", "backend PR 1", "PR 1 here". So a named place does not change how the sentence is read,
    and each number keeps its own. `places` holds the words that were taken out, for the message."""
    excused = {stand: number for (repo, number), stand in own.items() if repo == _UNCHECKED}
    found: list = []
    for m in _NUMBER_RE.finditer(sentence):
        if int(m.group(2)) < _STAND_IN or m.group(2) in excused:
            found.append(_place_of(sentence, m, found[-1]["end"] if found else 0, known, default))
    out, at = "", 0
    for one in found:
        if one["repo"] is None:
            continue
        number, repo = one["m"].group(2), one["repo"]
        if default and repo == default.rsplit("/", 1)[-1]:
            repo = default
        repo += _IN_FRONT if one["start"] < one["m"].start() else _TWICE if one["words"] == "  here" else ""
        key = (f"{_UNCHECKED} {repo}", excused[number]) if number in excused else (repo, number)
        stand = own.setdefault(key, str(_STAND_IN + len(own)))
        places.setdefault(stand, one["words"])
        out += sentence[at:one["start"]] + one["m"].group(1) + stand
        out += sentence[one["m"].end(2):one["place"]] if one["place"] else ""
        at = one["end"]
    return out + sentence[at:]


_A_NOTE_RE = LazyRe(r"(?:, [^,;:]{1,80},)?")  # "PR 1 and PR 2[, site,] are merged"


def _shared(clause: str, own: dict, places: dict) -> str:
    """The clause with a stand-in for the numbers that share the place of another one in their list: "PR 1 and PR 2 in
    backend" are both in backend. The place behind a number goes before the one in front of it. A name in front of a
    number does not count for those before it ("PR 1 and backend's PR 2"), and none behind the list does for a number
    that had a remark of its own ("I merged PR 1 (docs) and PR 2 in backend")."""
    repos = {stand: repo.replace(_UNCHECKED, "").strip(" ") for (repo, _), stand in own.items() if stand in places}
    fronts = {stand for (repo, _), stand in own.items() if (repo or "").endswith(_IN_FRONT)}
    remarked = {stand: number for (repo, number), stand in own.items() if repo == _REMARKED}
    if not any(stand in clause for stand in (*repos, *remarked)):
        return clause
    out, at, runs = [], 0, []
    for m in _NUMBER_RE.finditer(clause):
        if runs and _BETWEEN_RE.fullmatch(clause, runs[-1][-1].end(), m.start()):
            runs[-1].append(m)
        else:
            runs.append([m])
    for run in runs:
        near = [repos.get(m.group(2), "") for m in run]
        behind = _VERBS_NEXT_RE.match(clause, _A_NOTE_RE.match(clause, run[-1].end()).end())
        for i, m in enumerate(run):
            number, place = m.group(2, 3)
            after = next((x.group(2) for x, repo in zip(run[i:], near[i:]) if repo), "")
            repo = "" if after in fronts else repos.get(after, "")
            repo = repo or next((x for x in reversed(near[:i]) if x), "")
            if number in remarked:
                number, repo = remarked[number], repo if behind else ""
            elif int(number) >= _STAND_IN or place:
                continue
            if repo:
                number = own.setdefault((repo, number), str(_STAND_IN + len(own)))
                places.setdefault(number, "")
            out.append(clause[at:m.start(2)] + number)
            at = m.end(2)
    return "".join(out) + clause[at:]


_OBJECT, _NEXT = r"(?:(?:PRs?|pull\s+requests?|issues?)\s*)?#?\d+", r"(?:\s*,\s*(?:and\s+)?|\s+(?:and|&)\s+)"
_OBJECTS_RE = LazyRe(  # "I merged [PR 1 and PR 2]" at the end. No part may begin with the space that ends the one in
    # front of it: with two ways to read each comma, every number of a list doubles the time
    r"\b(?:" + "|".join(sorted(_ACTIVE)) + r")\s+(?:(?:both|also|the)\s+)*"
    + rf"{_OBJECT}(?:{_NEXT}{_OBJECT})*{_NEXT}?$", re.I)


_BRACKET_END_RE = LazyRe(  # "the site (PR 1[)]", "the docs (PR 2[, small)]"
    r"[*_`\s]*(?:(?:[,;:]|-+(?=\s)|[\u2013\u2014])[^()\d]{1,80})?\)")


def _in_brackets(sentence: str, at: int, m, known: set) -> int:
    """Where the brackets end in which a number stands behind words that name no repository, or 0. The words are its
    remark: "I merged [the site (PR 1)], PR 2 in backend"."""
    before = sentence[max(at, m.start() - 200):m.start()].rstrip("*_` ")
    words = re.split(r"[,;()\n]", before[:-1])[-1].lower()
    end = _BRACKET_END_RE.match(sentence, m.end(2)) if before[-1:] == "(" and re.search(r"\w", words) else None
    return end.end() if end and not known.intersection(re.findall(r"[\w./-]*\w", words)) else 0


_WHICH_RE = LazyRe(r"\s*(?:which|that|who|whose|where)\b", re.I)
_DOES_RE = LazyRe(  # "PR 1 (docs) [fixes] the site", "PR 1 (docs) [broke] it", but not "[thanks] to you"
    r"\s*(?!(?:thanks|besides|always|perhaps|sometimes|\w+wards|its|this)\b)(?:[a-z]+[a-rtv-z]s\s+\w|broke\b)", re.I)


def _stands_apart(before: str, behind: str) -> bool:
    """Whether the words BEHIND a note tell nothing that the list BEFORE it needs: "Merged: PR 1 (docs)[ for now]", "I
    merged PR 1 and PR 2 (docs)[ which fixes the site]". Not "PR 2 (docs)[ today]", "[ is next]" or "[ not yet]", but
    directly behind a heading also "Still open: PR 1 (docs)[ needs your review]"."""
    words, parts = _SEP_RE.split(behind, 1)[0], _SEP_RE.split(before[-LIVE_TAIL:])
    alone = "" if re.search(r"\d", words) else _shortened(f"PR 1 {words}")[0]
    if not re.match(r"\s*\w", words) or _QUALIFIER_RE.search(words) or alone == "not" or not (
            _behind_names(parts[-1], _LEAD_IN_RE) == "" or re.fullmatch(r"\W*\d+", parts[-1])):
        return False
    if any(x in _VERBAL for x in re.findall(r"\w+", words.lower())):
        return False  # "I merged PR 1 and PR 2 (docs)[ despite the failed check]" says that a check failed
    if len(parts) > 2 and parts[-2].strip() == ":" and STATE_RE.search(parts[-3]) and not any(
            x["ids"] for x in _mentions_in(parts[-3])) or _WHICH_RE.match(words):
        return True
    return not (alone or _VERB_RE.search(words) or _STATE_FIRST_RE.match(words) or _DOES_RE.match(words)
                or _THEN_DID_RE.match(words.strip()) or _TAIL_RE.fullmatch(words))


def _without_asides(sentence: str, known: set, default: str, own: dict, places: dict, kinds=()) -> str:
    """The sentence without the remarks behind its numbers: "PR 1[, a fix for the docs], and PR 2[ - the site -] are
    merged". In "PR 1 (docs) and PR 2 (backend)" both get a stand-in, which OWN holds with the DEFAULT repository for
    the first one. A remark that names a resource of KINDS stays."""
    out, at, found = "", 0, list(_NUMBER_RE.finditer(sentence))
    named = max((m.start() for m in found if known.intersection(re.findall(r"[\w./-]*\w", (m.group(4) or "").lower()))),
                default=-1)
    placed = max((m.start() for m in found if places.get(m.group(2))), default=-1)
    apart = {stand for (repo, _), stand in own.items() if (repo or "").startswith(_UNCHECKED)}
    apart &= {m.group(2) for m in found}  # "I merged [PR 1 (backend)] and PR 2 (not checked yet)"
    kept = False  # whether the number before had a remark of its own
    for m in found:
        if m.start() < at:
            continue
        end = start = m.end(3)
        by_comma = False
        while True:
            aside = next((x for x in (r.match(sentence, end) for r in (_REMARK_RE, _DASHED_RE)) if x and _is_aside(
                x.group(x.lastindex), known, x.lastindex != 2, kinds)), None)
            if not aside:
                break
            rest = sentence[aside.end():]
            if aside.lastindex == 2 and _THEN_DID_RE.match(aside.group(2)) and not _VERB_NEXT_RE.match(rest[1:]):
                break  # "I merged PR 1, reviewed the docs, and ..."
            end, by_comma = aside.end(), aside.lastindex == 2
        number = m.group(2)
        if end == start:
            note = (apart or kept and _BETWEEN_RE.fullmatch(sentence, at, m.start())) and not m.group(3) and m.group(4)
            repo = note and int(number) < _STAND_IN and _note_repo(number, note, known)
            told = _state_beside(note, known) if repo else None
            kept = told is not None and repo != _SOMEWHERE
            if kept:  # "I merged PR 1 (docs) and [PR 2 (backend)]", "and PR 2 ([backend, ]open)"
                stand = own.setdefault((repo, number), str(_STAND_IN + len(own)))
                places.setdefault(stand, "" if told else f" ({note})")
                out += sentence[at:m.start(2)] + stand + (f" ({told})" if told else "")
                at = m.end()
            elif m.start() < placed and int(number) < _STAND_IN and _in_brackets(sentence, at, m, known):
                out += sentence[at:m.start(2)] + own.setdefault((_REMARKED, number), str(_STAND_IN + len(own)))
                at = m.end(2)
            continue
        kept = True
        if not default and m.start() < named:
            return sentence
        if m.start() < max(named, placed) and not m.group(3) and int(number) < _STAND_IN:
            number = own.setdefault((default if m.start() < named else _REMARKED, number), str(_STAND_IN + len(own)))
        out += sentence[at:m.start(2)] + number + m.group(3)
        at = end
        if by_comma and sentence[end:end + 1] == "," and (_VERB_NEXT_RE.match(sentence, end + 1) or (
                _VERBS_NEXT_RE.match(sentence, end + 1) and not _OBJECTS_RE.search(out[-LIVE_TAIL:]))):
            at += 1  # "PR 2, the docs fix[,] is open"
        elif _stands_apart(out, sentence[at:]):
            out += ", "[:1 + sentence[at:at + 1].isalnum()]
        elif sentence[at:at + 1].isalnum():
            out += " "
    return out + sentence[at:]


def _set_apart(sentence: str, own: dict, places: dict) -> str:
    """The sentence with a stand-in for each number that has "(not checked yet)" behind it, and without that note. So
    the note does not change how the sentence is read. `own` holds the stand-ins, and `places` their named places."""
    def sub(m) -> str:
        lead, number, place, note = m.groups()
        if not note or not _QUALIFIER_RE.search(note) or not _QUALIFIER_ONLY_RE.fullmatch(_QUALIFIER_RE.sub(" ", note)):
            return m.group(0)
        repo, plain = placed.get(number, ("", number))
        stand = own.setdefault((f"{_UNCHECKED} {repo}" if repo else _UNCHECKED, plain), str(_STAND_IN + len(own)))
        if repo:
            places.setdefault(stand, places[number])
        return lead + stand + place

    if not _QUALIFIER_RE.search(sentence):
        return sentence
    placed = {stand: key for key, stand in own.items() if stand in places and not key[0].startswith(_UNCHECKED)}
    return _NUMBER_RE.sub(sub, sentence)


def _plain_numbers(sentence: str, known: set, default: str, own: dict, places: dict, kinds=()) -> str:
    """The sentence with nothing behind its numbers that belongs to one of them alone: no "(not checked yet)", no named
    place and no remark but one that names a resource of KINDS. OWN and PLACES hold what the stand-ins mean."""
    for _ in range(2):  # "PR 1 in backend (not checked yet)", "PR 1 (not checked yet) in backend"
        sentence = _set_apart(_placed(sentence, known, default, own, places), own, places)
    return _without_asides(sentence, known, default, own, places, kinds)


def _excused(subjects: list, clause: str, mentions: list, apart: dict) -> dict:
    """The stand-ins among APART whose "(not checked yet)" excuses this claim. The note behind one number of a list is
    for that number, the one behind the last number for the whole list: then all of them are in the result."""
    here = {n for n in apart if n in clause}  # "both are merged" in the next sentence has no excuse
    if not here:
        return {}
    named = [x for x in subjects if x["ids"]]
    if not named:  # "CI is green on PR 1 (not checked yet)", but not "PR 2 (not checked yet) is next, and CI is green"
        at = [x for x in subjects if "start" in x]
        named = [x for x in mentions if x["ids"] and at and not re.search(r"[,;]|\b(?:and|but|so|while)\b", clause[
            min(x["end"], at[0]["end"]):max(x["start"], at[0]["start"])])]
    ids = [n for x in named for n in x["ids"]]
    return {n: (None, apart.get(n, n)) for n in ids if n in here or ids[-1] in here}


def _without_notes(sentence: str, known: set, own: dict, stated: bool = False) -> str:
    """The sentence without the notes behind its numbers. A number whose note names a repository ("PR 1 (backend)") gets
    a stand-in, which `own` holds for (repository, number). So the number keeps its repository in the sentences that
    follow, and one number in two repositories stays two. Behind the last number of a list a note counts for the whole
    list. A note stays when it tells a time that the sentence needs, "PR 1 (last week) was open". One that tells a state
    of a pull request elsewhere, "PR 1 (backend, merged)", stays when STATED."""
    found, out, shared = list(_NUMBER_RE.finditer(sentence)), [], ""
    if not found:
        return sentence
    was = re.search(r"\b(?:was|were|had\s+been)\b", sentence, re.I)
    for i, m in reversed(list(enumerate(found))):
        (lead, number, place, note), rest = m.groups(), sentence[
            m.end():found[i + 1].start() if i + 1 < len(found) else None]
        joined = i + 1 < len(found) and _BETWEEN_RE.fullmatch(rest)
        if place:
            repo = shared = ""  # the text names the repository itself
        elif note:
            repo = _note_repo(number, note, known)
            shared = "" if joined else repo
        else:
            repo = shared = shared if joined else ""
        if repo and int(number) < _STAND_IN:
            number = own.setdefault((repo, number), str(_STAND_IN + len(own)))
        told = note and (was and _PAST_RE.search(note) or stated and repo not in ("", _SOMEWHERE) and (
            _state_beside(note, known) != ""))
        out.append(lead + number + place + (f" ({note})" if told else "") + rest)
    return sentence[:found[0].start()] + "".join(reversed(out))


def _by_repository(sub: dict, mentions: list, stands: dict) -> list:
    """A claim about stand-ins as one claim for each repository: (repository, resource, mentions). The repository is
    empty for the other numbers. Those that "(not checked yet)" excuses have None and are left out."""
    def part(x: dict, name) -> dict:
        return {**x, "ids": [stands.get(n, ("", n))[1] for n in x["ids"] if stands.get(n, ("",))[0] == name]}

    ids = [n for x in ([sub] if sub["ids"] else mentions) for n in x["ids"]]
    names = dict.fromkeys(stands.get(n, ("",))[0] for n in ids) or [""]
    return [(name, part(sub, name), [y for x in mentions for y in [part(x, name)] if y["ids"] or not x["ids"]])
            for name in names if name is not None]


def _norm_id(kind: str, rid: str) -> str:
    return rid[1:] if kind in ("release", "tag") and re.match(r"v\d", rid) else rid


def _ci_supports(f: dict, state: str, want: bool, clause: str) -> str | None:
    total = f.get("total")
    if total is None:
        return "the check runs that were read are incomplete"
    clause = re.sub(r"\b(?:" + "|".join(_NUMBER_WORDS) + r")\b", lambda m: _NUMBER_WORDS[m.group(0).lower()], clause,
                    flags=re.I)
    clause = re.sub(rf"\b(?:PRs?|pull\s+requests?|issues?|deployment)\s*{_NUMS}|\brun\s+#?\d{{3,}}|"
                    rf"#\d+", " X ", clause,
                    flags=re.I)  # a pull request's number is not a count
    passed, failed, pending = f["passed"], f["failed"], f["pending"]
    said = f"the last read has {passed} of {total} passed, {failed} failed, {pending} not finished"
    count = {"passed": passed, "failed": failed, "pending": pending}[state]
    words = {"passed": "green|passing|passed|successful|succeeded", "failed": "red|failing|failed|broken",
             "pending": "pending|running|queued"}[state]
    noun = r"(?:(?:check|workflow|CI)\s+runs|checks|jobs|workflows|runs)"
    fill = r"(?:(?:the|of|these|those|its|our|your|other|single|\d+|CI|status|GitHub|required)\s+)*"
    of = re.search(rf"\b(\d+)\s*(?:out\s+)?of\s+(?:the\s+|all\s+)?(\d+)\b"
                   rf"|\b(\d+)\s*/\s*(\d+)\s+(?:(?:CI|status|GitHub|required)\s+)*(?:{words}|{noun})\b"
                   rf"|(?:\b(?:{words}|{noun}|is|are)|[:(])\s*(\d+)\s*/\s*(\d+)(?!\s*/)\b", clause, re.I)
    if of and want:
        a, b = [int(x) for x in of.groups() if x]
        return None if (count, total) == (a, b) else said
    direct = re.search(rf"\b(\d+)\s+(?:(?:have|has|are|is|still|"
                       rf"of\s+them)\s+)*(?:{words})\b(?!\s+(?:\w+\s+)?{noun}\b)",
                       clause, re.I)
    listed = re.search(rf"\b(\d+)\s+(?:(?:{words}|CI|status|GitHub|required)\s+)*{noun}\b", clause, re.I)
    if state == "passed":
        ok = passed == total
        if not want and re.search(rf"\b(?:no|none\s+of|neither(?:\s+of)?|not\s+(?:one|a\s+single|"
                                  rf"1))\s+{fill}(?:{noun}|check|job)\b", clause, re.I):
            return said if passed else None  # "none of the checks passed" is more than "not all passed"
        if want and any(n and int(n.group(1)) != total for n in (direct, listed)):
            ok = False
    else:
        ok = count > 0
        if want and direct:
            ok = int(direct.group(1)) == count and not (listed and int(listed.group(1)) != total)
        elif want and listed:
            ok = int(listed.group(1)) == count
        elif want and re.search(rf"\b(?:all|every|both|each)\s+(?:{fill}(?:{noun}|check|job)\b|"
                                rf"(?:{words})\b)", clause, re.I):
            ok = count == total
        if state == "failed" and not want and pending:
            return said  # a check that is still running may yet fail
    return None if ok == want else said


def check_live_claims(text: str, st: dict, cwd: str) -> list:
    """The claims no read supports: (clause, reason). Empty when every claim is supported."""
    facts = []
    for ent in (st.get("live_facts") or {}).values():
        try:
            fresh = {k: v[0] for k, v in ent["fields"].items() if is_fresh(v[1])}
            if fresh:
                facts.append({**ent, "fields": fresh})
        except (KeyError, TypeError, IndexError, AttributeError):
            continue  # not written by this version: not a read
    default = (origin_repo(cwd) or "") if re.search(r"\d", text) else ""
    known = {n for full in [default, *(f["repo"] for f in facts)] for n in (full, full.rsplit("/", 1)[-1]) if n}
    said = list(_sentences(_clean_reply(text, known)))
    own: dict = {}
    places: dict = {}
    told = {_STATE_WORDS[w.lower()][0] for sentence in said for w in STATE_RE.findall(sentence)}
    kinds = {kind for kind, states in _KIND_STATES.items() if states & told and kind not in ("pr", "issue")}
    said = [_plain_numbers(sentence, known, default, own, places, kinds) for sentence in said]
    bare = [_without_asides(sentence, known, default, own, places) for sentence in said]
    noted = bare != said or any(m.group(4) for sentence in said for m in _NUMBER_RE.finditer(sentence))

    def shared(clause: str) -> str:
        return _shared(clause, own, places)

    readings = [_claims_of(said, noted=noted, shared=shared)]
    default = default or (origin_repo(cwd) or "" if readings[0] else "")
    if noted:  # A reply with notes is read again without them, and both must hold. So a note never takes a block away.
        bare, stated = ([_without_notes(sentence, known, own, x) for sentence in bare] for x in (False, True))
        readings += [_claims_of(x, shared=shared) for x in ([bare] if bare == stated else [bare, stated])]
    apart = {stand: number for (repo, number), stand in own.items() if repo and repo.startswith(_UNCHECKED)}
    stands = {stand: (repo.replace(_UNCHECKED, "").strip() if repo else repo, number)
              for (repo, number), stand in own.items()}
    twice = {stand for (repo, _), stand in own.items() if repo and repo.endswith(_TWICE)}
    read = sorted({f["repo"] for f in facts}, key=lambda x: x != default) or [default]
    full = {x.rsplit("/", 1)[-1]: x for x in (*read, default)}

    def one_name(x: tuple) -> tuple:
        """(repository, number) with the repository's full name: the same for "PR 1", "PR 1 here" and "kit#1"."""
        repo, number = stands.get(x[1], x)
        repo = (repo or default or read[0]).lower()
        return full.get(repo, repo), number

    bad, hints = [], {}
    for claims in readings:
        before = {why for _, why in bad}
        for subjects, state, want, clause, mentions in claims:
            if id(mentions) not in hints:
                hints[id(mentions)] = _repo_hint(clause, mentions, known)
            which = {**stands, **_excused(subjects, clause, mentions, apart)}
            shown = re.sub(r"\d{12,}", lambda m: which.get(m.group(0), ("", m.group(0)))[1] + places.get(
                m.group(0), ""), clause)
            shown = re.sub(r"\s+", " ", shown).strip(" ,;:.")[:120]
            for sub in subjects:
                tool = sub.get("tool")
                if tool and not {tool, tool.partition(".")[0], tool.replace(" ", "-")} & known:
                    continue
                for name, one, near in _by_repository(sub, mentions, which):
                    beside = [stands[n][0] for n in sub.get("beside", ()) if n in places]
                    if name and not sub["ids"] and not any(n in clause and which.get(n, ("",))[0] == name
                                                           for x in mentions for n in x["ids"]):
                        beside, name = [name], ""  # "PR 1 in backend is merged. CI is green [for example-kit]."
                    repo = (name or sub.get("repo") or hints[id(mentions)] or (beside or [default])[0]).lower()
                    if default and repo == default.rsplit("/", 1)[-1]:
                        repo = default  # the folder's own repository, not a fork with the same name
                    if sub.get("size") and _too_short(sub["size"], one_name, twice):
                        one["short"] = True
                    whys = [_claim_problem(one, state, want, clause, near, x, facts) for x in (
                        read if repo == _SOMEWHERE else [repo])]
                    why = whys[0] if all(whys) else any(whys) and (
                        "its note does not say plainly which repository is meant, and the claim does not hold in "
                        "each one that was read; write its name, as in \"PR 2 in backend\"")
                    if why and why not in before and (shown, why) not in bad:
                        bad.append((shown, why))
    return bad


def _claim_problem(sub: dict, state: str, want: bool, clause: str, mentions: list, repo: str, facts: list):
    """None when a read supports the claim, else why not."""
    if want is None:
        return "it is not clear what the \"not\" belongs to; say the state in a plain sentence"
    pool = [f for f in facts if not repo or f["repo"] == repo or f["repo"].rsplit("/", 1)[-1] == repo]
    if not pool:
        return f"nothing was read from {repo or 'GitHub'} in this session" if repo or not facts else "nothing was read"
    if len({f["repo"] for f in pool}) > 1:
        return "more than one repository was read; name the repository"

    if sub.get("short"):
        return "the list names fewer than the words before it say; name each one"
    one_only = "a read shows one {}, not all of them; name each one"

    def pick(kind, ids, many=sub.get("many")):
        got = [f for f in pool if f["kind"] == kind]
        if not ids and many and kind in ("pr", "issue", "release", "repo", "branch", "tag", "deployment"):
            return None, one_only.format(_KIND_NAME[kind])
        if not ids:
            if len(got) > 1:
                return None, f"more than one {_KIND_NAME[kind]} was read; name the one you mean"
            return got, None if got else f"no read of a {_KIND_NAME[kind]}"
        out = []
        for rid in ids:
            hit = [f for f in got if _norm_id(kind, f["id"]) == _norm_id(kind, rid)]
            if not hit:
                return None, f"no read of {_KIND_NAME[kind]} {rid}"
            out.append(hit[0])
        return out, None

    def value(entries, field):
        for e in entries:
            v = e["fields"].get(field)
            if v is None:
                return f"{_KIND_NAME[e['kind']]} {e['id'] or e['repo']} was read without the field this needs"
            if v != want:
                return f"the last read of {_KIND_NAME[e['kind']]} {e['id'] or e['repo']} says otherwise"
        return None

    kind, ids = sub["kind"], sub["ids"]
    if state in ("passed", "failed", "pending") and kind in ("pr", "ci", "branch"):
        return _ci_problem(sub, state, want, clause, mentions, pool, pick)
    if kind == "run":
        got, why = pick("run", ids)
        return why or next((w for w in (_ci_supports(e["fields"], state, want, "") if "total" in e["fields"] else
                                        "the run was read without its status and conclusion" for e in got) if w), None)
    if kind == "branch" and state == "merged":  # a branch is merged when its pull request is
        if not ids and sub.get("many"):
            return one_only.format("branch")
        got = [f for f in pool if f["kind"] == "pr" and (not ids or f["fields"].get("head_ref") == ids[0])]
        if len(got) != 1:
            return ("no read of the pull request for that branch" if not got
                    else "more than one pull request was read; name the one you mean")
        return value(got, "merged")
    if kind == "tag" and state == "published":
        kind = "release"  # a tag proves nothing about a published release
    if state == "renamed":
        return "a read shows the current name only, not that it changed"
    if state == "draft" and kind == "release":
        state, want = "published", not want
    if kind == "pr" and state == "open" and sub.get("hash") and pick("issue", ids)[0]:
        kind = "issue"  # "#12" can be either; the read says which
    got, why = pick(kind, ids)
    if why:
        return why
    if state == "base_main":
        for e in got:
            if e["fields"].get("base_ref") not in ("main", "master"):
                return f"pull request {e['id']} was read without its base branch, or its base is not main"
        return None
    return value(got, state)


_KIND_NAME = {"repo": "repository", "pr": "pull request", "issue": "issue", "branch": "branch", "tag": "tag",
              "release": "release", "ci": "commit's check runs", "run": "workflow run", "deployment": "deployment"}


def _ci_problem(sub: dict, state: str, want: bool, clause: str, mentions: list, pool: list, pick):
    """CI claims need the check runs of the current head: of the pull request or branch named, else of the only one
    that was read. Check runs of an older commit prove nothing about the current one."""
    def current(name):
        """The check runs read by branch name, unless a read of the branch shows or allows a newer commit."""
        ci = next((f for f in pool if f["kind"] == "ci" and f["id"] == name), None)
        branch = next((f for f in pool if f["kind"] == "branch" and f["id"] == name), None)
        if ci and branch:
            if ci["fields"].get("head"):
                return ci if ci["fields"]["head"] == branch["fields"].get("head") else None
            return ci if pool.index(ci) > pool.index(branch) else None
        return ci

    where = [m for m in mentions if m["kind"] in ("pr", "branch")]
    targets = [sub] if sub["kind"] in ("pr", "branch") else [  # "all branches" only as in "on all branches"
        m for m in where if not m.get("plain") or m in _run_of(where, clause)[1:] or re.search(
            r"\b(?:on|for|of|in|across)\s+(?:\w+\s+){0,3}$", clause[:m["start"]].rstrip() + " ", re.I)]
    if targets:
        entries = []
        for t in targets:
            if t["kind"] == "branch" and t["ids"]:
                named = current(t["ids"][0])
                if named:
                    entries.append(named)
                    continue
            got, why = pick(t["kind"], t["ids"], t.get("many"))
            if why:
                return why + ", so its current commit is unknown"
            entries += got
    else:
        # commits/NAME/check-runs also accepts a tag, so NAME counts only when it is known to be a branch.
        branches = {f["id"] for f in pool if f["kind"] == "branch"}
        named = {f["id"] for f in pool if f["kind"] == "ci" and f["id"] in branches | {"main", "master"}
                 and current(f["id"])}
        entries = [f for f in pool if f["kind"] == "pr" or f["kind"] == "branch" and f["id"] not in named
                   or f["kind"] == "ci" and f["id"] in named]
        if len(entries) != 1:
            return ("no pull request or branch was read, so the current commit is unknown" if not entries
                    else "more than one pull request or branch was read; name the one you mean")
    for e in entries:
        ci = e
        if e["kind"] != "ci":
            head = e["fields"].get("head")
            if not head:
                return f"{_KIND_NAME[e['kind']]} {e['id']} was read without its head commit"
            later = [f for f in pool[pool.index(e) + 1:] if e["kind"] == "pr" and f["kind"] == "branch"
                     and f["id"] == e["fields"].get("head_ref") and f["fields"].get("head") != head]
            if later:
                return f"a later read of branch {later[0]['id']} shows another commit than pull request {e['id']}"
            ci = next((f for f in reversed(pool) if f["kind"] == "ci" and _SHA_RE.fullmatch(f["id"])
                       and head.startswith(f["id"])), None)
            if ci is None:
                return f"no read of the check runs for the current commit {head[:7]}"
        why = _ci_supports(ci["fields"], state, want, clause)
        if why:
            return why
    return None


# ---------------------------------------------------------------------------- repository identity (optimization 3)

def _git_dir(cwd: str):
    p = Path(cwd).resolve()
    for d in [p] + list(p.parents):
        g = d / ".git"
        if g.is_dir():
            return g
        if g.is_file():
            try:
                m = re.match(r"gitdir:\s*(.+)", g.read_text(encoding="utf-8").strip())
            except OSError:
                return None
            if m:
                gd = Path(m.group(1))
                return gd if gd.is_absolute() else (d / gd).resolve()
            return None
    return None


def get_git_head(cwd: str) -> str | None:
    """HEAD's commit id (12 hex), read from .git files: no subprocess on the hot path. Falls back to git."""
    if not cwd:
        return None
    try:
        gd = _git_dir(cwd)
        if gd is None:
            return None
        head = (gd / "HEAD").read_text(encoding="utf-8").strip()
        if re.fullmatch(r"[0-9a-f]{40,64}", head):
            return head[:12]
        m = re.fullmatch(r"ref:\s*(\S+)", head)
        if m:
            ref = m.group(1)
            common = gd
            cd = gd / "commondir"
            if cd.is_file():
                c = Path(cd.read_text(encoding="utf-8").strip())
                common = c if c.is_absolute() else (gd / c).resolve()
            for base in (gd, common):
                rp = base / ref
                if rp.is_file():
                    v = rp.read_text(encoding="utf-8").strip()
                    if re.fullmatch(r"[0-9a-f]{40,64}", v):
                        return v[:12]
            pr = common / "packed-refs"
            if pr.is_file():
                for line in pr.read_text(encoding="utf-8").splitlines():
                    parts = line.split()
                    if len(parts) == 2 and parts[1] == ref and re.fullmatch(r"[0-9a-f]{40,64}", parts[0]):
                        return parts[0][:12]
            if not (gd / "reftable").exists():
                return None  # unborn branch
    except OSError as e:
        diag("GIT_UNAVAILABLE", f"reading .git: {e}")
    try:
        r = subprocess.run(["git", "rev-parse", "--short=12", "HEAD"], cwd=cwd, capture_output=True, text=True,
                           timeout=3)
        if r.returncode == 0:
            return r.stdout.strip()
    except (OSError, subprocess.SubprocessError) as e:
        diag("GIT_UNAVAILABLE", f"git rev-parse: {e}")
    return None


def bundled_validator() -> tuple | None:
    """The canonical validator shipped with this plugin, and its identity (version + SHA-256 prefix)."""
    p = Path(__file__).resolve().parent.parent / "validator" / "rk_validate.py"
    try:
        data = p.read_bytes()
    except OSError:
        return None
    m = re.search(rb'^VALIDATOR_VERSION = "([^"]+)"', data, re.M)
    return p, f"{m.group(1).decode() if m else '?'}:{hashlib.sha256(data).hexdigest()[:16]}"


@functools.lru_cache(maxsize=1)
def question_rules():
    """The validator beside this hook as a module: it holds the one rule for question ids (REG-066)."""
    return load_part("rk_validate", Path(__file__).resolve().parent.parent / "validator")


# ------------------------------------------------------------------------------------------------ workstream scope

def explicit_workstream_scope(cwd: str) -> str | None:
    env_scope = os.environ.get("RK_WORKSTREAM_SCOPE", "").strip().lower()
    if env_scope:
        return env_scope
    if cwd:
        for rel in (".rk_scope", "records/evidence/SCOPE"):
            p = Path(cwd) / rel
            if p.is_file():
                try:
                    lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
                except OSError:
                    continue
                for line in lines:
                    s = line.strip()
                    if not s or s.startswith("#"):
                        continue
                    # Only bind workstream scope on explicit workstream:<slug> or bare slug in .rk_scope
                    m = re.match(r"^workstream\s*:\s*([a-z0-9][a-z0-9_-]{1,63})$", s, re.I)
                    if m:
                        return m.group(1).lower()
                    if rel == ".rk_scope":
                        m2 = re.match(r"^([a-z0-9][a-z0-9_-]{1,63})$", s, re.I)
                        if m2:
                            return m2.group(1).lower()
    return None


def resolve_workstream_scope(cwd: str, st: dict, shell: str | None = None) -> str | None:
    """The workstream that this agent is bound to. A scope file in the folder SHELL comes before the one in CWD."""
    role = os.environ.get("RK_SCOPE_ROLE", "").strip().lower()
    if role in ("coordinator", "records"):
        return None
    exp = shell and explicit_workstream_scope(shell) or explicit_workstream_scope(cwd)
    if exp:
        return exp
    if st.get("is_sweeper"):
        return None
    return st.get("workstream_scope")


DONE_ITEM_RE = re.compile(r"^-\s+(?:\*\*|`)?([A-Z][A-Z0-9]*(?:-[A-Z][A-Z0-9]*)*-\d+)(?:\*\*|`)?\s*[:\u2014-]\s*(.*)$")
ALIASES_RE = re.compile(r"\[aliases?:\s*([^\]]+)\]", re.I)


def _parse_done_items_from_file(state_md: Path, origin: str) -> list:
    """Items listed under a `## DONE` heading of one STATE.md (RK-037).

    Each item is {"id": <structured item ID or None>, "aliases": [...], "origin": <"shared" or workstream slug>}.
    The structured ID (for example `ST-04`) is the item's identity; aliases are natural-language hints only."""
    items = []
    if not state_md.is_file():
        return items
    try:
        in_done = False
        for line in state_md.read_text(encoding="utf-8", errors="replace").splitlines():
            s = line.strip()
            if s.startswith("## "):
                in_done = "done" in s.lower()
                continue
            if not (in_done and s.startswith("- ")):
                continue
            m_id = DONE_ITEM_RE.match(s)
            aliases = []
            m = ALIASES_RE.search(s)
            if m:
                aliases = [a.strip() for a in m.group(1).split(",") if len(a.strip()) >= 4]
            if m_id or aliases:
                items.append({"id": m_id.group(1) if m_id else None, "aliases": aliases, "origin": origin})
    except OSError as e:
        diag("STATE_UNAVAILABLE", f"reading {state_md}: {e}")
    return items


def load_done_items(cwd: str) -> list:
    """Every DONE item in records/STATE.md ("shared") and in each records/workstreams/<slug>/STATE.md."""
    if not cwd:
        return []
    base = Path(cwd) / "records"
    items = _parse_done_items_from_file(base / "STATE.md", "shared")
    ws_root = base / "workstreams"
    if ws_root.is_dir():
        for child in sorted(ws_root.iterdir()):
            if child.is_dir():
                items.extend(_parse_done_items_from_file(child / "STATE.md", child.name.lower()))
    return items


def load_done_aliases(cwd: str, scope: str | None = None) -> list:
    """Aliases of the DONE items in scope: shared records plus the bound workstream, or every workstream when
    unbound. Kept for callers of the 1.0.2 interface; the reply gate uses match_done_items()."""
    out, seen = [], set()
    for it in load_done_items(cwd):
        if scope and it["origin"] not in ("shared", scope):
            continue
        for a in it["aliases"]:
            if a.lower() not in seen:
                seen.add(a.lower())
                out.append(a)
    return out


def _mentions(text: str, needle: str) -> bool:
    return re.search(r"(?<![A-Za-z0-9])" + re.escape(needle) + r"(?![A-Za-z0-9])", text, re.I) is not None


def match_done_items(text: str, cwd: str, scope: str | None) -> tuple:
    """Resolve a reply against DONE items (RK-037). Returns (blocking, advisory), lists of (label, reason).

    Blocking: the reply names a DONE item by its structured ID (in scope: shared records plus the bound workstream,
    or any workstream when unbound, because IDs carry the workstream prefix); or it uses an alias that resolves to
    exactly one DONE item with an ID, in the bound workstream or in shared records (an unbound thread only blocks
    on shared items). Advisory: every other alias match - an item without a structured ID, an alias that several
    items or workstreams share, or an unbound thread using one workstream's wording. Advisory matches never block."""
    items = load_done_items(cwd)
    blocking, advisory = [], []
    in_scope = [it for it in items if scope is None or it["origin"] in ("shared", scope)]
    for it in in_scope:
        if it["id"] and re.search(r"(?<![A-Za-z0-9-])" + re.escape(it["id"]) + r"(?![A-Za-z0-9-]|-\d)", text):
            blocking.append((it["id"], f"{it['id']} ({it['origin']})"))
    named = {b[0] for b in blocking}
    for it in in_scope:
        if it["id"] in named:
            continue
        for a in it["aliases"]:
            if not _mentions(text, a):
                continue
            owners = [o for o in items if any(x.lower() == a.lower() for x in o["aliases"])]
            label = it["id"] or a
            if it["id"] and len(owners) == 1 and (scope or it["origin"] == "shared"):
                blocking.append((label, f"'{a}' = {it['id']} ({it['origin']})"))
            else:
                why = ("no structured item ID" if not it["id"] else
                       "shared by " + ", ".join(sorted({f"{o['id'] or '?'} ({o['origin']})" for o in owners}))
                       if len(owners) > 1 else "the thread is not bound to that workstream")
                advisory.append((label, f"'{a}' may refer to a DONE item ({why})"))
            break
    return blocking, advisory


# ------------------------------------------------------------------------------------------- recovery (RK-031)

# What is not one record with a name -> how Claude and the owner read it.
RECORDS_SPOKEN = {"thread:": "the Standing Records Thread", "records:any": "records/"}
SAME_EVENT_S = 60          # an event that comes again within this time is the same one
COMPACTION_MAX_S = 900     # one that began longer ago is not the one that ends now (the longest of 145: 579 seconds)


def required_records(cwd: str, scope: str | None) -> list:
    """The records that must be re-read after compaction: those of the workstream SCOPE, or the shared ones."""
    if not rk_enabled(cwd):
        return []
    if not has_records_dir(cwd):
        return ["thread:"]  # a Coordinator without a repository re-reads the Standing Records Thread instead
    if scope:
        cands = [f"records/workstreams/{scope}/STATE.md", f"records/workstreams/{scope}/REGRESSIONS.md"]
    else:
        cands = ["records/STATE.md", "records/REGISTRY.md", "records/REGRESSIONS.md"]
    have = [c for c in cands if os.path.isfile(os.path.join(cwd, c))]
    # a folder that only has the name holds nothing that could ever be read again (REG-074)
    return have or ["records:any"] * any(record_files(cwd))


def begin_recovery(st: dict, cwd: str, scope: str | None, why: str = "") -> None:
    """A compaction took everything away: each skill and each record has to come back. WHY says more about it."""
    st["compacted"] = True
    st["compaction_announced"] = False
    st["needs_reload"] = sorted(set(st.get("active_skills", [])))
    st["records_required"] = required_records(cwd, scope)
    st["records_reread"] = []
    st["records_root"] = cwd
    st["recovery_why"] = why
    st["refused"] = st["lost_sent"] = False
    st["shell_folder"] = None
    st["last_check_utc"] = None
    st["last_thread_read_utc"] = None
    st["live_facts"] = {}  # REG-055: a read from before compaction is no longer remembered
    maybe_finish_recovery(st)


def outstanding(st: dict) -> tuple:
    """(the skills to reload, the records to re-read) of an open recovery."""
    if not st.get("compacted"):
        return [], []
    done = st.get("records_reread") or []
    return list(st.get("needs_reload") or []), [r for r in st.get("records_required") or [] if r not in done]


def waiting(session_id: str, agent_id: str, home: str, cwd: str) -> bool:
    """Whether a recovery of this agent is open. A look at its state without the lock, which leaves no trace."""
    try:
        outcome, data, _ = read_state(state_path(session_id, agent_id))
    except StateError:
        return False
    if outcome == "corrupt":
        return bool(required_records(home, resolve_workstream_scope(home, {}, cwd)))
    return any(outstanding(data or {}))


def recovery_obligations(st: dict, announce: bool = False, cwd: str = "") -> list:
    """Open recovery steps for this (session, agent). Whatever may change something waits for the skill reload and the
    records re-read; owner messages also wait for the compaction notice (announce=True; REG-031, REG-046, REG-059).
    With CWD, the folder of the shell, it says where the records are when they are elsewhere (REG-074)."""
    out = []
    if announce and not st.get("compaction_announced", True):
        # at the end of a turn the hook sees nothing but the last message of it
        where = "" if owner_messages_are_tool_calls() else " of your final reply"
        out.append(f"say in one line{where} that the context was compacted")
    skills, records = outstanding(st)
    if skills:
        out.append("reload skills [" + ", ".join(skills) + "]")
    if records:
        root = st.get("records_root") or cwd
        where = f" (in {root})" if cwd and os.path.realpath(root) != os.path.realpath(cwd) else ""
        out.append("re-read " + ", ".join(RECORDS_SPOKEN.get(r, r) for r in records) + where)
    return out


def last_step(st: dict) -> str:
    """What is left when everything is loaded and read again, with a space in front of it. Where the owner reads the
    final reply, that one needs the answer too: in live sessions it stood above the first call and nowhere else."""
    more = "" if owner_messages_are_tool_calls() else ", and repeat there what you have already answered"
    return "".join(f" One thing is left: {step}{more}." for step in recovery_obligations(st, announce=True))


def because(st: dict) -> str:
    """Why a recovery asks for everything, with a space behind it, or nothing."""
    return f"{st['recovery_why']} ".lstrip()


def maybe_finish_recovery(st: dict) -> None:
    if st.get("compacted") and not any(outstanding(st)):
        st["compacted"] = False
        if st.get("state_recovered") == "corrupt":
            st["state_recovered"] = "recovered"


def records_wanted(st: dict, cwd: str) -> dict:
    """{a record that is still to be re-read: its file}. Where any record will do, that is each one there is."""
    root, names = st.get("records_root") or cwd, outstanding(st)[1]
    if "records:any" in names:
        names = record_files(root)
    return {name: os.path.join(root, name) for name in names if name != "thread:"}


def satisfy_records(st: dict, names) -> None:
    """NAMES, some of records_wanted(), were read again."""
    for name in names:
        name = name if name in (st.get("records_required") or []) else "records:any"
        if name not in st.setdefault("records_reread", []):
            st["records_reread"].append(name)


def same_file(one: str, other: str) -> bool:
    try:
        return os.path.samefile(one, other)
    except (OSError, ValueError):  # ValueError: a name that no file can have
        return False


def within(ts: str | None, seconds: float) -> bool:
    """Whether TS is at most SECONDS away from now."""
    then = parse_iso(ts)
    return bool(then) and abs((utc_now() - then).total_seconds()) <= seconds


def end_compaction(st: dict, cwd: str, scope: str | None, session_id: str, agent_id: str) -> None:
    """REG-071: SessionStart (source compact) comes at the end of a compaction, PreCompact at its beginning. What was
    loaded or read in between is still there afterwards, so the recovery goes on where it is. When the hook did not see
    the compaction begin, or a long time ago, it cannot tell what is still there, and everything counts as gone."""
    if within(st.get("compaction_ended_utc"), SAME_EVENT_S):
        return
    seen = within(st.get("compaction_began_utc"), COMPACTION_MAX_S)
    st["compaction_began_utc"], st["compaction_ended_utc"] = None, utc_iso()
    if not seen:
        begin_recovery(st, cwd, scope, f"rk-guard did not see a compaction begin in the last {COMPACTION_MAX_S // 60} "
                                       "minutes (the PreCompact hook did not run, could not save, or ran before "
                                       "that), so it asks for everything again.")
        log_audit({"action": "RECOVERY_REOPENED", "session_id": session_id, "agent_id": agent_id,
                   "records_required": st["records_required"]})


# ---- what an open recovery lets through (REG-059)

def lost_message(st: dict) -> str:
    """The message that tells the owner what cannot be restored, or "" when rk_recovery.py cannot be used."""
    skills, records = outstanding(st)
    try:
        return recovery_rules().lost_text(skills, [RECORDS_SPOKEN.get(r, r) for r in records])
    except Exception:  # noqa: BLE001 - the refusal itself says which file is missing
        return ""


def says_what_is_lost(text: str, st: dict) -> bool:
    """Whether TEXT is that message, for everything that is outstanding or for a part of it."""
    due = outstanding(st)
    try:
        named = recovery_rules().lost_names(text.strip()) if any(due) else ()
    except Exception:  # noqa: BLE001 - see lost_message()
        return False
    return any(named) and set(named[0]) <= set(due[0]) and set(named[1]) <= {RECORDS_SPOKEN.get(r, r) for r in due[1]}


def way_out(st: dict, agent_id: str) -> str:
    """What an agent can do when its recovery cannot be finished, with a space in front of it."""
    if st.get("lost_sent"):
        return " You have already told the owner what you cannot restore. Wait for their answer."
    if agent_id != "main":
        return " If one of these cannot be loaded or read, stop here and say so in your final report."
    ready = lost_message(st)
    return (" If one of these cannot be loaded or read, send the owner this message as it is, with only the names that "
            f"are missing: {ready}") * bool(ready)


def hold_back(code: str, msg: str, st: dict, mode: str, ev_meta: dict, message: bool = False) -> int:
    """Refuses a call of an agent whose recovery is open. When it was refused before, or tries to write to the owner
    (MESSAGE), it also gets to know what it can do when the recovery cannot be finished."""
    agent_id = ev_meta["agent_id"]
    if st.get("lost_sent") or st.get("refused") or message and agent_id == "main":
        msg += way_out(st, agent_id)
    rc = block_or_observe(mode, code, msg, ev_meta, st=st)
    if rc:
        st["refused"] = True
    return rc


def may_change(tool: str, ti: dict, cwd: str, home: str, read) -> str:
    """What a call may change, in a few words, or "" when it only reads. What cannot be checked may change something."""
    if tool in ("Read", "Skill"):  # these two finish a recovery, also when a part of the hook is missing
        return ""
    try:
        rules = recovery_rules()  # needed for a Bash call too: it says whether the call has shown a record
        if tool == "Bash":
            why = read(str(ti.get("command") or ""), cwd).reads(home)
            return why and f"Bash ({why})"
        return rules.held(tool, ti, env_tool_set("RK_THREAD_READ_TOOLS") | env_tool_set("RK_RECOVERY_READ_TOOLS"))
    except Exception as e:  # noqa: BLE001 - whatever went wrong, the call was not checked
        return f"{tool}, which rk-guard could not check: {PARTS_NEEDED} {what_failed(e)}"


def check_recovery(tool: str, ti: dict, cwd: str, home: str, st: dict, mode: str, ev_meta: dict, main_waits: bool,
                   read) -> int:
    """Gate 1 (RK-031, REG-059): from a compaction until the skills are reloaded and the records re-read, only calls
    that read go on, also in the other agents of the session (MAIN_WAITS). Messages and cards of the agent itself have
    their own rules (gates 2 and 3)."""
    due = recovery_obligations(st, cwd=cwd)
    if not (due or main_waits) or mode == "off" or tool in REPORT_TOOLS and ev_meta["agent_id"] != "main":
        return 0
    what = may_change(tool, ti, cwd, home, read)
    if what and due and tool not in POST_MSG_TOOLS | DECISION_TOOLS:
        return hold_back("COMPACTION_RELOAD_LOCK",
                         f"Compaction occurred; recovery is incomplete: {'; '.join(due)}. {because(st)}Until then only "
                         f"calls that read may run, and this one may change something: {what}.", st, mode, ev_meta)
    if what and main_waits:
        return block_or_observe(
            mode, "MAIN_AGENT_RECOVERY_LOCK",
            "The main agent of this session is reading its records again after a compaction. Until it has, no agent "
            f"changes anything, and this call may change something: {what}. This is a short pause, not a refusal: run "
            "`sleep 30`, then send the same call again. Calls that read go on. If it still waits after a few tries, "
            "stop here and hand in what you have as your final report.", ev_meta)
    return 0


def report_recovery(event: str, due: tuple, st: dict, kept: bool, ev_meta: dict) -> None:
    """After the state is saved: logs what this event did for the recovery that had DUE outstanding, or says that it
    does not count because it could not be saved (REG-071)."""
    left = outstanding(st)
    skills, records = ([name for name in before if name not in after] for before, after in zip(due, left))
    names = ", ".join(skills + [RECORDS_SPOKEN.get(r, r) for r in records])
    if not names:
        return
    if event == "UserPromptSubmit":
        if kept:
            log_audit({"action": "RECOVERY_RELEASED", "skills": skills, "records": records, **ev_meta})
        tell(f"The owner ended the recovery. Go on without {names}. Where that matters, say that you work without it."
             if kept else
             "The owner wants to end the recovery, but this could not be saved. Ask them to write it again.")
    elif not kept:
        tell(f"This did not count for {names}, because the state of the session could not be saved. Load or read it "
             "again.")
    else:
        for name in skills:
            log_audit({"action": "SKILL_RELOADED", "skill": name, **ev_meta})
        for name in records:
            log_audit({"action": "RECORD_REREAD", "record": name, **ev_meta})
        if not any(left):
            log_audit({"action": "RECOVERY_COMPLETE", **ev_meta})
            tell("Everything is loaded and read again. The recovery is over, and nothing waits any more."
                 + last_step(st))


# ---------------------------------------------------------------------------------------------- gate primitives

def refuse(found: list, mode: str, ev_meta: dict, st: dict | None = None, incident: str = "") -> int:
    """The exit code for a call with the findings FOUND, each (code, text). Every one is counted, logged and said, so
    that one refusal names all there is to change (REG-068). A soft one (GATES) refuses the same INCIDENT twice; when no
    other is left the call passes, and they stay recorded as UNRESOLVED (RK-038)."""
    if mode == "observe":
        for code, msg in found:
            log_audit({"action": "OBSERVE_WOULD_BLOCK", "code": code, "msg": msg, **ev_meta})
    if mode in ("observe", "off") or not found:
        return 0
    blocks = {} if st is None else st.setdefault("soft_blocks", {})
    mark = hashlib.sha256(as_utf8(incident)).hexdigest()[:16]
    counted = [(f"{code}:{mark}", int(blocks.get(f"{code}:{mark}", 0)), code, msg, code not in GATES["soft"])
               for code, msg in found]
    if all(not hard and n >= MAX_SOFT_BLOCKS for _, n, _, _, hard in counted):
        unresolved = st.setdefault("unresolved_exceptions", [])
        for key, _, code, msg, _ in counted:
            blocks.pop(key, None)
            unresolved.append({"code": code, "incident": key, "utc": utc_iso(), "status": "UNRESOLVED"})
            log_audit({"action": "ESCAPE_HATCH_BYPASS", "code": code, "incident": key, "status": "UNRESOLVED",
                       "msg": msg, **ev_meta})
            print(f"RK_GUARD[{code}] bypassed after {MAX_SOFT_BLOCKS} blocks; recorded as UNRESOLVED ({key}).",
                  file=sys.stderr)
        del unresolved[:-20]
        return 0
    for key, n, code, msg, hard in counted:
        if not hard:
            blocks[key] = min(n + 1, MAX_SOFT_BLOCKS)  # it waits here for a finding that came later
        log_audit({"action": "BLOCKED", "code": code, "hard": hard, "msg": msg, **ev_meta})
    said = "\n".join(f"RK_GUARD[{code}]: {msg}" for _, _, code, msg, _ in counted)
    at_end = ev_meta["tool"] == "Stop"
    if at_end and not (st or {}).get("lost_sent"):  # else Claude waits for the owner's answer
        said += ("\nSettle this, then write your whole reply again, corrected: for the owner, what you write next "
                 "takes the place of this one.")
    print(said, file=sys.stderr)
    if at_end:
        # Claude Code takes exit code 2 for a missing script when stderr quotes "No such file" and stdout is blank
        print(json.dumps({"decision": "block", "reason": said}))
    return 2


def block_or_observe(mode: str, code: str, msg: str, ev_meta: dict, *, st: dict | None = None,
                     incident: str = "") -> int:
    """refuse() for a call with one finding."""
    return refuse([(code, msg)], mode, ev_meta, st, incident)


# --------------------------------------------------------------------------------------------------- handlers

def handle_precompact(ev: dict, st: dict, session_id: str, agent_id: str, cwd: str, home: str) -> int:
    scope = resolve_workstream_scope(home, st, cwd)
    begin_recovery(st, home, scope)
    st["compaction_began_utc"], st["compaction_ended_utc"] = utc_iso(), None
    log_audit({"action": "PRECOMPACT", "session_id": session_id, "agent_id": agent_id,
               "records_required": st["records_required"]})
    # Claude Code hands this to Claude with the task to write the summary, so it names what is due and nothing else
    summary = (f"[rk-guard PreCompact] State saved for agent={agent_id} scope={scope or 'unbound'}. "
               f"After the compaction: {'; '.join(recovery_obligations(st, announce=True, cwd=cwd))}.")
    summary += " Before that nothing may be changed, and no status stated." * any(outstanding(st))
    print(summary[:2800])
    return 0


def handle_session_start(ev: dict, st: dict, session_id: str, agent_id: str, cwd: str, home: str) -> int:
    prune_state_dir()
    source = str(ev.get("source", "") or "").strip().lower()
    scope = resolve_workstream_scope(home, st, cwd)
    if source == "compact":
        end_compaction(st, home, scope, session_id, agent_id)
    else:
        st["compaction_began_utc"] = st["compaction_ended_utc"] = None  # none is under way in a session that starts
    if st.get("state_recovered") == "corrupt" and not st.get("compacted"):
        begin_recovery(st, home, scope)
        st["compaction_announced"] = True
    due = recovery_obligations(st, announce=True, cwd=cwd)
    if any(outstanding(st)):
        todo = (f"{because(st)}Outstanding: {'; '.join(due)}. Until the skills are reloaded and the records "
                "re-read, only calls that read may run, in every agent of this session, and the only message to the "
                f"owner is the notice \"{NOTICE_EXAMPLE}\" When one of them cannot be loaded or read, ")
        todo += ("rk-guard gives you a message for the owner as soon as you write to them; their answer \"release "
                 "recovery\" ends the recovery." if agent_id == "main" else "stop and say so in your final report.")
    else:
        todo = f"What you loaded and read since it began is still there, so nothing is outstanding.{last_step(st)}"
    if source == "compact" or any(outstanding(st)):
        msg = f"Compaction occurred (agent={agent_id}, scope={scope or 'unbound'}). {todo} {reply_gate_status(home)}"
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": msg[:2800]}}))
        return 0

    # Fresh thread startup / resume boot pointer (BUG-4 fix, <=1 KB, zero lockout)
    host = detect_host()
    note = host_coverage_note(host)
    if note:
        diag("HOST_UNSUPPORTED" if host.startswith("unknown:") else "HOST_EXPERIMENTAL", note)
    if rk_enabled(home):
        if scope:
            boot_target = f"records/workstreams/{scope}/STATE.md and records/workstreams/{scope}/REGRESSIONS.md"
        elif has_records_dir(home):
            boot_target = "records/REGISTRY.md, records/REGRESSIONS.md, and records/WORK_LEDGER.csv"
        else:
            boot_target = "the Standing Records Thread / owning workstream threads (no local repo in Coordinator)"
        msg = (
            f"[rk-guard boot] Chat-memory & workstream records layer. {this_build(say=True)} {reply_gate_status(home)} "
            f"Before status claims, questions, or edits, check {boot_target} and cite SOURCE: records@<branch>:<sha>. "
            f"Records and chat posts are history: before stating the state of a repo, PR, release, deploy or CI, "
            f"read that system live in this session (REG-055)."
        )
        if note:
            msg = msg + " " + note
    else:
        msg = f"[rk-guard] {this_build(say=True)} {reply_gate_status(home)} {note}".strip()
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": msg[:1000]}}))
    return 0


def handle_prompt(ev: dict, st: dict) -> int:
    """The owner wrote. Their own words, and nothing else, can end a recovery that cannot be finished (REG-059). This
    event never returns 2: the host would take away what the owner wrote."""
    try:
        rules = recovery_rules()
        texts = rules.owner_texts(str(ev.get("prompt") or ""), owner_messages_are_tool_calls())
        released = rules.releases(texts)
    except Exception as e:  # noqa: BLE001 - the recovery stays open
        diag("PROMPT_NOT_READ", f"{PARTS_NEEDED} {what_failed(e)}")
        return 0
    if texts:
        st["lost_sent"] = False  # they answered, or asked something: they may get the message once more
    if released:
        skills, records = outstanding(st)
        st["needs_reload"] = []
        st["active_skills"] = [name for name in st["active_skills"] if name not in skills]
        st["records_required"] = [name for name in st["records_required"] if name not in records]
        st["compaction_announced"] = True  # the owner knows
        maybe_finish_recovery(st)
    return 0


def heard_merges(prompt: str) -> list | None:
    """What the owner says about merging in the prompt of a project (REG-084). None when it cannot be read. Elsewhere a
    prompt does not say who wrote it, so nothing in it counts."""
    if not owner_messages_are_tool_calls():
        return []
    try:
        return merge_rules().heard(prompt, utc_now())
    except Exception as e:  # noqa: BLE001 - no merge gets through then
        diag("PROMPT_NOT_READ", f"{PARTS_NEEDED} {what_failed(e)}")
        return None


def note_merges(st: dict, heard: list | None) -> tuple:
    """Keeps what the owner said about merging: (the new asks, those that are over now). What could not be read may have
    been a stop, so it ends them all."""
    if heard:
        st["merge_asks"], asked, back = merge_rules().noted(st["merge_asks"], heard, utc_now())
        return asked, back
    back = [ask for ask in st["merge_asks"] if ask["left"] and heard is None]
    for ask in back:
        ask["left"] = 0
    return [], back


def merge_calls(asks: list) -> str:
    """The plain calls that merge these pull requests, for a message (REG-084). A cloud session refuses `gh pr`, and gh has
    to be told how to merge when nobody can answer it."""
    return "; ".join("`gh api -X PUT repos/{repo}/pulls/{number}/merge -f merge_method=merge` (outside the cloud also `gh pr "
                     "merge {number} -R {repo} --merge`)".format(number=ask["number"], repo=ask["repo"] or "OWNER/NAME")
                     for ask in asks)


def report_merges(asked: list, back: list, kept: bool, ev_meta: dict) -> None:
    """After the state is saved: what the owner asked for or took back, for the log and for Claude."""
    if not kept and (asked or back):
        tell("The owner wrote about a merge, and that could not be saved. Merge nothing, and ask them to write it "
             "again.")
        return
    for action, asks in (("MERGE_ASKED", asked), ("MERGE_TAKEN_BACK", back)):
        for ask in asks:
            log_audit({"action": action, "number": ask["number"], "repo": ask["repo"], "written": ask["at"], **ev_meta})
    if back:
        tell(f"The owner may have taken back the merge of pull request {' and '.join(ask['number'] for ask in back)}: their "
             "last message has a stop, a \"no\" or a doubt in it, or could not be read. Do not merge it without a new yes.")
    if asked:
        s, it = ("s", "each") if len(asked) > 1 else ("", "it")
        tell(f"The owner asked for the merge of pull request{s} {' and '.join(ask['number'] for ask in asked)}. rk-guard lets "
             f"the main agent, not a helper, merge {it} once, within 24 hours from when they wrote it, in a tool call of its "
             f"own that says it word for word, without variables, --admin or --auto (squash or rebase is fine): "
             f"{merge_calls(asked)}.")


def stamp_check(st: dict, cwd: str, scope_of: str | None) -> None:
    st["last_check_utc"] = utc_iso()
    st["last_check_sha"] = get_git_head(cwd)
    st["last_check_scope"] = scope_of or "shared"


def note_skill(st: dict, ti: dict, resp) -> None:
    """A skill was loaded. It counts under the name that was given and the one that the host answers with, letter for
    letter: a short name may stand for another skill, such as one of the user's own (REG-059)."""
    resp = resp if isinstance(resp, dict) else {}
    names = [str(name or "").strip() for name in (resp.get("commandName"), ti.get("skill") or ti.get("name"))]
    names = [name for name in names if name]
    if not names:
        return
    open_before = st["needs_reload"]
    st["needs_reload"] = [name for name in open_before if name not in names]
    if resp.get("status") == "forked":
        return  # it ran as an agent of its own: its text never was in this context, so it cannot get lost
    if names[0] not in st["active_skills"]:
        st["active_skills"].append(names[0])
    alike = [name for name in open_before if name.rsplit(":", 1)[-1] == names[0].rsplit(":", 1)[-1]]
    if alike and st["needs_reload"] == open_before:
        tell(f"{names[0][:80]} does not count as {' or '.join(alike)}. Load the skill under that name.")


def shown_again(st: dict, cmd: str, cwd: str, home: str, resp, read) -> list:
    """The records that a Bash call put before Claude again (REG-059). Its text must name the file and its output must
    hold a line of it. CWD: the folder in which the shell ended, for a call that no PreToolUse came before."""
    wanted = records_wanted(st, home)
    resp = resp if isinstance(resp, dict) else {"stdout": resp}
    try:
        if not wanted or not recovery_rules().SHOWS.search(cmd):
            return []
        named, shown = read(cmd, st.get("shell_folder") or cwd).shown(wanted, str(resp.get("stdout") or ""))
    except Exception as e:  # noqa: BLE001 - what was not checked does not count
        named, shown, why = wanted, (), f"rk-guard could not check this command. {PARTS_NEEDED} {what_failed(e)}"
    else:
        why = ("the output was too long, so you got only the beginning of it" if resp.get("persistedOutputPath") else
               "the command runs in the background" if resp.get("backgroundTaskId") else "")
    if why and named:
        tell(f"{', '.join(sorted(named))} does not count as read again: {why}. Open it with the Read tool.")
    return [] if why else sorted(shown)


def handle_posttool(ev: dict, st: dict, session_id: str, agent_id: str, cwd: str, mode: str, home: str, read) -> int:
    tool = str(ev.get("tool_name", "") or "")
    ti = ev.get("tool_input") if isinstance(ev.get("tool_input"), dict) else {}
    resp, ok, due = ev.get("tool_response"), observation(ev), outstanding(st)

    if mode == "observe" or os.environ.get("RK_LOG_TOOLS") == "1":
        log_tool_discovery("PostToolUse", session_id, tool, ti)

    if tool not in MESSAGE_FIELDS and st.get("soft_blocks"):
        st["soft_blocks"] = {}

    # REG-084: the merge that the owner asked for is done
    if ok and not (isinstance(resp, dict) and resp.get("backgroundTaskId")):
        for ask in st["merge_asks"]:
            if ask["call"] and ask["call"] == ev.get("tool_use_id"):
                ask["left"] = 0

    if ok is None and (tool in FILE_TOOLS or tool in OTHER_TOOLS or is_thread_read_tool(tool)):
        st["unverified_observations"] = int(st.get("unverified_observations") or 0) + 1
        log_audit({"action": "UNVERIFIED_OBSERVATION", "tool": tool, "session_id": session_id,
                   "agent_id": agent_id})

    # The owner got the message about what cannot be restored: it goes out once (REG-059). Behind the notice Claude gets
    # to know that message: a skill that is gone reaches no hook, so this may be the last chance before the turn ends.
    if tool in POST_MSG_TOOLS and ok is not False:
        text = str(ti.get(MESSAGE_FIELDS[tool]) or "")
        note_message(text, st)
        if any(due) and mode == "enforce" and is_compaction_notice(text, st):
            tell(f"The notice is out. Still open: {'; '.join(recovery_obligations(st, cwd=cwd))}."
                 + way_out(st, agent_id))

    # Track Skill loads
    if tool == "Skill" and ok:
        note_skill(st, ti, resp)

    # Track file reads/writes of records/ and safe workstream binding (BUG-1 fix)
    if tool in FILE_TOOLS or tool in MUTATING_TOOLS:
        path_val = str(ti.get("file_path") or ti.get("path") or ti.get("pattern") or "")
        # A record counts as read again when this is the very file, not one with the same name elsewhere (REG-059)
        again = [name for name, file in records_wanted(st, home).items()
                 if tool in READ_TOOLS and same_file(file, os.path.join(cwd, path_val))]
        if again and isinstance(resp, dict) and resp.get("type") == "file_unchanged":
            tell(f"{again[0]} does not count as read again: the answer says only that the file is still the same, and "
                 f"its text was lost in the compaction. Show it with: cat {again[0]}")
        elif ok and (again or RECORD_FILE_RE.search(path_val)):
            m_ws = WORKSTREAM_PATH_RE.search(path_val)
            stamp_check(st, home, m_ws.group(1).lower() if m_ws else None)
            satisfy_records(st, again)

        # Detect Standing Records Thread / multi-workstream sweeper automatically on reads
        if tool not in MUTATING_TOOLS and not (explicit_workstream_scope(cwd) or explicit_workstream_scope(home)):
            if re.search(r"(^|[/\\])records[/\\]REGISTRY\.md$", path_val, re.I):
                st["is_sweeper"] = True
            m_read = WORKSTREAM_PATH_RE.search(path_val)
            if m_read:
                slug = m_read.group(1).lower()
                seen = st.setdefault("workstreams_read", [])
                if slug not in seen:
                    seen.append(slug)
                if len(seen) >= 2:
                    st["is_sweeper"] = True

        # Auto-bind single workstream ONLY on mutating writes (never on read-only sweeps!)
        if (
            tool in MUTATING_TOOLS
            and ok
            and not st.get("is_sweeper")
            and os.environ.get("RK_SCOPE_ROLE", "").lower() not in ("coordinator", "records")
        ):
            m_write = WORKSTREAM_PATH_RE.search(path_val)
            if m_write and not st.get("workstream_scope"):
                st["workstream_scope"] = m_write.group(1).lower()

    # Track Bash commands touching records tools
    if tool == "Bash" and ok:
        cmd = str(ti.get("command") or "")
        again = shown_again(st, cmd, cwd, home, resp, read)
        satisfy_records(st, again)
        if again or RECORD_CMD_RE.search(cmd):
            m_ws = WORKSTREAM_PATH_RE.search(" ".join([cmd, *again]))
            stamp_check(st, home, m_ws.group(1).lower() if m_ws else None)

    # REG-055: keep what a live read returned. A thread, chat, file or records read is never one.
    if tool in SHELL_TOOLS or tool.startswith("mcp__") and not is_thread_read_tool(tool):
        live_reads_from_event(tool, ti, resp, ok, st)

    # Track Coordinator thread reads
    if is_thread_read_tool(tool) and ok:
        st["last_thread_read_utc"] = utc_iso()
        if "thread:" in (st.get("records_required") or []) and "thread:" not in st.setdefault("records_reread", []):
            st["records_reread"].append("thread:")

    if outstanding(st) != due:
        st["refused"] = False  # a step forward: the next refusal is a first one again
    maybe_finish_recovery(st)
    return 0


def negation_binds(text: str, start: int) -> bool:
    """True when a negation is bound to the claim wording that starts at START (REG-053): reading back, it comes
    before any word outside NEGATION_BRIDGE (one noun allowed), any punctuation, or NEGATION_REACH bridge words."""
    steps = nouns = 0
    for tok in reversed(WORD_OR_MARK_RE.findall(text[:start])):
        w = tok.lower().replace("\u2019", "'").strip("-'")
        if not w or not w[0].isalnum():
            return False  # punctuation ends the search
        if w in NEGATION_WORDS or w.endswith("n't"):
            return True
        if w in NEGATION_NOUNS and not nouns:
            nouns = 1
        elif not (w.isdigit() or w in NEGATION_BRIDGE):
            return False
        steps += 1
        if steps > NEGATION_REACH:
            return False
    return False


def claims_reconciled(text: str) -> bool:
    """True when the text claims a reconciliation. A mention whose negation is bound to it ("the answers are not
    reconciled", "no answers accepted", "none of the answers are reconciled") is not a claim (REG-048); an earlier
    negation that belongs to other words ("there is no doubt that the answers are reconciled") is not bound to it,
    so that is a claim (REG-053)."""
    return any(not negation_binds(text, m.start()) for m in RECONCILED_CLAIM_RE.finditer(text))


def pushes_protected_branch(cmd: str) -> bool:
    """True when a push command names a protected branch as a whole branch or refspec destination (REG-047):
    the bare name, +NAME, HEAD:NAME, SRC:refs/heads/NAME or :NAME. A branch that only contains the word, such as
    docs/main-notes, is a feature branch."""
    for m in GIT_PUSH_RE.finditer(cmd):
        args = re.split(r"[;&|\n]", cmd[m.end():], maxsplit=1)[0]
        for tok in args.split():
            tok = tok.strip("'\"")
            if not tok or tok.startswith("-"):
                continue
            dst = tok.lstrip("+").rsplit(":", 1)[-1]
            if dst.startswith("refs/heads/"):
                dst = dst[len("refs/heads/"):]
            if dst in PROTECTED_BRANCHES:
                return True
    return False


def is_compaction_notice(text: str, st: dict | None = None) -> bool:
    """An explicit, standalone recovery notice (REG-046, REG-052): one line of at most NOTICE_MAX_CHARS characters
    that matches RECOVERY_NOTICE_RE as a whole (it announces the compaction and says the skills are being reloaded
    and/or the records re-read, and says nothing else), with no question, status claim or reconciled claim. A skill
    it names must be record-keeping or one of this agent's skills (by full or short name)."""
    t = (text or "").strip()
    if not (0 < len(t) <= NOTICE_MAX_CHARS and "\n" not in t and "?" not in t
            and RECOVERY_NOTICE_RE.fullmatch(t)
            and not STATUS_CLAIM_RE.search(t) and not RECONCILED_CLAIM_RE.search(t)):
        return False
    known = {"record-keeping"}
    for sk in (st or {}).get("active_skills") or []:
        known.update({str(sk).lower(), str(sk).lower().rsplit(":", 1)[-1]})
    return all(n.strip().lower() in known or n.strip().lower().rsplit(":", 1)[-1] in known
               for m in NOTICE_SKILL_NAMES_RE.finditer(t) for n in m.group(1).split(","))


def note_message(text: str, st: dict) -> None:
    """A message to the owner is out. The one about what cannot be restored goes out once until they answer. Once
    everything is back, a notice counts also in a final reply that no gate looked at: it is the answer to a refusal."""
    if says_what_is_lost(text, st):
        st["lost_sent"] = st["compaction_announced"] = True
    elif not any(outstanding(st)) and COMPACTION_ANNOUNCE_RE.search(text):
        st["compaction_announced"] = True


def check_reply_text(text: str, cwd: str, st: dict, mode: str, ev_meta: dict, shell: str) -> int:
    # Gate 1A (REG-046): after compaction an owner message waits for every recovery step. Until the skills are
    # reloaded and the scoped records re-read, only a dedicated compaction notice may go out, and once the message
    # that says what cannot be restored (REG-059); after that, the first owner message must say the context was
    # compacted unless a notice already did.
    pending = recovery_obligations(st)
    announces, found = False, []
    if pending:
        if says_what_is_lost(text, st) and not st.get("lost_sent") and ev_meta["agent_id"] == "main":
            return 0  # word for word a text of rk_recovery.py: there is nothing in it for the other gates
        if not is_compaction_notice(text, st):
            return hold_back(
                "COMPACTION_MESSAGE_LOCK",
                "Compaction occurred; recovery is incomplete: "
                f"{'; '.join(recovery_obligations(st, announce=True, cwd=shell))}. {because(st)}"
                "Until the skills are reloaded and the records re-read, the only message that may go to the owner "
                f"is a standalone recovery notice of one line (at most {NOTICE_MAX_CHARS} characters) that announces "
                "the compaction and the reload or re-read and nothing else, for example: "
                f"\"{NOTICE_EXAMPLE}\"", st, mode, ev_meta, message=True)
        announces = True
    elif not st.get("compaction_announced", True):
        announces = bool(COMPACTION_ANNOUNCE_RE.search(text))  # REG-052: "the compact version" is not an announcement
        if not announces:
            found.append(("COMPACTION_ANNOUNCE", "Compaction occurred. Say in one line of this message that the "
                          "context was compacted."))
    rc = refuse(found + reply_findings(text, cwd, st, ev_meta, shell), mode, ev_meta, st, text)
    if rc == 0 and announces:
        st["compaction_announced"] = True  # only a message that passed every gate counts as the notice
    return rc


RULES_UNREAD = ("rk-guard could not read its rule for question ids, validator/rk_validate.py in the plugin's folder; "
                "install the plugin again when that file is missing or damaged.")


def has_receipt(text: str) -> bool:
    """Whether TEXT quotes a receipt for a question id that a workstream's records can hold (REG-066)."""
    ids = [m.group(1) for receipt in (ANSWER_ACCEPTED_RE, ROUTE_RECEIPT_RE) for m in receipt.finditer(text)]
    return any(question_rules().question_prefix(qid) for qid in ids)


def asked_for(text: str) -> str:
    """The part of a reply in which Gate 2C looks for finished items: all of it when it asks for something. Where it
    also says of something that it is done, only the sentences that ask and do not say so (REG-068)."""
    asks, done = [re.compile(rf"\b(?:{words})\b", re.I) for words in (
        "please|you need to|still need to|finish|complete|run|do", "already done|marked done|completed")]
    if done.search(text):
        return "\n".join(s for s in re.split(r"(?<=[.!?;])\s+|\n+", text) if asks.search(s) and not done.search(s))
    return text if asks.search(text) else ""


def in_short(items: list, most: int = 4) -> str:
    """The first of ITEMS, and how many more there are."""
    return "; ".join(items[:most]) + f" and {len(items) - most} more" * (len(items) > most)


SAY_NOT_CHECKED = "say 'not checked yet' in each statement that you did not check, or right behind it"


def reply_findings(text: str, cwd: str, st: dict, ev_meta: dict, shell: str) -> list:
    """What Gate 2 finds in a reply, for refuse(). Each part looks at it, whatever another one has found (REG-068)."""
    if not rk_enabled(cwd):
        return []
    found = []

    # Gate 2A: Reconciled / accepted Q&A claims MUST cite a structured owning-thread receipt (08_PROTOCOL, RK-039)
    if claims_reconciled(text):
        unread = ""
        try:
            receipt = has_receipt(text)
        except Exception as e:  # noqa: BLE001 - whatever went wrong, the receipt was not checked
            receipt, unread = False, f" {RULES_UNREAD} ({type(e).__name__})"
        if not receipt:
            found.append((
                "RECEIPT_REQUIRED",
                "Cannot claim routed Q&A is reconciled/accepted without quoting "
                "ANSWER_ACCEPTED(QID,version,owner,remaining,receipt_ref) or the route_answer.py "
                "'RECEIPT <workstream>/<QID> v<N> RECONCILED <ref>' line for a workstream's question "
                f"(08_MINIMAL_OPERATIONAL_PROTOCOL).{unread}"))

    # Gate 2C: Anti-T1 DONE check (RK-037): structured item IDs block; ambiguous wording is advisory only
    scope = resolve_workstream_scope(cwd, st, shell)
    blocking, advisory = match_done_items(asked_for(text), cwd, scope)
    if blocking:
        found.append((
            "DONE_ITEM_REASK",
            f"Reply instructs owner to act on what STATE.md marks as DONE: {in_short([why for _, why in blocking])}. "
            "Check STATE.md and remove or clarify."))
    for label, why in advisory[:3]:
        advise("DONE_ITEM_POSSIBLE", f"{why}. If the reply re-asks finished work, check STATE.md first.", ev_meta)

    # Gate 2D (REG-055): each live-state claim needs a read of that system that supports it.
    unread = check_live_claims(text, st, cwd)
    if unread:
        listed = " ".join(f"({i}) \"{c}\": {why}." for i, (c, why) in enumerate(unread[:4], 1))
        more = f" And {len(unread) - 4} more." if len(unread) > 4 else ""
        found.append((
            "LIVE_STATE_UNCHECKED",
            f"No live read in this session supports {len(unread)} claim(s): {listed}{more} Read the system itself with "
            f"one plain GET and nothing else on the line, for example gh api repos/OWNER/REPO/pulls/N --jq "
            f"'{PR_JQ}' or, for CI, gh api repos/OWNER/REPO/commits/SHA/check-runs --jq '{CI_JQ}'. Then say what "
            "the read shows. Records, threads and chat posts are history and never count. Where you cannot read it, "
            "leave the claim out and say that you could not read it."))
    return found + status_findings(text, cwd, st, scope)


# What "not checked yet" excuses in Gate 2B (REG-068): the statement it stands in or right behind, and no other one.
_END_RE = LazyRe(  # of a sentence, but not "e.g." or the number of an item, as in "Next steps: 1. the logo". A quoted
    # question goes on with the sentence, 'I sent "Which logo?" to Kim', and a bracket with it: "Which logo? (Q1)"
    r"(?<=[.!?])(?<!\b[ei]\.[ge]\.)(?<![:;,)]\s\d\.)(?![*`)\]]*[\"'\u201d\u2019][*`]*\s(?-i:[a-z]))"
    r"(?!(?<=\?)[)\]\"'\u201d\u2019*`]*\s+\((?:(?!not\s+checked\s+yet)[^()])*\)"
    r"(?!\s+(?!not\s+checked\s+yet)(?-i:[A-Z])))[)\]\"'\u201d\u2019*`]*\s+", re.I)
_PART_RE = LazyRe(  # what stands between two parts of a sentence, or between two sentences: a line break
    r"(\n|,?\s+(?:(?:and|or|then|so|but|while|because|since|although|though)\s+)+|,\s+|;\s*|(?<!source):[*`]*\s+|"
    r"\s*[()|]\s*|\s*[\u2013\u2014]\s*|\s+-+\s+)", re.I)
_JOINS_RE = LazyRe(r"(?:,\s+)?(?:and|or|then|so)(?:\s+(?:and|or|then|so))*")  # "and", ", and", "and then"
_GOES_ON = frozenset((",", "(", ")", "|", "-", "\u2013", "\u2014"))
_ASIDE_RE = LazyRe(  # "which I have", "both", "going by STATE.md", "in this session"
    r"(?:\W|\b(?:and|but|so|still|also|status|this|that|it|which|these|those|they|them|both|all|of|i|we|is|are|was|"
    r"were|has|have|today|(?:source|per|according\s+to|going\s+by|as\s+of)\b.*|"
    r"(?:from|by|in|on|since|against|with)\s+(?:(?:the|this|my|our)\s+)*(?!this\b)\w+))*", re.I | re.S)
_VERB = (r"(?:(?:is|are|was|were|has|have|had|does|do|did|must|should|would|could|need)(?:n['\u2019]t)?|will|can|may|"
         r"might|needs|remains?|cannot|won['\u2019]t)")
_OWN_VERB_RE = LazyRe(rf"\w\W+{_VERB}\b", re.I)
_NO_SUBJECT_RE = LazyRe(  # "is late", "which is late", "which I have", but not "is it late" or "which one is late"
    rf"\W*(?:still|{_VERB}(?!\s+(?:i|you|we|they|he|she|it|there)\b)|"
    rf"(?:which|that|who)\s+(?:still|i|we|{_VERB}))\b", re.I)
_NAME_RE = LazyRe(r"\W*(?:(?:the|an?|our|my|your|its|their|this|that|these|those)\b|[A-Z0-9])")
_SOMEBODY_RE = LazyRe(r"\W*(?:i|we|you|they|he|she|it)\s+\w", re.I)  # "I shipped the logo"
_TAKES_MORE_RE = LazyRe(  # "please finish the copy, the banner" is one statement, "the copy is late, the banner" two
    r"\b(?:please|(?:needs?|has|have)\s+to|should|must|next\s+steps?|current\s+status|where\s+we\s+are|threads)\b",
    re.I)
_WHETHER_RE = LazyRe(r"(?:whether|if|what|which|who|when|where|how|why)\b", re.I)
_SMALL_WORD_RE = LazyRe(r"\W|\b(?:the|our|your|my|is|are|and|here)\b", re.I)
_LEAD_RE = LazyRe(r"(?:(?:[-*+\u2022]|\d+[.)]|#+) )*")
_HEADING_RE = LazyRe(r".*:[ *`]*|\*\*[^*]+\*\*")  # "Next steps:", "**Next steps**"
_WHERE_RE = LazyRe(r"\s+(?:against|by|from|in|on|since|with)\b", re.I)  # "not checked yet against any live system"
_CODE_RE = LazyRe(r"```.*?(?:```|\Z)|`[^`\n]*`", re.S)
_QUESTION_MARK_RE = LazyRe(r"\?(?![\w=&/%#+])")  # not the "?" in an address


def _as_asterisks(m) -> str:
    """The underscores of "_not checked yet_", but not that of my_shop."""
    inside = m.string[m.start() - 1:m.start()].isalnum() and m.string[m.end():m.end() + 1].isalnum()
    return m.group() if inside else "*" * len(m.group())


def _only_an_aside(part: str) -> bool:
    """No statement: no word, only "not checked yet" itself, or words such as "which I have" or "from memory"."""
    if STATUS_CLAIM_RE.search(part) or "?" in part and re.search(r"\w", part):
        return False
    note = _QUALIFIER_RE.search(part)
    if note and _WHERE_RE.match(part, note.end()) and not _OWN_VERB_RE.search(part, note.end()):
        part = part[:note.start()]
    return bool(_ASIDE_RE.fullmatch(_QUALIFIER_RE.sub(" ", part)))


def _only_a_phrase(part: str) -> bool:
    """Only words such as "current status" or "is still open"."""
    return not _SMALL_WORD_RE.sub("", STATUS_CLAIM_RE.sub(" ", part))


def _is_clause(part: str) -> bool:
    """Whether PART says something by itself. "the banner", "late" and "is still open" go on with what is before."""
    return not _NO_SUBJECT_RE.match(part) and bool(_OWN_VERB_RE.search(part) or _SOMEBODY_RE.match(
        part) or STATUS_CLAIM_RE.search(part) and not _only_a_phrase(part))


def _is_heading(line: str, marked: bool) -> bool:
    """Whether LINE is a heading: MARKED with "#", in bold letters or with a colon at its end. One that says something
    itself is none: "**The launch is still open.**", "Current status: all is done and we can launch:"."""
    words = line.strip("*` ")
    said = re.split(r":[*`]*\s+", words, 1)[1:]
    return bool(marked or _HEADING_RE.fullmatch(line)) and not (
        words[-1:] in (".", "!") and _is_clause(words)
        or said and _OWN_VERB_RE.search(said[0]) and not _WHETHER_RE.match(said[0]))


def _question(sentence: list) -> int:
    """The part of a SENTENCE in which the question begins with which it ends; behind the last one if there is none."""
    subject = False  # whether the part before this one needs a verb, as in "the logo", "is late"
    for i, part in enumerate(sentence if "?" in re.match(r"\W*", "".join(sentence)[::-1]).group() else ()):
        if not _only_an_aside(part):
            verb = _NO_SUBJECT_RE.match(part)
            if _QUESTION_START_RE.search(part) and not (subject and verb) and not _only_a_phrase(part):
                return i
            subject = not verb and not _is_clause(part)
    return len(sentence)


def _unexcused(line: str) -> list:
    """What is left of the sentences of LINE without the statements that say "not checked yet"."""
    line = _END_RE.sub("\n", line + " ")
    if not _QUALIFIER_RE.search(line):
        return [sentence for sentence in line.split("\n") if re.search(r"\w", sentence)]
    bits = _PART_RE.split(line)
    marks = ["", *(_JOINS_RE.sub(",", mark.strip(" *`\n").lower()) for mark in bits[1::2]), ""]  # before a part
    parts = bits[::2]
    aside = [_only_an_aside("since " * (mark == ", since") + part) for mark, part in zip(marks, parts)]
    gone = [False] * len(parts)
    if line.startswith("|") and any(a and _QUALIFIER_RE.search(part) for a, part in zip(aside, parts)):
        return []  # a row of a table is one statement
    begins = [i for i, mark in enumerate(marks) if not mark]
    sentences, last = list(zip(begins, begins[1:])), None
    for low, high in sentences:
        question = low + _question(parts[low:high])
        for i in range(low, high):
            if not aside[i]:
                last = i, low, question
            if gone[i] or not _QUALIFIER_RE.search(parts[i]):  # gone: all that follows it was looked at
                continue
            gone[i], m = True, i + 1
            while m != question and marks[m] in _GOES_ON | {":"} and (  # "the launch (not checked yet) is open"
                    _NO_SUBJECT_RE.match(parts[m]) or _WHETHER_RE.match(parts[m])):
                gone[m] = True
                m += 1
            if marks[i + 1] == ":" or not last:
                continue  # the words belong to what follows them
            j, begin, asks = last
            if gone[j] or begin != low and not all(aside[low:high]):
                continue  # they belong to the statement they stand in
            label = ":" in marks[j + 1:i + 1]  # "current status and next steps: not checked yet"
            if asks <= j:
                j = asks
            while m == i + 1 and j != asks and marks[j] in _GOES_ON and not gone[j - 1] and (
                    _only_a_phrase(parts[j - 1]) if label else not _is_clause(parts[j]) and (
                        marks[j] == "(" or not _NAME_RE.match(parts[j]) or not _is_clause(parts[j - 1])
                        or _TAKES_MORE_RE.search(parts[j - 1]))):
                j -= 1
                if _NO_SUBJECT_RE.match(parts[j + 1]) and not _NO_SUBJECT_RE.match(parts[j]):
                    break  # "the logo", "is still open"
            gone[j:i] = [True] * (i - j)

    left = []
    for low, high in sentences:
        clear, run = any(gone[low:high]), ""
        for i in reversed(range(low, high)):  # what stands before a colon goes by all that follows it
            gone[i] = gone[i] or clear and marks[i + 1] == ":"
            clear = clear and (gone[i] or aside[i])
        for i in range(low, high):
            if run and gone[i]:
                left.append(run)
                run = ""
            elif run:
                run += bits[2 * i - 1] + parts[i]
            elif not gone[i] and not aside[i]:
                run = parts[i]
        left += [run] * bool(run)
    return left


def open_statements(text: str) -> list:
    """The statements and questions of a reply for which Gate 2B wants a source, without those that say "not checked
    yet". A heading goes by the list or the paragraph below it. Code and quoted lines state and ask nothing."""
    text = _CODE_RE.sub(lambda m: " " if m.group().startswith("```") else m.group().replace("?", ""), text)
    found, here, below = [], None, None  # whether nothing is left of the paragraph a line is in, and of the next
    under = lead = ""  # the line below it, and how that begins
    for whole in reversed([" ".join(line.split()) for line in text.splitlines()]):
        if whole.startswith(">"):
            continue
        if whole:
            lead = _LEAD_RE.match(whole).group()
            line = whole[len(lead):]
            left = _unexcused(line)
            if left and (below if here is None else here) and (
                    _is_heading(line, "#" in lead) or not lead and _only_a_phrase(line)
                    or "|" in under and not under.strip("|:- ")):  # the names of the columns of a table
                left.pop()
            if re.search(r"\w", line):
                here = here is not False and not left
            found += [s for s in reversed(left) if STATUS_CLAIM_RE.search(s) or _QUESTION_MARK_RE.search(s)]
        elif not lead or "#" in lead:  # an empty line above an item of a list separates nothing
            here, below = None, below if here is None else here
        under = whole
    return [s.strip(" ,;:.|*`")[:120] for s in reversed(found)]


def status_findings(text: str, cwd: str, st: dict, scope: str | None) -> list:
    # Gate 2B: Anti-T1 unchecked status / next-step / owner-question gate
    if not STATUS_CLAIM_RE.search(text) and not ("?" in text and len(text.strip()) > 30):
        return []
    marked = re.sub("_+", _as_asterisks, text)
    left = open_statements(marked)
    if not left and _QUALIFIER_RE.search(marked):
        return []
    which = "Unchecked: " + in_short([f'({i}) "{s}"' for i, s in enumerate(left, 1)]) + ". " if left else ""

    if has_records_dir(cwd):
        fresh_check = is_fresh(st.get("last_check_utc"))
        if scope and st.get("last_check_scope") not in (scope, "shared"):
            fresh_check = False  # RK-036: a check of another workstream says nothing about this one
        if not fresh_check or not SOURCE_CITATION_RE.search(text):
            return [("UNCHECKED_STATUS_OR_QUESTION",
                     f"{which}Run ask_once_check.sh / read records/ first and cite 'SOURCE: records@<branch>:<sha>', "
                     f"or {SAY_NOT_CHECKED}.")]
        m = SOURCE_REF_RE.search(text)
        if m:
            cited = m.group(2).lower()
            known = [s.lower() for s in (st.get("last_check_sha"), get_git_head(cwd)) if s]
            if known and not any(k.startswith(cited) or cited.startswith(k) for k in known):
                return [("SOURCE_REVISION_MISMATCH",
                         f"The reply cites records@{m.group(1)}:{cited}, but the records were read at "
                         f"{known[0]}. Cite the revision you actually read (or re-read).")]
    elif not is_fresh(st.get("last_thread_read_utc")) or not SOURCE_CITATION_RE.search(text):
        return [("COORDINATOR_UNCHECKED_REPLY",  # No-repo Coordinator mode
                 f"{which}Coordinator has no local repo: read the Standing Records Thread / owning worker first and "
                 f"quote its SOURCE:/PRE-ASK CHECK RUN/ANSWER_ACCEPTED line, or {SAY_NOT_CHECKED}.")]
    return []


def texts_in(value) -> list:
    """Every text in a tool input, the names of its fields included."""
    if isinstance(value, dict):
        value = [*value, *value.values()]
    return [value] if isinstance(value, str) else [t for v in value for t in texts_in(v)] if isinstance(value, list) \
        else []


def questions_by_owner(ti: dict, cwd: str) -> dict:
    """{namespace: one of its question ids} for a message to a worker (REG-066). An id written as the records write it
    counts everywhere, and one with a prefix from records/REGISTRY.md in any spelling. Without that file, but where
    records are kept, one in small letters counts too, unless it is rather a date or a file name."""
    rules, owners = question_rules(), {}
    try:
        registry = rules.registered_prefixes((Path(cwd) / "records" / "REGISTRY.md").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        registry = None
    known = set((registry or {}).values())
    for text in texts_in(ti):
        for owner, qid, how in rules.questions_in(text):
            if how == "sure" or owner in known or how == "alike" and rk_enabled(cwd) and (
                    registry is None or owner == "root"):
                owners.setdefault(owner, qid)
    return owners


def workstreams_named(ti: dict) -> set:
    """The workstreams whose folders a tool input names, also with "." and ".." in the path (REG-073)."""
    texts = texts_in(ti)
    texts += [posixpath.normpath(word.replace("\\", "/")) for text in texts for word in re.split(r"[\s'\"`]+", text)
              if re.search(r"[/\\]\.\.?[/\\]", word)]
    return {m.group(1).lower() for text in texts for m in WORKSTREAM_PATH_RE.finditer(text)}


def check_dispatch_payload(ti: dict, cwd: str, mode: str, ev_meta: dict) -> int:
    """Gate 4: Block sending a combined multi-workstream payload into one worker thread."""
    slugs = workstreams_named(ti)
    if len(slugs) >= 2:
        return block_or_observe(
            mode, "COMBINED_WORKSTREAM_DISPATCH",
            f"Refusing combined multi-workstream dispatch ({', '.join(sorted(slugs))}). Send one scoped message per "
            "owning thread (08_MINIMAL_OPERATIONAL_PROTOCOL).", ev_meta)
    try:
        owners = questions_by_owner(ti, cwd)
    except Exception as e:  # noqa: BLE001 - whatever went wrong, the message was not checked
        return block_or_observe(mode, "DISPATCH_NOT_CHECKED", f"Worker dispatch blocked: {RULES_UNREAD} "
                                f"({type(e).__name__})", ev_meta)
    if len(owners) >= 2:
        return block_or_observe(
            mode, "COMBINED_QID_DISPATCH",
            f"Refusing worker dispatch containing QIDs from multiple workstreams ({', '.join(sorted(owners))}): "
            f"{', '.join(owners[name] for name in sorted(owners))}. Split into one message per owner. Text that is no "
            "question id passes when it is written another way.", ev_meta)
    return 0


def check_workstream_scope(tool: str, ti: dict, cwd: str, st: dict, mode: str, ev_meta: dict, shell: str) -> int:
    """Gate 5: Hard-block a bound worker thread from accessing another workstream's files."""
    scope = resolve_workstream_scope(cwd, st, shell)
    if not scope:
        return 0
    foreign = sorted(workstreams_named(ti) - {scope})
    if foreign:
        return block_or_observe(
            mode, "WORKSTREAM_SCOPE_VIOLATION",
            f"Thread is bound to workstream '{scope}'; access to foreign workstream(s) {foreign} is blocked.",
            ev_meta)
    return 0


def _remaining(deadline: float) -> float:
    return deadline - time.monotonic()


PUSH_BLOCKED = ("Direct push to main/master or force-push is blocked. Push to a feature branch and open a PR for owner "
                "merge.")
MERGE_BLOCKED = ("is blocked without explicit owner go (set RK_OWNER_GO=1 only after owner approval, or let owner "
                 "click Merge).")
MERGE_NOT_ASKED = (
    "is blocked. Only the owner opens a merge, in their own words and for one pull request (REG-084). Ask them with a "
    "decision card that has the question \"Merge PR {number} now?\", without \"if\" or \"when\" in it, and the option "
    "\"Yes, merge PR {number}\". Or ask them to write: merge PR {number}. A question, a condition or a quotation opens "
    "nothing. Then merge it yourself, not through a helper, in a tool call of its own that says it word for word, "
    "without variables, --admin or --auto (squash or rebase is fine): {calls}.")
MERGE_BY_HELPER = (
    "is blocked for a helper agent (REG-084). Stop here and report that the main agent has to merge it itself, in a "
    "tool call of its own (squash or rebase is fine): {calls}. When the owner has asked for this merge, they need not "
    "ask again.")
MERGE_NOT_PLAIN = (
    "is blocked, because this tool call does not say word for word which pull request it merges, or it merges more than "
    "one, or does something else on GitHub. The owner has asked for the merge of pull request{s} {numbers} (REG-084), so "
    "do not ask again. Each merge needs a tool call of its own, without variables, --admin or --auto (squash or rebase "
    "is fine): {calls}.")


def git_reader():
    """rk_git.py: it says what the git and GitHub commands of a call do."""
    return load_part("rk_git")


def read_call(cmd: str, cwd: str | None):
    """What rk_git.py makes of the text of a call."""
    return git_reader().Call(cmd, cwd, os.environ)


def block_unread(error: Exception, mode: str, ev_meta: dict, code: str = "ONE_WAY_DOOR_UNREAD",
                 what: str = "This call may push, merge or change a repository; rk-guard could not read it.") -> int:
    """REG-067: a command that cannot be read is not let through. The message shows nothing of the command."""
    return block_or_observe(mode, code, f"{what} {PARTS_NEEDED} {what_failed(error)}", ev_meta)


def open_asks(ev_meta: dict) -> list:
    """The merges that the owner has asked for and that are still open. A look at the state without the lock."""
    if ev_meta["agent_id"] != "main":
        return []
    try:
        data = read_state(state_path(ev_meta["session_id"], "main"))[1] or {}
        return merge_rules().still_open(data.get("merge_asks", []), utc_now())
    except Exception:  # noqa: BLE001 - it only makes the message better
        return []


def merge_message(what: str, aim: tuple | None, ev_meta: dict) -> str:
    """What a blocked merge says. AIM: the pull request, when the call merges that one and does nothing else."""
    if not owner_messages_are_tool_calls():
        return f"{what} {MERGE_BLOCKED}"
    asked = [] if aim else open_asks(ev_meta)
    if asked:
        return f"{what} " + MERGE_NOT_PLAIN.format(s="s" * (len(asked) > 1), calls=merge_calls(asked),
                                                   numbers=" and ".join(ask["number"] for ask in asked))
    number, repo = aim or ("N", "")
    said = MERGE_NOT_ASKED if ev_meta["agent_id"] == "main" else MERGE_BY_HELPER
    return f"{what} " + said.format(number=number, calls=merge_calls([{"number": number, "repo": repo}]))


def door_message(door, aim: tuple | None, ev_meta: dict) -> str:
    """What a blocked one-way door says (REG-067)."""
    if door.kind in ("push", "force"):
        return f"{PUSH_BLOCKED} ({door.what})"
    if door.kind == "merge":
        return merge_message(door.what, aim, ev_meta)
    if door.kind == "settings":
        return (f"{door.what} changes the settings or the protection of a repository. Only the owner does that, on "
                "GitHub's own pages; RK_OWNER_GO=1 does not open it.")
    if door.code == "PUSH":
        return (f"The command does not say which branch this pushes to ({door.what}), so it may be main. Name the "
                "branch on both sides: git push -u origin BRANCH:BRANCH.")
    if door.code == "MERGE":
        return (f"The command may merge on GitHub ({door.what}), but a part of it is not in the text. Write it out, or "
                "let owner click Merge.")
    return (f"The command does not say what it writes to ({door.what}), so it may change the settings of a repository. "
            "Write the whole address, or the whole query, in the command.")


def check_one_way_doors(cmd: str, cwd: str | None, mode: str, ev_meta: dict, read) -> tuple:
    """Gate 6, first half: one-way doors. No escape hatch. RK_OWNER_GO=1 in the hook's own environment opens pushes and
    merges, never a change of the settings, and in a project the owner's words open one merge (REG-084). rk_git.py finds
    the commands in every spelling and leaves out text that nothing runs (REG-067). The patterns from before stay as a
    second check. CWD is None when the command runs on another machine. Returns (the exit code, what rk_git.py made of
    the command or None)."""
    if not DOOR_WORDS_RE.search(re.sub(r"['\"]", "", cmd)):
        return 0, None
    try:
        call = read(cmd, cwd)
        text, sure = call.script.masked, call.script.sure
        doors, wipes = call.doors(), call.wipes()
    except Exception as e:  # noqa: BLE001 - whatever went wrong, the command was not checked
        return block_unread(e, mode, ev_meta), None
    if wipes or DANGEROUS_RM_RE.search(text):
        return block_or_observe(mode, "ONE_WAY_DOOR_RM", "Blocked destructive 'rm -rf /' command.", ev_meta), call
    return check_doors(doors, sure, mode, ev_meta, text), call


def only_merge(doors: list, sure: bool, text: str) -> tuple | None:
    """The pull request that a call merges, (number, owner/name), when that is all it does here, else None."""
    if not sure or len(doors) != 1 or pushes_protected_branch(text) or GIT_PUSH_FORCE_RE.search(text) or (
            len(GH_PR_MERGE_RE.findall(text)) > (doors[0].what == "gh pr merge")):
        return None
    return doors[0].aim


def owner_asked(aim: tuple, ev_meta: dict) -> bool:
    """Whether the owner asked for the merge of this pull request (REG-084). Before it goes on it is saved which
    repository and which call that was, so nothing else gets through with the same words."""
    if ev_meta["agent_id"] != "main" or not owner_messages_are_tool_calls():
        return False
    try:
        with StateTxn(ev_meta["session_id"], "main", lock_timeout("PreToolUse")) as txn:
            ask = merge_rules().opens(txn.st["merge_asks"], *aim, utc_now())
            if ask:
                ask["repo"], ask["call"] = aim[1], ev_meta.get("call", "")
    except Exception:  # noqa: BLE001 - what cannot be looked up was not asked for
        return False
    if not (ask and txn.writable and txn.kept):
        return False
    log_audit({"action": "MERGE_PASSED", "number": aim[0], "repo": aim[1], "written": ask["at"], **ev_meta})
    return True


def check_doors(doors: list, sure: bool, mode: str, ev_meta: dict, text: str = "") -> int:
    """Blocks the first of the doors that nothing opens: a change of the settings, then a merge, then a push."""
    owner_go = os.environ.get("RK_OWNER_GO") == "1"
    aim = None if owner_go or not doors else only_merge(doors, sure, text)
    if aim and owner_asked(aim, ev_meta):
        return 0
    for door in sorted(doors, key=lambda d: (("SETTINGS", "MERGE", "PUSH").index(d.code), d.kind == "unknown")):
        if door.code == "SETTINGS" or not owner_go:
            split = "" if sure else " rk-guard cannot follow this text; split it into simple commands."
            return block_or_observe(mode, "ONE_WAY_DOOR_" + door.code, door_message(door, aim, ev_meta) + split, ev_meta)
    if not owner_go:
        if pushes_protected_branch(text) or GIT_PUSH_FORCE_RE.search(text):
            return block_or_observe(mode, "ONE_WAY_DOOR_PUSH", PUSH_BLOCKED, ev_meta)
        if GH_PR_MERGE_RE.search(text):
            return block_or_observe(mode, "ONE_WAY_DOOR_MERGE", merge_message("gh pr merge", None, ev_meta),
                                    ev_meta)
    return 0


def check_connector_doors(tool: str, ti: dict, mode: str, ev_meta: dict, read) -> int:
    """Gate 6 for connector tools (REG-067): a GitHub tool can push, merge and change settings too, and a shell on
    another machine can run any command."""
    for given in (ti.get("command"), ti.get("cmd")):
        if isinstance(given, list) and all(isinstance(word, str) for word in given):
            given = shlex.join(given)
        rc = check_one_way_doors(given, None, mode, ev_meta, read)[0] if isinstance(given, str) else 0
        if rc:
            return rc
    if not ("merge" in tool.lower() or about_github(tool, ti)):
        return 0
    try:
        doors = git_reader().tool_doors(tool, ti)
    except Exception as e:  # noqa: BLE001
        return block_unread(e, mode, ev_meta)
    return check_doors(doors, True, mode, ev_meta)


def check_bash_command(cmd: str, cwd: str, mode: str, ev_meta: dict, read) -> int:
    """Gate 6: One-way doors (no escape hatch) + commit integrity: rk_commit.py runs the records checks on what each
    git commit of the command will hold, however it is written (REG-058)."""
    # RK-043: one deadline for every step, inside the 25 s PreToolUse timeout with a processing margin.
    deadline = time.monotonic() + COMMIT_CHECK_BUDGET_S
    rc, call = check_one_way_doors(cmd, cwd, mode, ev_meta, read)
    if rc or call is None:
        return rc
    # REG-045 (Codex B4): no earlier result is reused. A staged tree hash does not cover the working tree, the clock
    # (deadlines) or branch state, so every commit attempt runs every check.
    try:
        if not call.may_commit():
            return 0
        validator, commits = bundled_validator(), call.commits()
        found = commits.check(validator and str(validator[0]), _remaining(deadline), MIN_STEP_S, rk_enabled(cwd))
    except Exception as e:  # noqa: BLE001 - whatever went wrong, the commit was not checked
        return block_unread(e, mode, ev_meta, "COMMIT_NOT_CHECKED", "git commit blocked: rk-guard could not check it.")
    if commits.note:
        advise("COMMIT_CHECK", commits.note, ev_meta)
    return block_or_observe(mode, *found, ev_meta) if found else 0


def check_tool_doors(tool: str, ti: dict, cwd: str, mode: str, ev_meta: dict, read) -> int:
    """Gate 6: one-way doors and commits, in the shell and behind a connector. The checks of a commit take seconds, so
    this gate runs when the state is free again (REG-071)."""
    if tool in SHELL_TOOLS:
        return check_bash_command(str(ti.get("command", "") or ""), cwd, mode, ev_meta, read)
    if tool.startswith("mcp__"):
        return check_connector_doors(tool, ti, mode, ev_meta, read)
    return 0


def handle_pretool(ev: dict, st: dict, session_id: str, agent_id: str, cwd: str, mode: str, home: str | None = None,
                   main_waits: bool = False, read=read_call) -> int:
    """Gates 1 to 5. HOME is the folder that holds the records of the session, CWD the one that the shell is in."""
    tool = str(ev.get("tool_name", "") or "")
    ti = ev.get("tool_input") if isinstance(ev.get("tool_input"), dict) else {}
    ev_meta = {"session_id": session_id, "agent_id": agent_id, "tool": tool}
    home = home or cwd

    if mode == "observe" or os.environ.get("RK_LOG_TOOLS") == "1":
        log_tool_discovery("PreToolUse", session_id, tool, ti)

    # Gate 1: Post-compaction lockout on whatever may change something, until EVERY recovery obligation is met
    if tool == "Bash" and any(outstanding(st)):
        st["shell_folder"] = cwd  # the event after the call has the folder in which the shell ended
    rc = check_recovery(tool, ti, cwd, home, st, mode, ev_meta, main_waits, read)
    if rc != 0:
        return rc

    # Gate 2: Reply gate for every tool that writes to the owner, or to the coordinator who passes it on (REG-070)
    if tool in MESSAGE_FIELDS:
        text = str(ti.get(MESSAGE_FIELDS[tool]) or "")
        if tool in POST_MSG_TOOLS:
            return check_reply_text(text, home, st, mode, ev_meta, cwd)
        found = reply_findings(text, home, st, ev_meta, cwd)
        if tool != TO_COORDINATOR and not st.get("compaction_announced", True):
            found.insert(0, ("COMPACTION_ANNOUNCE", "Compaction occurred. Send the one-line compaction notice as a "
                             f"message of its own first: \"{NOTICE_EXAMPLE}\""))
        rc = refuse(found, mode, ev_meta, st, text)
        if rc != 0:
            return rc

    # Gate 3: Pre-ask decision card gate. A decision card is an owner message: it waits for every recovery step.
    # The notice is required first only where owner messages are tool calls the hook can see (REG-046).
    if tool in DECISION_TOOLS:
        obligations = recovery_obligations(st, cwd=cwd)
        if obligations:
            return hold_back(
                "COMPACTION_PREASK_LOCK",
                f"Recovery is incomplete ({'; '.join(obligations)}) before asking owner decisions.", st, mode, ev_meta,
                message=True)
        if not st.get("compaction_announced", True) and owner_messages_are_tool_calls():
            return block_or_observe(
                mode, "COMPACTION_ANNOUNCE",
                "Compaction occurred. Send the one-line compaction notice before a decision card.", ev_meta)
    if tool in DECISION_TOOLS and rk_enabled(home):
        fresh = is_fresh(st.get("last_check_utc")) or is_fresh(st.get("last_thread_read_utc"))
        if not fresh:
            return block_or_observe(
                mode, "PREASK_CHECK_REQUIRED",
                "Run ask_once_check.sh / check records/ (or check Standing Records Thread) before asking owner a "
                "decision.", ev_meta, st=st, incident=json.dumps(ti, sort_keys=True))

    # Gate 4: Coordinator dispatch gate (no combined multi-workstream payloads)
    if is_thread_send_tool(tool):
        rc = check_dispatch_payload(ti, home, mode, ev_meta)
        if rc != 0:
            return rc

    # Gate 5: Workstream file-scope lock (Read/Write/Edit/Glob/Grep/Bash/Monitor)
    if tool in FILE_TOOLS or tool in MUTATING_TOOLS or tool in SHELL_TOOLS:
        return check_workstream_scope(tool, ti, home, st, mode, ev_meta, cwd)
    return 0


def handle_stop(ev: dict, st: dict, session_id: str, agent_id: str, cwd: str, mode: str, home: str) -> int:
    if owner_messages_are_tool_calls():
        return 0  # the owner reads what the message tools send there, not this reply
    last_msg = str(ev.get("last_assistant_message", "") or "")
    if not last_msg:
        return 0
    ev_meta = {"session_id": session_id, "agent_id": agent_id, "tool": "Stop"}
    # stop_hook_active: this reply is the answer to a refusal; a second one could go on for ever
    rc = 0 if ev.get("stop_hook_active") else check_reply_text(last_msg, home, st, mode, ev_meta, cwd)
    if rc == 0:
        note_message(last_msg, st)
    return rc


EVENTS = ("PreCompact", "SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop")


def main() -> int:
    if sys.argv[1:] == ["--compat"]:
        print(json.dumps({"matrix_version": COMPAT_MATRIX_VERSION, "hook_version": HOOK_VERSION, "build": this_build(),
                          "detected_host": detect_host(), "gates": GATES, "hosts": HOSTS}, indent=2))
        return 0
    if sys.argv[1:] == ["--seen"]:
        print(json.dumps({"events": seen_events()}, indent=2))
        return 0
    mode = os.environ.get("RK_GUARD_MODE", "enforce").strip().lower()
    if mode not in ("enforce", "observe", "off"):
        mode = "enforce"

    raw = sys.stdin.read()
    try:
        ev = json.loads(raw) if raw.strip() else {}
        if not isinstance(ev, dict):
            raise ValueError("hook input is not a JSON object")
    except ValueError as e:
        print(f"RK_GUARD_ERROR: invalid JSON input: {e}", file=sys.stderr)
        return 2 if mode == "enforce" else 0

    event = str(ev.get("hook_event_name", "") or "")
    if event not in EVENTS:
        return 0
    mark_seen(event, str(ev.get("source", "") or "") if event == "SessionStart" else "")
    tool = str(ev.get("tool_name", "") or "")
    session_id = str(ev.get("session_id", "default") or "default")
    agent_id = str(ev.get("agent_id", "main") or "main")
    cwd = str(ev.get("cwd", "") or os.getcwd())
    relevant = is_relevant_tool(tool)
    if event == "PostToolUse" and not relevant or event == "UserPromptSubmit" and agent_id != "main":
        return 0
    home = records_home(cwd)
    main_waits = event == "PreToolUse" and agent_id != "main" and waiting(session_id, "main", home, cwd)
    heard = heard_merges(str(ev.get("prompt") or "")) if event == "UserPromptSubmit" else []
    if event == "UserPromptSubmit" or event == "PreToolUse" and not relevant:
        # Optimization 1: these matter only while a recovery is open, or when the owner says something about a merge.
        # Otherwise there is no lock and no write.
        if not (main_waits or heard or heard is None or waiting(session_id, agent_id, home, cwd)):
            return 0
    read = functools.lru_cache(maxsize=None)(read_call)  # one event reads a command once

    with StateTxn(session_id, agent_id, lock_timeout(event)) as txn:
        st = txn.st
        if txn.outcome == "corrupt" and event != "SessionStart":
            begin_recovery(st, home, resolve_workstream_scope(home, st, cwd))
            st["compaction_announced"] = True  # nothing to announce; the records must still be re-read
        due = outstanding(st)
        if event == "PreCompact":
            rc = handle_precompact(ev, st, session_id, agent_id, cwd, home)
        elif event == "SessionStart":
            rc = handle_session_start(ev, st, session_id, agent_id, cwd, home)
        elif event == "UserPromptSubmit":
            rc = handle_prompt(ev, st) if any(due) else 0
            asked, back = note_merges(st, heard)
        elif event == "PostToolUse":
            rc = handle_posttool(ev, st, session_id, agent_id, cwd, mode, home, read)
        elif event == "PreToolUse":
            rc = handle_pretool(ev, st, session_id, agent_id, cwd, mode, home, main_waits, read)
        else:
            rc = handle_stop(ev, st, session_id, agent_id, cwd, mode, home)

    ev_meta = {"session_id": session_id, "agent_id": agent_id, "tool": tool}
    if txn.error == "STATE_LOCK_TIMEOUT":
        log_audit({"action": txn.error, "event": event, **ev_meta})
    if event in ("PostToolUse", "UserPromptSubmit"):
        report_recovery(event, due, st, txn.kept, ev_meta)
    if event == "UserPromptSubmit":
        report_merges(asked, back, txn.kept, ev_meta)
    if event == "PreToolUse" and rc == 0:
        ti = ev.get("tool_input") if isinstance(ev.get("tool_input"), dict) else {}
        rc = check_tool_doors(tool, ti, cwd, mode, {**ev_meta, "call": str(ev.get("tool_use_id") or "")}, read)
    if rc == 0 and ADVISORIES and event in ("PreToolUse", "PostToolUse", "UserPromptSubmit"):
        print(json.dumps({"hookSpecificOutput": {"hookEventName": event,
                                                 "additionalContext": "\n".join(ADVISORIES)[:2000]}}))
    return rc


if __name__ == "__main__":
    try:
        code = main()
    except BaseException:
        flush_diagnostics()
        raise
    flush_diagnostics()
    sys.exit(code)
