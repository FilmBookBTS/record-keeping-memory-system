#!/usr/bin/env bash
# Mark a project-files draft as superseded by a later decision (R15, methodology §5.12).
# A draft records what was known when it was written. When a decision settles a gap, question or open point in it,
# add a dated note at its top in the same turn, so nobody reads the draft as current state.
#
# Usage: bash records/tools/mark_superseded.sh FILE DECISION_ID "what the decision settled" [--date YYYY-MM-DD]
#   FILE        a text draft (Markdown or plain text) in the project files, never a file under records/
#   DECISION_ID D-nn, BF-nn or Q-nn from records/DECISION_LOG.md, or <PREFIX>-Dnn from that workstream's log
# The id must exist in its decision log. Running it again with the same decision id changes nothing.
# Exit 0 = marked or already marked, 2 = usage error, 3 = refused (unknown id or prefix).
set -eu
[ $# -ge 3 ] || { sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
exec python3 -I "$(dirname "$0")/rk_validate.py" supersede "$@"
