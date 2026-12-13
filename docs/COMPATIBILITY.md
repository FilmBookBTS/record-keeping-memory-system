# Host compatibility matrix (matrix version 1.0.3)

`rk-guard` is a set of Claude Code hooks. A host can rename its tools or change its hook payloads without a plugin
release, so this matrix says, host by host, what has actually been tested. It is the same matrix the hook carries
in code: `python3 plugins/rk-guard/hooks/rk_guard.py --compat` prints it as JSON, with the host it detects.
`tests/test_repository.py` fails when this page and the code disagree (Codex `RK-040`).

| Host key | Host | Status | Hook events used | What is verified | Known limits |
|---|---|---|---|---|---|
| `claude-code-projects` | Claude Code Projects Beta (cloud threads and Project Coordinator) | **supported** | `SessionStart`, `PreCompact`, `PreToolUse`, `PostToolUse` | Offline tests replay Claude Code hook payloads. The Coordinator's send and read tool names are pinned with `RK_THREAD_SEND_TOOLS` / `RK_THREAD_READ_TOOLS` after `observe`-mode discovery. | `Stop` is skipped in cloud threads. A hook sees tool calls, not the context the server assembles for a thread, so it cannot establish workstream isolation end to end. |
| `claude-code-cli` | Claude Code CLI (local) | **supported** | `SessionStart`, `PreCompact`, `PreToolUse`, `PostToolUse`, `Stop` | Offline tests replay Claude Code hook payloads, including the local `Stop` fallback. | Hooks load in new sessions only. Tools outside the `hooks.json` matchers are not observed. |
| `claude-ai-chat` | claude.ai regular chat (`chat-edition/` skills) | **prompt-only** | none | Nothing is enforced by code. The chat-edition skills are instructions only. | No hooks, no Git, and no commands unless the chat has a code tool. Every rule is guidance. |
| `codex-cli` | Codex CLI (local) | **experimental** | `SessionStart`, `PreToolUse`, `PostToolUse`, `Stop` | Not verified. No end-to-end Codex install and integration test exists yet. | Codex tool names and payload shapes differ from Claude Code and are not mapped by an adapter. Treat every gate as unverified on Codex until dedicated end-to-end tests pass. |

## How the hook picks a host

1. `RK_HOST` when it is set. A value that is not in the matrix is reported, never guessed: `SessionStart` adds a
   coverage note and prints `RK_GUARD_DIAG[HOST_UNSUPPORTED]`.
2. Otherwise `claude-code-projects` when `CLAUDE_CODE_REMOTE=true`.
3. Otherwise `claude-code-cli`.

Codex is never inferred. Set `RK_HOST=codex-cli` to run the hooks there; every new session then gets an
`EXPERIMENTAL` coverage note and `RK_GUARD_DIAG[HOST_EXPERIMENTAL]`.

## Where the hook sees owner messages

Each host in the matrix has an `owner_messages` value (`rk_guard.py --compat`). It decides where the post-compaction
notice can be enforced (`REG-046`):

| `owner_messages` | Hosts | What the hook checks |
|---|---|---|
| `tool` | `claude-code-projects` | Every `post_message` call before it is sent, and every decision card: both wait for every recovery step and for the compaction notice. |
| `final-reply` | `claude-code-cli`, `codex-cli` | The final reply at `Stop`, after it is shown, once per turn. Plain text before a tool call is invisible to the hook, so writes and decision cards never wait for the notice there. |
| `none` | `claude-ai-chat` | Nothing: the rule is guidance only. |

Writes wait for the skill reload and the records re-read on every host, never for the notice.

## Python and operating systems

| Environment | Status | Evidence |
|---|---|---|
| Linux, Python 3.8 | Tested | GitHub Actions, `ubuntu-22.04` |
| Linux, Python 3.13 | Tested | GitHub Actions, `ubuntu-latest` |
| macOS, system `bash` and `python3` | Tested by hand | The `tests-macos` job runs the plugin, starter and repository tests. It is skipped on a private repository unless started by hand, because macOS minutes cost more. |
| Python 3.9 to 3.12 | Not tested | Expected to work (standard library only), not run in CI |
| Windows (native) | Not tested | The shell wrappers need `bash`. The state lock falls back to a lock file. |
| Windows with WSL | Not tested | Expected to behave like Linux |
