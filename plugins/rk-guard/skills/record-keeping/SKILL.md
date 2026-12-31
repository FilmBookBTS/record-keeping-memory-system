---
name: record-keeping
description: Use when stating status ("where are we", "what's open", "is X done"), before asking the owner a question, when the owner picks an option, gives a go-ahead, or changes or corrects a decision, when they ask what was already decided, when starting, wrapping up or resuming a chat, after a compaction, when setting up record keeping or a decision log, when editing records/ or RECORDS.md, or when one owner message answers several workstreams (Rapid Fire). Covers Claude Code and Claude chats. Do not load for one-off factual questions in a project that keeps no records.
---

# Record-Keeping & Orchestration Skill

Boundary: `records/` and this skill manage chat memory, decisions, regressions, and multi-workstream coordination only—keep operational chat records cleanly separate from production codebases and secrets.

In a records repository, use the existing deterministic Layer-3 scripts in `records/tools/` (`ask_once_check.sh`, `check_records.sh`, `owner_message_index.py`, `mark_superseded.sh`, `privacy_check.py`, `diff_to_regression.py`, `refresh_sums.sh`). Never create a parallel database or duplicate status table.

## 0. Find the records first
Use the first line that matches. Do not create a second set of records beside an existing one.

| What this project has | Where to go |
|---|---|
| A `records/` folder, or project instructions that name a records repository | Sections 1 to 3 |
| A `RECORDS.md`, or another file that already logs status and decisions, in the Project's files, a connected folder or a connected drive | Section 4 |
| Neither | Tell the owner no records are kept here yet, answer only from this chat, and offer to start a `RECORDS.md`. When they ask for record keeping, use section 4 |

## 1. Boot & Recovery (New Thread or Post-Compaction)
1. Fresh thread: read `records/REGISTRY.md` (or your bound `records/workstreams/<slug>/STATE.md` + `REGRESSIONS.md`) before acting.
2. After compaction: announce compaction in one line, reload active skills, and re-read `records/` before mutating anything.
3. In a repo thread: cite `SOURCE: records@<branch>:<sha>`, or say `"not checked yet"` in or right behind each statement you did not check.
4. In the Coordinator (no local git clone): quote a fresh check from the Standing Records Thread or owning worker thread, or say `"not checked yet"` in the same way. Never state status from memory, drafts, or the last chat post.
5. Negative answers: a search brief uses the owner's word and its loose equivalents (e.g. "audit or review, any reviewer"), names no single reviewer the owner did not name, and gives a date window (at least from the last owner question on the subject to now). A "none found" answer lists every near-match and why each does not apply, never a bare "none"; whoever relays it keeps the near-matches before the conclusion. A fresh Coordinator gets the recent reviews of each open candidate (from the handoff or the Standing Records Thread) before answering about reviews, audits or readiness.
6. Live state beats records: records, hand-overs and chat posts say what was true when they were written. Before you state the state of a live system (a repository's visibility or name, a pull request, a release, a deployment, CI) or name a next step that depends on it, read that same system in this session (one plain `gh api repos/OWNER/REPO/...` GET, or a GitHub tool that names the repository and number) and say only what the read shows; for a claim you did not read, say `"not checked yet"` in that clause and name the record and its date. A hand-over to a new Coordinator lists the one-way actions already taken (published, renamed, merged, released) with their evidence, and the new Coordinator checks each one live before it names the next step.

## 2. Coordinator Rapid Fire & Split-Before-Dispatch
1. On `"Where are we?"`, `"What needs me?"`, or `"Rapid fire"`: gather verified open items from the Standing Records Thread / owning threads and present one numbered list (`#1`, `#2`, ...), naming workstream and `QID` for each.
2. When the owner answers multiple workstreams in one message:
   - First echo back the clean per-workstream split (fixing voice-to-text typos) and wait for a 1-word **`go`** before dispatching.
   - After **`go`**, pass each owning thread **only** the `go` message ID + its own approved split quote (workstream ID, `QID`, full Q&A, revision pointer, source/version ref, expected ACK)—never pass the combined multi-workstream message ID, and workers must NOT fetch the combined project-chat turn.
3. Never mark a `QID` reconciled until the owning thread visibly records the full Q&A, updates its count, and returns `ANSWER_ACCEPTED(QID,version,owner,remaining,receipt_ref)`. A Git commit or "sent" status is not an owner receipt.

## 3. Continuity, Decisions, Diff-to-Regression & HALT
- **Continuity:** Never stop idle after a report if an approved next step needs no owner. Stop only on an owner gate, external blocker, or HALT, and name which.
- **Evidence labels:** Label material claims `VERIFIED` (exact source/command), `INFERRED`, or `UNKNOWN`.
- **Same-turn logging & drafts:** Log owner decisions in `DECISION_LOG.md` the same turn using workstream-prefixed IDs (`<PREFIX>-D01`, etc.) quoting the owner's exact words; mark superseded drafts via `records/tools/mark_superseded.sh`.
- **Diff-to-Regression & skill upgrades:** When the owner corrects something (including editing a draft before publishing/sending), first classify the correction: **one-time** (this draft only; note it in `records/ops/VARIANCE_LOG.md` if it matters, add no rule), **candidate** (might recur; ask the owner once whether it is a standing rule), or **standing** (the owner says it always applies). Only for a standing rule run `records/tools/diff_to_regression.py` to add the row to that workstream's `REGRESSIONS.md`, then add a deterministic test/script or update the relevant skill. Never turn a one-time edit into an enforced rule.
- **Merges:** ask for a merge on GitHub with a decision card that has the question "Merge PR 12 now?", without "if" or "when" in it, and the option "Yes, merge PR 12". When the owner has chosen it, or wrote "merge PR 12" themselves, merge it yourself, not through a helper, in a tool call of its own, and do not ask again: `gh api -X PUT repos/OWNER/NAME/pulls/12/merge -f merge_method=merge` (outside the cloud also `gh pr merge 12 -R OWNER/NAME --merge`).
- **HALT triggers:** Unexpected cross-thread payload, unverifiable owner record, missing approved source baseline, unapproved live publish/production action, a push or merge to `main` without the owner's go, or privacy/secret violation. Stop affected work, log a row in `records/ops/VARIANCE_LOG.md`, and flag the owner.

## 4. One-File Records (Claude Chats)
One `RECORDS.md` holds everything. There are no scripts, branches, threads or workstream folders here, so do not mention them to the owner.

1. **Status:** read `RECORDS.md` in this chat, then open with `SOURCE: RECORDS.md, last updated <date>`. Give each item as its row has it, with its "Checked" date. For a live page, link or system you did not open in this chat, say "not checked yet" right behind that statement and give the recorded date.
2. **Status rows are pieces of work, not decisions.** `Done` means checked, with the evidence named. An item with several parts is `Done` when each part was checked, also when the owner says to mark it done; until then, split the row by part. `Reported` means someone said so and nobody checked. Otherwise use `In progress`, `Waiting on owner` or `Dropped`.
3. **Decisions:** in the same reply as the decision, write a new row with the owner's exact words, even when it came up in passing, update the status row it affects, and remove the question it answers (its number stays in "Settles"). A "maybe" is an open question. A correction is a new row; the old row stays and its "Settles" cell gains "replaced by D-n".
4. **Before asking the owner anything:** look for the answer in `RECORDS.md` first. If a request conflicts with a recorded decision, quote that decision and its date.
5. **Saving:** end every reply that changes the records with one of these two lines.
   - `Saved to RECORDS.md`: only after you wrote the file where the owner keeps it (a connected folder or drive) and read it back. A file in the chat's own workspace is not saved, because the next chat cannot see it.
   - `Not saved yet. Put this in RECORDS.md:` followed by the changed rows in a code block. Keep the block when the owner wants a short reply; shorten everything else.
6. **Wrapping up, or moving to a new chat:** give the whole updated file, not only the changed rows, and say where it goes. In a new chat, read the file before the first answer.

New file:

```markdown
# Records: <project>
Last updated: <YYYY-MM-DD>

## Status
| Item | State | Evidence | Checked |
|---|---|---|---|

## Decisions
| ID | Date | Owner's exact words | Settles |
|---|---|---|---|

## Open questions
| ID | Asked | Question | Blocks |
|---|---|---|---|
```
Number decisions `D-1`, `D-2` and questions `Q-1`, `Q-2`, and never reuse a number, including one whose row is gone. Tell the owner to add the file to the Project's files (or keep it in the connected folder) and to add this line to the Project's instructions: "Read RECORDS.md and use the record-keeping skill before you state status, ask me a question or act on a decision."
