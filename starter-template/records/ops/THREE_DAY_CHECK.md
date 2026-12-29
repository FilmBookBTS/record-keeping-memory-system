# Three-Day Autonomous Records Check & Dreaming Audit

Scheduled task: NONE (not yet asked)

Put one of these in the place of `NONE (not yet asked)`:

- The id of the Cloud Scheduled Task that starts this check. The validator reads this line and cannot see whether the
  task exists or is switched on, so it says "declared, not verified". When reports stay away, look at the task itself.
- `BY HAND`, when nothing starts the check for you, for instance on a plan without scheduled tasks. Then you ask Claude
  for it, or follow the procedure yourself. The dates below stay the same.
- `NONE (asked YYYY-MM-DD)`, when you have asked the owner. This lasts for 3 days, until the answer is there.

A placeholder such as `TBD`, `yes` or `paused` counts as `NONE`.

## Dates

- A check is due three days after the last accepted one, and overdue five days after it (days in UTC). From then on
  `check_records.sh` fails until a new report is accepted. So up to five days can lie between two accepted checks.
- The clocks start with `python3 -I records/tools/rk_validate.py init`. Within 3 days after it, the line above needs an
  answer and the first check has to run; one day later `check_records.sh` fails. Before that, no deadline applies.
- A report counts when it is merged and has the form that [CHECK_LOG.md](CHECK_LOG.md) asks for. While a complete report
  waits in an open pull request, `check_records.sh` only warns, until three days after its check. More reports that wait
  behind it add nothing, so merge them in time.

## Procedure

- **Repository:** `your-org/your-project-records` (Branch Protection enabled on `main`). Without GitHub, leave out `git fetch`, `--compare-base origin/main` and the pull request.
- **Schedule:** Daily at `09:07` local time (avoids top-of-hour jitter). On most days no check is due, and the run ends with step 1.
- **Safety:** Read-only toward production systems, live websites and external services: it inspects them and changes nothing there. Its only writes are to this records repository, and only on a `claude/` branch: the `CHECK_LOG.md` entry, any report it writes, and `SHA256SUMS`, proposed through a pull request. It stops at "ready" (PR opened) and never merges or publishes without explicit owner approval.

1. **Is a check due?** Run `git fetch --prune origin`, then `python3 -I records/tools/rk_validate.py due`. When it says `SKIP`, stop here and write nothing: the last complete check is less than 66 hours old, on `main` or in an open pull request. A check that was not complete is repeated the next day.
2. **Branch:** When a report waits in an open pull request, go on in its branch and merge `origin/main` into it. Otherwise start a new `claude/` branch from `origin/main`.
3. **First Check:** Run `bash records/tools/check_records.sh` (with `CHECK_BRANCHES=1`), `python3 -I records/tools/privacy_check.py` and `python3 -I records/tools/tests/test_starter_tools.py`. Note the code of every `ERROR` and `WARN`, and the `COVERAGE` lines. An overdue log is an error at this point, and step 5 ends it: go on.
4. **Offline Dreaming Audit (Memory Consolidation):**
   - Find the finished items without proof: run `python3 -I records/tools/rk_validate.py check --strict`, before it `git fetch --unshallow` when `git rev-parse --is-shallow-repository` says `true`. It fails for each `Done` item whose evidence it cannot look up itself, such as a web page (`DONE_NOT_PROVEN`). Write their ids on the report's line `UNPROVEN:`, so that somebody looks at the source. They do not make this check fail.
   - Scan `records/workstreams/*/STATE.md` (flag any `STATE.md` exceeding `2 KB` for pruning).
   - Flag stale `Open` ledger rows, unanswered `QID`s older than 7 days, or unlogged variances.
   - Check `records/REGRESSIONS.md` and `records/workstreams/*/REGRESSIONS.md` for duplicate or unverified rules.
5. **Report:** Append a report to `records/ops/CHECK_LOG.md` in the form that the file asks for, worded as it will read when step 6 passes. It has the time at which this run began, in UTC, and the findings of step 3. Leave every older report as it is, and write none for a day that was missed.
6. **Second Check:** Run `bash records/tools/refresh_sums.sh`, then `bash records/tools/check_records.sh --compare-base origin/main`. The report keeps `RESULT: COMPLETE` only when this ends with `PASS` and every step before it ran. Otherwise change it to `RESULT: INCOMPLETE`, write `FAIL` and the codes into its `LINT:` line, say what did not run, and refresh the sums again.
7. **Pull Request:** Commit on the `claude/` branch and open a pull request, or push to the one from step 2. rk-guard refuses the commit while the records fail, for instance when the log is overdue and this check is not complete. Then no report is saved, so tell the owner what failed.
8. **External Mirror (<=3 MB files only):** Optionally mirror changed `records/` reports/CSVs to `CloudDrive/Project-Chat-Records/_backups/checks/YYYY-MM-DD/`; never delete or overwrite; list files >3 MB as GitHub-only.
