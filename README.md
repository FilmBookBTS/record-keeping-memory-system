<p align="center">
  <img src="docs/images/readme/hero.svg" alt="Record-Keeping Memory System: ask once, recover from the record. A terminal replays real output of the 1.0.5 tools on invented data: the pre-ask check finds that question ST-Q1 was already answered and reconciled; rk-guard refuses a reply that asks the owner to redo ST-01, which is marked DONE; the records checker prints PASS." width="100%">
</p>

<p align="center">
  <a href="CHANGELOG.md"><img src="https://img.shields.io/badge/version-rk--guard_1.0.5-1D4ED8?style=flat" alt="Version: rk-guard 1.0.5" height="20"></a>
  &nbsp;
  <a href="https://github.com/FilmBookBTS/record-keeping-memory-system/actions/workflows/ci.yml"><img src="https://github.com/FilmBookBTS/record-keeping-memory-system/actions/workflows/ci.yml/badge.svg" alt="CI" height="20"></a>
  &nbsp;
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-16A34A?style=flat" alt="MIT license" height="20"></a>
  &nbsp;
  <a href="docs/INSTALL.md"><img src="https://img.shields.io/badge/Claude_Code-plugin-0B1B3F?style=flat" alt="Claude Code plugin" height="20"></a>
  &nbsp;
  <a href="chat-edition/README.md"><img src="https://img.shields.io/badge/claude.ai-chat_edition-0B1B3F?style=flat" alt="Chat edition for claude.ai" height="20"></a>
  &nbsp;
  <a href="#does-it-work"><img src="https://img.shields.io/badge/offline_tests-668_of_668-16A34A?style=flat" alt="Offline tests: 668 of 668 pass" height="20"></a>
</p>

<p align="center">
  Durable, evidence-backed memory for long-running AI projects, where many chats and one human owner share the work.<br>
  Decisions, status, open questions and the owner's own words live in plain files in a private repository,<br>
  and the <code>rk-guard</code> plugin blocks the mistakes a prompt alone does not stop.
</p>

<p align="center">
  <a href="#get-started"><b>Get started</b></a>
  &nbsp;&nbsp;&nbsp;
  <a href="#see-it-work"><b>See it work</b></a>
  &nbsp;&nbsp;&nbsp;
  <a href="#does-it-work"><b>Results</b></a>
  &nbsp;&nbsp;&nbsp;
  <a href="#how-it-works"><b>How it works</b></a>
  &nbsp;&nbsp;&nbsp;
  <a href="#limitations"><b>Limitations</b></a>
  &nbsp;&nbsp;&nbsp;
  <a href="docs/EVOLUTION.md"><b>Evolution</b></a>
</p>

> [!NOTE]
> **Status:** release 1.0.5 (`rk-guard` 1.0.5, records starter 1.0.5, chat edition 1.0.5; 2026-12-31). Zero external runtime dependencies (Python 3 standard library and POSIX bash). All 668 offline tests pass (see [Does it work?](#does-it-work)). Supported hosts: Claude Code Projects Beta and Claude Code CLI; claude.ai chat is prompt-only; Codex CLI is experimental ([compatibility matrix](docs/COMPATIBILITY.md)). Maintained by Polyperchon LLC, an independent publisher; this project is not made or endorsed by Anthropic or OpenAI.

**New in 1.0.5:** in a Claude Code Project you can tell Claude to merge. Write "merge PR 12", or choose it on a card, and rk-guard lets that one pull request through, once. Questions, conditions, quotations and other people's words open nothing; every other merge, a push to `main` and a force push stay refused ([how it works](docs/INSTALL.md#merge-by-your-own-words)). Since 1.0.4, rk-guard reads shell commands the way a shell does, so other spellings of a push or a merge are refused too. In a repository with records it checks the exact files that a commit will hold. After a compaction, changes wait until the skills and the records are loaded again. Every number in a status sentence is checked. On GitHub, the tools of `main` judge a pull request, not its own copies. What the hooks still do not see: [docs/LIMITATIONS.md](docs/LIMITATIONS.md).

<details>
<summary><b>Contents</b></summary>

- [What it does](#what-it-does)
- [See it work](#see-it-work)
- [Does it work?](#does-it-work)
- [How it works](#how-it-works)
- [Get started](#get-started)
  - [Which version is for you?](#which-version-is-for-you)
  - [Use it in Claude Code Projects](#use-it-in-claude-code-projects)
  - [Use it in Claude Code](#use-it-in-claude-code)
  - [Use it in Claude chats (no coding)](#use-it-in-claude-chats-no-coding)
- [Requirements](#requirements)
- [Limitations](#limitations)
- [Files](#files)
- [Evolution and credits](#evolution-and-credits)
- [Help and contributing](#help-and-contributing)
- [Changelog and license](#changelog-and-license)

</details>

## What it does

Long-running AI projects break in two predictable ways:

1. **Memory loss and silent drift.** A conversation compacts or hits its length limit, and the next one starts without the earlier decisions, rejected ideas, files and half-finished audit fixes. Summaries drop the exact words the owner approved.
2. **Cross-workstream contamination.** When one Coordinator manages several brands or projects, one workstream's answers can leak into another worker's context or records.

This system replaces prompt reminders and lossy summaries with **three deterministic layers**: a private Git repository of records, fail-closed Claude Code hooks, and GitHub Actions CI.

| Word | Meaning |
|---|---|
| **Records** | The `records/` folder in your private repository: status ledger, decision log with the owner's verbatim words, regression ledgers and check logs. |
| **Owner** | The person who makes the decisions. Only the owner's own words count as a decision. |
| **Workstream** | One project or brand under `records/workstreams/<slug>/`. A worker thread bound to one workstream is hook-locked out of the other workstreams' files. |
| **Rapid Fire** | Answering several workstreams' open questions in one turn. The Coordinator echoes a clean split and waits for a one-word `"go"` before it dispatches anything. |
| **`rk-guard`** | The Claude Code plugin: `PreToolUse`, `PostToolUse`, `PreCompact`, `SessionStart` and local `Stop` hooks plus three skills (`record-keeping`, `verify-facts`, `roast`). |
| **Two editions** | The Claude Code plugin with the starter repository, and a **chat edition** for Claude chats, which is the skills' instructions alone (no hooks). |

## See it work

https://github.com/user-attachments/assets/4c7a66b4-e7c3-4192-9260-2c93ee73cfed

<p align="center"><sub>60-second walkthrough · <a href="https://github.com/FilmBookBTS/record-keeping-memory-system/releases/latest"><b>Download rk-guard 1.0.5 (Latest Release)</b></a> · <a href="#get-started"><b>Get started &amp; install guide ↓</b></a></sub></p>

<p align="center">
  <img src="docs/images/readme/demo.svg" alt="Replay of a recorded session with invented data. A new chat in the example-store workstream wants to ask the owner which payment provider to use. The pre-ask check finds question ST-Q1, already answered and reconciled, so the chat applies that answer instead of asking; it says its coverage was incomplete because no owner-message index exists. The routing status shows two questions still outstanding and the receipt for ST-Q1. rk-guard then refuses a drafted reply that asks the owner to redo ST-01, which is marked DONE, with exit code 2." width="100%">
</p>

<p align="center"><sub>An animated replay of real output from the 1.0.5 tools on a throwaway repository with invented data (<a href="tools/demo_fixture.py">tools/demo_fixture.py</a>), shortened where marked with "…". It is not a screen recording. Full session: <a href="docs/examples/demo-session.txt">docs/examples/demo-session.txt</a>, recorded by <a href="tools/record_demo.py">tools/record_demo.py</a>. Station-by-station walkthrough: <a href="https://filmbookbts.github.io/record-keeping-memory-system/">the walkthrough page</a>.</sub></p>

**Before and after.**

<table>
<tr>
<th width="50%">Without <code>rk-guard</code></th>
<th width="50%">With <code>rk-guard</code> and <code>records/</code></th>
</tr>
<tr>
<td valign="top">

- A long thread compacts or ends, and the next chat starts blank and re-asks settled questions.
- A combined multi-project answer can carry context from project A into project B.
- An audit task with two parts is marked "Done" after only one part ships.
- Agents report status from stale memory without checking files or commits.
- You copy status updates by hand across 10 to 15 separate chats.

</td>
<td valign="top">

- After compaction, everything that may change something waits until the skills are reloaded and the scoped records are re-read: edits, shell commands, connectors and other agents, in every agent of the session. Calls that only read go on. One compaction asks for this recovery once. The first message to the owner must still say that the context was compacted (a one-line notice such as "Context was compacted; reloading skills and re-reading records before continuing.").
- Rapid Fire **echoes a clean split and waits for `"go"`**; each worker's dispatch carries only `"go"` and its own quote, and a bound worker is hook-locked to `records/workstreams/<slug>/`. This isolates the dispatch and the records, not the worker's whole context ([details](docs/LIMITATIONS.md#the-go-protocol-what-is-and-is-not-isolated-codex-35)).
- `check_records.sh` blocks multi-finding rows, missing `[A1]`/`[A2]` evidence, unquoted decisions and evidence that changed since its recorded review (SHA-256 `verified_digest`) in CI.
- Every status report cites `SOURCE: records@<branch>:<sha>` or says "not checked yet". A claim about a live system (a repository, pull request, release, deployment or CI) also needs a read of that same system in the session, and the read must support it (soft hook gate, `REG-055`). Each number in a sentence, a list or a table is checked, in the repository that the sentence names for it. "Not checked yet" excuses only the statement it stands in or right behind.
- A check of the records is due every three days. A daily scheduled task starts it, or the owner does, with `BY HAND` in the file instead of the id of a task. A report counts only when it names the version and the commit that passed, and the check on GitHub fails when the last accepted report is five days old.

</td>
</tr>
</table>

## Does it work?

All suites run offline with no external dependencies and build their fixtures in throwaway temporary folders. Counts are the published 1.0.5 results, frozen in [docs/examples/test-results-1.0.5.json](docs/examples/test-results-1.0.5.json). Code changed since that release may have more tests: [tools/record_results.py](tools/record_results.py) records them in [docs/examples/test-results-candidate.json](docs/examples/test-results-candidate.json), marked unpublished.

| Suite | What it checks | Result |
|---|---|---|
| [`plugins/rk-guard/tests/test_rk_guard.py`](plugins/rk-guard/tests/test_rk_guard.py) | Which commands a shell text really runs, and what they push, merge, change or commit (compared with a real bash and a real git); one recovery for each compaction, and that changes wait until it is done; claims about GitHub and the records in whole sentences, lists and tables; every finding of a reply in one refusal; questions and folders of one workstream only in each message to a worker; receipts; finished items; the start without Python; the fingerprint of the build; state and privacy. Needs only the plugin folder | **485 of 485 pass** |
| [`starter-template/records/tools/tests/test_starter_tools.py`](starter-template/records/tools/tests/test_starter_tools.py) | Starter works on any date; the validator and its versions; identity of evidence; strict proof of finished items; the scheduled check and its log; settings and files that are missing; the pre-ask check; receipts; the index of owner messages; the form of all records; the privacy check; D-185 rules 1, 2 and 4. Needs only the starter | **123 of 123 pass** |
| [`tests/test_repository.py`](tests/test_repository.py) | Identical skills and validator copies; every regression row names a real test; one version everywhere; the guides name real commands and settings; the records check on GitHub with the tools of `main`; the release build and its list of files; docs and pictures; these counts | **60 of 60 pass** |
| `check_records.sh` and `privacy_check.py` on the starter template | The starter's own records pass the checks it ships, on Dec 12, 14, 15 and a year later | `PASS` (uninitialized: no deadlines until `rk_validate.py init`) |
| Seventeen live trials in Claude Code 2.1.358 (Linux, 2026-12-29) | Commits, merges, status reports, compactions, a second agent and a lost skill in real sessions | All seventeen went as intended with the code of 1.0.4. An earlier round had shown a flaw in how "not checked yet" was read, and it is corrected. In these trials `gh` and the message tools of a project were stand-ins. Not tried live: Windows, ordinary Claude chats, Codex |
| Fifteen live trials of the merge rule in Claude Code 2.1.358 (Linux, 2026-12-31) | The owner asks for a merge in the chat, on a card or through the coordinator, also where `gh pr` is refused as in a cloud session; "stop" in the middle, a condition, "ask me first", a quotation, a second try, a loop, a helper agent, a push to `main`, words that are not the owner's, and a session outside a Project | All fifteen went as intended with the code of this release. Earlier rounds had shown that some messages led Claude to ask the owner twice or to give up, and they are corrected. `gh`, the GitHub connector and the message tools of a project were stand-ins. Not tried live: a real Claude Code Project |
| Live multi-workstream `"go"` test (Claude Code Projects Beta, 2026-12-10) | Two workstream threads answered through one Rapid Fire turn and a one-word `"go"` | Reported by the project, not reproducible offline: no foreign text in either dispatch and no foreign writes in either pull request; both workers did read the earlier combined turn afterwards, so worker context isolation is not established |

CI reruns the offline tests on every pull request with Python 3.8 and 3.13, and on macOS with its own bash and python3. To run them yourself:

```bash
python3 -I plugins/rk-guard/tests/test_rk_guard.py
python3 -I tests/test_repository.py
cd starter-template
CHECK_BRANCHES=0 bash records/tools/check_records.sh
python3 -I records/tools/privacy_check.py
python3 -I records/tools/tests/test_starter_tools.py
```

<p align="center">
  <img src="docs/images/readme/results.svg" alt="One dot per automated test in rk-guard 1.0.5: rk-guard plugin 485 of 485 pass; records starter 123 of 123 pass; repository 60 of 60 pass." width="100%">
</p>

Hook speed: every hook call starts a new Python process. Measured on 2026-12-29 on a cloud machine with 4 processors, the median was 59–73 ms and p95 64–78 ms per call. A check before a commit takes longer, about half a second in a small repository ([details](docs/LIMITATIONS.md#measured-hook-performance-codex-rk-068)).

## How it works

<p align="center">
  <img src="docs/images/readme/how-it-works.svg" alt="Five steps from left to right: the owner decides in chat; in the same turn the decision is written to the records folder with the owner's words; before asking the owner anything, a check searches every store; before a chat ends it leaves a checkpoint; a new chat verifies the checkpoint against the records, then works. Step 5 ends in one of three results: recovery verified, recovery incomplete with the gaps named, or recovery conflict, which means stop." width="100%">
</p>

1. **Deterministic plugin guardrails ([`plugins/rk-guard/`](plugins/rk-guard/)).**
   - `PreToolUse` (`onFailure: "block"`) enforces per-workstream file-scope locks (write-only auto-bind, while a Standing Records Thread can still sweep), reads a shell command the way a shell does and refuses a push to `main`, a force push, a merge and a change of the repository's settings, also in other spellings (inside `sh -c`, with a full path, with `gh api` or `curl`), except for a merge that the owner asked for in a Project; in a repository with records it checks the exact files that a commit will hold; after a compaction it holds back everything that may change something until recovery is complete; and it refuses (soft) a reply that asks the owner to redo a `DONE` item named by its ID. Wording that may refer to a `DONE` item is only an advisory note.
   - `SessionStart` and `PreCompact` inject a boot pointer of at most 1 KB on fresh threads and open the post-compaction recovery obligations.
   - The event-by-event matrix (what injects context, what blocks, what is advisory, what only observes) is in [docs/LIMITATIONS.md](docs/LIMITATIONS.md#hook-events-one-by-one-codex-rk-030).
   - Three small skills, loaded only when needed: `record-keeping`, `verify-facts` and `roast`.
2. **Private Git records and their scripts ([`starter-template/`](starter-template/)).**
   - **Two-tier regression ledgers:** tier 1 (`records/REGRESSIONS.md`) guards the system itself; tier 2 (`records/workstreams/<slug>/REGRESSIONS.md`) captures per-workstream rules and the owner's draft-versus-final edits through `diff_to_regression.py`.
   - **Integrity CI (`check_records.sh`, which runs `rk_validate.py`, and `privacy_check.py`):** blocks bundled multi-finding rows, partial closures, overdue `due:` items, decisions without the owner's verbatim quote, evidence that changed since its review, broken receipt trails, secrets and any file type outside the reviewed text allowlist. Three of the five D-185 rules are checked by code; the [rule-by-rule matrix](docs/LIMITATIONS.md#d-185-rules-one-by-one-codex-rk-082) says which.
   - **Full-body evidence (`owner_message_index.py`):** detects message bodies cut at 8 KB (`T18`, exit `3` until a `full_bodies=true` replacement that keeps `prev_sha256`) and enforces `--project` isolation. A message id keeps the thread and project it was first indexed under, and a page whose fields disagree or would move an id elsewhere stops the import (exit `4`). A failed input is recorded in the generation and keeps its coverage incomplete until it is read again or given up with `--forget-failed`.
3. **Scheduled audit ([`THREE_DAY_CHECK.md`](starter-template/records/ops/THREE_DAY_CHECK.md)).** It is due every three days, started by a daily scheduled task or by the owner by hand (`BY HAND` in the file). A report counts only when it names the version and the commit that passed, and the check on GitHub fails when the last accepted report is five days old. It inspects production systems and external services read-only and changes nothing there. It runs the checks and test suites and an offline audit that flags oversized `STATE.md` files and stale open questions, writes its report to the records repository on a `claude/` branch and opens a pull request. It never merges.

The full design and why each rule exists: [docs/EVOLUTION.md](docs/EVOLUTION.md). Prompt templates for project instructions and ChatGPT migration: [docs/PROMPT_TEMPLATES.md](docs/PROMPT_TEMPLATES.md).

## Get started

### Which version is for you?

There are three ways to use the system with Claude. They share the same records and rules; they differ in how much is enforced and in how far each one has been tested. Each section below says only what has been tested.

The Claude Code plugin runs on macOS or Linux. Windows isn't supported yet. Not tested on any version: phones, and uploading the chat skills to the Claude app.

| Version | Where it runs | What enforces the rules | Tested so far |
|---|---|---|---|
| [Claude Code Projects](#use-it-in-claude-code-projects) | Claude Code Projects (cloud threads with a Coordinator) | the `rk-guard` hooks, plus CI on your records repository | 1.0.3 in live project threads; 1.0.4 and 1.0.5 not yet run in a Project |
| [Claude Code](#use-it-in-claude-code) | Claude Code on your computer (CLI) | the `rk-guard` hooks, plus CI on your records repository | offline tests, plus live trials in Claude Code 2.1.358 on Linux: seventeen of 1.0.4, and fifteen of the new merge rule of 1.0.5 |
| [Claude chats](#use-it-in-claude-chats-no-coding) | ordinary chats in the Claude app | instructions only (skills); nothing is blocked | in simulation only; not yet tested in the live Claude app |

### Use it in Claude Code Projects

> [!NOTE]
> **Tested so far:** 1.0.3 runs in the threads of this project's own Claude Code Project. 1.0.4 and 1.0.5 have not run in a Project yet; their live trials used the Claude Code CLI. The trials of the merge rule sent the owner's messages in the form that real threads of a Project get.

A Project runs in the cloud. It does not load a copy that was installed with the CLI on your computer, nor one that a repository's `.claude/settings.json` turns on.

1. On claude.ai, open **Plugins** (older menu: **Customize > Plugins**), choose **Add > Upload plugin**, pick [`rk-guard.zip`](https://github.com/FilmBookBTS/record-keeping-memory-system/releases/latest/download/rk-guard.zip) from the release and switch it on. It then works in every session of your account, not only in one Project.
2. Make a **private** repository for your records from [`records-starter.zip`](https://github.com/FilmBookBTS/record-keeping-memory-system/releases/latest/download/records-starter.zip), connect the Project to it, and paste **Template A** from [docs/PROMPT_TEMPLATES.md](docs/PROMPT_TEMPLATES.md) into the Project instructions.
3. The checks of replies need a `records/` folder in the session. A Coordinator without a clone needs a project file `rk_enabled.json` with `{"enabled": true}`, or the variable `RK_GUARD_ENABLED=1`.
4. To update: remove the old copy, upload the new ZIP, then start a new thread.

Full steps (A to D): [docs/INSTALL.md](docs/INSTALL.md), section 1.

### Use it in Claude Code

> [!IMPORTANT]
> **Before you install:** rk-guard works in every repository of a session, not only where records are kept. Everywhere, it refuses Claude a push to `main`, a force push, the merge of a pull request and a change of the repository's settings; the owner does these, or allows the first three with a setting. In a Claude Code Project it also lets a merge through that the owner asked for in the chat. You can switch it off for one project with `claude plugin disable rk-guard@record-keeping-memory-system --scope local`. It works in sessions that start after the install. A records repository made from the 1.0.3 starter needs the new tools right after the update, or its commits are refused: [update a records repository](docs/INSTALL.md#update-a-records-repository). Details: [before you install](docs/INSTALL.md#before-you-install).

1. Install the plugin with one command:
   ```bash
   claude plugin install rk-guard --marketplace FilmBookBTS/record-keeping-memory-system
   ```
   Or, in Claude Code Projects Beta, add [`rk-guard.zip`](https://github.com/FilmBookBTS/record-keeping-memory-system/releases/latest/download/rk-guard.zip) as a plugin.
2. Create a **private** repository for your records from the whole starter ([`records-starter.zip`](https://github.com/FilmBookBTS/record-keeping-memory-system/releases/latest/download/records-starter.zip), or [`starter-template/`](starter-template/): `records/`, its CI workflow, `REVIEW.md`, the pull request template, `.github/CODEOWNERS` and `.gitattributes`), and protect `main` (pull request required, status check `verify-records` required).
3. Initialize it once, then check it from the repository root until it prints `PASS`:
   ```bash
   python3 -I records/tools/rk_validate.py init
   bash records/tools/refresh_sums.sh
   bash records/tools/check_records.sh
   ```
   The first records check is due within three days of `init`; from day four the check fails until one is recorded. How to run it: [`THREE_DAY_CHECK.md`](starter-template/records/ops/THREE_DAY_CHECK.md).
4. Paste **Template A** from [docs/PROMPT_TEMPLATES.md](docs/PROMPT_TEMPLATES.md) into the project's instructions.
5. Start a new thread: plugins load only into threads started after the install.

> [!TIP]
> Set `RK_GUARD_MODE=observe` to log hook checks without blocking while you try it out.

The install command above was run on Linux on 2026-12-31 with Claude Code 2.1.358 and with 2.1.330, the oldest supported version. Both runs installed rk-guard 1.0.4, the latest release at that time. The command installs the release, not the code on `main`. To update later: `claude plugin marketplace update record-keeping-memory-system`, then `claude plugin update rk-guard@record-keeping-memory-system`. Full setup for Projects Beta, the CLI, claude.ai chat and ChatGPT migration, with the 60-second isolation smoke test: [docs/INSTALL.md](docs/INSTALL.md). Codex CLI is experimental and untested end to end: see [docs/COMPATIBILITY.md](docs/COMPATIBILITY.md).

### Use it in Claude chats (no coding)

> [!NOTE]
> **Tested so far:** in simulation only, with headless Claude Code, one model and invented data. The skill loaded when it should in 68 of 75 runs in a project with a records repository and in 51 of 75 runs with only a `RECORDS.md`, and in 0 of 55 runs where it should not. It has not been tested in the live Claude app.

This edition is the three skills' instructions alone. Your records are one file, `RECORDS.md`, in your Project's files or in a folder on your computer that you connect in Claude Desktop.

1. Download the ZIP file of each skill you want: [`skill-record-keeping.zip`](https://github.com/FilmBookBTS/record-keeping-memory-system/releases/latest/download/skill-record-keeping.zip), [`skill-verify-facts.zip`](https://github.com/FilmBookBTS/record-keeping-memory-system/releases/latest/download/skill-verify-facts.zip) or [`skill-roast.zip`](https://github.com/FilmBookBTS/record-keeping-memory-system/releases/latest/download/skill-roast.zip). Don't unzip it.
2. In claude.ai, open **Customize > Skills** and upload each ZIP file. If your sidebar shows **Plugins** instead, use **Add > Upload plugin**.
3. In your Project, say "set up record keeping for this project", and follow the two steps Claude gives you.

> [!WARNING]
> These skills rely on the model following them. Nothing blocks an unchecked status claim. For enforcement, use the Claude Code edition. Details: [chat-edition/README.md](chat-edition/README.md).

## Requirements

| Need | Chat edition | Claude Code plugin and starter repository |
|---|---|---|
| A Claude account | required | required |
| Claude Code | not used | required (`>=2.1.330`, from the plugin manifest) |
| Python 3.8 or later, as `python3`, `python` or `py -3` | not used | required, standard library only. Without it every tool call is refused, with a message that says how to go on. |
| An operating system | any | macOS or Linux. Windows isn't supported yet |
| `bash` and `git` | not used | required for the starter repository's tools |
| A private GitHub repository | not used | required for your records; GitHub Actions for CI |

## Limitations

Hooks and CI are strong guardrails, not a platform sandbox.

- **A hook cannot see the server's context assembly.** The `"go"` protocol isolates what is dispatched and what is written, not everything a worker can read. It is coordinated routing with contamination controls, not end-to-end confidentiality between workstreams.
- **Paraphrase can slip past.** All checks of replies go by wording, also those about GitHub. Another wording can get past them, and now and then a true sentence is refused. Human review and `QUESTION_ROUTING.csv` remain the authority.
- **The hook is the second line.** The rule on GitHub that protects `main` is the first. In a private repository that rule needs a paid plan. The hook does not see script files, `python3 -c` or your own aliases ([docs/LIMITATIONS.md](docs/LIMITATIONS.md)).
- **Plugins load only into new threads.** An installed or updated plugin is not active in a thread that was already running.
- **The chat edition is prompt-only.** It blocks nothing, and in a chat with no connected folder you save the records file yourself.
- **A commit is not proof of delivery.** Writing an answer to `records/` proves it is stored, not that the owning conversation received and applied it.

- **Codex CLI is experimental.** Nothing is verified there yet.

The full enforcement matrices, with every rule and how strict it is: [docs/LIMITATIONS.md](docs/LIMITATIONS.md#what-is-enforced-at-a-glance-reg-065). Host by host: [docs/COMPATIBILITY.md](docs/COMPATIBILITY.md).

## Files

<details>
<summary><b>Repository layout</b></summary>

```
.claude-plugin/marketplace.json   marketplace entry for Claude Code
plugins/rk-guard/                 the Claude Code plugin: hooks, validator, 3 skills, REGRESSIONS.md, 485 tests
chat-edition/                     standalone SKILL.md files for Claude chats
starter-template/                 private-records repository starter: CI, tools, 123 tests
tests/test_repository.py          checks across components (60 in release 1.0.5)
docs/
  INSTALL.md                      setup for Projects Beta, the CLI, claude.ai chat and ChatGPT migration
  COMPATIBILITY.md                host compatibility matrix (matrix version 1.0.5)
  PROMPT_TEMPLATES.md             Template A (project instructions), Template B v2, Template C
  EVOLUTION.md                    how real failures (D-185, V-016, T18, C-03) shaped the design
  LIMITATIONS.md                  event, D-185 and isolation matrices; measured hook speed
  images/readme/                  README graphics (generated by tools/readme_art.py)
  examples/                       the recorded demo session and the recorded test results
  index.html                      walkthrough page (generated by tools/build_site.py)
tools/                            demo fixture and recorders, graphics and site builders, release builder, checks
CREDITS.md                        open-source projects, docs and practitioners that shaped the design
CHANGELOG.md                      release history
SECURITY.md                       private vulnerability reporting and the security boundary
CONTRIBUTING.md                   contribution and test requirements
LICENSE                           MIT License (Polyperchon LLC)
```

</details>

## Evolution and credits

- **From v1.0 to 1.0.5:** [docs/EVOLUTION.md](docs/EVOLUTION.md) and [CHANGELOG.md](CHANGELOG.md).
- **Standing on the shoulders of others:** [CREDITS.md](CREDITS.md) lists the open-source memory projects, official docs and practitioner workflows that shaped parts of this design.

## Help and contributing

- To report a problem, open an issue with the [bug report template](.github/ISSUE_TEMPLATE/bug_report.md).
- To suggest a change, see [CONTRIBUTING.md](CONTRIBUTING.md).
- To report a security or privacy problem privately, see [SECURITY.md](SECURITY.md).

## Changelog and license

Changes by version: [CHANGELOG.md](CHANGELOG.md).

MIT License. Copyright (c) 2026 Polyperchon LLC. See [LICENSE](LICENSE).

<p align="center">
  <br>
  <img src="docs/images/readme/mark.svg" alt="Record-Keeping Memory System mark: a ledger page with a check mark" width="72"><br>
  <sub>Ask once. Recover from the record.</sub>
</p>
