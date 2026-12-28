# Chat Memory & Workstream Records Starter (`your-project-records`)

> **Keep This Repository PRIVATE:** Store your real project decisions, open questions, regression ledgers, and workstream state in a **private** GitHub repository—separate from both public open-source code and production secrets.

## Layout
- `REVIEW.md` — Tamper-proof review rubric read from `main` (max 3 review rounds).
- `.github/workflows/records-ci.yml` — Full-history (`fetch-depth: 0`) CI running `check_records.sh`, `privacy_check.py`, and the automated tool test suite. On a pull request the tools of `main` check it first, so it cannot pass by changing the tools. Send new tools and changed records in separate pull requests.
- `.github/CODEOWNERS` — Who has to review a change of the tools, the workflow or `REVIEW.md`. Put your GitHub name in.
- `.gitattributes` — Keeps every clone byte for byte the same. Without it, Git for Windows changes the line ends and the checks fail there.
- `records/REGISTRY.md` — One-line index of all active workstream threads.
- `records/REGRESSIONS.md` — **Tier 1** system & coordination regressions (mapped 1-to-1 to automated tests).
- `records/workstreams/<slug>/` — One isolated folder per project/workstream (`example-store`, `example-podcast`, etc.), each with its own `STATE.md`, `REGRESSIONS.md` (**Tier 2** workstream invariants), `WORK_LEDGER.csv`, `DECISION_LOG.md`, `QUESTION_ROUTING.csv`, and `EXTERNAL_HASHES.tsv`.
- `records/ops/` — `THREE_DAY_CHECK.md` (the records check that is due every three days: its dates, its procedure and who starts it, a Cloud Scheduled Task or you), `CHECK_LOG.md` (its reports, append-only), and `VARIANCE_LOG.md`.
- `records/evidence/` — `SCOPE` and `CAPTURE_MANIFEST.csv` (raw backup coverage metadata; raw full-body JSONL logs stay in private cloud storage, never in Git).
- `records/tools/` — Deterministic Layer-3 scripts and automated tests (`tests/test_starter_tools.py`). `rk_validate.py` is the one canonical validator (Python 3.8+ standard library, the same file rk-guard ships); `check_records.sh`, `refresh_sums.sh`, `build_index.sh` and `mark_superseded.sh` are thin wrappers around it. `ask_once_check.sh` is the pre-ask check (a one-line wrapper around `ask_once.py`: per-source coverage, exit 3 when incomplete, `INDEX_MAX_AGE_MIN`); `route_answer.py` moves an owner answer through its lifecycle in `QUESTION_ROUTING.csv` and `ROUTING_EVENTS.csv` and keeps the workstream's `STATE.md` count; `owner_message_index.py` builds the verified owner-message index. Also `privacy_check.py` and `diff_to_regression.py`.
- `records/rk-config.json` — schema version, minimum validator version and `initialized_utc` (empty until you initialize).
- `records/EVIDENCE.csv` and `records/workstreams/<slug>/EVIDENCE.csv` — evidence identity: one row per ledger item and evidence reference with the SHA-256 `verified_digest` last reviewed. When evidence changes, `check_records.sh` fails until someone records a review: `python3 -I records/tools/rk_validate.py review --ledger ST-01 --ref records/workstreams/example-store/STATE.md --note "what you checked"`. To end an association, keep its row with `--result retired --note "why"`; against a base, a row removed from an item that is not `Dropped` fails (`EVIDENCE_REMOVED`) unless it is retired or the replacing row's note says `replaces <old reference>`. Evidence that cannot be looked up offline, such as a web page, passes as `UNKNOWN`. `bash records/tools/check_records.sh --strict` also fails for each `Done` item that rests on such evidence, and for each part of an item (`[A1]`, `[A2]`) that no looked-up evidence names in its `review_note` (`covers: A1,A2`). The scheduled check lists these items.

## Start
This starter ships uninitialized: no owner decisions, no check runs and no deadlines. When you adopt it, replace the
example workstreams in `records/REGISTRY.md`, then start the clocks:
```bash
python3 -I records/tools/rk_validate.py init
```
Within 3 days after that, say on the `Scheduled task:` line of `records/ops/THREE_DAY_CHECK.md` what starts the records
check (`BY HAND` when nothing does), and have the first check done. A day later `check_records.sh` fails without them.

## Quick Verify
```bash
bash records/tools/refresh_sums.sh
bash records/tools/check_records.sh
python3 -I records/tools/privacy_check.py
python3 -I records/tools/tests/test_starter_tools.py
```
`check_records.sh` and `privacy_check.py` check your records. `test_starter_tools.py` checks only the tools: it copies
`records/tools/`, runs it on example records of its own and never reads yours, so it keeps passing as your records grow.
If it fails, look for the cause in `records/tools/`, not in your records.
