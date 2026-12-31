# Installation & Quick Start (release 1.0.5)

Each release ships as separate ZIPs with a `SHA256SUMS` file: [`rk-guard.zip`](https://github.com/FilmBookBTS/record-keeping-memory-system/releases/latest/download/rk-guard.zip) (the plugin),
[`records-starter.zip`](https://github.com/FilmBookBTS/record-keeping-memory-system/releases/latest/download/records-starter.zip) (the private records repository starter),
[`chat-edition.zip`](https://github.com/FilmBookBTS/record-keeping-memory-system/releases/latest/download/chat-edition.zip) (the claude.ai skills), one `skill-<name>.zip` per claude.ai skill, ready to upload, and
[`public-release.zip`](https://github.com/FilmBookBTS/record-keeping-memory-system/releases/latest/download/public-release.zip) (all of it, with the docs). The names carry no version, so these links always give the latest release. Check a download with `sha256sum -c SHA256SUMS`
(macOS: `shasum -a 256 -c SHA256SUMS`). What is tested on which host: [COMPATIBILITY.md](COMPATIBILITY.md).

First: [what rk-guard refuses in every repository, and what it needs](#before-you-install).

Choose the setup that matches where you work:
1. [Claude Code Projects Beta (Recommended for Multi-Workstream Coordination)](#1-claude-code-projects-beta-multi-workstream)
2. [Claude Code CLI (Local Repositories)](#2-claude-code-cli-local-repositories)
3. [Claude Chats (No Coding)](#3-claude-chats-chat-edition)
4. [Migrating Existing Long ChatGPT Chats](#4-migrating-existing-chatgpt-chats)

Later: [check, update or remove a copy](#5-check-update-or-remove-a-copy), and [the settings](#6-settings).

---

## Before You Install

**rk-guard works in every session that starts after you installed it, and in every repository there**, not only where you
keep records. In all of them it refuses the following to Claude. What you do yourself in a terminal or on GitHub stays as
it is.

| Refused in every repository | How it gets done |
|---|---|
| The merge of a pull request | In a Claude Code Project you write "merge PR 12" or choose it on a card ([how](#merge-by-your-own-words)). Everywhere, you can do it yourself or allow it with a setting ([below](#allow-pushes-and-merges)) |
| A push to `main` or `master`, and a force push to any branch, also to one of your own | You do it yourself, or you allow it with the same setting. Words in the chat don't open it |
| A change of a repository's settings or protection | You do it on GitHub's own pages. No setting allows it |
| After a compaction, when a long session was summarized: whatever may change something, until Claude has loaded its skills again and read the records, where there are any | Claude does that by itself and says so in one line |
| Every tool call, when the computer has no Python 3.8 or later | You install Python or switch rk-guard off. The refusal names both ways |

Replies and commits are checked only where records are kept. The whole list, and what gets past each check, is in
[LIMITATIONS.md](LIMITATIONS.md#what-is-enforced-at-a-glance-reg-065).

### What it needs

- Claude Code 2.1.330 or later, or a Claude Code project on claude.ai.
- Python 3.8 or later. `python3 --version` shows which one you have. Claude's cloud sessions have one.
- macOS or Linux. **Windows isn't supported yet**: Claude Code usually gives its commands to PowerShell there, and rk-guard
  reads only commands for Bash ([what we tried](COMPATIBILITY.md#windows)).

### Switch it off for one project

With Claude Code on your computer, run this in the folder of the project and start a new session. Everywhere else rk-guard
stays on.

```bash
claude plugin disable rk-guard@record-keeping-memory-system --scope local
```

A copy that came from claude.ai has another name there. For that one, write
`{"enabledPlugins": {"rk-guard@synced": false}}` into `.claude/settings.local.json` in the folder of the project.

In a cloud session this entry did nothing when we tried it. There you can switch the plugin off on claude.ai, for all
sessions of your account. Or give the project a cloud environment of its own with the variable `RK_GUARD_MODE=off`; we have
not tried that yet.

### Merge by your own words

In a Claude Code Project, Claude may merge a pull request when you asked for it yourself. Write it in a short message of
your own, or choose it on a card of Claude:

- `merge PR 12`, `Yes, please merge PR 12 and PR 13`, or `merge https://github.com/OWNER/NAME/pull/12`
- the option "Yes, merge PR 12" on a card

rk-guard then lets that pull request through once, within 24 hours. Beside the order you may write a yes, thanks, that
something is fine ("CI is green") and what comes next ("and delete the branch"). Anything else, such as a condition, a
question or a quotation, opens nothing, and neither does what anybody else writes. Claude then asks you with a card.

A later "stop", "wait", "no" or "only when the tests pass" takes your words back, as long as it isn't merged yet. The
whole list, and what rk-guard can't see, is in
[LIMITATIONS.md](LIMITATIONS.md#a-merge-by-the-owners-own-words-reg-084).

In a terminal and in an ordinary chat rk-guard can't tell who wrote a message, so there you merge yourself or use the
setting below. The same goes for a scheduled task that merges on its own: it needs a yes from you each time, or the
setting.

### Allow pushes and merges

To let Claude push to `main`, force push and merge without your word in one project on your computer, write this into
`.claude/settings.local.json` in its folder and start a new session:

```json
{"env": {"RK_OWNER_GO": "1"}}
```

From then on rk-guard does not stop any of the three there, and it does not ask you first. A ruleset on GitHub that protects
`main` still does. For cloud sessions, set `RK_OWNER_GO=1` in the cloud environment. It then counts in every project that
uses this environment.

---

## 1. Claude Code Projects Beta (Multi-Workstream)

### Step A — Account Settings (2 minutes)
1. **Install `rk-guard`:** take `rk-guard.zip` from the
   [releases](https://github.com/FilmBookBTS/record-keeping-memory-system/releases). On claude.ai open **Plugins** (or
   **Customize > Plugins**), choose **Add > Upload plugin**, and switch **`rk-guard` ON**. A ZIP that you make of the
   folder on `main` is not the release, though it has the same version number. **Add > Add marketplace** with
   `FilmBookBTS/record-keeping-memory-system` should install the release too; we have not tried that way yet. From then on
   it works in every session of your account, not only in this project ([what that means](#before-you-install)).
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
   - Require status check **`verify-records`** to pass, and branches to be up to date before merging
   - When a second account opens pull requests, such as a bot: put your GitHub name into `.github/CODEOWNERS` and
     require a review from code owners. Then you see every change of the files that check.

   For a private repository GitHub has rulesets and code owners only in its paid plans. With GitHub Free the check
   runs on every pull request, but a merge does not wait for it: look at the result yourself.
3. Start the records' clocks once (the starter ships uninitialized, with no deadlines), then verify locally (or via GitHub Actions CI):
   ```bash
   python3 -I records/tools/rk_validate.py init
   bash records/tools/refresh_sums.sh
   bash records/tools/check_records.sh
   python3 -I records/tools/privacy_check.py
   python3 -I records/tools/tests/test_starter_tools.py
   ```
   The last command tests the tools on example records of its own, never on yours. In a repository made from the 1.0.3
   starter it fails as soon as the clocks are started or an example workstream is replaced, and the `verify-records` check
   fails with it (`REG-060`): [bring the repository up to date](#update-a-records-repository).

   When Claude does this, `refresh_sums.sh` and the commit are two calls. The hook checks what a commit will hold before
   the call runs, so it refuses a commit behind a command that changes files
   ([what it checks](LIMITATIONS.md#commits-reg-058)).
4. Send new tools (`records/tools/`) and changed records in separate pull requests. `verify-records` runs the tools
   of `main` first and the pull request's own afterwards, and it refuses a pull request that changes both
   ([why](LIMITATIONS.md#the-records-check-on-github-reg-061)).

### Step C — Create Your Claude Project & Scheduled Audit (3 minutes)
1. Create one Project in Claude Code Projects Beta connected to your private records repo.
2. Paste **Template A** from [docs/PROMPT_TEMPLATES.md](PROMPT_TEMPLATES.md) into **Project Instructions**.
3. *(Needed for the Coordinator's reply gates when it has no local repo clone)* Upload a tiny project file
   named `rk_enabled.json` containing `{"enabled": true}`. Without it, a `records/` folder or
   `RK_GUARD_ENABLED=1`, no reply is checked; the SessionStart message says so.
4. Decide who starts the check of the records. It is due every three days
   ([the dates and the procedure](../starter-template/records/ops/THREE_DAY_CHECK.md)). Without scheduled tasks, write
   `BY HAND` on the `Scheduled task:` line of `records/ops/THREE_DAY_CHECK.md` via PR, and give Claude the prompt below
   yourself. Otherwise set up one **Cloud Scheduled Task** at `claude.ai/code/routines`:
   - **Schedule:** Daily at `09:07` (on most days no check is due, and it stops at its first step)
   - **Repository:** your private records repo
   - **Environment:** `Default`
   - **Connectors:** only your external Drive connector (if mirroring <=3 MB check reports), or none
   - **Prompt:** `"Follow records/ops/THREE_DAY_CHECK.md exactly. Inspect live websites and external services read-only and change nothing there. Write only to this records repository, on a claude/ branch, and open a PR; never merge without explicit owner approval."`
   - Record the returned Task ID on the `Scheduled task:` line of `records/ops/THREE_DAY_CHECK.md` via PR.
5. Have the first check done right away, with the same prompt, and merge its pull request. From four days after
   `rk_validate.py init`, `verify-records` fails when the `Scheduled task:` line has no answer or no check is accepted yet.
   Later it fails whenever the last accepted check is five days old. The error says what to do
   ([what counts as a check](LIMITATIONS.md#the-scheduled-check-of-the-records-reg-062)).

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

1. Install the plugin with one line in a terminal, then start a new session:
   ```bash
   claude plugin install rk-guard --marketplace FilmBookBTS/record-keeping-memory-system
   ```
   This installs the release that [`.claude-plugin/marketplace.json`](../.claude-plugin/marketplace.json) names, not the
   code on `main` (`REG-075`), and it adds this repository to your marketplaces, so that updates can come from it. A plugin
   that is installed on claude.ai comes to Claude Code by itself, so use one of the two ways, not both.
2. Make your private records repository from the **whole** starter, not only `records/` (Codex `RK-079`):
   `records/`, `.github/` (the workflow, `CODEOWNERS` and the pull request template), `REVIEW.md`, `.gitignore` and
   `.gitattributes`. Unzip `records-starter.zip` at the repository root, or copy those paths from
   [`starter-template/`](../starter-template/). Then run `python3 -I records/tools/rk_validate.py init`. The first check of
   the records is due within three days after that, and from day four `check_records.sh` fails without it:
   [who starts it, and how](../starter-template/records/ops/THREE_DAY_CHECK.md).
   - **Windows:** Git for Windows changes the line ends of text files unless `.gitattributes` forbids it, and then every
     check fails in a clone (`REG-076`). A repository made from the 1.0.3 starter has no such file:
     [bring it up to date](#update-a-records-repository).
   - **Local-only (no GitHub):** if you copy only `records/`, you keep the tools and the commit-time hook
     checks, but nothing re-checks a commit on a server, and nobody reviews against `REVIEW.md`. That is a
     weaker guarantee: run `check_records.sh` and `privacy_check.py` yourself before every commit.
3. Run `/doctor` occasionally in Claude Code CLI to keep skill listings and hooks fast and lean.
4. What you can change is in [the settings](#6-settings).

### Codex CLI (experimental)

The hooks are **not verified** on Codex CLI: there is no end-to-end install and integration test yet, and Codex
tool names and payloads are not mapped by an adapter. If you try it, set `RK_HOST=codex-cli`; every session then
starts with an `EXPERIMENTAL` coverage note. Treat every gate as unverified there.

---

## 3. Claude Chats (`chat-edition/`)

A Claude chat ignores the hooks of a plugin, unless the account has the unified Claude experience, and there the gates
are not verified yet ([COMPATIBILITY.md](COMPATIBILITY.md#ordinary-claude-chats)). The
[`chat-edition/`](../chat-edition/) skills work without hooks and without a repository. They keep one file,
`RECORDS.md`, in your Project's files or in a folder you connect in Claude Desktop. Setup takes about five minutes:
[`chat-edition/README.md`](../chat-edition/README.md).

---

## 4. Migrating Existing ChatGPT Chats

Use **Template B (v2)** in [docs/PROMPT_TEMPLATES.md](PROMPT_TEMPLATES.md) inside each open
ChatGPT thread to export both a downloadable workspace `.zip` and a verbatim Markdown handoff
packet in one shot. Save both to a **private intake folder outside Git**, then use **Template C**: the workstream
thread reviews the packet with you and promotes only the approved, scoped records into the repository. Send
**only one workstream per Coordinator message** to keep every new thread isolated from birth. Keep original
ChatGPT chats untouched as a read-only archive.

---

## 5. Check, Update or Remove a Copy

### Which copy is installed

Ask Claude "Which build of rk-guard is running?". At the start of a session the hook tells it the version and the first
12 digits of the build. The description of a release names the build too, from 1.0.4 on. `CHANGED since it was released`
means that a file of the copy is not the released one: install the release again. When Claude knows of no rk-guard, none
is running.

To compare every copy that Claude Code keeps on a computer (in `~/.claude/plugins`) with a release, unpack its
`public-release.zip`, copy `rk-guard.zip` and `SHA256SUMS` into that folder, and run there:

```bash
python3 -I tools/check_installed.py --release rk-guard.zip --sums SHA256SUMS
```

`OK` means the same files. `DIFFERENT` names those that are not. `NOT USED` is an old copy that an update left behind. The
command runs nothing of a copy ([what this proves](LIMITATIONS.md#which-build-is-installed-reg-064)).

### Update

- **claude.ai:** open the plugin, choose **Remove** in its menu, and upload the ZIP of the new release.
- **Claude Code:**
  ```bash
  claude plugin marketplace update record-keeping-memory-system
  claude plugin update rk-guard@record-keeping-memory-system
  ```

An update counts for sessions that start afterwards. A thread that is already running keeps the old copy.

### Update a records repository

Your records repository has a copy of the starter's tools, workflow and texts. An update of the plugin does not change
them, so take them over from the starter of the new release.

**A repository made from the 1.0.3 starter needs this right after the plugin's update.** A report of the scheduled check now
counts only when it says which check passed, and rk-guard refuses the commits of a repository in use until there is such a
report (`CHECK_LOG_NONE`, `CHECK_LOG_OVERDUE`). You can give this section to Claude and have it do the work. Unpack the ZIP
of the records starter from the new release beside the repository, here as `../new-starter`. Then, in the repository:

1. On a new branch, take over the tools, the rubric for reviews and the rule for line ends. Files of your own in
   `records/tools/`, such as `sources.conf`, stay:
   ```bash
   cp -R ../new-starter/records/tools/. records/tools/
   cp ../new-starter/REVIEW.md ../new-starter/.gitattributes .
   ```
2. Take over two texts by hand. `records/ops/THREE_DAY_CHECK.md` keeps your own `Scheduled task:` line. In
   `records/ops/CHECK_LOG.md` only the text above your first report is new. Every report stays as it is.
3. Have a check of the records done on this branch, from step 3 of `THREE_DAY_CHECK.md` on. If the new tools refuse
   something in your records, put it right in the same branch. The report of this check is the first one that counts. Merge
   its pull request.
4. Take over the workflow and the owners of the files that check, in a second pull request:
   ```bash
   cp -R ../new-starter/.github/. .github/
   ```
   It comes last because from then on `verify-records` refuses a pull request that changes tools and records together.
   Changes of your own in `.github/` have to be made again.
5. On Windows, clone the repository again after that.

### Switch off or remove

- **claude.ai:** the switch of the plugin, or **Remove** in its menu.
- **Claude Code:** `claude plugin disable rk-guard@record-keeping-memory-system` switches it off and `enable` on again.
  [For one project only](#switch-it-off-for-one-project) it takes another line. To remove it:
  ```bash
  claude plugin uninstall rk-guard@record-keeping-memory-system
  claude plugin marketplace remove record-keeping-memory-system
  ```

What the hook noted about your sessions stays in `~/.local/state/rk-guard` (or `$XDG_STATE_HOME/rk-guard`). You can delete
that folder once the plugin is gone. The checks of your records repository on GitHub go on without the plugin.

---

## 6. Settings

rk-guard works without any of these. The hook reads them from the environment of the session, when the session starts:

- **Claude Code on your computer:** in `env` of a settings file, `~/.claude/settings.json` for all projects or
  `.claude/settings.local.json` for the project in that folder, such as `{"env": {"RK_FRESH_MINUTES": "20"}}`.
- **Cloud sessions:** as an environment variable of the cloud environment.

In front of a command (`RK_OWNER_GO=1 git push ...`) a setting does nothing. Names in a list are separated by commas.

| Setting | What it does | Without it |
|---|---|---|
| `RK_GUARD_MODE` | `observe` only writes to the log what rk-guard would refuse, `off` does not even do that. With both of them nothing is refused | `enforce` |
| `RK_OWNER_GO` | `1` lets Claude push to `main`, force push and merge ([what stays refused](LIMITATIONS.md#one-way-doors-reg-067)) | refused, except a merge [by your own words](#merge-by-your-own-words) in a Project |
| `RK_GUARD_ENABLED` or `RK_FORCE_ENABLE` | `1` checks replies also where no records are | only with a `records/` folder or the marker file |
| `RK_MARKER_PATH` | The marker file that turns the checks of replies on in a project | `/mnt/project-files/rk_enabled.json` |
| `RK_WORKSTREAM_SCOPE` | The one workstream that the session belongs to, by the name of its folder ([other ways](LIMITATIONS.md#threads-of-one-workstream-reg-004)) | the file `.rk_scope` |
| `RK_SCOPE_ROLE` | `coordinator` or `records`: the session looks after all workstreams and is never bound to one | |
| `RK_FRESH_MINUTES` | For how many minutes a look at the records or at a live system counts | 10 |
| `RK_LIVE_CHECK_TOOLS` | More connector tools that read one pull request from GitHub and take the owner, the repository and the number ([live systems](LIMITATIONS.md#live-state-claims-reg-055)) | |
| `RK_RECOVERY_READ_TOOLS` | Connector tools that only read. They may run while a session reads its records again ([after a compaction](LIMITATIONS.md#recovery-after-a-compaction-reg-059)) | they wait |
| `RK_THREAD_SEND_TOOLS`, `RK_THREAD_READ_TOOLS` | More tools that send a message to a thread or read one, for the case that the platform renames its own | known by their names |
| `RK_HOST` | The host, when the hook takes it for another one ([the keys](COMPATIBILITY.md#how-the-hook-picks-a-host)) | found out |
| `RK_COMMIT_BUDGET_S` | How many seconds all checks of one commit may take. Claude Code stops the hook after 25, so more than 20 does not help | 20 |
| `RK_LOCK_TIMEOUT_S` | How many seconds the hook waits while another call of the session writes its notes | 3 before a call, otherwise 10 |
| `RK_STATE_DIR` | The folder for the notes about your sessions and for the log | `$XDG_STATE_HOME/rk-guard` or `~/.local/state/rk-guard` |
| `RK_STATE_TTL_DAYS` | After how many days the notes about a session are deleted | 7 |
| `RK_AUDIT_MAX_BYTES` | At which size the log starts a new file. One older file is kept | 1048576 |
| `RK_LOG_TOOLS` | `1` writes the names of the connector tools and of their input fields, never what is in them, to `rk_guard_tool_discovery.jsonl` in the same folder. `observe` does that too | |
