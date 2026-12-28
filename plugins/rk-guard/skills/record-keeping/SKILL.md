---
name: record-keeping
description: Evidence-backed record keeping, Rapid Fire Coordinator-to-owner Q&A routing (08_MINIMAL_OPERATIONAL_PROTOCOL), post-compaction recovery, per-workstream scope hygiene, and Diff-to-Regression capture. Load before status claims, owner questions, Q&A dispatch, records edits, or post-compaction resumes. Do not load for unrelated single-turn factual questions in repos without records/.
background: false
---

# Record-Keeping & Orchestration Skill

Boundary: `records/` and this skill manage chat memory, decisions, regressions, and multi-workstream coordination only—keep operational chat records cleanly separate from production codebases and secrets.

Use existing deterministic Layer-3 scripts in `records/tools/` (`ask_once_check.sh`, `check_records.sh`, `owner_message_index.py`, `mark_superseded.sh`, `privacy_check.py`, `diff_to_regression.py`, `refresh_sums.sh`). Never create a parallel database or duplicate status table.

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
- **HALT triggers:** Unexpected cross-thread payload, unverifiable owner record, missing approved source baseline, unapproved live publish/production action, direct push/merge to `main`, or privacy/secret violation. Stop affected work, log a row in `records/ops/VARIANCE_LOG.md`, and flag the owner.
