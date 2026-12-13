#!/usr/bin/env python3
"""Build, extend and verify the private owner-message index that ask_once_check.sh searches (rk-guard 1.0.3).

The index lives in PRIVATE storage (project files, a cloud drive), never in Git: owner messages can hold names and
values the records must not repeat. Python 3.8+ standard library only.

Codex Stage 8 (RK-045 to RK-050, REG-037):
  - Coverage, not a watermark (RK-045). Every saved reader page is kept in the coverage manifest by thread with its
    cursor, next cursor, has_more flag, message count, first/last id and SHA-256. A thread is COMPLETE only when its
    pages form a closed chain from the first page (no cursor) to a last page (no next cursor, has_more false).
    A missing intermediate page, a page without pagination data or a bare message makes the thread PARTIAL or
    UNKNOWN, and the run exits 3.
  - Revisions by (id, digest) (RK-046). A message that arrives again with different full text is a REVISION: the
    new text becomes current, the earlier one stays under "revisions", and the run reports it. A full body replaces
    a truncated one as a completion (T18: "prev_sha256" and a revision entry keep the earlier digest); a truncated
    body never replaces a full one.
  - Provenance (RK-047). --project is required. Every page must name its project ("project_id" or "project") and
    its thread ("thread_id", or a thread_id on every message). A page from another project, or a page that names no
    project, is not imported until it is resolved explicitly with --resolve THREAD_ID=PROJECT (or dropped with
    --exclude-thread THREAD_ID); the run exits 4 and publishes nothing.
  - Per-input outcomes (RK-048). Each input prints OK or FAILED; any failed input makes the run exit 3.
  - Truncation (RK-050). A body is truncated when it carries the reader's cut marker OR the source says so
    ("truncated": true, "body_complete": false, or "body_length"/"body_bytes" larger than the body).
  - Input status (REG-042). An input that cannot be read is recorded in the generation's coverage and in the
    "status" block of its MANIFEST.json, and stays recorded in every later generation until it is read successfully
    or explicitly given up with --forget-failed PATH. --verify and ask_once.py never certify such a generation as
    complete, and a generation without a status block (built by an older tool) is never complete either.
  - Message provenance (REG-042). A message whose own thread_id, project_id or project contradicts its page is a
    provenance error: the run exits 4 and publishes nothing.
  - One home per message id (REG-050). Every project field (project_id, projectId, project) and thread field
    (thread_id, threadId) of a page or message is compared on its own, so one agreeing field never outvotes
    another. A message id already indexed, or met earlier in the same run, under another thread or project is
    never updated from this page: the run exits 4 and publishes nothing. A 1.0.2 row that named no thread is
    adopted by the first page that carries it.
  - Capture time per thread (REG-042). Every page keeps the time it was captured, and each thread records the
    capture time of its oldest page, so ask_once.py judges freshness thread by thread: refreshing one thread never
    makes another look fresh. RK_NOW (YYYY-MM-DDTHH:MMZ) replaces the clock, for tests.
  - Atomic generations (RK-049). Each run writes a new generation directory (index.jsonl, coverage.json,
    watermark.json, MANIFEST.json with their SHA-256), re-reads and verifies it, and only then atomically replaces
    the <index>.current.json pointer. An interrupted run leaves the previous generation current. The flat files
    next to the index (<index>, .coverage.json, .watermark.json) are convenience copies written after the pointer.

Usage:
  owner_message_index.py --index PF/evidence/owner-messages/OWNER_MESSAGES.jsonl --project SLUG \\
      [--author user|assistant|any] [--where-map map.json] [--resolve THREAD=PROJECT ...] \\
      [--exclude-thread THREAD ...] [--forget-failed PATH ...] PAGE.json [PAGE.json ...]
  owner_message_index.py --index IDX --verify      verify the current generation and print coverage
  owner_message_index.py --index IDX --coverage    print coverage only
Exit: 0 = published and complete; 3 = INCOMPLETE (published, but truncated bodies, partial/unknown threads or failed
inputs remain; or --verify found a difference or an incomplete generation); 4 = provenance needs explicit resolution
or a message contradicts its page (nothing published);
2 = usage error or refused (nothing published).
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile

TRUNC_RE = re.compile(r"\[\s*(?:…|\.\.\.)\s*\+\d+\s+bytes\s+truncated", re.I)
KEEP_GENERATIONS = 5
SCHEMA = "rk-owner-index/2"
# Every field a reader page or message can name its project or thread in. Each one is compared on its own, so one
# agreeing field never outvotes another that names something else (REG-050).
PROJECT_FIELDS = ("project_id", "projectId", "project")
THREAD_FIELDS = ("thread_id", "threadId")


def sha256_str(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def utc_now() -> str:
    s = os.environ.get("RK_NOW", "").strip()
    if s:
        for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%MZ", "%Y-%m-%d"):
            try:
                return datetime.datetime.strptime(s, fmt).strftime("%Y-%m-%dT%H:%M:%SZ")
            except ValueError:
                pass
        raise SystemExit(f"usage: RK_NOW '{s}' is not YYYY-MM-DD or YYYY-MM-DDTHH:MMZ")
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def thread_captured(t):
    """Capture time of a thread's oldest page: a thread is only as fresh as its oldest captured page."""
    caps = [p.get("captured_utc") for p in t.get("pages", [])]
    if not caps or any(not c for c in caps):
        return None
    return min(caps)


def named_values(obj: dict, fields) -> list:
    """The distinct non-empty values an object gives for these fields, in field order (REG-050)."""
    out = []
    for k in fields:
        v = obj.get(k)
        if v not in (None, "") and str(v) not in out:
            out.append(str(v))
    return out


def indexed_thread(row: dict):
    """The thread an indexed message belongs to, or None when it is not known: a 1.0.2 row that named no thread
    (its thread_id was empty or the message's own id) is adopted by the first page that carries it (REG-050)."""
    tid = str(row.get("thread_id") or "")
    if not tid or (row.get("legacy") and tid == str(row.get("id"))):
        return None
    return tid


def stored_message(m, author: str) -> bool:
    """True for a message this run indexes: it has an id and a time, and its author matches --author."""
    return isinstance(m, dict) and bool(m.get("id")) and bool(m.get("created_at")) and \
        (author == "any" or str(m.get("author", "") or "") == author)


def is_truncated(m: dict, body: str) -> bool:
    if TRUNC_RE.search(body or ""):
        return True
    if m.get("truncated") is True or m.get("body_complete") is False:
        return True
    for k in ("body_length", "body_bytes"):
        v = m.get(k)
        if isinstance(v, int) and v > len((body or "").encode("utf-8")):
            return True
    return False


# ------------------------------------------------------------------------------------------------------ inputs

def objects_in_text(text):
    dec = json.JSONDecoder()
    spans = []
    for key in ('{"thread_id"', '{"messages"', '{"cursor"', '{"has_more"', '{"project'):
        i = text.find(key)
        while i != -1:
            try:
                obj, end = dec.raw_decode(text[i:])
                if isinstance(obj, dict) and "messages" in obj and not any(a <= i < b for a, b in spans):
                    spans.append((i, i + end))
                    yield obj
            except ValueError:
                pass
            i = text.find(key, i + 1)


def load(path):
    text = open(path, encoding="utf-8").read()
    try:
        obj = json.loads(text)
    except ValueError:
        return list(objects_in_text(text))
    if isinstance(obj, list) and obj and isinstance(obj[0], dict) and "text" in obj[0] and "id" not in obj[0]:
        joined = "".join(x.get("text", "") for x in obj)
        try:
            return [json.loads(joined)]
        except ValueError:
            return list(objects_in_text(joined))
    return [obj]


def pages_in(obj):
    """Yields reader pages (dicts with a 'messages' list). Bare messages are wrapped as a page with no pagination."""
    if isinstance(obj, list):
        if obj and all(isinstance(x, dict) and "id" in x and "created_at" in x for x in obj):
            yield {"messages": obj, "_bare": True}
            return
        for x in obj:
            yield from pages_in(x)
    elif isinstance(obj, dict):
        if isinstance(obj.get("messages"), list):
            yield obj
        elif "id" in obj and "created_at" in obj:
            yield {"messages": [obj], "_bare": True}
        else:
            for v in obj.values():
                if isinstance(v, (dict, list)):
                    yield from pages_in(v)


def page_record(page, raw_sha):
    msgs = [m for m in page["messages"] if isinstance(m, dict)]
    ids = [str(m.get("id")) for m in msgs if m.get("id")]
    has_pagination = not page.get("_bare") and any(k in page for k in ("cursor", "next_cursor", "has_more"))
    nxt = page.get("next_cursor")
    has_more = page.get("has_more")
    if has_more is None and has_pagination:
        has_more = bool(nxt)
    return {
        "cursor": page.get("cursor"),
        "next_cursor": nxt,
        "has_more": has_more,
        "paginated": has_pagination,
        "count": len(msgs),
        "first_id": ids[0] if ids else None,
        "last_id": ids[-1] if ids else None,
        "sha256": raw_sha,
    }


def thread_status(pages):
    """COMPLETE only for a closed chain first page -> ... -> last page. Returns (status, gaps)."""
    if not pages:
        return "unknown", ["no pages"]
    if any(not p.get("paginated") for p in pages):
        return "unknown", ["a page or message without pagination data (cursor/next_cursor/has_more)"]
    by_cursor = {}
    for p in pages:
        by_cursor[p.get("cursor")] = p
    gaps = []
    if None not in by_cursor:
        gaps.append("first page (no cursor) not captured")
    cur, seen = by_cursor.get(None), set()
    while cur is not None:
        key = cur.get("cursor")
        if key in seen:
            gaps.append(f"cursor loop at {key}")
            break
        seen.add(key)
        if not cur.get("has_more") and not cur.get("next_cursor"):
            break
        nxt = cur.get("next_cursor")
        if not nxt:
            gaps.append(f"page {key or 'first'} says has_more but gives no next_cursor")
            break
        if nxt not in by_cursor:
            gaps.append(f"missing page for cursor {nxt}")
            break
        cur = by_cursor[nxt]
    else:
        pass
    orphans = [c for c in by_cursor if c not in seen]
    if orphans and not gaps:
        gaps.append("pages outside the chain: " + ", ".join(str(c) for c in orphans[:3]))
    return ("complete" if not gaps else "partial"), gaps


# ------------------------------------------------------------------------------------------------- generations

def stem_of(index):
    return index[:-6] if index.endswith(".jsonl") else index


def write_atomic(path, data: bytes):
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".omi_tmp_")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def gen_files(rows, coverage, watermark):
    ordered = sorted(rows.values(), key=lambda r: (r["created_at"], r["id"]))
    index = "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in ordered).encode("utf-8")
    return {
        "index.jsonl": index,
        "coverage.json": (json.dumps(coverage, indent=2, sort_keys=True) + "\n").encode("utf-8"),
        "watermark.json": (json.dumps(watermark, indent=2, sort_keys=True) + "\n").encode("utf-8"),
    }


def read_current(index):
    """Returns (rows, coverage, pointer, manifest) from the current generation, or the legacy flat files (pointer and
    manifest None). Raises ValueError when the current generation fails its hash check."""
    stem = stem_of(index)
    ptr_path = stem + ".current.json"
    if os.path.exists(ptr_path):
        ptr = json.load(open(ptr_path, encoding="utf-8"))
        gdir = os.path.join(stem + ".generations", ptr["generation"])
        man_raw = open(os.path.join(gdir, "MANIFEST.json"), "rb").read()
        if sha256_bytes(man_raw) != ptr.get("manifest_sha256"):
            raise ValueError(f"generation {ptr['generation']}: MANIFEST.json does not match the pointer")
        man = json.loads(man_raw.decode("utf-8"))
        data = {}
        for name, digest in man["files"].items():
            b = open(os.path.join(gdir, name), "rb").read()
            if sha256_bytes(b) != digest:
                raise ValueError(f"generation {ptr['generation']}: {name} does not match its manifest")
            data[name] = b
        rows = {}
        for line in data["index.jsonl"].decode("utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                rows[r["id"]] = r
        return rows, json.loads(data["coverage.json"].decode("utf-8")), ptr, man
    rows = {}
    if os.path.exists(index):  # legacy (1.0.2) flat index: kept, but its coverage is unknown
        for line in open(index, encoding="utf-8"):
            if line.strip():
                r = json.loads(line)
                r.setdefault("revisions", [])
                r["legacy"] = True  # not page-verified until a reader page carries it again
                rows[r["id"]] = r
    cov = {"schema": SCHEMA, "project": "", "threads": {}}
    try:
        old = json.load(open(stem + ".watermark.json", encoding="utf-8"))
        cov["project"] = old.get("project", "")
    except (OSError, ValueError):
        pass
    return rows, cov, None, None


def publish(index, rows, coverage, watermark, status):
    stem = stem_of(index)
    gens = stem + ".generations"
    os.makedirs(gens, exist_ok=True)
    try:
        os.chmod(gens, 0o700)
    except OSError:
        pass
    files = gen_files(rows, coverage, watermark)
    manifest = {"schema": SCHEMA, "created_utc": watermark["built_utc"],
                "files": {n: sha256_bytes(b) for n, b in files.items()}, "status": status}
    man_raw = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8")
    existing = sorted(d for d in os.listdir(gens) if re.match(r"g\d{6}-", d))
    n = int(existing[-1][1:7]) + 1 if existing else 1
    gid = f"g{n:06d}-{sha256_bytes(man_raw)[:8]}"
    tmpdir = tempfile.mkdtemp(dir=gens, prefix=".building-")
    for name, b in list(files.items()) + [("MANIFEST.json", man_raw)]:
        with open(os.path.join(tmpdir, name), "wb") as fh:
            fh.write(b)
            fh.flush()
            os.fsync(fh.fileno())
    gdir = os.path.join(gens, gid)
    os.replace(tmpdir, gdir)
    for name, digest in manifest["files"].items():  # verify what is on disk before publishing it
        if sha256_bytes(open(os.path.join(gdir, name), "rb").read()) != digest:
            raise OSError(f"generation {gid}: {name} failed verification after writing")
    if os.environ.get("RK_OMI_INTERRUPT_BEFORE_PUBLISH") == "1":  # test hook: simulate a crash right here
        os._exit(9)
    ptr = {"generation": gid, "manifest_sha256": sha256_bytes(man_raw), "published_utc": watermark["built_utc"]}
    write_atomic(stem + ".current.json", (json.dumps(ptr, indent=2, sort_keys=True) + "\n").encode("utf-8"))
    # convenience copies for readers that do not follow the pointer
    write_atomic(index, files["index.jsonl"])
    write_atomic(stem + ".coverage.json", files["coverage.json"])
    write_atomic(stem + ".watermark.json", files["watermark.json"])
    for old in sorted(d for d in os.listdir(gens) if re.match(r"g\d{6}-", d))[:-KEEP_GENERATIONS]:
        shutil.rmtree(os.path.join(gens, old), ignore_errors=True)
    for d in os.listdir(gens):
        if d.startswith(".building-"):
            shutil.rmtree(os.path.join(gens, d), ignore_errors=True)
    return gid


# ------------------------------------------------------------------------------------------------------ import

def summarize(coverage, rows):
    threads = coverage.get("threads", {})
    counts = {"complete": 0, "partial": 0, "unknown": 0}
    for t in threads.values():
        counts[t["status"]] = counts.get(t["status"], 0) + 1
    trunc = sorted(r["id"] for r in rows.values() if r.get("truncated"))
    return counts, trunc


def print_coverage(coverage, rows):
    counts, trunc = summarize(coverage, rows)
    print(f"COVERAGE project {coverage.get('project') or '?'}: {counts['complete']} complete, {counts['partial']} "
          f"partial, {counts['unknown']} unknown thread(s); {len(rows)} message(s); {len(trunc)} truncated")
    for tid, t in sorted(coverage.get("threads", {}).items()):
        print(f"  thread {tid}: {t['status'].upper()} ({len(t['pages'])} page(s), captured "
              f"{thread_captured(t) or 'unknown'})" + (" | " + "; ".join(t["gaps"]) if t.get("gaps") else ""))
    for path, f in sorted(coverage.get("failed_inputs", {}).items()):
        print(f"  FAILED INPUT {path}: {f.get('reason')} (since {f.get('failed_utc')}); read it again, or give it up "
              "with --forget-failed")
    legacy = sum(1 for r in rows.values() if r.get("legacy"))
    if legacy:
        print(f"  {legacy} legacy index entr{'y' if legacy == 1 else 'ies'} from before coverage manifests: not "
              "page-verified")
    for i in trunc:
        print(f"  TRUNCATED {i}: re-fetch with full_bodies=true")


def complete(coverage, rows):
    counts, trunc = summarize(coverage, rows)
    return not trunc and not counts["partial"] and not counts["unknown"] and \
        not any(r.get("legacy") for r in rows.values()) and bool(coverage.get("threads")) and \
        not coverage.get("failed_inputs")


def incomplete_reasons(coverage, rows):
    counts, trunc = summarize(coverage, rows)
    why = []
    if trunc:
        why.append(f"truncated message bodies remain: {', '.join(trunc)}")
    if counts["partial"] or counts["unknown"]:
        why.append(f"{counts['partial']} partial and {counts['unknown']} unknown thread(s)")
    if coverage.get("failed_inputs"):
        why.append(f"{len(coverage['failed_inputs'])} input(s) failed and not yet read successfully")
    if any(r.get("legacy") for r in rows.values()):
        why.append("legacy entries without coverage")
    if not coverage.get("threads"):
        why.append("no thread captured")
    return why


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Build or verify the private owner-message index.")
    ap.add_argument("--index", required=True)
    ap.add_argument("--project", default="")
    ap.add_argument("--author", default="user", help="'user' (default), 'assistant' or 'any'")
    ap.add_argument("--where-map")
    ap.add_argument("--resolve", action="append", default=[], metavar="THREAD=PROJECT")
    ap.add_argument("--exclude-thread", action="append", default=[], metavar="THREAD")
    ap.add_argument("--forget-failed", action="append", default=[], metavar="PATH",
                    help="stop counting an earlier failed input (you confirm its messages are captured otherwise)")
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--coverage", action="store_true")
    ap.add_argument("inputs", nargs="*")
    a = ap.parse_args(argv)

    try:
        rows, coverage, ptr, manifest = read_current(a.index)
    except (OSError, ValueError, KeyError) as e:
        print(f"CURRENT GENERATION INVALID: {e}", file=sys.stderr)
        return 3
    if a.verify or a.coverage:
        if ptr is None and not rows:
            print("no index yet", file=sys.stderr)
            return 3
        print(f"GENERATION {ptr['generation'] if ptr else 'legacy (no generation pointer)'}: "
              f"{'verified' if ptr else 'unverified'}")
        print_coverage(coverage, rows)
        status = (manifest or {}).get("status")
        ok = bool(ptr) and complete(coverage, rows) and isinstance(status, dict) and \
            status.get("coverage_complete") is True and not status.get("failed_inputs")
        if not ok:
            why = incomplete_reasons(coverage, rows) if ptr else ["no verified generation"]
            if ptr and not isinstance(status, dict):
                why.append("the generation records no input status (built by an older tool): import again")
            elif ptr and isinstance(status, dict) and status.get("failed_inputs") and \
                    not coverage.get("failed_inputs"):
                why.append("the manifest records failed inputs")
            print(f"INCOMPLETE: {'; '.join(why) or 'manifest status says incomplete'}")
        return 0 if ok else 3
    if not a.project:
        print("REFUSED: --project is required (the index is bound to one project)", file=sys.stderr)
        return 2
    if not a.inputs:
        print("REFUSED: no input pages", file=sys.stderr)
        return 2
    if coverage.get("project") and coverage["project"] != a.project:
        print(f"REFUSED: index belongs to project '{coverage['project']}', not '{a.project}'", file=sys.stderr)
        return 2
    resolve = {}
    for x in a.resolve:
        if "=" not in x:
            print(f"REFUSED: --resolve needs THREAD=PROJECT, got '{x}'", file=sys.stderr)
            return 2
        t, p = x.split("=", 1)
        resolve[t.strip()] = p.strip()
    excluded = set(a.exclude_thread)
    where = json.load(open(a.where_map, encoding="utf-8")) if a.where_map else {}
    failed_before = dict(coverage.get("failed_inputs", {}))
    coverage = {"schema": SCHEMA, "project": a.project, "threads": dict(coverage.get("threads", {}))}

    # 1. read every input; provenance is decided before anything changes
    staged, failed, unresolved, read_ok = [], {}, [], set()
    for path in a.inputs:
        key = os.path.abspath(path)
        try:
            raw = open(path, "rb").read()
            objs = load(path)
        except (OSError, ValueError) as e:
            failed[key] = str(e)
            print(f"INPUT {path}: FAILED ({e})")
            continue
        pages = [p for o in objs for p in pages_in(o)]
        if not pages:
            failed[key] = "no reader page or message found"
            print(f"INPUT {path}: FAILED (no reader page or message found)")
            continue
        n_msgs = 0
        for i, page in enumerate(pages):
            msgs = [m for m in page["messages"] if isinstance(m, dict)]
            page_tids = named_values(page, THREAD_FIELDS)
            if len(page_tids) > 1:
                unresolved.append(f"{path} page {i + 1}: names more than one thread ({', '.join(page_tids)}); "
                                  "correct the input or leave it out")
                continue
            tid = page_tids[0] if page_tids else (
                msgs[0].get("thread_id") if msgs and all(m.get("thread_id") == msgs[0].get("thread_id")
                                                         for m in msgs) else None)
            if not tid:
                unresolved.append(f"{path} page {i + 1}: names no thread")
                continue
            tid = str(tid)
            if tid in excluded:
                continue
            projs = named_values(page, PROJECT_FIELDS)
            proj = projs[0] if projs else None
            if tid in resolve:
                proj_ok = resolve[tid] == a.project
                if not proj_ok:
                    continue  # explicitly resolved as another project's thread: not imported
            elif len(projs) > 1:
                unresolved.append(f"{path} thread {tid}: the page names more than one project ({', '.join(projs)}); "
                                  "correct the input or leave it out")
                continue
            elif not proj:
                unresolved.append(f"{path} thread {tid}: names no project (resolve with --resolve {tid}={a.project} "
                                  "or --exclude-thread)")
                continue
            elif proj != a.project:
                unresolved.append(f"{path} thread {tid}: belongs to project '{proj}', not '{a.project}' (foreign; "
                                  f"--exclude-thread {tid}, or --resolve {tid}={a.project} if it is really ours)")
                continue
            contradictions = []
            for m in msgs:  # every thread and project field of the message on its own (REG-042, REG-050)
                for m_thread in named_values(m, THREAD_FIELDS):
                    if m_thread != tid:
                        contradictions.append(f"message {m.get('id')} names thread {m_thread}")
                for m_project in named_values(m, PROJECT_FIELDS):
                    if m_project != a.project:
                        contradictions.append(f"message {m.get('id')} names project {m_project}")
            if contradictions:
                unresolved.append(f"{path} thread {tid}: {'; '.join(contradictions)}, which contradicts its page "
                                  f"(thread {tid}, project {proj or a.project}); correct the input or leave it out")
                continue
            staged.append((path, tid, page, sha256_bytes(raw) if len(pages) == 1 else
                           sha256_str(json.dumps(page, sort_keys=True, ensure_ascii=False))))
            n_msgs += len(msgs)
        read_ok.add(key)
        print(f"INPUT {path}: OK ({len(pages)} page(s), {n_msgs} message(s))")
    # A message id already indexed, or staged earlier in this run, under another thread or project is never
    # updated from this page: ids are unique, so a reused id is a provenance error, not a revision (REG-050).
    owner_of = {mid: (indexed_thread(r), r.get("project") or None, "the current index") for mid, r in rows.items()}
    for path, tid, page, _psha in staged:
        for m in page["messages"]:
            if not stored_message(m, a.author):
                continue
            mid = str(m["id"])
            k_tid, k_proj, k_where = owner_of.get(mid, (None, None, None))
            other = [f"thread {k_tid}"] if k_tid not in (None, tid) else []
            other += [f"project {k_proj}"] if k_proj not in (None, a.project) else []
            if other:
                unresolved.append(f"{path} thread {tid}: message {mid} already belongs to {' and '.join(other)} "
                                  f"(in {k_where}); a message id never moves to another thread or project: "
                                  "correct the input or leave it out")
            elif k_tid is None:
                owner_of[mid] = (tid, a.project, path)
    if unresolved:
        for u in unresolved:
            print(f"PROVENANCE {u}", file=sys.stderr)
        print("NOT PUBLISHED: foreign or ambiguous project data needs explicit resolution (exit 4)", file=sys.stderr)
        return 4

    # 2. apply pages: coverage and revisions; failed inputs stay recorded until read or explicitly given up
    added = completed = revised = kept_full = 0
    now = utc_now()
    failed_inputs = {k: v for k, v in failed_before.items() if k not in read_ok}
    for x in a.forget_failed:
        k = os.path.abspath(x)
        if failed_inputs.pop(k, None) is not None:
            print(f"FORGOTTEN failed input {k}: no longer counted (you confirmed its messages are captured otherwise)")
    for k, reason in failed.items():
        failed_inputs[k] = {"reason": reason, "failed_utc": failed_inputs.get(k, {}).get("failed_utc") or now}
    coverage["failed_inputs"] = dict(sorted(failed_inputs.items()))
    for path, tid, page, psha in staged:
        t = coverage["threads"].setdefault(tid, {"pages": [], "status": "unknown", "gaps": []})
        rec = page_record(page, psha)
        rec["captured_utc"] = now
        t["pages"] = [p for p in t["pages"] if p.get("sha256") != rec["sha256"] and not (
                      p.get("paginated") and rec["paginated"] and
                                                     p.get("cursor") == rec["cursor"])] + [rec]
        for m in page["messages"]:
            if not stored_message(m, a.author):
                continue
            author = str(m.get("author", "") or "")
            mid, body = str(m["id"]), m.get("body") or ""
            trunc = is_truncated(m, body)
            digest = sha256_str(body)
            place = m.get("where") or where.get(tid) or ("project chat" if tid == "project-chat" else f"thread {tid}")
            old = rows.get(mid)
            if old is not None and indexed_thread(old) is None:  # a 1.0.2 row that named no thread (REG-050)
                old.update({"thread_id": tid, "where": place})
            if old is not None and not old.get("project"):
                old["project"] = a.project
            if old is None:
                rows[mid] = {"id": mid, "created_at": m["created_at"], "author": author or a.author, "where": place,
                             "thread_id": tid, "project": a.project, "body": body, "body_sha256": digest,
                             "truncated": trunc, "origin": m.get("note") or os.path.basename(path), "revisions": []}
                added += 1
                continue
            if old.get("body_sha256") == digest:
                old.pop("legacy", None)
                continue
            if trunc and not old.get("truncated"):
                kept_full += 1  # a cut body never replaces a full one
                continue
            old.setdefault("revisions", []).append({
                "body": old.get("body", ""), "body_sha256": old.get("body_sha256"), "truncated": old.get("truncated"),
                "origin": old.get("origin"), "superseded_utc": now,
                "reason": "truncated body completed" if old.get("truncated") and not trunc else "edited"})
            if old.get("truncated") and not trunc:
                completed += 1
                old["prev_sha256"] = old.get("body_sha256")
            else:
                revised += 1
                print(f"REVISION {mid}: body changed ({old.get('body_sha256', '')[:12]} -> {digest[:12]}); the "
                      "earlier wording is kept under revisions")
            old.pop("legacy", None)
            old.update({"body": body, "body_sha256": digest, "truncated": trunc,
                        "origin": m.get("note") or os.path.basename(path)})
    for tid, t in coverage["threads"].items():
        t["status"], t["gaps"] = thread_status(t["pages"])
        t["captured_utc"] = thread_captured(t)
    if not rows:
        print("no matching messages found", file=sys.stderr)
        return 2
    newest = max(r["created_at"] for r in rows.values())
    _, trunc_ids = summarize(coverage, rows)
    why = incomplete_reasons(coverage, rows)
    watermark = {"project": a.project, "watermark_utc": newest, "messages": len(rows), "built_utc": now,
                 "truncated_count": len(trunc_ids), "truncated_ids": trunc_ids,
                 "coverage_complete": complete(coverage, rows),
                 "note": "Messages after watermark_utc are not in the index. Coverage and capture time are per "
                         "thread in coverage.json."}
    status = {"coverage_complete": watermark["coverage_complete"], "incomplete_reasons": why,
              "failed_inputs": [dict(path=k, **v) for k, v in sorted(failed_inputs.items())]}

    # 3. publish a verified generation, then switch the pointer
    try:
        gid = publish(a.index, rows, coverage, watermark, status)
    except OSError as e:
        print(f"NOT PUBLISHED: {e}; the previous generation stays current", file=sys.stderr)
        return 3
    print(f"index {a.index}: generation {gid}; added {added}, completed_truncated {completed}, revised {revised}, "
          f"kept_full_over_truncated {kept_full}, total {len(rows)}, watermark {newest}")
    print_coverage(coverage, rows)
    if failed or not watermark["coverage_complete"]:
        print(f"INCOMPLETE (exit 3): {'; '.join(why)}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
