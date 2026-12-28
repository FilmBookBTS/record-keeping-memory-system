# Installation & Quick Start (release 1.0.3)

Each release ships as separate ZIPs with a `SHA256SUMS` file: `rk-guard-1.0.3.zip` (the plugin),
`records-starter-1.0.3.zip` (the private records repository starter), `chat-edition-1.0.3.zip` (the claude.ai
skills) and `public-release.zip` (all of it, with the docs). Check a download with `sha256sum -c SHA256SUMS`
(macOS: `shasum -a 256 -c SHA256SUMS`). What is tested on which host: [COMPATIBILITY.md](COMPATIBILITY.md).

Choose the setup that matches where you work:
1. [Claude Code Projects Beta (Recommended for Multi-Workstream Coordination)](#1-claude-code-projects-beta-multi-workstream)
2. [Claude Code CLI (Local Repositories)](#2-claude-code-cli-local-repositories)
3. [Regular `claude.ai` Chat (No Coding / No Hooks)](#3-regular-claudeai-chat-chat-edition)
4. [Migrating Existing Long ChatGPT Chats](#4-migrating-existing-chatgpt-chats)

---

## 1. Claude Code Projects Beta (Multi-Workstream)

### Step A — Account Settings (2 minutes)
1. **Install `rk-guard`:** Zip [`plugins/rk-guard/`](../plugins/rk-guard/) (or install via the
   plugin marketplace entry in [`.claude-plugin/marketplace.json`](../.claude-plugin/marketplace.json))
   at `claude.ai/customize/plugins/yours` and toggle **`rk-guard` ON**.
2. **Pause Shared Auto-Memory:** In Claude Memory settings, set **Generate memory from chats**
   to **Paused** so cloud threads do not cross-pollinate via a shared `MEMORY.md`. You can leave
   **Search and reference past chats** **ON** for personal chats.
3. **Trim unused connectors:** Disable connectors you do not need (`claude.ai/customize/connectors`)
   to reclaim context window tokens.

### Step B — Create ONE Private Records Repository (3 minutes)
> **Always make your own records repository `PRIVATE`!** Never store real business decisions,
> copy, pricing, or handoffs in a public repo.

1. Create a new **private** GitHub repository (for example, `your-org/your-project-records`)
   populated from [`starter-template/`](../starter-template/).
2. Enable a **Branch Protection Ruleset** on `main`:
   - Restrict deletions & block force pushes
   - Require a pull request before merging
   - Require status check **`verify-records`** to pass
3. Start the records' clocks once (the starter ships uninitialized, with no deadlines), then verify locally (or via GitHub Actions CI):
   ```bash
   python3 -I records/tools/rk_validate.py init
   bash records/tools/refresh_sums.sh
   bash records/tools/check_records.sh
   python3 -I records/tools/privacy_check.py
   python3 -I records/tools/tests/test_starter_tools.py
   ```
   The last command tests the tools on example records of its own, never on yours. A repository made from the 1.0.3
   starter has an older copy of that file: it fails once the clocks are started or an example workstream is replaced,
   and the `verify-records` check fails with it (`REG-060`). Replace it with
   [the current file](../starter-template/records/tools/tests/test_starter_tools.py), then run
   `bash records/tools/refresh_sums.sh`.

   When Claude does this, `refresh_sums.sh` and the commit are two calls. The hook checks what a commit will hold before
   the call runs, so it refuses a commit behind a command that changes files
   ([what it checks](LIMITATIONS.md#commits-reg-058)).

### Step C — Create Your Claude Project & Scheduled Audit (3 minutes)
1. Create one Project in Claude Code Projects Beta connected to your private records repo.
2. Paste **Template A** from [docs/PROMPT_TEMPLATES.md](PROMPT_TEMPLATES.md) into **Project Instructions**.
3. *(Needed for the Coordinator's reply gates when it has no local repo clone)* Upload a tiny project file
   named `rk_enabled.json` containing `{"enabled": true}`. Without it, a `records/` folder or
   `RK_GUARD_ENABLED=1`, no reply is checked; the SessionStart message says so.
4. Set up one **Cloud Scheduled Task** at `claude.ai/code/routines`:
   - **Schedule:** Daily at `09:07` (skips cleanly unless `CHECK_LOG.md` is >=72h old)
   - **Repository:** your private records repo
   - **Environment:** `Default`
   - **Connectors:** only your external Drive connector (if mirroring <=3 MB check reports), or none
   - **Prompt:** `"Follow records/ops/THREE_DAY_CHECK.md exactly. Inspect live websites and external services read-only and change nothing there. Write only to this records repository, on a claude/ branch, and open a PR; never merge without explicit owner approval."`
   - Record the returned Task ID on the `Scheduled task:` line of `records/ops/THREE_DAY_CHECK.md` via PR.

### Step D — 60-Second `"go"` Isolation Smoke Test
1. Tell your Coordinator to create two test threads (`pod-test` bound to `example-podcast`,
   `store-test` bound to `example-store`) with one open question each.
2. Answer both in **one combined message**.
3. Wait for the Coordinator to echo the clean per-workstream split and ask for **`go`**. Reply: **`go`**.
4. Ask each worker thread directly whether it saw any word from the other workstream in its
   dispatch, and verify neither PR diff touches the other workstream folder. Close the test PRs
   and delete their branches once confirmed.

---

## 2. Claude Code CLI (Local Repositories)

1. Install the plugin from this repository using Claude Code's marketplace / plugin loader:
   - Manifest: [`.claude-plugin/marketplace.json`](../.claude-plugin/marketplace.json)
   - Plugin directory: [`plugins/rk-guard/`](../plugins/rk-guard/) (or unzip `rk-guard-1.0.3.zip`)
2. Make your private records repository from the **whole** starter, not only `records/` (Codex `RK-079`):
   `records/`, `.github/workflows/records-ci.yml`, `.github/PULL_REQUEST_TEMPLATE.md`, `REVIEW.md` and
   `.gitignore`. Unzip `records-starter-1.0.3.zip` at the repository root, or copy those paths from
   [`starter-template/`](../starter-template/). Then run `python3 -I records/tools/rk_validate.py init`.
   - **Local-only (no GitHub):** if you copy only `records/`, you keep the tools and the commit-time hook
     checks, but nothing re-checks a commit on a server, and nobody reviews against `REVIEW.md`. That is a
     weaker guarantee: run `check_records.sh` and `privacy_check.py` yourself before every commit.
3. Run `/doctor` occasionally in Claude Code CLI to keep skill listings and hooks fast and lean.
4. Optional environment variables:
   - `RK_GUARD_MODE=observe` — logs hook checks without blocking and records MCP tool names
     (keys only, never message bodies) to `rk_guard_tool_discovery.jsonl` in the state directory
     (`RK_STATE_DIR`, else `$XDG_STATE_HOME/rk-guard`, else `~/.local/state/rk-guard`).
   - `RK_THREAD_SEND_TOOLS` / `RK_THREAD_READ_TOOLS` — comma-separated overrides if platform
     MCP tool names change.
   - `RK_LIVE_CHECK_TOOLS` — comma-separated names of extra connector tools that read one pull request from GitHub
     and take the owner, repository and number (see [LIMITATIONS.md](LIMITATIONS.md#live-state-claims-reg-055)).
   - `RK_RECOVERY_READ_TOOLS` — comma-separated names of connector tools that only read. They may run while a session
     reads its records again after a compaction (see
     [LIMITATIONS.md](LIMITATIONS.md#recovery-after-a-compaction-reg-059)).
   - `RK_WORKSTREAM_SCOPE=<slug>` — explicitly binds a worker session to one workstream.
   - `RK_HOST` — names the host when it cannot be detected (see [COMPATIBILITY.md](COMPATIBILITY.md)).

### Codex CLI (experimental)

The hooks are **not verified** on Codex CLI: there is no end-to-end install and integration test yet, and Codex
tool names and payloads are not mapped by an adapter. If you try it, set `RK_HOST=codex-cli`; every session then
starts with an `EXPERIMENTAL` coverage note. Treat every gate as unverified there.

---

## 3. Regular `claude.ai` Chat (`chat-edition/`)

A `claude.ai` chat ignores the hooks of a plugin, unless the account has the unified Claude experience, and there the
gates are not verified yet ([COMPATIBILITY.md](COMPATIBILITY.md#ordinary-claude-chats)). Use the standalone skills in
[`chat-edition/`](../chat-edition/) (`record-keeping`, `verify-facts`, `roast`). See
[`chat-edition/README.md`](../chat-edition/README.md).

---

## 4. Migrating Existing ChatGPT Chats

Use **Template B (v2)** in [docs/PROMPT_TEMPLATES.md](PROMPT_TEMPLATES.md) inside each open
ChatGPT thread to export both a downloadable workspace `.zip` and a verbatim Markdown handoff
packet in one shot. Save both to a **private intake folder outside Git**, then use **Template C**: the workstream
thread reviews the packet with you and promotes only the approved, scoped records into the repository. Send
**only one workstream per Coordinator message** to keep every new thread isolated from birth. Keep original
ChatGPT chats untouched as a read-only archive.
