# Changelog

All notable changes to the Record-Keeping Memory System and `rk-guard` plugin are documented here.

## 1.0.5 — 2026-12-31

One change of the plugin: in a Claude Code Project the owner can ask Claude in the chat to merge a pull request. The
records starter is the one of 1.0.4 with the new version number, and in the chat edition only the `record-keeping` skill
says something new. A records repository that was made from the 1.0.4 starter needs nothing new. One that was made from the
1.0.3 starter needs [the steps for 1.0.4](docs/INSTALL.md#update-a-records-repository).

### Added
- **A merge by the owner's own words** (`REG-084`): 1.0.4 refused every merge that Claude tried, also one that the owner
  had just asked for in the chat. In a project each prompt says who wrote the messages in it. There, "merge PR 12" in a
  short message of the owner, or their choice on a decision card, now lets that pull request through: once, within 24
  hours, for the main agent only, and in a call that says it word for word and does nothing else that rk-guard refuses.
  Beside those words may stand only what the hook knows, such as a yes, thanks, or what comes next. A question, a
  condition, a quotation, a list and anything else open nothing, and neither does what anybody else writes. A later "stop",
  "wait", "no" or condition takes the words back. Pushes to `main`, force pushes and changes of a repository's settings
  stay refused, and `RK_OWNER_GO=1` works as before. A new part of the hook, `rk_merge.py`, reads the words; without it no
  merge gets through
  ([what counts, and what it does not see](docs/LIMITATIONS.md#a-merge-by-the-owners-own-words-reg-084)).

### Changed
- **A refused merge says how to go on** (`REG-084`): in a project the message now names the card with which Claude asks the
  owner. A helper agent hears that the main agent has to merge. When the owner has asked for the merge already, the message
  says so and shows the calls that get through.
- **The `record-keeping` skill** says how to ask for a merge: with a card whose question has no condition and whose option
  names the pull request.

### On the repository's page
- **The results picture:** the first dots covered the end of a count. They start clear of it now.
- **The README and the installation guide** say that the first records check is due within three days of `init`. The README
  names what the install command gave on 2026-12-31. The walkthrough page had one closing tag too many.

## 1.0.4 — 2026-12-31

`rk-guard`, the records starter and the chat edition are released together. Most of it answers what real projects, trials in
live Claude Code sessions and outside reviews found in 1.0.3. The rows named in brackets are in
`plugins/rk-guard/REGRESSIONS.md`, each with its tests.

**After the update,** a records repository that was made from the 1.0.3 starter needs the new tools and one new check of its
records before its next commit ([steps](docs/INSTALL.md#update-a-records-repository)). Windows isn't supported yet: there,
Claude Code needs Git for Windows to start the hooks at all.

### Fixed
- **Live state needs a live read** (`REG-055`): a fresh Coordinator named "make the repository public" as the next
  step from a three-day-old chat post, when the repository was already public. Each claim in a reply about a live
  system (a repository's visibility, a pull request, an issue, a branch, a release, a deployment, CI) now needs a read of
  that same resource in the session, and what the read returned must support the claim. One read is never proof for all
  pull requests, issues, branches or deployments. A read is one plain `gh api` GET that names `repos/OWNER/REPO/...`,
  or a GitHub connector read that names the owner, repository and number
  (`RK_LIVE_CHECK_TOOLS` adds pull-request tools with other names). The latest read wins; a push, a write to GitHub or
  a compaction makes earlier reads stale. "CI is green" needs every check run of the current head commit. "not checked
  yet" excuses only its own clause. Soft gate `LIVE_STATE_UNCHECKED`; the records gate still runs, so a reply reports
  every finding. The `record-keeping` skill (plugin and chat edition) adds rule 6, and the project instructions
  (Template A), the README and the chat-edition README carry the same rule.
- **SessionStart says whether the reply gates are on, and why** (`REG-055`): without a `records/` folder, the
  `rk_enabled.json` marker or `RK_GUARD_ENABLED=1` they are off, and nothing said so.
- **Published test results stay as published** (`REG-056`): `tools/record_results.py` wrote the results of unreleased
  code over `docs/examples/test-results-1.0.3.json`, the record published with 1.0.3. It now writes
  `docs/examples/test-results-candidate.json`, marked `"published": false`, and `--check` fails if the published record
  is missing or its SHA-256 changes, or if the candidate is not marked unpublished. Each release has a
  record of its own, and the README, its picture and the walkthrough page show the numbers of the newest one.
- **The recorded results must cover every suite** (`REG-057`): `tools/record_results.py --check` passed a record with no
  suites, a suite left out or an extra failing suite. It now needs exactly the three suites, in order, with the test
  methods that exist, and names the problem when the record is missing or malformed.
- **A records repository in use passes its own checks** (`REG-060`): the starter's tool tests ran on the records of the
  repository they were in, so `verify-records` failed as soon as the clocks were started or an example workstream was
  replaced, as its setup steps say to do. They now run on example records of their own (`EXAMPLE_RECORDS`, identical
  to the starter's), with the tools of the repository they are in. A repository made from the 1.0.3 starter gets the fix
  with the new tools ([how to update](docs/INSTALL.md#update-a-records-repository)).
- **Other spellings no longer get around the push and merge blocks** (`REG-067`): the hook looked for
  `git push ... main` and `gh pr merge` in the text, so `sh -c "..."`, a full path, `git push` with `main` checked out,
  `git push -uf`, a push setting or alias, `gh api .../merge` and `curl` passed, and an `echo` or a commit message that
  only mentioned a push was blocked. Two new parts of the hook, `rk_shell.py` and `rk_git.py`, find the commands that a
  call really runs and what they push, merge or change. GitHub's newer request that merges in the background
  (`.../merge-async`) counts too. A push whose branch the text leaves open is blocked, and the message says how to write
  it. Without the two files, or when one is damaged, such a call is refused. `rm -rf /` is blocked in other spellings
  too, such as `rm -r -f /` and `cd / && rm -rf *`
  ([what it does not see](docs/LIMITATIONS.md#one-way-doors-reg-067)).
- **Commits in other spellings get the records checks too** (`REG-058`): the hook looked for `git commit` at the start
  of a command in the root folder and checked the staged files. A commit with `git -C`, by a full path or from a
  subfolder ran unchecked; `git commit FILE`, `--only` and `-i` were checked on the wrong files; a secret that was
  staged and then deleted from the folder passed; and without `privacy_check.py` that check was left out without a word.
  A new part of the hook, `rk_commit.py`, now finds the commits of a call, has git build the files that it will hold,
  and runs the checks on them. What the text leaves open is refused, and the message says how to write it. So a commit
  no longer runs behind a command that may change files, such as a test run or `refresh_sums.sh`, or behind a git
  setting that starts a program it does not know: it needs a call of its own
  ([what it checks](docs/LIMITATIONS.md#commits-reg-058)). And a refusal shows the whole line of the check that
  failed. It was cut after 200 characters, often in the middle of what to do.
- **The search for secrets reads every file** (`REG-058`): the starter's `privacy_check.py` and its validator skipped any
  file named like one of the tools (`rk_validate.py`, `check_records.sh`, ...), in any folder. Now only the validator
  leaves some out: the tools themselves.
- **One rule for question ids in every tool** (`REG-066`): four places said what a question id is, and they disagreed.
  The gate on messages to worker threads did not see `UI2-Q1`, `A-Q1` or `Q-01`, and it saw no id at the start of a line,
  so a list of answers to two workstreams, one per line, reached one worker. `route_answer.py` wrote ids that
  `rk_validate.py` then refused (`POD-Q9` for the store, `REG-Q1`), and a receipt counted for an id that no records can
  hold. `rk_validate.py` now holds the one rule, and the registry check, `route_answer.py`, the receipts and the gate use
  it. A message with questions of a workstream and of the root records is blocked too. `rk_validate.py grammar` prints the
  rule ([what counts](docs/LIMITATIONS.md#question-ids-reg-066)). `route_answer.py` needs the `rk_validate.py` of the same
  version beside it.
- **A workstream's folder counts without a slash behind it** (`REG-073`): the gate on messages to worker threads and
  the lock of a thread that is bound to one workstream looked for `records/workstreams/<slug>/` in the JSON text of the
  call. A message that named two folders without the slash passed, and so did a search in the folder of another
  workstream and a path with backslashes or `..`.
- **After a compaction, changes wait until the records are read again** (`REG-059`): only the editing tools and messages
  to the owner waited. A shell command, a connector, a new agent and the other agents of the session could go on changing
  things. Now every call that may change something waits, in every agent, until the skills are loaded and the records read
  again, and calls that only read go on. A new part of the hook, `rk_reads.py`, says which shell commands only read. A
  record counts as read again when its text was shown, not when a command only names it. When a skill or a record is gone
  for good, Claude tells the owner in a fixed sentence, which it gets as soon as it writes to them, and the owner's own
  words "release recovery" end the recovery; before, such a session stayed locked. Outside a project Claude is asked to
  say in its final reply that the context was compacted, because the hook sees no other text there
  ([how it works](docs/LIMITATIONS.md#recovery-after-a-compaction-reg-059)).
- **One compaction asks for one recovery** (`REG-071`): the host reports the beginning of a compaction and later its
  end. When Claude had already loaded its skills in between, the hook took the end for a new compaction, threw the
  finished recovery away and asked for everything again. What is loaded or read while a compaction runs now counts. When
  the hook did not see one begin in the last 15 minutes, it asks for everything and says why. A reload that could not be
  saved is reported to Claude instead of being lost without a word, and the checks of a commit no longer keep the other
  events waiting. The text that goes into the summary names what is due in this session and nothing else, and Claude is
  told when the recovery is over.
- **A cloud session that is not one of a project gets its replies checked** (`REG-070`): every cloud session counted as a
  thread of a project, so its final reply was never checked. What Claude sends to the owner by `SendUserMessage`, a push
  notification, an edited message or a card went around the reply checks too, and so did a message to the coordinator.
  A refused final reply that quotes "No such file" or "can't open" was let through, because Claude Code takes these words
  for a hook that did not start. `rk_guard.py --seen` prints which hook events have run on a machine.
- **The records are found from every folder of the repository** (`REG-074`): the gates looked for `records/` in the folder
  that the shell was in, so they were off after `cd src`. A folder that is only named `records` no longer asks for a
  re-read that nothing can finish.
- **One refusal names everything, and "not checked yet" covers its own statement** (`REG-068`): the check for finished
  items ended the evaluation of a reply, so the checks behind it were neither made nor logged. One "not checked yet"
  anywhere in a reply excused every statement in it, and one "completed" switched the check for finished items off.
  Every reply check now looks at every reply, and one refusal names all findings. As before, a soft finding refuses the
  same text twice; the third attempt passes when nothing hard is left. "not checked yet" excuses the statement or
  question that it stands in or right behind, and the refusal quotes the ones that are left
  ([what it covers](docs/LIMITATIONS.md#several-findings-in-one-reply-reg-068)). The refusal of a final reply asks for
  the whole reply again, because the owner reads the last one.
- **Whole sentences and whole lists are checked** (`REG-072`): the live-state check stopped at the first whole statement
  of a sentence. In "I merged PR 1 and PR 2 today" it checked PR 1 only. "PR 1 is merged, and so is PR 2", a linked
  number in a table, a list below "Merged today:" and "Merged: PR 1 today, PR 2" were not checked, and
  "Not merged: PR 1" was read as merged. True sentences were refused, such as "PR 1 needs your review, and PR 2 is
  merged" or "PR 1 is open (`merged: false`)". Now the numbers of a sentence, a list and a table row are checked one by
  one, also behind short remarks, each one in the repository that the sentence names for it ("PR 1 here and PR 2 in
  backend"). "(not checked yet)" behind a number excuses that number and no other one, and a state in a note excuses
  none ("Merged: PR 1, PR 2 (open)") ([what it reads](docs/LIMITATIONS.md#live-state-claims-reg-055)).
- **Quoting rk-guard's own line is no claim about CI** (`REG-079`): the records gate asks for the `PRE-ASK CHECK RUN` line
  as a source, and the live-state gate then took "still pending" in the next sentence for a check run on GitHub.
- **Every copy names its build** (`REG-064`): an installed copy said 1.0.3 but was not the published 1.0.3, and nothing
  showed it. The build is the SHA-256 of a list of the files that decide what the plugin does. The hook tells it to
  Claude at the start of a session, and `rk_guard.py --compat` prints it. A release carries the list as `FILES.sha256`,
  so a copy names the files that were changed since. `tools/check_installed.py` compares the copies that Claude Code keeps
  on a computer with the ZIP of a release and runs nothing of them. `tools/verify_release.py` refuses a ZIP without a
  true list and can check an old release against its tag
  ([what this proves](docs/LIMITATIONS.md#which-build-is-installed-reg-064)).
- **The recorded test results name their build** (`REG-069`): after a change of the plugin the old record still passed
  `--check` as long as the tests kept their names. The record now names the version and the build, and one of another
  build is refused. One recording is enough; it took two.
- **The marketplace installs the release** (`REG-075`): the entry led to the plugin's folder on `main`, so the two install
  commands gave a copy that said 1.0.3 and held unreleased code. It now takes the plugin from the tag of the release.
- **The tools of `main` check a pull request with records first** (`REG-061`): the starter's check on GitHub ran only the
  pull request's own copies of the tools, so a pull request that made one of them always say yes passed with records that
  fail. A new first step runs the validator and the privacy check of `main` on it. A pull request that changes the tools
  and the records is refused: send two. The starter has a `CODEOWNERS` file for the files that check, and every check that
  did not run is named on a `COVERAGE` line. A repository made earlier needs the new workflow
  ([what it does and what it cannot do](docs/LIMITATIONS.md#the-records-check-on-github-reg-061)).
- **The settings of the records cannot be taken away** (`REG-077`): without `rk-config.json` most errors were only advice,
  and an empty or later `initialized_utc` started every deadline again. Compared with `main`, both are errors now. A
  settings file that holds something else than settings is named; it ended the check with a Python error. A tool that is
  started outside the root of the repository says where to run it.
- **The privacy check reads every file that Git keeps** (`REG-078`), also in `node_modules`, `.venv` and `__pycache__`.
- **A scheduled check counts only when it passed** (`REG-062`): any words but `NONE` were taken for a scheduled task, "TBD"
  and "paused" too, and any report that said COMPLETE for a complete check. A `NEXT:` date a month ahead, a report on a
  branch that nobody merged or a deleted log kept an overdue check quiet, and reports could be changed, or added later
  with the dates of missed days. Now a placeholder counts as `NONE`, and `BY HAND` is an answer for people without
  scheduled tasks. A report counts when its `LINT:` line names the version and the commit that passed and its `NEXT:` is
  three days after the check. A report that waits in a pull request counts for three days, however many wait behind it,
  and only when it could be merged: its commit exists, and its log keeps the accepted reports. The log is append-only,
  and a report is written within a day of its check. The result shows what is scheduled, the last accepted check, later
  attempts and the delay. `rk_validate.py due` says whether a check has to run, so a daily task does not come a day late, and a
  check that failed is repeated the next day. The reports of 1.0.3 do not say what passed, so after the update rk-guard
  refuses the commits of a repository in use until it has one check in the new form
  ([how to update](docs/INSTALL.md#update-a-records-repository),
  [what counts](docs/LIMITATIONS.md#the-scheduled-check-of-the-records-reg-062)).
- **A strict check names finished items without proof** (`REG-063`): an item with three parts passed as `Done` with one
  reviewed file and two pages that could not be reached, because evidence that cannot be looked up offline is only
  reported as `UNKNOWN`. `check_records.sh --strict` now fails for each finished item with such evidence. For an item with
  parts (`[A1]`, `[A2]`), the `review_note` says which of them the evidence shows (`covers: A1,A2`), and every part needs
  evidence that was looked up. A path that leads out of the repository (`../`) names no file any more. The scheduled check
  runs it and lists the items on the new line `UNPROVEN:` of its report, where an id of three parts (`RK-99-1`) is read as
  a whole. Without `--strict` the result stays as it was
  ([what counts](docs/LIMITATIONS.md#proof-of-finished-items-reg-063)).
- **The same files on Windows** (`REG-075`, `REG-076`): Git for Windows writes other line ends into text files by default.
  An installed copy was not the released one there, and a clone of a records repository failed its own checks. This
  repository and the starter now have a `.gitattributes` that prevents it. A records repository that was made earlier gets
  it with [the update](docs/INSTALL.md#update-a-records-repository), and is then cloned again on Windows.
- **Any Python will do, and without one the refusal says so** (`REG-065`): the hooks started a program called `python3`. On
  a computer that has Python under another name, or none, every tool call was refused with the raw error
  `Executable not found in $PATH: "python3"`. A small script now looks for Python 3.8 or later under the names `python3`,
  `python` and `py -3`. When it finds none, the refusal says so and names both ways out: install Python, or switch the
  plugin off. The hook runs from a compiled copy, so a call takes about half the processor time
  ([how the hooks start](docs/LIMITATIONS.md#how-the-hooks-start-reg-065)).
- **Windows: tried in part, and not supported yet** (`REG-065`, `REG-067`): Claude Code usually gives its commands to
  PowerShell there, and rk-guard reads only commands for Bash. The guides say so now. What goes through Bash was tried on a
  Windows computer of GitHub. Folders are followed there in every spelling (`C:\w`, `C:/w`, `/c/w`). And a refused message
  with a curly quotation mark or an emoji ended in an error of Python, because the hook read it in another character set; it
  now reads UTF-8 on every computer ([what was tried](docs/COMPATIBILITY.md#windows)).
- **Half an emoji no longer lets a reply out** (`REG-065`): a text that was cut inside of an emoji holds a sign that no file
  can hold. The hook stopped with an error when it wrote its notes about such a text. So a final reply that it should
  refuse went out, and another message was held back without a reason. Now both are refused like any other.
- **The guides say what the plugin does in your other projects, and tests keep them true** (`REG-065`):
  `docs/INSTALL.md` now says what is refused in every repository, how to switch the plugin off for one project, what it
  needs, which settings it has and how to update a records repository. One list in the code says how strict each check is.
  Tests compare that list with `docs/LIMITATIONS.md`, and the settings and commands in the guides with the plugin. The
  prompt templates have a worker thread bind itself to its workstream first, and `docs/COMPATIBILITY.md` says that no
  check reads Codex's `apply_patch`.
- **The chat edition works without a records repository** (`REG-080`): with no `records/` folder, the
  `record-keeping` skill told a chat user to fill in `records/workstreams/<slug>/STATE.md` and to ask a "Standing
  Records Thread", and in a connected folder it built a five-file workstream structure. The skill now starts by finding
  the records. With no repository it keeps one `RECORDS.md`, says plainly when a change is not saved yet, and gives the
  rows to save. Its description now names the moments to use it in chats. `chat-edition/README.md` has the
  setup steps for Projects and connected folders.
- **Each chat skill is ready to upload** (`REG-081`): the release now has one `skill-<name>` ZIP per skill, with the
  skill's folder at the top, so nobody has to unzip and zip again. The skills no longer set `background`, a field the
  Agent Skills format does not define and Anthropic's skill checker rejects. Links in the chat-edition README work
  from inside its ZIP.
- **In a chat, "Done" needs a check of every part** (`REG-083`): asked to mark an item done when the owner had checked one
  part and passed on a colleague's word for the others, the skill marked the whole item `Done` in half of the
  simulated chats. It now splits the row until each part was checked.
- **Links to the latest download** (`REG-082`): the release ZIPs no longer have a version in their names (`rk-guard.zip`,
  `records-starter.zip`, `chat-edition.zip`, `skill-<name>.zip`), so `releases/latest/download/<file>` always gives the
  newest one, and the guides link to the files themselves. The version is in the release tag. Releases up to
  1.0.3 keep their old names.

### Changed
- **Changes of a repository's settings or protection are blocked** (`REG-067`), also with `RK_OWNER_GO=1`: rulesets,
  branch protection, visibility, rename, transfer, delete, collaborators, deploy keys, webhooks, environments, and the
  permissions and policies of Actions. The owner makes them on GitHub's own pages. GitHub connector tools and shells
  behind a connector follow the same rules as Bash, however a connector spells the tool's name: `merge_pull_request`,
  `mergePullRequest` or `GITHUB_MERGE_A_PULL_REQUEST`.
- **Every tool call starts the hook** (`REG-059`): tools without a gate started none before. The hook looks whether a
  recovery is open and ends at once when none is. The owner's prompt is a new event of the hook (`UserPromptSubmit`): it
  only looks for "release recovery" while a recovery is open, and keeps nothing of the text.

## 1.0.3 — 2026-12-12

`rk-guard` 1.0.3, records starter 1.0.3 and chat edition 1.0.3, released together. The final GO fixes, the sign-off
fixes and the three waves below make up the release. Codex audit references are `RK-0NN`; regression rows are in `plugins/rk-guard/REGRESSIONS.md`. The four
release ZIPs and `SHA256SUMS` are built from a reviewed file allowlist by `tools/build_release.py` and checked by
`tools/verify_release.py` (see [docs/INSTALL.md](docs/INSTALL.md)).

### Final GO fixes (Codex final check: `B1`, `B2`, `B5` and two small fixes)

Regression rows `REG-050`–`REG-054`. Each fix has a test that failed before the fix and passes after it.

#### Fixed
- **One home per message id** (`REG-050`, `B1`): `owner_message_index.py` compares a message id with the thread
  and project it is already indexed under, in the current index or earlier in the same run. A page that carries the
  id under another thread or project stops the import (exit 4) and nothing is published, so a reused id can never
  move into another workstream. Every project field (`project_id`, `projectId`, `project`) and thread field
  (`thread_id`, `threadId`) of a page and of each message is compared on its own; fields that disagree also stop the
  import. A 1.0.2 index row that named no thread is adopted by the first page that carries it.
- **An unverifiable owner answer withdraws the capture at any stage** (`REG-051`, `B2`): an `UNVERIFIABLE` event
  now says what could not be read. `capture --unverifiable` records `owner-answer-unverifiable`: it may follow any
  stage before `RECONCILED`, including `DELIVERED`, `VISIBLY_RECORDED` and `APPLIED`, and nothing is recorded,
  applied, reconciled or receipted until the answer is captured again. The same owner message can then be captured
  again (a new event, never `ALREADY RECORDED`); a different answer needs `correct`. `recorded --unverifiable`
  records `owning-thread-unverifiable` and leaves the capture standing. Placeholder answers (`UNVERIFIABLE`,
  `UNKNOWN`, `TBD`, `N/A`, `NONE` and similar) are refused by `route_answer.py` and fail the validator. The two kinds
  replace the single `unverifiable` kind, which no release used.
- **Strict recovery notice** (`REG-052`, `B5`): while recovery is open, the only owner message allowed is a
  standalone notice matched as a whole: it announces the compaction and says the skills are being reloaded or the
  records re-read, and nothing else ("Context was compacted; reloading skills and re-reading records before
  continuing."). A keyword and a length are no longer enough, so "Context was compacted and the rollout is
  finished." and "I finished the compact version of the report." stay blocked. After recovery, the first owner
  message must say that the context was compacted; the word "compact" alone does not count.
- **Negation binds to the claim** (`REG-053`): "There is no doubt that the answers are reconciled." needs a receipt,
  while "The answers are not reconciled. I have no receipt yet." still does not.
- **Question id spellings in the router** (`REG-054`): `route_answer.py` finds a question by its number before it
  writes, so `ask` refuses `ST-Q01` when `ST-Q1` exists and the other commands write the stored spelling.

### Sign-off fixes (Codex final review: `B1`–`B5` and three small fixes)

Regression rows `REG-042`–`REG-049`. Each fix has a test that failed before the fix and passes after it.

#### Fixed
- **Owner-message coverage** (`REG-042`, `B1`): a generation's manifest records its input status: the coverage
  verdict, the reasons, and every failed input, kept until that file is read successfully or given up with
  `--forget-failed`. `owner_message_index.py --verify` and `ask_once.py` report such a generation as incomplete
  (exit 3, `PARTIAL`), never as `COVERAGE: COMPLETE`; a generation built by an older tool, with no input status,
  counts as incomplete. A message whose own project or thread contradicts its page stops the import (exit 4).
  Freshness is checked per required thread from that thread's own capture time, so refreshing thread A no longer
  makes a day-old thread B look fresh.
- **Receipts need a captured owner answer** (`REG-043`, `B2`): every stage after `CAPTURED` needs a standing
  `CAPTURED` owner-message event whose reference is one valid message id, and a non-empty `OwnerAnswer`. An
  `UNVERIFIABLE` owner record withdraws the capture until the answer is captured. The rule is in the shared
  event-chain check, so `route_answer.py` refuses and CI fails alike; `route_answer.py status` lists a forged row as
  `RECONCILED without a verified receipt` and prints no `RECEIPT` or `ANSWER_ACCEPTED(...)` line for it.
- **Removed evidence** (`REG-044`, `B3`): under `--compare-base`, evidence keys are compared in both directions. An
  association that disappears from a ledger item that is not `Dropped` fails (`EVIDENCE_REMOVED`) unless its row
  stays with the new result `retired` and a review note (`rk_validate.py review --result retired --note ...`), or
  the replacing row's review note says `replaces <old reference>`.
- **Commit gate** (`REG-045`, `B4`): the hook no longer reuses an earlier commit-check result. The cache was keyed
  on the staged tree, which covers neither the working tree that `git commit -a` commits, nor the working-tree
  privacy scan, nor the clock. Every commit attempt runs the validator and the privacy check.
- **Compaction recovery** (`REG-046`, `B5`): owner messages and decision cards wait for every recovery step. Until
  the skills are reloaded and the scoped records re-read, the only owner message allowed is a one-sentence
  compaction notice (one line, at most 160 characters, no question, status or reconciled wording). After that the
  first owner message must mention the compaction unless a notice already did; this gate is now hard. The
  announcement is checked where the hook sees owner messages (the host matrix's new `owner_messages` field):
  `post_message` calls in cloud threads, where a decision card also waits for it, and the final reply at `Stop` on
  the local CLI. Writes wait for the skill reload and the records re-read only: on the CLI and in subagents a
  plain-text notice is invisible to the hook before a tool call. The docs now say exactly this.
- **Push to `main`** (`REG-047`): push targets are matched as whole branch or refspec tokens, so `docs/main-notes` is
  a feature branch while `main`, `+main`, `HEAD:main`, `SRC:refs/heads/main` and `:main` stay blocked. A push after
  `-C DIR` or `-c KEY=VALUE` is now recognized.
- **Negated receipt wording** (`REG-048`): "The answers are not reconciled. I have no receipt yet." no longer
  triggers `RECEIPT_REQUIRED`; a claim in another clause ("Q1 is open, but Q2 is reconciled") still does.
- **Question id spellings** (`REG-049`): `QUESTION_ROUTING.csv` compares question ids by number, so `ST-Q1` and
  `ST-Q01` are one question. Two active versions are `ROUTING_DUPLICATE_ACTIVE`; the same version under both
  spellings is also `ROUTING_DUPLICATE`.

#### Deferred to 1.0.4
- The merge gate can still fire on merge-command wording quoted inside other text.
- Relative links in the chat edition.
- `ResourceWarning` noise in the test output.

### Wave 3 (Codex audit Stages 9 and 10, with `RK-037` and `RK-040`)

#### Added
- **Host compatibility matrix** (`REG-040`, `RK-040`): the hook carries a versioned matrix (`COMPAT_MATRIX_VERSION`
  1.0.3) for Claude Code Projects Beta and Claude Code CLI (supported), regular claude.ai chat (prompt-only, no hooks)
  and Codex CLI (experimental until it has its own end-to-end tests). `rk_guard.py --compat` prints it, `RK_HOST`
  overrides detection, and `SessionStart` reports the coverage limits of an experimental or unknown host.
  [docs/COMPATIBILITY.md](docs/COMPATIBILITY.md) is checked against the code by a test.
- **Repository-level checks** (`REG-041`, `RK-066`): `tests/test_repository.py` holds the checks that span
  components (identical skills in the plugin and chat edition, identical validator copies, one version everywhere,
  regression references, prompt template sizes, docs that build without the private archive, README test counts).
  The plugin and starter suites now pass with only their own folder.
- **Synthetic demo fixture** (`RK-060`, `RK-061`, `RK-062`): `tools/demo_fixture.py` builds an invented
  `example-store` repository with a fixed clock; `tools/record_demo.py`, `tools/readme_art.py` and
  `tools/build_site.py` use it and the recorded test results (`tools/record_results.py`,
  `docs/examples/test-results-1.0.3.json`) instead of anything under `docs/archive/`.
- **Hook benchmark** (`RK-068`): `plugins/rk-guard/tests/bench_hooks.py` prints median and p95 per hook event.
- **Release tools** (`RK-001`, `RK-057`–`RK-059`): `tools/build_release.py` builds `public-release.zip`,
  `rk-guard-1.0.3.zip`, `records-starter-1.0.3.zip` and `chat-edition-1.0.3.zip` with fixed timestamps from
  `tools/release/ALLOWLIST`; `tools/verify_release.py` extracts each into an empty folder, runs its tests and a strict
  privacy scan of every file, file name and ZIP header.

#### Changed
- **`DONE` matching** (`REG-039`, `RK-037`): a reply is refused (soft gate) only when it names a structured `DONE`
  item ID in the thread's scope, or an alias that belongs to exactly one item in scope. Wording shared by two
  workstreams, aliases seen from an unbound thread and items without an ID give an `RK_GUARD_ADVISORY` note instead.
- **Honest documentation** (`RK-030`, `RK-067`, `RK-075`–`RK-082`): [docs/LIMITATIONS.md](docs/LIMITATIONS.md) has
  an event-by-event matrix, a rule-by-rule D-185 matrix and a table that separates dispatch-payload isolation,
  worker context isolation (not established) and record isolation for `"go"`. The unmeasured "under 50 ms" claim is
  replaced by measured numbers. The roast skill describes its own 4-part format. Template A is 1,266 characters;
  Templates B and C keep a verbatim handoff out of Git until it is reviewed. Install docs name the whole starter,
  the scheduled check is read-only toward production and writes only a records pull request, and corrections are
  classed as one-time, candidate or standing before a regression is added.
- **Test IDs** (`RK-062`): fixtures use the invented `ST-`/`POD-`/`SH-` namespaces.
- **Templates** (`RK-063`): issue and pull request templates describe the 1.0.3 layout and commands.
- **CI** (`RK-072`, `RK-073`): the starter's `records-ci.yml` pins `actions/checkout` to a full commit SHA without
  persisted credentials; the macOS job runs the current plugin, starter and repository tests.
- Version 1.0.3 everywhere: `plugin.json`, `marketplace.json`, the validator, the hook, `rk-config.json`, the READMEs.

#### Removed
- The README video embed is held until the video is reviewed for private data (`RK-065`).
- Links to `docs/archive/`: the v1.x history stays in the private repository and is not part of the release.

### Wave 2 (Codex audit Stages 4, 6, 7 and 8)

Regression rows `REG-018`, `REG-020` and `REG-031`–`REG-038`.

#### Added
- **Pre-ask coverage** (Stage 4, `REG-018`; `RK-009`–`RK-016`, `RK-051`): `ask_once.py` (standard library only) with
  `ask_once_check.sh` as a one-line wrapper. It searches the authorized workstream and the shared records, never
  another workstream's records, project-file folders or owner threads; reads every unmerged remote branch, unpushed
  local branch or uncommitted change that alters any searched file (ledger-only changes included); reports each
  source as `VERIFIED`, `STALE`, `MISSING`, `PARTIAL`, `UNVERIFIED` or `WAIVED` with counts; exits 3 (`INCOMPLETE`)
  instead of "no record" when a required source was not covered; supports phrases, `a|b` alternatives,
  `records/SEARCH_ALIASES.tsv`, `--any`, `--since`/`--until`; parses CSV rows; prints near-matches on a negative
  answer (`REG-016`); and needs a complete, verified owner-index generation younger than `INDEX_MAX_AGE_MIN`.
  `records/tools/sources.conf` names required sources and waivers with reasons.
- **Receipt lifecycle** (Stage 7, `REG-037`; `RK-024`, `RK-039`): `route_answer.py` and `ROUTING_EVENTS.csv`
  (`ASKED` → `CAPTURED` → `DISPATCH_AUTHORIZED` → `DELIVERED` → `VISIBLY_RECORDED` → `APPLIED` → `RECONCILED`, plus
  `FAILED`, `SUPERSEDED`, `WITHDRAWN`, `UNVERIFIABLE`). Each step needs its kind of proof (a transport
  acknowledgment cannot reconcile), receipts are idempotent, a correction adds a new version and marks the old one
  `SUPERSEDED`, and the owning workstream's `STATE.md` count is reconciled. The validator checks the trail.
- **Hook event matrix** in `plugins/rk-guard/README.md` (`RK-030`).

#### Changed
- **Recovery and hook state** (Stage 6, `REG-031`–`REG-036`; `RK-031`–`RK-036`, `RK-038`, `RK-043`): compaction
  notice, skill reload and the scoped `records/` re-read are separate obligations, so reloading the skill alone no
  longer ends the lockout; a failed or unknown tool result never counts as success. State is locked per
  `(session, agent)`, replaced atomically, private (`0600` in a `0700` directory), expired after 7 days, and
  quarantined when corrupt; failures are typed `RK_GUARD_DIAG[CODE]` diagnostics. Commit checks share one deadline
  inside the 25 s hook timeout. Reconciled claims need a structured receipt; source citations must match the
  revision and workstream last checked; the soft-gate escape is counted per incident and recorded as unresolved.
- **Hook cost** (optimizations #1–#3, `REG-034`): `hooks.json` matchers start Python only for handled tools, state is
  written only when it changed, and the Git revision is read from `.git` without a subprocess.
- **Owner-message index** (Stage 8, `REG-038`; `RK-045`–`RK-050`): coverage comes from pagination chains (a missing
  page is incomplete, exit 3); edited and completed bodies keep their revisions by `(id, digest)`; `--project` is
  required and foreign or unlabelled pages exit 4 until resolved; each import publishes a versioned generation
  (index, coverage, watermark, manifest) atomically, and an interrupted import keeps the previous one.
- `INDEX_MAX_AGE_H` (documented in 1.0.2) is read as `INDEX_MAX_AGE_MIN` = hours × 60 with a `MIGRATE` line; setting
  both is an error.

#### Not in this wave
- `RK-037` (scoped `DONE` matching) and `RK-040` (host adapter matrix): done in Wave 3.

### Wave 1 (Codex audit Stages 1, 2, 3 and 5)

#### Added
- **One canonical validator, `rk_validate.py`** (Stage 2, `REG-030`; `RK-020`–`RK-023`, `RK-042`, `RK-051`–`RK-055`):
  Python 3.8+ standard library only, shipped byte-identical in `plugins/rk-guard/validator/` and
  `starter-template/records/tools/`. It validates an explicit snapshot (`worktree`, `index` or `tree:REV`), prints
  its version, the schema version and a content certificate in every result, and reports legacy repositories and
  version mismatches (`records/rk-config.json`). `check_records.sh`, `refresh_sums.sh`, `build_index.sh` and
  `mark_superseded.sh` are now thin wrappers; `SHA256SUMS` is generated and verified from one inventory and handles
  spaces in file names; `build_index.sh` reads Git in batches and keeps rows of stores it did not fully scan.
- **Evidence identity, `REG-017`** (Stage 3, `RK-003`): `EVIDENCE.csv` (root and per workstream) records, per ledger
  row and reference, the SHA-256 `verified_digest` last reviewed. Changed, deleted or renamed evidence fails until
  `rk_validate.py review` records a review; section references (`path#heading` or `<!-- rk:section id -->`) ignore
  unrelated edits; external evidence is reported as `UNKNOWN`; prose-only evidence is a migration finding. With
  `--compare-base`, a digest changed without a new `verified_utc` and `review_note` fails. Git dates and file
  modification times are not used.
- **Schemas** (Stage 5, `REG-019`, `REG-021`–`REG-029`; `RK-017`–`RK-029`, `RK-058`): one decision-ID parser for
  `D-nn`, `BF-nn`, `Q-nn` and `<PREFIX>-Dnn` (numeric duplicates, structured quoted owner words, cross-branch
  clashes across every registered log, ledger and routing file); exact ledger status grammar; `[A10]` no longer
  satisfies `[A1]`; "Done partial" is an error; strict calendar dates and one `due:` shape; `QUESTION_ROUTING.csv`
  rows, receipts and forward-only transitions; `STATE.md` over 2,048 UTF-8 bytes is a warning and over 4,096 an error, and
  its open-question count must match (always an error); registry prefixes and required workstream files; Tier 1 test references must exist;
  `diff_to_regression.py` writes `| ID | Date | Rule | Check |` with the next `<PREFIX>-REG-NNN`;
  `mark_superseded.sh` accepts prefixed decision IDs and checks they exist; `privacy_check.py` allows reviewed UTF-8
  text formats only.
- The rk-guard commit gate runs the plugin's own validator on the staged snapshot (the working tree for
  `git commit -a`) when the repository has `records/rk-config.json`, and caches by snapshot and validator identity.
  Repositories without it keep the 1.0.2 behaviour.
- Legacy repositories (no `records/rk-config.json`) are validated as advice: findings are reported as `WARN` or
  `MIGRATE` and the check exits 0, so upgrading the plugin never blocks an existing repository. Secrets and
  `SHA256SUMS` integrity still fail, as they did in 1.0.2.

#### Changed
- **Starter is reproducible on any date** (Stage 1, `REG-022`; `RK-002`, `RK-004`–`RK-008`, `RK-069`): it ships
  uninitialized (`rk-config.json`), with no owner decisions, no check runs, no fixed Dec 10/13 dates and no
  orphaned references; deadlines start at `rk_validate.py init`. Check-log runs need a valid header, consecutive
  numbers, `SOURCE`, `RESULT: COMPLETE` and a past run time; runs on unmerged branches count as pending only.
  Tests use a controlled clock.
- The starter's `records/REGRESSIONS.md` ships empty for the adopter; the kit's incidents live in one canonical
  register, `plugins/rk-guard/REGRESSIONS.md` (`RK-028`), checked by `tools/check_regression_refs.py` in CI.
- Decision tables now read `| ID | Date (UTC) | Approval Type | Owner Words (Verbatim) | Source |`; the registry
  has a `Prefix` column.

#### Not in this wave
- `ask_once_check.sh`: its coverage model and GNU-only calls were rewritten in Stage 4 (Wave 2).

## `rk-guard` 1.0.2 — 2026-12-10

### Added
- **`REG-016` (negative answers):** a new Boot & Recovery rule in the `record-keeping` skill (plugin and
  chat edition): a "none found" answer comes from a brief that uses the owner's word and its loose
  equivalents with a date window, lists every near-match and why it does not apply, and keeps those
  near-matches when relayed. Enforced as skill guidance; `test_reg016_negative_answer_rule_in_both_skills`
  checks that both skill files carry the rule and stay identical (14 plugin tests, 24 offline tests in all).

### Removed
- **Creative-generation gate** (former Gate 7): the prompt-anchor check and its environment settings, the
  creative skill list, and the image/browser tool-prefix routing with its creative-tool compaction lock.
  It guarded image and video generation, which is outside a records and memory plugin. `REG-008` is
  retired; `test_observe_mode_escape_hatch` keeps the observe-mode and escape-hatch checks. The
  post-compaction lockout on mutating tools (`REG-005`) is unchanged.

### Fixed
- `test_rk_guard.py` imports on Python 3.8 and 3.9 (`from __future__ import annotations`).
- Tests use `cmsg_example_*` for invented message ids, and the starter template's privacy test builds
  its fake token at run time, so repository-level privacy scans of this project stay clean.

## v2.0.0 (`rk-guard` 1.0.1) — 2026-12-10

Major architectural milestone pairing the Git-backed `records/` kit with a deterministic
stdlib-only Claude Code plugin (`rk-guard`), Two-Tier Regression Ledgers, autonomous Cloud
Scheduled Tasks, and live-verified multi-workstream isolation in Claude Code Projects Beta.

### Added
- **`plugins/rk-guard` (`1.0.1`):**
  - Fail-closed `PreToolUse`, `PostToolUse`, `PreCompact`, `SessionStart` (fresh boot +
    post-compaction), and local CLI `Stop` hooks (`hooks/rk_guard.py`, `onFailure: "block"`).
  - 3 lean, progressively disclosed skills: `record-keeping`, `verify-facts`, and `roast`.
  - Write-only per-workstream auto-binding with automatic Standing Records Thread sweeper
    detection (`REG-011`).
  - Per-workstream `STATE.md` `DONE` alias blocking (`REG-012`).
  - `observe`-mode MCP tool discovery (`rk_guard_tool_discovery.jsonl`, keys only) +
    `RK_THREAD_SEND_TOOLS` / `RK_THREAD_READ_TOOLS` pinning (`REG-013`).
  - Fresh `SessionStart` boot pointer (<=1 KB, zero lockout) alongside post-compaction
    re-read enforcement (`REG-014`).
  - 13 automated offline regression tests (`plugins/rk-guard/tests/test_rk_guard.py`).
- **`chat-edition/`:** Standalone `SKILL.md` skills (`record-keeping`, `verify-facts`, `roast`)
  for regular `claude.ai` chat where plugin hooks do not run.
- **`starter-template/`:** Clean, generic private-records repository starter (`example-store`,
  `example-podcast`) with full-history GitHub Actions CI (`fetch-depth: 0`), tamper-proof
  `REVIEW.md`, Two-Tier `REGRESSIONS.md`, `privacy_check.py`, `diff_to_regression.py`,
  `THREE_DAY_CHECK.md` (with offline Dreaming audit), and 10 automated tool regression tests.
- **`"go"` split-before-dispatch protocol (`C-03` mitigation; 1.0.3 corrects what it isolates):** Echoing the
  clean per-workstream split and waiting for a 1-word `"go"` confirmation prevents combined
  multi-workstream messages from being auto-attached to worker dispatches in Claude Projects Beta.
- **Template B (v2):** One-shot ChatGPT workstream handoff prompt that exports both a single
  downloadable workspace `.zip` and a verbatim Markdown handoff with explicit sandbox-expiry tags.
- **Documentation:** `CREDITS.md`, `docs/EVOLUTION.md`, `docs/LIMITATIONS.md`, `docs/INSTALL.md`,
  and `docs/PROMPT_TEMPLATES.md`.
- **v1.x archive:** the v1.x repository (kit, releases, candidates, tests, research, decision log)
  moved into an archive folder with its Git history. Since 1.0.3 it stays in the private
  repository and is not part of the public release.

### Fixed
- **T18 (`owner_message_index.py`):** Flags 8 KB truncated message bodies and exits `3` until
  re-fetched with `full_bodies=true` (preserving `prev_sha256` on replacement); enforces
  `--project` isolation (exit `2` on mismatch).
- **V-016 (`check_records.sh`):** Checks `CHECK_LOG.md` across available branches before
  raising overdue alarms when a completed check PR is waiting for merge.
- **T10b (`check_records.sh`):** Emits an explicit warning on shallow Git clones (`--depth 1`).
- **D-185 enforcement (`check_records.sh`):** Blocks multi-finding rows (Rule 1), unverified
  `[A1]`/`[A2]` acceptance parts or `"Done partial"` wording (Rule 2), overdue `due:` tasks
  (Rule 4), missing verbatim owner quotes in `DECISION_LOG.md` (Family B), and stale
  `Scheduled task: NONE` lines.
- **30-minute staleness (`ask_once_check.sh`):** Integer-minute `INDEX_MAX_AGE_MIN=30`.

---

## Earlier Kit Lineage (v1.0 – v1.6.1 Proposals)

- **v1.5.3 (2026-12-02):** Maintenance package addressing multi-branch scheduled-check
  freshness (`V-016`) and hotfix tooling for `v1.6.0` installations.
- **v1.6.1 Proposal (2026-11-26 – 2026-12-02):** Hybrid memory review comparing external
  memory systems; proposed targeted patches for capture coverage, `T18` truncation protection,
  and original-evidence recovery rather than parallel databases.
- **v1.6.0 (2026-11-26):** Added 8-column question routing, owner-thread receipt tracking,
  recovery checkpoints, and capture-coverage manifests.
- **D-185 Rules (2026-11-26, merged 2026-11-27):** Five hard rules added after a
  partial-completion incident (one finding per row, evidence per acceptance part, no tracking
  solely in temporary summaries, recurring stale flags, numbered pre-ask verified questions).
- **v1.5.2 (2026-11-21 – 2026-11-23):** Standing Records Thread architecture for coordinators
  without direct local repository access; superseded-draft marking and private owner-message index.
- **v1.5 / v1.5.1 (2026-11-19):** Multi-source pre-ask checker, ID-conflict detection, and
  explicit scheduled-check verification.
- **v1.4 (November 2026):** Strengthened pre-ask verification and historical backfill of
  previously omitted owner decisions.
- **v1.0 (2026-11-05):** Initial Git-backed durable operational records (`WORK_LEDGER.csv`,
  `DECISION_LOG.md`, SHA-256 verification).
