# How This System Evolved

This system was not designed in a vacuum as another vector database or prompt pack. Every rule,
script, and hook exists because a real long-running AI project failed in a specific, measurable
way—and a prose instruction alone was not enough to stop it from happening again.

---

## The Two Problems That Started Everything

1. **Blank-Slate Loss & Summary Degradation:** Long-running AI threads accumulate hundreds of
   decisions, rejected approaches, test receipts, and open questions. When a thread compacts or
   hits a chat-length limit, the successor starts blank or relies on lossy summaries—re-asking
   answered questions, reviving rejected ideas, or quietly working from superseded drafts.
2. **Cross-Workstream Contamination:** Managing ~10–15 independent workstreams through one
   Central Coordinator requires strong scoping. Testing multi-thread coordination revealed that
   combining multiple workstreams in one owner message—or leaving shared account auto-memory
   enabled—could expose unrelated workstream details inside another worker's context.

---

## Evolution Timeline (v1.0 → v2.0 / `rk-guard`)

| Stage | Date | Real Incident / Discovery | Durable Fix Built |
|---|---|---|---|
| **v1.0** | Nov 5, 2026 | Decisions and statuses drifted across chats and temporary summaries. | Established Git-backed durable records (`WORK_LEDGER.csv`, `DECISION_LOG.md`, SHA-256 verification). |
| **v1.4 – v1.5.1** | Nov 19, 2026 | Agents re-asked previously answered questions and missed overdue scheduled checks. | Added multi-source pre-ask checking (`ask_once_check.sh`), ID-conflict detection, and explicit `Scheduled task:` verification. |
| **v1.5.2** | Nov 21–23, 2026 | Coordinators without local repo clones couldn't verify files directly. | Introduced the **Standing Records Thread**, superseded-draft marking (`mark_superseded.sh`), and a private owner-message index. |
| **D-185 Rules** | Nov 26–27, 2026 | An audit row combined two fixes; only one shipped while the row was marked complete. | Five rules: one finding per row, explicit `[A1]`/`[A2]` evidence before closure, no tracking solely in temp summaries, overdue `due:` flags, and numbered pre-ask verified questions. Rules 1, 2 and 4 are CI-blocked by the validator; rule 5 has a script and a soft hook gate; rule 3 is guidance and review. The rule-by-rule matrix is in [LIMITATIONS.md](LIMITATIONS.md#d-185-rules-one-by-one-codex-rk-082). |
| **v1.6.0 & Hybrid Review** | Nov 26, 2026 | Evaluated external memory projects (`claude-mem`, `deja-vu`, `Hansard`, `Basic Memory`, ChatGPT exporters, Codex boot protocol). | Concluded a focused hybrid upgrade beats running competing databases: added 8-column question routing, capture-coverage manifests, and `T18` truncation detection (`owner_message_index.py` exits `3` until `full_bodies=true`). |
| **v1.5.3** | Dec 2, 2026 | Completed scheduled checks on unmerged PR branches triggered false overdue alarms on `main`. | `V-016`: `check_records.sh` checks `CHECK_LOG.md` freshness across all available branches before failing. |
| **v2.0 (`rk-guard` 1.0.1)** | Dec 10, 2026 | Prose rules alone still broke after compaction, allowed unverified `"reconciled"` claims, and needed real cross-thread isolation in Claude Code Projects Beta. | Added deterministic fail-closed hooks (`PreToolUse`, `PreCompact`, `SessionStart`), 3 lean composable skills (`record-keeping`, `verify-facts`, `roast`), Two-Tier `REGRESSIONS.md` + `diff_to_regression.py`, Cloud Scheduled Tasks + offline Dreaming audits, and the 1-word `"go"` split-before-dispatch protocol, tried live once (see below). |

---

## The `"go"` Protocol, Tried Live (Dec 10, 2026)

During live multi-workstream testing in Claude Code Projects Beta:
- When an owner answered two workstreams in **one combined message**, dispatching immediately
  could pass that combined message to both workers.
- **The protocol:** the Coordinator first echoes back the clean per-workstream split (also catching
  voice-to-text typos) and waits for a **1-word `"go"`** turn from the owner. Each worker's dispatch then
  carries only `"go"` and its own single-workstream quote.
- **What the run showed (reported by the project, not reproducible offline, no server trace):** no foreign
  text in either dispatch and no foreign writes in either pull request. **Both workers also reported reading
  the earlier combined turn afterwards**, so worker context isolation was *not* established.
- So `"go"` gives dispatch payload isolation and, with the hook's workstream lock, record isolation. It is
  coordinated routing with contamination controls, not end-to-end confidentiality. The five separate
  properties are in [LIMITATIONS.md](LIMITATIONS.md#the-go-protocol-what-is-and-is-not-isolated-codex-35).
- Pausing **Generate memory from chats** reduces exposure through shared memory; it is not a guaranteed
  isolation mechanism.

---

## 1.0.2 and 1.0.3: The Codex Audit

An independent audit on 2026-12-12 found that several documented guarantees went further than the code. Release
1.0.3 fixes them or narrows the claims: one canonical validator, evidence identity by SHA-256 digest, a starter
that is reproducible on any date, per-source pre-ask coverage, a receipt lifecycle, separate recovery
obligations, structured `DONE` matching, a host compatibility matrix with Codex marked experimental, honest
enforcement matrices, and release ZIPs built from an explicit public-file list and verified in isolation. Every
change is a row in [`plugins/rk-guard/REGRESSIONS.md`](../plugins/rk-guard/REGRESSIONS.md) with its tests, and
in [CHANGELOG.md](../CHANGELOG.md).

## 1.0.4: Real Use, Live Trials and Outside Reviews

1.0.3 met real projects, trials in live Claude Code sessions, and outside reviews that tried to get around its gates.
Most of 1.0.4 answers what they found:

- **Statements from memory.** A fresh Coordinator named "make the repository public" as the next step, from a chat post
  that was three days old. The repository was public already. A statement about a live system now needs a read of that
  same system in the session.
- **Other spellings.** The hook looked for `git push ... main` and `git commit` in the text of a command. Other ways of
  writing them passed, and a text that only mentioned a push was blocked. Now it finds the commands that a call really
  runs, and checks the files that a commit will hold.
- **Compactions.** Only editing tools and messages to the owner waited for the records to be read again. Now every call
  that may change something waits, and one compaction asks for one recovery.
- **Checks that said more than they had seen.** "TBD" passed as a scheduled task, and an item passed as `Done` although
  two of its pages could not be reached. A scheduled check now counts only when it passed, and a strict check names what
  has no proof.
- **Copies that nobody could tell apart.** An installed copy said 1.0.3 but was not the published 1.0.3. Every copy now
  names its build, and the marketplace installs the release instead of `main`.

Every change is again a row in the regression log with its tests. What the gates still cannot see stands in
[LIMITATIONS.md](LIMITATIONS.md).

## 1.0.5: The Owner Says It in the Chat

1.0.4 refused every merge that Claude tried, whatever the owner had written. For somebody who looks after several
projects that meant a visit to GitHub for each pull request, right after they had asked Claude to merge it. In a project
each prompt says who wrote the messages in it, so the hook can tell the owner's own words from a quotation, a file or
another agent. "merge PR 12" from the owner now lets that pull request through once.

The first draft had a list of doubtful words. A check before the release found some that were missing, such as "Merge
PR 12. Ask me first." So the hook now has a list of what may stand beside the order, and anything else opens nothing. A
"stop" is read the other way: what may be one, is one. The rule was tried on the real messages of a project, on odd
wordings and many thousand ordinary sentences, and on thousands of random commands that a real bash ran next to it.

## Where the Earlier Versions Live

The v1.0 to v1.6.1 kits, releases, comparison cases and research are kept in the project's private archive. They
are not part of the public release because they hold private project history. The current tools replace them:
the demo, graphics and walkthrough page are built from invented 1.0.5 fixtures.
