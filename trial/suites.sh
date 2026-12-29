#!/bin/bash
# suites.sh SUITE PART: the test classes of one suite one after the other, each with a limit of time. Of the plugin's
# classes only every fourth one, beginning with PART. A throwaway file of a trial, not a part of rk-guard.
runner=$(cd "${0%/*}" && pwd -W 2>/dev/null || pwd)/run.py; out=$(mktemp)
case $1 in
  plugin) file=plugins/rk-guard/tests/test_rk_guard.py; every=4;;
  starter) cd starter-template || exit; file=records/tools/tests/test_starter_tools.py; every=1;;
  repository) file=tests/test_repository.py; every=1;;
esac
echo "$OSTYPE, bash $BASH_VERSION, $(python3 --version), $(git --version)"
number=0
for class in $(grep -oE '^class Test[A-Za-z0-9]+' "$file" | cut -d' ' -f2); do
  [ $((number++ % every)) -eq "$2" ] || continue
  echo "::group::$class"
  timeout 1500 python3 -I "$runner" "$file" "$class" > "$out" 2>&1
  code=$?
  tr -d '\r' < "$out" | grep -avE '^test_.* \.\.\. ok$' | cut -c1-400
  echo "::endgroup::"
  echo "RESULT $class exit $code: $(tr -d '\r' < "$out" | grep -aE '^(Ran |OK|FAILED)' | tr '\n' ' ')"
done
exit 0
