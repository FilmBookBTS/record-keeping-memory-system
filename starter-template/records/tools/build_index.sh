#!/usr/bin/env bash
# Rebuilds records/ARTIFACT_INDEX.tsv: one row per tracked artifact with its SHA-256 (batched git reads).
# Read-only on every source. Run from the repository root after `git fetch origin`.
# Usage: bash records/tools/build_index.sh [extra-dir ...]
# Env: BRANCHES ("main"), SKIP_PATTERN ("^records/"), EXTRA_GLOBS ("*.md *.csv *.pdf").
# Rows of a store that was not scanned, or whose scan did not complete, are carried forward unchanged.
set -eu
exec python3 -I "$(dirname "$0")/rk_validate.py" build-index "$@"
