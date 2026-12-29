"""Reads every command that stands in the plugin's tests, in a small repository of this computer, and compares what the readers
say with what they said on Linux (every_linux.json). `every.py --write` makes that file. A throwaway file of a trial, not a part
of rk-guard."""
import ast
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
HOOKS, TESTS = HERE + "/../plugins/rk-guard/hooks", HERE + "/../plugins/rk-guard/tests/test_rk_guard.py"
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
sys.path.insert(0, HOOKS)
import rk_git  # noqa: E402

tree = ast.parse(open(TESTS, encoding="utf-8").read())
texts = sorted({n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
                and 2 < len(n.value) < 3000 and re.search(r"\b(git|gh|hub|cd|cat|curl|rm|sh|bash|ls|sed|grep)\b", n.value)})
top = os.path.realpath(tempfile.mkdtemp(prefix="rk_every_"))
home, folder = os.path.join(top, "home"), os.path.join(top, "w")
os.makedirs(home)
env = {k: v for k, v in os.environ.items() if not k.startswith(("RK_", "GIT_", "CLAUDE", "XDG_"))}
env.update(HOME=home, GIT_CONFIG_NOSYSTEM="1")
env.pop("CDPATH", None)


def git(*words, where=folder):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *words], cwd=where, env=env, check=True,
                   capture_output=True)


git("init", "-q", "-b", "main", folder, where=top)
git("commit", "-q", "--allow-empty", "-m", "x")
git("remote", "add", "origin", "https://example.invalid/o/r.git")
for branch in ("topic", "other"):
    git("branch", branch)
git("checkout", "-q", "topic")
git("config", "alias.p", "push origin main")
git("config", "alias.up", "!git push -u origin HEAD")
for name in ("a", "sub", "docs", "records", "src"):
    os.makedirs(os.path.join(folder, name))


def plain(value):
    """VALUE with the same name for the folder on every computer."""
    said = json.dumps(value, ensure_ascii=True)
    for one in {top, top.replace("\\", "/"), json.dumps(top)[1:-1]}:
        said = said.replace(one, "<T>")
    return json.loads(said)


def look(text):
    try:
        call = rk_git.Call(text, folder, env)
        return plain([sorted({door.kind for door in call.doors()}), call.may_commit(), call.reads(folder), call.script.sure,
                      [[c.args[0], list(c.folders)] for c in call.script.commands]])
    except Exception as problem:  # noqa: BLE001
        return plain([f"{type(problem).__name__}: {problem}"])


began = time.monotonic()
with ThreadPoolExecutor(8) as pool:
    got = dict(zip(texts, pool.map(look, texts)))
print(len(texts), "texts,", round(time.monotonic() - began), "s,", sum(len(v) == 1 for v in got.values()), "with an error")
if "--write" in sys.argv:
    with open(HERE + "/every_linux.json", "w", encoding="utf-8") as out:
        json.dump(got, out, ensure_ascii=True, indent=0, sort_keys=True)
    sys.exit(0)
want = json.load(open(HERE + "/every_linux.json", encoding="utf-8"))
other = [t for t in texts if got[t] != want[t]]
print(len(other), "read in another way than on Linux")
parts = ("doors", "may commit", "reads", "sure", "folders")
for unix in (False, True):
    some = [t for t in other if bool(re.search(r"(?:^|[\s='\"(:<>{@])/(?:\w|$)", t)) is unix]
    print(f"\n==== {len(some)}", "that name a folder of Unix" if unix else "that name no folder of Unix")
    for t in some:
        if len(got[t]) == 1 or len(want[t]) == 1:
            print("ERROR", json.dumps(t)[:300], "|", got[t][0] if len(got[t]) == 1 else "", "|", want[t][0] if len(want[t]) == 1 else "")
            continue
        for part, here, there in zip(parts, got[t], want[t]):
            if here != there:
                print(part, "|", json.dumps(t)[:300], "| here", json.dumps(here)[:260], "| Linux", json.dumps(there)[:260])
