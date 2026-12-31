#!/usr/bin/env python3
"""
rk-guard: says what the git and GitHub commands in the text of one Bash call do. It changes nothing.

Call(text, folder, env).doors() lists the steps that only the owner may take (see Door):
  push      a push that reaches main or master, or a write to them through the GitHub API
  force     a push that can throw commits away
  merge     a merge of a pull request or of branches on GitHub
  settings  a change of a repository's settings or of its protection
  unknown   one of these that may happen: what the command aims at is not in the text
tool_doors(name, given) does the same for one call of a GitHub connector tool.

rk_shell.py, next to this file, finds the commands in the text. When a push needs the current branch or the push
settings, git is asked for them; no other command starts anything. The rules for git follow what git really did in
test repositories (REG-067).

It does not see a script file (bash run.sh), code in another language (python3 -c ...), an alias of gh, or a program
that pushes by itself. Python 3.8+, standard library only. rk_guard.py loads it for the Bash calls that need it.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import stat
import subprocess
import time
from urllib.parse import parse_qsl, unquote


def load(name):
    """A part of the hook, from the folder this file is in. A compiled copy that was cut off does not count."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), name + ".py")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    try:
        code = spec.loader.get_code(name)
    except Exception:
        code = spec.loader.source_to_code(spec.loader.get_data(path), path)
    exec(code, module.__dict__)
    return module


sh = load("rk_shell")
UNKNOWN, BRANCH = sh.UNKNOWN, sh.BRANCH

BUDGET_S = 5.0      # for all questions to git about one text
ASK_S = 3.0         # for one of them
MAX_FILE = 1 << 20  # a larger file is not read
PROTECTED = ("main", "master")
_MAIN = frozenset(front + name for name in PROTECTED for front in ("", "heads/", "refs/heads/"))

_PUSH_LONG = tuple("--" + name for name in (
    "all branches mirror tags delete dry-run porcelain force force-with-lease force-if-includes recurse-submodules "
    "thin receive-pack exec set-upstream progress prune no-verify verify follow-tags signed atomic push-option ipv4 "
    "ipv6 verbose quiet repo stdin remote").split())
_PUSH_VALUED = frozenset("-o --push-option --repo --receive-pack --exec --recurse-submodules --remote".split())
_SUBTREE_VALUED = frozenset("-P --prefix -m --message -b --branch --annotate --onto".split())
_TELLS = ("--create", "--force-create", "--force", "--move", "--copy", "--track", "--set-upstream-to")
_GIT_ENV = re.compile(r"GIT_(?:DIR|WORK_TREE|COMMON_DIR|NAMESPACE|CONFIG_\w+)|HOME|XDG_CONFIG_HOME")
_ASKED = (r"^(alias\..*|push\.default|remote\.pushdefault|remote\..*\.(push|mirror|url)"
          r"|branch\..*\.(merge|remote|pushremote)|branch\.autosetupmerge)$")
_ASKED_RE = re.compile(_ASKED, re.I)
# The settings that decide what is pushed.
_AIMS = re.compile(r"push\.default|remote\..*\.(?:push|mirror)|branch\.(?:.*\.merge|autosetupmerge)", re.I)
_COMMIT = re.compile(r"(?:^|[;&|\n`(\s])git\s+(?:-[^\s]+\s+)*commit\b")  # the gate for commits before REG-058
# Words of a text that can make a repository where there is none yet.
_MAKES = re.compile(r"\b(?:clone|init|worktree|submodule|fork|create|cp|mv|rsync|tar|unzip|ln)\b")

_GH_VALUED = frozenset("-R --repo --hostname".split())
# The options of a plain `gh pr merge`. With another one, such as --admin or --auto, it does more than that.
_MERGE_VALUED = frozenset("-R --repo -t --subject -b --body -F --body-file -A --author-email "
                          "--match-head-commit".split())
_MERGE_ALONE = frozenset("-m --merge -s --squash -r --rebase -d --delete-branch".split())
_REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9._-]+")
_PULL_LINK = re.compile(r"https://github\.com/([^/\s]+/[^/\s]+)/pull/([0-9]+)/?", re.I)
_PULL_MERGE = re.compile(r"(?:https://api\.github\.com)?/?repos/([^/]+/[^/]+)/pulls/([0-9]+)/merge", re.I)
_SERVER = re.compile(r"\bGH_(?:HOST|REPO|CONFIG_DIR)\b")  # a text with one of these can mean another GitHub
_API_VALUED = frozenset("-X --method -f --raw-field -F --field -H --header --hostname --input -q --jq -t --template -p "
                        "--preview --cache".split())
_CREATE_VALUED = frozenset("-s --source -d --description -h --homepage -t --team -p --template -g --gitignore -l "
                           "--license -r --remote".split())
_CURL_VALUED = frozenset((
    "-A -b -c -C -d -D -e -E -F -H -K -m -o -P -Q -r -t -T -u -U -w -x -X -y -Y -z --request --data --data-raw "
    "--data-ascii --data-binary --data-urlencode --json --form --form-string --upload-file --url --header --user "
    "--output --config --variable --user-agent --cookie --cookie-jar --max-time --connect-timeout --retry "
    "--retry-delay --retry-max-time --proxy --referer --write-out --cacert --cert --key --resolve --dump-header "
    "--range").split())
_CURL_SETS = re.compile(r"(\\[{}\[\]]|\{(?:\\.|[^\\{}\[\]])+\}|\[[\w\0]+-[\w\0]+(?::[\d\0]+)?\])", re.S)
_CURL_DATA = ("-d", "--data", "--data-raw", "--data-ascii", "--data-binary", "--data-urlencode", "--json")
_WGET_VALUED = frozenset("-a -A -B -D -e -i -I -l -o -O -P -Q -R -t -T -U -w -X --method --body-data --body-file "
                         "--post-data --post-file --header --output-document --user-agent".split())
_WGET_LONG = ("--method", "--body-data", "--body-file", "--post-data", "--post-file")
_HTTPIE_VALUED = frozenset("-a --auth -A --auth-type -o --output -p --print --session --session-read-only --timeout "
                           "--raw --proxy --verify --cert --cert-key --style -s".split())
_HTTPIE_ITEM = re.compile(r"([^=:@]+)(==|:=@|:=|=@|=|:|@)(.*)", re.S)

# Places in the REST API that can follow repos/OWNER/NAME. * is one word, > one word or more.
_SETTINGS = (
    ("PATCH DELETE", ""), ("POST", "transfer"), ("POST", "branches/>/rename"),
    ("POST PUT PATCH DELETE", "branches/>/protection"), ("POST PUT PATCH DELETE", "branches/>/protection/>"),
    ("POST PUT PATCH DELETE", "rulesets"), ("POST PUT PATCH DELETE", "rulesets/*"),
    ("PUT PATCH POST DELETE", "actions/permissions"), ("PUT PATCH POST DELETE", "actions/permissions/>"),
    ("POST PUT PATCH DELETE", "actions/policies"), ("POST PUT PATCH DELETE", "actions/policies/*"),
    ("PUT DELETE", "environments/*"), ("PUT DELETE", "environments/*/*"),  # the name can hold a /
    ("POST", "environments/>/deployment-branch-policies"),
    ("PUT DELETE", "environments/>/deployment-branch-policies/*"),
    ("POST", "environments/>/deployment_protection_rules"),
    ("DELETE", "environments/>/deployment_protection_rules/*"),
    ("PUT DELETE", "collaborators/*"), ("PATCH DELETE", "invitations/*"),
    ("POST", "keys"), ("DELETE", "keys/*"), ("POST", "hooks"),
    ("PATCH DELETE", "hooks/*"), ("PATCH", "hooks/*/config"), ("POST", "tags/protection"),
    ("DELETE", "tags/protection/*"), ("PUT DELETE", "immutable-releases"), ("PUT DELETE", "vulnerability-alerts"),
    ("PUT DELETE", "automated-security-fixes"), ("PUT DELETE", "private-vulnerability-reporting"),
)
_ORG_SETTINGS = tuple(("POST PUT PATCH DELETE", "orgs/*/" + place) for place in (
    "rulesets", "rulesets/*", "actions/permissions", "actions/permissions/>", "actions/policies", "actions/policies/*"))
_MERGES = (("PUT POST", "pulls/>/merge"), ("PUT POST", "pulls/>/merge-async"), ("PUT POST", "pulls/>/auto_merge"),
           ("POST", "merges"))
_WRITES = (("PUT DELETE", "contents/>"), ("POST", "merge-upstream"), ("PATCH DELETE", "git/refs/heads/>"),
           ("POST", "code-scanning/alerts/>/autofix/commits"))
_AFTER_NAME = frozenset((
    "pulls merges merge-upstream git contents branches rulesets actions environments collaborators keys hooks tags "
    "transfer immutable-releases vulnerability-alerts automated-security-fixes private-vulnerability-reporting issues "
    "comments commits compare releases labels milestones topics pages deployments statuses check-runs check-suites "
    "dispatches forks assignees code-scanning secret-scanning dependabot autolinks invitations notifications "
    "subscription generate").split())
_HARMLESS = frozenset((  # the last word of a place where nothing of this can happen
    "comments replies reviews labels assignees requested_reviewers reactions statuses dispatches rerun "
    "rerun-failed-jobs cancel events lock deployments check-runs check-suites issues forks subscription").split())

_GRAPHQL_DATA = re.compile(r'"""(?:[^"\\]|\\.|"(?!""))*"""|"(?:[^"\\\n]|\\.)*"|#[^\n]*', re.S)
_GRAPHQL_MERGE = re.compile(r"\b(?:mergePullRequest|enablePullRequestAutoMerge|enqueuePullRequest|mergeBranch)\b")
_GRAPHQL_SETTINGS = re.compile(
    r"\b(?:(?:create|update|delete)(?:BranchProtectionRule|RepositoryRuleset|Environment)"
    r"|(?:update|delete|archive|unarchive|transfer)Repository\w*)\b")
_GRAPHQL_MOVE = re.compile(r"\b(?:updateRefs?|deleteRef)\b")
_GRAPHQL_BRANCH = re.compile(r"\bbranchName\s*:\s*(?:\"([^\"]*)\"|\$(\w+))")
_GRAPHQL_NAME = re.compile(r"\bname\s*:\s*(?:\"([^\"]*)\"|\$(\w+))")


class Door:
    """One step that only the owner may take.

    kind  push, force, merge, settings or unknown
    code  PUSH, MERGE or SETTINGS. For unknown: the strictest thing that it may be
    what  a few words for the message. Never a URL or a header, which can hold a token
    aim   (number, owner/name) of the pull request, when the text says it and the step is a plain merge, else None"""

    __slots__ = ("kind", "code", "what", "aim")

    def __init__(self, kind, code, what, aim=None):
        self.kind, self.code, self.aim = kind, code, aim
        self.what = what.replace(UNKNOWN, "?").replace(BRANCH, "?")[:120]


def _split(args, valued=frozenset(), long=()):
    """Splits ARGS into (the other words, [(option, value)]). Options may stand anywhere. A shorter form of one of the
    options in LONG counts as that option."""
    others, got, i = [], [], 0
    while i < len(args):
        word = args[i]
        i += 1
        if len(word) < 2 or word[0] != "-":
            others.append(word)
        elif word[1] == "-":
            name, eq, value = word.partition("=")
            like = [o for o in long if o.startswith(name)] if name != "--" else []
            name = like[0] if len(like) == 1 and name not in long else name
            if not eq and name in valued and i < len(args):
                value, i = args[i], i + 1
            got.append((name, value))
        else:
            for k in range(1, len(word)):
                name = "-" + word[k]
                if name in valued:
                    value = word[k + 1:]
                    if not value and i < len(args):
                        value, i = args[i], i + 1
                    got.append((name, value))
                    break
                got.append((name, ""))
    return others, got


def _last(got, *names):
    """The value of the last of the options NAMES, or None."""
    return next((value for option, value in reversed(got) if option in names), None)


def _main(name):
    """2 when a push to NAME reaches main or master, 1 when it may, because a piece of it is not known, else 0."""
    pattern = re.compile(".*".join(re.escape(piece) for piece in re.split("[*\0]+", name)), re.S)
    return (1 if UNKNOWN in name else 2) if any(pattern.fullmatch(main) for main in _MAIN) else 0


def _addresses(address):
    """The addresses that curl makes of one: {a,b} and [1-3] stand for several."""
    out = [""]
    for k, piece in enumerate(_CURL_SETS.split(address)):
        if k % 2 and piece[0] == "{":
            choices = [re.sub(r"\\(.)", r"\1", c, flags=re.S)
                       for c in re.findall(r"((?:\\.|[^\\,])*),", piece[1:-1] + ",", re.S)]
        else:
            choices = [piece] if not k % 2 else [piece[1]] if piece[0] == "\\" else [UNKNOWN]
        out = [a + b for a in out for b in (choices if len(out) * len(choices) <= 64 else [UNKNOWN])]
    return out


def _aim(numbers, names):
    """The pull request that a merge names, (number, owner/name), or None when that is not clear. NUMBERS, NAMES: each
    way in which the text gives them."""
    names = {re.sub(r"^(?:https://)?github\.com/", "", name, flags=re.I).lower() for name in names}
    number, name = "".join(numbers), "".join(names)
    clear = len(numbers) == len(names) == 1 and re.fullmatch("[0-9]{1,7}", number) and _REPO.fullmatch(name)
    return (str(int(number)), name) if clear else None


def _bare(text):
    """TEXT without its quotes and backslashes, and with one space between the words of a line."""
    return re.sub("[ \t]+", " ", re.sub(r"['\"\\]", "", text.replace("\\\n", " ")))


def _named(key, value, name=""):
    """The texts that KEY has somewhere in the VALUE of a JSON text, or in a field such as input[KEY]."""
    if isinstance(value, str):
        return [value] if re.split(r"[\[\]]+", name.rstrip("]"))[-1] == key else []
    items = value.items() if isinstance(value, dict) else [(name, v) for v in value] if isinstance(value, list) else ()
    return [text for name, item in items for text in _named(key, item, name)]


def _fits(place, route):
    """Whether PLACE is what ROUTE describes."""
    return re.fullmatch("".join({"*": "[^/]+", ">": ".+"}.get(c) or re.escape(c) for c in route), place, re.S)


def _may_fit(place, route):
    """Whether PLACE can become what ROUTE describes when the shell fills in the unknown pieces."""
    seen, todo = set(), [(0, 0)]
    while todo:
        i, j = todo.pop()
        if (i, j) in seen:
            continue
        seen.add((i, j))
        if i == len(place) and j == len(route):
            return True
        if i < len(place) and place[i] == UNKNOWN:
            todo.append((i + 1, j))
            if j < len(route):
                todo.append((i, j + 1))
        elif i < len(place) and j < len(route) and place[i] == route[j]:
            todo.append((i + 1, j + 1))
        if j < len(route) and route[j] in "*>":
            todo.append((i, j + 1))
            if i < len(place) and (place[i] != "/" or route[j] == ">"):
                todo.append((i + 1, j))
    return False


def _path(address):
    """The path of an address without its query, its percent codes and its dots."""
    words = []
    for word in unquote(re.split(r"[?#]", address, maxsplit=1)[0]).split("/"):
        if word == "..":
            words[-1:] = []
        elif word not in ("", "."):
            words.append(word)
    return "/".join(words)


def _places(path):
    """What follows the repository in a path of the REST API, in the ways it can be read. $R in repos/$R/pulls can be
    a name or OWNER/NAME."""
    words = path.split("/")
    if words[0] == "repositories":
        return ["/".join(words[2:])]
    if UNKNOWN in words[0]:
        return ["/".join(words[1:] if words[1:2] and words[1] in _AFTER_NAME else words[3:]) if words[1:] else UNKNOWN]
    if words[0] != "repos" or len(words) < 2:
        return []
    short = UNKNOWN in words[1] and (len(words) == 2 or words[2] in _AFTER_NAME)
    rest = words[2 if short else 3:]
    return ["/".join(rest)] if rest or UNKNOWN not in words[-1] else ["", UNKNOWN]


class Body:
    """What a request sends. SHOWN: whether the text shows all of it."""

    __slots__ = ("fields", "shown")

    def __init__(self, fields=None, shown=True):
        self.fields, self.shown = fields or {}, shown

    def get(self, name):
        """The value of a field as a text, None when it is not sent, UNKNOWN when nobody knows."""
        if name not in self.fields:
            return None if self.shown else UNKNOWN
        value = self.fields[name]
        return value if value is None or isinstance(value, str) else json.dumps(value)


def _json(text):
    """The Body that a JSON text is."""
    try:
        fields = json.loads(text, strict=False) if text is not None else None
    except ValueError:
        fields = None
    return Body(fields) if isinstance(fields, dict) else Body(shown=False)


class Repos:
    """Asks git about repositories, each question once. HERE: whether they are on this machine. Elsewhere no branch is
    known, and the settings count as git's own."""

    def __init__(self, env, here=True):
        self.here = here
        self.env = {k: v for k, v in env.items() if k != "GIT_CONFIG" and not k.startswith("GIT_TRACE")}
        self.env["GIT_OPTIONAL_LOCKS"] = "0"
        self.spent, self.answers, self.tops = 0.0, {}, {}

    def ask(self, folder, options, env, *words):
        """(exit code, output) of one git command that only reads, or None when there is no answer in time."""
        key = (folder, options, env, words)
        if not self.here:
            return None
        if key not in self.answers:
            start, self.answers[key] = time.monotonic(), None
            left = min(ASK_S, BUDGET_S - self.spent)
            if left > 0:
                try:
                    p = subprocess.run(["git", "-C", folder, *options, *words], capture_output=True, text=True,
                                       errors="replace", timeout=left, stdin=subprocess.DEVNULL,
                                       env={**self.env, **dict(env)})
                    self.answers[key] = p.returncode, p.stdout
                except (OSError, ValueError, subprocess.SubprocessError):  # ValueError: a word holds UNKNOWN
                    pass
            self.spent += time.monotonic() - start
        return self.answers[key]

    def top(self, folder):
        """The top folder of the repository that FOLDER is in, or None."""
        if not self.here:
            return None
        if folder not in self.tops:
            up = os.path.dirname(folder)
            self.tops[folder] = (folder if os.path.lexists(os.path.join(folder, ".git")) else
                                 self.top(up) if up != folder else None)
        return self.tops[folder]

    def branch(self, folder, options=(), env=()):
        """The branch that is checked out there, "" for none, UNKNOWN when git does not say."""
        got = self.ask(folder, options, env, "symbolic-ref", "-q", "HEAD")
        if got is None or got[0] not in (0, 1):
            return UNKNOWN
        ref = got[1].strip("\n")
        return ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else UNKNOWN if ref else ""

    def has_branch(self, folder, name):
        """Whether git checkout NAME switches to a branch there."""
        if name in PROTECTED:
            return True
        got = self.ask(folder, (), (), "for-each-ref", "--format=%(refname)", "refs/heads", "refs/remotes")
        return got is None or got[0] != 0 or any(
            ref == "refs/heads/" + name or ref.startswith("refs/remotes/") and ref.endswith("/" + name)
            for ref in got[1].splitlines())

    def settings(self, folder, options=(), env=()):
        """The settings a push looks at, {key: [values]}, or None when there is no answer in time."""
        got = self.ask(folder, options, env, "config", "--null", "--get-regexp", _ASKED)
        if got is None:
            return None if self.here else {}
        found = {}
        for item in got[1].split("\0") if got[0] == 0 else ():
            key, eq, value = item.partition("\n")
            if key:
                found.setdefault(key, []).append(value if eq else "true")
        return found


class Call:
    """The text of one Bash call that starts in FOLDER with the environment ENV. FOLDER is None when it runs on another
    machine. REPOS: what git has already said. The text is then read as zsh reads it."""

    def __init__(self, text, folder, env, repos=None):
        here = folder is not None
        self.text, self.env = text, env
        self.folder = sh.join_folder(None, folder or "/") or os.path.normpath(folder) if here else None
        self.repos, self.zsh = repos or Repos(env, here), repos is not None
        self.makes = _MAKES.search(text) is not None
        self.around = {}       # for a folder that is not there: the one around it that is
        known = {k: v for k, v in env.items() if here and (k in ("HOME", "CDPATH") or k.startswith("GIT_"))}
        self.script = sh.read(text, self.folder, known, os.path.isdir, self.top, self.repos.has_branch, self.alias,
                              self.zsh)
        self.new = []          # the folders in which the text makes a repository
        self.switches = False  # whether the text may switch a branch
        self.changes = False   # whether it changes a setting that decides what is pushed
        self.tracks = 0        # whether it may give a branch another upstream: 2 yes, 1 with branch.autoSetupMerge
        self.asked = []        # the commands that print the name of the current branch
        for command in self.script.commands:
            self.notice(command)

    # ---- the commits (rk_commit.py)

    def names_commit(self):
        """How often the words git commit stand where a shell may run them, also in a program that is not known."""
        return len(_COMMIT.findall(self.script.masked))

    def may_commit(self):
        """Whether the text may run a git commit on this machine. Without one rk_commit.py is not needed at all."""
        if self.folder is None:
            return False
        calls = [sh.git_call(c) for c in self.script.commands if not c.away]
        return any(call and (call.sub in ("commit", "commit-tree") or sh.may_be(call.sub, "commit")
                             or UNKNOWN in call.sub and "commit" in call.rest)
                   for call in calls) or self.names_commit() > 0 or not self.script.sure and "commit" in self.text

    def commits(self):
        """The commits of the text, ready to be checked."""
        return load("rk_commit").Commits(self, sh, _split)

    # ---- texts that only read (rk_reads.py)

    def reads(self, home):
        """"" when the text only reads, else a few words on what may change something. HOME: the folder that holds the
        records of the session. On a Mac zsh runs the text, so what zsh would do counts too."""
        why = load("rk_reads").Reads(self, sh, _split, home).why()
        if why or not self.script.differs or self.zsh:
            return why
        return Call(self.text, self.folder, self.env, self.repos).reads(home)

    def shown(self, wanted, output):
        """Which of the files WANTED, {name: path}, the text prints: see shown() in rk_recovery.py."""
        return load("rk_recovery").shown(sh, self.script, wanted, output)

    # ---- what the shell reader asks

    def there(self, folder):
        """FOLDER, or for one that the text still has to make the folder around it. None when nobody knows."""
        if folder is None or not self.repos.here or os.path.isdir(folder):
            return folder
        if self.makes:
            return None
        missing = []
        while folder not in self.around and not os.path.isdir(folder):
            self.around[folder] = folder  # ends the search where a folder is its own parent
            missing.append(folder)
            folder = os.path.dirname(folder)
        folder = self.around.get(folder, folder)
        self.around.update(dict.fromkeys(missing, folder))
        return folder

    def top(self, folder):
        folder = self.there(folder)
        return self.repos.top(folder) if folder else None

    def alias(self, folder, name):
        settings = self.repos.settings(self.there(folder) or self.folder) or {}
        return settings.get("alias." + name, settings.get(f"alias.{name}.command", [None]))[-1]

    # ---- what else the text does to repositories

    def notice(self, command):
        call = sh.git_call(command)
        if not call:
            words = [w for w in command.args[1:] if w[:1] != "-"]
            if sh.base_name(command.args[0]) == "gh" and words[:1] == ["repo"]:
                self.new += self.made(command.folders, words[2:])
            return
        names, got = _split(call.rest, frozenset(["-u", "--set-upstream-to"] if call.sub == "branch" else ()),
                            ("--set-upstream",) if call.sub in ("fetch", "pull") else _TELLS)
        given = {o for o, _ in got}
        folders = self.where(command, call)[0]
        if call.sub in ("clone", "init"):
            self.new += self.made(folders, names) if names else folders
        elif call.sub == "config":
            keys = [w for w in names if UNKNOWN in w or _AIMS.fullmatch(w)]
            reads = names[:1] in (["get"], ["list"]) or len(names) < 2 and not any(o.startswith("--un") for o in given)
            self.changes = self.changes or bool(keys) and not reads
        elif call.sub == "remote":
            self.changes = self.changes or any(o.startswith("--mirror") for o in given)
        elif call.sub in ("checkout", "switch", "worktree", "rebase", "stash", "symbolic-ref", "bisect", "branch"):
            self.switches = self.switches or call.sub != "branch" or bool(given & {"-m", "-M", "--move"})
            makes = given & {"-b", "-B", "-c", "-C", "--create", "--force-create"} or call.sub in ("branch", "worktree")
            start = len(names) > {"worktree": 3}.get(call.sub, 1)  # git checkout -b topic origin/main
            if given & {"-t", "--track", "-u", "--set-upstream-to"} or makes and (
                    start or call.sub == "branch" and given & {"-m", "-M", "--move", "-c", "-C", "--copy"}):
                self.tracks = 2
            elif makes:
                self.tracks = max(self.tracks, 2 if "branch.autosetupmerge" in call.config else 1)
        elif call.sub in ("fetch", "pull") and "--set-upstream" in given:
            self.tracks = 2
        if "--show-current" in given or "--abbrev-ref" in given or call.sub == "symbolic-ref":
            self.asked.append((command, call))

    def made(self, folders, names):
        """The folders that git clone or git init can make for these words."""
        out = []
        for folder in folders:
            for name in names:
                short = sh.base_name(name.rstrip("/"))
                bare = short[:-4] if short.endswith(".git") else short
                out += [sh.join_folder(folder, w) for w in (name, short, bare)]
        return [f for f in out if f]

    # ---- one git command

    def where(self, command, call):
        """How a git command finds its repository: (its folders, its options, its environment, whether its settings
        are known). A folder is None when only the shell will know it."""
        folders = []
        for folder in command.folders:
            for path in call.folders:
                folder = sh.join_folder(folder, path)
            folders.append(folder)
        options, sure = [], not self.changes
        for option, value in sh.options(command.args, sh.GIT_VALUED)[1]:
            if option in ("-c", "--config-env"):
                key = value.partition("=")[0]
                if UNKNOWN in key or _ASKED_RE.match(key) and (UNKNOWN in value or option != "-c"):
                    sure = False
                elif UNKNOWN not in value and option == "-c":
                    options += ["-c", value]
            elif option in ("--git-dir", "--work-tree"):
                options.append(f"{option}={value}")
        env = {k: v for k, v in command.env.items() if _GIT_ENV.fullmatch(k)}
        sure = sure and not any(UNKNOWN in v for k, v in env.items() if "CONFIG" in k or k == "HOME")
        return folders, tuple(options), tuple(sorted(env.items())), sure

    def checked_out(self, folder, options=(), env=()):
        """The branch that is checked out in FOLDER now, "" for none, UNKNOWN when nobody knows."""
        folder = self.there(folder)
        if folder is None or any(folder == new or folder.startswith(new + "/") for new in self.new):
            return UNKNOWN
        return self.repos.branch(folder, options, env)

    def current(self, command, call):
        """The branches that may be checked out when a git command runs: "" for none, UNKNOWN for not known."""
        folders, options, env, _ = self.where(command, call)
        names = command.branches
        if call.git_dir or "GIT_DIR" in command.env:  # another repository than the one of the folder
            names = (BRANCH, UNKNOWN) if self.switches else (BRANCH,)
        out = []
        for name in names:
            if BRANCH in name:
                out += [name.replace(BRANCH, self.checked_out(f, options, env)) for f in folders]
            else:
                out.append(name)
        return list(dict.fromkeys(out))

    def fill(self, word):
        """WORD with the name of the current branch in it, in each way that it may turn out."""
        if BRANCH not in word:
            return [word]
        names = [name for command, call in self.asked for f in self.where(command, call)[0]
                 for name in [self.checked_out(f, *self.where(command, call)[1:3])]]
        return [word.replace(BRANCH, name) for name in dict.fromkeys(names or [UNKNOWN])]

    def settings(self, command, call):
        """The settings a push looks at, for each folder it may run in. None where nobody knows them."""
        folders, options, env, sure = self.where(command, call)
        return [self.repos.settings(self.there(f) or self.folder, options, env) for f in folders] if sure else [None]

    def remotes(self, command, call):
        names = {"origin", "upstream"}
        for settings in self.settings(command, call):
            names.update(key.split(".", 1)[1].rpartition(".")[0] for key in settings or () if key.startswith("remote."))
        return names

    def git(self, command, call):
        """The doors of one git command."""
        sub, rest = call.sub.lower(), call.rest
        if UNKNOWN in sub:  # git $OPTIONS push, git $DO
            k = next((k for k, word in enumerate(rest) if word == "push"), None)
            if k is not None:
                call.sub, call.rest = "push", rest[k + 1:]
                return self.push(command, call)
            named = any(max(map(_main, self.fill(w.lstrip("+").rpartition(":")[2]))) == 2 for w in rest)
            return [Door("unknown", "PUSH", "git ? " + " ".join(rest))] if named or "--force" in rest else []
        if sub == "push":
            others = _split(rest, _PUSH_VALUED, _PUSH_LONG)[0]
            if (UNKNOWN in sh.base_name(command.args[0]) and len(others) == 1
                    and others[0] not in self.remotes(command, call)):
                return []  # $DOCKER push IMAGE
            return self.push(command, call)
        if sub in ("send-pack", "http-push"):
            return self.push(command, call, plain=True)
        if sub == "subtree":
            others = _split(rest, _SUBTREE_VALUED)[0]
            if others[:1] == ["push"] and len(others) > 2:
                return self.results(self.refspec(command, call, others[2]))
        return []

    def results(self, found):
        """The doors for [(whether main gets it: 2 yes, 1 maybe, 0 no; whether it is forced; words for the message)]."""
        best = max((level for level, _, _ in found), default=0)
        kind = "push" if best == 2 else "unknown"
        doors = [Door(kind, "PUSH", what) for level, _, what in found if level == best > 0]
        return doors + [Door("force", "PUSH", what) for _, forced, what in found if forced]

    def push(self, command, call, plain=False):
        """The doors of one git push. PLAIN: git send-pack, which knows no settings."""
        others, got = _split(call.rest, _PUSH_VALUED, _PUSH_LONG)
        given = {o for o, _ in got}
        remote, specs, found = others[0] if others else _last(got, "--repo"), others[1:], []
        # Words that are not in the text can be anything: git push $ARGS, git push $OPTIONS origin topic, xargs.
        if command.open or "--stdin" in given or any(UNKNOWN in o for o in given) or remote == UNKNOWN and (
                not specs or specs[0] in self.remotes(command, call)):
            found.append((1, False, "git push ?"))
        elif not specs and not given & {"--tags", "--all", "--branches", "--mirror", "-d", "--delete"}:
            found += [(2, False, "git push of every branch")] if plain else self.default(command, call, remote)
        if given & {"--all", "--branches"}:
            found.append((2, False, "git push of every branch"))
        if any(o in ("-f", "--mirror") or o.startswith("--fo") and not "--follow-tags".startswith(o) for o in given):
            found.append((0, True, "git push --force"))
        tag = False
        for spec in specs:
            if tag or spec == "tag":  # git push origin tag v1
                tag = not tag
            elif given & {"-d", "--delete"}:
                found.append((max(map(_main, self.fill(spec))), False, "git push --delete " + spec))
            else:
                found += self.refspec(command, call, spec, None if plain else remote)
        return self.results(found)

    def refspec(self, command, call, spec, remote=None):
        """What one refspec pushes. REMOTE: its settings can send a branch without a target elsewhere."""
        forced = spec.startswith("+")
        name = spec[forced:]
        what = "git push " + spec
        if name in ("", ":"):
            return [(2, forced, "git push of every branch that both sides have")]
        target = name.rpartition(":")[2]
        if ":" in name:
            return [(2 if target == "HEAD" else max(map(_main, self.fill(target))), forced, what)]
        if name in ("HEAD", "@"):
            return [(_main(now), forced, "git push " + (now or name)) for now in self.current(command, call)]
        names = self.fill(name)
        found = [(max(map(_main, names)), forced, what)]
        if remote is not None and not forced:
            for settings in self.settings(command, call):
                found += self.sent(settings, remote, names) if settings is not None else [(1, False, what)]
        return found

    def follows(self, settings):
        """Whether the text may give a branch main as its upstream."""
        return self.tracks == 2 or self.tracks == 1 and (
            settings.get("branch.autosetupmerge", [""])[-1].lower() in ("always", "inherit"))

    def sent(self, settings, remote, names):
        """Where the settings send the branches NAMES when a push names them without a target."""
        found = []
        for name in names:
            front = "" if name.startswith("refs/") else "refs/" if name.startswith("heads/") else "refs/heads/"
            full = front + name
            for key, specs in settings.items():
                if key != f"remote.{remote}.push" and not (
                        UNKNOWN in remote and re.fullmatch(r"remote\..*\.push", key)):
                    continue
                for spec in specs:
                    source, _, target = spec.lstrip("+").rpartition(":")
                    route = source.replace("*", ">")
                    hit = _fits(full, route) if UNKNOWN not in full else _may_fit(full, route)
                    if not source or not target or not hit:
                        continue
                    star = source.find("*")
                    piece = full[star:len(full) - len(source) + star + 1] if star >= 0 else ""
                    target = target.replace("*", piece if UNKNOWN not in full else UNKNOWN)
                    what = f"git push {name}, which the settings send to {target}"
                    found.append((_main(target), spec.startswith("+"), what))
            if settings.get("push.default", [""])[-1].lower() in ("upstream", "tracking"):
                aims = [v[-1] for k, v in settings.items() if k.startswith("branch.") and k.endswith(".merge")
                        and (_may_fit(name, k[7:-6]) if UNKNOWN in name else k[7:-6] == name)]
                level = max([_main(aim) for aim in aims] + [1 if self.follows(settings) else 0])
                found.append((level, False, f"git push {name}, whose upstream {'is' if level == 2 else 'may be'} main"))
        return found

    def default(self, command, call, remote):
        """What a push without a refspec pushes: what the settings say, or the current branch."""
        found = []
        for settings in self.settings(command, call):
            if settings is None:
                found.append((1, False, "git push"))
                continue

            def last(key):
                return settings.get(key, [None])[-1]

            for name in self.current(command, call):
                to = (remote or last(f"branch.{name}.pushremote") or last("remote.pushdefault")
                      or last(f"branch.{name}.remote") or "origin")
                way = (last("push.default") or "simple").lower()
                if (last(f"remote.{to}.mirror") or "false").lower() in ("true", "yes", "on", "1"):
                    found.append((0, True, "git push to a mirror"))
                elif f"remote.{to}.push" in settings:
                    for spec in settings[f"remote.{to}.push"]:
                        found += self.refspec(command, call, spec)
                elif way == "matching":
                    found.append((2, False, "git push of every branch that both sides have"))
                elif way in ("upstream", "tracking"):
                    aim = last(f"branch.{name}.merge") or UNKNOWN
                    found.append((max(_main(aim), 1 if self.follows(settings) else 0), False, f"git push to {aim}"))
                elif way != "nothing":
                    found.append((_main(name), False, f"git push of the current branch {name}"))
        return found

    # ---- gh and the GitHub API

    def one(self, command):
        """The doors of one command."""
        name, words = sh.base_name(command.args[0]).lower(), command.args[1:]
        name = name[:-4] if name.endswith(".exe") else name
        call = sh.git_call(command)
        if call and not (name == "hub" and call.sub in ("api", "delete")):
            return self.git(command, call)
        first = next((w for w in words if w[:1] != "-"), "")
        if name in ("gh", "hub") or sh.may_be(name, "gh") or UNKNOWN in name and first in ("pr", "api", "repo"):
            return self.gh(command, words, name)
        if name == "curl" or UNKNOWN in name and any("://" in w for w in words):
            return self.curl(command, words)
        if name == "wget":
            return self.wget(command, words)
        if name in ("http", "https", "xh", "xhs"):
            return self.httpie(command, words)
        return []

    def gh(self, command, words, name):
        others = _split(words, _GH_VALUED)[0]
        group, action = (others + ["", ""])[:2]
        if group == "api":
            words = list(words)
            words.remove("api")
            return self.api(command, words)
        if name == "hub":
            return [Door("settings", "SETTINGS", "hub delete")] if group == "delete" else []
        if action == "merge" and (group == "pr" or UNKNOWN in group):
            aim = self.merged(command, words) if (name, group) == ("gh", "pr") else None
            return [Door("merge" if group == "pr" else "unknown", "MERGE", f"gh {group} merge", aim)]
        if group == "pr" and UNKNOWN in action:
            return [Door("unknown", "MERGE", "gh pr " + action)]
        if group != "repo":
            return []
        if action in ("edit", "delete", "archive", "unarchive", "rename") or action == "deploy-key" and (
                others[2:3] in (["add"], ["delete"])):
            verb = others[2:3] if action == "deploy-key" else []
            return [Door("settings", "SETTINGS", " ".join(["gh repo", action, *verb]))]
        if UNKNOWN in action:
            return [Door("unknown", "SETTINGS", "gh repo " + action)]
        if action == "create":
            got = _split(words, _CREATE_VALUED)[1]
            if any(o == "--push" and v != "false" for o, v in got):
                source = _last(got, "-s", "--source") or "."
                now = [n.replace(BRANCH, self.checked_out(sh.join_folder(f, source))) for f in command.folders
                       for n in command.branches]
                what = "gh repo create --push of the current branch "
                return self.results([(_main(n), False, what + n) for n in now])
        if action == "sync":
            others, got = _split(words, frozenset("-b --branch -s --source".split()))
            branch = _last(got, "-b", "--branch")
            if len(others) > 2 or command.open:
                return self.results([(2 if branch is None else max(map(_main, self.fill(branch))),
                                      any(o == "--force" and v != "false" for o, v in got),
                                      "gh repo sync --branch " + (branch or "main"))])
        return []

    def plain(self, command):
        """Whether the text says the words of this gh command just as they are, with nothing unknown in front of them and
        nothing behind them, and they mean github.com. What a variable, a pattern or another command gives can be
        something else when it runs."""
        host, words = (self.env.get("GH_HOST") or "github.com").lower(), re.escape(_bare(" ".join(command.args)))
        return not (command.open or command.loose or _SERVER.search(self.text)) and host == "github.com" and bool(
            re.search(rf"(?:\A|[\n;&|(])[^\n;&|()$`]*{words} ?(?:\Z|[\n;&|)<>#]|[0-9]>)", _bare(self.text)))

    def merged(self, command, words):
        """The pull request that a plain `gh pr merge` merges, or None (see Door.aim)."""
        others, got = _split(words, _MERGE_VALUED)
        if not self.plain(command) or len(others) != 3 or any(o not in _MERGE_VALUED | _MERGE_ALONE for o, _ in got):
            return None
        link = _PULL_LINK.fullmatch(others[2])
        names = [value for option, value in got if option in ("-R", "--repo")]
        return _aim({link.group(2) if link else others[2]}, names + [link.group(1)] if link else names)

    def api(self, command, words):
        """gh api."""
        others, got = _split(words, _API_VALUED)
        got = [(o, v[1:] if v[:1] == "=" and o[1] != "-" else v) for o, v in got]
        address = others[0] if others else UNKNOWN if command.open else ""
        fields, shown = {}, True
        for option, value in got:
            if option in ("-f", "--raw-field", "-F", "--field"):
                key, eq, value = value.partition("=")
                shown = shown and eq == "=" and UNKNOWN not in key
                if option in ("-F", "--field") and value[:1] == "@":
                    value = self.file(command, value[1:])
                    value = UNKNOWN if value is None else value
                fields[key] = value
        source = _last(got, "--input")
        body = Body(fields, shown) if source is None else _json(self.file(command, source))
        method = _last(got, "-X", "--method") or ("GET" if source is None and not fields and shown else "POST")
        address = re.sub(r"\{(?:owner|repo|branch)\}|:(?:owner|repo|branch)\b", UNKNOWN, address)
        if not re.match(r"https?://", address, re.I):
            address = "https://api.github.com/" + address
        doors = self.request(command, method, address, body)
        merge = _PULL_MERGE.fullmatch(others[0]) if len(others) == 1 and method.upper() == "PUT" else None
        if merge and _last(got, "--hostname") is None and self.plain(command):
            for door in doors:
                door.aim = _aim({merge.group(2)}, {merge.group(1)})
        return doors

    def curl(self, command, words):
        doors, i, words = [], 0, list(words)
        for k, word in enumerate(words):
            if word.startswith("--expand-"):  # curl puts its own variables into the value: {{name}}
                words[k:k + 2] = ["--" + word[9:]] + [re.sub(r"\{\{.*?\}\}", UNKNOWN, w) for w in words[k + 1:k + 2]]
        while i <= len(words):
            j = next((k for k in range(i, len(words)) if words[k] in ("--next", "-:")), len(words))
            others, got = _split(words[i:j], _CURL_VALUED)
            i, given = j + 1, {o for o, _ in got}
            data = [(o, v) for o, v in got if o in _CURL_DATA]
            posts = (data or given & {"-F", "--form", "--form-string"}) and not given & {"-G", "--get"}
            method = _last(got, "-X", "--request") or (
                "HEAD" if given & {"-I", "--head"} else "PUT" if given & {"-T", "--upload-file"} else
                "POST" if posts else "GET")
            sent = _last(got, "-T", "--upload-file")
            if sent is not None:
                body = _json(self.file(command, sent))
            elif len(data) == 1:
                option, text = data[0]
                named = text[:1] == "@" and option != "--data-raw"
                body = _json(self.file(command, text[1:]) if named else text)
            else:
                body = Body(shown=not data and not given & {"-F", "--form", "--form-string"})
            for address in others + [v for o, v in got if o == "--url"]:
                for one in [address] if given & {"-g", "--globoff"} else _addresses(address):
                    doors += self.request(command, method, one, body)
        return doors

    def wget(self, command, words):
        others, got = _split(words, _WGET_VALUED, _WGET_LONG)
        given = {o for o, _ in got}
        method = _last(got, "--method") or ("POST" if given & {"--post-data", "--post-file"} else "GET")
        text, name = _last(got, "--body-data", "--post-data"), _last(got, "--body-file", "--post-file")
        body = _json(text if name is None else self.file(command, name)) if text or name else Body()
        return [door for address in others for door in self.request(command, method, address, body)]

    def httpie(self, command, words):
        others = _split(words, _HTTPIE_VALUED)[0]
        method = others.pop(0) if len(others) > 1 and re.fullmatch(r"[A-Za-z]+|.*\0.*", others[0], re.S) else None
        fields, shown = {}, command.stdin is None and "--raw" not in " ".join(words)
        for item in others[1:]:
            m = _HTTPIE_ITEM.fullmatch(item)
            if m and m.group(2) in ("=", ":="):
                fields[m.group(1)] = m.group(3).strip('"') if m.group(2) == ":=" else m.group(3)
            elif not m or "@" in m.group(2):
                shown = False
        method = method or ("GET" if not fields and shown else "POST")
        body = Body(fields, shown and bool(fields))  # without fields it may read one from a pipe
        return [door for address in others[:1] for door in self.request(command, method, address, body)]

    def file(self, command, name):
        """What the file NAME holds when COMMAND reads it, or None. A file that the text names twice may change."""
        if name in sh.STDIN:
            return command.stdin
        paths = {sh.join_folder(f, name) for f in command.folders}
        path = paths.pop() if len(paths) == 1 else None
        if path is None or not self.repos.here or self.text.count(sh.base_name(name)) != 1:
            return None
        try:
            about = os.stat(path)
            if not stat.S_ISREG(about.st_mode) or about.st_size > MAX_FILE:
                return None
            with open(path, encoding="utf-8", errors="replace") as f:
                return f.read()
        except OSError:
            return None

    def request(self, command, method, address, body):
        """The doors of a request to a whole address, scheme and host included."""
        host, _, path = re.sub(r"^[A-Za-z][A-Za-z0-9+.-]*://", "", address).partition("/")
        host = host.rpartition("@")[2].partition(":")[0].lower().rstrip(".")
        query = Body(dict(parse_qsl(address.partition("?")[2].partition("#")[0])))
        path = _path(path)
        if "branch" in query.fields and "branch" not in body.fields:
            body = Body({**body.fields, "branch": query.get("branch")}, body.shown)
        inner = re.search(r"(?:^|/)api/(?:v3/(.*)|(graphql))$", path, re.S)
        if inner:
            return self.rest(command, method, inner.group(1) or inner.group(2), body)
        known = re.search(r"(?:^|/)((?:repos|repositories|orgs)/.*)", path, re.S)
        if known and UNKNOWN in host + path[:known.start(1)]:  # $API/repos/...
            host, path = "api.github.com", known.group(1)
        if host == "api.github.com":
            return self.rest(command, method, path, body)
        merge = re.search(r"(?:^|/)(pulls/[^/]+/merge(?:-async)?)$", path)
        return self.rest(command, method, "repos/o/r/" + merge.group(1), body) if merge else []

    def rest(self, command, method, path, body):
        """The doors of a request to PATH of the GitHub API."""
        method = method.upper()
        if path == "graphql" or path.endswith("/graphql"):
            return self.graphql(body)
        what = f"{method} {path}"
        shown = path.replace(UNKNOWN, "x")
        if any(self.allows(methods, method) and _fits(shown, route) for methods, route in _ORG_SETTINGS):
            return [Door("settings", "SETTINGS", what)]
        for place in _places(path):
            doors = self.at(method, place, body, what)
            if doors:
                return doors
        return []

    @staticmethod
    def allows(methods, method):
        return UNKNOWN in method or method in methods.split()

    def at(self, method, place, body, what):
        """The doors of a writing request to PLACE of a repository."""
        def fits(routes):
            shown = place.replace(UNKNOWN, "x")
            return next((r for methods, r in routes if self.allows(methods, method) and _fits(shown, r)), None)

        def pushes(branch, forced="false"):
            level = 2 if branch is None else max(map(_main, self.fill(branch)))
            found = self.results([(level, forced == "true", what)])
            return found or ([Door("unknown", "PUSH", what)] if forced == UNKNOWN else [])

        if fits(_SETTINGS) is not None:
            return [Door("settings", "SETTINGS", what)]
        merge = fits(_MERGES)
        if merge == "merges":  # it merges into "base"
            base = body.get("base")
            return [] if base and _main(base) == 0 else [Door("merge", "MERGE", what)]
        if merge:
            return [Door("merge", "MERGE", what)]
        write = fits(_WRITES)
        if write == "git/refs/heads/>":
            force = "false" if method == "DELETE" else body.get("force") or "false"
            return pushes(place[len("git/refs/heads/"):], force)
        if write:
            return pushes(body.get("target_ref" if "autofix" in write else "branch"))
        if place == "git/refs" and self.allows("POST", method):  # it makes a branch
            return pushes(body.get("ref") or "") if _main(body.get("ref") or "") == 2 else []
        if UNKNOWN not in place or place.rpartition("/")[2] in _HARMLESS:
            return []
        for code, routes in (("SETTINGS", _SETTINGS), ("PUSH", _WRITES), ("MERGE", _MERGES)):
            if any(self.allows(methods, method) and _may_fit(place, route) for methods, route in routes):
                return [Door("unknown", code, what)]
        return []

    def graphql(self, body):
        """The doors of a GraphQL request."""
        query = body.get("query")
        if query is None:
            return []
        bare = _GRAPHQL_DATA.sub(" ", query)
        if "mutation" not in bare:
            hidden = bare.strip()[:1] == UNKNOWN
            return [Door("unknown", "SETTINGS", "a GraphQL query that the text does not show")] if hidden else []
        doors = [Door("settings", "SETTINGS", "GraphQL " + name) for name in _GRAPHQL_SETTINGS.findall(bare)]
        doors += [Door("merge", "MERGE", "GraphQL " + name) for name in _GRAPHQL_MERGE.findall(bare)]
        doors += [Door("unknown", "PUSH", "GraphQL " + name) for name in _GRAPHQL_MOVE.findall(bare)]

        sent = body.fields.get("variables")
        sent = _json(sent).fields if isinstance(sent, str) else sent if isinstance(sent, dict) else {}
        fields = {**body.fields, **sent}

        def values(pattern, key):
            """The values of KEY in the query, in its variables and in the objects that they hold."""
            named = [a if not b else fields.get(b) for a, b in pattern.findall(query)] + _named(key, fields)
            return [value if isinstance(value, str) and value else UNKNOWN for value in named or [UNKNOWN]]

        if re.search(r"\bcreateCommitOnBranch\b", bare):
            doors += self.results([(_main(b), False, "GraphQL createCommitOnBranch on " + b)
                                   for b in values(_GRAPHQL_BRANCH, "branchName")])
        if re.search(r"\bcreateRef\b", bare) and any(_main(name) == 2 for name in values(_GRAPHQL_NAME, "name")):
            doors.append(Door("push", "PUSH", "GraphQL createRef"))
        if not doors and UNKNOWN in bare:
            doors.append(Door("unknown", "SETTINGS", "a GraphQL mutation that the text does not show"))
        return doors

    # ---- the whole text

    def wipes(self):
        """Whether the text deletes everything: rm -r of the top folder, or of all that is in it."""
        for command in self.script.commands:
            names, got = _split(command.args[1:], long=("--recursive",))
            paths = [sh.join_folder(folder, name) or "?" for folder in command.folders for name in names]
            name = sh.base_name(command.args[0])
            if (name == "rm" or sh.may_be(name, "rm")) and {"-r", "-R", "--recursive"} & {o for o, _ in got} and any(
                    not path.strip("/.*") for path in paths):
                return True
        return False

    def doors(self):
        """Every door in the text. On a Mac zsh runs it, so what zsh would do counts too."""
        found = [door for command in self.script.commands for door in self.one(command)]
        if not self.script.sure:
            found += self.words()
        if self.script.differs and not self.zsh:
            found += Call(self.text, self.folder, self.env, self.repos).doors()
        return list({(door.kind, door.what, door.aim): door for door in reversed(found)}.values())[::-1]

    def words(self):
        """For a text that the shell reader cannot follow: what its words say that it may do."""
        text = re.sub(r"['\"\\]", "", self.text)
        github = re.search(r"\b(?:gh|hub|curl|wget|https?|xhs?|api)\b", text)
        doors = []
        if github and re.search(r"protection|ruleset|\brepo\s+(?:edit|delete|archive|unarchive|rename)\b", text, re.I):
            doors.append(Door("unknown", "SETTINGS", "a change of the repository's settings"))
        if re.search(r"\b(?:git|hub)\b|\$", text) and re.search(r"\bpush\b", text):
            doors.append(Door("unknown", "PUSH", "git push"))
        if github and re.search(r"merge", text, re.I):
            doors.append(Door("unknown", "MERGE", "a merge"))
        return doors


# The names of a connector's GitHub tools as _tool_name writes them: what merges, changes settings, writes to a branch
_ANY_MERGE = re.compile(r"(?:^|_)merge_(?:pull|merge)_request$|(?:^|_)merge_pr$")
_TOOL_MERGE = re.compile(r"^(?:enable|set|create)_.*auto_?merge|^merge(?:$|_(?!upstream))|^enqueue_")
_TOOL_SETTINGS = re.compile(
    r"^(?:create|update|delete|add|remove|set|edit|enable|disable|replace)_.*(?:protection|ruleset|collaborator"
    r"|deploy_key|webhook|environment$|access_restriction|branch_policy|(?:actions|workflow)_(?:permission|polic)"
    r"|immutable_releases|vulnerability_(?:alerts|reporting)|automated_security_fixes)"
    r"|^(?:update|delete|edit|archive|unarchive|transfer|rename)_repo(?:sitory)?(?:_settings)?$|^rename_branch$")
_TOOL_WRITE = re.compile(
    r"^(?:push|commit)_(?:multiple_)?files?$|^(?:create|update|delete|create_or_update)_files?(?:_contents?)?$"
    r"|^(?:merge_upstream|sync_fork(?:_branch_with_upstream)?)$|^create_commit(?:_on_branch)?$")


def _tool_name(name):
    """The tool of mcp__SERVER__TOOL, written as GitHub's own connector does. Others say GITHUB_MERGE_A_PULL_REQUEST,
    mergePullRequest or github_pulls_merge."""
    tool = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|[^A-Za-z0-9]+", "_", name.rpartition("__")[2]).lower()
    tool = re.sub(r"^(?:git_?hub|gh)_(?:mcp_)?", "", tool)
    tool = re.sub(r"^repos_([a-z]+)$", r"\1_repo", re.sub(r"_(?:an?|the)(?=_)", "", tool))
    return re.sub(r"^(?:repos|pulls|git|actions)_", "", tool)


# What a connector's tool for a merge may get: the pull request, and how it is merged.
_TOOL_FIELDS = frozenset("owner repo pullnumber number mergemethod committitle commitmessage sha expectedheadsha "
                         "deletebranch".split())


def _tool_aim(tool, given):
    """The pull request that a connector's tool for a plain merge gets, or None (see Door.aim)."""
    fields = {re.sub("[^a-z]", "", str(key).lower()): value for key, value in given.items()}
    if tool not in ("merge_pull_request", "merge_pr", "merge") or len(fields) < len(given) or not (
            _TOOL_FIELDS.issuperset(fields)):
        return None
    numbers = {str(fields[key]) for key in ("pullnumber", "number") if key in fields}
    return _aim(numbers, {"/".join(str(fields.get(key) or "") for key in ("owner", "repo"))})


def tool_doors(name, given):
    """The doors of one call of a connector tool: NAME is mcp__SERVER__TOOL, GIVEN its input."""
    tool, github = _tool_name(name), "github" in name.lower() or "owner" in given and "repo" in given
    if _ANY_MERGE.search(tool) or github and _TOOL_MERGE.search(tool):
        return [Door("merge", "MERGE", tool, _tool_aim(tool, given))]
    if not github:
        return []
    if _TOOL_SETTINGS.search(tool):
        return [Door("settings", "SETTINGS", tool)]

    def level(key):
        value = given.get(key)
        return 2 if not value else _main(str(value))

    moves = tool != "create_commit" or "tree" not in given  # with a tree it only stores a commit
    if _TOOL_WRITE.search(tool) and moves and level("branch"):
        return [Door("push", "PUSH", f"{tool} on {given.get('branch') or 'the default branch'}")]
    if re.search(r"^(?:update|delete)_(?:git_)?ref(?:erence)?$", tool):
        doors = [Door("push", "PUSH", f"{tool} on {given.get('ref')}")] if level("ref") else []
        return doors + ([Door("force", "PUSH", tool)] if given.get("force") in (True, "true") else [])
    return []
