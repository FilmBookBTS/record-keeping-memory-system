# Credits & Acknowledgements

This project did not appear out of thin air. It evolved out of months of real-world operational
failures across long-running AI projects and was directly shaped by open-source memory tools,
platform engineering documentation, and practitioner workflows shared by the broader community.

> **Clean-room note:** All hooks, scripts, skills, schemas, and tests in this repository were
> written from scratch under the MIT License. No third-party source code was copied. We credit
> the projects and thinkers below for the concepts, failure modes, and patterns that inspired
> specific parts of this architecture.

---

## Open-Source AI Memory, Backup & Continuity Projects

During our hybrid memory architecture review (November 2026), we studied several community tools
to identify proven techniques worth adapting into a lightweight, Git-backed, evidence-first
workflow rather than building competing databases:

- **[claude-mem](https://github.com/thedotmack/claude-mem)** — Inspired structured session event
  capture, progressive retrieval of historical context, and automatic session-start recovery.
- **[deja-vu](https://github.com/vshulcz/deja-vu)** — Informed practical patterns for cross-session
  recall and continuity across AI conversations.
- **[Hansard](https://www.hansard.dev/imports/claude/)** — Highlighted the importance of preserving
  searchable original conversation transcripts rather than trusting lossy summaries alone.
- **[Basic Memory](https://github.com/basicmachines-co/basic-memory)** — Demonstrated the durability
  and portability of plain-text Markdown knowledge bases stored in user-owned files.
- **ChatGPT Archive & Export Ecosystem** — Community exporters that clarified incremental backup,
  attachment identity, and local preservation patterns when moving work out of closed chat silos:
  - [ChatGPT-Archive-Exporter](https://github.com/Clementine-2/ChatGPT-Archive-Exporter)
  - [chatgpt-export](https://github.com/thekester/chatgpt-export)
  - [chatgpt-local-backup](https://github.com/YiK1991/chatgpt-local-backup)
  - [thread-to-markdown-for-chatgpt](https://github.com/ramirkoz/thread-to-markdown-for-chatgpt)
- **[OpenAI Codex Continuity Boot Protocol (Discussion #51228)](https://github.com/openai/codex/discussions/51228)** —
  Informed deterministic startup boot protocols for recovering predecessor context cleanly in a
  new session without manual reconstruction.

---

## Platform Documentation & Context Engineering

- **Anthropic Claude Code & Claude Projects Documentation** — Official documentation for
  [Cloud Scheduled Tasks / Routines](https://code.claude.com/docs/en/routines),
  [Claude Code Projects](https://code.claude.com/docs/en/claude-projects.md), and
  [Chat Search & Memory](https://support.claude.com/en/articles/11817273-use-claude-s-chat-search-and-memory-to-build-on-previous-context)
  clarified hook lifecycles, read-only scheduled routines, and how Account Memory interacts with
  multi-thread Projects.
- **Thariq Shihipar (Anthropic)** — *"The new rules of context engineering for Claude 5 generation
  models"* (July 2026) shaped our commitment to lean Project Instructions, progressive skill
  disclosure, and eliminating bloated prompt rules in favor of small, targeted skills.

---

## Practitioner Workflows & Videos

Several high-leverage operational patterns in v2.0 (`rk-guard`) were directly inspired by
practitioner walkthroughs published in 2026:

- **Shane Hummus** — [*"How To Get Ahead Of 99% Of People With Claude AI In 2027"*](https://www.youtube.com/watch?v=I5RGLyG5Y7Q)
  (December 2026) inspired our **Two-Tier Regression Ledger** (`REGRESSIONS.md`), the
  **Diff-to-Regression** workflow (`diff_to_regression.py` turning owner draft edits into
  permanent rules), explicit confidence/source pointers, voice-first rapid capture, and
  read-only-first scheduled tasks.
- **Nate Herk** — Referenced in the walkthrough above for a **3-part Roast review framework**
  (blind spots, 10x leverage opportunities, and 80/20 cuts). Our standalone `roast` skill adapts the
  idea into a different, 4-part format (strongest case for, top 3 failure modes, verified versus
  unverified assumptions, the one unanswered hole).
- **Duncan Rogoff** — [July 2026](https://www.youtube.com/watch?v=UBFHTHUs1wA) and
  [December 2026](https://www.youtube.com/watch?v=Gzwe5lgFwMw) Claude Code workflow breakdowns
  inspired our **3-layer composable skill architecture** (putting deterministic scripts at Layer 3),
  `/doctor` context-bloat hygiene, lazy-loaded skills, and autonomous cloud loops that stop cleanly
  at `"ready"` (PR opened, awaiting human merge).

---

If we missed an attribution or you would like a link updated, please open a pull request.
