#!/bin/sh
# Starts the hook with the first Python 3.8 or later of this computer (REG-065).
# Usage: sh rk_start.sh EVENT, with the JSON of the event on stdin.

case $0 in */*) here=${0%/*};; *) here=.;; esac
for python in python3 python "py -3"; do
  command -v "${python%% *}" >/dev/null 2>&1 || continue
  $python "$here/rk_start.py"
  code=$?
  case $code in 0|2) exit "$code";; esac
  # That was no answer of the hook. A Python that works has read the event by now, so no other one can take over.
  $python -c 'import sys; sys.exit(sys.version_info < (3, 8))' >/dev/null 2>&1 && exit "$code"
done

why="rk-guard needs Python 3.8 or later. This computer has none that starts (tried: python3, python and py -3), so \
rk-guard cannot check anything here."
advice="Until that changes it refuses every tool call. Tell the owner so in plain words. They can install Python 3.8 or \
later (https://www.python.org/downloads/) and start a new session, or switch rk-guard off: with \"claude plugin disable \
rk-guard@record-keeping-memory-system\" in a terminal, or with its switch under Customize > Plugins in the Claude app."
mode=${RK_GUARD_MODE#"${RK_GUARD_MODE%%[![:space:]]*}"}  # without the spaces around it, as in rk_guard.py
mode=${mode%"${mode##*[![:space:]]}"}
case $mode in
  [Oo][Ff][Ff]|[Oo][Bb][Ss][Ee][Rr][Vv][Ee]) [ "$1" != SessionStart ] || echo "$why"; exit 0;;
esac
case $1 in
  PreToolUse) echo "RK_GUARD[NO_PYTHON]: $why $advice" >&2; exit 2;;
  SessionStart) echo "$why $advice";;
  *) echo "$why" >&2; exit 1;;  # 2 would erase the owner's prompt, stop the compaction or send Claude back to work
esac
