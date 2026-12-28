# Records Directory

**Purpose:** Durable, evidence-backed chat memory, workstream tracking, owner decisions, and two-tier regression ledgers.

## Top-Level Files
- `REGISTRY.md` — Active workstream threads, controlling source baselines, and storage paths.
- `REGRESSIONS.md` — Tier 1 system/coordination regression ledger (mapped to automated tests).
- `WORK_LEDGER.csv` — Master work ledger (enforced by `check_records.sh`).
- `DECISION_LOG.md` — Verbatim owner decisions + open-questions ledger.
- `ARTIFACT_INDEX.tsv` — Tracked record artifacts and SHA-256 hashes.
- `SHA256SUMS` — Integrity manifest refreshed via `records/tools/refresh_sums.sh` (file integrity only; it never acknowledges changed evidence).
- `EVIDENCE.csv` — Evidence identity for root ledger rows (`ledger_id`, `evidence_ref`, `kind`, SHA-256 `verified_digest`, `verified_utc`, `verification_result`: confirmed, changed, pending, unavailable or retired, `review_note`). Each workstream keeps its own. When an item has parts (`[A1]`, `[A2]`), the `review_note` says which of them the evidence shows: `covers: A1,A2`.
- `rk-config.json` — Schema version, minimum validator version and `initialized_utc` (set by `rk_validate.py init`).

## Subdirectories
- `ops/` — `THREE_DAY_CHECK.md` (the check that is due every three days), `CHECK_LOG.md` (its reports), `VARIANCE_LOG.md`.
- `evidence/` — `SCOPE`, `CAPTURE_MANIFEST.csv`.
- `workstreams/<slug>/` — One isolated folder per workstream (`example-store`, `example-podcast`, etc.), registered with a unique ID prefix in `REGISTRY.md`.
- `tools/` — Deterministic validation (`rk_validate.py` and its wrappers), privacy, indexing, and regression scripts.
