# Scheduled Check Log (Append-Only)

No checks have run yet. Each scheduled check appends one block (inside a ```text fence) in this form, numbering runs
1, 2, 3, ... and naming only IDs that exist in the ledgers and question records:

- `CHECK YYYY-MM-DD HH:MM UTC | run #N | prev: <previous run's date, or none>`
- `SOURCE: records@<branch>:<sha>; open records PRs read: <list or none> | main merged: Y/N`
- `NEW/CHANGED:`, `MIRROR:`, `OPEN: <ledger ids>`, `UNPROVEN: <ids of finished items that --strict names, or none>`,
  `PENDING DECISIONS: <question ids>`, `STALE/RISK:`, `DREAMING:`, `COVERAGE: <the COVERAGE lines, or none>`,
  `VARIANCES:`, `TASK: <id of the scheduled task, BY HAND or NONE>`
- `LINT: rk_validate <version> PASS at <commit>; first check: <codes or none>`
- `RESULT: COMPLETE` (every step ran and the second check passed) or `RESULT: INCOMPLETE` (say what did not)
- `NEXT: YYYY-MM-DD` (three days after this check, in UTC)

The version is in the first line that `check_records.sh` prints, and `git rev-parse --short HEAD` gives the commit. A
report counts as a check only with `RESULT: COMPLETE`, a `LINT:` line that begins as above, and the right `NEXT:` date.

`check_records.sh` validates every block, and it fails when the last report that counts is five days old
([the dates](THREE_DAY_CHECK.md#dates)). A completed run waiting on an unmerged PR branch is reported as pending, not
accepted, for three days at most. The blocks that `main` has stay as they are: a pull request that changes, moves or
removes one fails, and so does one with a new block that was written more than a day after its time. Before
`rk_validate.py init`, no deadline applies.
