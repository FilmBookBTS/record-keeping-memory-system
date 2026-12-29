#!/usr/bin/env python3
"""Compare installed copies of rk-guard with a release (REG-064).

Usage: python3 -I tools/check_installed.py [--release rk-guard-<version>.zip [--sums SHA256SUMS]] [FOLDER ...]

FOLDER is a copy of the plugin: the folder that holds .claude-plugin/ and hooks/. Without one, all copies are checked
that Claude Code keeps under ~/.claude/plugins (or under CLAUDE_CONFIG_DIR). An update leaves the old copy there for
some days; it is shown as NOT USED and does not count.

With --release, the files that decide what the plugin does must be those of that ZIP (hooks/rk_build.py says which files
those are). --sums first looks the ZIP up in the SHA256SUMS of the release. Without --release, a copy is compared with
its own list FILES.sha256. That finds accidents, but it is no proof: whoever changed the copy could change its list too.

Nothing of a copy is run and nothing is changed. Exit 0 when every copy is the same, 1 otherwise. Standard library only.
"""
import argparse
import glob
import hashlib
import importlib.util
import json
import os
import sys
import zipfile

sys.dont_write_bytecode = True
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location(
    "rk_build", os.path.join(REPO, "plugins", "rk-guard", "hooks", "rk_build.py"))
rk_build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rk_build)
MANIFEST = ".claude-plugin/plugin.json"


class Refused(Exception):
    """This is no release to compare with."""


def read_release(path):
    """({path: SHA-256} of the files that count, all files as {path: bytes}) of an rk-guard ZIP."""
    try:
        with zipfile.ZipFile(path) as z:
            names = [n for n in z.namelist() if not n.endswith("/")]
            content = {n: z.read(n) for n in names}
    except (OSError, zipfile.BadZipFile) as error:
        raise Refused(f"{path} cannot be read: {error}")
    if MANIFEST not in content or len(names) != len(content):
        raise Refused(f"{path} is no ZIP of the plugin")
    return {n: hashlib.sha256(data).hexdigest() for n, data in content.items() if rk_build.counts(n)}, content


def list_fault(path):
    """What is wrong with the list of its files that an rk-guard ZIP must carry, or None."""
    found, content = read_release(path)
    if rk_build.LIST not in content:
        return f"it has no {rk_build.LIST}"
    if content[rk_build.LIST] != rk_build.listing(found).encode("utf-8"):
        return f"{rk_build.LIST} is not the list of its files"
    return None


def printable(text):
    """A name from a copy may hold anything, but it cannot write lines of its own."""
    return "".join(c if c.isprintable() else "?" for c in str(text))


def version(manifest):
    try:
        return printable(json.loads(manifest)["version"])
    except (ValueError, KeyError, TypeError):
        return "?"


def is_rk_guard(folder):
    """Whether a synced plugin is rk-guard. Its folder has the plugin's name or an id, for example 6ba5...~g2."""
    if os.path.basename(folder) == "rk-guard":
        return True
    try:
        with open(os.path.join(folder, *MANIFEST.split("/")), "rb") as f:
            return json.loads(f.read())["name"] == "rk-guard"
    except (OSError, ValueError, KeyError, TypeError):
        return False


def installed():
    """(folder, whether Claude Code uses it) for every installed copy."""
    base = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
    synced, cached = (sorted(glob.glob(os.path.join(glob.escape(base), "plugins", *place)))
                      for place in (("synced", "*", "*"), ("cache", "*", "rk-guard", "*")))
    folders = [folder for folder in synced if is_rk_guard(folder)] + cached
    return [(folder, not os.path.exists(os.path.join(folder, ".orphaned_at"))) for folder in folders]


def faults(found, released):
    """How the files of a copy differ from those of the release, one line for each kind."""
    if released is None:
        return [f"{rk_build.LIST} is damaged"]
    kinds = (("changed", [p for p in found if released.get(p, found[p]) != found[p]]),
             ("missing", [p for p in released if p not in found]),
             ("not in the release", [p for p in found if p not in released]))
    return [f"{kind}: {', '.join(printable(p) for p in sorted(paths))}" for kind, paths in kinds if paths]


def same(folder, used, released):
    """Say how a copy differs from the release, or from its own list when none is given. True when it does not."""
    named, against = [], "the release"
    try:
        with open(os.path.join(folder, *MANIFEST.split("/")), "rb") as f:  # first: another folder may hold anything
            manifest = f.read()
        found = rk_build.files(folder)
        named = [f"rk-guard {version(manifest)}, build {rk_build.digest(found)}"]
        if released is None:
            against = f"its own list {rk_build.LIST}. That is no proof: name a ZIP of the release with --release"
            released = rk_build.own_list(folder)
        differs = faults(found, released)
    except FileNotFoundError:
        differs = [f"it has no {rk_build.LIST}: name a ZIP of the release with --release" if named else
                   "this is no copy of the plugin"]
    except OSError as error:
        differs = [f"it cannot be read: {printable(error)}"]
    lines = named + (differs or [f"the same files as {against}"])
    compiled = sum(name.endswith(".pyc") for place, _, names in os.walk(folder)
                   if os.path.basename(place) == "__pycache__" for name in names)
    if compiled:
        lines.append(f"not compared: {compiled} compiled file{'s' * (compiled > 1)} in __pycache__ (Python makes them "
                     "again when they are deleted)")
    print(f"{'NOT USED' if not used else 'DIFFERENT' if differs else 'OK':9}  {printable(folder)}")
    for line in lines:
        print("           " + line)
    return not differs


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--release", metavar="ZIP", help="rk-guard-<version>.zip of the release")
    ap.add_argument("--sums", metavar="FILE", help="SHA256SUMS of the same release; the ZIP must be in it")
    ap.add_argument("folder", nargs="*", help="a copy of the plugin (default: every installed copy)")
    a = ap.parse_args(argv)
    if a.sums and not a.release:
        ap.error("--sums needs --release")
    released = None
    try:
        if a.release:
            released, content = read_release(a.release)
            if a.sums:
                with open(a.sums, encoding="utf-8") as f, open(a.release, "rb") as z:
                    if hashlib.sha256(z.read()).hexdigest() not in f.read().split():
                        raise Refused(f"{a.release} is not in {a.sums}")
            fault = list_fault(a.release)
            if fault and rk_build.LIST in content:
                raise Refused(f"{a.release}: {fault}")
            print(f"release    {printable(a.release)}{', which is in ' + printable(a.sums) if a.sums else ''}")
            print(f"           rk-guard {version(content[MANIFEST])}, build {rk_build.digest(released)}")
            if fault:
                print(f"           an older release: {fault} of its own")
        copies = [(folder, True) for folder in a.folder] or installed()
        if not copies:
            raise Refused("no installed copy of rk-guard found; name its folder")
    except (Refused, OSError, UnicodeDecodeError) as error:
        print("check_installed:", printable(error))
        return 1
    answers = [(used, same(folder, used, released)) for folder, used in copies]
    return 0 if (True, True) in answers and (True, False) not in answers else 1


if __name__ == "__main__":
    sys.exit(main())
