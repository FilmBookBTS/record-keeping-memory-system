# Tamper-Proof Records Review Rubric (Read From `main`)

> Automated reviewers and human PR reviews MUST read this file from `main`, never from the PR branch.
> Maximum review loop: **3 rounds** per PR before escalating to the owner.

## Blocking Checks (Must All Pass Before Merge)
1. **Scope Boundary:** Reject any change that commits production credentials, raw conversation transcripts, or large binaries into `records/`.
2. **D-185 Rules:**
   - Rule 1: One independently actionable finding or question per `WORK_LEDGER.csv` row (no bundled multi-finding rows).
   - Rule 2: Every acceptance part (`[A1]`, `[A2]`, ...) has explicit verification evidence before closure; no `"Done partial"` wording. `check_records.sh --strict` names the parts and finished items whose evidence cannot be looked up.
   - Rule 3: No tracking solely inside temporary summary files.
   - Rule 4: No overdue `due:` rows or stale unclosed work left unflagged.
   - Rule 5: Numbered questions (`<PREFIX>-Q#`) with pre-ask verification (`ask_once_check.sh`).
3. **Verbatim Owner Quotes (Family B):** Every `D-nn` / `<PREFIX>-Dnn` row in `DECISION_LOG.md` MUST quote the owner's own words or exact decision-card option in `Owner Words`, with `Approval Type` and `Source`.
   - **Evidence identity (REG-017):** A changed `verified_digest` in any `EVIDENCE.csv` needs a new `verified_utc` and a `review_note` that says what was reviewed; a checksum refresh is never a review.
4. **Two-Tier Regression Hygiene (Family J):** Every bug fix or owner draft correction adds or updates a structured 4-column row in `records/REGRESSIONS.md` (Tier 1) or `records/workstreams/<slug>/REGRESSIONS.md` (Tier 2).
5. **Privacy & Source Authority:** Confirm `privacy_check.py` passes (no raw transcripts, secrets, PII, or binaries) and no unpromoted candidate package is silently marked controlling.
6. **Cross-Workstream Isolation:** A PR for `<slug>` MUST NOT modify `records/workstreams/<other-slug>/`.
7. **Integrity:** `records/SHA256SUMS` matches all tracked record files and CI (`verify-records`) is green.
8. **The Checks Themselves (REG-061):** A pull request can change what judges it, and CI cannot stop that. Read every line of a change in `records/tools/`, `.github/` or this file. `verify-records` must still run every step, first of all the one with the tools of `main`. New tools come in a pull request without records, and their files are those of an rk-guard release.
