#!/usr/bin/env bash
# PRE-ASK CHECK (ask-once, R14, R15, REG-016, rk-guard:REG-018). Run it BEFORE putting a question or decision to the
# owner, asking the owner for a file, telling the owner to do a step, or calling anything "still open". Quote the
# block it prints (RUN line, SOURCES, COVERAGE, NOT SEARCHED, hits or NEAR-MATCH lines, result line).
#
# Usage: bash records/tools/ask_once_check.sh [--any] [--workstream SLUG] [--since YYYY-MM-DD] [--until YYYY-MM-DD]
#                                              TERM ["a phrase"] ["alt1|alt2"] ...
# Env:   REMOTE (origin), BASE (main), NO_FETCH=1, FETCH_MAX_AGE_MIN (15), PF_DIR (/mnt/project-files), FROZEN_DIR,
#        FROZEN_FILES, UPLOADS_DIR, OWNER_INDEX, INDEX_MAX_AGE_MIN (30; INDEX_MAX_AGE_H is migrated), SHOW_LINES (0),
#        RECORDS_ONLY=1, RK_WORKSTREAM_SCOPE, RK_SCOPE_ROLE (coordinator|records), SOURCES_CONF, PF_MAX_MB (20).
# Exit:  0 found; 1 NO RECORD FOUND with complete coverage; 2 usage or git error; 3 INCOMPLETE (not "no record").
#
# The search runs in ask_once.py (Python standard library only, no GNU-only tools: Codex RK-051). Read its header
# for the coverage model.
exec python3 -I "$(dirname "$0")/ask_once.py" "$@"
