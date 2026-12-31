# Host compatibility matrix (matrix version 1.0.5)

`rk-guard` is a set of Claude Code hooks. A host can rename its tools or change its hook payloads without a plugin
release, so this matrix says, host by host, what has actually been tested. It is the same matrix the hook carries
in code: `python3 plugins/rk-guard/hooks/rk_guard.py --compat` prints it as JSON, with the host it detects.
`tests/test_repository.py` fails when this page and the code disagree (Codex `RK-040`).

| Host key | Host | Status | Hook events used | What is verified | Known limits |
|---|---|---|---|---|---|
| `claude-code-projects` | Claude Code Projects Beta (cloud threads and Project Coordinator) | **supported** | `SessionStart`, `UserPromptSubmit`, `PreCompact`, `PreToolUse`, `PostToolUse` | Offline tests replay Claude Code hook payloads. The Coordinator's send and read tool names are pinned with `RK_THREAD_SEND_TOOLS` / `RK_THREAD_READ_TOOLS` after `observe`-mode discovery. | `Stop` is skipped in cloud threads. A hook sees tool calls, not the context the server assembles for a thread, so it cannot establish workstream isolation end to end. |
| `claude-code-cli` | Claude Code CLI (local), and every other session that runs the hooks of a plugin | **supported** | `SessionStart`, `UserPromptSubmit`, `PreCompact`, `PreToolUse`, `PostToolUse`, `Stop` | Offline tests replay Claude Code hook payloads, including the local `Stop` fallback. | Hooks load in new sessions only. The final reply is seen at `Stop`, after it is shown. |
| `claude-ai-chat` | claude.ai chat without the unified Claude experience (`chat-edition/` skills) | **prompt-only** | none | Nothing is enforced by code. The chat-edition skills are instructions only. | No hooks, no Git, and no commands unless the chat has a code tool. Every rule is guidance. |
| `codex-cli` | Codex CLI (local) | **experimental** | `SessionStart`, `PreToolUse`, `PostToolUse`, `Stop` | Not verified. No end-to-end Codex install and integration test exists yet. | Codex tool names and payload shapes differ from Claude Code and are not mapped by an adapter. It changes files with `apply_patch`, which no check of the hook reads. Treat every gate as unverified on Codex until dedicated end-to-end tests pass. |

## How the hook picks a host

1. `RK_HOST` when it is set. A value that is not in the matrix is reported, never guessed: `SessionStart` adds a
   coverage note and prints `RK_GUARD_DIAG[HOST_UNSUPPORTED]`.
2. Otherwise `claude-code-projects` when `CLAUDE_CODE_REMOTE=true` and the session carries a sign of a project
   (`REG-070`): `CLAUDE_CODE_PROJECTS_SESSION` is set, or `CLAUDE_CODE_ENTRYPOINT` is `remote_projects` or missing.
   Anthropic does not document these signs, so they may change. Set `RK_HOST` when the guess is wrong.
3. Otherwise `claude-code-cli`: a terminal, an editor, a cloud session outside a project, and a Claude chat that runs
   the hooks of a plugin.

Codex is never inferred. Set `RK_HOST=codex-cli` to run the hooks there; every new session then gets an
`EXPERIMENTAL` coverage note and `RK_GUARD_DIAG[HOST_EXPERIMENTAL]`.

`python3 plugins/rk-guard/hooks/rk_guard.py --seen` prints which hook events have run on a machine, for which host key,
and on which day each one last ran. It keeps nothing else.

## Ordinary Claude chats

Anthropic joined Cowork and chat in September 2026 ([its announcement](https://claude.com/changelog/cowork-and-chat-are-one-claude)).
A chat of an account with that unified experience runs the hooks of a plugin, and a chat without it ignores them
([Anthropic's table](https://claude.com/docs/plugins/platform-support), read on 2026-12-28). Accounts move over in stages.

The hook treats a chat with the unified experience as `claude-code-cli`. This has not been tested end to end: the one thing
seen so far is that at least one hook of 1.0.3 ran in such a chat. Which events run there is not known yet. Treat the gates
as unverified in chats, and use the skills of the [chat edition](../chat-edition/README.md) either way.

## Where the hook sees owner messages

Each host in the matrix has an `owner_messages` value (`rk_guard.py --compat`). It decides where the post-compaction
notice can be enforced (`REG-046`):

| `owner_messages` | Hosts | What the hook checks |
|---|---|---|
| `tool` | `claude-code-projects` | Every `post_message` call before it is sent, and every decision card: both wait for every recovery step and for the compaction notice. |
| `final-reply` | `claude-code-cli`, `codex-cli` | The final reply at `Stop`, after it is shown. When it is refused, Claude is asked to write the whole reply again, and that one passes, so that a session cannot hang there. Plain text before a tool call is invisible to the hook, so no call waits for the notice there, and it has to stand in the final reply. |
| `none` | `claude-ai-chat` | Nothing: the rule is guidance only. |

Where the value is `tool`, a prompt also says who wrote each message in it. So only there can the owner open a merge in the
chat ([how](LIMITATIONS.md#a-merge-by-the-owners-own-words-reg-084), `REG-084`).

On every host, what else goes to the owner by a tool gets the same reply checks (`REG-070`): `SendUserMessage`, a push
notification, an edited message, a card with a text, and a message to the coordinator, who passes it on.

Every call that may change something waits for the skill reload and the records re-read on every host, never for the
notice ([what waits](LIMITATIONS.md#recovery-after-a-compaction-reg-059)).

## Python and operating systems

| Environment | Status | Evidence |
|---|---|---|
| Linux, Python 3.8 | Tested | GitHub Actions on every pull request, `ubuntu-22.04` |
| Linux, Python 3.13 | Tested | GitHub Actions on every pull request, `ubuntu-latest` |
| macOS, system `bash` and `python3` | Tested | GitHub Actions on every pull request, the job `tests-macos` |
| Linux, Python 3.11 and 3.12 | Tested by hand | The tests of the plugin and of the starter, before the release |
| Linux, Python 3.9 and 3.10 | Not tested with this version | Expected to work, because 3.8 and 3.11 do |
| Windows with Git for Windows | Not supported yet | [Tried in part](#windows). Claude Code usually gives its commands to PowerShell there, and rk-guard does not read those |
| Windows without Git for Windows | Does not work, by Claude Code's documentation | PowerShell cannot start the hooks, so every tool call is refused. Install Git for Windows, or name its `bash.exe` in `CLAUDE_CODE_GIT_BASH_PATH` when Claude Code does not find it. |
| Windows with WSL | Not tested | Expected to behave like Linux |

### Windows

**What stands in the way.** On Windows, Claude Code has a second shell tool, `PowerShell`, and
[its documentation](https://code.claude.com/docs/en/tools-reference#powershell-tool) says that Claude uses it first (read on
2026-12-29). rk-guard reads only commands for Bash. So a push, a merge or a commit that runs in PowerShell is not checked.

**What we tried.** On 2026-12-29 we started the hooks on a Windows computer of GitHub, with Git for Windows and Python
3.12, in the way in which Claude Code starts them. We gave them 97 cases: pushes, merges and commits through Bash, a
compaction, and replies. 95 went as intended. The other two were `rm -rf /c` and `rm -rf C:/`: they empty a whole drive
there, and they are not refused. The hooks also read the 2,396 commands that stand in the plugin's tests, and judged each as
on Linux. In an older records repository, one without `records/rk-config.json`, every commit was refused, because Windows
started another `bash` for its check, the one of WSL. No session of Claude Code itself was tried on Windows.

**If you want to try it all the same,** set `CLAUDE_CODE_USE_POWERSHELL_TOOL=0` in the environment or in the `env` block
of a settings file. By its documentation, Claude Code then runs its commands in Bash. We have not tried that.
