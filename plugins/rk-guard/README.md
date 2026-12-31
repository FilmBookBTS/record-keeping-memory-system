# rk-guard 1.0.5

Deterministic, standard-library-only Python 3 hooks and three skills for evidence-backed records in
**Claude Code Projects Beta** (cloud threads and Project Coordinator) and **Claude Code CLI**. **Codex CLI is
experimental**: there is no end-to-end Codex test yet, so nothing is claimed there (set `RK_HOST=codex-cli` and
every session says so). The versioned host matrix is `python3 hooks/rk_guard.py --compat`; the repository's
`docs/COMPATIBILITY.md` explains it.

> **Scope Boundary:** `rk-guard` and `records/` manage chat memory, decisions, regressions, and multi-workstream coordination only. Keep your private project records in a dedicated private Git repository—never mix them into public repositories or production credentials.

## Install
With Claude Code on your computer, one line in a terminal, and then a new session:
```bash
claude plugin install rk-guard --marketplace FilmBookBTS/record-keeping-memory-system
```
On claude.ai, upload the ZIP of a release (**Plugins**, then **Add > Upload plugin**). Use one of the two ways, not both.

It needs Claude Code 2.1.330 or later and Python 3.8 or later, on macOS or Linux.
[Windows isn't supported yet](https://github.com/FilmBookBTS/record-keeping-memory-system/blob/main/docs/COMPATIBILITY.md#windows).
**It works in every repository, also in those without records.** What it refuses there, how to switch it off for one
project, how to update it and what you can set:
[INSTALL.md](https://github.com/FilmBookBTS/record-keeping-memory-system/blob/main/docs/INSTALL.md).

## What's Inside
- `.claude-plugin/plugin.json` — Plugin metadata (`version: 1.0.5`, `engines.claude-code: >=2.1.330`).
- `hooks/hooks.json` — Fail-closed `PreToolUse` (`onFailure: "block"`), `PostToolUse`, `PreCompact`, `SessionStart` (fresh boot + compaction), `UserPromptSubmit`, and `Stop` outside a project. `PreToolUse` runs for every tool; `PostToolUse` only for those that a gate or a tracker uses.
- `hooks/rk_start.sh` and `hooks/rk_start.py` — start the hook with the first Python 3.8 or later of the computer. Without one they refuse every tool call and say how to go on ([how the hooks start](https://github.com/FilmBookBTS/record-keeping-memory-system/blob/main/docs/LIMITATIONS.md#how-the-hooks-start-reg-065)).
- `hooks/rk_guard.py` — the hook engine. `hooks/rk_git.py`, `hooks/rk_shell.py` and `hooks/rk_commit.py` are parts of it, loaded only for a shell or connector call that may push, merge, commit or change a repository; without them such a call is refused. `hooks/rk_merge.py` reads what the owner says in a project about a merge; without it no merge gets through. `hooks/rk_recovery.py` and `hooks/rk_reads.py` are loaded while a session reads its records again after a compaction: they say which calls only read. Without them every other call waits:
  - Per-`(session_id, agent_id)` state isolation
  - Safe Standing Records Thread sweeping (never locks out on read-only sweeps; write-only auto-bind or explicit `.rk_scope`)
  - `DONE` re-ask checks across `records/STATE.md` and `records/workstreams/<slug>/STATE.md`: a structured item ID (`ST-04`) in scope blocks; wording that several items or workstreams share, or an item without an ID, is an advisory note and never blocks
  - Hard-blocks reconciled claims lacking a structured receipt, combined multi-workstream dispatches, foreign workstream access, pushes to `main`, force pushes and merges without the owner's go (`RK_OWNER_GO=1`, or for one merge in a project [their own words](https://github.com/FilmBookBTS/record-keeping-memory-system/blob/main/docs/LIMITATIONS.md#a-merge-by-the-owners-own-words-reg-084)), also in other spellings (`sh -c`, git aliases, `$(...)`, `git push` while `main` is checked out, `gh api`, `curl`; [what it does not see](https://github.com/FilmBookBTS/record-keeping-memory-system/blob/main/docs/LIMITATIONS.md#one-way-doors-reg-067)), changes of a repository's settings or protection, and commits failing the records check or `privacy_check.py`, also when `git commit` is written in another way (repositories with `records/rk-config.json` are checked by the bundled validator on exactly the files that the commit will hold; older ones by their own `check_records.sh`)
  - After a compaction only calls that read may run, in every agent of the session, until the skills are loaded and the records read again. What cannot be restored is told to the owner once, and only their own words "release recovery" end such a recovery
  - `RK_GUARD_MODE=observe|enforce|off`, an MCP tool-name discovery log (keys only, no message bodies), `RK_THREAD_SEND_TOOLS` / `RK_THREAD_READ_TOOLS` pinning, `RK_RECOVERY_READ_TOOLS` for connector tools that may run during a recovery because they only read, and [the other settings](https://github.com/FilmBookBTS/record-keeping-memory-system/blob/main/docs/INSTALL.md#6-settings)
  - `GATES`: for every refusal, whether it is hard, soft or advisory. [LIMITATIONS.md](https://github.com/FilmBookBTS/record-keeping-memory-system/blob/main/docs/LIMITATIONS.md) has the same list in words, and a test compares the two
  - A versioned host compatibility matrix and the build of this copy (`--compat`), `RK_HOST`, and `--seen`, which prints the hook events that have run on this machine
- `hooks/rk_build.py` — names the build of this copy: the SHA-256 of a list of the files that decide what the plugin does. `FILES.sha256` is that list as the release had it, so a copy that was changed later can say so ([what that proves](https://github.com/FilmBookBTS/record-keeping-memory-system/blob/main/docs/LIMITATIONS.md)). `sha256sum -c FILES.sha256` checks it by hand.
- `validator/rk_validate.py` — the canonical records validator (standard library only), byte-identical to the records starter's `records/tools/rk_validate.py`.
- `skills/` — 3 small skills, loaded only when needed:
  - `record-keeping/SKILL.md`
  - `verify-facts/SKILL.md`
  - `roast/SKILL.md` (a 4-part review: strongest case for, top 3 failure modes, verified versus unverified assumptions, the one unanswered hole)
- `REGRESSIONS.md` — the canonical regression register (plugin, starter and repository rows).
- `tests/test_rk_guard.py` — the plugin's test suite. It needs only this folder. `tests/bench_hooks.py` measures hook latency.

## Event Matrix (hook engine 1.0.5)
What each hook event does, and what it does not do (Codex `RK-030`). "Blocks" means the tool call is refused with
exit 2, however often it is tried. "Soft" means that the same text is refused twice; the third attempt passes and is kept
as an `UNRESOLVED` exception. "Advisory" means a note that refuses nothing. "Observes" means state is updated after the
tool ran and nothing is refused.

| Event | Runs for | Injects context | Blocks | Soft and advisory | Observes |
|---|---|---|---|---|---|
| `SessionStart` (fresh) | — | Version and build of this copy, and a boot pointer to the records to read, at most 1 KB | Never | — | Prunes state older than `RK_STATE_TTL_DAYS` (7) |
| `SessionStart` (after compaction) | — | Recovery instructions and the obligations still open for this `(session, agent)`, or that none is | Never | — | Opens recovery if `PreCompact` did not run in the last 15 minutes or its state was lost; otherwise what was loaded since then still counts (`REG-071`) |
| `UserPromptSubmit` | — | What Claude goes on without, when the owner ends a recovery. In a project: which merge the owner asked for or took back | Never | — | The owner's own words "release recovery" while a recovery is open. In a project: the number and repository of a pull request that the owner asks to merge, and when they wrote it (`REG-084`). Nothing else of a prompt is kept |
| `PreCompact` | — | What is due after the compaction, for the summary | Never | — | Opens recovery for this `(session, agent)` only: compaction notice, skill reload, and the scoped `records/` files to re-read |
| `PreToolUse` | `Read`, `Write`, `Edit`, `MultiEdit`, `NotebookEdit`, `Glob`, `Grep`, `Bash`, `Monitor`, `Skill`, `AskUserQuestion`, `SendUserMessage`, `PushNotification`, `mcp__*`. For every other tool it only looks whether a recovery is open | — | After a compaction, every call that may change something, in every agent, until the skills are reloaded and the scoped records re-read (`REG-059`; [what waits](https://github.com/FilmBookBTS/record-keeping-memory-system/blob/main/docs/LIMITATIONS.md)); owner messages and decision cards until every recovery step is done (only a one-line recovery notice may go first: it announces the compaction and the skill reload or records re-read, and nothing else); foreign workstream files; combined multi-workstream dispatch; reconciled claims without a structured receipt; pushes to `main`, force pushes and merges without the owner's go, and changes of a repository's settings or protection, with or without it (`REG-067`; [what it does not see](https://github.com/FilmBookBTS/record-keeping-memory-system/blob/main/docs/LIMITATIONS.md)); commits whose records or privacy checks fail, are missing or do not finish inside one 20 s deadline, or whose files the text leaves open (`REG-058`) | Soft: unchecked status claims, claims about a live system's state (repository, pull request, release, deployment, CI) that no live read of the same resource in this session supports (`REG-055`; a thread, chat or records read never counts; [what counts](https://github.com/FilmBookBTS/record-keeping-memory-system/blob/main/docs/LIMITATIONS.md)), re-asks of a `DONE` item named by its ID, citations that do not match the last checked revision or workstream. Advisory only (never blocks): wording that may refer to a `DONE` item | — |
| `PostToolUse` | The tools named above | Why something does not count as loaded or read again, and that a recovery is over | Never | — | A successful `Read` of a required records file or a Bash call that printed it, a successful records check, skill loads, what a live read returned (one plain `gh api` GET of a `repos/OWNER/REPO/...` path, or a GitHub connector read that names the owner, repository and number; `RK_LIVE_CHECK_TOOLS` adds pull-request tools with other names), and that a merge the owner asked for is done. A failed or unrecognised result never counts as success |
| `Stop` (outside a project) | — | — | The final reply, by the same reply checks as `PreToolUse`, once per turn (a second stop in the same turn is not checked). The refusal asks for the whole reply again | Same as `PreToolUse` | — |

State lives in `RK_STATE_DIR` (else `$XDG_STATE_HOME/rk-guard`, else `~/.local/state/rk-guard`) as `0600` files in a
`0700` directory. It is written under a per-session lock with atomic replacement, and only when its content changed.
Problems are printed as `RK_GUARD_DIAG[CODE]` lines on stderr (`STATE_UNAVAILABLE`, `STATE_CORRUPT`,
`STATE_LOCK_TIMEOUT`, `STATE_DIR_UNSAFE`, `AUDIT_UNAVAILABLE`, `GIT_UNAVAILABLE`). Corrupt state is quarantined and
recovery is required again. The plugin gives early feedback only: protected branches and required CI checks on the
host remain the authoritative controls.

## Run Tests
```bash
python3 -I tests/test_rk_guard.py
python3 -I tests/bench_hooks.py      # median and p95 per hook event on this machine
```
Measured on 2026-12-28 (Linux, 4 vCPU, Python 3.13): median 54–68 ms and p95 55–70 ms per hook call, most of it
Python start-up, and 285 ms for the checks before a commit. There is no "under 50 ms" guarantee.
