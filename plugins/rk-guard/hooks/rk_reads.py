#!/usr/bin/env python3
"""
rk-guard: decides whether the text of one Bash call only reads. After a compaction such a text may run before the
skills are loaded and the records are read again, everything else waits (REG-059).

rk_git.Call.reads(home) makes a Reads. Its why() gives "" for a text that only reads, else a few words that name what
may change something: a program, a git command or a variable. No other word of the text goes into a message, since it
may hold a secret. HOME is the folder with the records of the session: the checks in its records/tools only read.

This works with a list of what is allowed. A program that is not in it waits. So does a word that only the shell will
know where it could turn out to be an option, and a variable that decides what a program does, such as PATH.

It trusts the programs of this machine, the records tools and the settings that git already has. It does not see what a
value from a file or from another program can do to [ $x ] or $((x)). Python 3.8+, standard library only.
"""
from __future__ import annotations

import os
import re

_SYSTEM = frozenset("/bin /usr/bin /usr/local/bin /opt/homebrew/bin".split())  # where a program may come from
_NOWHERE = frozenset("/dev/null /dev/stdout /dev/stderr /dev/tty".split())
_OURS = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "validator", "rk_validate.py")

# Programs that change nothing, whatever words follow them. Those in the last line start another program. They count
# only when none follows.
_FREE = frozenset((
    "cat head tail grep egrep fgrep ls wc cut tr diff cmp comm join paste fold fmt nl rev tac column jq od stat du df "
    "sha1sum sha224sum sha256sum sha384sum sha512sum shasum md5sum md5 cksum basename dirname realpath readlink which "
    "type seq sleep uname whoami id nproc printenv ps expr echo true false : cd pushd popd pwd exit return break "
    "continue shift "
    "command env nice builtin xargs").split())

# Programs that start another one -> their options that change nothing for it: those with a value, those without.
_STARTERS = {
    "timeout": ("-k -s --kill-after --signal", "-v --foreground --preserve-status --verbose"),
    "time": ("-f --format", "-p -v --verbose"), "command": ("", "-p -v -V"), "builtin": ("", ""), "exec": ("", ""),
    "nice": ("-n --adjustment", "-0 -1 -2 -3 -4 -5 -6 -7 -8 -9"),
    "env": ("-u -C --unset --chdir", "-i -0 -v --ignore-environment --null --debug"),
    "xargs": ("-n -L -P -s -I -d -a -E --max-args --max-procs --max-chars --delimiter --arg-file",
              "-0 -r -t -x -i --null --no-run-if-empty --verbose --exit --max-lines --replace"),
}
_STARTERS = {name: tuple(frozenset(options.split()) for options in both) for name, both in _STARTERS.items()}
_STARTERS["gtimeout"] = _STARTERS["timeout"]
_DURATION = re.compile(r"\d+(?:\.\d*)?[smhd]?")
_SHELLS = frozenset("sh bash dash zsh".split())
_SHELL_WORDS = frozenset("--norc --noprofile --posix".split())
_SHELL_LETTERS = re.compile(r"[-+][ceuxvfC]*o?")  # also for set: set -euo pipefail
_SHELL_NAMES = frozenset("pipefail errexit nounset xtrace verbose noglob noclobber".split())

# Variables that decide which program runs, what a program loads, or what the shell runs by itself.
_POWER = re.compile(
    r"PATH|HOME|ENV|PS4|PROMPT_COMMAND|SHELLOPTS|BASHOPTS|BASH_\w+|HIST\w+|CDPATH|FPATH|MODULE_PATH|EXECIGNORE|ZDOTDIR"
    r"|(?:cd|f|module_)?path|commands|(?:dis_)?functions|\w*aliases|NULLCMD|READNULLCMD|TMPPREFIX|TMPDIR|PAGER"
    r"|XDG_CONFIG_HOME|RIPGREP_CONFIG_PATH|GCONV_PATH|LOCPATH|TERMINFO\w*|POSIXLY_CORRECT"
    r"|(?:LD|DYLD|GIT|PYTHON|PERL|LESS)\w*")
# The only variables that a program may get here: they change how something is shown, or what the records tools look at.
_SETTINGS = [(re.compile(names), re.compile(values)) for names, values in (
    (r"LC_[A-Z]+|LANG|LANGUAGE|TERM|COLUMNS|LINES|NO_COLOR|CLICOLOR|GIT_OPTIONAL_LOCKS", r"[\w.:@-]*"),
    (r"TZ|CHECK_BRANCHES|LEGACY_QUOTES_WARN|RK_NOW|NO_FETCH|FETCH_MAX_AGE_MIN|PF_DIR|PF_MAX_MB|FROZEN_DIR|FROZEN_FILES"
     r"|UPLOADS_DIR|OWNER_INDEX|INDEX_MAX_AGE_MIN|INDEX_MAX_AGE_H|SHOW_LINES|RECORDS_ONLY|RK_WORKSTREAM_SCOPE"
     r"|RK_SCOPE_ROLE|SOURCES_CONF", r"[\w.:@+,=/~ -]*"),
    (r"PAGER|GIT_PAGER", r"(?:cat)?"), (r"REMOTE|BASE", r"(?:\w[\w./-]*)?"))]
_NAME = re.compile(r"[A-Za-z_]\w*", re.A)
_JOB = re.compile(r"-[nf]|\d+|%[\w+-]*")

# The options of some programs: those with a value, and those that may be there.
_SORT = frozenset("-k -t -S -T --key --field-separator --buffer-size --temporary-directory --parallel --sort "
                  "--batch-size --files0-from --random-source".split())
_UNIQ = frozenset("-f -s -w --skip-fields --skip-chars --check-chars".split())
_DATE = frozenset("-d -r -v --date --reference --rfc-3339".split())
_DATE_ALL = _DATE | frozenset("-u -R -j -n -I --utc --universal --rfc-email --iso-8601 --".split())
_SED = frozenset(("-e", "--expression"))
_SED_ALL = _SED | frozenset("-n -E -r -s -u -z --quiet --silent --regexp-extended --separate --unbuffered --null-data "
                            "--".split())
_READ = frozenset("-a -d -n -N -p -t -u".split())
_FIND_WRITES = frozenset("-delete -fprint -fprint0 -fprintf -fls".split())  # what -exec runs is a command of its own

# One step of a script for sed that only chooses or changes what sed prints. In brackets a pattern must not hold the
# sign that ends it: GNU and BSD end /[/]/ at different places, and what one takes for a pattern the other could run.
_UP_TO = (r"(?:\\.|\[\^?\]?(?:\[[.:=](?:(?!{0})[^\]\\\n])*[.:=]\]|(?!{0})[^\]\[\\\n])*\]|(?!{0})[^\\\[\n])*{0}")
_LINE = r"(?:\d+(?:~\d+)?|\$|/" + _UP_TO.format("/") + "[IM]*)"
_STEP = re.compile(
    r"[ \t\n;]+|\}|(?:" + _LINE + r"[ \t]*(?:,[ \t]*(?:" + _LINE + r"|[+~]\d+)[ \t]*)?)?(?:![ \t]*)?"
    r"(?:\{|(?:[pPdDnNgGhHxl=]|[qQ][ \t]*\d*|s(?P<end>[/|#,@%])" + _UP_TO.format("(?P=end)")
    + r"(?:\\.|(?!(?P=end))[^\\\n])*(?P=end)[gpiImM0-9]*)[ \t]*(?=[;\n}]|\Z))")

_GIT_FIRST = frozenset("-C --git-dir --work-tree --no-pager -P -p --paginate --no-optional-locks --literal-pathspecs "
                       "--glob-pathspecs --noglob-pathspecs --icase-pathspecs --version".split())
_GIT_FREE = frozenset((
    "status log show diff grep shortlog rev-list blame ls-files rev-parse describe cat-file ls-tree show-ref "
    "merge-base name-rev for-each-ref diff-tree diff-index diff-files check-ignore check-attr cherry range-diff "
    "whatchanged count-objects version").split())
_GIT_RUNS = ("--ext", "--ou", "--op", "--textc", "--fil")  # these write a file or run a program
# Options that take no value from the next word. Only behind one of these, or behind a name, -- ends the options.
_GIT_FLAGS = re.compile(
    r"-\d+|-[pqsu]|--[\w-]+=.*|--(?:oneline|stat|numstat|shortstat|name-only|name-status|summary|raw|patch|no-patch"
    r"|cached|staged|follow|graph|reverse|all|no-merges|no-color|decorate|short|porcelain)", re.S)
_GIT_OPENS = re.compile(r"-[^-eABCfm]*O")  # git grep -O runs a program
# With other words than these the command changes something. The words are joined by a space.
_GIT_WORDS = {"reflog": r"(?:(?:-|(?:show|exists|list|HEAD)\b|\S*[@/]).*)?", "stash": r"(?:list|show)(?: .*)?",
              "worktree": r"list(?: .*)?", "remote": r"(?:-v|--verbose)?|get-url .*"}
_GIT_WORDS = {name: re.compile(words, re.S) for name, words in _GIT_WORDS.items()}
# git branch NAME makes a branch and git tag NAME a tag, unless one of the options in _GIT_LISTS is there.
_GIT_SHOWN = ("--format --sort --points-at --contains --no-contains --merged --no-merged --color --no-color --column "
              "--no-column -i --ignore-case --omit-empty --list -l")
_GIT_NAMES = {
    "branch": _GIT_SHOWN + " -a --all -r --remotes -v --verbose -q --show-current --abbrev --no-abbrev",
    "tag": _GIT_SHOWN + " -n -0 -1 -2 -3 -4 -5 -6 -7 -8 -9"}
_GIT_NAMES = {name: frozenset(options.split()) for name, options in _GIT_NAMES.items()}
_GIT_VALUED = frozenset(_GIT_SHOWN.split()[:7])
_GIT_LISTS = {"branch": _GIT_VALUED - {"--format", "--sort"} | {"--list"}}
_GIT_LISTS["tag"] = _GIT_LISTS["branch"] | {"-l", "-n"}
_CONFIG = frozenset("-f --file --blob --type --default".split())
_CONFIG_READS = frozenset("--get --get-all --get-regexp --get-urlmatch --get-color --get-colorbool -l --list".split())
_CONFIG_ALL = _CONFIG | _CONFIG_READS | frozenset(
    "--global --local --worktree --system --bool --int --path --null -z --name-only --show-origin --show-scope "
    "--includes --no-includes".split())


class _Held(Exception):
    """The text may change something. Holds the words for the message."""


def _takes(valued):
    """A test for an option: may it take the next word as its value? VALUED: those that do. A shorter form counts."""
    return lambda option: (any(name.startswith(option) for name in valued) if option[:2] == "--"
                           else "-" + option[-1] in valued)


def _prints(script):
    """Whether a script for sed only chooses or changes what sed prints."""
    i = 0
    while i < len(script):
        step = _STEP.match(script, i)
        if not step:
            return False
        i = step.end()
    return True


class Reads:
    """What the text of one Bash call may change. See the top of this file."""

    def __init__(self, call, sh, split, home):
        self.call, self.script, self.sh, self.split = call, call.script, sh, split
        self.tools = os.path.realpath(os.path.join(home, "records", "tools"))

    def why(self):
        """What may change something, in a few words. "" when the text only reads."""
        try:
            if not self.script.sure:
                raise _Held("a text that rk-guard cannot follow")
            for name, value in sorted(self.script.sets, key=repr):
                self.named(name, value)
            for words in self.script.outer:
                self.starter(words)
            for command in self.script.commands:
                self.command(command)
        except _Held as e:
            return str(e)
        return ""

    # ---- variables

    @staticmethod
    def setting(name, value):
        """Whether a program may get the variable NAME with this VALUE."""
        return isinstance(value, str) and any(
            names.fullmatch(name) and values.fullmatch(value) for names, values in _SETTINGS)

    def named(self, name, value=None):
        """The text gives the variable NAME this VALUE, or takes the variable away."""
        if not _NAME.fullmatch(name):
            raise _Held("a variable that only the shell will know")
        if name not in ("IFS", "_") and not self.setting(name, value) and (
                _POWER.fullmatch(name) or name in self.call.env):
            raise _Held("the variable " + name)

    def names(self, words, value=""):
        """Each of WORDS is the name of a variable that gets VALUE, or NAME=VALUE."""
        for word in words:
            name, given, own = word.partition("=")
            self.named(name[:-1] if name[-1:] == "+" else name, own if given else value)
        return True

    # ---- programs that start another one

    @staticmethod
    def known(path):
        """Whether PATH is a program of the machine, not one of the folder that the text runs in."""
        return "/" not in path or os.path.dirname(path) in _SYSTEM

    def starter(self, words):
        """WORDS start another command. That one is judged by itself, here only what stands in front of it."""
        name, held = self.sh.base_name(words[0]), _Held(self.sh.called(words))
        if words[0] == "eval":
            return
        if name == "git":
            raise _Held("a git alias")
        if not self.known(words[0]):
            raise held
        if name in _SHELLS:
            if not self.for_shell(words[1:]):
                raise held
            return
        if name not in _STARTERS:
            raise held
        valued, flags = _STARTERS[name]
        i, got = self.sh.options(words, valued)
        for option, value in got:
            if option not in valued | flags or self.sh.UNKNOWN in value:
                raise held
            if option in ("-u", "--unset"):  # of env
                self.named(value)
        if name.endswith("timeout") and not _DURATION.fullmatch("".join(words[i:i + 1])):
            raise held

    def for_shell(self, words):
        """Whether the options at the start of WORDS, those of a shell or of set, change nothing but these commands."""
        k = 0
        while k < len(words) and words[k][:1] in ("-", "+") and words[k] != "--":
            if words[k] not in _SHELL_WORDS:
                if not _SHELL_LETTERS.fullmatch(words[k]):
                    return False
                if words[k][-1] == "o":
                    k += 1
                    if k < len(words) and words[k] not in _SHELL_NAMES:
                        return False
            k += 1
        return "".join(words[k:k + 1])[:1] != self.sh.UNKNOWN

    # ---- the commands

    def command(self, c):
        """Holds the text back when the command C may change something."""
        name, words = self.sh.base_name(c.args[0]), c.args[1:]
        if any(path not in _NOWHERE for path in c.writes):
            raise _Held("a file that it writes to")
        if any(path.startswith(("/dev/tcp/", "/dev/udp/")) for path in c.files):
            raise _Held("a connection to another machine")
        for variable, value in c.env.items():
            if variable != "IFS" and not self.setting(variable, value):
                raise _Held("the variable " + variable if _NAME.fullmatch(variable) else "a variable")
        if not self.is_tool(c):
            rule = getattr(self, "run_" + {"[": "test", "typeset": "declare", "local": "declare"}.get(name, name), None)
            if not self.known(c.args[0]) or name not in _FREE and not (rule and rule(c, words)):
                raise _Held(self.sh.called(c.args))

    def hidden(self, c, words, k):
        """Whether word K of WORDS, the last ones of C, may turn out to be an option, or to be several words."""
        word, place = words[k], len(words) - k
        if place in c.loose:
            return (c.loose[place] or "-")[0] in "-*?[+@!(" + self.sh.UNKNOWN
        return word[:1] == self.sh.UNKNOWN or word[:1] == "-" and self.sh.UNKNOWN in word.partition("=")[0]

    def plain(self, c, words, takes=None):
        """Whether every option in WORDS, the last ones of C, can be seen. TAKES tells whether an option may take the
        next word as its value, for a program that takes nothing behind -- for an option."""
        last = ""
        for k, word in enumerate(words):
            if word == "--" and takes and not (last[:1] == "-" and takes(last)):
                return True
            if self.hidden(c, words, k):
                return False
            last = word
        return not c.open

    def is_tool(self, c):
        """Whether C runs one of the records tools of this session, or the validator of the plugin, and only reads."""
        word, words = self.sh.program(c.args)
        path = self.sh.native(word)
        if (not self.known(c.args[0]) if word != c.args[0] else "/" not in path) or None in c.folders or (
                self.sh.UNKNOWN in path):
            return False
        tool = self.sh.base_name(path)
        places = os.path.join(self.tools, tool), _OURS if tool == "rk_validate.py" else ""
        if not all(os.path.realpath(os.path.join(folder, path)) in places for folder in c.folders):
            return False
        if tool == "rk_validate.py":
            return words[:1] in (["check"], ["version"], ["grammar"], ["due"])
        if tool == "route_answer.py":
            i = self.sh.options(words, frozenset(("--root", "--now")), 0)[0]
            return words[i:i + 1] == ["status"] and not any(self.sh.UNKNOWN in word for word in words[:i])
        if tool == "owner_message_index.py":
            return "--" not in words and ("--verify" in words or "--coverage" in words)
        return tool in ("check_records.sh", "ask_once_check.sh", "ask_once.py", "privacy_check.py")

    def run_sort(self, c, words):
        got = self.split(words, _SORT)[1]
        return self.plain(c, words, _takes(_SORT)) and not any(
            option == "-o" or option.startswith(("--o", "--co")) for option, _ in got)

    def run_uniq(self, c, _words):  # it writes to the second file, on a Mac also when that looks like an option
        return not c.loose and not c.open and len(c.args) - self.sh.options(c.args, _UNIQ)[0] < 2

    def run_rg(self, c, words):
        return self.plain(c, words) and not any(word.startswith(("--pre", "--hostname-bin")) for word in words)

    def run_find(self, c, words):
        return self.plain(c, words) and _FIND_WRITES.isdisjoint(words)

    def run_date(self, c, words):
        names, got = self.split([word for word in words if not re.fullmatch("-I[a-z]+", word)], _DATE)
        return not c.loose and not c.open and {option for option, _ in got} <= _DATE_ALL and all(
            name[:1] == "+" for name in names)

    def run_sed(self, c, words):
        files, got = self.split(words, _SED)
        scripts = [value for option, value in got if option in ("-e", "--expression")]
        if not scripts:
            if c.open and not files:
                return False  # the first word that xargs adds is the script
            scripts, files = files[:1], files[1:]
        return (self.plain(c, words, _takes(_SED)) and {option for option, _ in got} <= _SED_ALL
                and all(files.count(word) == words.count(word) for word in (c.args[-place] for place in c.loose))
                and not any(self.sh.UNKNOWN in script or self.sh.BRANCH in script or not _prints(script)
                            for script in scripts))

    def run_test(self, _c, words):
        return all(_NAME.fullmatch(b) for a, b in zip(words, words[1:]) if a == "-v")

    def run_printf(self, c, words):  # what %n changes stands in script.sets
        return not (words and self.hidden(c, words, 0)) and self.names(
            (value for option, value in self.sh.options(c.args, frozenset(("-v",)))[1] if option == "-v"),
            self.sh.UNKNOWN)

    def run_read(self, c, _words):
        i, got = self.sh.options(c.args, _READ)
        return not c.loose and {option for option, _ in got} <= _READ | {"-r", "-s"} and self.names(
            [value for option, value in got if option == "-a"] + c.args[i:], self.sh.UNKNOWN)

    def run_wait(self, _c, words):
        return all(map(_JOB.fullmatch, words))

    def run_set(self, c, words):
        return self.for_shell([self.sh.UNKNOWN if self.hidden(c, words, k) else word for k, word in enumerate(words)])

    def run_unset(self, c, _words):
        return self.names(c.args[self.sh.options(c.args)[0]:])

    def run_declare(self, c, _words, letters="aArxglup"):
        i, got = self.sh.options(c.args)
        return all(option[1:] in letters for option, _ in got) and self.names(c.args[i:])

    def run_export(self, c, words):
        return self.run_declare(c, words, "p")

    def run_readonly(self, c, words):
        return self.run_declare(c, words, "aAp")

    # ---- git

    def run_git(self, c, _words):
        call = self.sh.GitCall(c.args)
        sub, rest = call.sub, call.rest
        first = {option for option, _ in self.sh.options(c.args, self.sh.GIT_VALUED)[1]}
        if not first <= _GIT_FIRST or any(place > len(rest) for place in c.loose):
            return False
        if sub == "":  # git --version
            return not c.open
        words = _GIT_WORDS.get(sub)
        if sub in _GIT_FREE or words and words.fullmatch(" ".join(rest)):
            return self.plain(c, rest, lambda option: not _GIT_FLAGS.fullmatch(option)) and not any(
                word.startswith(_GIT_RUNS) or sub == "grep" and _GIT_OPENS.match(word)
                or sub == "cat-file" and word.startswith(("--t", "--fi")) for word in rest)  # --textconv, --filters
        if c.loose or not self.plain(c, rest):
            return False
        if sub in _GIT_NAMES:
            names, got = self.split(rest, _GIT_VALUED)
            given = {option for option, _ in got}
            return given <= _GIT_NAMES[sub] and (not names or not given.isdisjoint(_GIT_LISTS[sub]))
        if sub == "config":
            i, got = self.sh.options(rest, _CONFIG, 0)  # behind the first name an option is a value
            names, given = rest[i:], {option for option, _ in got}
            return given <= _CONFIG_ALL and (names[:1] in (["get"], ["list"]) or not given.isdisjoint(_CONFIG_READS)
                                             or len(names) == 1 and "." in names[0])
        return False
