#!/usr/bin/env python3
"""
rk-guard: reads the text of one Bash call the way a shell does, and lists the commands in it. It runs nothing.

read(text, folder, env) returns a Script:
  commands  every simple command the text runs or may run, in reading order (see Command)
  sure      False when the text holds something this reader does not follow, such as an open quote, or a command in the
            value of a variable that the shell calculates with
  masked    the text at the same length, with the words that nothing runs blanked out: a commit message, what echo
            prints on the screen, a comment. The text itself when sure is False.
  differs   True when bash and zsh read a word differently: read(..., zsh=True) gives what zsh does
  sets      (name, value) for every variable that the text itself gives a value: x=1, for x in ..., ${x:=1}, ((x=1)),
            also in the index of a list. What read, export, declare or printf -v set stands in their words
  outer     the words of every command that only starts another one, such as timeout 5 ..., bash -c ..., eval ...

A piece of a word that only the shell will know, such as $X or $(date), is UNKNOWN. A step can fail: after "cd new;"
the next command gets both folders it may run in, after "cd new &&" only the new one. When this reader has to choose,
it lists a command too many, never one too few.

It does not read a script file (bash run.sh) or what a program starts by itself. Python 3.8+, standard library only.
rk_guard.py loads it for the Bash calls that need it.
"""
from __future__ import annotations

import functools
import os
import posixpath
import re

UNKNOWN = "\0"  # in a word: a piece only the shell will know
BRANCH = "\1"   # in a word or in Command.branches: the branch that is checked out now
PERHAPS = UNKNOWN * 2  # as the value of an exported variable: it may not be exported at all
PIPED = 2  # as Command.hushed: the next part of the pipeline reads the output
PATHS = os.path  # how this computer writes folders. This reader always writes them with slashes, on Windows as C:/w

MAX_DEPTH = 30     # substitutions, groups and scripts inside each other
MAX_STEPS = 60000  # commands and words read
MAX_TURNS = 64     # turns of loops whose values the text shows
MAX_CALLS = 500    # calls of functions
MAX_READINGS = 6   # readings of the whole text (see _Shared.later)
MAX_TEXT = 1 << 20 # characters put in from variables
MAX_WORDS = 64     # words that one word with braces may stand for
MAX_PLACES = 4     # folders or branches one command may run in

SHELLS = frozenset("sh bash dash zsh ksh mksh ash fish".split())
# Programs that never run their input, their words or a file as commands. What they print or write is only data.
SILENT = frozenset("true false : test [ exit return shift unset wait sleep".split())  # they print nothing
QUIET = frozenset((
    "git gh cat tee echo printf grep egrep fgrep zgrep rg ag ls head tail wc sort uniq cut tr diff cmp comm paste join "
    "cd pushd popd pwd mkdir rmdir touch cp mv rm ln chmod chown true false : test [ sleep date cal basename dirname "
    "realpath readlink stat file du df jq less more column fold fmt nl rev tac shasum sha1sum sha256sum md5 md5sum "
    "cksum base64 od xxd hexdump strings id whoami uname hostname which type whereis man tldr export unset set shopt "
    "read mapfile readarray exit return local declare typeset readonly shift break continue wait let getopts umask "
    "pbcopy open mktemp seq yes tput clear history jobs disown").split())
# Wrapper -> its options that take a value. The command follows the options.
WRAPPERS = {
    "sudo": "-u -g -h -p -C -T -r -t -U -D -R --user --group --host --prompt --close-from --command-timeout --role "
            "--type --other-user --chdir --chroot",
    "doas": "-u -C", "nohup": "", "setsid": "", "command": "", "builtin": "", "noglob": "", "nocorrect": "",
    "unbuffer": "", "busybox": "", "nice": "-n --adjustment", "exec": "-a",
    "ionice": "-c -n -p -P -u --class --classdata", "stdbuf": "-i -o -e --input --output --error",
    "timeout": "-k -s --kill-after --signal", "gtimeout": "-k -s --kill-after --signal",
    "time": "-f -o --format --output", "caffeinate": "-t -w", "arch": "",
    "env": "-u -C -S -P -a --unset --chdir --split-string --argv0",
    "xargs": "-a -d -E -I -J -L -n -P -R -s -S --arg-file --delimiter --max-args --max-procs --max-chars "
             "--process-slot-var",
}
WRAPPERS = {name: frozenset(options.split()) for name, options in WRAPPERS.items()}
_STARTS = SHELLS | set(WRAPPERS) | {"eval", "ssh", "su", "flock", "watch"}  # see Script.outer
SSH_VALUED = frozenset("-B -b -c -D -E -e -F -I -i -J -L -l -m -O -o -P -p -Q -R -S -W -w".split())
GIT_VALUED = frozenset("-C -c --git-dir --work-tree --namespace --super-prefix --config-env --attr-source".split())
_FINDS = {("command", "-v"), ("type", "-p"), ("type", "-P"), ("which", "-a")}
GIT_READS = frozenset("log show diff grep shortlog rev-list blame reflog status ls-files whatchanged".split())
GIT_RUNS = ("--exec", "--output", "-O", "--open-files-in-pager", "--ext-diff", "--textconv")
STDIN = ("-", "/dev/stdin", "/dev/fd/0")
_DECLARES = frozenset("export declare typeset local readonly integer float".split())
# Commands that take words for the names of variables. The shell calculates with an index in them: read 'a[i + 1]'.
_NAMING = _DECLARES | frozenset("test [ read mapfile readarray getopts let unset printf wait".split())
_ALSO = {"read": "REPLY", "mapfile": "MAPFILE", "readarray": "MAPFILE", "getopts": "OPTARG"}  # set without a word
_STORES = {"read": "a", "printf": "v", "wait": "p", "compgen": "V"}  # their option that takes such a name
_LETTERS = {"readonly": "r", "integer": "i", "float": "F"}  # what they stand for: declare -r
_COUNTING = frozenset("-eq -ne -lt -le -gt -ge".split())
_SO_FAR = re.compile(r"(?<!%)(?:%%)*%[^%A-Za-z]*[hjlLtz]*n|\0")  # printf %n NAME stores the number of characters
_TABLES = frozenset(  # lists that say what the name of a command stands for
    "BASH_ALIASES BASH_CMDS aliases commands dis_aliases dis_functions functions galiases saliases".split())
# Commands that git has itself. It ignores an alias with such a name.
_GIT_COMMANDS = frozenset((
    "add am apply archive bisect blame branch bundle cat-file checkout cherry-pick clean clone commit config describe "
    "diff fetch fsck gc grep help init log ls-files ls-remote ls-tree merge merge-base mv notes pull push range-diff "
    "read-tree rebase reflog remote replace reset restore rev-list rev-parse revert rm send-pack shortlog show "
    "show-ref sparse-checkout stage stash status submodule subtree switch symbolic-ref tag update-index update-ref "
    "version worktree").split())
_NEW_BRANCH = ("-b", "-B", "-c", "-C", "--create", "--force-create", "--orphan")
_GIT_OPTIONS = {  # their options that take a value | the others that count
    "checkout": "-b -B --orphan --conflict --pathspec-from-file | --detach --track --patch",
    "switch": "-c -C --create --force-create --orphan --conflict | --detach --track --force",
    "branch": "-u --set-upstream-to | --move", "stash": "-m --message |", "symbolic-ref": "-m |",
    "rebase": "--onto -s --strategy -X --strategy-option -x --exec -C --empty --whitespace --trailer | --root",
    "worktree": "-b -B --reason | --detach --orphan",
}
_GIT_OPTIONS = {name: [frozenset(part.split()) for part in options.split("|")]
                for name, options in _GIT_OPTIONS.items()}

_BLANK = re.compile(r"(?:[ \t\r]|\\\n)+")
_PLAIN = re.compile(r"[^\s;&|<>()\\'\"$`{}*?\[]+")
_IN_QUOTES = re.compile(r"[^\"\\$`]+")
_IN_BRACES = re.compile(r"[^}'\"\\$`]+")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_SPECIAL = re.compile(r"[@*#?$!0-9-]")
_PARAMETER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|[0-9]+|[@*#?$!-]")
_DEFAULT = re.compile(r":?[-=+?]")
_KEYS = re.compile(r"!\w+(?:\[[@*]\]|[@*])")  # ${!list[@]} and ${!start*} give names, not values
_EXPANDS = re.compile(r"\([^)]*[eP]")  # ${(e)x} in zsh: the value is read like a piece of the text
_POSITION = re.compile(r"0|[1-9]\d{0,5}")
_PATTERN = re.compile(r"[*?]|\[[^\]]+\]")  # what the shell turns into file names
_ASSIGN = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)(\[[^\]\s]*\])?(\+?)=")
_SETTING = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)(?:(\+?)=|(?=\[))")
_ADDING = re.compile(r"(\+?)=")
_LIST = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\+?=(?=\()")
_PLACE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)(\[.*?\])?(?:(\+?)=|$)", re.S)  # a word that names a variable
_REDIRECT = re.compile(r"(\d+|\{[A-Za-z_]\w*\})?(<<<|<<-?|<>|<&|>&|>>|>\||<(?!\()|>(?!\())|&>>?")
_DOCUMENT = re.compile(r"(?<!<)<<(?!<)")
_DRIVE = re.compile(r"(?:([A-Za-z]):|/([A-Za-z]))(?=/|\Z)")  # C:/w, and /c/w as Git Bash writes it
_RESERVED = re.compile(r"(?:if|then|elif|else|fi|for|while|until|do|done|case|esac|function|select|time|coproc|\[\["
                       r"|!|\{|\})(?=[\s;&|<>()]|$)")
_FUNCTION = re.compile(r"[ \t]*\([ \t]*\)")
_TILDE = re.compile(r"~[^/:]*")
_TILDE_LATER = re.compile(r"(?<=[=:])~[^/:]*")
_BACKTICKS = re.compile(r"((?:[^`\\]|\\.)*)`", re.S)
_ANSI = re.compile(r"((?:[^'\\]|\\.)*)'", re.S)
_ANSI_ESCAPE = re.compile(r"\\(?:x([0-9A-Fa-f]{1,2})|u([0-9A-Fa-f]{1,4})|U([0-9A-Fa-f]{1,8})|([0-7]{1,3})|c(.)|(.))",
                          re.S)
_ANSI_LETTERS = {"a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v"}
_STRICT = re.compile(r"nounset|\b(?:set|(?:ba|da|z|k)?sh)\s+(?:[-+]\S+\s+)*-[A-Za-z]*u")  # set -u
_SWITCHES = re.compile(r"checkout|switch|branch|rebase|stash|symbolic|worktree|alias|\$|`|\\\\|[\"']")
_UNKNOWNS = re.compile("[\0\1]{2,}")
_TERM = re.compile(r"[^$`'\"\\()\[\]]+")
_SETS = re.compile(r"\+\+|--|(?<![=!<>])=(?!=)|<<=|>>=")  # in arithmetic: something gets a new value
_SETS_UNKNOWN = re.compile("\0[\\w\0]*(?:\\[[^\\]]*\\])?\\s*(?:[-+*/%&^|]?=(?!=)|<<=|>>=|\\+\\+|--)"
                           "|(?:\\+\\+|--)\\s*\\w*\0")  # something that only the shell will know
_RUNS = re.compile("`|\\$[(\0]")  # a command in a value: it runs when the shell calculates with that value
# What the shell calls by itself: functions, and in zsh lists of functions.
_CALLED = re.compile(r"command_not_found_handler?|TRAP[A-Z][A-Z0-9]*"
                     r"|(?:chpwd|periodic|precmd|preexec|zshaddhistory|zshexit)(?:_functions)?")
_PROMPTS = re.compile(r"PS[0-4]|PROMPT[234]?|RPROMPT2?|RPS[12]")  # expanded each time they are shown
# *(e:'x':) and *(+x) in zsh: a pattern for file names that runs a command for each of them
_QUALIFIER = re.compile(r"\((?:#q)?[^\s|()'\"]*?(?:\+[A-Za-z_]|e(?:\[.*\]|\{.*\}|<.*>|([^\w\s|]).*\1))", re.S)
_RISKY_FILE = re.compile(r"(?:^|/)(?:hooks?|\.git|\.husky|\.github|bin|\.[a-z]*(?:rc|profile|login|env))(?:/|$)|\0")


class _Open(Exception):
    """The text ends inside a quote, a substitution or a compound command."""


class _Stop(Exception):
    """The text is deeper or longer than this reader follows."""


class Command:
    """One simple command.

    args      its words. UNKNOWN stands for a piece only the shell will know, BRANCH for the name of the current branch
    env       settings in front of it or exported before it
    folders   where it may run: absolute paths, or None for a folder only the shell will know
    branches  what may be checked out there (for git: where its -C leads) when it runs: names, BRANCH for what is
              checked out now, "" for no branch
    open      more words may follow when it runs (xargs)
    writes    the files its output goes to
    files     the files it reads or writes by < and >: without one of them it does not run
    stdin     the text it reads, when this text holds it, else None
    loose     the words that the shell still changes, counted from the last one (1): a pattern for file names as it
              stands there, or None for something that may turn out to be several words or none
    order     its place in the order in which the commands run, 0 when it may run at any time (a trap)
    when      a number for each condition it runs under: a branch of an if, what follows && or ||. A number below 0
              when nobody knows how often or when: in a loop, with &, for xargs
    gates     a number for each place before it where the shell, the function or the loop it is in may have ended
    pipes     the pipelines it is in: (number, which part of it)
    hushed    whether its output goes elsewhere than to stdout: PIPED when that is a pipe, None when nobody knows
    away      whether it runs on another machine (ssh)"""

    __slots__ = ("args", "env", "folders", "branches", "open", "writes", "files", "stdin", "hushed", "loose", "order",
                 "when", "gates", "pipes", "away")

    def __init__(self, args, env, folders, branches, io, shared):
        self.args, self.env, self.folders, self.branches = args, env, folders, branches
        self.open, self.writes, self.files, self.stdin = io.open, io.writes, io.files, io.stdin
        self.hushed = io.hushed
        self.loose = {k: word for k, word in io.loose.items() if k <= len(args)}
        self.order, self.when, self.pipes, self.away = None, shared.when, shared.pipes, False
        self.gates = frozenset(n for f in shared.frames for n in (f.gate, f.skip) if n)


def together(a, b):
    """Whether two commands run at the same time, as parts of one pipeline."""
    parts = dict(a.pipes)
    return any(parts.get(number, part) != part for number, part in b.pipes)


def ran_before(a, b):
    """Whether command A surely ran, and was over, when command B starts. False when the text does not say."""
    return (0 < a.order < b.order and min(a.when, default=1) > 0 and a.when | a.gates <= b.when | b.gates
            and not together(a, b))


class Script:
    __slots__ = ("commands", "sure", "masked", "differs", "sets", "outer")

    def __init__(self, shared, masked):
        self.commands, self.sure, self.masked, self.differs = shared.out, shared.sure, masked, shared.differs
        self.sets, self.outer = shared.sets, shared.outer


class _Flag:
    """Whether some data goes nowhere it could be run. It holds only when all of NEEDS hold too."""

    __slots__ = ("ok", "needs")

    def __init__(self, ok):
        self.ok, self.needs = ok, ()

    def holds(self):
        return self.ok and all(f.holds() for f in self.needs)


class _IO:
    """The redirects of one command: where it reads and writes."""

    __slots__ = ("stdin", "writes", "hushed", "open", "docs", "file", "files", "loose", "names", "lists")

    def __init__(self, stdin=None, loose=()):
        self.stdin, self.writes, self.hushed, self.open, self.docs = stdin, [], False, False, []
        self.names, self.lists = [], {}  # the variables in its words, and the lists: declare -a x=(a b)
        self.loose = dict(loose)  # see Command.loose
        self.files = []  # the files that have to open: without one of them the command does not run at all
        self.file = None  # what the <(...) in its words prints

    def needs(self, name):
        if not re.fullmatch(r"/dev/(?:null|std(?:in|out|err)|fd/\d+)", name):
            self.files.append(name)

    def text(self, name):
        """What the file NAME holds, when the text shows it."""
        return self.stdin if name in STDIN else self.file if name == UNKNOWN else None


class _Doc:
    """One here-document whose body is still to come."""

    __slots__ = ("at", "end", "tabs", "quoted", "state", "number", "flags")


def _settled(args, loose):
    """ARGS as they are stored: a word that the shell still changes is UNKNOWN."""
    return [UNKNOWN if len(args) - k in loose else word for k, word in enumerate(args)] if loose else args


def _either(a, b, unknown):
    both = a + tuple(x for x in b if x not in a)
    return both if len(both) <= MAX_PLACES else both[:MAX_PLACES] + (unknown,)


def _merge(a, b):
    if a is b:
        return a
    return {k: a[k] if k in a and k in b and a[k] == b[k] else UNKNOWN for k in {**a, **b}}


def _exports(a, b):
    """What is exported when A or B may be the case. A name that only one of them exports stays open, whatever is
    assigned to it later."""
    if a is b:
        return a
    out = _merge(a, b)
    out.update((k, PERHAPS) for k in out if k not in a or k not in b or PERHAPS in (a[k], b[k]))
    return out


def _back(now, before, names):
    """The variables NOW, but NAMES as they were BEFORE."""
    out = {k: v for k, v in now.items() if k not in names}
    out.update((k, before[k]) for k in names if before.get(k) is not None)
    return out


def _meanings(a, b):
    if a is b:
        return a
    return {k: tuple(dict.fromkeys(a.get(k, (None,)) + b.get(k, (None,)))) for k in {**a, **b}}


class _State:
    """What the text has done to the shell so far. Never changed in place."""

    __slots__ = ("folders", "before", "stack", "vars", "exported", "branches", "errexit", "meanings", "locals")

    def __init__(self, folders, branches=None):
        self.folders, self.before, self.stack = folders, (None,), ()
        self.vars, self.exported = {}, {}
        self.branches = branches or {}  # repository -> (names now, names before the last switch)
        self.errexit = False
        self.meanings = {}  # name -> what it may stand for: (text, start, end) of a function, the text of an alias,
        #                     or None for the program with that name
        self.locals = None  # in a function: name -> what a variable of the function hides (None for nothing)

    def but(self, **new):
        s = _State.__new__(_State)
        for k in _State.__slots__:
            setattr(s, k, new[k] if k in new else getattr(self, k))
        if "vars" in new and "exported" not in new and self.exported:  # what is exported shows the new values too
            now, old = s.vars, self.vars
            s.exported = {k: v if v == PERHAPS or now.get(k) == old.get(k) else _text(now.get(k, UNKNOWN))
                          for k, v in self.exported.items()}
        return s

    def set(self, **values):
        return self.but(vars={**self.vars, **values})

    def hide(self, names):
        """The state in which NAMES are not exported."""
        return self.but(exported={k: v for k, v in self.exported.items() if k not in names})

    def stands(self, name, *meanings):
        """The state in which NAME stands for one of MEANINGS."""
        return self.but(meanings={**self.meanings, name: tuple(dict.fromkeys(meanings))})

    def __eq__(self, other):
        return self is other or all(getattr(self, k) == getattr(other, k) for k in _State.__slots__)

    def names(self, repository):
        """The branch that may be checked out in REPOSITORY, and the one before the last switch."""
        return self.branches.get(repository) or self.branches.get(None) or ((BRANCH,), (UNKNOWN,))

    def lost(self):
        """The state when anything that the text changes may have changed."""
        return self.but(folders=(None,), before=(None,), stack=(), vars=dict.fromkeys(self.vars, UNKNOWN),
                        exported=dict.fromkeys(self.exported, PERHAPS), meanings=_meanings(self.meanings, {}),
                        branches={k: ((UNKNOWN,), (UNKNOWN,)) for k in (None, *self.branches)})


def _join(a, b):
    """The state when A or B may be the case. None means that it cannot happen."""
    if a is None or a is b:
        return b
    if b is None:
        return a
    branches = a.branches if a.branches is b.branches else {
        k: tuple(_either(x, y, UNKNOWN) for x, y in zip(a.names(k), b.names(k))) for k in {**a.branches, **b.branches}}
    return a.but(folders=_either(a.folders, b.folders, None), before=_either(a.before, b.before, None),
                 stack=a.stack if a.stack == b.stack else (), vars=_merge(a.vars, b.vars),
                 exported=_exports(a.exported, b.exported), branches=branches, errexit=a.errexit and b.errexit,
                 meanings=_meanings(a.meanings, b.meanings),
                 locals=None if a.locals is None or b.locals is None else _merge(a.locals, b.locals))


class _Frame:
    """A loop, a function or a shell that the text is in: where break, continue, return and exit go on."""

    __slots__ = ("kind", "after", "again", "gate", "skip")

    def __init__(self, kind):
        self.kind, self.after, self.again = kind, None, None
        self.gate = self.skip = 0  # once something may have left it, or this turn of it: see Command.gates


class _Word:
    __slots__ = ("start", "end", "fields", "bare", "fixed", "glob", "brace", "whole", "holes", "flags", "names",
                 "prints")

    def __init__(self, start, parent=None, whole=False):
        self.start = self.end = start
        self.fields = [[[], False, False]]  # [pieces, whether a quote makes it a word even when it is empty, whether
        #                                     the shell may turn it into other words]
        self.bare = self.fixed = True  # nothing but plain characters so far; no variable and no substitution
        self.glob = False
        self.brace = 0               # 1 after {, 2 after a comma or .. in it, 3 after its }
        self.whole = whole           # never split (an assignment, a here-string)
        self.holes = parent.holes if parent else []  # the substitutions in it: they are run
        self.flags = parent.flags if parent else []
        self.names = parent.names if parent else []  # the variables in it
        self.prints = None           # what <(...) prints, when the text shows it

    def add(self, piece):
        self.fields[-1][0].append(piece)

    def quote(self):
        self.fields[-1][1] = True
        self.bare = False

    def split(self, value, ifs):
        """Adds VALUE as the words that the shell splits it into. IFS: the characters between words, None for blanks."""
        if self.whole or not value or ifs == "" or value == UNKNOWN:
            return self.add(value)
        blanks = " \t\n" if ifs is None else "".join(c for c in ifs if c in " \t\n")
        marks = "".join(c for c in ifs or "" if c not in blanks)
        if any(c in value for c in marks):
            between = re.compile(f"[{re.escape(blanks)}]*[{re.escape(marks)}][{re.escape(blanks)}]*|"
                                 f"[{re.escape(blanks)}]+" if blanks else f"[{re.escape(marks)}]")
            parts = [[p, True] for p in between.split(value.strip(blanks))]
            if not parts[-1][0]:
                parts.pop()
        else:
            parts = [[p, False] for p in (re.split(f"[{re.escape(blanks)}]", value) if blanks else [value]) if p]
        if value[0] in blanks and any(self.fields[-1][0]):
            self.fields.append([[], False, False])
        for k, (part, kept) in enumerate(parts):
            if k:
                self.fields.append([[], False, False])
            self.add(part)
            self.fields[-1][1] = self.fields[-1][1] or kept
        if parts and value[-1] in blanks + marks:
            self.fields.append([[], False, False])
        return None

    def put(self, value, quoted, joined=False, ifs=None):
        """Adds the value of a variable or a substitution: a text, several words, or None for not known."""
        self.bare = self.fixed = False
        if value is None or ifs and UNKNOWN in ifs and (joined or not quoted):
            value = UNKNOWN
        if isinstance(value, str):
            return self.add(value) if quoted else self.split(value, ifs)
        if self.whole or quoted and joined:
            return self.add((" " if ifs is None or not joined else ifs[:1]).join(value))
        for k, v in enumerate(value):
            if k:
                self.fields.append([[], quoted, False])
            if quoted:
                self.add(v)
            else:
                self.split(v, ifs)
        if quoted and not value and len(self.fields) == 1 and not any(self.fields[0][0]):
            self.fields[0][1] = False  # "$@" without arguments is no word at all
        return None

    def values(self, text):
        if self.brace == 3 and not self.whole:
            return (_braces(text[self.start:self.end]) if self.bare else None) or [UNKNOWN]
        out = [_UNKNOWNS.sub(UNKNOWN, "".join(pieces)) for pieces, quoted, _ in self.fields if quoted or any(pieces)]
        return ["".join(out)] if self.whole else out

    def loose(self, values):
        """Which of VALUES, the words that it stands for, the shell still changes: {index: see Command.loose}."""
        if self.brace == 3 and values == [UNKNOWN]:
            return {0: None}
        if self.glob:
            return {k: v if self.bare else None for k, v in enumerate(values) if _PATTERN.search(v)}
        kept = [loose for pieces, quoted, loose in self.fields if quoted or any(pieces)]
        return {k: None for k, loose in enumerate(kept) if loose}


def _plain(value):
    """The VALUE of a variable, but UNKNOWN for a list that says where a word goes: ([2]=b a)."""
    return UNKNOWN if isinstance(value, tuple) and any(v[:1] == "[" for v in value) else value


@functools.lru_cache(maxsize=None)
def _sum(text):
    """TEXT, which the shell calculates with: (whether it runs a command that stands in it, the names in it, those of
    them that may get a new value). UNKNOWN stands for a name that only the shell will know."""
    names = tuple(_NAME.findall(text))
    new = names if _SETS.search(text) else ()
    return _RUNS.search(text) is not None, names, new + ((UNKNOWN,) if _SETS_UNKNOWN.search(text) else ())


def _stored(name, args):
    """The words of a command with only NAME left of -aNAME, -rapNAME: what it takes for the name of a variable."""
    letter = _STORES.get(name)
    return [a.partition(letter)[2] if letter and a[:1] == "-" and letter in a else a for a in args[1:]]


def _braces(s, depth=0):
    """The words a plain word with braces stands for ({a,b}), or None when there are too many or it is a sequence."""
    if s.count("{") > 40 or depth > 6:
        return None
    parts, i, n = [[""]], 0, len(s)
    while i < n:
        end, level, cuts = None, 0, [i]
        if s[i] == "{":
            for j in range(i, n):
                if s[j] == "{":
                    level += 1
                elif s[j] == "}":
                    level -= 1
                    if not level:
                        end = j
                        break
                elif s[j] == "," and level == 1:
                    cuts.append(j)
        if end is None or len(cuts) == 1:
            if end is not None and ".." in s[i:end]:
                return None
            parts.append([s[i]])
            i += 1
            continue
        choices = []
        for a, b in zip(cuts, cuts[1:] + [end]):
            inner = _braces(s[a + 1:b], depth + 1)
            if inner is None:
                return None
            choices += inner
        parts.append(choices)
        i = end + 1
    out = [""]
    for choices in parts:
        if len(out) * len(choices) > MAX_WORDS:
            return None
        out = [a + b for a in out for b in choices]
    return out


def _ansi(s):
    """The text of $'...'."""
    def one(m):
        x, u, long_u, octal, control, letter = m.groups()
        if x or u or long_u:
            code = int(x or u or long_u, 16)
            return chr(code) if 0 < code < 0x110000 else UNKNOWN
        if octal:
            return chr(int(octal, 8) & 255) if int(octal, 8) & 255 else UNKNOWN
        if control:
            return chr(ord(control.upper()) & 31) or UNKNOWN
        return _ANSI_LETTERS.get(letter, letter if letter in "\\'\"?" else "\\" + letter)
    return _ANSI_ESCAPE.sub(one, s)


def base_name(word):
    """git for /usr/bin/git."""
    return word.rsplit("/", 1)[-1]


def may_be(word, name):
    """Whether WORD can turn out to be NAME: g${X}it. Only the shell will know a piece of it, and the others fit."""
    return UNKNOWN in word and word.strip(UNKNOWN) != "" and re.fullmatch(
        ".*".join(map(re.escape, re.split("\0+", word))), name, re.S) is not None


def options(args, valued=frozenset(), i=1):
    """Reads the options from ARGS[I] on. Returns (index of the first other word, [(option, value)]). VALUED names
    the options that take the next word as their value. "-abc" counts as -a, -b and -c."""
    got = []
    while i < len(args):
        a = args[i]
        if a == "--":
            return i + 1, got
        if len(a) < 2 or a[0] != "-":
            break
        if a[1] == "-":
            name, eq, value = a.partition("=")
            if not eq and name in valued:
                i += 1
                value = args[i] if i < len(args) else ""
            got.append((name, value))
        else:
            for k in range(1, len(a)):
                name = "-" + a[k]
                if name in valued:
                    value = a[k + 1:]
                    if not value:
                        i += 1
                        value = args[i] if i < len(args) else ""
                    got.append((name, value))
                    break
                got.append((name, ""))
        i += 1
    return i, got


def git_words(sub, rest):
    """The words behind a subcommand as git reads them: an option may also stand behind the names, and a long one may be
    cut short. Returns (the names in front of "--", the words behind it or None, [(option, value)])."""
    valued, others = _GIT_OPTIONS.get(sub, ((), ()))
    words, names, got, i = [""], [], [], 1
    for word in rest:
        name, eq, value = word.partition("=")
        like = [o for o in (*valued, *others) if o.startswith(name)] if name[:2] == "--" != name else []
        words.append(like[0] + eq + value if len(like) == 1 else word)
    while i < len(words):
        i, found = options(words, valued, i)
        got += found
        if words[i - 1] == "--":
            return names, words[i:], got
        names += words[i:i + 1]
        i += 1
    return names, None, got


class GitCall:
    """The words of one git command: its options, its subcommand and the rest."""

    __slots__ = ("folders", "git_dir", "work_tree", "config", "sub", "rest")

    def __init__(self, args):
        i, got = options(args, GIT_VALUED)
        self.folders = [v for o, v in got if o == "-C"]
        self.git_dir = next((v for o, v in reversed(got) if o == "--git-dir"), None)
        self.work_tree = next((v for o, v in reversed(got) if o == "--work-tree"), None)
        self.config = {}
        for o, v in got:
            if o == "-c":
                key, eq, value = v.partition("=")
                self.config[key.lower()] = value if eq else "true"
        self.sub = args[i] if i < len(args) else ""
        self.rest = args[i + 1:]


def git_call(command):
    """GitCall for a command that is git, else None. An unknown program counts as git when a git word follows it."""
    args = command.args
    name = base_name(args[0])
    if name.lower() in ("git", "git.exe", "hub") or may_be(name, "git"):
        return GitCall(args)
    if name.startswith("git-") and len(name) > 4:
        return GitCall(["git", name[4:]] + args[1:])
    call = GitCall(args) if UNKNOWN in name else None
    return call if call and call.sub in _GIT_COMMANDS else None


def program(args):
    """What a command runs, as (path, words): its program, or the script that it starts with bash, sh or python. A
    shell that reads a Python file runs its words, so the ending has to fit."""
    path, *words = args
    name, rest = base_name(path), words
    python = re.fullmatch(r"python(?:3(?:\.\d+)?)?", name)
    while python and rest and rest[0] in ("-I", "-B", "-u", "-E", "-s", "-S"):
        rest = rest[1:]
    if (python or name in ("bash", "sh")) and rest and rest[0].endswith(".py" if python else ".sh"):
        path, *words = rest
    return path, words


def called(args):
    """What a message calls a command with these words: what it runs and nothing else, since the rest may hold a
    secret."""
    name = base_name(program(args)[0])
    if name == "git":
        sub = GitCall(args).sub
        return "git " + sub if re.fullmatch("[a-z][a-z-]{1,20}", sub) else "a git command"
    return name if re.fullmatch(r"\[|[\w.+-]{1,40}", name) else "a program that only the shell will know"


def native(path):
    """PATH as Python can open it. On Windows Git Bash has names of its own: /c/w is C:/w and /tmp the folder for
    temporary files. Where its other folders are, such as /usr, only the shell will know."""
    if PATHS is posixpath or not path or UNKNOWN in path:
        return path
    path = path.replace("\\", "/")
    if path[:5] in ("/tmp", "/tmp/"):
        import tempfile
        path = tempfile.gettempdir().replace("\\", "/") + path[4:]
    drive = _DRIVE.match(path)
    if drive:
        return (drive[1] or drive[2]).upper() + ":/" + path[drive.end():].lstrip("/")
    return UNKNOWN if path[:1] == "/" and path[:2] != "//" else path


def join_folder(folder, path):
    """PATH as seen from FOLDER, or None when only the shell will know it."""
    path = native(path)
    if path is None or UNKNOWN in path or folder is None and not PATHS.isabs(path):
        return None
    if PATHS is posixpath:
        return "/" + posixpath.normpath(posixpath.join(folder or "/", path)).lstrip("/")
    return PATHS.normpath(PATHS.join(folder or "", path)).replace("\\", "/")


def _data(name, args):
    """Which words of a command are only data: (their indexes, whether what it reads is data, the files it writes)."""
    everything = set(range(1, len(args)))
    if name == "echo" or name == "printf" and args[1:2] and args[1][:2] != "-v":
        return everything, False, []
    if name in ("cat", "tee"):
        return set(), True, [a for a in args[1:] if name == "tee" and a[:1] != "-"]
    if name in ("grep", "egrep", "fgrep", "zgrep", "rg", "ag"):
        return (set() if any(a.startswith("--pre") for a in args) else everything), True, []
    if name == "git":
        call = GitCall(args)
        first = len(args) - len(call.rest)
        if call.sub in GIT_READS:
            runs = any(a.startswith(GIT_RUNS) for a in call.rest)
            return set() if runs else set(range(first, len(args))), False, []
        if call.sub in ("commit", "tag", "notes", "merge", "stash", "revert", "cherry-pick"):
            texts, reads = _texts(args, first, "m", ("--message",), "aesvqnp", "F", ("--file",))
            return texts, reads, []
    if name == "gh" and len(args) > 2:
        if args[1] == "api":
            return _texts(args, 2, "fF", ("--field", "--raw-field"), "i", "", ("--input",)) + ([],)
        if args[1] in ("pr", "issue", "release", "gist", "discussion", "label", "project", "repo"):
            short = "btnd" + ("c" if args[2] in ("close", "reopen") else "")
            return _texts(args, 3, short, ("--body", "--title", "--notes", "--description", "--comment", "--subject"),
                          "", "F", ("--body-file", "--notes-file")) + ([],)
    return set(), False, []


def _texts(args, i, short, long, flags, file_short, file_long):
    """The indexes of the values of the text options in ARGS[I:], and whether one of the file options reads stdin."""
    found, reads = set(), False
    while i < len(args):
        a = args[i]
        name, eq, value = a.partition("=")
        if a == "--":
            break
        if a.startswith("--"):
            if name in long or name in file_long:
                k = i if eq else i + 1
                if name in long:
                    found.add(k)
                else:
                    reads = reads or (value if eq else args[k] if k < len(args) else "") == "-"
                i = k
        elif a.startswith("-") and len(a) > 1:
            letters = a[1:].lstrip(flags) if flags else a[1:]
            if letters and letters[0] in short + file_short:
                k = i if letters[1:] else i + 1
                if letters[0] in short:
                    found.add(k)
                else:
                    reads = reads or (letters[1:] or (args[k] if k < len(args) else "")) == "-"
                i = k
        i += 1
    return {k for k in found if k < len(args)}, reads


class _Shared:
    """What all readers of one text share."""

    def __init__(self, env, is_dir, top, has_branch, alias, zsh, switches, last, strict, known, places, steps, bent):
        self.env, self.is_dir, self.top, self.has_branch, self.alias = env, is_dir, top, has_branch, alias
        self.zsh = zsh  # whether words are read as zsh reads them
        self.differs = False  # whether that would make a difference
        self.known, self.found = known, []
        self.places = places  # (text, position of a <<) -> where the body starts
        self.out, self.claims = [], []
        self.sets, self.outer = set(), []  # see Script
        self.values = {}       # name -> every text that the variable gets as a value, wherever that is
        self.counted = set()   # the variables that the shell calculates with
        self.bent = set(bent)  # those that may hold something else than what the text gives them
        self.numbers, self.links = set(), set()  # those of declare -i, and of declare -n: other names for a variable
        self.readonly = {}     # those that keep the value they have
        self.meanings = {}    # every meaning the text gives a name, wherever it does
        self.renamed = False  # whether a program of QUIET gets another meaning
        self.shown = False    # whether a function is exported to other shells
        self.traps = {}       # text -> state: what runs at the end, or at any time
        self.trapped = []     # the texts, each time that one is set
        self.sudden = set()   # those of them that may run before the end
        self.switches = switches  # whether a command in the text may switch the branch
        self.last = last  # whether the text uses $_
        self.steps = steps
        self.turns = self.calls = self.loud = self.size = self.loops = self.count = 0
        self.when, self.pipes = frozenset(), ()  # see Command
        self.trips = False  # whether the text switches set -e on
        self.switched = 0  # how often the text switches a branch
        self.racing = 0    # whether something else that runs now may switch the branch as well
        self.left = 0   # how often something may have left a shell, a function or a loop, or read a file
        self.stops = 0    # how often set -e may have ended a shell
        self.lenient = 0  # whether set -e does not count: in a condition, before && or ||, after !
        self.strict = strict  # whether a shell in the text may refuse variables that are not set
        self.unset = 0  # how often the text uses a variable that it does not set
        self.calling = []  # the functions that are being read, each one called by the one before
        self.frames = [_Frame("shell")]
        self.sure = True
        self.quiet = _Flag(True)  # every program in the text is in QUIET

    def number(self):
        self.count += 1
        return self.count

    def step(self):
        self.steps += 1
        if self.steps > MAX_STEPS:
            raise _Stop

    def later(self):
        """Room for a text that stands further down than the command that reads it: a here-document, a redirect after
        a group. The whole text is read again until each one was known in time. Returns its number and the text."""
        k = len(self.found)
        self.found.append(None)
        return k, self.known[k] if k < len(self.known) else None

    def define(self, st, name, *meanings):
        self.renamed = self.renamed or name in QUIET
        self.meanings = _meanings(self.meanings, {name: meanings})
        return st.stands(name, *meanings)

    def mark(self):
        return len(self.out), len(self.claims), len(self.found)

    def back_to(self, mark):
        """Forgets the commands since MARK."""
        del self.out[mark[0]:], self.claims[mark[1]:]

    def enter(self, kind):
        self.frames.append(_Frame(kind))
        return self.frames[-1]

    def leave(self, kind, st, count=1, again=False):
        """ST goes on after the loop, function or shell it is in (AGAIN: with the loop's next turn), not here.
        False when there is none."""
        found = None
        self.left += 1
        for frame in reversed(self.frames):
            if frame.kind == kind:
                found, count = frame, count - 1
                if not count:
                    break
            elif frame.kind == "shell" or kind == "loop":
                break
        if found is None:
            return False
        if again:
            found.again = _join(found.again, st)
            found.skip = found.skip or self.number()
        else:
            found.after = _join(found.after, st)
            found.gate = found.gate or self.number()
        return True

    def sums(self, names):
        """What the shell calculates with when it does with the variables NAMES: a _sum for each value of them and of
        the variables in it. x='a[$(date)]'; y=x; ((y)) runs date."""
        todo, done, out = list(names), set(), []
        while todo:
            name = todo.pop()
            if name not in done:
                done.add(name)
                self.step()
                found = [_sum(text) for text in self.values.get(name, ())]
                out += found
                todo += [other for _, others, _ in found for other in others]
        return out

    def may_stop(self):
        """An error may end the shell that the text is in: what follows in it may not run."""
        frame = next(f for f in reversed(self.frames) if f.kind == "shell")
        frame.gate = frame.gate or self.number()


class _Reader:
    def __init__(self, text, shared, depth, main=False, given=None):
        self.text, self.i, self.n = text, 0, len(text)
        self.shared, self.depth, self.main = shared, depth, main
        self.given = given  # the text that commands here read, when they have no input of their own
        self.flags = []   # what must hold for data at this point to go nowhere it could be run
        self.docs = []    # here-documents whose body starts after this line
        self.feed = None  # what the command before | prints
        self.refused = None  # the state after the last command when it is a group whose redirect fails
        self.side = {}    # what a substitution or ${X:=...} changes while the words are read
        if depth > MAX_DEPTH:
            raise _Stop

    # ---- small steps

    def at(self, s):
        return self.text.startswith(s, self.i, self.n)

    def reserved(self):
        m = _RESERVED.match(self.text, self.i, self.n)
        return m.group() if m else ""

    def expect(self, s):
        if not self.at(s):
            raise _Open
        self.i += len(s)

    def deeper(self, by):
        self.depth += by
        if self.depth > MAX_DEPTH:
            raise _Stop

    def space(self):
        m = _BLANK.match(self.text, self.i, self.n)
        if m:
            self.i = m.end()

    def comment(self):
        j = self.text.find("\n", self.i, self.n)
        j = self.n if j < 0 else j
        if self.main:
            self.shared.claims.append((self.i, j, (), ()))
        self.i = j

    def spot(self):
        return self.i, list(self.docs), self.shared.mark()

    def again(self, spot):
        """Goes back to SPOT to read the same text once more, in another state. What stands further down keeps its
        number, and what has been read of it is waiting again."""
        self.i, docs, mark = spot
        self.docs = list(docs)
        self.shared.back_to(mark)
        del self.shared.found[mark[2]:]

    def blank(self):
        """Skips to the next command or word: spaces, comments and new lines, with the here-documents after them."""
        while self.i < self.n:
            self.space()
            if self.at("#"):
                self.comment()
            elif self.at("\n"):
                self.i += 1
                if self.docs:
                    self.bodies()
            else:
                return

    # ---- words

    def word(self, st, whole=False):
        """Reads one word. WHOLE: it is not split (an assignment, a here-string)."""
        self.shared.step()
        t, w = self.text, _Word(self.i, whole=whole)
        while self.i < self.n:
            c = t[self.i]
            if c == "'":
                j = t.find("'", self.i + 1, self.n)
                if j < 0:
                    raise _Open
                w.quote()
                w.add(t[self.i + 1:j])
                self.i = j + 1
            elif c == '"':
                self.i += 1
                w.quote()
                self.quoted(st, w)
            elif c == "\\":
                if not self.at("\\\n"):
                    w.quote()
                    w.add(t[self.i + 1] if self.i + 1 < self.n else "\\")
                self.i = min(self.i + 2, self.n)
            elif c == "$":
                self.dollar(st, w, whole)
            elif c == "`":
                self.backticks(st, w, whole)
            elif c in "<>" and self.i + 1 < self.n and t[self.i + 1] == "(":
                self.process(st, w)
            elif c == "(" and self.i > w.start and t[self.i - 1] in "?*+@!":
                self.pattern(w)
            elif c in " \t\r\n;&|<>()":
                break
            else:
                m = _PLAIN.match(t, self.i, self.n)
                piece = m.group() if m else c
                if UNKNOWN in piece:  # of a text that the shell puts together: eval "git add $FILES"
                    w.fields[-1][2] = True
                if "~" in piece:
                    if c == "~" and self.i == w.start:
                        home = self.shared.env.get("HOME") if piece[1:2] in ("", "/") else None
                        piece = (home or UNKNOWN) + _TILDE.sub("", piece, 1)
                        w.bare = False
                    if whole or _ASSIGN.match(t, w.start):
                        piece = _TILDE_LATER.sub(UNKNOWN, piece)
                elif c == "{":
                    w.brace = w.brace or 1
                elif c == "}":
                    w.brace = 3 if w.brace == 2 else w.brace
                elif c in "*?[":
                    w.glob = True
                if w.brace == 1 and ("," in piece or ".." in piece):
                    w.brace = 2
                w.add(piece)
                self.i += len(m.group()) if m else 1
        w.end = self.i
        return w

    def pattern(self, w):
        """Reads the rest of an extended pattern: @(a|b)."""
        level, start = 0, self.i
        while self.i < self.n:
            c = self.text[self.i]
            level += {"(": 1, ")": -1}.get(c, 0)
            self.i += 1
            if not level:
                if self.text[start - 1] in "*?" and _QUALIFIER.match(self.text, start, self.i):
                    self.shared.sure = False
                w.glob, w.bare, pieces = True, False, w.fields[-1][0]
                pieces[-1] = pieces[-1][:-1] + "*"
                return None
        raise _Open

    def quoted(self, st, w, body=False):
        """Reads the rest of a double-quoted text, or the BODY of a here-document up to self.n."""
        t = self.text
        while self.i < self.n:
            m = _IN_QUOTES.match(t, self.i, self.n)
            if m:
                w.add(m.group())
                self.i = m.end()
                continue
            c = t[self.i]
            if c == '"':
                self.i += 1
                if not body:
                    return
                w.add(c)
            elif c == "\\":
                nxt = t[self.i + 1] if self.i + 1 < self.n else ""
                w.add("" if nxt == "\n" else nxt if nxt and nxt in ("$`\\" if body else "$`\\\"") else "\\" + nxt)
                self.i = min(self.i + 2, self.n)
            elif c == "$":
                self.dollar(st, w, True)
            else:
                self.backticks(st, w, True)
        if not body:
            raise _Open

    def dollar(self, st, w, quoted):
        """Reads what starts with $ and adds its value."""
        t, i = self.text, self.i
        c = t[i + 1] if i + 1 < self.n else ""
        value, joined, many, printed = None, False, False, False
        if c == "(":
            if self.at("$((") and self.arithmetic(st, w, i + 3, "))"):
                quoted = True  # a number is one word
            else:
                self.i, printed = i + 2, True
                value = self.substitution(st, w, i)
        elif c == "[":
            if not self.arithmetic(st, w, i + 2, "]"):
                raise _Open
            quoted = True
        elif c == "{":
            self.i = i + 2
            value, joined, quoted = self.braced(st, w, quoted)
            many = "@" in t[i:self.i]
        elif c == "'" and not (quoted and not w.whole):
            m = _ANSI.match(t, i + 2, self.n)
            if not m:
                raise _Open
            w.quote()
            self.i = m.end()
            return w.add(_ansi(m.group(1)))
        elif c == '"' and not (quoted and not w.whole):
            self.i += 1
            return None
        else:
            m = _NAME.match(t, i + 1, self.n) or _SPECIAL.match(t, i + 1, self.n)
            if not m:
                self.i += 1
                return w.add("$")
            self.i, name, index = m.end(), m.group(), ""
            w.names.append(name)
            if m.re is _NAME and self.at("["):  # $a[1]
                self.shared.differs = True
                index = self.subscript(st, w) if self.shared.zsh else ""
            value, many = self.value(st, name, index), name == "@"
            joined = name == "*" or isinstance(value, tuple) and not many
        self.shared.size += len(value) if isinstance(value, str) else sum(map(len, value or ()))
        if self.shared.size > MAX_TEXT:
            raise _Stop
        return self.fill(st, w, value, quoted, joined, many, printed)

    def fill(self, st, w, value, quoted, joined=False, many=False, printed=False):
        """Adds VALUE to a word. Without quotes bash splits it and turns its patterns into file names. zsh only splits
        what a substitution PRINTED. MANY: it is a list, such as "$@"."""
        ifs = _text(st.vars["IFS"]) if "IFS" in st.vars else None
        words = value if isinstance(value, tuple) else (UNKNOWN if value is None else value,)
        patterns = any(_PATTERN.search(word) for word in words)
        if not quoted and not w.whole and (patterns or not printed and any(
                c in word for word in words for c in (" \t\n" if ifs is None else ifs))):
            self.shared.differs = True
        loose = any(UNKNOWN in word for word in words) if many or not quoted else False
        if not quoted and self.shared.zsh and not printed:
            value, quoted, joined, patterns = tuple(word for word in words if word), True, False, False
        first = len(w.fields) - 1
        w.put(value, quoted, joined, ifs)
        for field in w.fields[first:] if loose or patterns and not quoted else ():
            field[2] = True

    def value(self, st, name, index=""):
        """What a variable holds: a text, several words, or None when nothing in the text or the environment says."""
        if name in ("@", "*"):
            return st.vars.get("@")
        if name.isdigit():
            given, k = st.vars.get("@"), int(name[:6])
            self.shared.unset += k > len(given or ())
            if not k or not isinstance(given, tuple) or any(UNKNOWN in word for word in given[:k]):
                return None  # a word that nobody knows may be more than one
            return given[k - 1] if k <= len(given) else ""
        if name in self.shared.bent:
            return UNKNOWN
        value, zsh = st.vars.get(name), self.shared.zsh
        if name == "_":  # the last word of the command before
            return value if isinstance(value, str) else UNKNOWN
        if value is None and name in ("PWD", "OLDPWD"):
            places = st.folders if name == "PWD" else st.before
            return places[0] if len(places) == 1 and places[0] else UNKNOWN
        if value is None:
            value = self.shared.env.get(name)
            self.shared.unset += value is None
        listed = isinstance(value, tuple)
        if value is None or not index:
            self.shared.differs = self.shared.differs or listed and len(value) != 1
            return (value[0] if value else "") if listed and not zsh else value
        words = value if listed else (value,)
        if index in ("[@]", "[*]"):
            return words
        self.shared.differs = True  # bash counts from 0, zsh from 1. There a plain text is a list of letters
        if _POSITION.fullmatch(index[1:-1]) and UNKNOWN not in "".join(words):
            k, words = int(index[1:-1]) - zsh, tuple(value) if zsh else words
            return words[k] if 0 <= k < len(words) else ""
        return UNKNOWN

    def braced(self, st, w, quoted):
        """Reads ${...} from after its {. Returns (value, whether its words are joined, whether it stays one word)."""
        if self.i < self.n and self.text[self.i] in " \t\r\n|{":  # ${ list; }: bash 5.3 and zsh 5.10 run the list
            self.shared.sure = False
        m, first = _PARAMETER.match(self.text, self.i, self.n), len(w.names)
        if not m or m.group() in ("#", "!") and not self.text.startswith("}", m.end(), self.n):
            text = self.until_brace(st, w, quoted)[0]
            if text[:1] == "!" and not _KEYS.fullmatch(text):  # ${!x}: the value of x is the name of a variable
                self.counts(text[1:], w.names[first:])
            elif text[:1] == "#" and "[" in text:
                self.counts(text[text.index("["):], w.names[first:])
            elif _EXPANDS.match(text):
                self.shared.sure = False
            return UNKNOWN, False, quoted
        name, self.i = m.group(), m.end()
        w.names.append(name)
        first, index = len(w.names), self.subscript(st, w) if self.at("[") else ""
        value = self.value(st, name, index)
        joined = "*" in (name, index[1:-1]) or isinstance(value, tuple) and "@" not in (name, index[1:-1])
        if self.at("}"):
            self.i += 1
            return value, joined, quoted
        op = _DEFAULT.match(self.text, self.i, self.n)
        if not op:
            text = self.until_brace(st, w, quoted)[0]
            if text.startswith("::="):  # zsh: always gives it that value
                self.shared.sets.add((name, UNKNOWN))
                self.gives(name, text[3:], w.names[first:])
                self.side["vars"] = {**self.side.get("vars", {}), name: UNKNOWN}
            elif text[:1] == ":":  # ${x:FROM:LENGTH}
                self.counts(text, w.names[first:])
            elif text == "@P":  # expanded like a prompt
                self.shared.sure = False
            return UNKNOWN, joined, quoted
        self.i = op.end()
        other, whole, spaced = self.until_brace(st, w, quoted)
        other = UNKNOWN if whole and spaced else other
        missing = value is None or op.group()[0] == ":" and not value
        kind = op.group()[-1]
        if kind in "-=" and missing:
            if kind == "=":
                self.shared.sets.add((name, other))
                self.side["vars"] = {**self.side.get("vars", {}), name: self.gives(name, other, w.names[first:])}
            return other, False, quoted or whole
        if kind == "+":
            unsure = isinstance(value, str) and UNKNOWN in value
            return ("" if missing else UNKNOWN if unsure else other), False, quoted or whole
        if kind == "?":
            self.shared.may_stop()
        return value, joined, quoted

    def until_brace(self, st, w, quoted):
        """Reads up to the } of a ${...}. Returns the text, and whether there are quotes and blanks without them."""
        t, inner, marks, spaced = self.text, _Word(self.i, w, whole=True), False, False
        while self.i < self.n:
            c = t[self.i]
            if c == "}":
                self.i += 1
                return "".join(inner.values(t)), marks, spaced
            if c == '"':
                self.i += 1
                marks = True
                self.quoted(st, inner)
            elif c == "'" and not quoted:
                j = t.find("'", self.i + 1, self.n)
                if j < 0:
                    raise _Open
                marks = True
                inner.add(t[self.i + 1:j])
                self.i = j + 1
            elif c == "\\":
                inner.add(t[self.i + 1:self.i + 2])
                self.i += 2
            elif c == "$":
                self.dollar(st, inner, True)
            elif c == "`":
                self.backticks(st, inner, True)
            else:
                m = _IN_BRACES.match(t, self.i, self.n)
                piece = m.group() if m else c
                spaced = spaced or not quoted and any(x.isspace() for x in piece)
                inner.add(piece)
                self.i += len(piece)
        raise _Open

    def arithmetic(self, st, w, start, close):
        """Reads the rest of $((...)), ((...)) or $[...] from START. False, with nothing read, when a ) comes that
        does not fit: then $(( opens a substitution with a group in it."""
        self.shared.step()
        out, claims, inner = self.shared.out, self.shared.claims, _Word(start, w)
        before, level, first = (self.i, len(out), len(claims)), 0, len(w.names)
        self.i = start
        while self.i < self.n:
            c = self.text[self.i]
            if c == "$":
                self.dollar(st, inner, True)
                continue
            if c == "`":
                self.backticks(st, inner, True)
                continue
            if c in "([":
                level += 1
            elif c in ")]":
                if not level:
                    if self.at(close):
                        self.counts(" ".join(inner.values(self.text)), w.names[first:])
                        self.i += len(close)
                        return True
                    self.i = before[0]
                    del out[before[1]:], claims[before[2]:]
                    return False
                level -= 1
            self.term(inner)
        raise _Open

    def term(self, w):
        """Adds the next characters of a sum as they stand there."""
        m = _TERM.match(self.text, self.i, self.n)
        end = m.end() if m else min(self.i + (2 if self.at("\\") else 1), self.n)
        w.add(self.text[self.i:end])
        self.i = end

    def subscript(self, st, w):
        """Reads the [...] behind the name of a variable. The shell calculates with it. Returns it."""
        t, inner, level, first = self.text, _Word(self.i, w), 0, len(w.names)
        self.i += 1
        while self.i < self.n:
            c = t[self.i]
            if c == "$":
                self.dollar(st, inner, True)
            elif c == "`":
                self.backticks(st, inner, True)
            elif c == '"':
                self.i += 1
                self.quoted(st, inner)
            elif c == "'":
                j = t.find("'", self.i + 1, self.n)
                if j < 0:
                    break
                inner.add(t[self.i + 1:j])
                self.i = j + 1
            elif c == "]" and not level:
                self.i += 1
                text = " ".join(inner.values(t))
                if text not in ("@", "*"):
                    self.counts(text, w.names[first:])
                return f"[{text}]"
            else:
                level += {"[": 1, "]": -1}.get(c, 0)
                self.term(inner)
        raise _Open

    # ---- values

    def counts(self, text, names=()):
        """The shell calculates with TEXT: it runs a command that comes out of it, and may give variables a value.
        NAMES: the variables in the unknown pieces of TEXT."""
        shared, sums = self.shared, [_sum(text)]
        names = (*sums[0][1], *(names if UNKNOWN in text else ()))
        shared.counted.update(names)
        sums += shared.sums(names)
        shared.sure = shared.sure and not any(runs for runs, _, _ in sums)
        new = {name for _, _, given in sums for name in given}
        if new:
            shared.sets.update((name, UNKNOWN) for name in new)
            self.side["vars"] = {**self.side.get("vars", {}), **dict.fromkeys(new - {UNKNOWN}, UNKNOWN)}

    def gives(self, name, value, names=()):
        """The text gives the variable NAME this VALUE. NAMES: the variables in the unknown pieces of VALUE. Returns
        what is known of the variable then."""
        shared, texts = self.shared, value if isinstance(value, tuple) else (value,)
        known = shared.values.setdefault(name, set())
        known.update(texts)
        if any(UNKNOWN in text for text in texts):
            known.add(" ".join(names))
        if shared.readonly.get(name, value) != value:
            shared.bent.add(name)
        for text in texts if name in shared.numbers else ():
            self.counts(text, names)
        for text in texts if name in shared.links else ():
            self.place(text, names)
            shared.bent.update(_NAME.findall(text))
        if (_CALLED.fullmatch(name) or name == "PROMPT_COMMAND" and any(texts)
                or _PROMPTS.fullmatch(name) and any(map(_RUNS.search, texts))
                or name in _TABLES and isinstance(value, tuple)):
            shared.sure = False
        return UNKNOWN if name in shared.bent else _plain(value)

    def place(self, word, names):
        """A command takes WORD for the name of a variable: the shell calculates with the index in it. Returns what
        _PLACE finds in it."""
        m = _PLACE.match(word)
        if m and m.group(2):
            self.counts(m.group(2), names)
            self.shared.sure = self.shared.sure and m.group(1) not in _TABLES
        elif not m and UNKNOWN in word:
            self.counts(word, names)
        return m

    def naming(self, st, name, args, io):
        """What a command of _NAMING does with the words that it takes for the names of variables."""
        shared, words, given = self.shared, _stored(name, args), None
        if name == "let":
            for word in words:
                self.counts(word, io.names)
            return
        if name in ("test", "["):
            words = [b for a, b in zip(words, words[1:]) if a in ("-v", "-R")]
        elif name == "printf":
            i, got = options(args, frozenset(("-v",)))
            words, given = [v for o, v in got if o == "-v"], (_ansi("".join(args[i:])), " ".join(args[i:]))
            if _SO_FAR.search("".join(args[i:i + 1])):
                self.counts(" ".join(word + "=0" for word in args[i + 1:] if _PLACE.fullmatch(word)), io.names)
        elif name in ("read", "mapfile", "readarray"):
            words, given = words + [_ALSO[name]], io.stdin or ""
        letters = set(_LETTERS.get(name, ""))
        if name in _DECLARES and name != "export":
            letters.update(*(a for a in words if a[:1] in ("-", "+")))
        for word in words:
            m = self.place(word, io.names)
            if not m:
                continue
            variable, value = m.group(1), given
            if "i" in letters:
                shared.numbers.add(variable)
            if "n" in letters:
                shared.links.add(variable)
            if letters & set("cilnuEFLRTZ"):  # it does not store the text as it stands there
                shared.bent.add(variable)
            if name in _DECLARES and m.group(3) is not None:
                value = io.lists.get(variable, word[m.end():])
                if value[:1] == "(" and _RUNS.search(value):  # declare -a 'x=($(date))'
                    shared.sure = False
            old = st.vars.get(variable)
            if value is not None:
                self.gives(variable, value, io.names)
                if m.group(3) and isinstance(old, str) and isinstance(value, str):
                    self.gives(variable, old + value)
            if "r" in letters and (name == "readonly" or st.locals is None or "g" in letters):
                shared.readonly.setdefault(variable, old if value is None else value)

    def substitution(self, st, w, start):
        """Reads $(...) from after its (. Returns what it prints, when the text shows that."""
        return self.captured(st, w, start, self, ")")

    def backticks(self, st, w, quoted):
        m = _BACKTICKS.match(self.text, self.i + 1, self.n)
        if not m:
            raise _Open
        body = re.sub(r"\\([`$\\\"])" if quoted else r"\\([`$\\])", r"\1", m.group(1))
        start, self.i = self.i, m.end()
        value = self.captured(st, w, start, _Reader(body, self.shared, self.depth + 1), "")
        self.fill(st, w, value, quoted, printed=True)

    def process(self, st, w):
        """Reads <(...) or >(...): the word is a file name only the shell will know."""
        def reading(job):
            w.prints = self.captured(job, w, start, self, ")")
            return (self.changed(job, self.side),) * 2

        start = self.i
        self.i += 2
        self.often(self.beside if self.shared.switches else lambda s, read: read(s), st, reading)
        w.bare = False
        w.add(UNKNOWN)

    def captured(self, st, w, start, reader, close):
        flag, mark, side, docs = _Flag(False), len(self.shared.out), self.side, reader.docs
        level, left, unset = self.shared.when, self.shared.left, self.shared.unset
        reader.flags.append(flag)
        reader.deeper(1)
        reader.docs = []
        ok, fail = self.own_shell(st, lambda s: reader.list(s, close), st.but(errexit=False))
        if close:
            reader.expect(close)
            if reader.docs:
                self.shared.sure = False  # bash 5.2 takes the lines behind the ) for their bodies
        reader.docs = docs
        reader.deeper(-1)
        reader.flags.pop()
        w.holes.append((start, self.i))
        w.flags.append(flag)
        after = _join(ok, fail) or st
        self.side = side if after.branches is st.branches else {**side, "branches": after.branches}
        text = self.printed(mark, level) if self.shared.left == left else None
        if self.shared.strict and self.shared.unset != unset:
            text = None  # with set -u a command does not run when a variable in it is not set
        for c in self.shared.out[mark:]:
            c.hushed = True
        return None if text is None else text.rstrip("\n")

    def printed(self, mark, level=None):
        """What the commands read since MARK print, or None when the text does not show it. LEVEL (of Command.when):
        only when each of them surely runs once. Without it a line too many does no harm: a shell reads them."""
        texts = []
        for c in self.shared.out[mark:]:
            text = self.output(c)
            if text is None or level is not None and text and c.when != level:
                if level is not None:
                    return None
                text = UNKNOWN if text is None else text
            texts.append(text + "\n" if level is None and text[-1:] not in ("", "\n") else text)
        return "".join(texts) if level is not None or any(t.strip(UNKNOWN + "\n") for t in texts) else None

    def output(self, c):
        """What one command prints, or None when the text does not show it."""
        name, words = base_name(c.args[0]), c.args[1:]
        if c.hushed or name in SILENT or name == "cd" and words and words[0][:1] != "-":
            return ""
        if c.hushed is None or c.open:
            return None
        if name == "echo":
            escapes = False
            while words and re.fullmatch(r"-[neE]+", words[0]):
                escapes = escapes or "e" in words[0]
                words = words[1:]
            return (_ansi(" ".join(words)) if escapes else " ".join(words)) + "\n"
        if name == "printf" and words and words[0][:1] != "-":
            if "%" not in words[0]:
                return _ansi(words[0])
            if words[0] in ("%s", "%s\\n", "%s\n", "%b", "%b\\n"):
                end = "" if words[0] in ("%s", "%b") else "\n"
                return "".join(word + end for word in words[1:] or [""])
            return None
        if name in ("cat", "tee") and (name == "tee" or words in ([], ["-"])):
            return c.stdin
        if name == "pwd" and len(c.folders) == 1 and c.folders[0]:
            return c.folders[0] + "\n"
        if name == "which" and len(words) == 1 or len(words) == 2 and (name, words[0]) in _FINDS:
            return words[-1] + "\n" if "/" in words[-1] else f"{UNKNOWN}/{words[-1]}\n"  # the path of a program
        if name == "git":
            call = GitCall(c.args)
            folder = c.folders[0] if len(c.folders) == 1 else None
            for path in call.folders:
                folder = join_folder(folder, path)
            if call.git_dir or call.work_tree or "GIT_DIR" in c.env:
                return None
            words = [call.sub] + call.rest
            if words in (["branch", "--show-current"], ["rev-parse", "--abbrev-ref", "HEAD"],
                         ["symbolic-ref", "--short", "HEAD"], ["symbolic-ref", "--short", "-q", "HEAD"],
                         ["symbolic-ref", "-q", "--short", "HEAD"]):
                return c.branches[0] + "\n" if len(c.branches) == 1 else None
            if words == ["rev-parse", "--show-toplevel"] and folder and self.shared.top(folder):
                return self.shared.top(folder) + "\n"
        return None

    # ---- here-documents

    def document(self, st, io, tabs):
        """Reads the word after <<. The body follows at the end of the line."""
        self.space()
        d, start, w = _Doc(), self.i, []
        d.quoted = False
        while self.i < self.n and self.text[self.i] not in " \t\r\n;&|<>()":
            c = self.text[self.i]
            if c in "'\"":
                j = self.text.find(c, self.i + 1, self.n)
                if j < 0:
                    raise _Open
                w.append(self.text[self.i + 1:j])
                self.i, d.quoted = j + 1, True
            elif c == "\\":
                w.append(self.text[self.i + 1:self.i + 2])
                self.i, d.quoted = min(self.i + 2, self.n), True
            else:
                w.append(c)
                self.i += 1
        if self.i == start:
            self.shared.sure = False
            return
        d.at, d.end, d.tabs, d.state, d.flags = start, "".join(w), tabs, st, None
        d.number, io.stdin = self.shared.later()
        io.docs.append(d)
        self.docs.append(d)

    def bodies(self):
        """Reads the bodies of the here-documents whose line has just ended."""
        docs, self.docs, t = self.docs, [], self.text
        for d in docs:  # the turns of a loop share the body, and so do the calls of a function
            start = end = self.shared.places.setdefault((t, d.at), self.i)
            while True:
                if end >= self.n:
                    self.shared.sure = False  # the end word never comes
                    after = self.n
                    break
                j = t.find("\n", end, self.n)
                j = self.n if j < 0 else j
                line = t[end:j]
                if (line.lstrip("\t") if d.tabs else line) == d.end:
                    after = min(j + 1, self.n)
                    break
                end = j + 1
            end = min(end, self.n)
            w = _Word(start, whole=True)
            if d.quoted:
                w.add(t[start:end])
            else:
                limit, side, mark, self.i, self.n = self.n, self.side, len(self.shared.out), start, end
                self.side = {}
                self.quoted(d.state, w, body=True)
                self.shared.bent.update(self.side.get("vars", ()))  # it stands behind what may use them already
                self.n, self.side = limit, side
                for c in self.shared.out[mark:]:
                    c.order = 0  # it runs before the command that reads the text
            if d.flags is not None and self.main:
                self.shared.claims.append((start, end, w.holes, d.flags))
                for f in w.flags:
                    f.ok, f.needs = True, d.flags
            self.i = after
            text = "".join(w.values(t))
            self.shared.found[d.number] = re.sub(r"(?m)^\t+", "", text) if d.tabs else text

    def behind(self):
        """Reads the here-documents of a function that stand behind it in the text."""
        docs, self.docs, self.n = self.docs, [], len(self.text)
        self.read_again(docs)

    def read_again(self, docs):
        """Reads the bodies of these here-documents where they stand."""
        for d in docs:
            self.i = self.shared.places.get((self.text, d.at))
            if self.i is not None:  # else the next reading of the whole text knows it
                self.docs = [d]
                self.bodies()

    def redirect(self, m, st, io):
        fd, op = m.group(1) or "", m.group(2) or m.group()
        self.i = m.end()
        if fd[:1] == "{":
            self.shared.sets.add((fd[1:-1], UNKNOWN))
            self.shared.bent.add(fd[1:-1])
        if op in ("<<", "<<-"):
            return self.document(st, io, op == "<<-")
        self.space()
        w = self.word(st, whole=True)
        if w.end == w.start:
            self.shared.sure = False
            return None
        io.names += w.names
        value = "".join(w.values(self.text))
        if op == "<<<":
            io.stdin = value
        elif op == "<":
            io.stdin = w.prints
            io.needs(value)
        elif op != "<&" and not (op == ">&" and re.fullmatch(r"\d+-?|-", value)):
            io.writes.append(value)
            io.needs(value)
            io.hushed = io.hushed or fd in ("", "1")
        elif op == ">&" and fd in ("", "1") and value != "1":
            io.hushed = io.hushed or None
        return None

    # ---- lists of commands

    def list(self, st, close="", words=()):
        """Reads commands up to CLOSE or one of WORDS. Returns the state after the last one worked, and after it
        failed. None stands for a state that cannot be: after exit there is none."""
        ok = fail = st
        while True:
            self.blank()
            if self.i >= self.n:
                return ok, fail
            c = self.text[self.i]
            if c == ")" and close == ")" or close == ";;" and (self.at(";;") or self.at(";&")):
                return ok, fail
            if c in ";)&|":
                self.shared.sure = self.shared.sure and c == ";"
                self.i += 1
                continue
            if words and self.reserved() in words:
                return ok, fail
            st = _join(ok, fail) or st
            start, spot = self.i, self.spot()
            ok, fail, early = self.and_or(st)
            self.space()
            if self.at("&"):
                ok = fail = st
                if self.shared.switches:
                    self.again(spot)
                    after = self.beside(st, lambda job: self.own_shell(job, self.whole))
                    if after:
                        ok = fail = st.but(branches=_join(after, st).branches)
                    self.space()
                self.i += 1
                aside = {-self.shared.number()}
                for c in self.shared.out[spot[2][0]:]:
                    c.when |= aside
            elif st.errexit and not self.shared.lenient and ok is not None:
                self.shared.stops += 1
                self.shared.leave("shell", fail)
                ok, fail = _join(ok, early), None
            else:
                fail = _join(fail, early)
            if self.shared.strict or self.shared.trips:
                self.shared.may_stop()
            if self.at(";") and not self.at(";;") and not self.at(";&"):
                self.i += 1
            elif self.i < self.n and self.text[self.i] not in "\n;)#" and self.text[start:self.i][-1:] not in ("", "&"):
                self.shared.sure = False
            if self.i == start:
                self.shared.sure = False
                self.i += 1

    def beside(self, st, reading):
        """READING(state) reads commands that run while the text goes on. Each side may switch the branch at any time.
        Returns the state after them when they do."""
        job, count = st.but(branches=st.lost().branches), self.shared.switched
        self.shared.racing += 1
        after = _join(*reading(job))
        if self.shared.switched != count:
            return after or job  # nobody knows when it is over, so the text stays unsure of the branch
        self.shared.racing -= 1
        return None

    def whole(self, st):
        """Reads commands joined by && and ||. Returns twice the state they may end in."""
        ok, fail, early = self.and_or(st)
        return (_join(_join(ok, fail), early),) * 2

    def and_or(self, st):
        """Reads commands joined by && and ||. The third state is the one after an earlier step failed."""
        early, before, number = None, None, 0
        ok, fail = self.part(st)
        while True:
            if not (self.at("&&") or self.at("||")):
                return ok, fail, early
            both = self.at("&&")
            self.i += 2
            self.blank()
            if both and ok and fail is None and early is None:  # nothing before it can fail, like cd to a folder
                ok, fail = self.part(ok)
                continue
            if both is not before:  # in a && b && c, b ran when c does. In a && b || c it may not have
                before, number = both, self.shared.number()
            if both:
                early = _join(early, fail)
                ok, fail = self.under(number, self.part, ok or st)
            else:
                fail = _join(fail, early)
                early = None
                ok2, fail = self.under(number, self.part, fail or st)
                ok = _join(ok, ok2)

    def part(self, st):
        """Reads one pipeline of a list. set -e does not count in it when && or || follows."""
        spot, stops = self.spot(), self.shared.stops
        ok, fail = self.pipeline(st)
        self.space()
        if self.shared.stops != stops and (self.at("&&") or self.at("||")):
            self.again(spot)
            ok, fail = self.leniently(self.pipeline, st)
            self.space()
        return ok, fail

    def under(self, number, reading, *args):
        """READING(*args) reads commands under one more condition: see Command.when."""
        before = self.shared.when
        self.shared.when = before | {number}
        try:
            return reading(*args)
        finally:
            self.shared.when = before

    def perhaps(self, reading, *args):
        """READING(*args) reads commands that may not run."""
        return self.under(self.shared.number(), reading, *args)

    def often(self, reading, *args):
        """READING(*args) reads commands that run nobody knows how often, or when."""
        return self.under(-self.shared.number(), reading, *args)

    @staticmethod
    def once(reading, *args):
        return reading(*args)

    def leniently(self, reading, st, level=1):
        """READING(st) reads commands where set -e does not count, also when they switch it on themselves. LEVEL 0: a
        new shell, where it counts again."""
        before, self.shared.lenient = self.shared.lenient, level
        try:
            return reading(st)
        finally:
            self.shared.lenient = before

    def condition(self, st, word):
        """Reads the commands of an if, while or until up to WORD (then, do)."""
        return self.leniently(lambda s: self.list(s, words=(word,)), st)

    def pipeline(self, st):
        negated = False
        while self.reserved() in ("!", "time"):
            negated = negated != (self.reserved() == "!")
            self.i += len(self.reserved())
            self.space()
            m = re.compile(r"-p(?=\s)").match(self.text, self.i, self.n)
            if m:
                self.i = m.end()
                self.space()
        spot, left = self.spot(), self.shared.left
        ok, fail, counts = self.parts(st, negated)
        if len(counts) > 1 and (any(counts) or self.shared.left != left):
            self.again(spot)
            ok, fail, counts = self.parts(st, negated, counts, ok.branches)
        return (fail, _join(ok, self.refused)) if negated else (ok, fail)

    def parts(self, st, negated, counts=None, after=None):
        """Reads the commands of one pipeline. Returns the two states after it, and how often each command switches
        the branch. The second time these COUNTS are given, with the branches AFTER the first time: now it is known
        that each command has a shell of its own, and what the others may do while it runs."""
        def part(reading):
            self.shared.pipes = outer + ((number, len(found)),)
            others = sum(counts) - counts[len(found)] if counts else 0
            count, once = self.shared.switched, others == 1 and not counts[len(found)]
            seen = st.but(branches=after if once else st.lost().branches) if others else st
            self.shared.racing += others > 0 and not once
            ok, fail = self.framed(seen, reading) if counts else reading(seen)
            self.shared.racing -= others > 0 and not once
            found.append(self.shared.switched - count)
            end = _join(ok, fail)
            if end and end.branches is not seen.branches:
                ends.append(end)
            return ok, fail

        found, ends, flags, mark = [], [], [_Flag(True)], len(self.shared.out)
        outer, number, traps = self.shared.pipes, self.shared.number(), len(self.shared.trapped)
        self.flags.append(flags[0])
        ok, fail = part(lambda s: self.leniently(self.command, s) if negated else self.command(s))
        self.flags.pop()
        self.space()
        while self.at("|") and not self.at("||"):
            self.i += 2 if self.at("|&") else 1
            self.blank()
            self.feed, loud = self.printed(mark), self.shared.loud
            for c in self.shared.out[mark:]:
                c.hushed = c.hushed or PIPED
            mark = len(self.shared.out)
            flags.append(_Flag(True))
            self.flags.append(flags[-1])
            last = _join(*part(self.command)) or st
            self.feed = None
            self.flags.pop()
            if self.shared.loud > loud:
                for f in flags[:-1]:
                    f.ok = False
            # each part has a shell of its own; only zsh keeps what the last one sets
            ok = fail = _join(st, last).but(branches=st.branches, errexit=st.errexit)
            for end in ends:
                ok = fail = ok.but(branches=_join(ok, end).branches)
            self.space()
        if len(found) > 1:  # each shell ends before the text does
            self.shared.sudden.update(self.shared.trapped[traps:])
        self.shared.pipes = outer
        return ok, fail, found

    def command(self, st):
        """Reads one command: a simple one, a group, a loop, a test or a function."""
        word, self.refused = self.reserved(), None
        if word in ("", "time") and not self.at("("):
            return self.simple(st)
        self.shared.step()
        self.deeper(1)
        flag, mark = _Flag(True), len(self.shared.out)
        number, given = self.shared.later()
        given, feed, self.feed = self.given, self.feed if given is None else given, None
        inside = self.given = given if feed is None else feed
        self.flags.append(flag)
        result = self.compound(word, st)
        self.flags.pop()
        if feed is not None or not word or self.given is inside:  # else exec in it gave the shell another input
            self.given = given
        io, out, end, before = _IO(), self.shared.out, len(self.shared.out), self.side.get("vars", {})
        while True:
            self.space()
            m = _REDIRECT.match(self.text, self.i, self.n)
            if not m:
                break
            self.redirect(m, st, io)
        out[mark:] = out[end:] + out[mark:end]  # what stands in the redirects runs first
        self.shared.bent.update(k for k in self.side.get("vars", ()) if k not in before)
        self.shared.found[number] = io.stdin
        if io.writes:
            flag.needs = (self.shared.quiet,)
        self.write(mark, io, st)
        self.deeper(-1)
        self.refused = st if io.files else None  # "!" does not turn that result round
        return (result[0], _join(result[1], st)) if io.files else result

    def write(self, mark, io, st):
        """The commands read since MARK write to the files of IO too. Without a command here the shell itself does."""
        for c in self.shared.out[mark:] if io.writes or io.files or io.hushed is None else ():
            if c.writes is not io.writes:
                c.writes, c.hushed = c.writes if c.away else c.writes + io.writes, c.hushed or io.hushed
                c.files = c.files + io.files
        if io.writes and all(c.away for c in self.shared.out[mark:]):
            self.emit([":"], st, dict(st.exported), io)

    def changed(self, st, side):
        """ST after the words before it changed SIDE."""
        if "vars" in side:
            st = st.set(**side["vars"])
        return st.but(branches=side["branches"]) if "branches" in side else st

    def apart(self, st, reading, *args):
        """READING(state, *args) reads words outside a simple command. Returns its result and the state after it."""
        outer, self.side = self.side, {}
        result = reading(st, *args)
        side, self.side = self.side, outer
        return result, self.changed(st, side)

    def compound(self, word, st):
        if not word:  # (
            start, double = self.i, self.at("((")
            if double:
                found, after = self.apart(st, self.arithmetic, _Word(self.i), self.i + 2, "))")
                if found:
                    return after, after
            self.i += 1
            ok, fail = self.own_shell(st, lambda s: self.list(s, ")"))
            self.expect(")")
            if double and _DOCUMENT.search(self.text, start, self.i):  # bash takes the body for commands
                self.shared.sure = False
            return ok, fail
        self.i += len(word)
        if word == "{":
            result = self.list(st, words=("}",))
            self.expect("}")
            return result
        if word == "[[":
            return (self.apart(st, self.test)[1],) * 2
        if word == "if":
            return self.branch_if(st)
        if word in ("for", "select"):
            return self.loop_for(st, word)
        if word in ("while", "until"):
            return self.loop_while(st, word)
        if word == "case":
            return self.branch_case(st)
        if word == "function":
            self.space()
            m = re.compile(r"[^\s;&|<>()]+").match(self.text, self.i, self.n)
            if not m:
                raise _Open
            self.i = m.end()
            m2 = _FUNCTION.match(self.text, self.i, self.n)
            self.i = m2.end() if m2 else self.i
            return self.define(m.group(), st)
        self.shared.sure = False  # coproc, or a word that has no place here
        self.space()
        return self.command(st) if word == "coproc" and self.i < self.n else (st, st)

    def test(self, st):
        """Reads the rest of [[ ... ]]. The shell calculates with the words around -eq and the like."""
        words = []
        while not re.compile(r"\]\](?=[\s;&|<>()]|$)").match(self.text, self.i, self.n):
            if self.i >= self.n:
                raise _Open
            if self.text[self.i] in " \t\r\n;&|()<>" and not self.at("<(") and not self.at(">("):
                self.i += 1
            else:
                w = self.word(st, whole=True)
                words.append(("".join(w.values(self.text)), w.names))
        self.i += 2
        for (a, a_names), (b, b_names) in zip(words, words[1:]):
            if a in _COUNTING:
                self.counts(b, b_names)
            elif b in _COUNTING:
                self.counts(a, a_names)
            elif a in ("-v", "-R"):
                self.place(b, b_names)

    def own_shell(self, st, reading, inside=None):
        """Reads commands that run in a shell of their own. Only what they do to the repository stays."""
        return [st if s is None or s.branches is st.branches else st.but(branches=s.branches)
                for s in self.framed(inside or st, reading)]

    def framed(self, st, reading):
        """READING(st), where exit and set -e end only what is read. Returns the two states after it."""
        frame = self.shared.enter("shell")
        ok, fail = reading(st)
        self.shared.frames.pop()
        return _join(ok, frame.after), _join(fail, frame.after)

    def then(self, word, st, words):
        """Skips WORD (do, then) and reads the commands after it up to one of WORDS."""
        self.blank()
        self.expect(word)
        return _join(*self.list(st, words=words))

    def branch_if(self, st):
        ok, fail = self.condition(st, "then")
        done, before = None, self.shared.when
        while True:
            done = _join(done, self.perhaps(self.then, "then", ok or st, ("elif", "else", "fi")))
            st = fail or st
            if self.at("elif"):
                self.i += 4
                self.shared.when |= {self.shared.number()}  # for this condition and all that follows it
                ok, fail = self.condition(st, "then")
                continue
            if self.at("else"):
                done = _join(done, self.perhaps(self.then, "else", st, ("fi",)))
            else:
                done = _join(done, fail)
            self.expect("fi")
            self.shared.when = before
            return done, done

    def branch_case(self, st):
        self.space()
        st = self.apart(st, self.word, True)[1]
        self.blank()
        self.expect("in")
        done = None
        while True:
            self.blank()
            if self.reserved() == "esac":
                self.i += 4
                done = _join(done, st)
                return done, done
            self.i += self.at("(")
            while not self.at(")"):
                if self.i >= self.n:
                    raise _Open
                start = self.i
                self.blank()
                self.word(st, whole=True)
                self.space()
                self.i += self.at("|")
                if self.i == start:
                    raise _Open
            self.i += 1
            after = _join(*self.perhaps(self.list, st, ";;", ("esac",)))
            done = _join(done, after)
            if self.at(";&") or self.at(";;&"):
                st = _join(st, after)
            self.i += 3 if self.at(";;&") else 2 if self.at(";") else 0

    def loop_for(self, st, word):
        name, values, names = None, [UNKNOWN], []
        self.space()
        if self.at("((") and word == "for":
            found, st = self.apart(st, self.arithmetic, _Word(self.i), self.i + 2, "))")
            if not found:
                raise _Open
        else:
            m = _NAME.match(self.text, self.i, self.n)
            if not m:
                raise _Open
            name, self.i = m.group(), m.end()
            self.blank()
            if re.compile(r"in(?=[\s;])").match(self.text, self.i, self.n):
                self.i += 2
                values = []
                while True:
                    self.space()
                    if self.i >= self.n or self.text[self.i] in "\n;&|()":
                        break
                    w, st = self.apart(st, self.word)
                    names += w.names
                    values += [UNKNOWN] if w.glob else w.values(self.text)
                    if w.glob:
                        self.shared.may_stop()  # zsh does when a pattern fits no file
            else:
                values = list(st.vars.get("@") or [UNKNOWN])
            st = self.apart(st, lambda _: self.gives(name, tuple(values), names))[1]
        self.blank()
        self.i += self.at(";")
        self.blank()
        self.shared.sure = self.shared.sure and word != "select"
        start, docs, later = self.i, list(self.docs), []

        def turn(state, value=UNKNOWN):
            self.i, self.docs = start, list(docs)
            if name:
                self.shared.sets.add((name, value))
                state = state.set(**{name: UNKNOWN if name in self.shared.bent else value})
            return self.then("do", state, ("done",))

        known = values and not any(UNKNOWN in v for v in values) and len(values) <= MAX_TURNS - self.shared.turns
        frame = self.shared.enter("loop")
        self.shared.loops += 1
        if known:
            self.shared.turns += len(values)
            for value in values:
                frame.skip = 0
                later += [d for d in self.docs if d not in docs]  # their bodies stand behind the loop
                st = _join(turn(st, value), frame.again)
                frame.again = None
                if st is None:
                    break
        else:
            st = self.often(self.repeat, st.set(**{name: UNKNOWN}) if name else st, frame, turn)
        self.docs += [d for d in later if d not in self.docs]
        self.shared.loops -= 1
        self.shared.frames.pop()
        self.expect("done")
        st = _join(st, frame.after)
        return st, st

    def loop_while(self, st, word):
        stop = [None]

        def turn(state):
            ok, fail = self.condition(state, "do")
            go, stop[0] = (ok, fail) if word == "while" else (fail, ok)
            return self.then("do", go or state, ("done",))

        frame = self.shared.enter("loop")
        self.shared.loops += 1
        self.often(self.repeat, st, frame, turn)
        self.shared.loops -= 1
        self.shared.frames.pop()
        self.expect("done")
        after = _join(stop[0], frame.after)
        return after, after

    def repeat(self, st, frame, turn):
        """Reads a loop when nobody knows how often it runs: TURN(state) reads it once. What a turn leaves behind is
        where the next one may start, so it is read again until that adds nothing. Returns every state it may end in."""
        spot = self.spot()
        for k in range(5):
            more = _join(st, _join(turn(st), frame.again))
            if more == st or k == 4:
                return more
            self.again(spot)
            st = more if k < 3 else more.lost()

    def define(self, name, st):
        """Reads the body of a function without listing its commands: they count when it is called."""
        self.shared.sure = self.shared.sure and not _CALLED.fullmatch(name)
        self.blank()
        start, docs, mark = self.i, list(self.docs), self.shared.mark()
        self.shared.enter("function")
        self.command(st.but(locals={}))
        self.shared.frames.pop()
        self.shared.back_to(mark)
        end, later = self.i, self.docs
        self.read_again([d for d in docs if d not in later])  # they stand in it, but belong to the line before it
        self.i, self.docs = end, later
        for d in later:
            if d not in docs:
                d.flags = None  # a call can send it anywhere
        return (self.shared.define(st, name, (self.text, start, self.i)),) * 2

    def call(self, bodies, args, st, io):
        """Reads a function for a call with ARGS: each of the BODIES it may have."""
        done, calling = [None, None], self.shared.calling
        for body in bodies:
            self.shared.calls += 1
            if self.shared.calls > MAX_CALLS:
                self.shared.sure = False
                return st, st
            again = calling.count(body)
            if again > 2:  # it calls itself: read it once more in any state, and stop there
                st = st.lost()
            ok, fail, after = st, st, None
            if again < 4:
                text, start, end = body
                r = _Reader(text, self.shared, self.depth + 1, given=io.stdin)
                r.i, r.n = start, end
                frame = self.shared.enter("function")
                calling.append(body)
                given = tuple(_settled(args, io.loose)[1:]) if again < 3 else UNKNOWN
                how = self.often if again else self.perhaps if len(bodies) > 1 else self.once
                ok, fail = how(r.command, st.but(locals={}).set(**{"@": given}))
                r.behind()
                calling.pop()
                self.shared.frames.pop()
                after = frame.after
            done = [_join(d, _join(s, after)) for d, s in zip(done, (ok, fail))]
        return [s and s.but(locals=st.locals, vars=_back(s.vars, {**(s.locals or {}), "@": st.vars.get("@")},
                                                         ("@", *(s.locals or ())))) for s in done]

    def seeing(self, env, st, reading):
        """READING(state) of a function or eval: it sees the settings ENV in front of it, which end with it."""
        new = {k: v for k, v in env.items() if st.exported.get(k) != v}
        if not new:
            return reading(st)
        inside = st.but(vars={**st.vars, **new}, exported={**st.exported, **new})
        return [s and s.but(vars=_back(s.vars, st.vars, new), exported=_back(s.exported, st.exported, new))
                for s in reading(inside)]

    # ---- simple commands

    def simple(self, st):
        self.shared.step()
        start, mark = self.i, len(self.shared.out)
        t, words, new, io = self.text, [], {}, _IO(self.given if self.feed is None else self.feed)
        self.feed, outer, self.side, before = None, self.side, {}, []
        try:
            while True:
                self.space()
                if self.i >= self.n:
                    break
                if self.at("#"):
                    self.comment()
                    break
                now = self.changed(st, self.side) if self.side else st
                m = _REDIRECT.match(t, self.i, self.n)
                if m:
                    self.redirect(m, now, io)
                    continue
                if t[self.i] in "\n;&|)" or self.at("("):
                    m = _FUNCTION.match(t, self.i, self.n)
                    if m and len(words) == 1 and words[0].bare and not new:
                        self.i = m.end()
                        self.side = outer
                        return self.define(t[words[0].start:words[0].end], st)
                    break
                at, found = self.i, None if words else self.setting(now.set(**new) if new else now)
                if found:
                    name, part, adds = found
                    now = self.changed(st, self.side).set(**new)
                    value, names = self.assignment(now)
                    value = self.gives(name, value, names)
                    if part:
                        value = UNKNOWN
                    elif adds:
                        old = now.vars.get(name)
                        value = self.gives(name, old + value) if isinstance(old, type(value)) else UNKNOWN
                    new[name] = value
                    self.shared.sets.add((name, value))
                    before.append(t[at:self.i])
                    continue
                m = _LIST.match(t, self.i, self.n) if words and t[words[0].start:words[0].end] in _DECLARES else None
                if m:  # declare -a x=(a b)
                    w, self.i = _Word(self.i), m.end()
                    io.lists[m.group(1)], w.names = self.assignment(now)
                    w.add(m.group() + UNKNOWN)
                    w.bare, w.end = False, self.i
                else:
                    w = self.word(now)
                words.append(w)
                io.names += w.names
        except (_Open, _Stop):  # list what was read, then stop
            args = [v for w in words for v in w.values(t)]
            if args:
                self.emit(args + [UNKNOWN], st, dict(st.exported), io)
            raise
        side, self.side = self.side, outer
        st, args, origin, loose = self.changed(st, side), [], [], {}
        for k, w in enumerate(words):
            values = w.values(t)
            loose.update((len(args) + j, word) for j, word in w.loose(values).items())
            args += values
            origin += [k] * len(values)
        io.loose = {len(args) - k: word for k, word in loose.items()}
        if any(loose.values()):
            self.shared.may_stop()  # zsh does when a pattern fits no file
        env = {**st.exported}
        if not args:
            self.write(mark, io, st)
            self.shared.left += "<" in t[start:self.i]  # $(<file)
            new = {**new, "_": ""} if self.shared.last else new
            st = st.set(**new) if new else st
            return st, st
        env.update((k, _text(v)) for k, v in new.items())
        if base_name(args[0]) not in QUIET:
            self.shared.loud += 1
            self.shared.quiet.ok = False
        self.claim(words, args, origin, io)
        glob = len(words) > 1 and any(w.glob for w in words[1:])
        io.file = next((w.prints for w in words if w.prints), None)
        done = None, None
        for text in st.meanings.get(args[0], ()) if words[0].bare else ():
            if isinstance(text, str):  # an alias: it may not be in force, and it does not count inside itself
                line, mark = " ".join(before + [text] + [t[w.start:w.end] for w in words[1:]]), len(self.shared.out)
                after = self.perhaps(self.inner, line, st.stands(args[0], None), io.stdin)
                done = tuple(map(_join, done, after))
                self.write(mark, io, st)
        mark = len(self.shared.out)
        done = tuple(map(_join, done, (self.perhaps if any(done) else self.once)(self.run, args, st, env, io, glob)))
        self.write(mark, io, st)
        if io.files:
            done = done[0], _join(done[1], st)  # a file that does not open: the command does not run
        if self.shared.last:  # $_
            done = [s and s.set(_=args[-1] if args[0] not in st.meanings else UNKNOWN) for s in done]
        return done

    def setting(self, st):
        """Reads NAME=, NAME+= or NAME[...]= in front of a command. Returns (the name, whether only a part of the
        variable gets a value, whether that is added), or None when something else stands there."""
        m = _SETTING.match(self.text, self.i, self.n)
        if not m:
            return None
        name, adds = m.groups()
        spot, self.i = self.spot(), m.end()
        if adds is not None:
            return name, False, bool(adds)
        self.subscript(st, _Word(self.i))
        m = _ADDING.match(self.text, self.i, self.n)
        if not m:
            self.again(spot)
            return None
        self.i = m.end()
        self.shared.sure = self.shared.sure and name not in _TABLES
        return name, True, bool(m.group(1))

    def assignment(self, st):
        """Reads the value after NAME=. Returns it and the variables in it."""
        if self.at("("):
            self.i += 1
            values, names, inside = [], [], False
            while True:
                self.blank()
                if self.at(")"):
                    self.i += 1
                    return tuple(values), names
                if self.i >= self.n:
                    raise _Open
                w = self.word(st)
                if w.end == w.start:
                    raise _Open
                found = w.values(self.text)
                loose = w.loose(found)
                if found and (inside or found[0][:1] == "["):  # [INDEX]=VALUE
                    index, end, _ = found[0].partition("]=")
                    self.counts(index, w.names)
                    inside = not end
                values += [UNKNOWN if k in loose else v for k, v in enumerate(found)]
                names += w.names
        w = self.word(st, whole=True)
        return "".join(w.values(self.text)), w.names

    def claim(self, words, args, origin, io):
        """Marks the words of this command that are only data. They count as data in the end only if they go nowhere
        they could be run: not into a shell, not into a file while another program runs."""
        if not self.main:
            return
        found, reads, files = _data(args[0], args)
        files = [f for f in files + io.writes if not re.fullmatch(r"/dev/(?:null|stdout|stderr|tty)", f)]
        if any(_RISKY_FILE.search(f) for f in files):
            return
        flags = tuple(self.flags) + ((self.shared.quiet,) if files else ())
        by_word = {}
        for k, word in enumerate(origin):
            by_word.setdefault(word, []).append(k)
        data = [word for word, ks in by_word.items() if found.issuperset(ks)]
        if self.shared.loops and not all(w.fixed for k, w in enumerate(words) if k not in data):
            return  # the next turn may run something else
        for w in (words[word] for word in data):
            self.shared.claims.append((w.start, w.end, w.holes, flags))
            for f in w.flags:
                f.ok, f.needs = True, flags
        if reads:
            for d in io.docs:
                d.flags = flags

    def emit(self, args, st, env, io, folders=None):
        self.shared.out.append(Command(args, env, st.folders, self.branches(st, folders or st.folders), io,
                                       self.shared))

    def branches(self, st, folders):
        out = ()
        for folder in folders:
            for key in [self.repository(st, folder)] if folder else [None, *st.branches]:
                out = _either(out, st.names(key)[0], UNKNOWN)
        return out

    def repository(self, st, folder):
        """The top folder of the repository FOLDER is in. A work tree that the text adds counts too."""
        top = self.shared.top(folder) or ""
        added = [k for k in st.branches if k and len(k) > len(top) and (folder + "/").startswith(k + "/")]
        return max(added, key=len) if added else top or folder

    def around(self, folder):
        """The top folders that the repository of FOLDER may have. A folder that is not there yet may turn out to be one
        of its own, or to belong to the repository around it."""
        top, up = self.shared.top(folder) if folder else None, folder
        if top or not folder:
            return (top,)
        while not top and up != PATHS.dirname(up):
            up = PATHS.dirname(up)
            top = self.shared.top(up)
        return (folder, top) if top else (folder,)

    def inner(self, text, st, given=None):
        """Reads TEXT as a script of its own, whose commands read GIVEN. Returns the two states after it."""
        if UNKNOWN in text:  # that piece may hold commands of its own
            self.emit(["eval", UNKNOWN], st, dict(st.exported), _IO())
            if not text.replace(UNKNOWN, "").strip():
                return st, st
        r = _Reader(text, self.shared, self.depth + 1, given=given)
        try:
            return r.list(st)
        except _Open:
            self.shared.sure = False
            return st, st

    def script(self, text, st, env, args=("",), errexit=False, given=None):
        """Reads TEXT as the script of a new shell: it sees what is exported and its own arguments."""
        seen = {k: UNKNOWN for k in st.vars if k not in env}
        seen.update((k, UNKNOWN if v == PERHAPS else v) for k, v in env.items())
        seen["@"] = tuple(args[1:])
        child = st.but(vars=seen, exported=dict(env), errexit=errexit,
                       meanings=st.meanings if self.shared.shown else {})
        return self.own_shell(st, lambda s: self.leniently(lambda s: self.inner(text, s, given), s, 0), child)

    def run(self, args, st, env, io, glob=False, functions=True):
        """One simple command whose words are known. Lists it, or the commands that it runs. FUNCTIONS: its name may
        be the name of a function. Returns the state after it worked and after it failed."""
        self.shared.step()
        name = base_name(args[0])
        meanings = st.meanings.get(args[0], ()) if functions else ()
        bodies = [m for m in meanings if isinstance(m, tuple)]
        if bodies:
            both = self.once if len(meanings) == 1 else self.perhaps
            done = both(self.seeing, env, st, lambda s: self.call(bodies, args, s, io))
            return tuple(map(_join, done, both(self.run, args, st, env, io, glob, False))) if None in meanings else done
        if name in _STARTS:
            self.shared.outer.append(_settled(args, io.loose))
        if name in _NAMING:
            st = self.apart(st, self.naming, name, args, io)[1]
        if name in WRAPPERS:
            return self.wrapper(name, args, st, env, io)
        if name in SHELLS:
            return self.shell(args, st, env, io)
        method = getattr(self, "run_" + name, None) if name.isalpha() else None
        if method:
            result = method(args, st, env, io)
            if result:
                return result
        if name in ("cd", "pushd", "popd"):
            self.emit(args, st, env, io)
            return self.move(name, args, st, env, glob)
        if name in ("source", ".") and len(args) > 1 and io.text(args[1]) is not None:
            return self.seeing(env, st, lambda s: self.inner(io.text(args[1]), s))
        if name == "git":
            return self.git(args, st, env, io)
        self.emit(args, st, env, io)
        if name in ("export", "declare", "typeset", "local", "readonly"):
            if any(a[:1] == "-" and "f" in a for a in args[1:]):
                self.shared.shown = True
                return st, st
            return self.declare(name, args, st, io.lists)
        if name == "alias":
            for a in args[1:]:
                word, eq, text = a.partition("=")
                st = self.shared.define(st, word, *st.meanings.get(word, (None,)), text) if eq else st
            return st, st
        words = _stored(name, args)
        if name in ("read", "mapfile", "readarray", "getopts", "let", "unset", "wait") or words != args[1:]:
            names = [m.group() for m in map(_NAME.match, words + [_ALSO.get(name, "")]) if m]
            st = st.set(**{k: UNKNOWN for k in names}) if names else st
            if name == "unset" and "IFS" in args:
                st = st.but(vars={k: v for k, v in st.vars.items() if k != "IFS"})
            st = st.hide(names) if name == "unset" else st
            for a in args[1:] if name == "unset" and "-v" not in args else ():
                if a in st.meanings:  # without -f only when there is no variable with that name
                    st = st.stands(a, None, *(() if "-f" in args else st.meanings[a]))
            return st, st
        if name == "set":
            return self.options_of_shell(_settled(args, io.loose), st)
        if name == "shift":
            given, count = st.vars.get("@"), args[1] if len(args) > 1 else "1"
            if not isinstance(given, tuple) or not count.isdigit() or any(UNKNOWN in word for word in given):
                return (st.set(**{"@": UNKNOWN}),) * 2
            return (st.set(**{"@": given[int(count[:6]):]}), None) if int(count[:6]) <= len(given) else (None, st)
        if name in ("exit", "return", "break", "continue"):
            kind = {"exit": "shell", "return": "function"}.get(name, "loop")
            many = args[1] if len(args) > 1 and kind == "loop" else "1"
            levels = [int(many[:4])] if many.isdigit() else [1, 99]
            left = [self.shared.leave(kind, st, n, name == "continue") for n in levels]
            return (None, None) if any(left) else (st, st)
        if name in ("true", ":"):
            return st, None
        if name == "false":
            return None, st
        if name == "gh" and args[1:3] == ["pr", "checkout"]:
            return self.switched(st, st.folders, (UNKNOWN,)), st
        if name not in QUIET:
            for k in range(1, len(args) - 1):  # a wrapper this reader does not know: poetry run git push
                program = base_name(args[k])
                if program in ("git", "gh", "hub") or program in SHELLS and args[k + 1][:1] == "-":
                    after = self.perhaps(self.own_shell, st, lambda s, k=k: self.program(args[k:], s, env, io))
                    st = _join(st, _join(*after))
                    break
        return st, st

    def program(self, args, st, env, io):
        """A command that another program starts: a function does not count."""
        return self.run(args, st, env, io, functions=False)

    def wrapper(self, name, args, st, env, io):
        i, got = options(args, WRAPPERS[name])
        given = dict(got)
        rest = args[i:]
        if name == "command" and ("-v" in given or "-V" in given):
            self.emit(args, st, env, io)
            return st, st
        if name in ("timeout", "gtimeout"):
            rest = rest[1:]
        if name == "time":
            io.writes = io.writes + [v for o, v in got if o in ("-o", "--output")]
        if name in ("sudo", "env"):
            env = dict(env) if "-i" not in given and "--ignore-environment" not in given and rest[:1] != ["-"] else {}
            rest = rest[1:] if name == "env" and rest[:1] == ["-"] else rest
            packed = given.get("-S", given.get("--split-string"))
            if packed:
                r = _Reader(packed, self.shared, self.depth + 1)
                found = []
                while True:
                    r.blank()
                    w = r.word(st)
                    if w.end == w.start:
                        break
                    found += w.values(packed)
                rest = found + rest
            while rest and "=" in rest[0]:
                k, _, v = rest[0].partition("=")
                env[k] = v
                rest = rest[1:]
            folder = given.get("--chdir", given.get("-C" if name == "env" else "-D"))
            if folder is not None:
                inside = st.but(folders=tuple(join_folder(f, folder) for f in st.folders))
                return self.own_shell(st, lambda s: self.program(rest, s, env, io), inside) if rest else (st, st)
        if name == "xargs":
            mark = given.get("-I", given.get("-J"))
            if "-i" in given or "--replace" in given:
                mark = given.get("--replace") or "{}"
            if mark:
                rest = [a.replace(mark, UNKNOWN) for a in rest]
            io.open = not mark or "-J" in given
            io.stdin = None
        if not rest:
            if name != "exec" or io.writes:
                self.emit(args, st, env, io)
            if name == "exec" and io.stdin is not None:
                self.given = io.stdin
            return st, st
        if name not in ("command", "builtin", "exec", "time", "noglob", "nocorrect"):  # another process
            how = self.often if name in ("xargs", "setsid") else self.once  # setsid may not wait for it
            ok, fail = how(self.own_shell, st, lambda s: self.program(rest, s, env, io))
            return (_join(ok, st) if name == "xargs" else ok), fail
        if name in ("time", "noglob", "nocorrect"):
            return self.run(rest, st, env, io)
        ok, fail = self.program(rest, st, env, io)
        if name != "exec":
            return ok, fail
        self.shared.leave("shell", _join(ok, fail) or st)
        return None, None

    def shell(self, args, st, env, io):
        i, text, reads, errexit = 1, None, False, False
        while i < len(args) and args[i][:1] in ("-", "+") and len(args[i]) > 1:
            a = args[i]
            i += 1
            if a == "--":
                break
            if a.startswith("--"):
                i += a in ("--rcfile", "--init-file")
                continue
            errexit = errexit or a[0] == "-" and "e" in a
            reads = reads or "s" in a
            text = text or a[0] == "-" and "c" in a
            i += ("o" in a or "O" in a) and i < len(args)
        rest = _settled(args, io.loose)[i:]
        if text and rest:
            if UNKNOWN in rest[0]:
                self.emit(args, st, env, io)
            return self.script(rest[0], st, env, rest[1:] or ("",), errexit, io.stdin)
        source = io.stdin if reads or not rest else io.text(rest[0])
        if source is not None:
            return self.script(source, st, env, ["", *rest] if reads else rest or ("",), errexit)
        self.emit(args, st, env, io)
        return st, st

    # ---- commands that hold a command in their words (run_NAME)

    def run_eval(self, args, st, env, io):
        text = " ".join(_settled(args, io.loose)[1:])
        return self.seeing(env, st, lambda s: self.inner(text, s, io.stdin))

    def run_trap(self, args, st, _env, _io):
        if len(args) > 2 and args[1][:1] not in ("", "-"):
            self.shared.traps[args[1]] = _join(self.shared.traps.get(args[1]), st)
            self.shared.trapped.append(args[1])
            if any(frame.kind != "loop" for frame in self.shared.frames[1:]):
                self.shared.sudden.add(args[1])  # another shell ends earlier. In zsh a function runs it when it ends
            if {a.upper() for a in args[2:]} - {"EXIT", "0"}:  # it may run between any two commands from now on
                self.shared.sudden.add(args[1])
                mark, count = self.shared.mark(), self.shared.switched
                after = _join(*self.inner(args[1], st))
                self.shared.back_to(mark)
                self.shared.racing += self.shared.switched != count
                if after and after != st:
                    st = _join(st, st.lost())
        return st, st

    def run_find(self, args, st, env, io):
        self.emit(args, st, env, io)
        for k, a in enumerate(args):
            if a in ("-exec", "-execdir", "-ok", "-okdir"):
                end = next((j for j in range(k + 1, len(args)) if args[j] in (";", "+")), len(args))
                inner = [x.replace("{}", UNKNOWN) for x in args[k + 1:end]]
                if inner:
                    where, behind = st if a in ("-exec", "-ok") else st.but(folders=(None,)), len(args) - end
                    own = _IO(loose={p - behind: word for p, word in io.loose.items() if p > behind})
                    after = self.often(self.own_shell, st,
                                       lambda s, words=inner, own=own: self.program(words, s, env, own), where)
                    st = _join(st, _join(*after))
        return st, st

    def run_ssh(self, args, st, _env, _io):
        i, _ = options(args, SSH_VALUED)
        i, _ = options(args, SSH_VALUED, i + 1)
        if i < len(args):
            mark = len(self.shared.out)
            self.inner(" ".join(args[i:]), _State((None,), {None: ((UNKNOWN,), (UNKNOWN,))}))
            for c in self.shared.out[mark:]:
                c.away = True
            return st, st
        return None

    def run_flock(self, args, st, env, io):
        i, _ = options(args, frozenset(("-w", "-E", "--timeout", "--wait", "--conflict-exit-code")))
        io.writes = io.writes + args[i:i + 1]  # it makes that file
        i, got = options(args, frozenset(("-c", "--command")), i + 1)
        text = dict(got).get("-c", dict(got).get("--command"))
        if text is not None:
            return self.script(text, st, env)
        return self.program(args[i:], st, env, io) if i < len(args) else None

    def run_watch(self, args, st, env, _io):
        i, _ = options(args, frozenset(("-n", "--interval")))
        return self.script(" ".join(args[i:]), st, env) if i < len(args) else None

    def run_su(self, args, st, env, _io):
        for k, a in enumerate(args[:-1]):
            if a in ("-c", "--command"):
                return self.script(args[k + 1], st, env)
        return None

    def run_mapfile(self, args, st, env, io):
        """mapfile -C runs a text again and again, with a number and a line behind it."""
        text = dict(options(args, frozenset("-d -n -O -s -u -C -c".split()))[1]).get("-C")
        if not text:
            return None
        self.emit(args, st, env, io)
        st = st.set(**{m.group(): UNKNOWN for m in map(_NAME.match, args[1:] + ["MAPFILE"]) if m})
        return (_join(st, _join(*self.often(self.inner, f"{text} {UNKNOWN} {UNKNOWN}", st))),) * 2

    run_readarray = run_mapfile

    def run_compgen(self, args, _st, _env, _io):
        got = options(args, frozenset("-A -C -F -G -P -S -V -W -X -o".split()))[1]
        if any(o in ("-C", "-F") or o == "-W" and _RUNS.search(value) for o, value in got):
            self.shared.sure = False

    # ---- what commands do to the shell and the repository

    def declare(self, name, args, st, lists):
        new, out = {}, name == "export" or any(a[:1] == "-" and "x" in a for a in args[1:])
        if name == "local" and st.locals is None:
            return None, st
        for a in args[1:]:
            m = _ASSIGN.match(a)
            if m and not m.group(2) and not m.group(3):
                new[m.group(1)] = _plain(lists.get(m.group(1), a[m.end():]))
            elif m or _NAME.match(a) and name != "export":
                new[m.group(1) if m else _NAME.match(a).group()] = UNKNOWN
        if name in ("local", "declare", "typeset") and st.locals is not None and not any(
                a[:1] == "-" and "g" in a for a in args[1:]):
            st = st.but(locals={**{k: st.vars.get(k) for k in new}, **st.locals})
        names = {m.group() for m in (_NAME.match(a) for a in args[1:]) if m}
        st = st.set(**{k: UNKNOWN if k in self.shared.bent else v for k, v in new.items()})
        if any(a[:1] == "+" and "x" in a or name == "export" and a[:1] == "-" and "n" in a for a in args[1:]):
            return (st.hide(names),) * 2
        if not out:
            return st, st
        shown = {k: _text(st.vars.get(k, self.shared.env.get(k, UNKNOWN))) for k in names}
        return (st.but(exported={**st.exported, **shown}),) * 2

    def options_of_shell(self, args, st):
        for k, a in enumerate(args[1:], 1):
            if a == "--" or a[:1] not in ("-", "+"):
                if a not in ("pipefail", "errexit"):
                    return (st.set(**{"@": tuple(args[k + (a == "--"):])}),) * 2
            elif "e" in a or a in ("-o", "+o") and args[k + 1:k + 2] == ["errexit"]:
                st = st.but(errexit=a[0] == "-")
                self.shared.trips = True
        return st, st

    def move(self, name, args, st, env, glob):
        """cd, pushd and popd."""
        words = [a for a in args[1:] if a == "-" or a[:1] not in ("-", "+")]
        if name == "popd":
            known = st.stack and len(args) == 1
            return st.but(folders=st.stack[-1] if known else (None,), before=st.folders,
                          stack=st.stack[:-1]), None if known else st
        if not words and name == "cd":
            words = [self.shared.env.get("HOME") or UNKNOWN]
        if words == ["-"]:
            new = st.before
        elif len(words) != 1 or glob or not words[0].startswith(("/", ".")) and (
                env.get("CDPATH") or self.shared.env.get("CDPATH")):
            new = (None,)
        else:
            new = tuple(dict.fromkeys(join_folder(f, words[0]) for f in st.folders))
        after = st.but(folders=new, before=st.folders,
                       stack=st.stack + (st.folders,) if name == "pushd" else st.stack)
        there = all(f is not None and self.shared.is_dir(f) for f in new)
        return after, None if there else st

    def switched(self, st, folders, names, new=False):
        """ST with other names for the branch that is checked out in FOLDERS. NEW: each folder is a new work tree."""
        self.shared.switched += 1
        keys = {self.repository(st, folder) if folder and not new else folder for folder in folders}
        sure = len(keys) == 1 and None not in keys
        if None in keys:  # it may be any repository
            keys.update(st.branches)
        branches = dict(st.branches)
        others = {top for folder in folders if folder and not new for top in self.around(folder)[1:]} - keys
        for key in (*keys, *others):
            now, before = st.names(key)
            new = before if names == "-" else names
            if self.shared.racing:
                new = _either(new, (UNKNOWN,), UNKNOWN)
            branches[key] = (new, now) if sure and key in keys else (
                _either(now, new, UNKNOWN), _either(before, now, UNKNOWN))
        return st.but(branches=branches)

    def git(self, args, st, env, io, seen=()):
        """One git command. An alias counts as what it stands for: git -c alias.p=push p, or one from the settings."""
        call = GitCall(args)
        folders = st.folders
        for path in call.folders:
            folders = tuple(join_folder(f, path) for f in folders)
        name = call.sub.lower()
        text = call.config.get("alias." + name)
        for f in () if text is not None or name in _GIT_COMMANDS or name in seen else folders:
            text = text or self.shared.alias(f, name)
        if not text or name in seen or not name:
            self.emit(args, st, env, io, folders)
            st = self.started(call, st, env, io, folders)
            return self.switch(call, st, (None,) if call.git_dir or call.work_tree or "GIT_DIR" in env else folders)
        if text.startswith("!"):
            self.shared.outer.append(_settled(args, io.loose))
            tops = ()
            for f in folders:
                tops = _either(tops, self.around(f), None)
            where = st.but(folders=tops)
            given = _settled(args, io.loose)[len(args) - len(call.rest):]
            after = self.script(text[1:] + ' "$@"', where, env, ("", *given), given=io.stdin)
            return [st.but(branches=s.branches) for s in after]
        words = _Reader(text, self.shared, self.depth + 1).only_words(st)
        first = len(args) - len(call.rest) - 1
        io.loose = {k if k <= len(call.rest) else k + len(words) - 1: word for k, word in io.loose.items()}
        return self.git(args[:first] + words + call.rest, st, env, io, (*seen, name))

    def started(self, call, st, env, io, folders):
        """The state after the commands that git rebase --exec, git bisect run and git submodule foreach run."""
        rest, where, texts, words = call.rest, st.but(folders=folders), [], []
        if call.sub == "rebase":
            texts = [value for option, value in git_words(call.sub, rest)[2] if option in ("-x", "--exec")]
        elif call.sub == "bisect" and rest[:1] == ["run"]:
            words = rest[1:]
        elif call.sub == "submodule" and "foreach" in rest:
            words = rest[options(rest, i=rest.index("foreach") + 1)[0]:]
            words, texts = ([], words) if len(words) == 1 else (words, [])
            where = st.but(folders=(None,), branches=st.lost().branches)
        count, after = self.shared.switched, None
        for text in texts:
            after = _join(after, _join(*self.often(self.script, text, where, env)))
        if words:
            after = _join(*self.often(self.own_shell, where, lambda s: self.program(words, s, env, io)))
        if after is None or self.shared.switched == count:
            return st
        if call.sub != "submodule":
            return st.but(branches=_join(st, after).branches)
        here = {self.repository(st, f) for f in folders if f}  # the other repositories may have changed, not this one
        return st.but(branches={**st.branches, None: ((UNKNOWN,), (UNKNOWN,)), **{k: st.names(k) for k in here}})

    def only_words(self, st):
        out = []
        while True:
            self.blank()
            w = self.word(st)
            if w.end == w.start:
                return out
            out += w.values(self.text)

    def switch(self, call, st, folders):
        """git checkout, switch, branch -m and the like: which branch is checked out in FOLDERS after them."""
        def to(name):
            return self.switched(st, folders, (name,)), st

        names, behind, got = git_words(call.sub, call.rest)
        got = dict(got)
        if call.sub != "checkout":
            names, behind = names + (behind or []), None
        if call.sub == "branch":
            if not names or not any(o in got for o in ("-m", "-M", "--move")):
                return st, st
            now = self.branches(st, folders)
            if len(names) == 1 or now == (names[0],) and UNKNOWN not in names[0]:
                return to(names[-1])
            maybe = names[0] in now or any(BRANCH in name or UNKNOWN in name for name in (*now, names[0]))
            return (_join(to(names[-1])[0], st), st) if maybe else (st, st)
        if call.sub == "rebase":
            first = 0 if "--root" in got else 1  # git rebase UPSTREAM BRANCH, git rebase --root BRANCH
            return to(names[first]) if len(names) == first + 1 else (st, st)
        if call.sub == "stash":
            return to(names[1]) if names[:1] == ["branch"] and len(names) > 1 else (st, st)
        if call.sub == "symbolic-ref":
            if names[:1] != ["HEAD"] or len(names) < 2:
                return st, st
            return to(names[1][len("refs/heads/"):] if names[1].startswith("refs/heads/") else UNKNOWN)
        if call.sub == "worktree":
            path, *start = names[1:] or [""]
            if names[:1] != ["add"] or not path:
                return st, st
            new = next((got[o] for o in _NEW_BRANCH if got.get(o)),
                       start[0] if start else base_name(path.rstrip("/")))
            there = tuple(join_folder(f, path) for f in folders)
            return self.switched(st, there, ("" if "-d" in got or "--detach" in got else new,), new=True), st
        if call.sub not in ("checkout", "switch"):
            return st, st
        new = next((got[o] for o in _NEW_BRANCH if got.get(o)), None)
        if new:
            return to(new)
        if behind or len(names) > 1 or any(o in got for o in ("--pathspec-from-file", "-p", "--patch")):
            return st, st  # git checkout BRANCH -- FILE: files only
        if "--detach" in got or "-d" in got:
            return to("")
        if not names:
            return st, st
        if names[0] in ("-", "@{-1}"):
            return self.switched(st, folders, "-"), st
        name = names[0]
        if "-t" in got or "--track" in got:
            name = name.split("/", 1)[-1]
        elif UNKNOWN not in name and call.sub == "checkout" and not any(
                f is None or self.shared.has_branch(f, name) for f in folders):
            return st, st  # a file, a tag or a commit
        return to(name)


def _text(value):
    return value if isinstance(value, str) else (value[0] if value else "")


def read(text, folder="/", env=None, is_dir=None, top=None, has_branch=None, alias=None, zsh=False):
    """Reads TEXT, the command of one Bash call that starts in FOLDER with the environment ENV.

    Four questions about the disk can be answered by the caller: is_dir(path), top(folder) (the top folder of the
    repository FOLDER is in, or None), has_branch(folder, name) and alias(folder, name) (what the git alias NAME stands
    for, or None). Without them every folder and branch exists and there are no aliases.

    ZSH: $X without quotes stays one word, and the first word of a list has the number 1."""
    text = text.replace("\0", "?").replace("\1", "?")
    asks = (env or {}, is_dir or (lambda path: True), top or (lambda path: None),
            has_branch or (lambda path, name: True), alias or (lambda path, name: None), zsh)
    last, switches, known, steps = "$_" in text or "${_" in text, _SWITCHES.search(text) is not None, [], 0
    strict = _STRICT.search(text) is not None
    places, bent = {}, set()
    for _ in range(MAX_READINGS):
        shared = _Shared(*asks, switches, last, strict, known, places, steps, bent)
        reader = _Reader(text, shared, 0, main=True)
        try:
            end = _join(_join(*reader.list(_State((folder,)))), shared.frames[0].after)
            done, shared.frames[0].gate = set(), 0
            while len(done) < len(shared.traps):
                trap, mark = next(t for t in shared.traps if t not in done), len(shared.out)
                done.add(trap)
                state = _join(shared.traps[trap], end).lost().but(meanings=shared.meanings)
                (reader.often if trap in shared.sudden else reader.perhaps)(reader.inner, trap, state)
                for c in shared.out[mark:] if trap in shared.sudden else ():
                    c.order = 0
            for runs, _, new in shared.sums(shared.counted):  # with the values that came later
                shared.sure = shared.sure and not runs
                shared.sets.update((name, UNKNOWN) for name in new)
        except (_Open, _Stop, RecursionError):
            shared.sure = False
        if reader.docs:
            shared.sure = False
        if ((shared.found == known or not any(shared.found) and not any(known)) and (switches or not shared.switched)
                and shared.bent == bent):
            break
        switches = switches or shared.switched > 0  # by an alias of the user
        known, steps, bent = shared.found, shared.steps, shared.bent
    else:
        shared.sure = False
    for k, c in enumerate(shared.out, 1):
        c.order = k if c.order is None else c.order
    if not shared.sure or shared.renamed or shared.last:
        return Script(shared, text)
    chars = None
    for start, end, holes, flags in shared.claims:
        if all(f.holds() for f in flags):
            chars = chars or list(text)
            for a, b in zip([start] + [h[1] for h in sorted(holes)], [h[0] for h in sorted(holes)] + [end]):
                chars[a:b] = "_" * (b - a)
    return Script(shared, "".join(chars) if chars else text)
