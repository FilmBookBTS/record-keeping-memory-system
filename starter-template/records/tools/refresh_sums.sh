#!/usr/bin/env bash
# Rebuilds records/SHA256SUMS over every file in records/ except itself (one shared inventory with the checker).
# Run from the repository root. Never use it to acknowledge changed evidence: that needs `rk_validate.py review`.
set -eu
exec python3 -I "$(dirname "$0")/rk_validate.py" refresh-sums
