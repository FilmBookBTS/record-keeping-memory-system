#!/usr/bin/env python3
"""
rk-guard: what may go on while a recovery after a compaction is open, and what ends it (REG-059).

rk_guard.py loads this file when a recovery is open. It keeps nothing itself.

  held()         what a tool call may change, "" for one that only reads (for a Bash call rk_reads.py says it)
  shown()        the records that a Bash call has put before Claude again
  lost_text()    the one message that tells the owner what cannot be restored; lost_names() takes it apart again
  owner_texts()  what the owner wrote in a prompt; releases() says whether those words end the recovery

Each works with a list of what is allowed or what counts. Everything else waits, or does not count. Python 3.8+,
standard library only.
"""
from __future__ import annotations

import os
import re
from fnmatch import fnmatchcase

# ---- tool calls

_READS = frozenset((
    "Read Glob Grep LS LSP NotebookRead Skill ToolSearch WebFetch WebSearch TaskOutput BashOutput TaskGet TaskList "
    "CronList ListMcpResourcesTool ReadMcpResourceTool ReadMcpResourceDirTool "
    "mcp__hearthbot__show_helpline_card").split())  # the last one is help for a person in need: it waits for nothing
# The tools of a Projects thread that only read -> the fields they may get.
_PROJECT = {name: frozenset(fields.split()) for name, fields in {
    "read_thread": "cursor full_bodies limit order thread_id", "read_project_chat": "cursor full_bodies limit",
    "read_messages_by_id": "full_bodies message_ids", "list_threads": "cursor limit since state", "list_prs": "limit",
    "list_project_artifacts": "limit", "list_devices": "", "remote_control_status": "",
    "list_original_project": "cursor kind limit",
    "read_original_project_chat": "before_index chat_id file_id limit message_index",
    "no_reply_needed": "reason"}.items()}
# The same threads may come from a server with another name. There only these tools count, with these fields.
_THREADS = frozenset("read_thread list_threads get_thread read_project_chat list_events thread_status".split())
_THREAD_FIELDS = frozenset("thread_id session_id id cursor limit order since state full_bodies".split())


def held(tool, given, named):
    """What a call of TOOL with the input GIVEN may change, in a few words. "" when it only reads. NAMED: the tools of
    which the owner says that they only read."""
    if tool in _READS or tool in named:
        return ""
    kind, server, name = (tool.split("__", 2) + ["", ""])[:3]
    fields = _PROJECT.get(name) if server == "hearthbot" else _THREAD_FIELDS if name in _THREADS else None
    if kind != "mcp" or fields is None:
        return tool
    other = sorted(field for field in given if field not in fields)
    return f"{tool} with the field {other[0][:40]}" if other else ""


# ---- records that a Bash call shows

_SHOWS = frozenset("cat nl tac head tail sed".split())
SHOWS = re.compile(r"\b(?:" + "|".join(sorted(_SHOWS)) + r")\b")  # without one of these words nothing is shown
_NUMBER = re.compile(r"\s*\d+[\t ]")  # what cat -n and nl write in front of a line
_LONGEST = 2_000_000  # so much of a file is read here


def _lines(text, numbered=False):
    """The lines of TEXT by which it can be known: those with four signs or more, one of them a letter or a digit."""
    lines = text.splitlines()
    if numbered:
        lines += [_NUMBER.sub("", line, count=1) for line in lines]
    return {line for line in map(str.strip, lines) if len(line) > 3 and any(map(str.isalnum, line))}


def _text(path):
    if not os.path.isfile(path):  # never wait for a pipe or a device
        return ""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read(_LONGEST)
    except OSError:
        return ""


def _on_screen(sh, c, commands):
    """Whether what the command C prints reaches Claude: at once, or through more programs that print a text."""
    def shows(d):
        return sh.base_name(d.args[0]) in _SHOWS and not d.away and d.hushed in (False, sh.PIPED)
    parts = dict(c.pipes)
    return shows(c) and all(
        shows(d) for d in commands if any(part > parts.get(number, part) for number, part in d.pipes))


def _fits(pattern, path):
    """Whether PATTERN, a whole path with signs such as *, stands for PATH too."""
    parts, wanted = pattern.split(os.sep), path.split(os.sep)
    k = next((k for k, part in enumerate(parts) if re.search(r"[*?\[]", part)), len(parts))
    parts[:k] = os.path.realpath(os.sep.join(parts[:k]) or os.sep).rstrip(os.sep).split(os.sep)
    return len(parts) == len(wanted) and all(map(fnmatchcase, wanted, parts))


def _named(sh, c):
    """What the words of C name wherever it may run: (files, patterns). A pattern is a list with one for each folder. A
    word that only the shell will know names nothing."""
    files, patterns = set(), []
    for k, word in enumerate(c.args[1:] + c.files, 1):
        place = len(c.args) - k
        if None in c.folders:
            break
        if place in c.loose:
            if c.loose[place]:
                patterns.append([os.path.normpath(os.path.join(folder, c.loose[place])) for folder in c.folders])
        elif sh.UNKNOWN not in word and sh.BRANCH not in word:
            found = {os.path.realpath(os.path.join(folder, word)) for folder in c.folders}
            files |= found if len(found) == 1 else set()
    return files, patterns


def shown(sh, script, wanted, output):
    """Which records of WANTED {name: path} the text of a Bash call prints: (those that it names, those of them whose
    text is in its OUTPUT too). SCRIPT is what rk_shell.py, SH, made of the text.

    A name alone proves nothing: in `false && cat records/STATE.md` nobody reads it. So a line of the record must be in
    the output, one that no other file of the same call holds, unless it has no such line."""
    files, patterns = set(), []
    for c in script.commands if script.sure else ():
        if _on_screen(sh, c, script.commands):
            more = _named(sh, c)
            files |= more[0]
            patterns += more[1]
    paths = {name: os.path.realpath(path) for name, path in wanted.items()}
    named = {name for name, path in paths.items()
             if path in files or any(all(_fits(pattern, path) for pattern in each) for each in patterns)}
    texts = {path: _lines(_text(path)) for path in files | {paths[name] for name in named}} if named else {}
    printed, back = _lines(output, True), set()
    for name in named:
        lines = texts[paths[name]]
        own = lines.difference(*(other for path, other in texts.items() if path != paths[name])) or lines
        if not own or not own.isdisjoint(printed):
            back.add(name)
    return named, back


# ---- what cannot be restored

_LOST = re.compile(
    r"Context was compacted; I could not (?:reload the skills? (?P<skills>[^\n]+?))?"
    r"(?:(?(skills) and could not |)re-read (?P<records>[^\n]+?))?"
    r'\. Reply here with "release recovery" to let me continue without (?:it|them)\.')


def lost_text(skills, records):
    """The message to the owner about SKILLS and RECORDS that cannot be restored."""
    parts = ["reload the skill" + "s" * (len(skills) > 1) + " " + ", ".join(skills)] * bool(skills)
    parts += ["re-read " + ", ".join(records)] * bool(records)
    return (f"Context was compacted; I could not {' and could not '.join(parts)}. Reply here with \"release recovery\" "
            f"to let me continue without {'it' if len(skills) + len(records) == 1 else 'them'}.")


def lost_names(text):
    """The (skills, records) that TEXT names when it is that message, word for word, else two empty lists."""
    found = _LOST.fullmatch(text)
    skills, records = ([name for name in ((found and found.group(group)) or "").split(", ") if name]
                       for group in ("skills", "records"))
    return (skills, records) if found and lost_text(skills, records) == text else ([], [])


# ---- the owner's own words

_FILES = re.compile(r'\s*(?:@"[^"\n]*"\s+)*')  # the files that came with a message stand in front of it
_WAKE = re.compile(r"<wake[\s>].*?</wake>", re.S)
_EDITOR = re.compile(r"\s*<(ide_opened_file|ide_selection)>.*?</\1>", re.S)  # what an editor puts in front
_RELEASE = re.compile(
    r"(?:(?:yes|ok|okay|sure|please)[,.!]? ){0,3}"
    r"[\"'`\u201c\u2018]?release (?:the )?recovery[.!]?[\"'`\u201d\u2019]?[.,!]?"
    r"(?: (?:please|now|thanks|thank you)[.!]?){0,2}", re.I)


def _messages(element):
    """The messages in an event of a project, in order. Only its project and its thread may stand around them."""
    for child in element:
        if child.tag == "message":
            yield child
        elif child.tag in ("project", "thread"):
            yield from _messages(child)


def owner_texts(prompt, projects):
    """What the owner wrote in PROMPT, as a list of texts. In PROJECTS a prompt is an event that says who wrote each
    message in it. Elsewhere it is what was typed, unless it begins with a tag: then a program wrote it."""
    if not projects:
        block = _EDITOR.match(prompt)
        while block:
            prompt = prompt[block.end():]
            block = _EDITOR.match(prompt)
        return [] if prompt.lstrip()[:1] in ("", "<") else [prompt]
    wake = _WAKE.match(prompt, _FILES.match(prompt).end())
    if not wake or re.search("<!(?!--)", wake.group()):  # no event has a DOCTYPE
        return []
    from xml.etree import ElementTree  # it is needed only here
    try:
        root = ElementTree.fromstring(wake.group())
    except ElementTree.ParseError:
        return []
    if root.get("reason") != "mention":
        return []
    # a message with something inside is one of the owner too, but no plain text
    return ["" if len(message) else message.text or "" for message in _messages(root)
            if (message.get("trigger"), message.get("from"), message.get("trust")) == ("true", "human", "principal")]


def releases(texts):
    """Whether the last one of the owner's TEXTS asks to end the recovery, and says nothing else."""
    return bool(texts) and _RELEASE.fullmatch(" ".join(texts[-1].split())) is not None
