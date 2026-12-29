# Contributing

Thank you for taking the time to help improve the Record-Keeping Memory System.

## Reporting a problem

Open a GitHub issue describing:
- Which component you use (`plugins/rk-guard`, `starter-template`, or `chat-edition`),
- Its version and your host (see [docs/COMPATIBILITY.md](docs/COMPATIBILITY.md)),
- The exact command or scenario, what you expected, and what actually happened.

Remove any private project names, secrets, or customer data before posting.
For a security problem, do not open a public issue—follow [SECURITY.md](SECURITY.md).

## Changes that are welcome

- Deterministic fixes and new regression tests in `plugins/rk-guard/tests/test_rk_guard.py`,
  `starter-template/records/tools/tests/test_starter_tools.py` or, for checks that span components,
  `tests/test_repository.py`. The plugin and starter suites must keep passing with only their own folder.
- Improvements to `check_records.sh`, `privacy_check.py`, `owner_message_index.py`, or
  `diff_to_regression.py` that keep zero external dependencies (Python 3 stdlib + POSIX bash).
- Clearer documentation, setup guides, or honest limitations grounded in real test runs.

## Required checks before opening a PR

Every bug fix must add a regression entry to `REGRESSIONS.md` and a matching automated test:

```bash
python3 -I plugins/rk-guard/tests/test_rk_guard.py
python3 -I tests/test_repository.py
python3 -I tools/check_regression_refs.py
cd starter-template
CHECK_BRANCHES=0 bash records/tools/check_records.sh
python3 -I records/tools/privacy_check.py
python3 -I records/tools/tests/test_starter_tools.py
```

Also:

- The demo, the recorded test results, the README graphics and the walkthrough page are generated
  from invented data. After a change that affects them, run, from the repository root:
  `python3 -I tools/record_results.py` (it takes about fifteen minutes; a change of the plugin needs a new record),
  `python3 -I tools/record_demo.py`, `python3 -I tools/readme_art.py` and
  `python3 -I tools/build_site.py`, and commit the output; each `--check` run must pass.
- `tools/record_results.py` writes `docs/examples/test-results-candidate.json`. Never edit or regenerate the record of a
  release, `docs/examples/test-results-X.Y.Z.json`; its checks fail if it changes (`REG-056`).
- `plugins/rk-guard/FILES.sha256` is the list of the last release. Only the pull request that prepares a release renews
  it, from the new ZIP: `unzip -p DIR/rk-guard.zip FILES.sha256 > plugins/rk-guard/FILES.sha256` (`REG-064`).
  `claude --plugin-dir plugins/rk-guard` tries a checkout; its sessions say that the plugin was changed, and it was.
- Use invented names and IDs only (for example `example-store`, `ST-Q1`). Never copy a real record.

## Preparing a release

One pull request holds all of it, in this order:

1. Write the new version wherever the old one means the current one. The tests in `TestVersionsAndCompatibility` name
   most of the places. History keeps the old one: the change list, the regression log and "since 1.0.3".
2. In `CHANGELOG.md` the heading "Unreleased" becomes `## X.Y.Z — YYYY-MM-DD`. Every file of the release gets this date.
3. Renew `plugins/rk-guard/FILES.sha256` as described above, and set `RELEASED_BUILD` in `tests/test_repository.py` to the
   build that `tools/build_release.py` prints.
4. Record the demo and the test results. Then make the results the record of this release with
   `python3 -I tools/record_results.py --publish`, and add the lines that it prints.
5. Draw the pictures and the page again, and write the new numbers into `README.md`.

After the merge, tag that commit `vX.Y.Z`, build the files from the tag with `tools/build_release.py`, check them with
`tools/verify_release.py --dist DIR`, and publish the release with all of them. Its text names the build of the plugin. The
marketplace takes the plugin from the tag, so nobody can install it between the merge and the release.

## Things to avoid

- Adding third-party runtime dependencies to the hook or Layer-3 scripts.
- Claims in the README or docs that are not backed by actual test evidence.
- Changes that silently bypass owner approval gates, branch protection, or `privacy_check.py`.
