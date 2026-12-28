#!/usr/bin/env bash
# Thin compatibility entry point (rk-guard 1.0.3). Every check lives in records/tools/rk_validate.py, the same
# standard-library validator the rk-guard plugin ships, so local runs, the commit gate and CI cannot drift apart.
# Usage: bash records/tools/check_records.sh [--snapshot worktree|index|tree:REV] [--compare-base REV] [--now UTC] [--json]
#        [--strict] (also fails for finished items whose evidence cannot be looked up here)
# Env kept from earlier versions: CHECK_BRANCHES (1), REMOTE (origin), BASE (main), LEGACY_QUOTES_WARN (0); RK_NOW.
# Exit 0 = PASS (warnings allowed), 1 = FAIL.
set -u
command -v python3 >/dev/null || { echo "FAIL: python3 needed"; exit 1; }
[ -d records ] || { echo "FAIL: no records/ folder here"; exit 1; }
exec python3 -I "$(dirname "$0")/rk_validate.py" check "$@"
