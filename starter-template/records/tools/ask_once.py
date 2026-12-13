#!/usr/bin/env python3
"""PRE-ASK CHECK engine (ask-once, R14, R15, REG-016, REG-018). Run through records/tools/ask_once_check.sh.

Run it BEFORE putting a question or decision to the owner, asking the owner for a file, telling the owner to do a
step, or calling anything "still open". Quote the block it prints (the RUN line, SOURCES, COVERAGE, NOT SEARCHED,
the hits or near-matches, and the result line) in the question or claim.

Codex Stage 4 (RK-009 to RK-016), ported from the archived v1.6.1 coverage model and made workstream-aware:
  - Sources are a scope-aware inventory (RK-009): the shared records (records/DECISION_LOG.md, WORK_LEDGER.csv,
    REGRESSIONS.md, STATE.md) plus the AUTHORIZED workstream's records (records/workstreams/<slug>/...). A bound
    thread (--workstream, RK_WORKSTREAM_SCOPE, .rk_scope or records/evidence/SCOPE) never reads, prints or counts
    another workstream's records, project-file folders or owner threads. A Coordinator or records thread
    (RK_SCOPE_ROLE=coordinator|records, or no scope) searches every workstream and labels each hit with it.
  - Every copy of those records is read (RK-010): the default branch (authoritative), every unmerged remote branch
    whose copy of ANY searched file differs (ledger-only changes included), unpushed local branches, and uncommitted
    working-tree changes. Copies other than the default branch are labelled "candidate".
  - Coverage is explicit (RK-011, RK-014, RK-016): each source gets VERIFIED, STALE, MISSING, PARTIAL, UNVERIFIED,
    SCOPED or WAIVED, with per-source counts (eligible, searched, skipped, failed, unsupported). The owner-message
    source is VERIFIED only from a verified index generation whose coverage manifest is complete (every thread a
    closed page chain, no truncated body, no failed input recorded in its MANIFEST.json status) and in which every
    required thread was captured less than INDEX_MAX_AGE_MIN ago, judged by that thread's own capture time
    (REG-042). Required threads are the ones REGISTRY.md lists for a bound workstream, otherwise every thread in the
    index; a required thread that was never captured makes the source PARTIAL.
  - Terms are structured (RK-012): each argument is one term; an argument with spaces is a phrase; "a|b" gives
    alternatives; records/SEARCH_ALIASES.tsv (subject<TAB>alias|alias) adds subject aliases. --any matches any term.
  - CSV is parsed as CSV (RK-013): a hit is a whole row, identified by its id, with a bounded excerpt.
  - Date windows (--since/--until YYYY-MM-DD) apply to dated rows, owner messages and project-file lines.
  - A negative answer lists its coverage AND its near-matches (REG-016): rows that match some terms but not all, or
    match outside the date window.
  - INDEX_MAX_AGE_MIN is the one setting (RK-015). The 1.0.2 documentation's INDEX_MAX_AGE_H is migrated (hours x 60)
    with a MIGRATE line; setting both is an error.
  - Standard library only; no GNU-only tools (RK-051).

Exit: 0 = something found (apply and cite it; the COVERAGE line says whether more may exist).
      1 = NO RECORD FOUND and every required source was searched and current (COVERAGE: COMPLETE).
      2 = usage or git error.
      3 = INCOMPLETE: nothing found, but at least one required source was stale, missing, partly searched or
          unverified. This is not "no record".
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rk_validate as rv  # noqa: E402

E = os.environ.get
SHARED_FILES = ("records/DECISION_LOG.md", "records/WORK_LEDGER.csv", "records/REGRESSIONS.md", "records/STATE.md")
WS_FILES = ("DECISION_LOG.md", "WORK_LEDGER.csv", "QUESTION_ROUTING.csv", "ROUTING_EVENTS.csv", "STATE.md",
            "REGRESSIONS.md")
DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
DATE_COLUMNS = ("verified_utc", "updated", "recordedutc", "date", "date (utc)", "created_at", "verified")
OK_STATUSES = ("VERIFIED", "WAIVED", "SCOPED")
MEDIA_PREFIXES = ("image/", "audio/", "video/")
MAGIC = [(b"%PDF", "application/pdf"), (b"PK\x03\x04", "application/zip"), (b"PK\x05\x06", "application/zip"),
         (b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"), (b"GIF8", "image/gif"),
         (b"\x1f\x8b", "application/gzip"), (b"ID3", "audio/mpeg"), (b"OggS", "audio/ogg"),
         (b"fLaC", "audio/flac"), (b"\x1aE\xdf\xa3", "video/webm")]


class Usage(Exception):
    pass


def num(name, default):
    try:
        return float(E(name, "") or default)
    except ValueError:
        raise Usage(f"{name} must be a number")


def norm(s):
    return " ".join((s or "").lower().split())


def sniff(head: bytes) -> str:
    for sig, mt in MAGIC:
        if head.startswith(sig):
            return mt
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "audio/wav"
    if head[4:8] == b"ftyp":
        return "video/mp4"
    if not head:
        return "text/plain"
    if b"\x00" in head:
        return "application/octet-stream"
    try:
        head.decode("utf-8")
    except UnicodeDecodeError as e:
        if e.start < len(head) - 4:
            return "application/octet-stream"
    t = head.decode("utf-8", "replace").lstrip("﻿ \t\r\n").lower()
    if t.startswith("<svg") or (t.startswith("<?xml") and "<svg" in t):
        return "image/svg+xml"
    if t.startswith("{") or t.startswith("["):
        return "application/json"
    return "text/plain"


# ------------------------------------------------------------------------------------------------------- terms

class Terms:
    def __init__(self, args, mode, aliases):
        self.mode = mode
        self.groups = []
        for a in args:
            alts = [norm(x) for x in a.split("|") if norm(x)]
            if not alts:
                continue
            extra = []
            for x in alts:
                extra += aliases.get(x, [])
            self.groups.append((a, sorted(set(alts + extra), key=lambda v: (alts + extra).index(v))))
        if not self.groups:
            raise Usage("no search terms")

    def matched(self, text):
        t = norm(text)
        return [label for label, alts in self.groups if any(x in t for x in alts)]

    def full(self, matched):
        return len(matched) == len(self.groups) if self.mode == "all" else bool(matched)

    def describe(self):
        return " ".join(("'%s'" % label if " " in label else label) + (
            " (aliases: %s)" % ", ".join(alts[1:]) if len(alts) > 1 and "|" not in label else "")
            for label, alts in self.groups)


def load_aliases(path):
    out = {}
    if path and os.path.isfile(path):
        for line in open(path, encoding="utf-8", errors="replace"):
            line = line.rstrip("\n")
            if not line.strip() or line.lstrip().startswith("#") or "\t" not in line:
                continue
            subj, al = line.split("\t", 1)
            vals = [norm(x) for x in al.split("|") if norm(x)]
            for k in [norm(subj)] + vals:
                out.setdefault(k, [])
                out[k] += [v for v in [norm(subj)] + vals if v != k and v not in out[k]]
    return out


# ------------------------------------------------------------------------------------------------------- git

def git(*a, timeout=60, input_bytes=None):
    try:
        r = subprocess.run(["git"] + list(a), capture_output=True, timeout=timeout, input=input_bytes)
        return r.returncode, r.stdout, r.stderr.decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        return 124, b"", "timed out"
    except OSError as e:
        return 127, b"", str(e)


def rev(ref):
    rc, out, _ = git("rev-parse", "-q", "--verify", ref + "^{commit}")
    return out.decode().strip() if rc == 0 else None


def tree_blobs(ref):
    """{path: blob sha} for every file under records/ at ref, in one git call."""
    rc, out, _ = git("ls-tree", "-r", "-z", ref, "--", "records/")
    blobs = {}
    if rc == 0:
        for ent in out.split(b"\x00"):
            if not ent:
                continue
            meta, path = ent.split(b"\t", 1)
            parts = meta.split()
            if len(parts) == 3 and parts[1] == b"blob":
                blobs[path.decode("utf-8", "replace")] = parts[2].decode()
    return blobs


def cat_blobs(shas):
    """Batch-read blobs: {sha: bytes}."""
    shas = sorted(set(shas))
    if not shas:
        return {}
    rc, out, _ = git("cat-file", "--batch", input_bytes=("\n".join(shas) + "\n").encode())
    res, i = {}, 0
    for sha in shas:
        nl = out.index(b"\n", i)
        hdr = out[i:nl].split()
        if len(hdr) < 3 or hdr[1] != b"blob":
            i = nl + 1
            continue
        size = int(hdr[2])
        res[sha] = out[nl + 1:nl + 1 + size]
        i = nl + 1 + size + 1
    return res


def hash_object(path):
    with open(path, "rb") as fh:
        data = fh.read()
    return hashlib.sha1(b"blob %d\x00" % len(data) + data).hexdigest(), data


# --------------------------------------------------------------------------------------------- record parsing

def row_date(header, cells):
    for i, h in enumerate(header):
        if h.strip().lower() in DATE_COLUMNS and i < len(cells):
            p = rv.parse_utc(cells[i].strip())
            if p:
                return p[0].date()
            m = DATE_RE.search(cells[i])
            if m and rv.parse_utc(m.group(1)):
                return rv.parse_utc(m.group(1))[0].date()
    return None


def items_of(path, text):
    """Yields (id, excerpt, date) for each searchable unit of one record file."""
    text = text.replace("\r", "")
    if path.endswith(".csv"):
        rows = list(csv.reader(io.StringIO(text)))
        if not rows:
            return
        header = rows[0]
        for r in rows[1:]:
            if not any(c.strip() for c in r):
                continue
            joined = " | ".join(c.strip() for c in r)
            rid = r[0].strip() or "?"
            if "ROUTING_EVENTS" in path and len(r) > 2:
                rid = f"{r[1].strip()} v{r[2].strip()} {r[3].strip() if len(r) > 3 else ''}".strip()
            elif "QUESTION_ROUTING" in path and len(r) > 1:
                rid = f"{r[0].strip()} v{r[1].strip()}"
            yield rid, joined[:300], row_date(header, r)
        return
    lines = text.split("\n")
    header = None
    for n, line in enumerate(lines, 1):
        s = line.strip()
        if not s:
            header = None
            continue
        m = DATE_RE.search(s)
        line_date = rv.parse_utc(m.group(1))[0].date() if m and rv.parse_utc(m.group(1)) else None
        if not s.startswith("|"):
            header = None
            yield f"{os.path.basename(path)}:{n}", s[:300], line_date
            continue
        cells = rv.md_cells(s)
        if cells and all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
            continue
        nxt = lines[n].strip() if n < len(lines) else ""
        if re.fullmatch(r"\|[\s:|-]+\|", nxt):
            header = cells
            continue
        rid = (cells[0].strip("` ") if cells else "") or f"{os.path.basename(path)}:{n}"
        yield rid, s[:300], row_date(header or [], cells) or line_date


# ------------------------------------------------------------------------------------------------------- engine

class Search:
    def __init__(self, a):
        self.a = a
        self.now = rv.parse_now(None)
        self.since = self._day(a.since, "--since")
        self.until = self._day(a.until, "--until")
        self.terms = None
        self.hits, self.near, self.coverage, self.not_searched, self.source_lines = [], [], [], [], []
        self.show = E("SHOW_LINES", "0") == "1"
        self.records_only = E("RECORDS_ONLY", "0") == "1"
        self.index_max_min = self._index_age()

    @staticmethod
    def _day(s, flag):
        if not s:
            return None
        p = rv.parse_utc(s)
        if not p or not p[1]:
            raise Usage(f"{flag} must be a calendar date YYYY-MM-DD")
        return p[0].date()

    def _index_age(self):
        h, m = E("INDEX_MAX_AGE_H"), E("INDEX_MAX_AGE_MIN")
        if h and m:
            raise Usage("INDEX_MAX_AGE_H is the old name of INDEX_MAX_AGE_MIN; set only INDEX_MAX_AGE_MIN")
        if h:
            mins = num("INDEX_MAX_AGE_H", 6) * 60
            self.migrate = f"MIGRATE INDEX_MAX_AGE_H={h} read as INDEX_MAX_AGE_MIN={mins:g}; rename the setting"
            return mins
        self.migrate = None
        return num("INDEX_MAX_AGE_MIN", 30)

    def in_window(self, d):
        if d is None:
            return True
        return not ((self.since and d < self.since) or (self.until and d > self.until))

    def consider(self, kind, ws, rid, tag, text, d, extra=""):
        matched = self.terms.matched(text)
        if not matched:
            return
        if self.terms.full(matched) and self.in_window(d):
            self.hits.append({"kind": kind, "ws": ws, "id": rid, "tags": [tag], "text": text, "date": d,
                              "extra": extra})
        elif self.terms.full(matched):
            self.near.append({"kind": kind, "ws": ws, "id": rid, "tag": tag, "date": d,
                              "why": f"outside the date window ({d})"})
        elif self.terms.mode == "all":
            missing = [lab for lab, _ in self.terms.groups if lab not in matched]
            self.near.append({"kind": kind, "ws": ws, "id": rid, "tag": tag, "date": d,
                              "why": "matched %s; missing %s" % (", ".join(matched), ", ".join(missing))})

    # -- scope
    def resolve_scope(self, top):
        role = (E("RK_SCOPE_ROLE") or "").strip().lower()
        if self.a.workstream:
            return self.a.workstream.lower()
        if role in ("coordinator", "records"):
            return None
        s = (E("RK_WORKSTREAM_SCOPE") or "").strip().lower()
        if s:
            return s
        for rel, bare in ((".rk_scope", True), ("records/evidence/SCOPE", False)):
            p = os.path.join(top, rel)
            if os.path.isfile(p):
                for line in open(p, encoding="utf-8", errors="replace"):
                    t = line.strip()
                    m = re.match(r"^workstream\s*:\s*([a-z0-9][a-z0-9_-]{1,63})$", t, re.I)
                    if m:
                        return m.group(1).lower()
                    if bare and re.fullmatch(r"[a-z0-9][a-z0-9_-]{1,63}", t, re.I):
                        return t.lower()
        return None

    def searched_path(self, path):
        if path in SHARED_FILES:
            return "shared"
        m = re.match(r"^records/workstreams/([a-z0-9][a-z0-9_-]{1,63})/([^/]+)$", path)
        if m and m.group(2) in WS_FILES and (self.scope is None or m.group(1) == self.scope):
            return m.group(1)
        return None

    # -- source 1-2: records on every copy
    def records(self, top):
        remote, base_name = E("REMOTE", "origin"), E("BASE", "main")
        has_remote = git("remote", "get-url", remote)[0] == 0
        status = ("VERIFIED", "local repository, no remote")
        if has_remote:
            marker = os.path.join(git("rev-parse", "--absolute-git-dir")[1].decode().strip(), "rk_last_full_fetch")
            if E("NO_FETCH", "0") != "1":
                rc, _, err = git("fetch", "-q", "--prune", remote, f"+refs/heads/*:refs/remotes/{remote}/*",
                                 timeout=num("FETCH_TIMEOUT_S", 60))
                if rc == 0:
                    try:
                        open(marker, "w", encoding="utf-8").write(rv.fmt_utc(self.now) + "\n")
                    except OSError:
                        pass
                    status = ("VERIFIED", f"fetched {remote} at {rv.fmt_utc(self.now)}")
                else:
                    status = ("STALE", "git fetch FAILED (%s)" % ((err.strip().splitlines() or ["?"])[-1][:120]))
            else:
                last = None
                try:
                    last = rv.parse_utc(open(marker, encoding="utf-8").read().strip())
                except OSError:
                    pass
                age = (self.now - last[0]).total_seconds() / 60 if last else None
                if age is not None and age <= num("FETCH_MAX_AGE_MIN", 15):
                    status = ("VERIFIED", f"NO_FETCH=1; last full fetch {int(age)} min ago")
                else:
                    status = ("STALE", "NO_FETCH=1 and the last full fetch was " +
                              (f"{age / 60:.1f} h ago" if age is not None else "never recorded"))
        base = f"{remote}/{base_name}" if has_remote and rev(f"{remote}/{base_name}") else None
        if base is None:
            base = base_name if rev(base_name) else ("HEAD" if rev("HEAD") else None)
            if has_remote:
                status = ("STALE", f"no {remote}/{base_name}; searched {base or 'nothing'} instead")
        if base is None:
            raise Usage("no commits to search")
        base_sha = rev(base)
        base_blobs = tree_blobs(base)

        def relevant(blobs):
            return {p: s for p, s in blobs.items() if self.searched_path(p)}

        def differs(blobs):
            rb, bb = relevant(blobs), relevant(base_blobs)
            return rb != bb

        def merged(sha):
            return git("merge-base", "--is-ancestor", sha, base_sha)[0] == 0

        copies = [{"label": base, "tag": f"{base}@{base_sha[:7]}", "role": "authoritative",
                   "blobs": relevant(base_blobs)}]
        seen = {base_sha}
        refs = []
        if has_remote:
            refs += [("remote", r) for r in git("for-each-ref", "--format=%(refname:short)",
                                               f"refs/remotes/{remote}")[1].decode().split()]
        refs += [("local", r) for r in git("for-each-ref", "--format=%(refname:short)", "refs/heads")[1].decode().split()]
        for kind, r in refs:
            if r in (base, remote) or r.endswith("/HEAD"):
                continue
            sha = rev(r)
            if not sha or sha in seen or merged(sha):
                continue
            blobs = tree_blobs(sha)
            if not differs(blobs):
                continue
            seen.add(sha)
            pushed = kind == "local" and has_remote and any(
                rev(x) == sha for x in git("for-each-ref", "--format=%(refname:short)",
                                           f"refs/remotes/{remote}")[1].decode().split())
            if pushed:
                continue
            label = r if kind == "remote" else f"local {r}"
            copies.append({"label": label, "tag": f"{label}@{sha[:7]}" + (" (not pushed)" if kind == "local" else ""),
                           "role": "candidate", "blobs": relevant(blobs)})
        head = rev("HEAD")
        if head and head not in seen and not merged(head):
            blobs = tree_blobs(head)
            if differs(blobs):
                seen.add(head)
                copies.append({"label": "HEAD", "tag": f"HEAD@{head[:7]} (detached)", "role": "candidate",
                               "blobs": relevant(blobs)})
        # uncommitted working-tree changes to any searched file
        wt, wt_data = {}, {}
        head_blobs = relevant(tree_blobs("HEAD")) if head else {}
        cands = set(head_blobs) | {p for p in SHARED_FILES}
        wsroot = os.path.join(top, "records", "workstreams")
        if os.path.isdir(wsroot):
            for slug in os.listdir(wsroot):
                for fn in WS_FILES:
                    cands.add(f"records/workstreams/{slug}/{fn}")
        for p in sorted(cands):
            if not self.searched_path(p):
                continue
            fp = os.path.join(top, p)
            if os.path.isfile(fp):
                h, data = hash_object(fp)
                if h != head_blobs.get(p):
                    wt[p], wt_data[h] = h, data
        if wt:
            copies.append({"label": "WORKTREE", "tag": "WORKTREE (uncommitted)", "role": "candidate", "blobs": wt})
        data = cat_blobs([s for c in copies for s in c["blobs"].values() if s not in wt_data])
        data.update(wt_data)
        n_files = 0
        for c in copies:
            for p, sha in sorted(c["blobs"].items()):
                b = data.get(sha)
                if b is None:
                    continue
                n_files += 1
                ws = self.searched_path(p)
                for rid, text, d in items_of(p, b.decode("utf-8", "replace")):
                    label = p[len("records/"):]
                    self.consider("rec", ws, rid, f"{c['tag']} {c['role']}", text, d, label)
            self.source_lines.append(f"  records  {c['tag']} [{c['role']}] ({len(c['blobs'])} file(s))")
        scope_note = f"workstream {self.scope} + shared records" if self.scope else "all workstreams + shared"
        self.coverage.append(("records", status[0], f"{status[1]}; {len(copies)} cop{'y' if len(copies) == 1 else 'ies'}"
                                                    f", {n_files} file read(s); scope: {scope_note}"))
        if self.scope:
            self.not_searched.append(f"other workstreams' records (out of scope for {self.scope}; by design)")

    # -- sources.conf
    def load_conf(self, top):
        path = E("SOURCES_CONF") or os.path.join(top, "records", "tools", "sources.conf")
        conf = {}
        if os.path.isfile(path):
            for line in open(path, encoding="utf-8", errors="replace"):
                line = line.split("#")[0].strip()
                if line:
                    parts = line.split()
                    conf[parts[0]] = parts[1:]
        self.conf = conf

    def waived(self, name):
        v = self.conf.get(name)
        if v and v[0].lower() == "none":
            return " ".join(v[1:]) or "no reason given"
        if self.records_only and name in ("project_files", "uploads", "owner"):
            return "RECORDS_ONLY=1"
        return None

    # -- source 3: frozen records
    def frozen(self, pf):
        fdir = E("FROZEN_DIR") or os.path.join(pf, "records")
        files = (E("FROZEN_FILES") or "STATUS.md OPEN_ITEMS.md DECISIONS.md").split()
        if not os.path.isdir(fdir):
            req = (self.conf.get("frozen") or ["optional"])[0].lower() == "required"
            if req:
                self.coverage.append(("frozen", "MISSING", f"{fdir} absent"))
                self.not_searched.append(f"frozen records ({fdir} absent)")
            return
        n = 0
        for f in files:
            fp = os.path.join(fdir, f)
            if os.path.isfile(fp):
                n += 1
                for rid, text, d in items_of(f, open(fp, encoding="utf-8", errors="replace").read()):
                    self.consider("rec", "shared", f"{f}:{rid.split(':')[-1]}", f"frozen {f}", text, d, f)
        self.source_lines.append(f"  frozen   {fdir} ({n} of {len(files)} file(s))")
        self.coverage.append(("frozen", "VERIFIED", f"{n} file(s) read"))

    # -- source 4: project files
    def project_files(self, pf):
        if self.waived("project_files"):
            self.coverage.append(("pf", "WAIVED", self.waived("project_files")))
            return
        if not os.path.isdir(pf):
            self.coverage.append(("pf", "MISSING", f"{pf} absent"))
            self.not_searched.append(f"project files ({pf} absent)")
            return
        pf = os.path.realpath(pf)
        max_bytes = int(num("PF_MAX_MB", 20) * 1024 * 1024)
        max_depth = int(num("PF_MAX_DEPTH", 12))
        cnt = {"eligible": 0, "searched": 0, "skipped": 0, "failed": 0, "unsupported": 0, "media": 0}
        skipped, failed, unsupported = [], [], []
        owner_dir = os.path.dirname(self.owner_index())
        for d, dirs, files in os.walk(pf):
            rel_d = os.path.relpath(d, pf)
            depth = 0 if rel_d == "." else rel_d.count(os.sep) + 1
            keep = []
            for x in sorted(dirs):
                rp = os.path.normpath(os.path.join(rel_d, x)).replace(os.sep, "/")
                full = os.path.join(d, x)
                if rp in ("records", "uploads") or x.startswith(".") or full == owner_dir or \
                        x.endswith(".generations"):
                    continue
                m = re.search(r"(?:^|/)workstreams/([a-z0-9][a-z0-9_-]{1,63})$", rp)
                if m and self.scope and m.group(1) != self.scope:
                    continue  # another workstream's folder: out of scope, never read or counted
                if depth >= max_depth:
                    cnt["skipped"] += 1
                    skipped.append(rp + "/ (depth)")
                    continue
                keep.append(x)
            dirs[:] = keep
            for f in sorted(files):
                fp = os.path.join(d, f)
                rel = os.path.relpath(fp, pf).replace(os.sep, "/")
                if f.startswith("."):
                    continue
                try:
                    size = os.path.getsize(fp)
                    with open(fp, "rb") as fh:
                        head = fh.read(4096)
                except OSError as e:
                    cnt["failed"] += 1
                    failed.append(f"{rel} ({e.__class__.__name__})")
                    continue
                mt = sniff(head)
                if mt.startswith(MEDIA_PREFIXES):
                    cnt["media"] += 1
                    continue
                cnt["eligible"] += 1
                if size > max_bytes:
                    cnt["skipped"] += 1
                    skipped.append(f"{rel} ({size // 1048576} MB > PF_MAX_MB)")
                    continue
                try:
                    lines = self.text_lines(fp, mt)
                except UnsupportedFile as e:
                    cnt["unsupported"] += 1
                    unsupported.append(f"{rel} ({e})")
                    continue
                except (OSError, zipfile.BadZipFile, UnicodeError) as e:
                    cnt["failed"] += 1
                    failed.append(f"{rel} ({e.__class__.__name__})")
                    continue
                cnt["searched"] += 1
                sup = None
                if mt == "text/plain":
                    m = re.search(r"SUPERSEDED (\d{4}-\d{2}-\d{2})", "\n".join(lines[:15]))
                    sup = m.group(0) if m else None
                n_hits = 0
                for n, line in lines_with_numbers(lines):
                    m = DATE_RE.search(line)
                    dd = rv.parse_utc(m.group(1))[0].date() if m and rv.parse_utc(m.group(1)) else None
                    before = len(self.hits)
                    self.consider("pf", None, f"{rel}:{n}", "project file", line[:200], dd,
                                  f"[{sup}: read the decision log, not this file]" if sup else
                                  "[draft: records what was known when written; not a status source]")
                    n_hits += len(self.hits) - before
        detail = ", ".join(f"{k} {v}" for k, v in cnt.items())
        self.source_lines.append(f"  pf       {pf} ({detail})")
        for x in skipped[:5]:
            self.not_searched.append(f"project file skipped: {x}")
        for x in failed[:5]:
            self.not_searched.append(f"project file failed: {x}")
        for x in unsupported[:5]:
            self.not_searched.append(f"project file unsupported: {x}")
        if cnt["media"]:
            self.not_searched.append(f"{cnt['media']} image/audio/video file(s) in project files (open them)")
        st = "PARTIAL" if (cnt["skipped"] or cnt["failed"] or cnt["unsupported"]) else "VERIFIED"
        self.coverage.append(("pf", st, detail + ("; scope: " + self.scope if self.scope else "")))

    def text_lines(self, fp, mt):
        if mt in ("text/plain", "application/json", "image/svg+xml"):
            return open(fp, encoding="utf-8", errors="replace").read().replace("\r", "").split("\n")
        if mt == "application/zip":
            out = []
            with zipfile.ZipFile(fp) as z:
                for info in z.infolist()[:2000]:
                    out.append(f"[zip member] {info.filename}")
                    if info.file_size <= 2 * 1024 * 1024 and not info.is_dir():
                        b = z.read(info)
                        if sniff(b[:4096]) in ("text/plain", "application/json"):
                            out += [f"[{info.filename}] {ln}" for ln in b.decode("utf-8", "replace").split("\n")]
            return out
        if mt == "application/pdf":
            exe = shutil.which("pdftotext")
            if not exe:
                raise UnsupportedFile("pdf; pdftotext not installed")
            r = subprocess.run([exe, "-q", fp, "-"], capture_output=True, timeout=60)
            if r.returncode != 0:
                raise OSError("pdftotext failed")
            return r.stdout.decode("utf-8", "replace").split("\n")
        raise UnsupportedFile(mt)

    # -- source 5: uploads
    def uploads(self, pf):
        up = E("UPLOADS_DIR") or os.path.join(pf, "uploads")
        if self.waived("uploads"):
            self.coverage.append(("uploads", "WAIVED", self.waived("uploads")))
            return
        if not os.path.isdir(up):
            self.coverage.append(("uploads", "MISSING", f"{up} absent"))
            self.not_searched.append(f"uploads ({up} absent)")
            return
        types, cnt = {}, {"eligible": 0, "searched": 0, "failed": 0, "unsupported": 0, "media": 0}
        for d, _dirs, files in os.walk(up):
            for f in sorted(files):
                fp = os.path.join(d, f)
                rel = os.path.relpath(fp, up)
                try:
                    with open(fp, "rb") as fh:
                        head = fh.read(4096)
                except OSError:
                    cnt["failed"] += 1
                    continue
                mt = sniff(head)
                types[mt] = types.get(mt, 0) + 1
                if mt.startswith(MEDIA_PREFIXES):
                    cnt["media"] += 1
                    continue
                cnt["eligible"] += 1
                try:
                    lines = self.text_lines(fp, mt)
                except UnsupportedFile:
                    cnt["unsupported"] += 1
                    continue
                except (OSError, zipfile.BadZipFile, UnicodeError):
                    cnt["failed"] += 1
                    continue
                cnt["searched"] += 1
                c = sum(1 for ln in lines if self.terms.full(self.terms.matched(ln)))
                if c:
                    # never print upload text: a count per file only
                    self.hits.append({"kind": "up", "ws": None, "id": rel, "tags": ["upload"], "date": None,
                                      "text": f"{mt}, {c} matching line(s)", "extra": ""})
        inv = ", ".join(f"{v} {k}" for k, v in sorted(types.items(), key=lambda x: -x[1]))
        self.source_lines.append(f"  uploads  {up}: {inv or 'empty'}")
        st = "PARTIAL" if (cnt["failed"] or cnt["unsupported"]) else "VERIFIED"
        self.coverage.append(("uploads", st, ", ".join(f"{k} {v}" for k, v in cnt.items())))

    # -- source 6: owner messages
    def owner_index(self):
        pf = E("PF_DIR", "/mnt/project-files")
        return E("OWNER_INDEX") or os.path.join(pf, "evidence", "owner-messages", "OWNER_MESSAGES.jsonl")

    def owner(self, top):
        idx = self.owner_index()
        if self.waived("owner"):
            self.coverage.append(("owner", "WAIVED", self.waived("owner")))
            return
        stem = idx[:-6] if idx.endswith(".jsonl") else idx
        ptr_path = stem + ".current.json"
        rows, cov, gen, status = [], None, None, None
        if os.path.exists(ptr_path):
            try:
                ptr = json.load(open(ptr_path, encoding="utf-8"))
                gdir = os.path.join(stem + ".generations", ptr["generation"])
                man_raw = open(os.path.join(gdir, "MANIFEST.json"), "rb").read()
                if hashlib.sha256(man_raw).hexdigest() != ptr.get("manifest_sha256"):
                    raise ValueError("manifest does not match the pointer")
                man = json.loads(man_raw.decode("utf-8"))
                blobs = {}
                for name, digest in man["files"].items():
                    b = open(os.path.join(gdir, name), "rb").read()
                    if hashlib.sha256(b).hexdigest() != digest:
                        raise ValueError(f"{name} does not match its manifest")
                    blobs[name] = b
                rows = [json.loads(x) for x in blobs["index.jsonl"].decode("utf-8").splitlines() if x.strip()]
                cov = json.loads(blobs["coverage.json"].decode("utf-8"))
                gen = (ptr["generation"], json.loads(blobs["watermark.json"].decode("utf-8")).get("built_utc"))
                status = man.get("status")
            except (OSError, ValueError, KeyError) as e:
                self.coverage.append(("owner", "UNVERIFIED", f"current index generation failed verification: {e}"))
                self.not_searched.append("owner messages (index generation invalid; rebuild it)")
                return
        elif os.path.isfile(idx):
            rows = [json.loads(x) for x in open(idx, encoding="utf-8") if x.strip()]
        else:
            self.coverage.append(("owner", "MISSING", f"no index at {idx}"))
            self.not_searched.append(f"owner messages (no index at {idx}; read the threads and project chat)")
            return
        threads = None
        if self.scope:
            threads = self.scope_threads(top)
        n_in = 0
        for m in rows:
            tid = str(m.get("thread_id") or "")
            if threads is not None and tid not in threads:
                continue
            n_in += 1
            body = m.get("body") or ""
            label = f"{m.get('created_at')}  {m.get('where', '?')}  {m.get('id')}"
            if m.get("truncated"):
                label += "  [TRUNCATED body: re-fetch with full_bodies=true]"
            if self.show:
                label += "  " + " ".join(body.split())[:160]
            ca = rv.parse_utc((m.get("created_at") or "")[:19].replace("T", " ")[:16])
            self.consider("om", None, label, "owner message", body, ca[0].date() if ca else None)
        if cov is None:
            self.coverage.append(("owner", "UNVERIFIED", f"{len(rows)} message(s) but no coverage manifest: the newest "
                                                         "message time does not show earlier messages were captured"))
            self.not_searched.append("owner messages the legacy index never captured (unknown without coverage)")
        else:
            th = cov.get("threads", {})
            if threads is not None:
                th = {k: v for k, v in th.items() if k in threads}
            bad = sorted(k for k, v in th.items() if v.get("status") != "complete")
            trunc = [m.get("id") for m in rows if m.get("truncated") and (threads is None or
                                                                           str(m.get("thread_id")) in threads)]
            missing = sorted(threads - set(th)) if threads else []
            failed = (status or {}).get("failed_inputs") or []
            detail = f"generation {gen[0]}, built {gen[1]}, {n_in} message(s) in scope, {len(th)} thread(s)"
            # freshness is judged per thread, by each thread's own capture time (REG-042)
            caps = {}
            for tid, t in th.items():
                c = t.get("captured_utc")
                if not c:
                    pc = [p.get("captured_utc") for p in t.get("pages", [])]
                    c = min(pc) if pc and all(pc) else None
                caps[tid] = c
            stale = []
            for tid in sorted(caps):
                when = rv.parse_utc(caps[tid] or "")
                if not when or (self.now - when[0]).total_seconds() / 60 > self.index_max_min:
                    stale.append(f"{tid} (captured {caps[tid] or 'at an unknown time'})")
            why = []
            if threads is not None and not threads:
                self.coverage.append(("owner", "PARTIAL", f"no thread id for workstream {self.scope} in REGISTRY.md"))
                self.not_searched.append(f"owner messages for {self.scope} (its thread id is not in REGISTRY.md)")
            else:
                if missing:
                    why.append("%d required thread(s) never captured: %s" % (len(missing), ", ".join(missing[:5])))
                if not th and not missing:
                    why.append("no thread captured")
                if bad:
                    why.append("%d thread(s) partial or unknown (%s)" % (len(bad), ", ".join(bad[:3])))
                if trunc:
                    why.append("%d truncated body(ies)" % len(trunc))
                if status is None:
                    why.append("the generation records no input status (built by an older tool): import again")
                elif failed:
                    why.append("%d input(s) failed during the import and were not read since (%s)" % (
                        len(failed), ", ".join(os.path.basename(str(f.get("path", "?"))) for f in failed[:3])))
                elif status.get("coverage_complete") is not True:
                    why.append("the generation's manifest says its coverage is incomplete")
                if why:
                    self.coverage.append(("owner", "PARTIAL", f"{detail}; " + "; ".join(why)))
                    self.not_searched += ["owner messages: " + w for w in why]
                elif stale:
                    self.coverage.append(("owner", "STALE", f"{detail}; thread(s) captured more than "
                                                            f"INDEX_MAX_AGE_MIN={self.index_max_min:g} minutes ago: "
                                                            + ", ".join(stale[:5])))
                else:
                    self.coverage.append(("owner", "VERIFIED", detail))
            if caps:
                since = ", ".join(f"{tid} after {caps[tid] or 'unknown'}" for tid in sorted(caps)[:5])
                more = f" and {len(caps) - 5} more thread(s)" if len(caps) > 5 else ""
                self.not_searched.append(f"owner messages newer than each thread's capture: {since}{more} (read "
                                         "those threads and the project chat since then)")
        if threads is not None:
            self.not_searched.append(f"owner messages outside the {self.scope} thread (out of scope; by design)")
        self.source_lines.append(f"  owner    {idx} ({len(rows)} message(s)" + (f", {n_in} in scope)" if threads
                                                                                 is not None else ")"))

    def scope_threads(self, top):
        p = os.path.join(top, "records", "REGISTRY.md")
        out = set()
        if os.path.isfile(p):
            header = None
            for line in open(p, encoding="utf-8", errors="replace"):
                if not line.strip().startswith("|"):
                    continue
                cells = [c.strip().strip("`") for c in rv.md_cells(line.strip())]
                if header is None:
                    header = [c.lower() for c in cells]
                    continue
                if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                    continue
                row = dict(zip(header, cells))
                if row.get("slug") == self.scope:
                    for tid in re.split(r"[,\s]+", row.get("thread id", "")):
                        if re.fullmatch(r"[A-Za-z0-9_-]{3,}", tid) and tid.upper() != "TBD":
                            out.add(tid)
        return out

    # -- run
    def run(self):
        rc, out, _ = git("rev-parse", "--show-toplevel")
        if rc != 0:
            raise Usage("not in a git repository")
        top = out.decode().strip()
        self.scope = self.resolve_scope(top)
        aliases = load_aliases(self.a.aliases or os.path.join(top, "records", "SEARCH_ALIASES.tsv"))
        self.terms = Terms(self.a.terms, "any" if self.a.any else "all", aliases)
        self.load_conf(top)
        pf = E("PF_DIR", "/mnt/project-files")
        os.chdir(top)
        self.records(top)
        self.frozen(pf)
        self.project_files(pf)
        self.uploads(pf)
        self.owner(top)
        return self.report()

    def report(self):
        who = E("CHECK_RUN_BY") or git("config", "user.name")[1].decode().strip() or "unknown"
        window = ""
        if self.since or self.until:
            window = f" | window {self.since or '...'}..{self.until or '...'}"
        print(f"PRE-ASK CHECK RUN {rv.fmt_utc(self.now)} | by {who} | terms({self.terms.mode}): "
              f"{self.terms.describe()}{window} | scope: {self.scope or 'all workstreams'} | rk {rv.VALIDATOR_VERSION}")
        if self.migrate:
            print(self.migrate)
        print("SOURCES")
        for line in self.source_lines:
            print(line)
        print("COVERAGE")
        for name, st, detail in self.coverage:
            print(f"  {name:<8} {st:<10} {detail}")
        for line in self.not_searched:
            print("NOT SEARCHED  " + line)
        print("OUT OF SCOPE  image, audio and video content (open them), connector items, Claude Docs, PR comments, "
              "and this conversation itself")
        merged, order = {}, []
        for h in self.hits:
            k = (h["kind"], h["ws"], h["id"], h["text"])
            if k not in merged:
                merged[k] = h
                order.append(k)
            elif h["tags"][0] not in merged[k]["tags"]:
                merged[k]["tags"].append(h["tags"][0])
        rec = [merged[k] for k in order if merged[k]["kind"] == "rec"]
        other = [merged[k] for k in order if merged[k]["kind"] != "rec"]
        for h in rec:
            where = f"{h['ws']}: " if h["ws"] and h["ws"] != "shared" else ""
            print(f"HIT {h['id']}  {where}{h['extra']}  [{', '.join(h['tags'])}]\n    {h['text']}")
        for h in other:
            if h["kind"] == "pf":
                print(f"HIT PF:{h['id']}" + (f"  {h['text']}" if self.show else "") + f"  {h['extra']}")
            elif h["kind"] == "up":
                print(f"HIT UPLOAD {h['id']}  {h['text']}")
            else:
                print(f"HIT MSG {h['id']}")
        bad = [(n, s) for n, s, _ in self.coverage if s not in OK_STATUSES]
        if rec or other:
            n_ids = len({(h["ws"], h["id"]) for h in rec})
            print(f"FOUND: records {n_ids}, project files {sum(1 for h in other if h['kind'] == 'pf')}, uploads "
                  f"{sum(1 for h in other if h['kind'] == 'up')}, owner messages "
                  f"{sum(1 for h in other if h['kind'] == 'om')}. Apply and cite these instead of asking; ask only "
                  "what they do not answer.")
            if not rec and other:
                print("NOTE: no decision or ledger entry matched. A draft is not a status source: search again with "
                      "the subject's other words before calling anything open, missing or undecided.")
            if any("candidate" in t for h in rec for t in h["tags"]) and \
                    not any("authoritative" in t for h in rec for t in h["tags"]):
                print("NOTE: every record hit is on a candidate copy (unmerged branch, local or uncommitted work), "
                      "not on the default branch.")
            print("COVERAGE: " + ("INCOMPLETE (%s). What was found stands; the sources marked above may hold more."
                                  % "; ".join("%s %s" % x for x in bad) if bad else "COMPLETE"))
            return 0
        near = self.near_matches()
        if bad:
            print("INCOMPLETE: nothing found for: %s, but the search did not cover every source (%s). This is not "
                  "\"no record\": complete the sources marked above, or say exactly which were not searched and list "
                  "the near-matches when you ask. Quote this output." % (self.terms.describe(),
                                                                          "; ".join("%s %s" % x for x in bad)))
            print("COVERAGE: INCOMPLETE")
            return 3
        print("NO RECORD FOUND for: %s in the sources listed above.%s Quote the COVERAGE lines and every NEAR-MATCH "
              "when you answer (REG-016)." % (self.terms.describe(), " Near-matches: %d." % near if near else
                                              " No near-matches."))
        print("COVERAGE: COMPLETE")
        return 1

    def near_matches(self):
        seen, n = set(), 0
        for x in self.near:
            k = (x["kind"], x["ws"], x["id"])
            if k in seen:
                continue
            seen.add(k)
            n += 1
            if n <= 15:
                where = f"{x['ws']}: " if x["ws"] and x["ws"] != "shared" else ""
                ident = x["id"] if x["kind"] != "pf" else "PF:" + x["id"]
                print(f"NEAR-MATCH {where}{ident}  [{x['tag']}]  {x['why']}")
        if n > 15:
            print(f"NEAR-MATCH ... and {n - 15} more")
        return n


class UnsupportedFile(Exception):
    pass


def lines_with_numbers(lines):
    for n, line in enumerate(lines, 1):
        if line.strip():
            yield n, line


def main(argv=None):
    ap = argparse.ArgumentParser(prog="ask_once_check.sh", description="Pre-ask check (see the file header).")
    ap.add_argument("--any", action="store_true", help="a hit needs ANY term (default: ALL terms)")
    ap.add_argument("--workstream", help="search this workstream (and shared records) only")
    ap.add_argument("--since", help="date window start, YYYY-MM-DD")
    ap.add_argument("--until", help="date window end, YYYY-MM-DD")
    ap.add_argument("--aliases", help="subject alias file (default records/SEARCH_ALIASES.tsv)")
    ap.add_argument("terms", nargs="+", help="terms; quote a phrase; a|b for alternatives")
    try:
        a = ap.parse_args(argv)
    except SystemExit:
        return 2
    try:
        return Search(a).run()
    except Usage as e:
        print(f"ask_once_check: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
