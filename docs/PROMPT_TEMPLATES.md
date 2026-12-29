# Ready-to-Use Prompt Templates

---

## Template A — Claude Code Projects Beta Project Instructions (1,475 characters)

Paste into your Claude Project's **Project Instructions** (replace `your-org/your-project-records`
with your private records repo). The procedures behind each line live in the `record-keeping` skill, so the
instructions only name the scope, the authority and the owner gates (Codex `RK-077`).

```text
## Records rules
- State lives only in records/ on main of your-org/your-project-records. Chat history, summaries and drafts are not state.
- Load the record-keeping skill before any status claim, owner question, Rapid Fire, records edit or resume after compaction. Load verify-facts before outward-facing claims; roast only on request.
- Never state status, open items or next steps from memory: cite SOURCE: records@<branch>:<sha> or say "not checked yet" right behind each one. For a live system (repo, PR, release, deploy, CI), check the system itself now: records and chat posts are history.
- Rapid Fire: when the owner answers several workstreams in one message, echo the per-workstream split and wait for "go". After "go", each owning thread gets only its own part, never the combined message.
- A question is reconciled only with ANSWER_ACCEPTED(QID,version,owner,remaining,receipt_ref) from its owning thread.
- Decisions: workstream-prefixed IDs with the owner's exact words. Label claims VERIFIED, INFERRED or UNKNOWN.
- A workstream thread first writes its <slug> into .rk_scope in the root of its clone. It stays inside records/workstreams/<slug>/ and rejects other workstreams' content.
- Records change only through a pull request that passes check_records.sh and privacy_check.py.
- Owner gates: never push or merge to main, publish, change production or spend money without the owner's explicit go. Stop on a HALT and log it in records/ops/VARIANCE_LOG.md.
```

---

## Template B (v2) — 1-Shot ChatGPT Workstream Handoff + Complete File Export

Paste into any long-running ChatGPT chat before it hits a context/length limit.

> [!IMPORTANT]
> **Private intake first (Codex `RK-078`).** The bundle ZIP and the verbatim packet can hold everything the chat
> ever saw: drafts, screenshots, customer details, credentials pasted by mistake. Save both to a **private intake
> folder outside Git** (for example your private cloud drive), never into the records repository. Template C then
> reviews them and promotes only scoped, reviewed record content into Git.

```text
Do NOT summarize loosely or invent anything. Extract a complete, structured Workstream Handoff Packet AND export ALL files, scripts, and screenshots from THIS conversation in ONE shot so I can continue cleanly in another system without missing a single asset.

Output TWO deliverables:

### DELIVERABLE 1 — Downloadable Bundle ZIP of Every Available File
Check your workspace (`/mnt/data` and any artifacts/uploads/screenshots/scripts/CSVs/PDFs/ZIPs created or attached in this conversation) and package EVERY file still accessible to you into ONE downloadable `.zip` named `<slug>_handoff_bundle.zip` (keeping subfolder paths, plus a `SHA256SUMS.txt` inside).
- If a small text/code file (like a `.py`, `.csv`, `.md`, `.json`) cannot be zipped, paste its full verbatim text in Section 7.
- If the sandbox reset and older user-uploaded screenshots/files are no longer downloadable from `/mnt/data`, DO NOT skip them—list every single one in Section 7 as `EXPIRED IN SANDBOX — OWNER MUST SAVE FROM CHAT/LOCAL` with its exact filename and date/turn so I can grab them in one pass.

### DELIVERABLE 2 — Verbatim Markdown Handoff Packet
Output plain Markdown with these exact sections:

1. **Workstream Identity & Controlling Source Baseline**
   - Workstream name, channels/URLs, and the EXACT controlling source document/version (explicitly separate APPROVED/CONTROLLING sources from UNPROMOTED CANDIDATES or drafts).
2. **Exact Current Position (Where We Stopped)**
   - The exact task currently in progress, what is finished, what is half-finished, and the single next authorized step.
3. **Approved Owner Decisions (Verbatim Quotes)**
   - Numbered list: Decision ID, date (if visible), my exact quoted words, and what was decided. Do NOT include unapproved proposals here.
4. **Rejected Approaches, Brand Rules & Regression Invariants**
   - Things I explicitly said NO to, style/pricing/copy/layout rules that must never revert, and publishing/approval gates.
5. **Already Answered Questions (DO NOT RE-ASK)**
   - Every question I already answered in this chat, with my answer.
6. **Open / Outstanding Questions Needing My Answer**
   - Numbered list (`<PREFIX>-Q1`, `<PREFIX>-Q2`, ...) in exact wording, noting what each question blocks.
7. **Complete Inventory of ALL Files, Screenshots, Code, Copy, Media & External Assets**
   - List EVERY screenshot, uploaded image, PDF, ZIP, script, CSV, code snippet, draft, audio/video, or external asset ever uploaded or generated in this chat—marking each as:
     - `PACKAGED IN ZIP` (exact path inside `<slug>_handoff_bundle.zip`)
     - `PASTED VERBATIM BELOW` (for short text/code if not zipped)
     - `EXPIRED IN SANDBOX — OWNER MUST SAVE FROM CHAT/LOCAL` (exact filename + approximate turn/date)
     - `NEVER SUPPLIED YET` (referenced as needed later)
8. **Honest Coverage Gaps**
   - Explicitly list any earlier turns, attached images/files, or details from this chat that you can no longer see clearly—never guess to fill them in.
```

---

## Template C — Coordinator Ingestion Prompt (One Workstream Per Message)

Send **one workstream per Coordinator message** to keep each new thread isolated from birth. The verbatim packet
stays in private intake; only reviewed, scoped content reaches Git (Codex `RK-078`):

```text
Create the permanent workstream thread `<slug>` (bound to `records/workstreams/<slug>/`; create the folder from the standard workstream template if missing).
Have `<slug>` ingest the handoff packet I saved to my private intake folder `<intake-folder>/<slug>/` (and any bundle ZIP there):
1. BIND: write `<slug>` as the only line into the file `.rk_scope` in the root of its clone, before it reads any record. Git ignores that file. From then on the thread cannot open the other workstreams' folders.
2. PRIVATE INTAKE (no Git): read the packet and bundle where they are. Do not copy the verbatim packet, raw transcripts, screenshots or binaries into the repository. Record each intake file's name and SHA-256 in `records/workstreams/<slug>/EXTERNAL_HASHES.tsv`.
3. REVIEW: list what you propose to promote (decisions with my exact words, open questions, regression rules, the current position) and anything you will leave out (personal data, credentials, other workstreams, unapproved drafts). Wait for my OK on that list.
4. PROMOTE (after my OK): seed `STATE.md` (<=2 KB), `REGRESSIONS.md`, `DECISION_LOG.md` (`<PREFIX>-D01`, ... with verbatim quotes), `WORK_LEDGER.csv` and `QUESTION_ROUTING.csv` (`<PREFIX>-Q1`, ...) with the approved items only.
5. Update `records/REGISTRY.md`, refresh `SHA256SUMS`, run `check_records.sh` and `privacy_check.py`, and open a PR for my review (do not merge to main).
6. List any `EXPIRED IN SANDBOX` files I still need to save, plus my numbered open questions (`<PREFIX>-Q*`).
```
