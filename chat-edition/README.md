# Chat Edition 1.0.4 (Claude chats)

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
| Claude Desktop, with a folder on your computer connected (recommended) | In that folder | Claude changes the file and tells you it is saved |
| A new Project, with threads | In the Project's files (its **Context** tab) | Claude saves the file there, and new threads can read it |
| A classic Project, with separate chats | In the Project's files | You. Claude gives you the changed rows, marked "Not saved yet", and the whole file when you wrap up |
| A chat with Google Drive connected | In your Google Drive | Claude, but it can't change a file there. Each change makes a new `RECORDS.md`, and Claude renames the old one |
| Any other chat | Nowhere lasting | You. Keep the file yourself and attach it to the next chat |

To keep Google Drive out of it, click **+** in the message box, then **Connectors**, and turn **Google Drive** off.

## Set it up (about five minutes)

1. Download the ZIP file of each skill you want:
   [`skill-record-keeping.zip`](https://github.com/FilmBookBTS/record-keeping-memory-system/releases/latest/download/skill-record-keeping.zip),
   [`skill-verify-facts.zip`](https://github.com/FilmBookBTS/record-keeping-memory-system/releases/latest/download/skill-verify-facts.zip) or
   [`skill-roast.zip`](https://github.com/FilmBookBTS/record-keeping-memory-system/releases/latest/download/skill-roast.zip). Don't
   unzip it. (On a Mac, Safari may unzip downloads by itself. If you get a folder, right-click it and choose
   **Compress**.) `record-keeping` is the one that keeps your records.
2. In your browser, open [claude.ai/plugins](https://claude.ai/plugins), click **Add**, then **Upload plugin**, and
   choose the ZIP file. It says "plugin", but it takes a single skill too. (On the older menu: **Customize > Skills**,
   **+**, **Create skill**, **Upload a skill**.) Code execution must be on in **Settings > Capabilities** (it may be
   called **Create and edit files**).
3. Connect a folder in Claude Desktop, or open your Project, and say: `Set up record keeping for this project.`
4. If the answer ends with "Saved to RECORDS.md", go to step 5. If it says "Not saved yet", save the text as
   `RECORDS.md` and add it to the Project's files.
5. If you use a Project, add this line to its instructions. In a new Project, Claude may offer to add it for you:

   ```text
   Read RECORDS.md and use the record-keeping skill before you state status, ask me a question or act on a decision.
   ```

To check it, start a new chat or thread in the same place and ask `Where are we?`. The answer starts with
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

Tested so far, all with invented data: simulated chats and connected folders, run through headless Claude Code; and
`record-keeping` 1.0.4 in the live Claude app on 2 January 2027. There it was uploaded in the browser and used in chats
with and without Google Drive, with a connected folder on a Mac, and in a new Project with a thread. All of these went as
described above. Each was tried once, in one account. Not tried live: `verify-facts`, `roast`, phones, classic Projects
and Windows. What each edition enforces on each host: [docs/COMPATIBILITY.md](https://github.com/FilmBookBTS/record-keeping-memory-system/blob/main/docs/COMPATIBILITY.md).
