# System & Coordination Regression Ledger (Tier 1 — Family J)

Your own record-keeping and coordination failures go here, one row each, mapped to the check that now catches them.
This starter ships empty: the kit's own incidents are kept in one canonical register, `plugins/rk-guard/REGRESSIONS.md`
in the rk-guard repository, and are cited here as `rk-guard:REG-NNN` when one of your rows depends on them.
Brand-specific copy/product regressions live in `records/workstreams/<slug>/REGRESSIONS.md` (Tier 2).

`check_records.sh` requires IDs `REG-NNN`, valid dates, and, for any row whose enforcement tier blocks or refuses
(`CI-BLOCKS`, `HOOK-BLOCKS`, `SCRIPT-REFUSES`), a test reference that exists: `path/to/test_file.py::test_name` in this
repository, or `rk-guard:REG-NNN`.

| ID | Date | Incident / What Went Wrong | Rule / Fix | Enforcement Tier | Automated Test / Check |
|---|---|---|---|---|---|
