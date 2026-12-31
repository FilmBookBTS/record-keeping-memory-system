# Limitations & Honest Boundaries (release 1.0.5)

Not every rule of rk-guard is enforced by code. This page says for each one how strict it is and what gets past it.
Host by host coverage is in [COMPATIBILITY.md](COMPATIBILITY.md).

---

## What is enforced, at a glance (`REG-065`)

| Status | What it means |
|---|---|
| **enforced** | Code refuses. Trying the same thing again does not help |
| **soft** | The hook refuses the same text twice. The third attempt passes and is logged as `UNRESOLVED` |
| **advisory** | Code reports it and refuses nothing |
| **guidance** | A skill, a template or a reviewer asks for it. No code checks it |
| **experimental** | It is built, but nobody has tried it from end to end |
| **unverified** | It was not tried, or nothing shows that it holds |

The hook works in sessions that start after the plugin was installed, on a host that runs the hooks of plugins. A
message of the hook begins with `RK_GUARD[CODE]`, and the last column says which rule it belongs to. "Enforced" does not
mean that nothing gets past: the sections below say for each check what it does not see.

| What | Status | Where | Code |
|---|---|---|---|
| A push to `main`, a force push and a merge on GitHub wait for [the owner's go](#one-way-doors-reg-067) | **enforced** | Hook, in every repository | `ONE_WAY_DOOR_PUSH`, `ONE_WAY_DOOR_MERGE` |
| Claude does not change the settings or the protection of a repository, and does not run `rm -rf /` | **enforced** | Hook, in every repository | `ONE_WAY_DOOR_SETTINGS`, `ONE_WAY_DOOR_RM` |
| [After a compaction](#recovery-after-a-compaction-reg-059), whatever may change something waits until the skills are loaded and the records read again | **enforced** | Hook, in every repository | `COMPACTION_RELOAD_LOCK`, `MAIN_AGENT_RECOVERY_LOCK` |
| Messages and decision cards wait as well, and the first message says that the context was compacted | **enforced** | Hook, [where it sees them](COMPATIBILITY.md#where-the-hook-sees-owner-messages) | `COMPACTION_MESSAGE_LOCK`, `COMPACTION_PREASK_LOCK`, `COMPACTION_ANNOUNCE` |
| A message to a worker thread holds [the questions](#question-ids-reg-066) and the folder of one workstream only | **enforced** | Hook, for the message tools of a project | `COMBINED_WORKSTREAM_DISPATCH`, `COMBINED_QID_DISPATCH` |
| [A thread of one workstream](#threads-of-one-workstream-reg-004) leaves the folders of the others alone | **enforced** | Hook, once it knows the workstream | `WORKSTREAM_SCOPE_VIOLATION` |
| [A commit](#commits-reg-058) passes the records check and the privacy check | **enforced** | Hook, in a repository with records | `RECORDS_CHECK_FAILED`, `PRIVACY_CHECK_FAILED`, `RECORDS_CHECK_MISSING`, `RECORDS_CHECK_INCOMPLETE`, `RECORDS_CHECK_ERROR`, `COMMIT_NOT_CHECKED` |
| "All answers are reconciled" comes with the receipt of the thread that owns the question. The check goes by wording, so another wording can pass | **enforced** | Hook, where records are kept | `RECEIPT_REQUIRED` |
| A call that the hook cannot check does not run, because Python or a part of the plugin is missing | **enforced** | Hook, in every repository | `NO_PYTHON`, `ONE_WAY_DOOR_UNREAD`, `DISPATCH_NOT_CHECKED` |
| [A claim about a live system](#live-state-claims-reg-055), such as a pull request, a release or CI, comes after a read of that system | **soft** | Hook, where records are kept | `LIVE_STATE_UNCHECKED` |
| A status, a next step or a question comes after a fresh look at the records and names the revision that was read | **soft** | Hook, where records are kept | `UNCHECKED_STATUS_OR_QUESTION`, `COORDINATOR_UNCHECKED_REPLY`, `SOURCE_REVISION_MISMATCH` |
| A decision card comes after a fresh look at the records | **soft** | Hook, where records are kept | `PREASK_CHECK_REQUIRED` |
| A reply does not ask again for finished work that it names by its ID | **soft** | Hook, where records are kept | `DONE_ITEM_REASK` |
| The same, when only the wording points to finished work | **advisory** | Hook, as a note to Claude | `DONE_ITEM_POSSIBLE` |
| A check of a commit that could not look at everything says so | **advisory** | Hook, as a note to Claude | `COMMIT_CHECK` |
| [Which build](#which-build-is-installed-reg-064) runs, and whether its files are the released ones | **advisory** | Hook at the start of a session, `tools/check_installed.py` | |
| Every change of `main` comes in a pull request whose checks pass. This is the control that counts, whatever the hook misses | **enforced** | GitHub, by the ruleset that [the owner sets up](INSTALL.md#step-b--create-one-private-records-repository-3-minutes). In a private repository it needs a paid plan | |
| The form of the records, secrets and forbidden files, [judged by the tools of `main`](#the-records-check-on-github-reg-061) | **enforced** | GitHub, when that ruleset requires `verify-records` | |
| [The scheduled check](#the-scheduled-check-of-the-records-reg-062) of the records is not overdue. That it really ran is only declared | **enforced** | The same check on GitHub | |
| Finished items have [proof that can be looked up](#proof-of-finished-items-reg-063) | **advisory** | `check_records.sh --strict`, in the scheduled check | |
| Nothing is kept only in a chat or a summary, and a worker acts only on its own approved part | **guidance** | The `record-keeping` skill, the project instructions, `REVIEW.md` | |
| Everything, in a chat with only the skills of `chat-edition/` | **guidance** | No hook runs there | |
| The hook in [ordinary Claude chats](COMPATIBILITY.md#ordinary-claude-chats) | **unverified** | Accounts with the unified Claude experience | |
| The hook on [Windows](COMPATIBILITY.md#windows) | **experimental** | Not supported yet: it does not read commands for PowerShell | |
| The context of a worker thread holds nothing of another workstream | **unverified** | [The host puts it together](#the-go-protocol-what-is-and-is-not-isolated-codex-35), and no hook sees it | |
| Codex CLI | **experimental** | [What is known](COMPATIBILITY.md) | |

---

## Hook events, one by one (Codex `RK-030`)

"Blocks" means the tool call is refused with exit code 2. "Soft" and "advisory" are the words of
[the table above](#what-is-enforced-at-a-glance-reg-065); what happens when a reply has several findings is
[further down](#several-findings-in-one-reply-reg-068). "Observes" means state is updated after the tool ran.

| Event | Injects context | Blocks (hard) | Blocks (soft) | Advisory | Observes |
|---|---|---|---|---|---|
| `SessionStart` (fresh) | The version and the build of this copy ([which build](#which-build-is-installed-reg-064)) and a boot pointer to the records to read, at most 1 KB, plus a coverage note on an experimental or unknown host | never | never | host coverage note | prunes state older than 7 days |
| `SessionStart` (after compaction) | The recovery steps still open, or that none is | never | never | — | opens recovery if `PreCompact` did not run |
| `UserPromptSubmit` | What Claude goes on without, when the owner ends a recovery. In a project: which merge the owner asked for or took back | never | never | — | the owner's words "release recovery" while a recovery is open. In a project: the merges that the owner asks for or takes back ([REG-084](#a-merge-by-the-owners-own-words-reg-084)) |
| `PreCompact` | Compaction-summary instructions | never | never | — | opens recovery for this `(session, agent)` only |
| `PreToolUse` | — | after a compaction, every call that may change something, until the skills are reloaded and the scoped records re-read ([recovery](#recovery-after-a-compaction-reg-059)); owner messages and decision cards until every recovery step is done (only a one-line recovery notice may go first); another workstream's files; combined multi-workstream dispatch; a reconciled claim without a structured receipt; a push to `main`, a force push or a merge without the owner's go, and any change of a repository's settings or protection ([one-way doors](#one-way-doors-reg-067)); a commit whose records or privacy check fails, is missing or does not finish in time, or whose files the text leaves open ([commits](#commits-reg-058)) | an unchecked status claim or owner question; a claim about a live system's state (repository, pull request, release, deployment, CI) that no live read in this session supports (`REG-055`); a re-ask of a `DONE` item named by its ID; a citation that does not match the revision read; a decision card without a fresh check of the records | wording that may refer to a `DONE` item (shared by several items or workstreams, or no item ID) | — |
| `PostToolUse` | Why something does not count as loaded or read again | never | never | — | a successful read of a required records file, a records check, a skill load, what a live read returned (a plain `gh api` GET, a GitHub connector read), and that a merge the owner asked for is done; a failed or unrecognised result never counts |
| `Stop` (outside a project) | — | the final reply, by the same hard reply checks (recovery steps, receipts), once per turn | the final reply, by the same soft reply checks | — | — |

What a hook cannot see: anything the host does before a tool call (such as assembling a thread's context), and anything
in a claude.ai chat that does not run plugin hooks ([ordinary Claude chats](COMPATIBILITY.md#ordinary-claude-chats)).

---

## Live-state claims (`REG-055`)

The `LIVE_STATE_UNCHECKED` gate is a soft gate: the third identical attempt passes and is logged as `UNRESOLVED`.
It finds claims by wording, clause by clause, and compares each one with what live reads returned in this session
within `RK_FRESH_MINUTES`. When it cannot tell, it blocks.

**What counts as a read.** One plain `gh api` GET whose path names `repos/OWNER/REPO/...`: the repository, `pulls/N`,
`issues/N`, `branches/NAME`, `git/ref/...`, `releases/...`, `commits/REF/check-runs`, `actions/runs/ID` or
`deployments/ID/statuses`. `--jq` may only select fields. Anything else on the line (a pipe, `&&`, a redirect, a
variable) and any other command, including `gh pr view`, is not a read. A connector read counts when its inputs name
the owner, repository and number. A very long answer that the host cuts off is not a read either: select fields.

**What it does not prove.**

- A claim worded outside its patterns is not caught ("PR 1 is in", "the merge of PR 1 is complete", "the latest release
  is 1.0.3", "6/6 checks on PR 1", "CI broke", "I did not merge or close PR 1", "PR 1 is ready, I did not close it",
  "both sites are live", "Alice and Bob make sure that CI is green"), and neither is one inside a code block or a
  quotation, a plain question ("why not make the repo public?"), what can or should happen ("PR 1 cannot be merged") or
  a statement about pull requests in general ("a PR that is merged"). "Closed, not merged: PR 1" checks only "not
  merged". People can always find another wording, so this list is not complete.
- "Issue", "branches" and "deployments" are everyday words. Without a number or name they count only in statements such
  as "all issues are closed", "there are no open issues", "the branches are merged" and "three deployments failed".
  "The issue is closed", "the pricing issues are closed" and "most branches are merged" are not caught.
- Some ordinary sentences look like claims and are blocked, such as "PR 1 mentions that the repo is public" or
  "pre-commit checks passed", where "pre-commit" is taken for a repository. "2 checks passed and 1 failed" is blocked
  too: write "2 of 3 checks passed". A "not" that could belong to something else, a loose one ("far from merged") or a
  denial of a denial ("it is not true that PR 1 is not merged") blocks until the state is said plainly.
- A repository's name is recognised when it has a hyphen, underscore, dot or slash, or stands in "PR 1 in NAME", "the
  NAME repo" or "the repo called NAME". A one-word name in another place ("backend's PR 1", "- backend: PR 1") is seen
  only when that repository was read. Otherwise it passes for a topic, as in "- docs: PR 1", and the number is checked in
  the folder's own repository. A capitalised word after "from" is read as a person ("PR 1 from Alice"), unless a
  repository of that name was read.
- Each number is checked in the repository that the sentence names for it: "PR 1 here and PR 2 in backend". A name behind
  the last number counts for the whole list ("PR 1 and PR 2 in backend"). A number with a line or, mostly, a remark of
  its own keeps its own repository ("PR 1 today and PR 2 in backend": PR 1 here). A name in front of a number counts
  from there on ("PR 1 and backend's PR 2"), and with a colon for the sentence behind it ("backend: I merged PR 1").
  Not seen is a name that stands only in a heading ("backend:" above a list), and "I merged PR 1 into backend" is taken
  for the folder's own repository.
- A note in brackets behind a number can name the repository: "PR 1 (backend)", "PR 1 (from the backend repo)". One
  that was not read counts when the note says it in so many words ("(in other-kit)", "(example-org/other)"). A word with
  a hyphen or a path ("(other-kit)", "(docs/site)") counts too, except in a list on lines of its own; the number of a
  ticket ("(ABC-12)") does not. A note that names a repository in other words ("PR 1 (the backend one)"), or two of
  them, does not say plainly where to look: the claim then has to hold in every repository that was read. A word that
  only begins like the name ("(backends)") is a topic. All brackets behind one number count as one note ("PR 1 (docs)
  (backend)", "PR 1 (docs (small))"), unless another number or "not checked yet" stands in them. A note over 200
  characters is not read as one. A reply with notes or remarks is checked twice, with them and without them, and has to
  pass both times, so a true sentence in an unusual form can be blocked. Write one sentence for each number.
- A state in a note never takes a number out of its statement: "Merged: PR 1, PR 2 (open)" and "Merged: PR 1 (was open
  since Friday)" are blocked. Write "Merged: PR 1. Open: PR 2."
- A version after the name of a widely used tool ("Python 3.12.16 is available") is not taken for a release of this
  project, unless a repository of that name was read. `_TOOL_RE` in the hook lists the names. It is taken for one, and
  blocks, after any other name ("Blender 4.3.0 is out"), beside the word "release" ("the Python release 3.12.16"), below
  1.10 ("Python v1.0.4"), below 10 after the name of a system or a place to publish ("npm v2.0.0", "iOS 1.0.4") and
  after an ordinary word without its capital ("so go v2.0.0 is out").
- One read shows one resource. "All PRs are merged", "PR 1 and the rest are merged", "there are no open issues" and
  "everything is merged except PR 2" cannot be supported: name each one. A list that says which ones is checked name by
  name ("both PRs are merged (PR 1 and PR 2)"), and it blocks when it names fewer than the words before it say ("all
  three PRs are merged (PR 1 and PR 2)").
- The numbers of a sentence are checked one by one (`REG-072`): in a list that goes on, also with short remarks between
  them ("I merged PR 1 today, the hook fix and PR 2"), below a heading that tells the state ("Merged today:"), in the
  row of a table, and where the state is only pointed to ("and so is PR 2", "but PR 2 is not"). Not read: a number
  without "PR" or "#" ("Merged: 1, 2", "PR 1 merged, 2 open"), other words for it ("PR 1 is merged, and the other one
  too"), a state in other words ("PR 2 left open", "PR 2 ✅", "Closed: PR 2 (without merging)"), a short answer to a
  question of the owner ("Did you merge PR 1? Yes."), items that are whole sentences ("Merged: PR 1 fixes the hook, PR 2
  updates the docs"), and in a sentence with a verb the numbers behind a colon or a longer remark ("I merged PR 1: the
  hook, PR 2: the docs" and "I merged PR 1 for the docs, the hook fix, and PR 2" check PR 1 only). "Every PR that PR 1
  needs is merged" counts as said of PR 1.
- Some true sentences about several numbers are blocked: "PR 1 is merged. Everything else is open.", "unlike PR 1, PR 2
  is merged", "PRs 1-2 are merged", "open PRs: 0", "I merged PR 1 and PR 2, which were both open", a plan such as "I
  open the next one after PR 1 and PR 2 have merged", and a table with a state as the name of a column ("| PR | Merged
  |").
- The fields of a read count as the words they stand for when they follow the number: "PR 1 is open (`merged: false`)",
  "CI is green on PR 1 (`failed: 0`)". Fields on lines of their own are not read.
- A short repository name means the folder's own repository when the names match. Without a checkout, any repository
  with that name that was read counts, so name the owner when a fork exists.
- Writes to GitHub are recognised for `git push`, `gh`, `curl` and `wget` to `api.github.com`, and connector tools that
  have GitHub in their name or get an owner and a repository as input. A script that writes to GitHub in another way does
  not make earlier reads stale.
- "CI is green" means that every check run listed for the head commit succeeded. A skipped run counts as not
  proven, `commits/NAME/check-runs` counts for an unnamed "CI" only when NAME is `main`, `master` or a branch that was
  read, and not when a read of that branch shows another commit (or came later and the check runs were read without
  `head_sha`). A job that has not been created yet cannot be seen, and commit statuses from older integrations are not
  read.
- A failed read proves nothing, so "the release does not exist" cannot be supported. Neither can "renamed".
- A site, a package registry, a scheduler or any system other than GitHub has no recognised read. Say what you saw and
  mark that clause "not checked yet".
- Someone else can change GitHub after the read. The time limit narrows that gap; it does not close it.

**Where it runs.** Only where rk-guard is enabled: a `records/` folder, `RK_GUARD_ENABLED=1`, or the
`rk_enabled.json` marker file. A Coordinator without any of these is not protected. The SessionStart message says
whether the reply gates are on, and why. The skill rule and the hand-over rule are guidance.

---

## Several findings in one reply (`REG-068`)

Every reply check looks at every reply. One refusal names all that they found, each finding on a line of its own, and
each one is logged. A soft finding refuses the same text twice. At the third attempt the text passes when only soft
findings are left, and all of them are logged as `UNRESOLVED`. As long as a hard one is left, nothing passes. When a
final reply is refused, Claude is asked to write the whole reply again, because the next one takes its place.

**What "not checked yet" covers.** In the check for status claims and questions these words stand in for a source, for
the statement or question that they stand in or right behind, and for no other one: "The launch is still open (not
checked yet)." or "The launch is still open. Not checked yet." They may say where or with whom nothing was checked, as
in "Not checked yet against any live system." A bracket behind a question belongs to it: "Which colour? (Q1), not
checked yet." Behind a full stop it is a sentence of its own. A row of a table counts as one statement, and a heading
goes by the list or the paragraph below it. A line that says something itself is no heading, also in bold letters or
with a colon at its end. The refusal quotes each statement that is left. For claims about live systems the words count
[only in the same clause](#live-state-claims-reg-055), and the refusal does not suggest them: it asks for a read of the
system or, where that is not possible, for a sentence that says so.

**What the check does not do.**

- In front of a statement ("Not checked yet: the launch is still open"), on another line and in a heading above a list
  the words excuse nothing. The sentence behind a statement counts only when it says nothing else, apart from where or
  with whom. "I have not checked yet whether that is still true." and "Not checked yet, sorry." do not count.
- Of two statements joined by "and" or ", and" the words excuse the one right before them. Say them in each.
- It goes by wording, so a rare sentence is misread. "Current status: ST-04: done, ST-05 (not checked yet)." passes
  as a whole, and so does "Current status: shipped, and the banner failed (not checked yet)." "The next step, should I
  publish the site? Not checked yet." is refused.
- When the words occur in a reply, quoted lines (`>`) and code are not looked at.
- "Already done", "marked done" and "completed" switch the check for finished items off for the sentence they stand in.
  "SH-01 was completed, please finish it again" passes.

---

## One-way doors (`REG-067`)

The hook reads the command of a `Bash` or `Monitor` call the way a shell does and judges every command in it: in
`sh -c`, `eval`, functions, loops, `$(...)`, here-documents, `xargs`, `find -exec`, git aliases, and variables whose
value stands in the text. Text that nothing runs, such as a commit message or an `echo`, does not count. When a push does not
say which branch it pushes, the hook asks git for the current branch and for the push settings. The GitHub tools of a
connector are judged by the same rules, by their name and their input. The usual spellings of a name count:
`merge_pull_request`, `mergePullRequest`, `GITHUB_MERGE_A_PULL_REQUEST`.

| Step | Without the setting | With `RK_OWNER_GO=1` in the hook's own environment |
|---|---|---|
| A push that reaches `main` or `master`, or a write to them through the GitHub API | blocked | allowed |
| A force push, to any branch | blocked | allowed |
| A merge on GitHub: `gh pr merge`, auto-merge, the REST calls (`merge`, `merge-async`) and the GraphQL calls | blocked, except the one that [the owner asked for in a project](#a-merge-by-the-owners-own-words-reg-084) | allowed |
| A change of a repository's settings or protection: rulesets, branch protection, visibility, rename, transfer, delete, collaborators, deploy keys, webhooks, environments, permissions and policies of Actions | blocked | blocked: the owner does it on GitHub's own pages |
| One of these that the text leaves open, such as `git push origin $BRANCH` | blocked, and the message says how to write it | allowed, except for the settings |
| `rm -r` of the top folder of the computer or of all that is in it | blocked | blocked |

**It applies in every repository**, also in one without records, wherever the plugin is installed. A setting in the
command itself (`RK_OWNER_GO=1 git push ...`) is not the owner's go.

**What it does not see.**

- What is not in the text: a script file (`bash release.sh`), a sourced file, `make`, `eval "$(cat file)"`, a `curl` config
  file, and code in another language (`python3 -c`).
- A command that comes out of a `$(...)` which may print nothing or stop half-way:
  `bash -c "$(test -f x && echo 'git push origin main')"`, or one that `set -e` or `set -u` ends early.
- Aliases, functions and variables from the start files of your own shell, and aliases defined in `gh`.
- Another program with the name `git`, `gh` or `curl`, such as one in a folder that a changed `PATH` puts first.
- A new branch or tag through the GitHub API whose name the text leaves open. GitHub creates only names that are not
  there yet, so it cannot change `main`.
- Claude Code's `PowerShell` tool, which Claude usually takes on Windows. So
  [Windows isn't supported yet](COMPATIBILITY.md#windows).
- A program that pushes by itself (`jj git push`, a release tool), and command strings given to a program it does not
  know (`parallel`, `tmux send-keys`).
- `git $COMMAND`, `gh $COMMAND` and `curl $URL` when nothing else in the call says what they do.
- Pushes inside submodules that `git push --recurse-submodules=on-demand` starts.
- Secrets, variables, releases and Pages, switching a workflow off, letting a waiting deployment go on, which teams of an
  organization may use a repository, and the tools of other hosts (`glab mr merge`).
- What GitHub adds later. The requests were compared with GitHub's own list on 2026-12-29.
- A web browser, and anything that runs outside Claude.
- Who wrote the go. `RK_OWNER_GO` in `env` of a settings file counts: in your own `~/.claude/settings.json` and in a file
  of the project (`.claude/settings.local.json`, `.claude/settings.json`), also when that file came with the clone of
  somebody else's repository. The same files can switch the plugin off. Claude Code asks you before Claude writes one of
  them (tried with 2.1.358). In auto mode another model decides that instead, and in the mode that skips all
  permissions nothing stops it ([Anthropic's
  table](https://code.claude.com/docs/en/permission-modes#protected-paths), read on 2026-12-28). So look into `.claude/`
  of a repository that you did not write.
- For a shell on another machine behind a connector: which branch is checked out there, and its push settings. A push
  has to name its branch there.
- A connector's tool whose name does not say what it does, one that runs other tools named in its input, and one that
  runs git by itself (`git_push`).

**What it blocks although nothing would happen**: a push that git itself would refuse, `--dry-run`, and text that the
reader cannot follow (an open quote, `select`, `coproc`) when its words name a push or a merge.

### A merge by the owner's own words (`REG-084`)

In a Claude Code project each prompt says who wrote the messages in it. So there, and only there, the owner can open the
merge of one pull request in the chat, without `RK_OWNER_GO=1`. Pushes to `main`, force pushes and settings stay blocked.

| | |
|---|---|
| **What asks for a merge** | "merge PR 12" in a short message (at most 500 signs), also for several pull requests ("merge PR 12 and PR 13"), with the repository ("in OWNER/NAME") or as a link. Beside it may stand only what the hook knows: "yes", "please", "thanks", what is fine ("CI is green", "I reviewed it"), and behind it what comes next ("and delete the branch"). Or a choice on a decision card: an option such as "Yes, merge PR 12", or a mere "Yes" to a question that asks for one merge and is as clear as such a message ("Merge PR 12 now?") |
| **Whose words count** | The owner's: typed in the thread, chosen on a card, or passed on by the coordinator with the owner's message attached whole. Nobody else's: not the coordinator's own words, another thread, a schedule, a file, or a page that Claude read |
| **What opens nothing** | Anything else beside the order, also when it is harmless: a question, a "not", a condition ("when CI is green", "ask me first"), a choice, another time ("tomorrow"), somebody's name, a quotation, a list, a longer text. Where the option of a card names the merge, its question may hold other words, but no condition. Claude then has to ask with a card |
| **What takes it back** | In a later short message: "stop", "wait", "cancel", "wrong" or another word of that kind, a "no" or "not" about it, and a few words with any "not", a condition, another time or an objection ("only when CI is green", "on Monday", "CI is red"), whatever they are about. A mere question ("when will it be done?") does not. In a text of more than 500 signs the first and the last sentence count, and each one about merging. On a card: any other answer to a question about the merge, and a "Yes" to "Hold PR 12?". Also a later sentence about the merge that isn't clear, and a prompt that the hook cannot read |
| **What gets through** | One call of the main agent that says the pull request word for word and does nothing else that rk-guard refuses: `gh api -X PUT repos/OWNER/NAME/pulls/12/merge`, also with `-f merge_method=squash`; `gh pr merge 12 -R OWNER/NAME --merge`, also with `--squash`, `--rebase` or `--delete-branch`, or with a link (a cloud session refuses `gh pr`); or the merge tool of a GitHub connector. Not one with a variable, as in a loop over several numbers, nor one with `--admin`, `--auto`, GraphQL, `curl`, or two merges |
| **How often, how long** | Once, within 24 hours from when the owner wrote it. A try that failed doesn't use it up |

The hook tells Claude what it has heard, and the audit log has a line for each ask (`MERGE_ASKED`), each one that was
taken back (`MERGE_TAKEN_BACK`) and each merge that got through (`MERGE_PASSED`).

**What it does not see.**

- That a short text without quotation marks was pasted, when it holds nothing but such words. They count as the owner's.
- Every way to say no. It reads English only. A complaint without such a word ("the title is ugly"), a "stop" in quotation
  marks or in the middle of a long text does not take an ask back; "don't merge PR 12" does.
- In which order the owner wants two merges. After "merge PR 13 first", PR 12 stays open too.
- Whether the pull request is still the one that the owner looked at. A commit that came later is merged with it, unless
  the call has `--match-head-commit SHA`, or a ruleset on GitHub stops it.
- Which repository the owner meant, when they named none: the first merge with that number decides it.
- That the same words went to several threads. Each of them may use them once.
- That a message was edited or deleted later, that a permission prompt was declined, and a condition that stands only in
  the small text of a card's option.
- Who may merge, in a project with several people. The words of each of them count.
- A change of its own notes. They are ordinary files in `RK_STATE_DIR`. The hook prevents mistakes; it does not stop a
  program that is made to get around it.

---

## Commits (`REG-058`)

In a repository with records, every `git commit` of a `Bash` or `Monitor` call is checked before the call runs, however
it is written (`git -C`, `sh -c`, an alias, a full path) and from whatever folder. Git builds the files that the commit
will hold in a temporary folder: what is staged, the `git add` commands in front of it in the same call, and what `-a`,
`-i`, `--amend` or file names bring in. The plugin's own validator and the repository's `privacy_check.py` run on
exactly that. The privacy check also still runs on every file in the folder, as before. The repository itself stays as
it is. Records of a kit from before 1.0.3, without `rk-config.json`, are still checked by their own `check_records.sh`
on the files in the folder.

| The commit | What the hook does |
|---|---|
| The records or the privacy check fails, or does not finish within 20 seconds | blocks |
| `rk-config.json`, `privacy_check.py` or the validator is missing, or the commit would take one of the first two out of the repository | blocks |
| Another command runs before it in the same call and may change a file: a test run, a script, `sed -i`, `git pull`, a redirect into the repository | blocks: run the commit in a call of its own |
| A git setting in the same call starts a program that rk-guard does not know: `core.sshCommand`, `GIT_EDITOR`, a credential helper, a filter | blocks |
| The text does not say which files it holds (`git commit $FILES`, `-p`), or which repository it goes to while records are near (`git -C "$DIR" commit`) | blocks, and the message says how to write it |
| Commands that change no file run before it: reading and searching, `git add`, `git status`, `git diff`, `git fetch`, `git push`, a new branch, the records checks themselves | checks the commit |
| It goes to a repository without records | leaves it alone |

So `bash records/tools/refresh_sums.sh && git add -A && git commit -m "..."` takes two calls: first the script, then
`git add` and the commit.

**What it does not see.**

- Commits that other git commands make: `merge`, `rebase`, `cherry-pick`, `revert`, `am` and `pull`.
- Commits by a script file, by another program, through the GitHub API or a connector, and in a shell on another machine.
- What the git hooks of the repository change in a commit, and the programs that its own settings start.
- Records in a folder beside the one that the commit starts in. It looks in that folder, in the folder of the shell and of
  the session, and in every folder above them.
- Records that the same call only just creates, such as the first commit after `cp -r .../records .`.
- Records that git ignores: `git commit -a` checks the files in the folder and says so; other commits are blocked.
- A records folder without `records/tools/` has no privacy check. The validator still runs, and the hook says what is
  missing.

The records check on GitHub (`verify-records`) runs on every pull request, whatever made its commits. It stays the
authoritative control.

**What it blocks although nothing would be wrong**: `npm test && git commit`, a commit behind a program that it does not
know (`poetry run git commit`), a second commit in the same call that amends the first one or names files, and text that
the reader cannot follow.

---

## The records check on GitHub (`REG-061`)

`verify-records` judges a pull request twice. Its first step takes `rk_validate.py` and `privacy_check.py` from the
branch that the pull request goes to and runs them on the files that a merge would give. The steps behind it run the
pull request's own copies and their tests. So a pull request cannot make records that fail pass by changing a check.

- **Tools and records go in separate pull requests.** One that changes both is refused, because the tools of `main` would
  judge records that follow newer rules. Records that the new tools refuse are put right first; records that only the new
  tools accept come after the tools. `SHA256SUMS` may change with either.
- **Settings stay** (`REG-077`). Compared with `main`, a pull request cannot delete `rk-config.json`, which would turn most
  errors into advice, and it cannot empty `initialized_utc` or set it later, which would start every deadline again.
- **Every file that Git keeps is read** (`REG-078`), also one in `node_modules`, `.venv` or `__pycache__`.
- **What did not run is named.** A `COVERAGE` line stands for checks that a run left out: `NO_BASE` when there is nothing to
  compare with, `OTHER_BRANCHES` without a Git repository or when they are switched off, `COMMITTED_FILES` when Git cannot
  list its files, `NO_RECORDS` when the privacy check runs outside the root of the records repository, and on GitHub a
  tool that `main` does not have yet. `check_records.sh` and `rk_validate.py` refuse to run outside that root.

**What it does not do.**

- A pull request can take the first step out of the workflow, because GitHub runs the workflow file of the pull request. A
  required check goes by the name of the job, not by what the job does. So a person has to read every change of `.github/`
  and `records/tools/` (point 8 of the starter's `REVIEW.md`).
- `.github/CODEOWNERS` makes GitHub ask that person. It binds only when the ruleset requires a review from code owners.
  Nobody can approve a pull request of their own, so it helps only when a second account opens them.
- For private repositories GitHub has rulesets and code owners only in its paid plans. With GitHub Free a merge does not
  wait for the check.
- Only their own tests and the reviewer judge new tools. The pull request that brings the tools in has only its own copies.
- `SHA256SUMS` says only that no file changed since the list was made. `refresh_sums.sh` makes a new list of whatever is
  there, so a match does not say that the records are right.
- When the tools on `main` do not work at all, no pull request passes. The one that repairs them has to take the first step
  out, and the next one puts it back.
- Compared with `main`, only rows of the evidence, the question routing, its receipts and the variance log are missed when
  they are gone. A row of a decision log, a ledger, a regression log or `SEARCH_ALIASES.tsv` can go without an error,
  unless another record names it. The reviewer has to see that.

---

## The scheduled check of the records (`REG-062`)

[THREE_DAY_CHECK.md](../starter-template/records/ops/THREE_DAY_CHECK.md) says when the check is due and how it is done.
`check_records.sh` reports four facts, each on a line of its own: what the `Scheduled task:` line says (`SCHEDULE`), the
last accepted check (`LAST_CHECK`), what was tried after it (`LATER_REPORTS`) and how late the next one is
(`CHECK_LOG_OVERDUE`).

- **What counts.** A report counts when it says `RESULT: COMPLETE`, when its `LINT:` line names the version of
  `rk_validate.py` that passed and the commit it looked at, and when its `NEXT:` date is three days after the check.
- **Up to five days can lie between two accepted checks** before anything fails, because the day after the due date is
  free. So this is no proof of a check every 72 hours.
- **A report that waits in an open pull request** turns the error into a warning, until three days after its check. More
  reports that wait behind it add nothing, and two weeks after the last accepted one it is over. The commit that a
  report names has to exist, and its branch has to keep the accepted reports. The validator sees the branches that the
  clone has fetched from `origin`, so delete the branch when you close its pull request without merging it.
- **Reports stay as they are.** Compared with `main`, a report that is changed, moved or gone fails, and so does a new one
  that was written more than a day after its time.
- **Nobody is locked out.** An old report that breaks a rule is no error, it only does not count. A new check ends the
  delay, and the line `LAST_CHECK` shows how long it was.

**What it does not do.**

- The validator reads files. Only the platform that runs a scheduled task knows whether it exists, is switched on and ran.
- A report says what its writer put in. The validator checks its form, its dates and that the commit exists, and cannot
  see whether the check ran.
- When a report was written comes from its commit, and Git lets anyone set that time. In a shallow clone, or without a
  base to compare with, it is not looked up.
- Records that move into a repository that had none bring their log along. How it was written there cannot be looked up,
  so only the form of the newest report is checked.
- When a check fails while the last accepted one is overdue, its report cannot be committed either, because the records
  fail. Then only Claude's message to the owner tells of it.
- In a repository without `rk-config.json`, only checksums and secrets can fail the check, and no report counts.
- Reports that were written for 1.0.3 have no such `LINT:` line, so none of them counts. Until a check in the new form is
  logged, the records check fails and the plugin refuses commits in that repository. The new tools and that check come
  in with the same pull request ([how to update](INSTALL.md#update-a-records-repository)).

---

## Proof of finished items (`REG-063`)

`check_records.sh` lets a finished item pass whose evidence it cannot look up, and reports the evidence as `UNKNOWN`, so
that the records can be checked without a network. With `--strict` it fails for each of these items (`DONE_NOT_PROVEN`)
and says what is missing. The scheduled check runs it and lists the items in its report (`UNPROVEN:`). Nothing else uses
it, so such an item never blocks a commit or a pull request.

- **What counts.** A file of the repository, or a section of one, that is still as it was when it was reviewed, and a
  commit that the clone has.
  Every row of the item has to count, except retired ones.
- **What does not count.** A web page, a note (kind `manual`, also one with the owner's word), a commit that the clone does
  not have, and evidence that only the ledger row names. A `review_note` cannot turn one of them into proof.
- **Each part needs evidence of its own.** For an item with parts (`[A1]`, `[A2]`), the `review_note` says which of them the
  evidence shows, at its start or behind a semicolon: `covers: A1,A2`. Another form, a part named twice or one that the
  item does not have fails.

**What it does not do.** It compares files with what was reviewed. Whether a file shows what its note says is for the person
who reviews it: a saved test result proves what that run gave, not that the live system does the same today.

---

## Question ids (`REG-066`)

`rk_validate.py` holds the one rule. The id of a workstream's question is `<PREFIX>-Qnn`, such as `ST-Q1`. The prefix is
the one that `records/REGISTRY.md` gives the workstream: one to eight capital letters and digits, a letter first, and
none of `BF`, `D`, `Q`, `REG`, `V`. A question of the root records is `Q-nn`. Ids compare by number: `ST-Q01` is `ST-Q1`.
The registry check, the logs, `route_answer.py`, the receipts in a reply and the gate on messages to worker threads all
use this rule. `python3 -I records/tools/rk_validate.py grammar` prints it.

A message to a worker thread that holds question ids of two workstreams is blocked, and so is one with ids of a
workstream and of the root records. The hook reads every text of the message:

| In the message | It counts as a question id |
|---|---|
| An id as the records write it: `ST-Q1`, `UI2-Q1`, `Q-01`, also with a typographic hyphen | always |
| An id in small letters or with a second hyphen: `st-q1`, `ST-Q-1` | where records are kept: when its prefix is in the registry, or with any prefix when the registry names none |
| A quarter, or a part of a link, a path or a longer name: `mid-Q2`, `FY26-Q1`, `docs/plan-q3.pdf` | only when its prefix is in the registry |

**What it does not see**: a question without an id, an id written in another way (`ST Q1`, `STQ1`, `store question 1`), a
prefix of more than eight characters, and what is in a file that the message only names.

**What it blocks although nothing is wrong**: a message whose text merely looks like ids of two workstreams, such as
`AB-Q1` and `CD-Q2` in a questionnaire. The message passes when they are written another way (`AB, question 1`).

---

## Recovery after a compaction (`REG-059`)

When a session gets too long, the host replaces it by a summary. The texts of the skills and records that Claude had
loaded are gone then, so Claude would go on from the summary alone. From the beginning of such a compaction until the
skills are loaded and the records read again, only calls that read may run, in every agent of the session. The records are
`STATE.md`, `REGISTRY.md` and `REGRESSIONS.md` in `records/`, or `STATE.md` and `REGRESSIONS.md` of the workstream that
the thread belongs to. A Coordinator without a repository reads one of its threads again instead.

| The call | While the recovery is open |
|---|---|
| Loading a skill, reading tools (`Read`, `Grep`, `Glob`, `WebFetch`, `WebSearch`, ...), the reading tools of a project | runs |
| A Bash call in which every command only reads: `cat`, `git status`, `sed -n 1,20p FILE`, `bash records/tools/check_records.sh` | runs |
| Any other Bash call: one that writes a file or runs a script, and one that the reader cannot follow | waits, and the message names the command that may change something |
| `Write`, `Edit`, a new agent, `Monitor`, a connector, every tool that the hook does not know | waits |
| A message to the owner, a decision card | waits, but the one-line notice may go first ([what else it checks](COMPATIBILITY.md#where-the-hook-sees-owner-messages)) |
| A call of another agent of the session that may change something | waits until the main agent has finished. Its report passes |

When the context of one of the other agents is compacted, only that agent waits. The setting `RK_RECOVERY_READ_TOOLS`
names connector tools that only read, separated by commas. They run then too.

**What counts as read again.** The `Read` tool has opened that very file, or a Bash call has printed it: `cat`, `head`,
`tail`, `sed`, `nl` or `tac` names the file, and a line of the record is in the output. An output that the host cuts off, a
call in the background and an answer that only says "unchanged" do not count, and the hook says so.

**When something cannot be restored**, such as a skill that was removed, the hook gives Claude a fixed sentence that
names it, as soon as Claude writes to the owner. The owner answers "release recovery" and nothing else, and the session
goes on without it. In a project the hook looks at who wrote the message, so the words count only when they are the
owner's own. The audit log keeps every release.

**The notice.** Until the skills and the records are back, the only message that may go to the owner is one line of at
most 160 characters that announces the compaction and the reload and nothing else, such as "Context was compacted;
reloading skills and re-reading records before continuing." It is compared as a whole, so "Context was compacted and the
rollout is finished." is refused. When no notice went out, the first message afterwards has to say that the context was
compacted. Outside a project the owner reads the final reply, which the hook checks once per turn, so Claude is asked for
the notice there. When everything is back and that reply was refused, a notice in the corrected one counts too. One in
plain text before a tool call is invisible to the hook: no call waits for it, and it does not count.

**One compaction, one recovery** (`REG-071`). What is loaded or read while a compaction still runs counts: in the
sessions that were looked at, Claude Code kept those messages word for word. It does not promise that in writing, and
another version may do it differently. When the hook did not see a compaction begin in the last 15 minutes, it asks for
everything and says why. Of 145 compactions that were measured, the longest took less than ten minutes from its first
signal to its last. Claude Code can write the summary ahead, while the work goes on, so a session that rests in between
can take longer. Everything is asked for again then.

**What it does not see.**

- How much of a record was read: one line of it is enough.
- Whether a prompt outside a project comes from the owner. A prompt that a schedule or another session sends looks the
  same there, so "release recovery" counts from it too. A prompt that begins with a tag, as the host's own ones do, does not.
- What a skill runs while it loads, which skills the owner loaded with a slash command, and that a skill is gone: Claude
  Code starts no hook then. So a turn that ends in a project without any message to the owner says nothing about it.
- Agents that run as sessions of their own. They do not wait for the main agent.
- The text of cards and of files that go to the owner.
- A session that goes back with `/rewind`, and one that is forked: the state stays, or starts empty.
- What decides about a command outside its text: programs with an everyday name that do something else, and variables
  that only the start files of your own shell set.
- A state folder that cannot be used. The calls go through then, with `RK_GUARD_DIAG[STATE_UNAVAILABLE]`.
- A second compaction, when the end of the first one and the beginning of the second both got lost within 15 minutes. It
  is taken for the end of the first. The same goes for one whose beginning got lost and that ends within a minute after
  the one before.

**What it holds back although nothing would happen**: a command that only reads but is not on its list (`awk`, `less`,
`gh pr view`), one with an unknown word where an option could stand (`git show "$x"`), and a test run. Load the skills
and read the records first, then run them.

---

## Which build is installed (`REG-064`)

A version number does not say what a copy holds: a ZIP that somebody makes of the folder on `main` has the number of the
last release. So every copy has a build as well. It is the SHA-256 of a list with one line, the SHA-256 and the path, for
each file that decides what the plugin does. A release carries this list as `FILES.sha256`. At the start of a session the
hook tells Claude the version, the first 12 digits of the build and which files are not as in the list
([how to look it up](INSTALL.md#which-copy-is-installed)).

**What it does not say.**

- It finds a mixed-up, half-updated or edited copy. It does not stop somebody who changes the plugin on purpose, because a
  changed hook can say what it likes. `tools/check_installed.py` runs nothing of the copy and compares it with the ZIP of
  the release.
- A hook that does not run says nothing. When Claude knows of no rk-guard at the start of a session, none is running.
- `README.md`, `REGRESSIONS.md`, `LICENSE` and `tests/` do not count: they change nothing that the plugin does. Compiled
  files in `__pycache__/` are not compared either.
- The repository keeps the list of the last release. A plugin that runs from a checkout of `main` says CHANGED, and it is.
- 1.0.3 has no list. The hook says so when a copy has none; `tools/check_installed.py` can compare it all the same.

---

## How the hooks start (`REG-065`)

Claude Code runs `hooks/rk_start.sh` with a shell. That script looks for Python 3.8 or later under the names `python3`,
`python` and `py -3`, and the first one that works runs the hook. When there is none, Claude is told so at the start of a
session and every tool call is refused (`NO_PYTHON`), because a hook that cannot run would let everything through in
silence. The refusal names both ways out: install Python, or switch the plugin off.

Claude Code gives the hook 25 seconds. When they are over it stops the hook and refuses the call (tried on Linux with
2.1.358).

**What it does not do.**

- On Windows, Claude Code starts hooks with the shell of Git for Windows, and with PowerShell when that is missing
  ([its documentation](https://code.claude.com/docs/en/hooks), read on 2026-12-28). With Git for Windows they started
  ([what was tried](COMPATIBILITY.md#windows)). PowerShell has no `sh`, so without it every tool call should be refused, with
  an error of PowerShell and not with the explanation above. That was not tried.
- `RK_GUARD_MODE=off` and `observe` also switch off the refusal without Python.
- Python runs a compiled copy of the hook from `hooks/__pycache__/`. It compiles again when the time or the size of the
  file is another one, so a file that was changed and has the old time and the old size runs in its old form. The check
  [which copy is installed](INSTALL.md#which-copy-is-installed) reads the file itself.

---

## D-185 rules, one by one (Codex `RK-082`)

D-185 is the incident where one audit row bundled two fixes and was marked complete after only one shipped. Its
five rules are not all checked by code:

| Rule | Enforcement | How | Test |
|---|---|---|---|
| 1. One finding per ledger row | **CI-blocked** | `rk_validate.py` fails an open row that names two finding IDs (`D185_RULE1`) | `test_d185_rule1_multi_finding_blocked` (starter) |
| 2. Explicit `[A1]`/`[A2]` evidence for every acceptance part before `Done` | **CI-blocked** | `D185_RULE2`: `Done` needs evidence and `verified_utc`, and every acceptance token. Whether that evidence can be looked up: [only with `--strict`](#proof-of-finished-items-reg-063) | `test_d185_rule2_parts_and_partial_done` (starter) |
| 3. Nothing tracked only in a temporary summary | **Guidance + review** | The `record-keeping` skill and `REVIEW.md`; no script can tell whether a chat kept something only in a summary | — |
| 4. Overdue `due:` follow-ups are flagged | **CI-blocked** (overdue) and **advisory** (stale rows) | `D185_RULE4` error past the deadline; `D185_RULE4_STALE` warning on rows unchanged for days | `test_t10b_due_overdue_by_controlled_clock` (starter) |
| 5. Questions to the owner are numbered and pre-ask checked | **Script + soft hook gate** | `ask_once_check.sh` reports coverage per source; the hook's decision-card gate asks for a fresh check (soft). Whether a reply's question was checked is not provable | REG-018 tests (starter) |

---

## The `"go"` protocol: what is and is not isolated (Codex 3.5)

The live test of 2026-12-10 is reported by the project; it is not reproducible offline, and no server-side trace
was captured. Five different properties are involved, and only some are established:

| Property | Status | Basis |
|---|---|---|
| **Dispatch payload isolation**: the message sent to a worker holds only its own workstream's text | Supported by the protocol; **hook-checked** for combined payloads and combined question IDs ([which ids it sees](#question-ids-reg-066)) | `COMBINED_WORKSTREAM_DISPATCH` and `COMBINED_QID_DISPATCH` blocks; reported result: no foreign text in either dispatch |
| **Worker context isolation**: the worker's whole context holds nothing from another workstream | **Not established** | Both workers reported reading the earlier combined turn afterwards. A hook sees tool calls, not the context the host assembles |
| **Record isolation**: nothing is written into another workstream's records | **Hook-blocked** for a bound thread, and checked in review | Workstream file-scope lock; reported result: no foreign writes in either pull request |
| **Visible owner receipt**: the owning thread visibly recorded the answer | **Enforced for claims** | A reconciled claim needs `ANSWER_ACCEPTED(...)` or a `RECEIPT` line; `route_answer.py` keeps the trail |
| **Authorized action isolation**: a worker acts only on its own approved part | **Guidance + review** | Project instructions and pull request review |

So the workflow is **coordinated routing with contamination controls**. It is not an end-to-end confidentiality
guarantee between workstreams: if two workstreams must not see each other at all, keep them in separate projects
or accounts, whose access boundaries the host does enforce.

---

## Threads of one workstream (`REG-004`)

A thread that belongs to one workstream cannot read or write what the others keep in `records/workstreams/`. For that the
hook has to know which workstream it is:

| How it gets to know | How long that lasts |
|---|---|
| A file `.rk_scope` in the root of the repository, with the name of the workstream's folder as its only line | for every session in that folder, as long as the file is there. The starter's `.gitignore` keeps it out of Git |
| The setting `RK_WORKSTREAM_SCOPE=<slug>` | for every session with that setting |
| By itself: the thread changes a first file of a workstream with `Write` or `Edit` | until the thread reads `records/REGISTRY.md`, or until the hook's notes about it are gone, after seven days or in a new container |

A line `workstream: <slug>` in `records/evidence/SCOPE` binds as well. That file is in Git, so there it binds everybody
who works in the repository, and the starter's own copy has no such line.

The third way is only a net. A thread that has read `REGISTRY.md` or the files of two workstreams before counts as one
that looks after all of them and is never bound that way. So tell every worker thread to write `.rk_scope` first, as
[the templates](PROMPT_TEMPLATES.md) do. A thread that works on all records needs no setting; `RK_SCOPE_ROLE=records` (or
`coordinator`) keeps it unbound in any case.

**What it does not see.**

- A path that the call does not write out, such as `../other-store/STATE.md` after a `cd`, and a pattern for all folders,
  such as `records/workstreams/*/STATE.md`.
- What the host puts into the context of the thread, and what another tool than those for files and the shell returns.
- It guards against mix-ups. A thread can change its own `.rk_scope`.

---

## Measured hook performance (Codex `RK-068`)

Each hook call starts a new Python process. Measured with `plugins/rk-guard/tests/bench_hooks.py` on 2026-12-29
(Linux, 4 vCPU cloud machine, Python 3.13, 30 runs per event after 3 warm-up runs) with the code of 1.0.4. The last
columns are the published 1.0.3 on the same machine in the same minute. 1.0.5 took as long as 1.0.4 when both ran in turns
on 2026-12-31:

| Event | Median | p95 | Median of 1.0.3 | p95 of 1.0.3 |
|---|---:|---:|---:|---:|
| `PreToolUse`, ordinary `Read` | 59.4 ms | 64.4 ms | 65.9 ms | 69.4 ms |
| `PostToolUse`, ordinary `Read` | 62.6 ms | 67.6 ms | 68.2 ms | 76.3 ms |
| `PostToolUse`, records file `Read` | 62.2 ms | 65.4 ms | 71.0 ms | 77.0 ms |
| `PreToolUse`, a `Bash` command that only reads | 73.1 ms | 78.0 ms | 69.6 ms | 82.4 ms |
| `SessionStart` (fresh) | 63.5 ms | 67.8 ms | 70.1 ms | 75.4 ms |
| `PreToolUse`, a tool without a gate (`WebFetch`) | 62.0 ms | 69.1 ms | no hook | no hook |

The checks before a commit took about 490 ms in a repository made from the starter (median of 20 runs; about 400 ms with
1.0.3). With 3,000 more files in the repository they took about 660 ms, and about 1.2 seconds when one commit added all
of them.

These are environment-specific; run the script on your own machine. Since `REG-059` every tool call starts the hook once
before it runs; one of a tool without a gate or a tracker starts nothing afterwards. The test suite asserts only a CI
ceiling (median under 250 ms, p95 under 500 ms) to catch gross regressions. There is no "under 50 ms" guarantee.

---

## Known platform & operational limitations

1. **Hooks only load into new threads:** installing or updating a plugin activates it in threads started
   afterwards, not in threads already running.
2. **Account memory:** classic Claude Projects offer a per-project memory toggle, whereas Claude Code Projects
   Beta threads share project memory. Pausing **Generate memory from chats** reduces exposure; it is not a
   guaranteed isolation mechanism.
3. **Coordinator tool names can change:** `rk-guard` ships default tool patterns, `RK_GUARD_MODE=observe`
   discovery logging (tool names and parameter keys only) and `RK_THREAD_SEND_TOOLS` pinning.
4. **Workers can still fetch an earlier combined message if told to:** project instructions must forbid passing
   or fetching the combined turn.
5. **A Git commit is not proof of delivery:** require `ANSWER_ACCEPTED(QID,version,owner,remaining,receipt_ref)`.
6. **Binary and large files stay out of Git:** `privacy_check.py` allows only reviewed UTF-8 text formats in
   `records/`; screenshots, PDFs, media and raw transcripts go to private external storage, tracked by SHA-256 in
   `EXTERNAL_HASHES.tsv`.
7. **Offline tests are not behavioral guarantees:** the automated tests (counts in the README, from
   [examples/test-results-1.0.5.json](examples/test-results-1.0.5.json)) prove deterministic hook and script
   behavior on invented data. They do not prove that a model never paraphrases around a rule or misreads an
   ambiguous owner instruction.
