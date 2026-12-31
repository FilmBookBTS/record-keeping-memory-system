# Chat Edition 1.0.5 (Claude chats)

Three skills for Claude conversations that have no code repository: chats and Projects on the
web, in Claude Desktop and in the mobile apps.

Since September 2026 Anthropic has been moving accounts to
[one message box for chat and Cowork](https://support.claude.com/en/articles/16761823-claude-cowork-and-chat-are-one-claude).
If yours still shows **Chat** and **Cowork**, pick **Cowork** when you want Claude to use a folder on your computer.

| Skill | When Claude uses it |
|---|---|
| [`record-keeping`](record-keeping/SKILL.md) | You ask where things stand, make or change a decision, start or wrap up a chat, or ask for record keeping. |
| [`verify-facts`](verify-facts/SKILL.md) | Before public copy, pricing, legal wording or claims about what a tool can do. |
| [`roast`](roast/SKILL.md) | You ask for a hard look at a plan before a big decision or launch. |

## How your records work here

Everything is in one file, `RECORDS.md`: the status of each piece of work, your decisions in your exact words, and
the questions still open. Where you keep that file decides who saves it.

| Where you work | Where `RECORDS.md` lives | Who saves changes |
|---|---|---|
| Claude Desktop, with a folder on your computer connected | In that folder | Claude writes the file and tells you it is saved |
| A Project, with no folder connected | In the Project's files | You. Claude gives you the changed rows, marked "Not saved yet", and the whole file when you wrap up |
| A chat outside a Project | Nowhere lasting | You. Keep the file yourself and attach it to the next chat |

## Set it up (about five minutes)

1. Download the ZIP file of each skill you want:
   [`skill-record-keeping.zip`](https://github.com/FilmBookBTS/record-keeping-memory-system/releases/latest/download/skill-record-keeping.zip),
   [`skill-verify-facts.zip`](https://github.com/FilmBookBTS/record-keeping-memory-system/releases/latest/download/skill-verify-facts.zip) or
   [`skill-roast.zip`](https://github.com/FilmBookBTS/record-keeping-memory-system/releases/latest/download/skill-roast.zip). Don't
   unzip it. (On a Mac, Safari may unzip downloads by itself. If you get a folder, right-click it and choose
   **Compress**.) `record-keeping` is the one that keeps your records.
2. In claude.ai, open **Customize > Skills**, click **+**, then **Create skill**, then **Upload a skill**. If your
   sidebar shows **Plugins** instead, use **Add > Upload plugin**. Code execution must be on in **Settings >
   Capabilities** (it may be called **Create and edit files**).
3. Open your Project, or connect a folder in Claude Desktop, and say: `Set up record keeping for this project.`
4. In a Project, save the text Claude gives you as `RECORDS.md` and add it to the Project's files. In a
   connected folder, Claude saves it for you.
5. Add this line to the Project's instructions:

   ```text
   Read RECORDS.md and use the record-keeping skill before you state status, ask me a question or act on a decision.
   ```

To check it, start a new chat in the same Project and ask `Where are we?`. The answer starts with
`SOURCE: RECORDS.md, last updated` and a date.

## What to expect

- **Nothing here is enforced by code.** The skills are instructions, and Claude can miss one. If an answer about
  status has no `SOURCE` line, ask Claude to read `RECORDS.md` first.
- **"Not saved yet" means what it says.** Until you put the rows in the file, the next chat cannot see them.
- **A record is history.** For a live page, link or account, Claude says "not checked yet" unless it opened it in
  that chat.
- **Keep passwords, keys and private customer details out of `RECORDS.md`.** Claude reads the whole file.

For checks that block a reply or a commit, use [`plugins/rk-guard/`](https://github.com/FilmBookBTS/record-keeping-memory-system/tree/main/plugins/rk-guard) with
[`starter-template/`](https://github.com/FilmBookBTS/record-keeping-memory-system/tree/main/starter-template) in Claude Code. If your project has a `records/` folder from that starter,
the same skill uses its scripts instead of `RECORDS.md`.

Tested so far: simulated chats and connected folders with invented data, run through headless Claude Code. A run in
the live Claude app is still to come. What each edition enforces on each host: [docs/COMPATIBILITY.md](https://github.com/FilmBookBTS/record-keeping-memory-system/blob/main/docs/COMPATIBILITY.md).
