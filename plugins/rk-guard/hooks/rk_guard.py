#!/usr/bin/env python3
"""
rk-guard 1.0.3 — Deterministic PreToolUse / PreCompact / SessionStart / PostToolUse / Stop guardrail
for Claude Code Projects Beta (cloud worker threads + Project Coordinator) and Claude Code CLI. Codex CLI is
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
- Optimizations: hooks.json matchers skip tools no gate uses (no Python start for them); state is written only
  when it changed; the git revision is read from .git files without a subprocess.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

try:  # POSIX advisory locks; Windows falls back to an exclusive lock file
    import fcntl  # type: ignore
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore

HOOK_VERSION = "1.0.3"
FRESH_SECONDS = int(float(os.environ.get("RK_FRESH_MINUTES", "10")) * 60)
MAX_SOFT_BLOCKS = 2  # soft gates: the third identical attempt passes and stays recorded as UNRESOLVED
STATE_TTL_DAYS = float(os.environ.get("RK_STATE_TTL_DAYS", "7"))
AUDIT_MAX_BYTES = int(os.environ.get("RK_AUDIT_MAX_BYTES", str(1024 * 1024)))
LOCK_TIMEOUT_S = float(os.environ.get("RK_LOCK_TIMEOUT_S", "3"))
PRETOOL_TIMEOUT_S = 25.0   # hooks.json PreToolUse timeout
COMMIT_CHECK_BUDGET_S = float(os.environ.get("RK_COMMIT_BUDGET_S", "20"))  # one deadline for every commit check
MIN_STEP_S = 1.0           # a check that cannot get at least this much time is reported as incomplete

# Tool matchers. hooks.json matches exactly these names plus mcp__.* (REG-034 keeps the two in step).
POST_MSG_TOOLS = {"mcp__hearthbot__post_message"}
DECISION_TOOLS = {"mcp__hearthbot__request_decision", "AskUserQuestion"}
FILE_TOOLS = {"Read", "Write", "Edit", "MultiEdit", "Glob", "Grep"}
MUTATING_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
OTHER_TOOLS = {"Bash", "Skill"}
HANDLED_TOOLS = POST_MSG_TOOLS | DECISION_TOOLS | FILE_TOOLS | MUTATING_TOOLS | OTHER_TOOLS
READ_TOOLS = {"Read"}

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
RECORD_CMD_RE = re.compile(
    r"(checkpoint\.py|ask_once_check\.sh|ask_once\.py|route_answer\.py|check_records\.sh|rk_validate\.py|owner_message_index\.py|recover\.py|records/STATE\.md|records/WORK_LEDGER\.csv|records/DECISION_LOG\.md|records/QUESTION_ROUTING\.csv|records/REGISTRY\.md|records/REGRESSIONS\.md|records/workstreams/)",
    re.I,
)
WORKSTREAM_PATH_RE = re.compile(r"records[/\\]workstreams[/\\]([a-z0-9][a-z0-9_-]{1,63})(?:[/\\]|$)", re.I)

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
# REG-055: a statement about the state of a live system (a repository's visibility, a pull request, a release, a
# deployment, CI) is only as good as a check of that system. A record or a chat post says what was true when it was
# written; after a hand-over, the last post a fresh session reads can be days old. Negated wording ("not merged",
# "still private") is a claim too.
_LIVE_OBJECT = (r"(?:repo|repos|repository|repositories|pull\s+request|pull\s+requests|PRs?(?:\s+#?\d+)?|branch|"
                r"release|releases|tag|deploy|deployment|site|CI|checks|workflow|issue|package|plugin|marketplace)")
_LIVE_STATE = (r"(?:private|public|archived|renamed|merged|unmerged|released|unreleased|published|unpublished|"
               r"deployed|live|open|closed|green|red|passing|failing|failed|pending|draft|installed)")
_LIVE_VERB = r"(?:is|are|was|were|has\s+been|have\s+been|been|got|gets|remains?|stays?|went|is\s+now|isn't|aren't)"
LIVE_STATE_CLAIM_RE = re.compile(
    rf"\b{_LIVE_OBJECT}\b[^.;:!?\n]{{0,60}}?\b{_LIVE_VERB}\b(?:\s+(?:still|now|already|not|yet|fully|been|"
    rf"just|currently|actually))*\s+{_LIVE_STATE}\b"
    r"|\b(?:going|go|went|gone)\s+public\b|\bmake\s+(?:it|the\s+repo|the\s+repository)\s+public\b"
    r"|\b(?:merged|pushed)\s+(?:to|into)\s+main\b",
    re.I,
)
# A live check asks the system itself: the GitHub CLI or API, a git remote, or a tool that reads a pull request,
# repository, release or deployment. Reading a thread, the project chat or records/ is never a live check.
LIVE_CHECK_CMD_RE = re.compile(
    r"(?:^|[;&|\n`(\s])(?:gh\s+(?:api|repo|pr|release|run|workflow|issue|search)\b"
    r"|git\s+(?:(?:-C|-c)\s+\S+\s+)*(?:ls-remote|fetch|pull)\b"
    r"|curl\b[^\n]*\bapi\.github\.com)"
)
LIVE_CHECK_TOOL_RE = re.compile(
    r"^mcp__.*(?:github|list_prs|pull_request|get_pr\b|get_pr_|list_releases|get_repo|deployment|vercel|netlify)",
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
# Structured receipts only (RK-036/RK-039): a bare message id or a tool name is not a receipt.
ANSWER_ACCEPTED_RE = re.compile(
    r"ANSWER_ACCEPTED\(\s*[A-Z][A-Z0-9]*-Q\d+\s*,\s*v?\d+\s*,\s*[^,()\s][^,()]*,\s*\d+\s*,\s*[^,()\s][^,()]*\)"
)
ROUTE_RECEIPT_RE = re.compile(r"\bRECEIPT\s+[a-z0-9][a-z0-9_-]*/[A-Z][A-Z0-9]*-Q\d+\s+v\d+\s+RECONCILED\s+\S+")
SOURCE_CITATION_RE = re.compile(
    r"(SOURCE:\s*records@|PRE-ASK CHECK RUN|CHECKPOINT\b|RECOVERY PACKET|ANSWER_ACCEPTED\s*\(|not checked yet)",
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
GIT_COMMIT_RE = re.compile(r"(?:^|[;&|\n`(\s])git\s+(?:-[^\s]+\s+)*commit\b")
# A push command, also after `-C DIR` or `-c KEY=VALUE`. The pushed branches are whole tokens (REG-047).
GIT_PUSH_RE = re.compile(r"(?:^|[;&|\n`(\s])git\s+(?:(?:-C|-c)\s+\S+\s+|--?[^\s]+\s+)*push\b")
GIT_PUSH_FORCE_RE = re.compile(
    r"(?:^|[;&|\n`(\s])git\s+(?:(?:-C|-c)\s+\S+\s+|--?[^\s]+\s+)*push\b[^\n;&|]*"
    r"(\s--force\b|\s-f\b|\s--force-with-lease\b)"
)
PROTECTED_BRANCHES = ("main", "master")
GH_PR_MERGE_RE = re.compile(r"(?:^|[;&|\n`(\s])gh\s+pr\s+merge\b")
DANGEROUS_RM_RE = re.compile(r"(?:^|[;&|\n`(\s])rm\s+-[a-zA-Z]*r[a-zA-Z]*f[a-zA-Z]*\s+/(?:\s|$)")
COMMIT_ALL_RE = re.compile(r"\bcommit\b[^;&|\n]*\s(?:-a\b|--all\b|-[a-zA-Z]*a[a-zA-Z]*\b)")


# ------------------------------------------------------------------------------------ host adapters (RK-040)

# The versioned host compatibility matrix. A host's tool names and payload shapes can change without a plugin
# release, so each host says what has actually been verified. `python3 rk_guard.py --compat` prints this as JSON;
# docs/COMPATIBILITY.md is checked against it by the repository tests.
COMPAT_MATRIX_VERSION = "1.0.3"
HOSTS = {
    "claude-code-projects": {
        "name": "Claude Code Projects Beta (cloud threads and Project Coordinator)",
        "status": "supported",
        "detect": "CLAUDE_CODE_REMOTE=true, or RK_HOST=claude-code-projects",
        "events": ["SessionStart", "PreCompact", "PreToolUse", "PostToolUse"],
        "owner_messages": "tool",
        "verified": "Offline tests replay Claude Code hook payloads; the Coordinator's send and read tool names are "
                    "pinned with RK_THREAD_SEND_TOOLS / RK_THREAD_READ_TOOLS after observe-mode discovery",
        "limits": "Stop is skipped in cloud threads. A hook sees tool calls, not the context the server assembles "
                  "for a thread, so it cannot establish workstream isolation end to end.",
    },
    "claude-code-cli": {
        "name": "Claude Code CLI (local)",
        "status": "supported",
        "detect": "default when no other host is detected, or RK_HOST=claude-code-cli",
        "events": ["SessionStart", "PreCompact", "PreToolUse", "PostToolUse", "Stop"],
        "owner_messages": "final-reply",
        "verified": "Offline tests replay Claude Code hook payloads, including the local Stop fallback",
        "limits": "Hooks load in new sessions only. Tools outside the hooks.json matchers are not observed.",
    },
    "claude-ai-chat": {
        "name": "claude.ai regular chat (chat-edition skills)",
        "status": "prompt-only",
        "detect": "not applicable: plugins and hooks do not run there",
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
        "limits": "Codex tool names and payload shapes differ from Claude Code and are not mapped by an adapter. "
                  "Treat every gate as unverified on Codex until dedicated end-to-end tests pass.",
    },
}


def detect_host() -> str:
    """The host this hook runs under: RK_HOST when set (an unknown value is reported, never guessed)."""
    explicit = os.environ.get("RK_HOST", "").strip().lower()
    if explicit:
        return explicit if explicit in HOSTS else "unknown:" + explicit[:40]
    if os.environ.get("CLAUDE_CODE_REMOTE") == "true":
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
        os.write(fd, (line + "\n").encode("utf-8"))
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


# ----------------------------------------------------------------------------------- transactional state (RK-032)

def state_key(session_id: str, agent_id: str) -> str:
    return hashlib.sha256(f"{session_id}::{agent_id}".encode("utf-8")).hexdigest()[:20]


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
        "active_skills": [],
        "last_check_utc": None,
        "last_check_sha": None,
        "last_check_scope": None,
        "last_thread_read_utc": None,
        "last_live_check_utc": None,
        "workstream_scope": None,
        "workstreams_read": [],
        "is_sweeper": False,
        "soft_blocks": {},
        "unresolved_exceptions": [],
        "unverified_observations": 0,
        "state_recovered": None,
    }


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


class StateTxn:
    """Load -> modify -> save of one agent's state under its lock. Saves only when something changed."""

    def __init__(self, session_id: str, agent_id: str):
        self.session_id, self.agent_id = session_id, agent_id
        self.lock = None
        self.path = None
        self.st = default_state(session_id, agent_id)
        self.loaded_digest = None
        self.writable = False
        self.outcome = "fresh"

    def __enter__(self):
        try:
            self.path = state_path(self.session_id, self.agent_id)
            self.lock = StateLock(self.path, LOCK_TIMEOUT_S)
            self.lock.__enter__()
            self.writable = True
        except StateError as e:
            self.lock = None
            diag(e.code, f"{e}; continuing read-only with the last saved state")
        if self.path is not None:
            self._load()
        self.loaded_digest = self._digest()
        return self

    def _load(self):
        p = self.path
        try:
            raw = p.read_bytes()
        except FileNotFoundError:
            self.outcome = "fresh"
            return
        except OSError as e:
            self.outcome = "unavailable"
            diag("STATE_UNAVAILABLE", f"{p.name}: {e}")
            return
        try:
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("state is not a JSON object")
        except ValueError as e:
            self.outcome = "corrupt"
            q = p.with_name(p.name + ".corrupt-" + utc_now().strftime("%Y%m%dT%H%M%SZ"))
            try:
                if self.writable:
                    os.replace(str(p), str(q))
            except OSError:
                pass
            diag("STATE_CORRUPT", f"{p.name} could not be parsed ({e}); quarantined as {q.name}; recovery "
                                  "obligations re-imposed")
            self.st["state_recovered"] = "corrupt"
            return
        upd = parse_iso(data.get("updated_utc"))
        if upd and (utc_now() - upd).total_seconds() > STATE_TTL_DAYS * 86400:
            self.outcome = "expired"
            return
        self.st.update(data)
        self.outcome = "loaded"

    def _digest(self):
        return json.dumps(self.st, sort_keys=True, ensure_ascii=False)

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type is None and self.writable and self._digest() != self.loaded_digest:
                self.st["generation"] = int(self.st.get("generation") or 0) + 1
                self.st["updated_utc"] = utc_iso()
                try:
                    write_private_atomic(self.path, json.dumps(self.st, ensure_ascii=False, indent=2).encode("utf-8"))
                except OSError as e:
                    diag("STATE_UNAVAILABLE", f"state not saved: {e}")
        finally:
            if self.lock is not None:
                self.lock.__exit__(None, None, None)
        return False


def prune_state_dir() -> None:
    """Retention: drop expired state files, stray temporary files and stale lock files."""
    try:
        d = state_dir()
        now = time.time()
        for p in d.iterdir():
            n = p.name
            try:
                age = now - p.stat().st_mtime
            except OSError:
                continue
            if n.startswith("rk_guard_state_") and (n.endswith(".tmp") and age > 60 or
                                                   ".corrupt-" in n and age > STATE_TTL_DAYS * 86400 or
                                                   n.endswith(".json") and age > STATE_TTL_DAYS * 86400 or
                                                   n.endswith(".lock") and age > STATE_TTL_DAYS * 86400):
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


def is_live_check_tool(tool: str) -> bool:
    return tool in env_tool_set("RK_LIVE_CHECK_TOOLS") or bool(LIVE_CHECK_TOOL_RE.search(tool))


def is_relevant_tool(tool: str) -> bool:
    """Tools a gate or tracker uses. hooks.json filters on the same set; this is the in-process backstop."""
    return (tool in HANDLED_TOOLS or tool.startswith("mcp__") or tool in env_tool_set("RK_THREAD_READ_TOOLS")
            or tool in env_tool_set("RK_THREAD_SEND_TOOLS"))


def has_records_dir(cwd: str) -> bool:
    return bool(cwd and (Path(cwd) / "records").is_dir())


def rk_enabled(cwd: str) -> bool:
    if os.environ.get("RK_GUARD_ENABLED") == "1" or os.environ.get("RK_FORCE_ENABLE") == "1":
        return True
    if has_records_dir(cwd):
        return True
    marker = Path(os.environ.get("RK_MARKER_PATH", "/mnt/project-files/rk_enabled.json"))
    return marker.is_file()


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


def resolve_workstream_scope(cwd: str, st: dict) -> str | None:
    role = os.environ.get("RK_SCOPE_ROLE", "").strip().lower()
    if role in ("coordinator", "records"):
        return None
    exp = explicit_workstream_scope(cwd)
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
            blocking.append((it["id"], f"DONE item {it['id']} ({it['origin']})"))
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
                blocking.append((label, f"'{a}' = DONE item {it['id']} ({it['origin']})"))
            else:
                why = ("no structured item ID" if not it["id"] else
                       "shared by " + ", ".join(sorted({f"{o['id'] or '?'} ({o['origin']})" for o in owners}))
                       if len(owners) > 1 else "the thread is not bound to that workstream")
                advisory.append((label, f"'{a}' may refer to a DONE item ({why})"))
            break
    return blocking, advisory


# ------------------------------------------------------------------------------------------- recovery (RK-031)

def required_records(cwd: str, st: dict) -> list:
    """The scoped records set that must be re-read after compaction."""
    if not rk_enabled(cwd):
        return []
    if not has_records_dir(cwd):
        return ["thread:"]  # a Coordinator without a repository re-reads the Standing Records Thread instead
    scope = resolve_workstream_scope(cwd, st)
    if scope:
        cands = [f"records/workstreams/{scope}/STATE.md", f"records/workstreams/{scope}/REGRESSIONS.md"]
    else:
        cands = ["records/STATE.md", "records/REGISTRY.md", "records/REGRESSIONS.md"]
    have = [c for c in cands if (Path(cwd) / c).is_file()]
    return have or ["records:any"]


def begin_recovery(st: dict, cwd: str) -> None:
    st["compacted"] = True
    st["compaction_announced"] = False
    st["needs_reload"] = sorted(set(st.get("active_skills", [])))
    st["records_required"] = required_records(cwd, st)
    st["records_reread"] = []
    st["last_check_utc"] = None
    st["last_thread_read_utc"] = None


def outstanding_records(st: dict) -> list:
    done = set(st.get("records_reread") or [])
    return [r for r in (st.get("records_required") or []) if r not in done]


def recovery_obligations(st: dict, announce: bool = False) -> list:
    """Open recovery steps for this (session, agent). Writes wait for the skill reload and the records re-read;
    owner messages also wait for the compaction notice (announce=True; REG-031, REG-046)."""
    out = []
    if announce and not st.get("compaction_announced", True):
        out.append("say in one line that the context was compacted")
    if not st.get("compacted"):
        return out
    if st.get("needs_reload"):
        out.append("reload skills [" + ", ".join(st["needs_reload"]) + "]")
    rec = outstanding_records(st)
    if rec:
        out.append("re-read " + ", ".join(r.replace("thread:", "the Standing Records Thread").replace(
            "records:any", "records/") for r in rec))
    return out


def maybe_finish_recovery(st: dict) -> None:
    if st.get("compacted") and not st.get("needs_reload") and not outstanding_records(st):
        st["compacted"] = False
        if st.get("state_recovered") == "corrupt":
            st["state_recovered"] = "recovered"


def rel_record_path(path_val: str, cwd: str) -> str | None:
    """'records/...' relative path for a records file path (absolute under cwd, or relative)."""
    if not path_val:
        return None
    p = path_val.replace("\\", "/")
    if cwd:
        c = str(Path(cwd).resolve()).replace("\\", "/").rstrip("/") + "/"
        try:
            rp = str(Path(p).resolve()).replace("\\", "/") if os.path.isabs(p) else p
        except OSError:
            rp = p
        if rp.startswith(c):
            p = rp[len(c):]
    i = p.find("records/")
    return p[i:] if i >= 0 else None


def satisfy_records(st: dict, rel: str) -> None:
    req = st.get("records_required") or []
    got = st.setdefault("records_reread", [])
    for r in req:
        if (r == rel or (r == "records:any" and RECORD_FILE_RE.search(rel))) and r not in got:
            got.append(r)


# ---------------------------------------------------------------------------------------------- gate primitives

def block_or_observe(mode: str, code: str, msg: str, ev_meta: dict, *, hard: bool = False, st: dict | None = None,
                     incident: str = "") -> int:
    if mode == "off":
        return 0
    if mode == "observe":
        log_audit({"action": "OBSERVE_WOULD_BLOCK", "code": code, "msg": msg, **ev_meta})
        return 0
    if not hard and st is not None:
        # RK-038: the escape hatch is counted per incident, and only for advisory (soft) gates.
        key = f"{code}:{hashlib.sha256(incident.encode('utf-8')).hexdigest()[:16]}"
        blocks = st.setdefault("soft_blocks", {})
        n = int(blocks.get(key, 0))
        if n >= MAX_SOFT_BLOCKS:
            blocks.pop(key, None)
            unresolved = st.setdefault("unresolved_exceptions", [])
            unresolved.append({"code": code, "incident": key, "utc": utc_iso(), "status": "UNRESOLVED"})
            del unresolved[:-20]
            log_audit({"action": "ESCAPE_HATCH_BYPASS", "code": code, "incident": key, "status": "UNRESOLVED",
                       "msg": msg, **ev_meta})
            print(f"RK_GUARD[{code}] bypassed after {MAX_SOFT_BLOCKS} blocks; recorded as UNRESOLVED ({key}).",
                  file=sys.stderr)
            return 0
        blocks[key] = n + 1
    log_audit({"action": "BLOCKED", "code": code, "hard": hard, "msg": msg, **ev_meta})
    print(f"RK_GUARD[{code}]: {msg}", file=sys.stderr)
    return 2


# --------------------------------------------------------------------------------------------------- handlers

def handle_precompact(ev: dict, st: dict, session_id: str, agent_id: str, cwd: str) -> int:
    begin_recovery(st, cwd)
    log_audit({"action": "PRECOMPACT", "session_id": session_id, "agent_id": agent_id,
               "records_required": st["records_required"]})
    reload_str = ", ".join(st["needs_reload"]) if st["needs_reload"] else "record-keeping"
    scope = st.get("workstream_scope") or "unbound"
    rec = ", ".join(st["records_required"]) or "records/"
    summary = (
        f"[rk-guard PreCompact] State saved for agent={agent_id} scope={scope}. "
        f"After compaction: (1) announce compaction in 1 line (\"{NOTICE_EXAMPLE}\"), (2) reload skills "
        f"[{reload_str}], "
        f"(3) re-read {rec} (STATE.md + REGRESSIONS.md) before mutating or stating status."
    )
    print(summary[:2800])
    return 0


def handle_session_start(ev: dict, st: dict, session_id: str, agent_id: str, cwd: str) -> int:
    prune_state_dir()
    source = str(ev.get("source", "") or "").strip().lower()
    if source == "compact" and not st.get("compacted"):
        begin_recovery(st, cwd)  # PreCompact did not run (or its state was lost): impose the same obligations
    if st.get("state_recovered") == "corrupt" and not st.get("compacted"):
        begin_recovery(st, cwd)
        st["compaction_announced"] = True
    if st.get("compacted"):
        reload_str = ", ".join(st.get("needs_reload", [])) or "record-keeping"
        scope = resolve_workstream_scope(cwd, st) or "unbound"
        msg = (
            f"Compaction occurred (agent={agent_id}, scope={scope}). "
            f"Mention compaction in 1 line (\"{NOTICE_EXAMPLE}\"), reload skills [{reload_str}], and re-read records/ "
            f"(STATE.md + REGRESSIONS.md) before acting or stating status. Outstanding: "
            f"{'; '.join(recovery_obligations(st, announce=True)) or 'none'}."
        )
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": msg[:2800]}}))
        return 0

    # Fresh thread startup / resume boot pointer (BUG-4 fix, <=1 KB, zero lockout)
    host = detect_host()
    note = host_coverage_note(host)
    if note:
        diag("HOST_UNSUPPORTED" if host.startswith("unknown:") else "HOST_EXPERIMENTAL", note)
    if not rk_enabled(cwd) and note:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": note[:1000]}}))
        return 0
    if rk_enabled(cwd):
        scope = resolve_workstream_scope(cwd, st)
        if scope:
            boot_target = f"records/workstreams/{scope}/STATE.md and records/workstreams/{scope}/REGRESSIONS.md"
        elif has_records_dir(cwd):
            boot_target = "records/REGISTRY.md, records/REGRESSIONS.md, and records/WORK_LEDGER.csv"
        else:
            boot_target = "the Standing Records Thread / owning workstream threads (no local repo in Coordinator)"
        msg = (
            f"[rk-guard boot] Chat-memory & workstream records layer. "
            f"Before status claims, questions, or edits, check {boot_target} and cite SOURCE: records@<branch>:<sha>. "
            f"Records and chat posts are history: before stating the state of a repo, PR, release, deploy or CI, "
            f"check that system live in this session (REG-055)."
        )
        if note:
            msg = msg + " " + note
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": msg[:1000]}}))
    return 0


def stamp_check(st: dict, cwd: str, scope_of: str | None) -> None:
    st["last_check_utc"] = utc_iso()
    st["last_check_sha"] = get_git_head(cwd)
    st["last_check_scope"] = scope_of or "shared"


def handle_posttool(ev: dict, st: dict, session_id: str, agent_id: str, cwd: str, mode: str) -> int:
    tool = str(ev.get("tool_name", "") or "")
    ti = ev.get("tool_input") if isinstance(ev.get("tool_input"), dict) else {}
    ok = observation(ev)

    if mode == "observe" or os.environ.get("RK_LOG_TOOLS") == "1":
        log_tool_discovery("PostToolUse", session_id, tool, ti)

    if tool not in POST_MSG_TOOLS and st.get("soft_blocks"):
        st["soft_blocks"] = {}

    if ok is None and (tool in FILE_TOOLS or tool in OTHER_TOOLS or is_thread_read_tool(tool)):
        st["unverified_observations"] = int(st.get("unverified_observations") or 0) + 1
        log_audit({"action": "UNVERIFIED_OBSERVATION", "tool": tool, "session_id": session_id,
                   "agent_id": agent_id})

    # Track Skill loads
    if tool == "Skill" and ok:
        sk = str(ti.get("skill") or ti.get("name") or "").strip()
        if sk:
            if sk not in st["active_skills"]:
                st["active_skills"].append(sk)
            if sk in st["needs_reload"]:
                st["needs_reload"].remove(sk)

    # Track file reads/writes of records/ and safe workstream binding (BUG-1 fix)
    if tool in FILE_TOOLS or tool in MUTATING_TOOLS:
        path_val = str(ti.get("file_path") or ti.get("path") or ti.get("pattern") or "")
        if RECORD_FILE_RE.search(path_val) and ok:
            m_ws = WORKSTREAM_PATH_RE.search(path_val)
            stamp_check(st, cwd, m_ws.group(1).lower() if m_ws else None)
            rel = rel_record_path(path_val, cwd)
            if rel and tool in READ_TOOLS:
                satisfy_records(st, rel)

        # Detect Standing Records Thread / multi-workstream sweeper automatically on reads
        if tool not in MUTATING_TOOLS and not explicit_workstream_scope(cwd):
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
        if RECORD_CMD_RE.search(cmd):
            m_ws = WORKSTREAM_PATH_RE.search(cmd)
            stamp_check(st, cwd, m_ws.group(1).lower() if m_ws else None)
            for req in st.get("records_required") or []:
                if req.startswith("records/") and req in cmd:
                    satisfy_records(st, req)

    # REG-055: track live checks of external systems. A thread read is never one.
    if ok and ((tool == "Bash" and LIVE_CHECK_CMD_RE.search(str(ti.get("command") or "")))
               or (tool.startswith("mcp__") and is_live_check_tool(tool) and not is_thread_read_tool(tool))):
        st["last_live_check_utc"] = utc_iso()

    # Track Coordinator thread reads
    if is_thread_read_tool(tool) and ok:
        st["last_thread_read_utc"] = utc_iso()
        if "thread:" in (st.get("records_required") or []) and "thread:" not in st.setdefault("records_reread", []):
            st["records_reread"].append("thread:")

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


def check_reply_text(text: str, cwd: str, st: dict, mode: str, ev_meta: dict) -> int:
    # Gate 1A (REG-046): after compaction an owner message waits for every recovery step. Until the skills are
    # reloaded and the scoped records re-read, only a dedicated compaction notice may go out; after that, the
    # first owner message must say the context was compacted unless a notice already did.
    pending = recovery_obligations(st)
    announces = False
    if pending:
        if not is_compaction_notice(text, st):
            return block_or_observe(
                mode, "COMPACTION_MESSAGE_LOCK",
                f"Compaction occurred; recovery is incomplete: {'; '.join(recovery_obligations(st, announce=True))}. "
                "Until the skills are reloaded and the records re-read, the only message that may go to the owner "
                f"is a standalone recovery notice of one line (at most {NOTICE_MAX_CHARS} characters) that announces "
                "the compaction and the reload or re-read and nothing else, for example: "
                f"\"{NOTICE_EXAMPLE}\"", ev_meta, hard=True)
        announces = True
    elif not st.get("compaction_announced", True):
        if not COMPACTION_ANNOUNCE_RE.search(text):  # REG-052: "the compact version" is not an announcement
            return block_or_observe(mode, "COMPACTION_ANNOUNCE",
                                    "Compaction occurred. Say in one line of this message that the context was "
                                    "compacted.", ev_meta, hard=True)
        announces = True
    rc = check_reply_gates(text, cwd, st, mode, ev_meta)
    if rc == 0 and announces:
        st["compaction_announced"] = True  # only a message that passed every gate counts as the notice
    return rc


def check_reply_gates(text: str, cwd: str, st: dict, mode: str, ev_meta: dict) -> int:
    if not rk_enabled(cwd):
        return 0

    # Gate 2A: Reconciled / accepted Q&A claims MUST cite a structured owning-thread receipt (08_PROTOCOL, RK-039)
    if claims_reconciled(text) and not (ANSWER_ACCEPTED_RE.search(text) or ROUTE_RECEIPT_RE.search(text)):
        return block_or_observe(
            mode, "RECEIPT_REQUIRED",
            "Cannot claim routed Q&A is reconciled/accepted without quoting "
            "ANSWER_ACCEPTED(QID,version,owner,remaining,receipt_ref) or the route_answer.py "
            "'RECEIPT <workstream>/<QID> v<N> RECONCILED <ref>' line (08_MINIMAL_OPERATIONAL_PROTOCOL).",
            ev_meta, hard=True)

    # Gate 2C: Anti-T1 DONE check (RK-037): structured item IDs block; ambiguous wording is advisory only
    scope = resolve_workstream_scope(cwd, st)
    if re.search(r"\b(please|you need to|still need to|finish|complete|run|do)\b", text, re.I) and not re.search(
            r"\b(already done|marked done|completed)\b", text, re.I):
        blocking, advisory = match_done_items(text, cwd, scope)
        if blocking:
            label, why = blocking[0]
            return block_or_observe(
                mode, "DONE_ITEM_REASK",
                f"Reply instructs owner to act on {why}, which is marked DONE in STATE.md. Check STATE.md "
                "and remove or clarify.", ev_meta, hard=False, st=st, incident=text)
        for label, why in advisory[:3]:
            advise("DONE_ITEM_POSSIBLE", f"{why}. If the reply re-asks finished work, check STATE.md first.",
                   ev_meta)

    # Gate 2D (REG-055): a claim about a live system's state needs a live check of that system in this session.
    # Records, a thread or the project chat are history and never count. "not checked yet" says so honestly.
    if (LIVE_STATE_CLAIM_RE.search(text) and not re.search(r"\bnot checked yet\b", text, re.I)
            and not is_fresh(st.get("last_live_check_utc"))):
        return block_or_observe(
            mode, "LIVE_STATE_UNCHECKED",
            "The reply states the state of a live system (repository, pull request, release, deployment or CI). "
            "Records and chat posts are history: check the system itself now (gh api, gh pr view, git ls-remote, "
            "or a GitHub tool) and say what you checked, or say 'not checked yet' and name the record you went by.",
            ev_meta, hard=False, st=st, incident=text)

    # Gate 2B: Anti-T1 unchecked status / next-step / owner-question gate
    needs_evidence = bool(STATUS_CLAIM_RE.search(text)) or ("?" in text and len(text.strip()) > 30)
    if not needs_evidence:
        return 0
    if re.search(r"\bnot checked yet\b", text, re.I):
        return 0

    if has_records_dir(cwd):
        fresh_check = is_fresh(st.get("last_check_utc"))
        if fresh_check and scope and st.get("last_check_scope") not in (scope, "shared", None):
            fresh_check = False  # RK-036: a check of another workstream says nothing about this one
        has_cite = bool(SOURCE_CITATION_RE.search(text))
        if not fresh_check or not has_cite:
            return block_or_observe(
                mode, "UNCHECKED_STATUS_OR_QUESTION",
                "Run ask_once_check.sh / read records/ first and cite 'SOURCE: records@<branch>:<sha>' (or say "
                "'not checked yet').", ev_meta, hard=False, st=st, incident=text)
        m = SOURCE_REF_RE.search(text)
        if m:
            cited = m.group(2).lower()
            known = [s.lower() for s in (st.get("last_check_sha"), get_git_head(cwd)) if s]
            if known and not any(k.startswith(cited) or cited.startswith(k) for k in known):
                return block_or_observe(
                    mode, "SOURCE_REVISION_MISMATCH",
                    f"The reply cites records@{m.group(1)}:{cited}, but the records were read at "
                    f"{known[0]}. Cite the revision you actually read (or re-read).", ev_meta, hard=False, st=st,
                    incident=text)
    else:
        # No-repo Coordinator mode
        fresh_thread = is_fresh(st.get("last_thread_read_utc"))
        has_cite = bool(SOURCE_CITATION_RE.search(text))
        if not fresh_thread or not has_cite:
            return block_or_observe(
                mode, "COORDINATOR_UNCHECKED_REPLY",
                "Coordinator has no local repo: read the Standing Records Thread / owning worker first and quote its "
                "SOURCE:/PRE-ASK CHECK RUN/ANSWER_ACCEPTED line, or say 'not checked yet'.",
                ev_meta, hard=False, st=st, incident=text)
    return 0


def check_dispatch_payload(ti: dict, mode: str, ev_meta: dict) -> int:
    """Gate 4: Block sending a combined multi-workstream payload into one worker thread."""
    payload = json.dumps(ti, ensure_ascii=False)
    slugs = {m.group(1).lower() for m in WORKSTREAM_PATH_RE.finditer(payload)}
    if len(slugs) >= 2:
        return block_or_observe(
            mode, "COMBINED_WORKSTREAM_DISPATCH",
            f"Refusing combined multi-workstream dispatch ({', '.join(sorted(slugs))}). Send one scoped message per "
            "owning thread (08_MINIMAL_OPERATIONAL_PROTOCOL).", ev_meta, hard=True)
    qid_prefixes = {m.group(1).upper() for m in re.finditer(r"\b([A-Z]{2,8})-Q\d+\b", payload)}
    if len(qid_prefixes) >= 2:
        return block_or_observe(
            mode, "COMBINED_QID_DISPATCH",
            f"Refusing worker dispatch containing QIDs from multiple workstreams ({', '.join(sorted(qid_prefixes))}). "
            "Split into one message per owner.", ev_meta, hard=True)
    return 0


def check_workstream_scope(tool: str, ti: dict, cwd: str, st: dict, mode: str, ev_meta: dict) -> int:
    """Gate 5: Hard-block a bound worker thread from accessing another workstream's files."""
    scope = resolve_workstream_scope(cwd, st)
    if not scope:
        return 0
    blob = json.dumps(ti, ensure_ascii=False)
    found = {m.group(1).lower() for m in WORKSTREAM_PATH_RE.finditer(blob)}
    foreign = sorted(s for s in found if s != scope)
    if foreign:
        return block_or_observe(
            mode, "WORKSTREAM_SCOPE_VIOLATION",
            f"Thread is bound to workstream '{scope}'; access to foreign workstream(s) {foreign} is blocked.",
            ev_meta, hard=True)
    return 0


def _remaining(deadline: float) -> float:
    return deadline - time.monotonic()


def check_bash_command(cmd: str, cwd: str, st: dict, mode: str, ev_meta: dict) -> int:
    """Gate 6: One-way doors (no escape hatch) + commit integrity via the validator and privacy_check.py."""
    owner_go = os.environ.get("RK_OWNER_GO") == "1"

    if DANGEROUS_RM_RE.search(cmd):
        return block_or_observe(mode, "ONE_WAY_DOOR_RM", "Blocked destructive 'rm -rf /' command.", ev_meta, hard=True)

    if not owner_go:
        if pushes_protected_branch(cmd) or GIT_PUSH_FORCE_RE.search(cmd):
            return block_or_observe(
                mode, "ONE_WAY_DOOR_PUSH",
                "Direct push to main/master or force-push is blocked. Push to a feature branch and open a PR for "
                "owner merge.", ev_meta, hard=True)
        if GH_PR_MERGE_RE.search(cmd):
            return block_or_observe(
                mode, "ONE_WAY_DOOR_MERGE",
                "gh pr merge is blocked without explicit owner go (set RK_OWNER_GO=1 only after owner approval, or "
                "let owner click Merge).", ev_meta, hard=True)

    if not (GIT_COMMIT_RE.search(cmd) and cwd):
        return 0
    checker = Path(cwd) / "records" / "tools" / "check_records.sh"
    privacy = Path(cwd) / "records" / "tools" / "privacy_check.py"
    bundled = bundled_validator()
    use_bundled = bundled is not None and (Path(cwd) / "records" / "rk-config.json").is_file()
    if not (use_bundled or checker.is_file()):
        return 0
    # RK-043: one deadline for every step, inside the 25 s PreToolUse timeout with a processing margin.
    deadline = time.monotonic() + COMMIT_CHECK_BUDGET_S
    # The bundled validator checks the exact candidate snapshot: the staged index, or the working tree for
    # `git commit -a` (which stages tracked changes at commit time). REG-045 (Codex B4): no earlier result is
    # reused. A staged tree hash does not cover the working tree (`git commit -a`, the privacy scan), the clock
    # (deadlines) or branch state, so every commit attempt runs every check.
    st.pop("last_records_check_tree", None)  # left by the old cache in existing state files; never read
    snap = "worktree" if COMMIT_ALL_RE.search(cmd) else "index"
    if use_bundled:
        argv = [sys.executable, "-I", str(bundled[0]), "check", "--snapshot", snap]
        label = f"rk_validate.py ({snap} snapshot)"
    else:
        argv = ["bash", str(checker)]
        label = "records/tools/check_records.sh"
    steps = [(argv, label, "RECORDS_CHECK_FAILED")]
    if privacy.is_file():
        steps.append(([sys.executable, "-I", str(privacy)], "records/tools/privacy_check.py", "PRIVACY_CHECK_FAILED"))
    for i, (args, lab, fail_code) in enumerate(steps):
        left = _remaining(deadline)
        # keep a share of the budget for the steps after this one
        budget = left / (len(steps) - i) if i < len(steps) - 1 else left
        if budget < MIN_STEP_S:
            return block_or_observe(
                mode, "RECORDS_CHECK_INCOMPLETE",
                f"git commit blocked: no time left to run {lab} inside the hook deadline "
                f"({COMMIT_CHECK_BUDGET_S:g}s); run it by hand, then commit.", ev_meta, hard=True)
        try:
            r = subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=budget)
        except subprocess.TimeoutExpired:
            return block_or_observe(
                mode, "RECORDS_CHECK_INCOMPLETE",
                f"git commit blocked: {lab} did not finish within {budget:.1f}s of the hook deadline; the validation "
                "is incomplete, not passed.", ev_meta, hard=True)
        except OSError as e:
            return block_or_observe(mode, "RECORDS_CHECK_ERROR",
                                    f"git commit blocked: could not run records checks ({e}).", ev_meta, hard=True)
        if r.returncode != 0:
            lines = (r.stderr or r.stdout or f"{lab} failed").strip().splitlines() or [f"{lab} failed"]
            errs = [ln for ln in lines if ln.startswith("ERROR")]
            tail = (errs[0] if errs else lines[-1])[:200]
            if fail_code == "RECORDS_CHECK_FAILED":
                msg = f"git commit blocked because {lab} failed (exit {r.returncode}): {tail}"
            else:
                msg = f"git commit blocked because {lab} failed: {tail}"
            return block_or_observe(mode, fail_code, msg, ev_meta, hard=True)
    return 0


def handle_pretool(ev: dict, st: dict, session_id: str, agent_id: str, cwd: str, mode: str) -> int:
    tool = str(ev.get("tool_name", "") or "")
    ti = ev.get("tool_input") if isinstance(ev.get("tool_input"), dict) else {}
    ev_meta = {"session_id": session_id, "agent_id": agent_id, "tool": tool}

    if mode == "observe" or os.environ.get("RK_LOG_TOOLS") == "1":
        log_tool_discovery("PreToolUse", session_id, tool, ti)

    # Gate 1B: Post-compaction lockout on mutating tools until EVERY recovery obligation is met (RK-031)
    obligations = recovery_obligations(st)
    if obligations and tool in MUTATING_TOOLS:
        return block_or_observe(
            mode, "COMPACTION_RELOAD_LOCK",
            f"Compaction occurred; recovery is incomplete: {'; '.join(obligations)} before calling {tool}.",
            ev_meta, hard=True)

    # Gate 2: Cloud reply gate (both cloud threads AND Project Coordinator)
    if tool in POST_MSG_TOOLS:
        text = str(ti.get("text", "") or "")
        return check_reply_text(text, cwd, st, mode, ev_meta)

    # Gate 3: Pre-ask decision card gate. A decision card is an owner message: it waits for every recovery step.
    # The notice is required first only where owner messages are tool calls the hook can see (REG-046).
    if tool in DECISION_TOOLS:
        if obligations:
            return block_or_observe(
                mode, "COMPACTION_PREASK_LOCK",
                f"Recovery is incomplete ({'; '.join(obligations)}) before asking owner decisions.",
                ev_meta, hard=True)
        if not st.get("compaction_announced", True) and owner_messages_are_tool_calls():
            return block_or_observe(
                mode, "COMPACTION_ANNOUNCE",
                "Compaction occurred. Send the one-line compaction notice before a decision card.", ev_meta, hard=True)
    if tool in DECISION_TOOLS and rk_enabled(cwd):
        fresh = is_fresh(st.get("last_check_utc")) or is_fresh(st.get("last_thread_read_utc"))
        if not fresh:
            return block_or_observe(
                mode, "PREASK_CHECK_REQUIRED",
                "Run ask_once_check.sh / check records/ (or check Standing Records Thread) before asking owner a "
                "decision.", ev_meta, hard=False, st=st, incident=json.dumps(ti, sort_keys=True))

    # Gate 4: Coordinator dispatch gate (no combined multi-workstream payloads)
    if is_thread_send_tool(tool):
        rc = check_dispatch_payload(ti, mode, ev_meta)
        if rc != 0:
            return rc

    # Gate 5: Workstream file-scope lock (Read/Write/Edit/Glob/Grep/Bash)
    if tool in FILE_TOOLS or tool in MUTATING_TOOLS or tool == "Bash":
        rc = check_workstream_scope(tool, ti, cwd, st, mode, ev_meta)
        if rc != 0:
            return rc

    # Gate 6: Bash one-way doors & commit integrity
    if tool == "Bash":
        return check_bash_command(str(ti.get("command", "") or ""), cwd, st, mode, ev_meta)
    return 0


def handle_stop(ev: dict, st: dict, session_id: str, agent_id: str, cwd: str, mode: str) -> int:
    if os.environ.get("CLAUDE_CODE_REMOTE") == "true":
        return 0
    if ev.get("stop_hook_active"):
        return 0
    last_msg = str(ev.get("last_assistant_message", "") or "")
    if not last_msg:
        return 0
    ev_meta = {"session_id": session_id, "agent_id": agent_id, "tool": "Stop"}
    return check_reply_text(last_msg, cwd, st, mode, ev_meta)


def main() -> int:
    if sys.argv[1:] == ["--compat"]:
        print(json.dumps({"matrix_version": COMPAT_MATRIX_VERSION, "hook_version": HOOK_VERSION,
                          "detected_host": detect_host(), "hosts": HOSTS}, indent=2))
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
    if event not in ("PreCompact", "SessionStart", "PostToolUse", "PreToolUse", "Stop"):
        return 0
    if event in ("PreToolUse", "PostToolUse") and not is_relevant_tool(str(ev.get("tool_name", "") or "")):
        return 0  # optimization 1 backstop: no state load, no write
    session_id = str(ev.get("session_id", "default") or "default")
    agent_id = str(ev.get("agent_id", "main") or "main")
    cwd = str(ev.get("cwd", "") or os.getcwd())

    with StateTxn(session_id, agent_id) as txn:
        st = txn.st
        if txn.outcome == "corrupt" and event != "SessionStart":
            begin_recovery(st, cwd)
            st["compaction_announced"] = True  # nothing to announce; the records must still be re-read
            if not st["records_required"]:
                st["compacted"] = False
        if event == "PreCompact":
            rc = handle_precompact(ev, st, session_id, agent_id, cwd)
        elif event == "SessionStart":
            rc = handle_session_start(ev, st, session_id, agent_id, cwd)
        elif event == "PostToolUse":
            rc = handle_posttool(ev, st, session_id, agent_id, cwd, mode)
        elif event == "PreToolUse":
            rc = handle_pretool(ev, st, session_id, agent_id, cwd, mode)
        else:
            rc = handle_stop(ev, st, session_id, agent_id, cwd, mode)
    if rc == 0 and ADVISORIES and event == "PreToolUse":
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse",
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
