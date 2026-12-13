# Security policy

## Reporting a problem

Please report a security problem privately, not in a public issue. Use GitHub's private
reporting: open the repository's **Security** tab and choose **Report a vulnerability**.

Include the edition and version (`rk-guard` plugin, `starter-template`, or `chat-edition`),
what an attacker or misbehaving agent could do, and the steps to reproduce it. You will get
a reply when the report has been read.

## What counts

Examples:

- A hook or tool in `plugins/rk-guard/` or `starter-template/records/tools/` bypasses a
  fail-closed gate (for example: direct push to `main`, cross-workstream file read/write
  while bound to another workstream, or silent suppression of hook errors).
- `privacy_check.py` fails to flag an obvious secret token or forbidden raw transcript file.
- A hook stores raw message bodies, secrets, or credentials inside `/tmp/` state files or
  writes outside the documented hook state directory.

## Important boundary

`rk-guard` is an agent-workflow guardrail and operational record-keeping layer—not a
platform-level sandbox or operating-system security boundary. Always keep your real project
records in a **private** repository with GitHub Branch Protection enabled on `main`, and
never commit secrets, raw transcripts, or private customer data to Git.

## Supported versions

Only the latest release receives security fixes.
