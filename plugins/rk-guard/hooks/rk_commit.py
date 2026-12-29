#!/usr/bin/env python3
"""
rk-guard: runs the records checks on what the git commits in the text of one Bash call will hold (REG-058).

rk_git.Call.commits() makes a Commits. Its check() gives None when the commits may run, else (code, message):
  COMMIT_NOT_CHECKED        only the run will show what a commit holds, or which repository it goes to
  RECORDS_CHECK_MISSING     a part of the checks is missing, or the commit would take it out of the repository
  RECORDS_CHECK_FAILED      the records break a rule
  PRIVACY_CHECK_FAILED      a file breaks the privacy check
  RECORDS_CHECK_INCOMPLETE  there was no time to finish
  RECORDS_CHECK_ERROR       a check could not start

A commit in a repository without records is left alone. For every other one git builds the tree that the commit will
hold, in a temporary folder: from a copy of the index, the git add commands before it, and what -a, -i, --amend or file
names bring in. The checks run on that tree. The repository stays as it is, and none of its hooks run.

This holds only when nothing else changes a file first. So only commands that are known to be harmless may stand before
a commit in the same text. After any other command the commit has to wait for a call of its own.

It does not see the commits of merge, rebase, cherry-pick, revert, am and pull, of a script file, of another program or
of the GitHub API, and not what the hooks of the repository change. Python 3.8+, standard library only.
"""
from __future__ import annotations

import glob
import os
import posixpath
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

CONFIG = "records/rk-config.json"
TOOLS = "records/tools"
OURS = os.path.dirname(os.path.dirname(os.path.realpath(__file__))).replace(os.sep, "/") + "/validator/rk_validate.py"
CHECKER = TOOLS + "/check_records.sh"
PRIVACY = TOOLS + "/privacy_check.py"
# Names that the privacy check does not look into: the files were skipped up to 1.0.3.
SKIPPED = frozenset(("privacy_check.py", "check_records.sh", "test_starter_tools.py", "rk_validate.py"))
SKIPPED_FOLDERS = frozenset((".git", "__pycache__", ".venv", "node_modules"))

BUDGET_S, LEAST_S = 20.0, 0.05
MAX_LOOK = 2000        # files and folders looked at to see whether records are near
MAX_LIST = 1 << 20     # bytes of a file with names
MAX_EXPORT = 64 << 20  # bytes of the files that one commit brings in
LINE_MAX = 500         # characters of what a check said. The end of its line says what to do

ALONE = "Run the commit in a call of its own."
ADD_ALONE = "Run git add in a call of its own, then the commit."
SPLIT = "Split the text into simple commands, with the commit in a call of its own."
NO_VALIDATOR = ("the validator of the plugin (validator/rk_validate.py)", "is missing", "Install the plugin again.")
FAILED, UNSAFE = "RECORDS_CHECK_FAILED", "PRIVACY_CHECK_FAILED"

# Settings of git that change nothing in what a commit holds. Some of them name a program: see quiet().
_ASIDE = re.compile(
    r"GIT_(?:(?:AUTHOR|COMMITTER|TRACE|SSH|MERGE|PS1|HTTP|CURL|SSL|PROMPT)\w*|EDITOR|SEQUENCE_EDITOR|PAGER|PAGER_IN_USE"
    r"|ASKPASS|TERMINAL_PROMPT|PROGRESS_DELAY|REFLOG_ACTION|ADVICE|OPTIONAL_LOCKS|EXTERNAL_DIFF|DIFF_OPTS)")
_WHERE = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR")  # these say which repository it is
_HARMLESS_KEY = re.compile(
    r"(?!gpg\..*defaultkeycommand|remote\..*\.vcs|http\..*savecookies|gc\.recentobjectshook)"
    r"(?:user|author|committer|commit|gpg|tag|push|pull|fetch|remote|branch|init|advice|color|safe|log|status|http"
    r"|credential|gc)\.|core\.(?:pager|editor|quotepath|askpass|sshcommand|abbrev)\b|protocol\.version\b"
    r"|diff\.(?!external)\w+(?![\w.-])", re.I)
_PROGRAM_KEY = re.compile(r"core\.(?:pager|editor|askpass|sshcommand)|credential\.(?:.*\.)?helper"
                          r"|gpg\.(?:.*\.)?program|remote\..*\.(?:uploadpack|receivepack)", re.I | re.S)
_PROGRAM_NAME = frozenset("PAGER GIT_PAGER EDITOR VISUAL GIT_EDITOR GIT_SEQUENCE_EDITOR GIT_ASKPASS SSH_ASKPASS "
                          "GIT_SSH GIT_SSH_COMMAND".split())
# The programs of such a setting that change no file of a repository, with the words that they may have there.
_CALM_PROGRAM = re.compile(
    r"(?:cat|true|false|echo|:)(?:\n.*)?|gpg2?|gpgsm|ssh-keygen|op-ssh-sign|git-(?:upload|receive)-pack"
    r"|(?:less|more|vim?|nvim|nano|emacs|code|subl)(?:\n(?:-[A-NP-Za-np-z0-9]+|--(?!log)[a-z-]+))*", re.S)
_CALM_HELPER = re.compile(r"(?:cache(?:\n--timeout[\n=]\d+)?|store|osxkeychain|manager(?:-core)?|libsecret|wincred)?"
                          r"|!(?:/.*/)?(?:gh|glab)\nauth\ngit-credential")
_CALM_SSH = re.compile(
    r"-[ipl]=.*|-F=/dev/null|-[vqTxaAC46]=|-o=(?:\w*KnownHostsFile=/dev/null|(?:StrictHostKeyChecking|Identit\w+"
    r"|LogLevel|BatchMode|Connect\w+|ServerAlive\w+|Port|User|HostName|\w+Authentications?|\w*Algorithms)=.*)", re.I)
_FILTERS = r"^(core\.fsmonitor|filter\..*\.(clean|smudge|process))$"  # git starts these while it reads files
# What takes settings of the hook's own environment away: env -i, unset with a name that is not written out, sudo.
_CLEARS = re.compile(r"\benv\s+(?:(?:-[uC]\s+\S+|-\S*)\s+)*?(?:-(?=\s)|-\w*i|--i)|\bunset\s[^;&|\n]*[$`]")
_OTHER_USER = re.compile(r"\b(?:sudo|su|doas)\b")
_PATTERNS = re.compile(r"\bshopt\b|\b(?:un)?setopt\b|\bset\s+[-+]|noglob|GLOBIGNORE")  # they change what * stands for
# git options that a commit keeps, and those that do not matter. After any of _SAYS git only prints something.
_KEPT = frozenset("--literal-pathspecs --glob-pathspecs --noglob-pathspecs --icase-pathspecs --no-optional-locks "
                  "--no-replace-objects".split())
_DROPPED = frozenset("-C --git-dir --work-tree -p --paginate -P --no-pager".split())
_SAYS = frozenset("-h --help -v --version --html-path --man-path --info-path --list-cmds".split())
# How git runs here: without the programs of the repository, and without its shared index files.
_CALM = ("-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "core.splitIndex=false",
         "-c", "gc.auto=0")

# The options of git commit, as builtin/commit.c has them: with a value, with one that may follow at once, without.
_SHORT = {"m": "message", "F": "file", "C": "reuse-message", "c": "reedit-message", "t": "template", "U": "unified",
          "S": "gpg-sign", "u": "untracked-files", "q": "quiet", "v": "verbose", "s": "signoff", "e": "edit",
          "a": "all", "i": "include", "p": "patch", "o": "only", "n": "no-verify", "z": "null"}
_VALUED = frozenset("message file reuse-message reedit-message template unified author date fixup squash trailer "
                    "cleanup inter-hunk-context pathspec-from-file".split())
_MAYBE = frozenset(("gpg-sign", "untracked-files"))
_FLAGS = frozenset("quiet verbose reset-author signoff edit status all include interactive patch only no-verify "
                   "dry-run short branch ahead-behind porcelain long null amend no-post-rewrite pathspec-file-nul "
                   "allow-empty allow-empty-message".split())
_LONG = _VALUED | _MAYBE | _FLAGS
_LONG = {**{name: name for name in _LONG},  # --no-all takes --all back, --verify takes --no-verify back
         **{name[3:] if name.startswith("no-") else "no-" + name: "!" + name for name in _LONG}}

_ADD_LONG = tuple("--" + name for name in (
    "dry-run verbose interactive patch edit force update renormalize intent-to-add all ignore-removal no-all refresh "
    "ignore-errors ignore-missing sparse chmod pathspec-from-file pathspec-file-nul no-ignore-removal").split())
_ADD_VALUED = frozenset(("--chmod", "--pathspec-from-file"))
_ADD_ASKS = frozenset("-p -i -e --patch --interactive --edit".split())

# Programs that change no file, whatever words follow them.
_READS = frozenset((
    "cat head tail grep egrep fgrep zgrep ls wc cut tr diff cmp comm paste join cd pushd popd pwd mkdir echo printf "
    "true false : test [ sleep date cal basename dirname realpath readlink stat du df jq column fold fmt nl rev tac "
    "shasum sha1sum sha224sum sha256sum sha384sum sha512sum md5 md5sum cksum od hexdump strings id whoami uname "
    "hostname which type whereis printenv ps uptime nproc expr export unset set shopt read exit return local declare "
    "typeset readonly shift break continue wait let getopts umask tput clear jobs seq trap").split())
_FIND_WRITES = frozenset("-delete -fprint -fprint0 -fprintf -fls".split())
_FILES = frozenset("tee touch rm mktemp".split())  # they change the files that their words name
_DRAINS = frozenset("cat tail wc sort tee".split())  # they read all that a pipe brings
_NOWHERE = frozenset("/dev/null /dev/stdout /dev/stderr /dev/tty".split())
_STDIN = frozenset("- /dev/stdin /dev/fd/0".split())
_LOOKS = frozenset((
    "describe rev-parse cat-file ls-tree ls-remote show-ref merge-base name-rev for-each-ref count-objects var "
    "version help check-ignore check-attr diff-tree diff-index diff-files cherry range-diff").split())
_AWAY = frozenset("fetch push tag branch remote".split())  # they change neither the files nor the index
# Options with which one of these runs or writes more. git takes them in a shorter form too.
_RUNS = ("--upl", "--rec", "--ou", "--ext-", "--textc", "--fil")
_RUNS_TOO = {"push": ("--e",), "ls-remote": ("--exe", "--u"), "cat-file": ("--t", "--fi"), "grep": ("--op",)}
_CONFIG_READS = frozenset("--get --get-all --get-regexp --get-urlmatch --get-color --get-colorbool -l --list".split())
_CONFIG_SETS = frozenset("--global --local --worktree --system --add --replace-all --unset --unset-all --type --bool "
                         "--int --bool-or-int --path --append --all --fixed-value --comment --value".split())
_WITHOUT = re.compile(r":[/!^]*[!^]|:\([^)]*exclude")  # a pathspec that leaves files out
_COMMIT_ALL = re.compile(r"\bcommit\b[^;&|\n]*\s(?:-a\b|--all\b|-[a-zA-Z]*a[a-zA-Z]*\b)")


class Blocked(Exception):
    """Why a commit must not run. TEXT follows "git commit blocked"."""

    def __init__(self, code, text):
        super().__init__(code)
        self.code, self.text = code, "git commit blocked" + text


class _Unknown(Exception):
    """Nobody knows which repository a git command works on. The text of the exception says why."""


class _Filled(str):
    """A file name that the shell puts in for a pattern."""


def missing(name, why, advice):
    return Blocked("RECORDS_CHECK_MISSING", f": {name} {why}. {advice}")


def not_checked(reason, advice=ALONE):
    return Blocked("COMMIT_NOT_CHECKED", f": {reason}. {advice}")


def unfinished(what, seconds):
    return Blocked("RECORDS_CHECK_INCOMPLETE", f": {what} did not finish within {seconds:.1f}s of the hook deadline; "
                                               "the validation is incomplete, not passed.")


def _open(word):
    """Whether only the shell will know all of WORD."""
    return "\0" in word or "\1" in word


def _inside(path, folder):
    """Whether PATH is FOLDER or lies in it. Capital letters do not count, as on some file systems."""
    path, folder = path.casefold(), folder.casefold().rstrip("/")
    return path == folder or path.startswith(folder + "/")


def _real(path):
    """The real path of PATH. With slashes on Windows too, as git and the text of a command write it."""
    return os.path.realpath(path).replace(os.sep, "/")


def _has_records(folder):
    return any(os.path.isfile(os.path.join(folder, name)) for name in (CONFIG, CHECKER))


class Place:
    """The repository that a git command works on, as git itself finds it.

    folder    where git starts, after the -C options
    top       its work tree. git_dir, common, index and objects: its other folders and files. All of them absolute
    env       the environment and OPTIONS the options before the subcommand
    open      settings that only the shell will know
    new       whether the text still has to make FOLDER: git starts in the one around it here
    head      the tree of its last commit, None without one
    before    the names below records/ that matter, in that tree. staged: in the index"""

    __slots__ = ("folder", "top", "git_dir", "common", "index", "objects", "env", "options", "open", "new", "head",
                 "before", "staged")

    def same(self, other):
        return self.top == other.top and self.git_dir == other.git_dir


class Commit:
    """One git commit in PLACE.

    homes   the folders with records that it is checked for, seen from the top of the repository
    mode    what it takes: "index", "all" (-a), "include" (-i), "only" (file names) or "head" (nothing new)
    paths   the file names, and amend: whether it replaces the last commit
    tree    what it will hold, base: the tree that this is compared with. env: how git finds both"""

    __slots__ = ("command", "place", "homes", "mode", "paths", "amend", "tree", "base", "env")


class Commits:
    """The commits in the text of CALL, an rk_git.Call. SH is rk_shell and SPLIT rk_git's reader of options."""

    def __init__(self, call, sh, split):
        self.call, self.sh, self.split = call, sh, split
        self.script, self.env = call.script, call.repos.env
        self.session = _real(call.folder)
        self.given = [k for k in self.env if self.counts(k)]
        self.note = ""     # what the user should know although nothing is blocked
        self.temp = None
        self.found = {}    # what find() has found
        self.past = {}     # command -> its Commit, for each one that is known to be harmless for a later one
        self.seen = set()  # what the checks have already seen
        self.limit, self.budget, self.least, self.enabled = 0.0, BUDGET_S, LEAST_S, False

    # ---- the two questions

    def check(self, validator, budget=BUDGET_S, least=LEAST_S, enabled=False):
        """None when every commit may run, else (code, message). VALIDATOR: the path of rk_validate.py, None when it
        is missing. BUDGET: the seconds for all of it. LEAST: what a check needs at least. ENABLED: whether the records
        rules hold here even when no records are near."""
        def work():
            for commit in self.wanted(validator):
                for home in commit.homes:
                    self.verify(commit, home, validator)
        return self.guarded(work, budget, least, enabled)

    def trees(self):
        """The trees that the commits will hold in repositories with records, in order, or what blocks them."""
        return self.guarded(lambda: [commit.tree for commit in self.wanted(None)])

    def guarded(self, work, budget=BUDGET_S, least=LEAST_S, enabled=False):
        self.limit, self.budget = time.monotonic() + budget, budget
        self.least, self.enabled = least, enabled
        try:
            return work()
        except Blocked as blocked:
            return blocked.code, blocked.text
        except Exception as e:  # noqa: BLE001 - whatever went wrong, the commit was not checked
            if not (enabled or self.near()):
                return None
            at = e.__traceback__
            while at.tb_next:
                at = at.tb_next
            where = f"line {at.tb_lineno} of {os.path.basename(at.tb_frame.f_code.co_filename)}"
            blocked = not_checked(f"rk-guard could not find out what it will hold ({type(e).__name__}, {where})")
            return blocked.code, blocked.text
        finally:
            if self.temp:
                shutil.rmtree(self.temp, ignore_errors=True)
                self.temp = None

    # ---- which commits, and where

    def wanted(self, validator):
        """Each commit of the text that has to be checked. Raises Blocked for one that nobody can check now."""
        calls = [(c, git) for c in self.script.commands if not c.away for git in [self.sh.git_call(c)] if git]
        kinds = [(c, git, kind) for c, git in calls for kind in [self.kind(c, git)] if kind]
        text = self.script.masked
        if not self.script.sure and (kinds or "commit" in text and re.search("git|hub", text)):
            self.unknown("rk-guard cannot follow this text", SPLIT)
        for command, git, kind in kinds:
            for folder in command.folders:
                commit = self.one(command, git, kind, folder, validator)
                if commit:
                    yield commit
        if not kinds and self.call.names_commit() > sum(git.sub == "commit" for _, git in calls):
            self.today(self.session, validator)  # in a program that is not known, or on another machine

    def unknown(self, reason, advice):
        """Raises Blocked when a commit that nobody can place may go to a repository with records."""
        if self.enabled or self.near():
            raise not_checked(reason, advice)

    def near(self):
        """Whether there are records in the folder of the session, above it, or up to two folders below it."""
        folder, seen = self.session, 0
        while not _has_records(folder):
            up = os.path.dirname(folder)
            if up == folder:
                break
            folder = up
        else:
            return True
        level = [self.session]
        for _ in range(2):
            below = []
            for folder in level:
                try:
                    with os.scandir(folder) as entries:
                        for entry in entries:
                            seen += 1
                            if seen > MAX_LOOK:
                                return False
                            if entry.name[0] != "." and entry.name != "node_modules" and entry.is_dir():
                                below.append(entry.path)
                except OSError:
                    continue
            if any(map(_has_records, below)):
                return True
            level = below
        return False

    def kind(self, command, git):
        """"commit", "tree" for git commit-tree, "maybe" when only the shell will know the subcommand, else None."""
        words, first = self.words(command)
        given = [option for option, _ in self.sh.options(words[:first], self.sh.GIT_VALUED)[1]]
        if any(option in _SAYS for option in given) or "--exec-path" in words[:first]:
            return None
        if git.sub == "commit" or self.sh.may_be(git.sub, "commit"):
            return "commit" if self.runs_commit(git.rest) else None
        if git.sub == "commit-tree":
            return "tree"
        return "maybe" if _open(git.sub) and "commit" in git.rest else None

    @staticmethod
    def runs_commit(rest):
        """Whether git commit does more than print its help."""
        try:
            return read_options(rest)[0].get("help") is None
        except Blocked:
            return True

    def words(self, command):
        """The words of a git command with "git" in front, and where its subcommand is."""
        args = command.args
        name = self.sh.base_name(args[0])
        if name.startswith("git-") and len(name) > 4:
            args = ["git", name[4:], *args[1:]]
        return args, self.sh.options(args, self.sh.GIT_VALUED)[0]

    def one(self, command, git, kind, folder, validator):
        """The Commit that COMMAND makes from FOLDER, or None when nothing has to be checked."""
        first = len(command.args) - len(git.rest)
        try:
            if kind == "maybe" or any(len(command.args) - k < first for k in command.loose):
                raise _Unknown("a word before its subcommand")
            place = self.find(command, git, folder)
        except _Unknown as e:
            self.unknown(f"nobody can say yet which repository it goes to ({e})",
                         "Write the folder out: git -C FOLDER commit, with the real name.")
            return None
        if place is None:  # no repository, or a new one that the text makes first
            start = self.real(git, folder)
            for home in dict.fromkeys((start, self.session)) if os.path.isdir(start) else ():
                if _inside(start, home):
                    self.today(home, validator)
            return None
        homes = self.homes(place, folder)
        if not homes:
            if _inside(place.folder, posixpath.join(self.session, "records")):  # records that are their own repository
                self.today(self.session, validator)
            return None
        if kind == "tree":
            raise not_checked("git commit-tree makes a commit that the records checks cannot follow",
                              "Use git commit.")
        if not self.script.sure:
            raise not_checked("rk-guard cannot follow this text", SPLIT)
        adds = self.earlier(command, place)
        if place.open:
            raise not_checked(f"only the shell will know a setting of it ({', '.join(place.open)})", "Write it out.")
        self.own_programs(place)
        if command.order == 0 or min(command.when, default=1) < 0 or command.open:
            raise not_checked("nobody can say yet when it runs, how often, or with which words",
                              "Write it as a plain command.")
        commit = self.read(command, git, place, folder)
        commit.homes = homes
        earlier = [c for c in self.past if self.past[c].place.same(place) and c.order < command.order]
        if earlier and (commit.mode in ("only", "head") or commit.amend
                        or any(self.past[c].mode != "index" for c in earlier)):
            raise not_checked("another commit runs before it, and what this one holds depends on it",
                              "Run the second commit in a call of its own.")
        self.build(commit, adds)
        self.past[command] = commit
        return commit

    # ---- which repository

    def real(self, git, folder):
        """The folder in which git starts: it follows each -C as the system does."""
        folder = folder and _real(folder)
        for k, path in enumerate(map(self.sh.native, git.folders)):
            if _open(path) or folder is None and not os.path.isabs(path) or k and not os.path.isdir(folder):
                raise _Unknown("the folder")
            folder = _real(os.path.join(folder or "/", path))
        if folder is None:
            raise _Unknown("the folder")
        return folder

    def find(self, command, git, folder):
        """The Place of a git command that the shell starts in FOLDER, or None when there is no repository."""
        env, options, dark = dict(self.env), [], []
        env.update((name, value) for name, value in command.env.items() if self.counts(name) and not _open(value))
        for name in dict.fromkeys((*command.env, *self.given)):
            if self.counts(name) and (_open(command.env[name]) if name in command.env else self.changed(name)):
                if name in _WHERE:
                    raise _Unknown(name)
                dark.append(name)
        for option, value in self.sh.options(self.words(command)[0], self.sh.GIT_VALUED)[1]:
            if option in ("--git-dir", "--work-tree"):
                if _open(value):
                    raise _Unknown(option)
                env["GIT_DIR" if option == "--git-dir" else "GIT_WORK_TREE"] = value
            elif option == "-c":
                if not _open(value):
                    options += ["-c", value]
                elif not _HARMLESS_KEY.match(value):
                    dark.append("-c")
            elif option in _KEPT:
                options.append(option)
            elif option not in _DROPPED:
                dark.append(option if re.fullmatch("-{1,2}[a-z-]+", option) else "an option of git")
        start = self.real(git, folder)
        here, new = start, not os.path.isdir(start)
        if new:
            here = self.around(start, command)
            if here is None:
                return None
        key = here, new, tuple(options), tuple(dark), tuple(sorted(env.items()))
        if key not in self.found:
            self.found[key] = self.look(here, new, env, options, dark)
        return self.found[key]

    @staticmethod
    def counts(name):
        """Whether git reads an environment variable that can change what a commit holds."""
        return name in ("HOME", "XDG_CONFIG_HOME") or name.startswith("GIT_") and not _ASIDE.fullmatch(name)

    def changed(self, name):
        """Whether the text may change a variable of the hook's own environment without a trace in the command."""
        text = self.call.text
        if re.search(r"(?<![$\w{])" + name + r"\b", text) or _CLEARS.search(text):
            return True
        # Another user has other settings as well. rk-guard takes the ones of this user for them.
        return name.startswith("GIT_") and "CONFIG" not in name and _OTHER_USER.search(text) is not None

    def look(self, folder, new, env, options, dark):
        """Asks git for the Place."""
        code, out, _ = self.git(folder, env, [*options, "rev-parse", "--show-toplevel", "--show-prefix",
                                              "--absolute-git-dir", "--git-path", "index", "--git-path", "objects",
                                              "--git-common-dir"])
        if code:
            if "GIT_DIR" in env or self.call.repos.top(folder):
                raise _Unknown("git cannot read the repository there")
            return None
        lines = os.fsdecode(out).split("\n")
        if len(lines) != 7:
            raise _Unknown("the name of its folder")
        place = Place()
        place.folder, place.new, place.env, place.options, place.open = folder, new, env, options, dark
        place.top, place.git_dir, place.index, place.objects, place.common = (
            _real(os.path.join(folder, lines[k])) for k in (0, 2, 3, 4, 5))
        place.head = place.before = place.staged = None
        return place

    def around(self, folder, command):
        """The folder around FOLDER, which the text still has to make. None when it makes a new repository there,
        which cannot hold any records."""
        base = folder
        while not os.path.isdir(base):
            if base == os.path.dirname(base):
                raise _Unknown("a drive that is not there")
            base = os.path.dirname(base)
        if self.call.makes:
            names = _READS | _FILES
            for c in self.before(command):
                git = self.sh.git_call(c)
                if not (git.sub in _LOOKS | _AWAY | self.sh.GIT_READS | {"init", "add", "stage", "commit", "config", ""}
                        if git else self.sh.base_name(c.args[0]) in names):
                    raise _Unknown("the text makes its folder")
            if any(_inside(folder, new) and _inside(new, base) and new != base
                   for new in map(_real, self.call.new)):
                if "records" in self.call.text:
                    raise _Unknown("the text makes its folder")
                return None
        return base

    def homes(self, place, folder):
        """The folders with records that a commit in PLACE is checked for: around the folder it starts in, the one of
        the shell and the one of the session. A folder counts when its records are on the disk, in the index or in
        HEAD."""
        around, root = [], posixpath.join(place.top, "")
        for start in (place.folder, folder and _real(folder), self.session):
            names = [""]
            for part in start[len(root):].split("/") if start and start.startswith(root) else ():
                names.append(posixpath.join(names[-1], part))
                if os.path.lexists(os.path.join(root, names[-1], ".git")):  # another repository begins here
                    names.pop()
                    break
            around += names[::-1]
        around = list(dict.fromkeys(around))
        if place.staged is None:
            place.head = self.tree_of(place, "HEAD")
            place.staged, place.before = set(), set()
        paths = [posixpath.join(home, name) for home in around for name in (CONFIG, TOOLS)]
        place.staged.update(self.names(place, "ls-files", "-z", "--", *paths))
        if place.head:
            place.before.update(self.held(place, place.head, paths))
        return [home for home in around if any(
            name in place.staged or name in place.before or os.path.isfile(os.path.join(place.top, name))
            for name in (posixpath.join(home, CONFIG), posixpath.join(home, CHECKER)))]

    # ---- asking git

    def left(self, what):
        """The seconds that are left for WHAT."""
        left = self.limit - time.monotonic()
        if left < self.least:
            raise Blocked("RECORDS_CHECK_INCOMPLETE", f": no time left to run {what} inside the hook deadline "
                                                      f"({round(self.budget, 1):g}s); run it by hand, then commit.")
        return left

    def git(self, folder, env, words, data=b""):
        """(exit code, output, what git says is wrong) of one git command."""
        left = self.left("git")
        try:
            p = subprocess.run(["git", *words], cwd=folder, env=env, input=data, capture_output=True, timeout=left)
        except subprocess.TimeoutExpired:
            raise unfinished("git", left) from None
        lines = [line for line in p.stderr.decode("utf-8", "replace").splitlines() if line.strip()]
        lines = [line for line in lines if line.startswith(("fatal:", "error:"))] or lines[-1:]
        return p.returncode, p.stdout, (lines or [f"exit {p.returncode}"])[0][:200]

    def ask(self, place, words, data=b"", env=None, folder=None):
        """The same in PLACE, wherever the command would run it. ENV: other settings, such as another index."""
        env = {**place.env, **self.at(place), **(env or {})}
        return self.git(folder or place.top, env, [*place.options, *_CALM, *words], data)

    @staticmethod
    def at(place):
        """The settings that name PLACE from any folder."""
        return {"GIT_DIR": place.git_dir, "GIT_WORK_TREE": place.top, "GIT_COMMON_DIR": place.common}

    def names(self, place, *words, env=None):
        """The names that git lists for WORDS. It takes the names in WORDS as they are."""
        env = {**{k: v for k, v in place.env.items() if not k.endswith("_PATHSPECS")}, **self.at(place), **(env or {})}
        code, out, wrong = self.git(place.top, env, ("--literal-pathspecs", *_CALM, *words))
        if code:
            raise not_checked(f"git cannot read the repository ({wrong})")
        return os.fsdecode(out).split("\0")[:-1]

    def held(self, place, tree, paths, env=None):
        """The names of the files in TREE that are, or lie below, one of PATHS."""
        return set(self.names(place, "ls-tree", "-r", "-z", "--name-only", "--full-tree", tree, "--", *paths, env=env))

    def tree_of(self, place, name):
        """The tree of a commit, or None when there is no such commit."""
        code, out, _ = self.ask(place, ("rev-parse", "-q", "--verify", name + "^{tree}"))
        return None if code else out.decode().strip()

    # ---- the commands before a commit

    def before(self, commit):
        """The commands that run before COMMIT or while it does."""
        return [c for c in self.script.commands if c is not commit and not c.away
                and (c.order < commit.order or self.sh.together(c, commit))]

    def earlier(self, commit, place):
        """The git add commands before COMMIT, as (folder, place, words, input). Raises Blocked when another command may
        change what it holds."""
        adds = []
        for c in [*self.before(commit), commit]:
            if not all(self.outside(path, c.folders, place) for path in c.writes):
                raise not_checked("a file that it may hold, or one that nobody can name yet, is written before it or "
                                  "while it runs")
            git = None if c is commit else self.sh.git_call(c)
            if git and self.repeats(c, git, place):
                adds.append(self.add(c, git, commit, place))
            elif c is not commit and not (self.harmless_git(c, git, place) if git else self.harmless(c, place)):
                raise not_checked(
                    f"{self.sh.called(c.args)} runs before it, or while it runs, and may change what it holds")
        if self.script.differs:
            raise not_checked("bash and zsh read a word without quotes in this text differently",
                              "Put variables in quotes, or run the commit in a call of its own.")
        return adds

    def outside(self, path, folders, place):
        """Whether PATH is no file that a commit in PLACE may hold, and none that git reads."""
        if path in _NOWHERE or path.startswith("/dev/fd/"):
            return True
        path = self.sh.native(path)
        if _open(path) or None in folders and not os.path.isabs(path):
            return False
        for folder in folders:
            full = _real(os.path.join(folder or "/", path))
            own = place.top, place.git_dir, place.common, place.index, place.objects
            if any(_inside(full, root) for root in own) or "/.config/git" in full or any(
                    part.startswith((".git", "gitconfig")) for part in full.split("/")):
                return False
        return True

    def harmless(self, c, place):
        """Whether a command that is not git leaves everything that a commit in PLACE may hold as it is."""
        name, words = self.sh.base_name(c.args[0]), c.args[1:]
        if name in _READS:
            return True
        if name in ("rg", "ag", "find", "sort", "uniq") and (c.open or None in c.loose.values()):
            return False  # one of their words could be an option that writes or runs something
        if name in ("rg", "ag"):
            return not any(word.partition("=")[0] in ("--pre", "--hostname-bin", "--pager") for word in words)
        if name == "find":  # what its -exec runs is a command of its own
            return not _FIND_WRITES & set(words)
        if name == "sort":
            valued = "-k -t -S -T -o --key --field-separator --buffer-size --temporary-directory --parallel --sort"
            return not any(option == "-o" or option.startswith(("--o", "--co"))
                           for option, _ in self.split(words, frozenset(valued.split()))[1])
        if name == "uniq":  # on a Mac the word behind the first name is the file that it writes, also "-x"
            return len(c.args) - self.sh.options(c.args, frozenset(("-f", "-s", "-w")))[0] < 2
        if name in ("mapfile", "readarray"):
            valued = "-d -n -O -s -u -C -c"
            return not any(option == "-C" for option, _ in self.split(words, frozenset(valued.split()))[1])
        if name == "command":
            return words[:1] in (["-v"], ["-V"])
        if name == "exec":
            return not words
        if name in _FILES:
            return not c.open and not c.loose and self.file_outside(name, c, place)
        return self.is_check(c, place)

    def file_outside(self, name, c, place):
        """Whether tee, touch, rm or mktemp only changes files that no commit in PLACE holds."""
        valued = {"touch": "-d -r -t --date --reference", "mktemp": "-p --suffix"}.get(name, "")
        paths, got = self.split(c.args[1:], frozenset(valued.split()))
        if name == "mktemp":
            temp = c.env.get("TMPDIR", self.env.get("TMPDIR") or "/tmp")
            given = [value or temp for option, value in got if option in ("-p", "--tmpdir")]
            # A template without -t, -p or --tmpdir belongs to the folder that the shell is in.
            paths = given or ([temp] if not paths or any(option == "-t" for option, _ in got) else paths)
        return all(self.outside(path, c.folders, place) for path in paths)

    def is_check(self, c, place):
        """Whether C runs one of the checks of the records tools, or the validator of the plugin. They only read."""
        path, words = self.sh.program(c.args)
        path = self.sh.native(path)
        tool = self.sh.base_name(path)
        if "/" not in path or _open(path) or None in c.folders or tool not in (
                "check_records.sh", "privacy_check.py", "rk_validate.py"):
            return False
        if tool == "rk_validate.py" and words[:1] not in (["check"], ["version"]):
            return False
        for folder in c.folders:
            full = _real(os.path.join(folder, path))
            home = full[:-len(TOOLS + "/" + tool)]
            if full != OURS and not (full.endswith("/" + TOOLS + "/" + tool) and _inside(home, place.top)):
                return False
        return True

    def harmless_git(self, c, git, place):
        """Whether a git command changes nothing for a commit in PLACE."""
        sub, rest = git.sub, git.rest
        words, first = self.words(c)
        given = self.sh.options(words[:first], self.sh.GIT_VALUED)[1]
        if any(option in ("--config-env", "--exec-path") or option == "-c" and not self.quiet(
                *value.partition("=")[::2]) for option, value in given) or not all(
                    self.quiet_name(name, value, c, place) for name, value in c.env.items()):
            return False
        runs = any(word.startswith((*self.sh.GIT_RUNS, *_RUNS, *_RUNS_TOO.get(sub, ()))) for word in rest)
        if sub == "" or sub in _LOOKS or sub in self.sh.GIT_READS:
            return not runs
        if sub in _AWAY:
            return not runs and not (sub == "fetch" and any(
                option == "-u" or option.startswith("--up") for option, _ in self.split(rest, frozenset(
                    "-j --jobs -o --server-option --depth --deepen --refmap --filter".split()))[1]))
        if self.mild(c, sub, rest):
            return True
        if sub == "init":
            return self.starts(c, git, rest, place)
        try:
            others = [self.find(c, git, folder) for folder in c.folders]
        except _Unknown:
            return False
        for other in others:
            if other is None:  # git finds no repository there and does nothing
                continue
            if other.same(place):
                own = _inside(other.index, place.git_dir) or _inside(other.index, place.common)
                if sub in ("add", "stage"):  # another index file
                    if not own and _inside(other.index, place.top):
                        return False
                elif sub != "commit" or c not in self.past:
                    return False
            elif _inside(other.top, place.top) or sub not in ("add", "stage", "commit") and any(
                    _inside(a, b) or _inside(b, a) for a in (other.top, other.git_dir, other.common)
                    for b in (place.top, place.git_dir, place.common)):
                return False
        return True

    def quiet(self, key, value):
        """Whether a setting of git changes no file by itself. Some name a program, which git starts for a fetch, a tag
        or a log: only those pass that are known to change nothing."""
        return _HARMLESS_KEY.match(key) is not None and (
            _PROGRAM_KEY.fullmatch(key) is None or self.calm(value, key[:11].lower() == "credential."))

    def quiet_name(self, name, value, c, place):
        """The same for a name in the environment of C."""
        if name.startswith("GIT_TRACE"):  # it writes to a file when that is a whole path
            return value[:1] != "/" and not _open(value) or self.outside(value, c.folders, place)
        if name.startswith("GIT_CONFIG") or name in ("HOME", "XDG_CONFIG_HOME"):  # other settings of git
            return name == "GIT_CONFIG_NOSYSTEM" or value == "/dev/null"
        if name in _PROGRAM_NAME:
            return self.calm(value)
        return name not in ("GIT_EXTERNAL_DIFF", "GIT_EXEC_PATH", "GIT_PROXY_COMMAND", "GIT_ALLOW_PROTOCOL")

    def calm(self, value, helper=False):
        """Whether the program that a setting names is known to change no file of a repository. HELPER: a credential
        helper, for which git puts "git credential-" in front of its name."""
        if re.search(r"[;&|<>()`$\\\n]", value):
            return False
        try:
            words = shlex.split(value)
        except ValueError:
            return False
        if helper or not words:
            return _CALM_HELPER.fullmatch("\n".join(words)) is not None
        name = self.sh.base_name(words[0]) if words[0][:1] == "/" else words[0]
        if name != "ssh":
            return _CALM_PROGRAM.fullmatch("\n".join([name] + words[1:])) is not None
        i, got = self.sh.options(words, frozenset(("-i", "-p", "-l", "-F", "-o")))
        return i == len(words) and all(_CALM_SSH.fullmatch(f"{option}={word}") for option, word in got)

    def own_programs(self, place):
        """Raises Blocked when the settings in front of a git command start a program while git reads the files. It
        could change them after the checks, and the checks would start it too."""
        if place.options or place.env != self.env:
            named = [self.git(place.folder, env, [*options, "config", "--null", "--get-regexp", _FILTERS])[1]
                     for env, options in ((place.env, place.options), (self.env, []))]
            new = {item for item in named[0].split(b"\0") if not re.search(
                rb"\n(?:true|false|yes|no|on|off|[01]?)\Z", item, re.I)} - set(named[1].split(b"\0"))
            if new - {b""}:
                raise not_checked("a setting starts a program while git reads the files", "Leave that setting out.")

    def mild(self, c, sub, rest):
        """Whether a git command that can change files or settings does not do so with these words."""
        if c.open or None in c.loose.values():
            return False
        if sub in ("stash", "worktree"):
            return rest[:1] == ["list"] or rest[:1] == ["show"] and not any(
                word.startswith((*self.sh.GIT_RUNS, *_RUNS)) for word in rest)
        if sub == "symbolic-ref":
            names, got = self.split(rest, frozenset(("-m",)))
            return len(names) == 1 and not any(option in ("-d", "--delete") for option, _ in got)
        if sub in ("checkout", "switch"):  # a new branch that starts here
            names, got = self.split(rest, frozenset("-b -B -c -C --create --force-create".split()))
            makes = ("-b", "-B") if sub == "checkout" else ("-c", "-C", "--create", "--force-create")
            return not names and any(option in makes for option, _ in got) and all(
                option in makes + ("-q", "--quiet", "--no-track", "--progress", "--no-progress") for option, _ in got)
        if sub != "config":
            return False
        names, got = self.split(rest, frozenset("-f --file --blob --type --comment --value --default --url".split()))
        given = {option for option, _ in got}
        verb = names.pop(0) if names[:1] and names[0] in ("get", "list", "set", "unset") else ""
        if verb in ("get", "list") or given & _CONFIG_READS or not verb and len(names) == 1 and not given - {
                "--global", "--local", "--worktree", "--system", "--type", "--bool", "--int", "--path"}:
            return True
        return not given - _CONFIG_SETS and bool(names) and not _open(names[0]) and self.quiet(
            names[0], "".join(names[1:2]))

    def starts(self, c, git, rest, place):
        """Whether git init only touches a repository that is no part of PLACE, or starts PLACE once more."""
        names, got = self.split(rest, frozenset("-b --initial-branch --template --object-format --ref-format".split()))
        names = list(map(self.sh.native, names))
        if any(option.startswith("--sep") for option, _ in got) or git.git_dir or "GIT_DIR" in {**self.env, **c.env} \
                or c.open or c.loose or any(map(_open, names)):
            return False
        try:
            folders = [_real(os.path.join(self.real(git, f), *names[:1])) for f in c.folders]
        except _Unknown:
            return False
        return all(folder == place.top or not _inside(folder, place.top) for folder in folders)

    def repeats(self, c, git, place):
        """Whether C is a git add that changes the index of PLACE."""
        if git.sub not in ("add", "stage"):
            return False
        try:
            others = [self.find(c, git, folder) for folder in c.folders]
        except _Unknown as e:
            raise not_checked(f"nobody can say yet where the git add before it works ({e})", ADD_ALONE) from None
        return any(other and other.same(place) and other.index == place.index for other in others)

    def add(self, c, git, commit, place):
        """What it takes to repeat a git add: (folder, place, words, input). Raises Blocked when nobody can say now
        what it adds, or whether it runs."""
        if not self.sh.ran_before(c, commit) or c.open or len(c.folders) != 1:
            raise not_checked("nobody can say yet whether the git add before it has run by then", ADD_ALONE)
        if set(c.files) - set(commit.files):
            raise not_checked("the git add before it reads or writes a file, and does not run when that does not open",
                              ADD_ALONE)
        for number, part in c.pipes:
            for other in self.script.commands:
                if dict(other.pipes).get(number, 0) > part and not (
                        self.sh.base_name(other.args[0]) in _DRAINS and self.drains(other)):
                    raise not_checked("a program that reads the output of git add can stop it", ADD_ALONE)
        own = self.find(c, git, c.folders[0])
        words = self.fill(c, len(git.rest), c.folders[0], ADD_ALONE)
        names, got = self.split(words, _ADD_VALUED, _ADD_LONG)
        if own.open or own.new or any(map(_open, words)):
            raise not_checked("only the shell will know what the git add before it adds", ADD_ALONE)
        self.own_programs(own)
        if any(option in _ADD_ASKS for option, _ in got):
            raise not_checked("git add asks what to add", ADD_ALONE)
        source = [value for option, value in got if option == "--pathspec-from-file"][-1:]
        if source and source[0] not in _STDIN:
            self.unwritten(c, ADD_ALONE)
        return own.folder, own, words, self.input(c, ADD_ALONE) if source and source[0] in _STDIN else b""

    def drains(self, command):
        """Whether a program reads all of its input: it names no file."""
        return self.sh.base_name(command.args[0]) == "tee" or not any(
            word[:1] != "-" for word in command.args[1:]) or command.args[1:2] == ["-n"] and len(command.args) == 3

    def unwritten(self, command, advice):
        """Raises Blocked when a file with names may be written before COMMAND reads it."""
        for c in self.before(command):
            if any(path not in _NOWHERE for path in c.writes) or self.sh.base_name(c.args[0]) in _FILES:
                raise not_checked("a file is written before it, and it reads names from a file", advice)

    @staticmethod
    def input(command, advice):
        """What COMMAND reads."""
        if command.stdin is None or _open(command.stdin):
            raise not_checked("only the run will show the names that it reads", advice)
        return command.stdin.encode("utf-8", "surrogateescape")

    def fill(self, command, count, folder, advice=ALONE):
        """The last COUNT words of a command, with the names of files for the patterns that the shell will fill in."""
        out = []
        for k in range(count, 0, -1):
            word = command.args[-k]
            if k not in command.loose:
                out.append(word)
                continue
            pattern = command.loose[k]
            if pattern is None or _open(pattern):
                raise not_checked("a word without quotes in the command can turn into other words",
                                  "Put it in quotes, or " + advice[0].lower() + advice[1:])
            base = os.path.join(folder or "/", "")
            found = []
            if not (re.search(r"[\[\\]|\*\*|(?:^|/)\.[*?]", pattern) or _PATTERNS.search(self.call.text)):
                if pattern.startswith("/"):
                    found = glob.glob(pattern)
                elif folder is not None:
                    found = [name[len(base):] for name in glob.glob(glob.escape(base) + pattern)]
            if not found:
                raise not_checked("nobody can say yet which files a pattern in the command stands for", advice)
            out += map(_Filled, sorted(found))
        return out

    # ---- what a commit holds

    def read(self, command, git, place, folder):
        """The Commit for the words of a git commit."""
        got, paths = read_options(self.fill(command, len(git.rest), folder))
        source, reword = got.get("pathspec-from-file"), (got.get("fixup") or "").startswith("reword:")
        ways = [name for name in ("all", "include", "only", "patch", "interactive") if got.get(name)]
        if "patch" in ways or "interactive" in ways:
            raise not_checked("it asks what to commit", "Name the files, or run git add first.")
        if len(ways) > 1 or (paths or source is not None) and "all" in ways or paths and source is not None:
            raise not_checked("git does not accept these options together", "Use one of -a, -i, -o and file names.")
        if source is not None:
            paths = self.listed(command, source, bool(got.get("pathspec-file-nul")), place)
        if any(map(_open, paths)):
            raise not_checked("only the shell will know which files it names")
        if paths and place.new:
            raise not_checked("the text makes the folder that it runs in")
        if ways == ["include"] and not paths:
            raise not_checked("git commit -i needs the names of files", "Name them.")
        commit = Commit()
        commit.command, commit.place, commit.paths = command, place, paths
        commit.amend = bool(got.get("amend"))
        commit.mode = ("head" if reword or ways == ["only"] and not paths else "all" if ways == ["all"] else
                       "include" if ways == ["include"] else "only" if paths else "index")
        return commit

    def listed(self, command, source, zero, place):
        """The names in the file SOURCE of --pathspec-from-file. ZERO: with a zero byte after each one."""
        if source in _STDIN:
            data = self.input(command, "Name the files.")
        elif _open(source):
            raise not_checked("only the shell will know the file with the names", "Name the files.")
        else:
            self.unwritten(command, ALONE)
            try:
                with open(os.path.join(place.folder, source), "rb") as f:
                    data = f.read(MAX_LIST + 1)
            except OSError as e:
                why = f"the file with the names cannot be read ({type(e).__name__})"
                raise not_checked(why, "Name the files.") from None
        names = os.fsdecode(data).split("\0" if zero else "\n")
        names = names[:-1] if names[-1] == "" else names
        names = names if zero else [name[:-1] if name.endswith("\r") else name for name in names]
        if len(data) > MAX_LIST or not zero and any(name.startswith('"') for name in names):
            raise not_checked("rk-guard cannot read the file with the names", "Name the files.")
        return names

    def copy(self, place):
        """Settings with which git works on a copy of the index of PLACE and writes objects to a folder of its own."""
        if self.temp is None:
            self.temp = _real(tempfile.mkdtemp(prefix="rk_guard_"))
        if _inside(self.temp, place.top):
            raise Blocked("RECORDS_CHECK_ERROR", ": could not run records checks (TMPDIR, the folder for temporary "
                                                 "files, is in the repository).")
        folder = tempfile.mkdtemp(dir=self.temp)
        objects, index = os.path.join(folder, "objects"), os.path.join(folder, "index")
        os.makedirs(os.path.join(objects, "info"))
        with open(os.path.join(objects, "info", "alternates"), "wb") as f:
            f.write(os.fsencode(place.objects) + b"\n")
        if os.path.exists(place.index):
            shutil.copy2(place.index, index)  # with its time: git compares it with the times of the files
        return {"GIT_INDEX_FILE": index, "GIT_OBJECT_DIRECTORY": objects}

    def build(self, commit, adds):
        """Finds the tree that COMMIT will hold, as git commit makes it, and the one before it."""
        place, mode, env = commit.place, commit.mode, self.copy(commit.place)

        def run(*words, own=place, folder=place.top, data=b""):
            code, out, wrong = self.ask(own, words, data, env, folder)
            if code:
                raise not_checked(f"git {'add' if words[0] == 'add' else 'commit'} would fail: {wrong}",
                                  ADD_ALONE if words[0] == "add" else "Repair that first.")
            return out

        for folder, own, words, data in adds:
            run("add", *words, own=own, folder=folder, data=data)
        if mode in ("all", "include"):
            run("-c", "add.ignoreErrors=false", "add", "-u", "--", *commit.paths, folder=place.folder)
        elif mode in ("only", "head"):
            names = b""
            if mode == "only":
                words = ["--with-tree=HEAD"] if place.head else []
                literal = "--literal-pathspecs" in place.options or place.env.get(
                    "GIT_LITERAL_PATHSPECS", "").lower() not in ("", "0", "no", "off", "false")
                without = [not literal and bool(_WITHOUT.match(path)) for path in commit.paths]
                if any(without):
                    # git commit leaves these out of the whole repository. git ls-files looks in one folder alone, and
                    # compares them with a part of the names only, unless another name is there that begins differently.
                    words += ["--", ":/" if all(without) else ":(top).git"]
                else:
                    words += ["--error-unmatch", "--"]
                found = run("ls-files", "-v", "-z", "--full-name", *words, *commit.paths,
                            folder=place.folder).split(b"\0")[:-1]
                found = [item for item in found if item[:1] not in b"Ss"]  # these are not in the folder on purpose
                names = b"".join(item[2:] + b"\0" for item in found)
                marked = b"".join(item[2:] + b"\0" for item in found if item[:1].islower())
                if marked:  # as unchanged, but git commit FILE looks at the file all the same
                    run("update-index", "--no-assume-unchanged", "-z", "--stdin", data=marked)
            run("read-tree", "-i", "-m", place.head) if place.head else run("read-tree", "--empty")
            if names:
                run("update-index", "--add", "--remove", "--replace", "-z", "--stdin", data=names)
        commit.env, commit.tree = env, run("write-tree").decode().strip()
        base = self.tree_of(place, "HEAD~1") if commit.amend else place.head
        commit.base = base or run("hash-object", "-t", "tree", "--stdin").decode().strip()

    # ---- the checks

    def verify(self, commit, home, validator):
        """Runs the records checks for the records in the folder HOME on what COMMIT will hold."""
        place, everything = commit.place, commit.mode == "all"
        key = place.top, home, commit.tree, commit.base, everything
        if key in self.seen:
            return
        self.seen.add(key)
        config, checker, privacy, tools = (posixpath.join(home, name) for name in (CONFIG, CHECKER, PRIVACY, TOOLS))
        folder = os.path.join(place.top, home)
        held = self.held(place, commit.tree, [config, tools], commit.env)

        def on_disk(name):
            return os.path.isfile(os.path.join(place.top, name))

        taken = "is not in what this commit holds"
        back = ("The records and their checks belong in the repository: run git add records in a call of its own, then "
                "commit.")
        steps, env = [], {**place.env, **self.at(place)}
        if config in held | place.before | place.staged or on_disk(config):
            if config not in held and (config in place.before | place.staged or not everything):
                raise missing(config, taken, back)
            if validator is None:
                raise missing(*NO_VALIDATOR)
            if privacy in place.before and privacy not in held:
                raise missing(privacy, taken, back)
            if everything:
                steps.append(self.validate(validator, "worktree", "worktree", folder, env))
            if config in held:
                steps.append(self.validate(validator, "tree:" + commit.tree, "index", folder, {**env, **commit.env}))
            else:  # git leaves the records out, and git commit -a has always been checked on the files themselves
                self.note = (f"{config} is not in the repository, so the checks saw the files in the folder, not the "
                             "commit.")
            if not on_disk(privacy):
                if any(name.startswith(tools + "/") for name in held | place.before | place.staged) or os.path.isdir(
                        os.path.join(place.top, tools)):
                    raise missing(privacy, "is missing", "Copy it from the starter template of rk-guard, run "
                                  "refresh_sums.sh, and add it to the repository.")
                self.note = (f"{privacy} is missing, so no privacy check ran on this commit. The starter template of "
                             "rk-guard has it.")
        else:  # a kit from before rk-config.json brings its own check
            if not on_disk(checker) or checker in place.before and checker not in held:
                raise missing(checker, "is missing" if checker in held else taken, back)
            steps.append((CHECKER, ["bash", os.path.join(place.top, checker)], folder, place.env, FAILED, {}))
        if on_disk(privacy):
            scan = [sys.executable, "-I", os.path.join(place.top, privacy)]
            steps.append((PRIVACY, scan, folder, place.env, UNSAFE, {}))
            export, renamed = self.export(commit, home)
            if export:
                steps.append((PRIVACY, [*scan, export], export, place.env, UNSAFE, renamed))
        self.run(steps)

    @staticmethod
    def validate(validator, snapshot, label, folder, env):
        """The step that runs the validator of the plugin."""
        words = [sys.executable, "-I", validator, "check", "--snapshot", snapshot]
        return f"rk_validate.py ({label} snapshot)", words, folder, env, FAILED, {}

    def today(self, folder, validator):
        """The checks for records in FOLDER when no repository was found for a commit there. In the way of 1.0.3."""
        config, checker, privacy = (os.path.join(folder, name) for name in (CONFIG, CHECKER, PRIVACY))
        steps, snapshot = [], "worktree" if _COMMIT_ALL.search(self.script.masked) else "index"
        if os.path.isfile(config) and validator:
            steps.append(self.validate(validator, snapshot, snapshot, folder, self.env))
        elif os.path.isfile(checker):
            steps.append((CHECKER, ["bash", checker], folder, self.env, FAILED, {}))
        elif os.path.isfile(config):
            raise missing(*NO_VALIDATOR)
        if steps and os.path.isfile(privacy):
            steps.append((PRIVACY, [sys.executable, "-I", privacy], folder, self.env, UNSAFE, {}))
        self.run(steps)

    def run(self, steps):
        """Runs checks: (label, words, folder, environment, code when it fails, {name in its output: the real name})."""
        for k, (label, words, folder, env, code, renamed) in enumerate(steps):
            left = max(self.left(label) - self.least * (len(steps) - k - 1), self.least)  # the others need time too
            try:
                p = subprocess.run(words, cwd=folder, env=env, capture_output=True, text=True, errors="replace",
                                   stdin=subprocess.DEVNULL, timeout=left)
            except subprocess.TimeoutExpired:
                raise unfinished(label, left) from None
            except OSError as e:
                raise Blocked("RECORDS_CHECK_ERROR", f": could not run records checks ({type(e).__name__}).") from None
            if p.returncode:
                lines = (p.stderr or p.stdout or "").strip().splitlines() or [f"{label} failed"]
                line = next((line for line in lines if line.startswith("ERROR")), lines[-1])
                for name in sorted(renamed, key=len, reverse=True):
                    line = line.replace(name, renamed[name])
                number = f" (exit {p.returncode})" if code == FAILED else ""
                line = line if len(line) <= LINE_MAX else line[:LINE_MAX] + " ..."
                raise Blocked(code, f" because {label} failed{number}: {line}")

    def export(self, commit, home):
        """Writes the files that COMMIT brings into HOME to a folder: (the folder or None, {new name: name}). Files
        that the privacy check would skip by name get another one."""
        place = commit.place
        below = ("--", home) if home else ()
        fields = self.names(place, "diff-tree", "-r", "-z", "--no-renames", "--diff-filter=d", commit.base, commit.tree,
                            *below, env=commit.env)
        files = [(*meta.split()[1:4:2], name) for meta, name in zip(fields[::2], fields[1::2])]
        files = [file for file in files if file[0] != "160000"]  # a repository in the repository has no files here
        if not files:
            return None, {}
        folder, renamed = tempfile.mkdtemp(dir=self.temp), {}
        os.mkdir(os.path.join(folder, "records"))
        blobs = self.blobs(commit, {sha for _, sha, _ in files})
        for mode, sha, name in files:
            real = name[len(home) + 1:] if home else name
            *parts, last = real.split("/")
            parts = ["_" + part if part in SKIPPED_FOLDERS else part for part in parts]
            if last in SKIPPED:
                last = "_" + last
            last += "_" * last.lower().endswith(".pyc")
            os.makedirs(os.path.join(folder, *parts), exist_ok=True)
            while os.path.lexists(os.path.join(folder, *parts, last)):
                last = "_" + last
            path = os.path.join(folder, *parts, last)
            if "/".join((*parts, last)) != real:
                renamed["/".join((*parts, last))] = real
            if mode == "120000":
                os.symlink("nowhere", path)
            else:
                with open(path, "wb") as f:
                    f.write(blobs[sha])
        return folder, renamed

    def blobs(self, commit, wanted):
        """{id: content} of files in the repository."""
        def batch(what):
            code, out, wrong = self.ask(commit.place, ("cat-file", what), "\n".join(sorted(wanted)).encode() + b"\n",
                                        commit.env)
            if code:
                raise not_checked(f"git cannot read the files of the commit ({wrong})")
            return out

        sizes = [line.split() for line in batch("--batch-check").splitlines()]
        if any(len(size) != 3 for size in sizes) or sum(int(size[2]) for size in sizes) > MAX_EXPORT:
            raise not_checked("its files are missing or too large to check", "Commit fewer files at a time.")
        out, found, at = batch("--batch"), {}, 0
        while at < len(out):
            end = out.index(b"\n", at)
            sha, _, size = out[at:end].split()
            found[sha.decode()] = out[end + 1:end + 1 + int(size)]
            at = end + 2 + int(size)
        return found


def read_options(words):
    """Reads the words after git commit as git does: ({option: value}, [the other words]). The value is True for an
    option without one, None when --no-... takes it back. "help" is there when git only prints its help."""
    got, others, i = {}, [], 0

    def value(name):
        nonlocal i
        if i >= len(words) or isinstance(words[i], _Filled):
            raise not_checked("an option of it has no value that is known now", "Write the value out.")
        i += 1
        return words[i - 1]

    while i < len(words):
        word = words[i]
        i += 1
        if word in ("--", "--end-of-options"):
            return got, others + words[i:]
        if len(word) < 2 or word[0] != "-":
            others.append(word)
        elif word[1] == "-":
            name, eq, rest = word[2:].partition("=")
            like = {name} & set(_LONG) or {full for full in _LONG if full.startswith(name)}
            if name in ("help", "help-all"):
                got["help"] = True
                continue
            if len(like) != 1:
                raise not_checked("it has an option that rk-guard does not know", "Write it out, or leave it away.")
            name = _LONG[like.pop()]
            if name[0] == "!":
                got[name[1:]] = None
            else:
                got[name] = rest if eq else value(name) if name in _VALUED else True
        else:
            for k in range(1, len(word)):
                if word[k] == "h":
                    got["help"] = True
                    break
                name = _SHORT.get(word[k])
                if name is None:
                    raise not_checked("it has an option that rk-guard does not know", "Leave it away.")
                if name in _VALUED or name in _MAYBE:
                    got[name] = word[k + 1:] or (True if name in _MAYBE else value(name))
                    break
                got[name] = True
    return got, others
