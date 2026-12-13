# Decision Log

Owner decisions only, newest last. This starter ships with no decisions: add a row only when the owner has actually
decided something. Every row quotes the owner's own words (or the exact decision-card option) in quotation marks in
`Owner Words`, says which in `Approval Type` (`quote` or `card-option`) and names the message or card in `Source`.
`check_records.sh` fails a row that does not. Proposals and assistant advice never enter this table until approved.
Root IDs are `D-nn`; a workstream logs its own decisions as `<PREFIX>-Dnn` in its own `DECISION_LOG.md`.

| ID | Date (UTC) | Approval Type | Owner Words (Verbatim) | Source |
|---|---|---|---|---|

## Open Questions (v1.6 8-Column Ledger)

| QID | Workstream | Asked (UTC) | Question (Exact Wording) | Status | Owner Answer (Verbatim) | Receipt Ref | Remaining |
|---|---|---|---|---|---|---|---|
