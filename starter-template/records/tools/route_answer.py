#!/usr/bin/env python3
"""Receipt lifecycle for owner questions (rk-guard 1.0.4, Codex RK-024 / RK-039 / RK-040, REG-035).

One owner question moves through these stages, in its OWNING workstream only:

  ASKED -> CAPTURED -> DISPATCH_AUTHORIZED -> DELIVERED -> VISIBLY_RECORDED -> APPLIED -> RECONCILED
  side outcomes: FAILED (delivery did not arrive; retry), UNVERIFIABLE (the owner's answer, or the delivery or
  owning thread, cannot be read), SUPERSEDED (a corrected answer replaced this version), WITHDRAWN

records/workstreams/<slug>/QUESTION_ROUTING.csv keeps one row per (QID, Version) with its current status.
records/workstreams/<slug>/ROUTING_EVENTS.csv is the append-only receipt trail behind it: one row per stage with
the kind of proof (owner-message, owner-authorization, transport-ack, owning-thread-record, evidence, decision,
owner-answer-unverifiable, owning-thread-unverifiable, none) and its reference. rk_validate.py checks both files
against each other.

Rules this tool enforces (and rk_validate.py re-checks):
  - a transport acknowledgment can show DELIVERED or FAILED, never VISIBLY_RECORDED or RECONCILED;
  - RECONCILED needs VISIBLY_RECORDED (an owning-thread record) and APPLIED before it;
  - every stage after CAPTURED needs a captured owner answer: a CAPTURED event whose reference is one valid
    owner-message id, and an OwnerAnswer in QUESTION_ROUTING.csv that is not empty or a placeholder (REG-043,
    REG-051). No RECEIPT or ANSWER_ACCEPTED(...) line is printed for a question without one;
  - a missing owner record cannot be CAPTURED; an unreadable one is UNVERIFIABLE and stays outstanding until the
    owner's answer is captured (nothing can be recorded, applied or reconciled past it);
  - REG-051: 'capture --unverifiable' (owner-answer-unverifiable) can follow any stage before RECONCILED and
    withdraws the capture: no visible record, APPLIED, RECONCILED or receipt until the answer is captured again,
    and the same owner message can then be captured again. 'recorded --unverifiable' (owning-thread-unverifiable:
    the delivery or the owning thread cannot be read) leaves the capture standing;
  - a captured answer is never replaced in place, and a placeholder word (UNVERIFIABLE, UNKNOWN, TBD, N/A, NONE,
    ...) is never captured as the owner's verbatim answer;
  - recording the same receipt again changes nothing while it still stands (event ids are content hashes; a
    receipt recorded again after an owner-answer invalidation is its next occurrence, with its own id);
  - a corrected answer is a new version; the old one is marked SUPERSEDED, never edited in place;
  - a question id is matched by its number, as rk_validate.py does (REG-049, REG-054): ST-Q01 finds ST-Q1, 'ask'
    refuses a second spelling of an existing question, and every write uses the spelling already stored;
  - REG-066: no command takes a question id that rk_validate.py would refuse here: one with another form, a reserved
    prefix, or another prefix than records/REGISTRY.md gives this workstream;
  - every change updates the owning workstream's STATE.md 'Open Questions' count and nothing else.

Usage (from the repository root):
  route_answer.py ask WS QID --question TEXT [--ref MSG_ID]
  route_answer.py capture WS QID --answer TEXT (--ref OWNER_MSG_ID | --unverifiable REASON)
  route_answer.py authorize WS QID --ref REF [--kind owner-authorization|owner-message|decision]
  route_answer.py delivered WS QID --ref REF [--kind transport-ack|owning-thread-record]
  route_answer.py failed WS QID [--ref ACK] [--note TEXT]
  route_answer.py recorded WS QID (--ref OWNING_THREAD_MSG_ID | --unverifiable REASON)
  route_answer.py applied WS QID (--ref EVIDENCE [--kind evidence|decision] | --none REASON)
  route_answer.py reconcile WS QID
  route_answer.py correct WS QID --answer TEXT --ref OWNER_MSG_ID
  route_answer.py withdraw WS QID --ref REF [--kind owner-message|decision]
  route_answer.py repair WS            (bring QUESTION_ROUTING.csv statuses back in line with the event trail)
  route_answer.py status [WS] [--json]
Options: --version N (default: the QID's active version), --root DIR (default .), --now UTC (or RK_NOW).
Exit 0 = recorded (or already recorded) / status printed; 2 = usage; 3 = refused (nothing was changed).
This tool keeps the trail. It does not send messages and cannot make another thread do anything.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rk_validate as rv  # noqa: E402  (same directory; the one shared validator)

STATE_COUNT_RE = re.compile(r"(Open Questions:\*{0,2}\s*`?)(\d+)(`?)")


class Refused(Exception):
    pass


def now_utc(a):
    return rv.fmt_utc(rv.parse_now(a.now or os.environ.get("RK_NOW")))


def ws_dir(root, slug):
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{1,63}", slug or ""):
        raise Refused(f"'{slug}' is not a workstream slug")
    d = os.path.join(root, "records", "workstreams", slug)
    if not os.path.isdir(d):
        raise Refused(f"no workstream folder records/workstreams/{slug}/")
    return d


def read_rows(path, header):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8", newline="") as fh:
        rows = list(csv.reader(fh))
    if not rows or rows[0] != header:
        raise Refused(f"{path}: header must be {','.join(header)}")
    return [r for r in rows[1:] if any(c.strip() for c in r)]


def csv_bytes(header, rows):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(header)
    w.writerows(rows)
    return buf.getvalue().encode("utf-8")


class Lock:
    """Exclusive lock for one workstream's routing files (O_EXCL lock file, bounded wait, stale after 60 s)."""

    def __init__(self, d):
        self.path = os.path.join(d, ".route_answer.lock")

    def __enter__(self):
        deadline = time.monotonic() + 10
        while True:
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                os.write(fd, str(os.getpid()).encode())
                os.close(fd)
                return self
            except FileExistsError:
                try:
                    if time.time() - os.path.getmtime(self.path) > 60:
                        os.unlink(self.path)
                        continue
                except OSError:
                    pass
                if time.monotonic() > deadline:
                    raise Refused("another route_answer.py run holds the lock; try again")
                time.sleep(0.02)

    def __exit__(self, *exc):
        try:
            os.unlink(self.path)
        except OSError:
            pass
        return False


def check_qid(root, slug, qid):
    """Refuses a question id that rk_validate.py would refuse in this workstream (REG-066)."""
    ws_dir(root, slug)
    try:
        with open(os.path.join(root, "records", "REGISTRY.md"), encoding="utf-8") as fh:
            prefixes = rv.registered_prefixes(fh.read())
    except (OSError, UnicodeDecodeError):
        prefixes = None
    prefix = rv.question_prefix(qid)
    if prefixes is None:  # a registry from before 1.0.3 names no prefixes, so any valid one may be right
        if prefix is None:
            raise Refused(f"'{qid}' is not a question id: it is written <PREFIX>-Qnn, for example ST-Q1, and the "
                          f"prefixes {', '.join(sorted(rv.RESERVED_PREFIXES))} are reserved")
    elif not prefixes.get(slug):
        raise Refused(f"records/REGISTRY.md gives the workstream '{slug}' no valid prefix; add one there first")
    elif prefix != prefixes[slug]:
        raise Refused(f"'{qid}' is not a question id of '{slug}': records/REGISTRY.md says {prefixes[slug]}, so it is "
                      f"written {prefixes[slug]}-Qnn, for example {prefixes[slug]}-Q1")


def same_qid(a, b):
    """ST-Q1, ST-Q01 and ST-Q001 are one question: ids compare by number, as in rk_validate.py (REG-049, REG-054)."""
    return rv.canonical_qid(a.strip()) == rv.canonical_qid(b.strip())


class Workstream:
    def __init__(self, root, slug):
        self.slug = slug
        self.dir = ws_dir(root, slug)
        self.routing_path = os.path.join(self.dir, "QUESTION_ROUTING.csv")
        self.events_path = os.path.join(self.dir, "ROUTING_EVENTS.csv")
        self.state_path = os.path.join(self.dir, "STATE.md")
        self.rows = read_rows(self.routing_path, rv.ROUTING_HEADER)
        self.events = read_rows(self.events_path, rv.EVENTS_HEADER)
        self.orig = (self._routing_bytes(), self._events_bytes())

    def _routing_bytes(self):
        return csv_bytes(rv.ROUTING_HEADER, self.rows)

    def _events_bytes(self):
        return csv_bytes(rv.EVENTS_HEADER, self.events)

    def spelling(self, qid):
        """The spelling this workstream already stores for question QID, compared by number (REG-054)."""
        return next((r[0].strip() for r in self.rows if same_qid(r[0], qid)), qid)

    def row(self, qid, version):
        for r in self.rows:
            if same_qid(r[0], qid) and r[1].strip() == str(version):
                return r
        return None

    def versions(self, qid):
        return sorted(int(r[1]) for r in self.rows if same_qid(r[0], qid) and r[1].strip().isdigit())

    def active_version(self, qid):
        act = [int(r[1]) for r in self.rows if same_qid(r[0], qid) and r[3].strip() in rv.ROUTING_ACTIVE]
        return max(act) if act else None

    def chain(self, qid, version):
        return [e for e in self.events if same_qid(e[1], qid) and e[2].strip() == str(version)]

    def outstanding(self):
        return sum(1 for r in self.rows if r[3].strip() in rv.ROUTING_OUTSTANDING)

    def add_event(self, qid, version, status, kind, ref, when, note=""):
        """Returns False when this exact receipt is already recorded and still stands (idempotent, REG-051)."""
        chain = [(e[3].strip(), e[4].strip(), e[5].strip()) for e in self.chain(qid, version)]
        ev = (status, kind, (ref or "").strip())
        if rv.receipt_stands(chain, ev):
            return False
        probs = rv.check_event_chain(chain + [ev])
        if probs:
            raise Refused(f"{self.slug}/{qid} v{version}: " + "; ".join(probs))
        eid = rv.routing_event_id(qid, version, status, kind, ev[2], chain.count(ev) + 1)
        self.events.append([eid, qid, str(version), status, kind, ev[2], when, note])
        r = self.row(qid, version)
        if r is not None:
            r[3], r[6] = status, when[:10]
        return True

    def save(self, now):
        """Events first (the authority), then the routing table, then the STATE.md count. Each write is atomic."""
        changed = []
        new_ev, new_rows = self._events_bytes(), self._routing_bytes()
        if new_ev != self.orig[1]:
            write_atomic(self.events_path, new_ev)
            changed.append("ROUTING_EVENTS.csv")
        if new_rows != self.orig[0]:
            write_atomic(self.routing_path, new_rows)
            changed.append("QUESTION_ROUTING.csv")
        if os.path.exists(self.state_path):
            t = open(self.state_path, encoding="utf-8").read()
            n = self.outstanding()
            t2, k = STATE_COUNT_RE.subn(lambda m: m.group(1) + str(n) + m.group(3), t, count=1)
            if k and t2 != t:
                write_atomic(self.state_path, t2.encode("utf-8"))
                changed.append("STATE.md")
        return changed


def write_atomic(path, data):
    d = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".rk_tmp_")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def resolve_version(ws, qid, a):
    if a.version:
        if ws.row(qid, a.version) is None:
            raise Refused(f"{ws.slug}/{qid} v{a.version} does not exist")
        return a.version
    v = ws.active_version(qid)
    if v is None:
        raise Refused(f"{ws.slug}/{qid} has no active version (ask it first)")
    return v


def receipt_problems(ws, qid, version):
    """Why this (QID, version) may not carry a receipt; empty when it may (REG-043)."""
    r = ws.row(qid, version)
    probs = []
    if r is None:
        return [f"{qid} v{version} has no QUESTION_ROUTING.csv row"]
    if rv.placeholder_answer(r[4]):
        probs.append("no captured owner answer in QUESTION_ROUTING.csv")
    chain = ws.chain(qid, str(version))
    probs += rv.check_event_chain([(e[3], e[4], e[5]) for e in chain])
    if not chain or chain[-1][3] != "RECONCILED":
        probs.append("not reconciled")
    if not any(e[3] == "VISIBLY_RECORDED" and e[5].strip() for e in chain):
        probs.append("no visible record in the owning thread")
    return probs


def receipt_lines(ws, qid, version):
    rec = [e for e in ws.chain(qid, version) if e[3] == "VISIBLY_RECORDED"]
    ref = rec[-1][5] if rec else "?"
    return (f"RECEIPT {ws.slug}/{qid} v{version} RECONCILED {ref}",
            f"ANSWER_ACCEPTED({qid},v{version},{ws.slug},{ws.outstanding()},{ref})")


def transition(a, status, kind, ref, note=""):
    when = now_utc(a)
    with Lock(ws_dir(a.root, a.workstream)):
        ws = Workstream(a.root, a.workstream)  # read under the lock
        qid = ws.spelling(a.qid)  # REG-054: write the stored spelling
        v = resolve_version(ws, qid, a)
        if status == "CAPTURED":
            r = ws.row(qid, v)
            captured_before = any(e[3].strip() == "CAPTURED" for e in ws.chain(qid, v))
            if r[4].strip() and r[4].strip() != a.answer.strip() and (
                    captured_before or r[3].strip() not in ("ASKED", "UNVERIFIABLE", "Open")):
                raise Refused(f"{ws.slug}/{qid} v{v} already holds a different answer: use 'correct' for a new "
                              "version")
            r[4], r[5] = a.answer.strip(), ref
        elif status in ("VISIBLY_RECORDED", "DELIVERED") and ref:
            ws.row(qid, v)[5] = ref
        fresh = ws.add_event(qid, v, status, kind, ref, when, note)  # checks the event chain first
        if status in rv.NEEDS_CAPTURED and rv.placeholder_answer(ws.row(qid, v)[4]):
            raise Refused(f"{ws.slug}/{qid} v{v}: no captured owner answer in QUESTION_ROUTING.csv; capture the "
                          f"owner's answer before {status}")
        if not fresh:
            print(f"ALREADY RECORDED {ws.slug}/{qid} v{v} {status} {kind}:{ref or '-'} (nothing changed)")
            return 0
        changed = ws.save(when)
    print(f"RECORDED {ws.slug}/{qid} v{v} {status} {kind}:{ref or '-'} | outstanding in {ws.slug}: "
          f"{ws.outstanding()} | wrote {', '.join(changed)}")
    if status == "RECONCILED":
        probs = receipt_problems(ws, qid, v)
        if probs:  # cannot happen through this tool; never print a receipt that does not hold
            print(f"NO RECEIPT {ws.slug}/{qid} v{v}: {'; '.join(probs)}", file=sys.stderr)
            return 3
        for line in receipt_lines(ws, qid, v):
            print(line)
    return 0


def cmd_ask(a):
    when = now_utc(a)
    with Lock(ws_dir(a.root, a.workstream)):
        ws = Workstream(a.root, a.workstream)
        if ws.versions(a.qid):  # compared by number: ST-Q01 is ST-Q1 (REG-054)
            stored = ws.spelling(a.qid)
            raise Refused(f"{ws.slug}/{a.qid} already exists{' as ' + stored if stored != a.qid else ''}; use "
                          "'correct' for a new version")
        ws.rows.append([a.qid, "1", a.question.strip(), "ASKED", "", a.ref or "", when[:10]])
        ws.add_event(a.qid, 1, "ASKED", "owning-thread-record" if a.ref else "none", a.ref or "", when)
        changed = ws.save(when)
    print(f"RECORDED {ws.slug}/{a.qid} v1 ASKED | outstanding in {ws.slug}: {ws.outstanding()} | wrote "
          f"{', '.join(changed)}")
    return 0


def refuse_placeholder(answer):
    if rv.placeholder_answer(answer):
        raise Refused(f"'{(answer or '').strip()}' is a placeholder, not the owner's verbatim answer: capture the "
                      "owner's own words (when their whole answer is such a word, include the question's subject, "
                      "for example 'Allergies: none')")


def cmd_capture(a):
    if a.unverifiable:  # the owner's own answer cannot be read: withdraws any capture (REG-051)
        a.answer = a.answer or ""
        return transition(a, "UNVERIFIABLE", rv.OWNER_ANSWER_UNVERIFIABLE, a.unverifiable.strip())
    if not a.ref:
        raise Refused("CAPTURED needs the owner's own message id (--ref); without it the answer is not captured. "
                      "Use --unverifiable REASON when the owner record cannot be read.")
    if not (a.answer or "").strip():
        raise Refused("CAPTURED needs the owner's answer verbatim (--answer)")
    refuse_placeholder(a.answer)
    return transition(a, "CAPTURED", "owner-message", a.ref)


def cmd_simple(status, default_kind):
    def run(a):
        kind = a.kind or default_kind
        return transition(a, status, kind, a.ref or "", a.note or "")
    return run


def cmd_recorded(a):
    if a.unverifiable:  # the delivery or the owning thread cannot be read: the capture stands (REG-051)
        return transition(a, "UNVERIFIABLE", rv.OWNING_THREAD_UNVERIFIABLE, a.unverifiable.strip())
    if not a.ref:
        raise Refused("VISIBLY_RECORDED needs the owning thread's own message id (--ref)")
    return transition(a, "VISIBLY_RECORDED", "owning-thread-record", a.ref)


def cmd_applied(a):
    if a.none:
        return transition(a, "APPLIED", "none", "", "none: " + a.none)
    if not a.ref:
        raise Refused("APPLIED needs the evidence of the change (--ref) or --none REASON")
    return transition(a, "APPLIED", a.kind or "evidence", a.ref)


def cmd_reconcile(a):
    return transition(a, "RECONCILED", "none", "")


def cmd_correct(a):
    if not a.ref or not (a.answer or "").strip():
        raise Refused("a correction needs the owner's new answer (--answer) and their message id (--ref)")
    refuse_placeholder(a.answer)
    when = now_utc(a)
    with Lock(ws_dir(a.root, a.workstream)):
        ws = Workstream(a.root, a.workstream)
        qid = ws.spelling(a.qid)  # REG-054: write the stored spelling
        old = resolve_version(ws, qid, a)
        new = max(ws.versions(qid)) + 1
        q = ws.row(qid, old)[2]
        ws.rows.append([qid, str(new), q, "CAPTURED", a.answer.strip(), a.ref, when[:10]])
        ws.add_event(qid, old, "SUPERSEDED", "owner-message", a.ref, when, f"corrected by v{new}")
        ws.add_event(qid, new, "CAPTURED", "owner-message", a.ref, when, f"corrects v{old}")
        changed = ws.save(when)
    print(f"RECORDED {ws.slug}/{qid} v{old} SUPERSEDED by v{new} (CAPTURED) | outstanding in {ws.slug}: "
          f"{ws.outstanding()} | wrote {', '.join(changed)}")
    return 0


def cmd_repair(a):
    when = now_utc(a)
    with Lock(ws_dir(a.root, a.workstream)):
        ws = Workstream(a.root, a.workstream)
        fixed = 0
        for r in ws.rows:
            ch = ws.chain(r[0].strip(), r[1].strip())
            if ch and r[3] != ch[-1][3]:
                r[3], r[6] = ch[-1][3], ch[-1][6][:10]
                fixed += 1
        changed = ws.save(when)
    print(f"REPAIRED {fixed} row(s) in {ws.slug} | wrote {', '.join(changed) or 'nothing'}")
    return 0


def cmd_status(a):
    base = os.path.join(a.root, "records", "workstreams")
    slugs = [a.workstream] if a.workstream else sorted(
        d for d in os.listdir(base) if os.path.isdir(os.path.join(base, d))) if os.path.isdir(base) else []
    out = {}
    for slug in slugs:
        ws = Workstream(a.root, slug)
        by = {}
        incomplete, receipts = [], []
        for r in ws.rows:
            st = r[3].strip()
            by[st] = by.get(st, 0) + 1
            if st in ("UNVERIFIABLE", "FAILED"):
                incomplete.append(f"{r[0]} v{r[1]} {st}")
            if st == "RECONCILED":
                probs = receipt_problems(ws, r[0].strip(), r[1].strip())
                if probs:
                    incomplete.append(f"{r[0]} v{r[1]} RECONCILED without a verified receipt ({'; '.join(probs)})")
                else:
                    receipts.append(receipt_lines(ws, r[0].strip(), r[1].strip())[0])
        out[slug] = {"outstanding": ws.outstanding(), "by_status": by, "incomplete": incomplete,
                     "receipts": receipts}
    if a.json:
        print(json.dumps(out, indent=2, sort_keys=True))
        return 0
    for slug, d in out.items():
        print(f"{slug}: outstanding {d['outstanding']} | " +
              ", ".join(f"{k} {v}" for k, v in sorted(d["by_status"].items())))
        for x in d["incomplete"]:
            note = "" if "RECONCILED without" in x else \
                " (not reconciled; the owner record or the owning thread is not verified)"
            print(f"  INCOMPLETE {x}{note}")
        for x in d["receipts"]:
            print("  " + x)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", default=".")
    ap.add_argument("--now")
    sub = ap.add_subparsers(dest="cmd")

    def p(name, fn, ref=False, kind=False):
        s = sub.add_parser(name)
        s.add_argument("workstream")
        s.add_argument("qid")
        s.add_argument("--version", type=int)
        s.add_argument("--note")
        if ref:
            s.add_argument("--ref")
        if kind:
            s.add_argument("--kind", choices=rv.SOURCE_KINDS)
        s.set_defaults(fn=fn)
        return s

    s = p("ask", cmd_ask, ref=True)
    s.add_argument("--question", required=True)
    s = p("capture", cmd_capture, ref=True)
    s.add_argument("--answer", default="")
    s.add_argument("--unverifiable")
    p("authorize", cmd_simple("DISPATCH_AUTHORIZED", "owner-authorization"), ref=True, kind=True)
    p("delivered", cmd_simple("DELIVERED", "transport-ack"), ref=True, kind=True)
    p("failed", cmd_simple("FAILED", "transport-ack"), ref=True, kind=True)
    s = p("recorded", cmd_recorded, ref=True)
    s.add_argument("--unverifiable")
    s = p("applied", cmd_applied, ref=True, kind=True)
    s.add_argument("--none")
    p("reconcile", cmd_reconcile)
    s = p("correct", cmd_correct, ref=True)
    s.add_argument("--answer", default="")
    p("withdraw", cmd_simple("WITHDRAWN", "owner-message"), ref=True, kind=True)
    s = sub.add_parser("repair")
    s.add_argument("workstream")
    s.set_defaults(fn=cmd_repair)
    s = sub.add_parser("status")
    s.add_argument("workstream", nargs="?")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_status)
    a = ap.parse_args(argv)
    if not getattr(a, "fn", None):
        ap.print_help()
        return 2
    try:
        if hasattr(a, "qid"):
            check_qid(a.root, a.workstream, a.qid)
        return a.fn(a)
    except Refused as e:
        print(f"REFUSED: {e} (nothing was changed)", file=sys.stderr)
        return 2 if hasattr(a, "qid") and not rv.question_prefix(a.qid) else 3


if __name__ == "__main__":
    sys.exit(main())
