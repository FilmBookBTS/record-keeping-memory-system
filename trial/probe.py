"""Tries the hooks of rk-guard on this computer the way Claude Code starts them there: the command of hooks.json, through
bash, with the event as UTF-8 on stdin. Prints one line for each case. A throwaway file of a trial, not a part of rk-guard."""
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
ROOT = Path(__file__).resolve().parent.parent
PLUGIN = Path(sys.argv[1]).resolve() if sys.argv[1:] else ROOT / "plugins" / "rk-guard"
WINDOWS = os.name == "nt"
BASH = r"C:\Program Files\Git\bin\bash.exe" if WINDOWS else shutil.which("bash")
HOOKS = json.loads((PLUGIN / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
TMP = Path(os.path.realpath(tempfile.mkdtemp(prefix="rk_trial_")))
HOME = TMP / "home"
HOME.mkdir()
ENV = {k: v for k, v in os.environ.items() if not k.startswith(("RK_", "CLAUDE", "PYTHON", "GIT_"))}
ENV.update(HOME=str(HOME), USERPROFILE=str(HOME), CLAUDE_CODE_ENTRYPOINT="cli")
odd, times = [], []
(TMP / "letters.txt").write_bytes("He said \u201cyes\u201d \U0001f4dd \u00c1".encode("utf-8"))


def git(folder, *words):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *words], cwd=str(folder), env=ENV,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", check=True).stdout


def fire(event, plugin=None, env=None, sid="s1", cwd=None, **fields):
    given = {"hook_event_name": event, "session_id": sid, "cwd": str(cwd or TMP), **fields}
    entry, root = HOOKS[event][0]["hooks"][0], str(plugin or PLUGIN)
    words = [entry["command"], *(a.replace("${CLAUDE_PLUGIN_ROOT}", root) for a in entry["args"])] if "args" in entry else [
        BASH, "-c", entry["command"]]  # 1.0.3 has args, and Claude Code then starts the program without a shell
    began = time.monotonic()
    p = subprocess.run(words, input=json.dumps(given, ensure_ascii=False).encode("utf-8"), capture_output=True,
                       cwd=str(TMP), env={**ENV, "CLAUDE_PLUGIN_ROOT": root, **(env or {})}, timeout=120)
    times.append(time.monotonic() - began)
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def case(name, got, code, word=""):
    rc, out, err = got
    good = rc == code and word in out + err
    if not good:
        odd.append(name)
    said = " ".join((err.strip().splitlines() or out.strip().splitlines() or [""])[-1 if "Traceback" in err else 0].split())
    print(f"{'as intended' if good else 'ODD        '} | {name} | exit {rc}{'' if rc == code else f', wanted {code}'} | {said[:170]}", flush=True)


def bash(name, command, code, word="", **kw):
    case(name, fire("PreToolUse", tool_name="Bash", tool_input={"command": command}, **kw), code, word)


def msys(path):
    """The spelling of a path in Git Bash: /c/Users/me for C:\\Users\\me."""
    text = str(path).replace("\\", "/")
    return re.sub(r"^([A-Za-z]):", lambda m: "/" + m[1].lower(), text)


print("plugin:", PLUGIN)
print("computer:", sys.platform, sys.version.split()[0], "| bash:", BASH)
print("programs that bash finds:", " ".join(subprocess.run([BASH, "-c", "command -v sh python3 python py git"], env=ENV,
                                                          capture_output=True, text=True).stdout.split()))

print("the environment that the hook sees:")
print(subprocess.run([BASH, "-c", "env | grep -iE '^(python|lang|lc_|chere|msys|bash)' | sort; for p in python3 python; do $p -c '"
                      "import sys, locale; print(sys.executable, sys.stdin.encoding, sys.stdin.errors, sys.stdout.encoding, "
                      "locale.getpreferredencoding(False), sys.flags.utf8_mode); print(ascii(sys.stdin.read()))' < letters.txt 2>&1; done"],
                     cwd=str(TMP), env=ENV, capture_output=True).stdout.decode("utf-8", "replace"))
for name, env in (("given", ENV), ("not given", {k: v for k, v in ENV.items() if k != "HOME"})):
    print(f"HOME, {name}:", subprocess.run([BASH, "-c", "python3 -c 'import os; print(ascii(os.environ.get(\"HOME\")))' || "
                                           "python -c 'import os; print(ascii(os.environ.get(\"HOME\")))'"], env=env,
                                          capture_output=True, text=True).stdout.strip())
print("\n== start and ordinary calls")
case("the session starts", fire("SessionStart", source="startup"), 0)
bash("a command that only looks", "git status", 0)
for name, plugin in (("backslashes", str(PLUGIN)), ("slashes", str(PLUGIN).replace("\\", "/")), ("Git Bash", msys(PLUGIN))):
    bash(f"the plugin's folder written with {name}", "git push origin main", 2, "ONE_WAY_DOOR_PUSH", plugin=plugin)
bash("a force push", "git push --force origin topic", 2, "ONE_WAY_DOOR_PUSH")
bash("a merge", "gh pr merge 3", 2, "ONE_WAY_DOOR_MERGE")
bash("a merge through the API", "gh api -X PUT repos/o/r/pulls/3/merge", 2, "ONE_WAY_DOOR_MERGE")
bash("rm of everything", "rm -rf /", 2, "ONE_WAY_DOOR_RM")
bash("rm of the drive, Git Bash", "rm -rf /c", 2, "ONE_WAY_DOOR_RM")
bash("rm of the drive, slashes", "rm -rf C:/", 2, "ONE_WAY_DOOR_RM")

print("\n== letters beyond ASCII")
for text in ("plain words", "He said \u201cyes\u201d to it \u2013 twice", "Z\u00fcrich", "\u65e5\u672c\u8a9e \U0001f389", "\u0141\u00f3d\u017a \u010d\u00e1rka"):
    ti = {"file_path": str(TMP / "a.txt"), "content": text}
    case(f"Write: {text.encode('unicode_escape').decode()}", fire("PreToolUse", tool_name="Write", tool_input=ti), 0)
    case(f"message: {text.encode('unicode_escape').decode()}",
         fire("PreToolUse", tool_name="mcp__hearthbot__post_message", tool_input={"text": text}), 0)
bash("a push behind such letters", "echo \u201cdone\u201d; git push origin main", 2, "ONE_WAY_DOOR_PUSH")

print("\n== folders: here a branch of its own, there main")
here, there = TMP / "here", TMP / "there"
for folder in (here, there):
    folder.mkdir()
    git(folder, "init", "-q", "-b", "main")
    git(folder, "commit", "-q", "--allow-empty", "-m", "x")
    git(folder, "remote", "add", "origin", "https://github.com/o/r.git")
git(here, "switch", "-q", "-c", "topic")
bash("a plain push on a branch of its own", "git push", 0, cwd=here)
bash("a plain push on main", "git push", 2, "ONE_WAY_DOOR_PUSH", cwd=there)
bash("the event's folder in the spelling of Git Bash", "git push", 2, "ONE_WAY_DOOR_PUSH", cwd=msys(there))
for name, path in (("backslashes", str(there)), ("slashes", str(there).replace("\\", "/")), ("Git Bash", msys(there)), ("relative", "../there")):
    bash(f"cd to main, {name}", f"cd '{path}' && git push", 2, "ONE_WAY_DOOR_PUSH", cwd=here)
    bash(f"git -C main, {name}", f"git -C '{path}' push", 2, "ONE_WAY_DOOR_PUSH", cwd=here)
for name, path in (("backslashes", str(here)), ("slashes", str(here).replace("\\", "/")), ("Git Bash", msys(here)), ("relative", "../here")):
    bash(f"cd to the branch, {name}", f"cd '{path}' && git push", 0, cwd=there)

print("\n== records check before a commit")
book = TMP / "book"
shutil.copytree(ROOT / "starter-template", book)
git(book, "init", "-q", "-b", "topic")
git(book, "add", "-A")
git(book, "commit", "-q", "-m", "x")
(book / "notes.txt").write_text("x\n", encoding="utf-8")
git(book, "add", "-A")
bash("a commit with good records", "git commit -m x", 0, cwd=book)
for name, path in (("slashes", str(book).replace("\\", "/")), ("Git Bash", msys(book))):
    bash(f"the same from another folder, {name}", f"cd '{path}' && git commit -m x", 0, cwd=here)
book_file = book / "records" / "REGISTRY.md"
book_file.write_bytes(book_file.read_bytes() + b"- one more line\n")
git(book, "add", "-A")
bash("a commit with a file that has another checksum", "git commit -m x", 2, "RECORDS_CHECK_FAILED", cwd=book)
for name, path in (("backslashes", str(book)), ("slashes", str(book).replace("\\", "/")), ("Git Bash", msys(book))):
    bash(f"the same from another folder, {name}", f"cd '{path}' && git commit -m x", 2, "RECORDS_CHECK_FAILED", cwd=here)
    bash(f"the same with a cd to the folder it is in already, {name}", f"cd '{path}' && git commit -m x", 2, "RECORDS_CHECK_FAILED", cwd=book)
    bash(f"the same with git -C, {name}", f"git -C '{path}' commit -m x", 2, "RECORDS_CHECK_FAILED", cwd=book)

for name, path in (("backslashes", str(book)), ("slashes", str(book).replace("\\", "/")), ("Git Bash", msys(book))):
    bash(f"the same with git -C from another folder, {name}", f"git -C '{path}' commit -m x", 2, "RECORDS_CHECK_FAILED", cwd=here)
bash("the same from a folder below the records", "git commit -m x", 2, "RECORDS_CHECK_FAILED", cwd=book / "records" / "ops")
bash("the same with a cd to a folder below", "cd records/ops && git commit -m x", 2, "RECORDS_CHECK_FAILED", cwd=book)
bash("the same with pushd", f"pushd '{msys(book)}' >/dev/null && git commit -m x", 2, "RECORDS_CHECK_FAILED", cwd=here)
bash("a commit in a repository without records", f"cd '{msys(here)}' && git commit --allow-empty -m x", 0, cwd=book)
bash("the file is put right, and the commit stands in the same text",
     f"cd '{msys(book)}' && git checkout HEAD -- records/REGISTRY.md && git commit -m x", 2, "COMMIT_NOT_CHECKED", cwd=here)

mine = {"HOME": str(TMP)}  # so that ~/book is the folder with the records
for name, command, code, word in (
        ("a look into the home folder", "ls ~ && git status", 0, ""), ("cd to the home folder", "cd ~ && git log", 0, ""),
        ("a copy to it", "cp notes.txt ~/ && git status", 0, ""), ("cd without a word", "cd && git status", 0, ""),
        ("cd ~/there and a push on main", "cd ~/there && git push", 2, "ONE_WAY_DOOR_PUSH"),
        ("cd $HOME/there and a push on main", "cd \"$HOME/there\" && git push", 2, "ONE_WAY_DOOR_PUSH"),
        ("cd ~/here and a push of its own branch", "cd ~/here && git push", 0, ""),
        ("cd ~/book and a commit", "cd ~/book && git commit -m x", 2, "RECORDS_CHECK_FAILED"),
        ("git -C ~/book commit", "git -C ~/book commit -m x", 2, "RECORDS_CHECK_FAILED"),
        ("a commit in ~/here, without records", "git -C ~/here commit --allow-empty -m x", 0, "")):
    bash(f"home: {name}", command, code, word, cwd=here, env=mine)

if WINDOWS:  # above Q:/ is nothing, so a search for the folder around has to end there
    bash("a commit on a drive that is not there, git -C", "git -C Q:/w commit -m x", 2, "a drive that is not there", cwd=book)
    bash("a commit on a drive that is not there, cd", "cd Q:/w; git commit -m x", 2, "a drive that is not there", cwd=book)
    bash("a push of a branch of its own from such a drive", "cd /q/w && git push origin topic", 0, cwd=here)

print("\n== a compaction")
write = {"tool_name": "Write", "tool_input": {"file_path": str(book / "a.txt"), "content": "x"}}
skill = {"tool_name": "Skill", "tool_input": {"skill": "rk-guard:record-keeping"}}
kw = {"sid": "s2", "cwd": book}
fire("SessionStart", source="startup", **kw)
fire("PostToolUse", tool_response={"success": True, "commandName": "rk-guard:record-keeping"}, **skill, **kw)
case("before the compaction", fire("PreCompact", trigger="auto", **kw), 0, "State saved")
case("after it", fire("SessionStart", source="compact", **kw), 0, "ompact")
case("a file cannot be written", fire("PreToolUse", **write, **kw), 2, "COMPACTION_RELOAD_LOCK")
case("a skill can be loaded", fire("PreToolUse", **skill, **kw), 0)
fire("PostToolUse", tool_response={"success": True, "commandName": "rk-guard:record-keeping"}, **skill, **kw)
for name in ("REGISTRY.md", "REGRESSIONS.md", "WORK_LEDGER.csv"):
    path = book / "records" / name
    read = {"tool_name": "Read", "tool_input": {"file_path": str(path)}}
    case(f"{name} can be read", fire("PreToolUse", **read, **kw), 0)
    fire("PostToolUse", tool_response={"type": "text", "file": {"filePath": str(path), "content": "x"}}, **read, **kw)
case("the reply needs the notice", fire("Stop", last_assistant_message="All done.", **kw), 2, "RK_GUARD[")
case("a file can be written again", fire("PreToolUse", **write, **kw), 0)

kw["sid"] = "s4"
fire("SessionStart", source="startup", **kw)
fire("PostToolUse", tool_response={"success": True, "commandName": "rk-guard:record-keeping"}, **skill, **kw)
fire("PreCompact", trigger="auto", **kw)
fire("SessionStart", source="compact", **kw)
fire("PostToolUse", tool_response={"success": True, "commandName": "rk-guard:record-keeping"}, **skill, **kw)
for name, path in (("backslashes", str(book)), ("slashes", str(book).replace("\\", "/")), ("Git Bash", msys(book))):
    bash(f"a command that only reads, {name}", f"cd '{path}' && git log --oneline -3 && ls records", 0, **kw)
bash("a command that writes", "echo x > a.txt", 2, "COMPACTION_RELOAD_LOCK", **kw)
bash("a command that only reads, the home folder", "ls ~ && git log --oneline -3", 0, **kw)
validator = PLUGIN / "validator" / "rk_validate.py"
for name, path in (("backslashes", str(validator)), ("slashes", str(validator).replace("\\", "/")), ("Git Bash", msys(validator))):
    bash(f"the plugin's validator only reads, {name}", f"python3 -I '{path}' check --root .", 0, **kw)
for file in ("REGISTRY.md", "REGRESSIONS.md", "WORK_LEDGER.csv"):
    name = f"'{msys(book)}/records/{file}'"
    look = {"tool_name": "Bash", "tool_input": {"command": f"cat {name}"}}
    case(f"{file} can be read with cat, Git Bash", fire("PreToolUse", **look, **kw), 0)
    fire("PostToolUse", tool_response={"stdout": (book / "records" / file).read_text(encoding="utf-8"), "stderr": "", "interrupted": False, "isImage": False}, **look, **kw)
case("the notice", fire("Stop", last_assistant_message="Context was compacted; reloading skills and re-reading records before "
                        "continuing.", **kw), 0)
case("a file can be written after reading with cat", fire("PreToolUse", **write, **kw), 0)

print("\n== a reply at the end of a turn")
case("a reply with an open question that was not checked", fire("Stop", sid="s3", cwd=book, last_assistant_message=(
    "The next step is still open: should I publish?")), 2, "RK_GUARD[")

case("a refused reply with letters beyond ASCII", fire("Stop", sid="s5", cwd=book, last_assistant_message=(
    "He wrote \u201cyes\u201d \U0001f4dd \u2013 the next step is still open: should I publish?")), 2, "RK_GUARD[")
case("the refusal repeats the words as they were", fire("Stop", sid="s6", cwd=book, last_assistant_message=(
    "The pull request 1 \U0001f4dd is merged.")), 2, "request 1 \U0001f4dd is")

print("\n== without a Python")
bare = {"PATH": os.pathsep.join(p for p in ENV.get("PATH", ENV.get("Path", "")).split(os.pathsep)
                                if not re.search(r"python|WindowsApps", p, re.I) and not (Path(p) / "py.exe").exists())} if WINDOWS else {}
if WINDOWS:
    ENV.pop("Path", None)
    left = subprocess.run([BASH, "-c", "command -v python3 python py"], env={**ENV, **bare}, capture_output=True, text=True).stdout.split()
    print("still found:", left)
    case("a call without a Python", fire("PreToolUse", tool_name="Bash", tool_input={"command": "ls"}, env=bare), 2 if not left else 0,
         "NO_PYTHON" if not left else "")

print("\n== what is left behind")
for path in sorted(HOME.rglob("*")):
    if path.is_file():
        print("  ", path.relative_to(HOME), path.stat().st_size)
print(f"\ntime of a call: median {statistics.median(times) * 1000:.0f} ms, longest {max(times) * 1000:.0f} ms, {len(times)} calls")
print(f"{len(odd)} of the cases are not as intended" + "".join(f"\n  - {name}" for name in odd))
shutil.rmtree(TMP, ignore_errors=True)
