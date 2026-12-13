# Scheduled Check Log (Append-Only)

No checks have run yet. Each scheduled check appends one block (inside a ```text fence) in this form, numbering runs
1, 2, 3, ... and naming only IDs that exist in the ledgers and question records:

- `CHECK YYYY-MM-DD HH:MM UTC | run #N | prev: <previous run's date, or none>`
- `SOURCE: records@<branch>:<sha>; open records PRs read: <list or none> | main merged: Y/N`
- `NEW/CHANGED:`, `MIRROR:`, `OPEN: <ledger ids>`, `PENDING DECISIONS: <question ids>`, `STALE/RISK:`, `DREAMING:`,
  `COVERAGE:`, `VARIANCES:`, `TASK: <scheduled task id or NONE>`, `LINT: <check results>`
- `RESULT: COMPLETE` (every step ran) or `RESULT: INCOMPLETE` (say what did not run)
- `NEXT: YYYY-MM-DD`

`check_records.sh` validates every block and fails when the newest COMPLETE run's `NEXT` date is more than a day past.
A completed run waiting on an unmerged PR branch is reported as pending, not accepted. Before
`rk_validate.py init`, no deadline applies.
