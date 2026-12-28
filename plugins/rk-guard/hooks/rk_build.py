"""Which build of rk-guard a folder holds (REG-064).

The build is the SHA-256 of a list with one line for each file that decides what the plugin does, sorted by path:
"<SHA-256>  <path>", as sha256sum writes it. A checkout and the ZIP made from it have the same build. A release
carries its list as FILES.sha256, so a copy that was changed later can say so. That is no protection against somebody
who changes the plugin on purpose, because the changed hook can say what it likes: tools/check_installed.py looks from
outside.
"""
import hashlib
import os
import stat

LIST = "FILES.sha256"
READ_BY_PEOPLE = (LIST, "LICENSE", "README.md", "REGRESSIONS.md", "tests")  # at the top of the plugin
FROM_CLAUDE_CODE = (".in_use", ".orphaned_at")  # its notes about an installed copy, at the top as well


def counts(path):
    """Whether the file at this path of the plugin decides what the plugin does. A file that Claude Code or Python may
    load does, whoever put it there."""
    parts = path.split("/")
    compiled = parts[-1].endswith(".pyc") and parts[-2:-1] == ["__pycache__"]
    return not (parts[0] in READ_BY_PEOPLE + FROM_CLAUDE_CODE or parts[-1] == ".DS_Store" or compiled)


def files(plugin):
    """{path: SHA-256} of the files that count. For a link that is the SHA-256 of where it leads."""
    def stop(error):
        raise error

    found = {}
    for folder, folders, names in os.walk(plugin, onerror=stop):
        for name in folders + names:
            full = os.path.join(folder, name)
            path = os.path.relpath(full, plugin).replace(os.sep, "/")
            kind = os.lstat(full).st_mode
            if stat.S_ISDIR(kind) or not counts(path):
                continue
            if stat.S_ISREG(kind):
                with open(full, "rb") as f:
                    content = f.read()
            else:
                content = b"link to " + os.fsencode(os.readlink(full)) if stat.S_ISLNK(kind) else b"no file"
            found[path] = hashlib.sha256(content).hexdigest()
    return found


def listing(found):
    """The list as text. A line break or a backslash in a path is written as sha256sum writes it."""
    lines = []
    for path in sorted(found):
        written = path.replace("\\", "\\\\").replace("\n", "\\n")
        lines.append("\\" * (written != path) + found[path] + "  " + written + "\n")
    return "".join(lines)


def digest(found):
    return hashlib.sha256(listing(found).encode("utf-8", "surrogateescape")).hexdigest()


def own_list(plugin):
    """The list that the release put into this folder, as {path: SHA-256}. None when it is damaged."""
    with open(os.path.join(plugin, LIST), encoding="utf-8", errors="surrogateescape", newline="") as f:
        text = f.read()
    found = {path: value for value, _, path in (line.partition("  ") for line in text.split("\n")[:-1])}
    return found if listing(found) == text else None


def build(plugin):
    """What `rk_guard.py --compat` says: the build, and which files differ from the list of the release."""
    os.stat(os.path.join(plugin, ".claude-plugin", "plugin.json"))  # another folder may hold anything
    found = files(plugin)
    told = {"digest": digest(found), "files": len(found), "release_list": False, "differs": []}
    try:
        released = own_list(plugin)
    except FileNotFoundError:
        return told
    paths = [LIST] if released is None else [p for p in {**found, **released} if found.get(p) != released.get(p)]
    return {**told, "release_list": True, "differs": sorted(paths)}


def spoken(version, plugin):
    """The same for the note at the start of a session."""
    told = build(plugin)
    said = f"rk-guard {version}, build {told['digest'][:12]}"
    if not told["release_list"]:
        return f"{said} (no {LIST} to compare it with)."
    if not told["differs"]:
        return said + "."
    first, *more = told["differs"]
    first = first if len(first) <= 60 else "..." + first[-57:]
    return f"{said}. CHANGED since it was released: {first}{f' and {len(more)} more' if more else ''}. Tell the owner."
