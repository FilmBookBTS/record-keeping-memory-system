# Three-Day Autonomous Records Check & Dreaming Audit

Scheduled task: NONE (not yet asked)

Replace the line above with your Cloud Scheduled Task ID once it exists. Until then, after you ask the owner, write
`NONE (asked YYYY-MM-DD)`. `check_records.sh` fails when there is no task and the owner was not asked within 3 days
(counted from `rk_validate.py init` until the first ask). Before initialization, no deadline applies.

- **Repository:** `your-org/your-project-records` (Branch Protection enabled on `main`).
- **Schedule:** Daily at `09:07` local time (avoids top-of-hour jitter). Skip cleanly if the newest `CHECK_LOG.md` entry across all branches is `<72h` old.
- **Safety:** Read-only toward production systems, live websites and external services: it inspects them and changes nothing there. Its only writes are to this records repository, and only on a `claude/` branch: the `CHECK_LOG.md` entry, any report it writes, and `SHA256SUMS`, proposed through a pull request. It stops at "ready" (PR opened) and never merges or publishes without explicit owner approval.

## Procedure (Run Every >=72h)
1. **Freshness & Integrity:** Run `bash records/tools/check_records.sh` (with `CHECK_BRANCHES=1`) and `python3 -I records/tools/privacy_check.py`.
2. **Test Suite:** Run `python3 -I records/tools/tests/test_starter_tools.py`.
3. **Offline Dreaming Audit (Memory Consolidation):**
   - Scan `records/workstreams/*/STATE.md` (flag any `STATE.md` exceeding `2 KB` for pruning).
   - Flag stale `Open` ledger rows, unanswered `QID`s older than 7 days, or unlogged variances.
   - Check `records/REGRESSIONS.md` and `records/workstreams/*/REGRESSIONS.md` for duplicate or unverified rules.
4. **Log & PR:** Append a `CHECK YYYY-MM-DD HH:MM UTC | run #N | prev: ...` block ending in `RESULT: COMPLETE` (or `INCOMPLETE`) and `NEXT: YYYY-MM-DD` to `records/ops/CHECK_LOG.md` (format in that file), run `bash records/tools/refresh_sums.sh`, and open a PR on a `claude/` branch.
5. **External Mirror (<=3 MB files only):** Optionally mirror changed `records/` reports/CSVs to `CloudDrive/Project-Chat-Records/_backups/checks/YYYY-MM-DD/`; never delete or overwrite; list files >3 MB as GitHub-only.
