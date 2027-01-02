#!/usr/bin/env python3
"""Build the walkthrough page docs/index.html from the recorded demo session.

Usage: python3 -I tools/build_site.py          write docs/index.html
       python3 -I tools/build_site.py --check  exit 1 if the committed page differs from what this script builds

Every terminal on the page is a block of docs/examples/demo-session.txt (written by tools/record_demo.py from the
1.0.4 tools' real output on invented data), copied whole; the script fails if a block it needs is missing. The
owner's answer and the decision-log row in station 1 are the invented data of tools/demo_fixture.py, imported from
that file. The proof section counts the results published with the newest release (NEWEST in tools/record_results.py).
Nothing is read from the private v1.x archive (Codex RK-060, RK-061).

The page is one self-contained file: no web fonts, no scripts or images from other sites, no tracking. It is meant
for GitHub Pages ("Deploy from a branch", folder /docs) once the repository is public; nothing here publishes it.
Standard library only.
"""
import html
import json
import os
import re
import sys

sys.dont_write_bytecode = True
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tools"))
from demo_fixture import QUESTIONS  # noqa: E402
from record_results import NEWEST as RESULTS  # noqa: E402

DEMO = os.path.join(REPO, "docs", "examples", "demo-session.txt")
OUT = os.path.join(REPO, "docs", "index.html")
GITHUB = "https://github.com/FilmBookBTS/record-keeping-memory-system"


def blocks():
    """{first word of the tool's file name + subcommand: (command, [output lines], exit code)}"""
    out, cur = {}, None
    with open(DEMO, encoding="utf-8") as f:
        for ln in f.read().splitlines():
            if ln.startswith("$ "):
                cur = {"cmd": ln[2:], "lines": [], "exit": None}
                m = re.search(r"(?:records/tools|hooks)/(\w+)\.\w+(?: (\w+))?", ln)
                key = m.group(1) + ("." + m.group(2) if m.group(2) in ("status",) else "")
                out[key] = cur
            elif cur is not None:
                m = re.fullmatch(r"\(exit (\d+)\)", ln)
                if m:
                    cur["exit"] = int(m.group(1))
                    cur = None
                else:
                    cur["lines"].append(ln)
    for need in ("ask_once_check", "route_answer.status", "rk_guard", "check_records"):
        if need not in out:
            sys.exit(f"build_site: no '{need}' block in {os.path.relpath(DEMO, REPO)}")
    return out


GOOD = re.compile(r"^(PASS|FOUND:|HIT |\s*ST-Q\d|\s*RECEIPT )")
WARN = re.compile(r"(STALE|MISSING|UNVERIFIABLE|INCOMPLETE|outstanding [1-9]|^WARN|RK_GUARD\[)")
DIM = re.compile(r"^(NOT SEARCHED|OUT OF SCOPE|SOURCES|COVERAGE$|AUTHORITY|  (pf|uploads|owner|frozen|records) )")


def terminal(b, title, key_lines=()):
    """A terminal card. Lines whose text starts with one of key_lines are marked as key lines."""
    rows = [f'<span class="ln cmd"><span class="pr">$</span> {html.escape(b["cmd"])}</span>']
    for ln in b["lines"]:
        cls = "ok" if GOOD.search(ln) else "warn" if WARN.search(ln) else "dim" if DIM.search(ln) else ""
        if any(ln.strip().startswith(k) for k in key_lines):
            cls += " key"
        rows.append(f'<span class="ln {cls.strip()}">{html.escape(ln) or "&#8203;"}</span>')
    rows.append(f'<span class="ln dim">(exit {b["exit"]})</span>')
    return (f'<figure class="term" data-type><div class="bar"><i></i><i></i><i></i><span>{html.escape(title)}</span>'
            f'</div><pre>{"".join(rows)}</pre></figure>')


def page():
    B = blocks()
    qid, qtext, answer, ref, _reconcile = QUESTIONS[0]
    with open(RESULTS, encoding="utf-8") as f:
        results = json.load(f)
    total = sum(len(su["tests"]) for su in results["suites"])
    passed = sum(1 for su in results["suites"] for _n, r in su["tests"] if r == "pass")
    counts = "; ".join(f"{su['suite']} {sum(1 for _n, r in su['tests'] if r == 'pass')} of {len(su['tests'])}"
                       for su in results["suites"])
    stations = [("start", "Start"), ("s1", "Owner answers"), ("s2", "Pre-ask check"), ("s3", "What is open"),
                ("s4", "Re-ask refused"), ("s5", "Commit"), ("proof", "Proof"), ("get", "Get it")]
    rail = "".join(f'<a href="#{i}" data-for="{i}"><b>{n:02d}</b><span>{html.escape(t)}</span></a>'
                   for n, (i, t) in enumerate(stations))
    T = {
        "ASK": terminal(B["ask_once_check"], "a new chat · pre-ask check", ("HIT", "ST-Q1 |", "FOUND:", "COVERAGE: INCOMPLETE")),
        "STATUS": terminal(B["route_answer.status"], "question routing", ("example-store:", "RECEIPT")),
        "HOOK": terminal(B["rk_guard"], "rk-guard · before the reply is sent", ("RK_GUARD[",)),
        "CHECK": terminal(B["check_records"], "before commit", ("PASS",)),
    }
    out = TEMPLATE
    for k, v in T.items():
        out = out.replace("{{" + k + "}}", v)
    return (out.replace("{{RAIL}}", rail).replace("{{ANSWER}}", html.escape(answer))
               .replace("{{QTEXT}}", html.escape(qtext)).replace("{{QID}}", qid).replace("{{REF}}", ref)
               .replace("{{TOTAL}}", str(total)).replace("{{PASSED}}", str(passed))
               .replace("{{COUNTS}}", html.escape(counts)).replace("{{VERSION}}", results["version"])
               .replace("{{RESULTS}}", "examples/" + os.path.basename(RESULTS))
               .replace("{{GITHUB}}", GITHUB))


TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Record-Keeping Memory System · walk the record</title>
<meta name="description" content="A record-keeping system for AI coding agents: decisions and the owner's own words kept in plain files, checked before a chat asks again, with Claude Code hooks that refuse the mistakes a prompt alone does not stop. Walk through one recorded session.">
<meta name="theme-color" content="#0B1B3F">
<meta property="og:title" content="Record-Keeping Memory System · walk the record">
<meta property="og:description" content="Ask once. Recover from the record. Walk through one recorded session of rk-guard 1.0.4, station by station.">
<link rel="icon" href="images/readme/mark.svg" type="image/svg+xml">
<style>
:root{--navy:#0B1B3F;--ink:#0F172A;--ink2:#16213A;--inkline:#26324D;--blue:#1D4ED8;--blue2:#3B82F6;--sky:#93C5FD;--ice:#DBEAFE;
--canvas:#F5F8FF;--card:#fff;--line:#DCE3F0;--muted:#5B6B86;--green:#16A34A;--amber:#D97706;--red:#DC2626;
--tgreen:#4ADE80;--tamber:#FBBF24;--ttext:#E2E8F0;--tdim:#94A3B8;
--sans:ui-sans-serif,"Segoe UI",system-ui,-apple-system,"Helvetica Neue",Arial,sans-serif;
--mono:ui-monospace,"SF Mono","Cascadia Code",Menlo,Consolas,"DejaVu Sans Mono","Liberation Mono",monospace}
*{box-sizing:border-box}html{scroll-behavior:smooth;scroll-padding-top:24px}
body{margin:0;font:17px/1.6 var(--sans);color:var(--navy);background:var(--canvas);-webkit-font-smoothing:antialiased}
a{color:var(--blue)}
.skip{position:absolute;left:-999px}.skip:focus{left:12px;top:12px;z-index:9;background:#fff;padding:8px 12px;border-radius:8px}
/* hero */
.hero{position:relative;overflow:hidden;color:#fff;background:linear-gradient(135deg,var(--navy),var(--blue));padding:72px 24px 96px}
.hero:before{content:"";position:absolute;inset:-30% -10% auto auto;width:70vw;height:70vw;background:radial-gradient(closest-side,rgba(59,130,246,.55),transparent);pointer-events:none}
.hero .wrap{position:relative;max-width:1120px;margin:0 auto;display:grid;grid-template-columns:1.05fr 1fr;gap:48px;align-items:center}
.brand{display:flex;align-items:center;gap:12px;font-weight:700;letter-spacing:.12em;font-size:13px;color:var(--ice)}
.brand img{width:40px;height:40px}
h1{font-size:clamp(40px,6vw,64px);line-height:1.04;margin:22px 0 18px;letter-spacing:-.02em}
h1 em{font-style:normal;color:var(--sky)}
.lede{font-size:19px;color:var(--ice);max-width:34em;margin:0 0 28px}
.cta{display:flex;flex-wrap:wrap;gap:12px}
.btn{display:inline-flex;align-items:center;gap:8px;padding:12px 22px;border-radius:999px;font-weight:700;text-decoration:none;font-size:16px}
.btn.primary{background:#fff;color:var(--blue)}.btn.ghost{color:#fff;border:1.5px solid rgba(255,255,255,.7)}
.btn:focus-visible,.rail a:focus-visible,button:focus-visible{outline:3px solid var(--sky);outline-offset:3px}
.note{font-size:13px;color:var(--sky);margin-top:18px}
.loop{background:rgba(255,255,255,.1);border:1px solid rgba(255,255,255,.22);border-radius:20px;padding:22px;backdrop-filter:blur(4px)}
.loop ol{list-style:none;margin:0;padding:0;counter-reset:s}
.loop li{counter-increment:s;display:flex;gap:14px;align-items:center;padding:10px 4px;border-bottom:1px solid rgba(255,255,255,.14);font-weight:600}
.loop li:last-child{border:0}
.loop li:before{content:counter(s);flex:none;width:30px;height:30px;border-radius:50%;display:grid;place-items:center;background:#fff;color:var(--blue);font-weight:800;font-size:14px}
.loop small{display:block;font-weight:400;color:var(--ice);font-size:14px}
/* layout */
.main{max-width:1180px;margin:0 auto;display:grid;grid-template-columns:200px minmax(0,1fr);gap:40px;padding:0 24px}
.rail{position:sticky;top:24px;align-self:start;margin-top:64px;display:flex;flex-direction:column;gap:2px}
.rail a{display:flex;gap:10px;align-items:baseline;padding:7px 12px;border-radius:10px;color:var(--muted);text-decoration:none;font-size:14px;font-weight:600}
.rail b{font-family:var(--mono);font-size:12px;color:var(--sky)}
.rail a.on{background:#fff;color:var(--blue);box-shadow:0 1px 0 var(--line),0 6px 18px rgba(11,27,63,.06)}
.rail a.on b{color:var(--blue)}
section{padding:72px 0;border-bottom:1px solid var(--line)}
section:last-of-type{border:0}
.kicker{font:700 13px/1 var(--sans);letter-spacing:.14em;color:var(--blue);text-transform:uppercase}
h2{font-size:clamp(26px,2.7vw,34px);line-height:1.12;margin:12px 0 14px;letter-spacing:-.015em}
.station{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.35fr);gap:36px;align-items:start}
.station.flip{grid-template-columns:minmax(0,1.35fr) minmax(0,1fr)}.station.flip .copy{order:2}
.copy p{margin:0 0 14px;color:#24324F}
.why{background:#fff;border:1px solid var(--line);border-left:4px solid var(--blue);border-radius:12px;padding:12px 16px;font-size:15px;color:var(--muted)}
.why b{color:var(--navy)}
/* terminal */
.term{margin:0;background:var(--ink);border:1px solid var(--inkline);border-radius:16px;overflow:hidden;box-shadow:0 18px 40px rgba(11,27,63,.22)}
.bar{display:flex;align-items:center;gap:7px;padding:11px 14px;background:var(--ink2)}
.bar i{width:11px;height:11px;border-radius:50%;background:#FF5F57}.bar i+i{background:#FEBC2E}.bar i+i+i{background:#28C840}
.bar span{margin-left:auto;margin-right:auto;font:12px var(--mono);color:var(--tdim);transform:translateX(-24px)}
.term pre{margin:0;padding:16px 18px 18px;font:13px/1.65 var(--mono);color:var(--ttext);overflow-x:auto;white-space:pre}
.ln{display:block;transition:opacity .25s,transform .25s}
.ln.cmd{color:#fff;font-weight:600}.pr{color:var(--tgreen)}
.ln.ok{color:var(--tgreen)}.ln.warn{color:var(--tamber)}.ln.dim{color:var(--tdim)}
.ln.key{background:rgba(59,130,246,.2);box-shadow:inset 3px 0 0 var(--blue2);margin:0 -18px;padding:0 15px}
.term.typing .ln{opacity:0;transform:translateY(4px)}.term .ln.shown{opacity:1;transform:none}
.tools{display:flex;gap:8px;margin:10px 0 0}
.tools button{font:600 13px var(--sans);border:1px solid var(--line);background:#fff;color:var(--blue);border-radius:999px;padding:6px 14px;cursor:pointer}
.term.focus .ln:not(.key):not(.cmd){display:none}
/* chat + log */
.chat{background:#fff;border:1px solid var(--line);border-radius:18px;padding:20px;box-shadow:0 10px 30px rgba(11,27,63,.06)}
.msg{display:flex;gap:12px;margin:0 0 14px}.msg:last-child{margin:0}
.av{flex:none;width:36px;height:36px;border-radius:50%;display:grid;place-items:center;font-weight:800;font-size:14px;color:#fff;background:var(--blue)}
.av.o{background:var(--navy)}
.bub{background:var(--canvas);border:1px solid var(--line);border-radius:4px 14px 14px 14px;padding:10px 14px;font-size:15px}
.bub small{display:block;color:var(--muted);font-size:12px;margin-bottom:2px;font-weight:600}
table{border-collapse:collapse;width:100%;font-size:14px;background:#fff;border-radius:12px;overflow:hidden;border:1px solid var(--line);margin-top:16px}
th,td{text-align:left;padding:9px 12px;border-bottom:1px solid var(--line);vertical-align:top}
td:first-child{white-space:nowrap}th{background:var(--ice);color:var(--navy);font-size:12px;letter-spacing:.06em;text-transform:uppercase}
td code,p code,li code{font-family:var(--mono);font-size:.88em;background:var(--ice);padding:1px 6px;border-radius:6px;color:var(--navy)}
.pills{display:flex;flex-wrap:wrap;gap:10px;margin:18px 0 6px}
.pill{font:700 12.5px var(--mono);color:#fff;padding:8px 14px;border-radius:999px}
.pill.g{background:var(--green)}.pill.a{background:var(--amber)}.pill.r{background:var(--red)}
/* proof + get */
.proof img{width:100%;height:auto;display:block;margin:22px 0 8px}
.cards{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:18px;margin-top:26px}
.card{background:#fff;border:1px solid var(--line);border-radius:18px;padding:22px;display:flex;flex-direction:column;gap:10px;box-shadow:0 10px 30px rgba(11,27,63,.05)}
.card h3{margin:0;font-size:19px}.card p{margin:0;font-size:15px;color:#24324F}
.tag{align-self:flex-start;font:700 11px var(--sans);letter-spacing:.1em;text-transform:uppercase;padding:4px 10px;border-radius:999px;background:var(--ice);color:var(--blue)}
.tag.sim{background:#FEF3C7;color:#92400E}
.copybox{position:relative;margin-top:auto}
.copybox pre.nw{white-space:pre;overflow-x:auto}.copybox pre{margin:0;background:var(--ink);color:var(--ttext);border-radius:12px;padding:38px 14px 14px;font:12.5px/1.6 var(--mono);white-space:pre-wrap}
.copybox button{position:absolute;top:8px;right:8px;font:600 12px var(--sans);border:0;background:var(--blue);color:#fff;border-radius:8px;padding:5px 10px;cursor:pointer}
footer{background:var(--navy);color:var(--ice);padding:40px 24px;font-size:14px}
footer .wrap{max-width:1120px;margin:0 auto;display:flex;flex-wrap:wrap;gap:16px;justify-content:space-between;align-items:center}
footer a{color:#fff}
.reveal{opacity:0;transform:translateY(18px);transition:opacity .6s ease,transform .6s ease}.reveal.in{opacity:1;transform:none}
@media (max-width:960px){table{display:block;overflow-x:auto;font-size:13px}.hero .wrap,.station,.station.flip{grid-template-columns:minmax(0,1fr)}.station.flip .copy{order:0}
.main{grid-template-columns:minmax(0,1fr)}.rail{display:none}.cards{grid-template-columns:1fr}}
@media (prefers-reduced-motion:reduce){html{scroll-behavior:auto}.reveal,.ln{opacity:1!important;transform:none!important;transition:none!important}}
</style>
</head>
<body>
<a class="skip" href="#s1">Skip to the walkthrough</a>
<header class="hero" id="start">
 <div class="wrap">
  <div>
   <div class="brand"><img src="images/readme/mark.svg" alt="">RECORD-KEEPING MEMORY SYSTEM</div>
   <h1>Ask once.<br><em>Recover from the record.</em></h1>
   <p class="lede">A record-keeping system for AI coding agents. Decisions, status and the owner's own words go into plain files in a private repository. A new chat checks the record before it asks again, and Claude Code hooks refuse the mistakes a prompt alone does not stop.</p>
   <div class="cta"><a class="btn primary" href="#s1">Walk the record &darr;</a><a class="btn ghost" href="{{GITHUB}}">View on GitHub</a></div>
   <p class="note">Every terminal below is real output of the 1.0.4 tools, recorded on a throwaway repository with invented data.</p>
  </div>
  <div class="loop" aria-label="The loop in five steps">
   <ol>
    <li><span>The owner decides in chat<small>and is asked only once</small></span></li>
    <li><span>Same turn: written to records/<small>with the owner's own words</small></span></li>
    <li><span>Before asking: search every store<small>the pre-ask check</small></span></li>
    <li><span>Before replying: rk-guard checks<small>re-asks of DONE work are refused</small></span></li>
    <li><span>Before committing: PASS<small>the validator checks the exact snapshot</small></span></li>
   </ol>
  </div>
 </div>
</header>

<div class="main">
<nav class="rail" aria-label="Stations">{{RAIL}}</nav>
<main>

<section id="s1" class="reveal"><div class="station">
 <div class="copy">
  <div class="kicker">Station 01 · The owner answers</div>
  <h2>An answer is a decision, logged in the same turn.</h2>
  <p>The owner answers a question in chat. Before the turn ends, the agent writes a numbered decision to the workstream's <code>DECISION_LOG.md</code>, quoting the owner's words and pointing at the message they came from, and <code>route_answer.py</code> records each step of the answer's trail.</p>
  <p class="why"><b>Why:</b> a summary of a decision drifts. The owner's own words, with a pointer to where they said them, do not.</p>
 </div>
 <div>
  <div class="chat" role="group" aria-label="Example chat, invented data">
   <div class="msg"><div class="av">AI</div><div class="bub"><small>Agent · {{QID}}</small>{{QTEXT}}</div></div>
   <div class="msg"><div class="av o">O</div><div class="bub"><small>Owner</small>{{ANSWER}}</div></div>
  </div>
  <table aria-label="Decision log row">
   <thead><tr><th>ID</th><th>Approval</th><th>Owner words</th><th>Source</th></tr></thead>
   <tbody><tr><td><b>ST-D01</b></td><td>quote</td><td>"{{ANSWER}}"</td><td>owner-message:{{REF}}</td></tr></tbody>
  </table>
  <p class="note" style="color:var(--muted)">Invented data from <a href="{{GITHUB}}/blob/main/tools/demo_fixture.py">tools/demo_fixture.py</a>.</p>
 </div>
</div></section>

<section id="s2" class="reveal"><div class="station flip">
 <div class="copy">
  <div class="kicker">Station 02 · The pre-ask check</div>
  <h2>A new chat wants to ask the same question. It searches first.</h2>
  <p>Before any question to the owner, request for a file or "still open" claim, the agent runs <code>ask_once_check.sh</code> with the subject words. It searches its own workstream and the shared records, never another workstream's, and quotes what it finds.</p>
  <p>Here it finds <b>{{QID}}, already answered and reconciled</b>, so the chat applies that answer instead of asking again.</p>
  <p class="why"><b>And it is honest about its reach:</b> there is no owner-message index in this fixture, so it reports <b>COVERAGE: INCOMPLETE</b> and names the source it could not search.</p>
 </div>
 <div>{{ASK}}<div class="tools"><button type="button" data-focus>Show key lines only</button></div></div>
</div></section>

<section id="s3" class="reveal"><div class="station">
 <div class="copy">
  <div class="kicker">Station 03 · What is still open</div>
  <h2>Every question has a trail, from asked to reconciled.</h2>
  <p><code>route_answer.py</code> follows each question through capture, delivery, recording and application. A question counts as done only when every step has its kind of proof.</p>
  <p class="why"><b>ST-Q2 is the trap it catches:</b> the owner answered in chat, but the answer has not reached the working thread yet. A captured answer is not a delivered one, so ST-Q2 stays outstanding.</p>
 </div>
 <div>{{STATUS}}</div>
</div></section>

<section id="s4" class="reveal"><div class="station flip">
 <div class="copy">
  <div class="kicker">Station 04 · rk-guard</div>
  <h2>A reply that re-asks finished work is refused before it is sent.</h2>
  <p>The chat drafts "please finish ST-01". <code>STATE.md</code> lists ST-01 under <code>## DONE</code>, so the <code>rk-guard</code> hook refuses the message with exit code 2 and says why.</p>
  <p class="why"><b>Only exact IDs block:</b> wording that two workstreams share is passed to the chat as an advisory note, never a block, so shared vocabulary does not stop unrelated replies.</p>
 </div>
 <div>{{HOOK}}</div>
</div></section>

<section id="s5" class="reveal"><div class="station">
 <div class="copy">
  <div class="kicker">Station 05 · Before every commit</div>
  <h2>The records checker has to print PASS.</h2>
  <p><code>check_records.sh</code> runs the canonical validator on the exact snapshot being committed: the ledger, decision and question schemas, evidence digests, the receipt trail, checksums and a secrets scan. The warning here is honest too: the starter was just initialized and no scheduled check exists yet.</p>
 </div>
 <div>{{CHECK}}</div>
</div></section>

<section id="proof" class="reveal proof">
 <div class="kicker">Proof</div>
 <h2>{{PASSED}} of {{TOTAL}} automated tests pass in rk-guard {{VERSION}}.</h2>
 <p>{{COUNTS}}. They run offline on invented data, with Python 3.8 and 3.13, on every pull request.</p>
 <img src="images/readme/results.svg" alt="One dot per automated test in rk-guard {{VERSION}}: {{COUNTS}}.">
 <p class="note" style="color:var(--muted)">The tests were written by the same project that wrote the code, so they are only as good as the cases they cover. The list is in <a href="{{RESULTS}}">{{RESULTS}}</a>.</p>
</section>

<section id="get" class="reveal">
 <div class="kicker">Get it</div>
 <h2>Plain files, bash and Python. No services to run.</h2>
 <p>Three ways to use it with Claude share the same records and rules. Each card says how far that version has been tested.</p>
 <div class="cards" style="grid-template-columns:repeat(auto-fit,minmax(min(340px,100%),1fr))">
  <div class="card"><span class="tag sim">1.0.3 live</span><h3>Claude Code Projects</h3><p>Cloud threads with a Coordinator. The <code>rk-guard</code> hooks enforce the rules, and CI checks your private records repository. 1.0.3 runs in live project threads; 1.0.4 has not run in a Project yet.</p>
   <a class="btn primary" style="background:var(--blue);color:#fff;align-self:flex-start;margin-top:auto;white-space:nowrap;font-size:15px;padding:10px 18px" href="{{GITHUB}}/blob/main/docs/INSTALL.md">Setup guide</a></div>
  <div class="card"><span class="tag">Tested offline and in 17 live trials</span><h3>Claude Code</h3><p>1. Install the <code>rk-guard</code> plugin. This command was run on 31 December 2026 with Claude Code 2.1.358 and 2.1.330 and installed 1.0.4.</p>
   <div class="copybox"><pre class="nw">claude plugin install rk-guard --marketplace FilmBookBTS/record-keeping-memory-system</pre><button type="button" data-copy>Copy</button></div>
   <p>2. Make a private records repository from the starter, initialize it and check it until it prints PASS.</p>
   <div class="copybox"><pre class="nw">python3 -I records/tools/rk_validate.py init
bash records/tools/refresh_sums.sh
bash records/tools/check_records.sh</pre><button type="button" data-copy>Copy</button></div></div>
  <div class="card"><span class="tag sim">Short live test</span><h3>Claude chats</h3><p>The chat edition is the skills' instructions alone. Your records are one file, <code>RECORDS.md</code>. Nothing is blocked. Tested in simulation, and the record-keeping skill once in each of four setups in the live Claude app.</p>
   <a class="btn primary" style="background:var(--blue);color:#fff;align-self:flex-start;margin-top:auto;white-space:nowrap;font-size:15px;padding:10px 18px" href="{{GITHUB}}/blob/main/chat-edition/README.md">Read the chat edition notes</a></div>
 </div>
 <p class="note" style="color:var(--muted)">Codex CLI is experimental: the hooks are not verified there. See the <a href="{{GITHUB}}/blob/main/docs/COMPATIBILITY.md">compatibility matrix</a>.</p>
</section>

</main>
</div>

<footer><div class="wrap">
 <span><b>Ask once. Recover from the record.</b> MIT licence · Polyperchon LLC · Not made by or affiliated with Anthropic or OpenAI.</span>
 <span><a href="{{GITHUB}}">Source on GitHub</a> · <a href="examples/demo-session.txt">Full recorded session</a></span>
</div></footer>

<script>
(function(){
  var reduce = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;
  var io = 'IntersectionObserver' in window;
  // reveal sections and type terminals line by line when they scroll into view
  if (!reduce && io) {
    document.querySelectorAll('.term').forEach(function(t){ t.classList.add('typing'); });
    var seen = new IntersectionObserver(function(es){ es.forEach(function(e){
      if (!e.isIntersecting) return;
      e.target.classList.add('in');
      e.target.querySelectorAll('.term.typing').forEach(function(t){
        t.querySelectorAll('.ln').forEach(function(l, i){ setTimeout(function(){ l.classList.add('shown'); }, 120 + i * 70); });
      });
      seen.unobserve(e.target);
    }); }, {threshold: .18});
    document.querySelectorAll('.reveal').forEach(function(s){ seen.observe(s); });
  } else {
    document.querySelectorAll('.reveal').forEach(function(s){ s.classList.add('in'); });
  }
  // highlight the station in the rail
  if (io) {
    var links = {}; document.querySelectorAll('.rail a').forEach(function(a){ links[a.dataset.for] = a; });
    var spy = new IntersectionObserver(function(es){ es.forEach(function(e){
      if (!e.isIntersecting) return;
      Object.keys(links).forEach(function(k){ links[k].classList.toggle('on', k === e.target.id); });
    }); }, {rootMargin: '-45% 0px -50% 0px'});
    Object.keys(links).forEach(function(k){ var el = document.getElementById(k); if (el) spy.observe(el); });
  }
  document.querySelectorAll('[data-focus]').forEach(function(b){ b.addEventListener('click', function(){
    var t = b.closest('div').parentNode.querySelector('.term'); var on = t.classList.toggle('focus');
    b.textContent = on ? 'Show full output' : 'Show key lines only';
  }); });
  document.querySelectorAll('[data-copy]').forEach(function(b){ b.addEventListener('click', function(){
    var txt = b.parentNode.querySelector('pre').textContent;
    (navigator.clipboard ? navigator.clipboard.writeText(txt) : Promise.reject()).then(function(){ b.textContent = 'Copied'; },
      function(){ b.textContent = 'Select and copy'; });
    setTimeout(function(){ b.textContent = 'Copy'; }, 1600);
  }); });
})();
</script>
</body>
</html>
"""


def main():
    built = page()
    if "--check" in sys.argv[1:]:
        try:
            with open(OUT, encoding="utf-8") as f:
                same = f.read() == built
        except FileNotFoundError:
            same = False
        print("build_site: page matches" if same else "build_site: docs/index.html differs; run python3 -I tools/build_site.py")
        return 0 if same else 1
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(built)
    print("wrote", os.path.relpath(OUT, REPO))
    return 0


if __name__ == "__main__":
    sys.exit(main())
