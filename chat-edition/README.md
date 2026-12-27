# Chat Edition 1.0.3 (`claude.ai` Regular Chat)

Plugin hooks (`PreToolUse`, `PreCompact`, `SessionStart`) run in **Claude Code CLI** and **Claude Code Projects Beta** cloud threads—they do **not** run in regular `claude.ai` chat.

This folder provides the **three standalone skills** (`SKILL.md` files) so regular `claude.ai` users can still use the exact same workflows:

| Skill | File | When to Use |
|---|---|---|
| **`record-keeping`** | [`record-keeping/SKILL.md`](record-keeping/SKILL.md) | Status checks, Rapid Fire Q&A, decision logging with verbatim owner quotes, post-compaction recovery, and Diff-to-Regression capture. |
| **`verify-facts`** | [`verify-facts/SKILL.md`](verify-facts/SKILL.md) | Before outward-facing copy, pricing math, legal/FTC claims, or platform-capability claims (`VERIFIED` / `INFERRED` / `UNKNOWN`). |
| **`roast`** | [`roast/SKILL.md`](roast/SKILL.md) | One-pass, 4-part adversarial review before major decisions or launches: strongest case for, top 3 failure modes, verified versus unverified assumptions, and the one unanswered hole with the cheapest test to close it. |

## How to Use in `claude.ai`
1. Upload the individual `SKILL.md` file(s) you want in `claude.ai` Skills / Customizations, or paste the relevant skill into a Classic Project's instructions.
2. **Important honesty note:** In regular `claude.ai` chat, these skills rely on prompt compliance—there is no deterministic hook blocking unchecked status claims, cross-workstream file reads, or unverified `reconciled` replies. For deterministic enforcement, use [`plugins/rk-guard/`](../plugins/rk-guard/) + [`starter-template/`](../starter-template/) in Claude Code CLI or Claude Code Projects Beta.

## When tools are missing
Regular chat usually has no Git, no shell and no file-writing tool. The skills then work like this:
- **No Git or shell:** there is no `check_records.sh` and no `SOURCE: records@<branch>:<sha>`. Say "not checked yet" for any status you cannot read from a file or message in this chat, and cite the file or message you did read.
- **Live systems:** a repository's visibility, a pull request, a release or a deployment is "not checked yet" unless a tool in this chat read it just now. Name the record and its date you went by; a past chat message is history, not the current state.
- **No file writes:** keep the decision log as text the owner copies into their records, and mark it "not saved yet" until they confirm.
- **No worker threads:** Rapid Fire still splits answers per workstream, but you send nothing; the owner forwards each part.

The host compatibility matrix for every edition is in [docs/COMPATIBILITY.md](../docs/COMPATIBILITY.md).
