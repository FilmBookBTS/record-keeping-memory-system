## Summary
- Workstream(s) touched: `<slug or records-only>`
- Controlling source baseline verified: `<version / commit / N/A>`

## Regression & Integrity Checklist (Family J / D-185)
- [ ] `bash records/tools/check_records.sh` passes locally
- [ ] `python3 -I records/tools/privacy_check.py` passes locally
- [ ] If fixing a bug or repeated mistake: added row to `REGRESSIONS.md` and a failing-then-passing test
- [ ] `records/SHA256SUMS` refreshed via `bash records/tools/refresh_sums.sh`
- [ ] Changes `records/tools/` or records, not both
- [ ] No raw transcripts, secrets, binaries, or unapproved candidate promotions included
