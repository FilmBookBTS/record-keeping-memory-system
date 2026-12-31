#!/usr/bin/env python3
"""Draw the SVG graphics used by README.md.

Usage: python3 -I tools/readme_art.py          write docs/images/readme/*.svg
       python3 -I tools/readme_art.py --check  exit 1 if a committed file differs from what this script draws

The demo and hero graphics replay lines from docs/examples/demo-session.txt (written by tools/record_demo.py from
the 1.0.5 tools' real output on the synthetic fixture of tools/demo_fixture.py); the script fails if a quoted line
is not in that file. The results graphic is drawn from the results published with the newest release (NEWEST in
tools/record_results.py), one dot per test. Nothing is read from the private v1.x archive (Codex RK-060).
Every animation stops under prefers-reduced-motion, and the still frame is the finished picture.
Standard library only.
"""
import json
import os
import sys
from xml.sax.saxutils import escape

sys.dont_write_bytecode = True
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tools"))
from record_results import NEWEST as RESULTS  # noqa: E402
OUT = os.path.join(REPO, "docs", "images", "readme")
DEMO = os.path.join(REPO, "docs", "examples", "demo-session.txt")
SOURCE = "docs/examples/" + os.path.basename(RESULTS)

# Light, corporate palette: navy text on a pale canvas, royal-blue brand, a dark terminal for real output.
NAVY, INK, INK2, INKLINE = "#0B1B3F", "#0F172A", "#16213A", "#26324D"
BLUE, BLUE2, SKY, ICE = "#1D4ED8", "#3B82F6", "#93C5FD", "#DBEAFE"
CANVAS, CARD, LINE, MUTED = "#F5F8FF", "#FFFFFF", "#DCE3F0", "#5B6B86"
GREEN, AMBER, RED = "#16A34A", "#D97706", "#DC2626"            # on light backgrounds
TGREEN, TAMBER, TRED, TTEXT, TDIM = "#4ADE80", "#FBBF24", "#F87171", "#E2E8F0", "#94A3B8"   # on the terminal
SANS = "ui-sans-serif,'Segoe UI',system-ui,-apple-system,'Helvetica Neue',Arial,sans-serif"
MONO = "ui-monospace,'SF Mono','Cascadia Code',Menlo,Consolas,'DejaVu Sans Mono','Liberation Mono',monospace"
REDUCE = "@media (prefers-reduced-motion:reduce){*{animation:none!important}}"


def svg(w, h, title, desc, style, body):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" '
            f'role="img" aria-labelledby="t d">\n<title id="t">{escape(title)}</title>\n'
            f'<desc id="d">{escape(desc)}</desc>\n<style>{style}{REDUCE}</style>\n' + "\n".join(body) + "\n</svg>\n")


def t(x, y, s, size, fill, family=SANS, weight=None, anchor=None, extra=""):
    a = f' font-weight="{weight}"' if weight else ""
    a += f' text-anchor="{anchor}"' if anchor else ""
    return f'<text x="{x}" y="{y}" font-family="{family}" font-size="{size}" fill="{fill}"{a}{extra}>{escape(s)}</text>'


def appear(name, period, at, hold_to=None):
    """Hidden until `at` seconds, shown until `hold_to` (default 92% of the period). With animation off: shown."""
    a = round(at / period * 100, 2)
    b = round(a + 0.5 / period * 100, 2)
    end = round((hold_to / period * 100) if hold_to else 92, 2)
    return (f".{name}{{animation:{name} {period}s linear infinite}}"
            f"@keyframes {name}{{0%,{a}%{{opacity:0;transform:translateY(6px)}}"
            f"{b}%,{end}%{{opacity:1;transform:none}}{min(end + 3, 100)}%,100%{{opacity:0;transform:none}}}}")


def demo_lines():
    with open(DEMO, encoding="utf-8") as f:
        return f.read().splitlines()


def quote(lines, start, cut=None):
    """The first line of the recorded session that starts with `start`, shortened to `cut` characters with '…'.
    Fails if no such line exists, so a graphic cannot show text the tools did not print."""
    for ln in lines:
        s = ln.strip()
        if s.startswith(start):
            return s if not cut or len(s) <= cut else s[:cut - 1].rstrip() + "…"
    sys.exit(f"readme_art: no line starting with {start!r} in {os.path.relpath(DEMO, REPO)}")


# ---------------------------------------------------------------- mark

def mark():
    return svg(120, 120, "Record-Keeping Memory System mark", "A ledger page with a check mark.", "", [
        '<defs><linearGradient id="mg" x1="0" y1="0" x2="1" y2="1">'
        f'<stop offset="0" stop-color="{BLUE}"/><stop offset="1" stop-color="{BLUE2}"/></linearGradient></defs>',
        '<rect x="2" y="2" width="116" height="116" rx="28" fill="url(#mg)"/>',
        f'<rect x="30" y="22" width="60" height="76" rx="8" fill="{CARD}"/>',
        f'<path d="M40 40H80M40 52H80M40 64H62" stroke="{SKY}" stroke-width="4" stroke-linecap="round"/>',
        f'<circle cx="82" cy="84" r="19" fill="{GREEN}" stroke="{CARD}" stroke-width="4"/>',
        f'<path d="M73 84l6 6 11-12" fill="none" stroke="{CARD}" stroke-width="5" stroke-linecap="round" stroke-linejoin="round"/>',
    ])


# ---------------------------------------------------------------- terminal replay

def terminal(x, y, w, rows, period, start=0.6, step=1.1, size=14, lh=24, prefix="r", title="records — bash"):
    """rows: (text, colour). Each row appears in turn and stays until the loop restarts."""
    h = 60 + lh * len(rows)
    body = [f'<rect x="{x + 6}" y="{y + 12}" width="{w}" height="{h}" rx="16" fill="{NAVY}" fill-opacity=".28"/>',
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="16" fill="{INK}" stroke="{INKLINE}" stroke-width="1.5"/>',
            f'<path d="M{x + 16} {y}H{x + w - 16}A16 16 0 0 1 {x + w} {y + 16}V{y + 40}H{x}V{y + 16}A16 16 0 0 1 {x + 16} {y}Z" fill="{INK2}"/>']
    for i, c in enumerate(("#FF5F57", "#FEBC2E", "#28C840")):
        body.append(f'<circle cx="{x + 24 + i * 18}" cy="{y + 20}" r="5.5" fill="{c}"/>')
    body.append(t(x + w / 2, y + 25, title, 12, TDIM, MONO, anchor="middle"))
    style = []
    for i, (s_, colour) in enumerate(rows):
        name = f"{prefix}{i}"
        style.append(appear(name, period, start + i * step))
        body.append(f'<g class="{name}">' + t(x + 22, y + 66 + i * lh, s_, size, colour, MONO) + "</g>")
    return body, style


# ---------------------------------------------------------------- hero

def grad(id_, a=BLUE, b=BLUE2, x2="1", y2="1"):
    return (f'<linearGradient id="{id_}" x1="0" y1="0" x2="{x2}" y2="{y2}">'
            f'<stop offset="0" stop-color="{a}"/><stop offset="1" stop-color="{b}"/></linearGradient>')


def hero():
    L = demo_lines()
    W, H = 1280, 480
    rows = [
        ("$ bash records/tools/ask_once_check.sh … 'payment provider'", TTEXT),
        (quote(L, "HIT ST-Q1 v1", 58), TDIM),
        (quote(L, "ST-Q1 | 1 | Which payment", 58), TTEXT),
        (quote(L, "FOUND: records 1", 58), TGREEN),
        ("", TTEXT),
        ("$ echo '{… \"please finish ST-01\" …}' | python3 rk_guard.py", TTEXT),
        (quote(L, "RK_GUARD[DONE_ITEM_REASK]", 58), TRED),
        (quote(L, "(exit 2)"), TDIM),
        ("", TTEXT),
        ("$ bash records/tools/check_records.sh", TTEXT),
        (quote(L, "PASS"), TGREEN),
    ]
    tb, ts = terminal(664, 52, 572, rows, 14, step=0.9, size=14, lh=24, prefix="h")
    body = [f'<defs>{grad("hg", NAVY, BLUE)}<radialGradient id="hr" cx=".85" cy=".1" r=".7">'
            f'<stop offset="0" stop-color="{BLUE2}" stop-opacity=".55"/><stop offset="1" stop-color="{BLUE2}" stop-opacity="0"/></radialGradient></defs>',
            f'<rect width="{W}" height="{H}" rx="24" fill="url(#hg)"/>',
            f'<rect width="{W}" height="{H}" rx="24" fill="url(#hr)"/>',
            f'<rect x="64" y="72" width="314" height="32" rx="16" fill="{CARD}" fill-opacity=".14"/>',
            t(80, 93, "RECORD-KEEPING MEMORY SYSTEM", 13, ICE, weight="700", extra=' letter-spacing="1.6"'),
            t(64, 164, "Ask once.", 46, CARD, weight="800"),
            t(64, 222, "Recover from the record.", 46, SKY, weight="800"),
            t(64, 282, "Decisions, status and the owner's own words, kept", 19, ICE),
            t(64, 310, "in plain files in a private repository. A new chat", 19, ICE),
            t(64, 338, "checks the record before it asks or claims anything.", 19, ICE),
            f'<rect x="64" y="370" width="176" height="42" rx="21" fill="{CARD}"/>',
            t(152, 397, "Claude Code", 16, BLUE, weight="700", anchor="middle"),
            f'<rect x="254" y="370" width="214" height="42" rx="21" fill="none" stroke="{CARD}" stroke-opacity=".7" stroke-width="1.5"/>',
            t(361, 397, "claude.ai chat*", 16, CARD, weight="700", anchor="middle"),
            t(64, 446, "* skills only: the gates are not verified in claude.ai chat", 13, SKY)] + tb
    desc = ("Record-Keeping Memory System: ask once, recover from the record. A terminal replays real output of the "
            "1.0.5 tools on invented data: the pre-ask check finds that question ST-Q1 was already answered and "
            "reconciled; rk-guard refuses a reply that asks the owner to redo ST-01, which is marked DONE; the "
            "records checker prints PASS.")
    return svg(W, H, "Record-Keeping Memory System", desc, "".join(ts), body)


# ---------------------------------------------------------------- how it works

def how():
    W, H = 1280, 318
    steps = [("1", "The owner", "decides in chat"),
             ("2", "Same turn:", "written to records/"),
             ("3", "Before asking:", "search every store"),
             ("4", "Before a chat ends:", "leave a checkpoint"),
             ("5", "A new chat", "verifies, then works")]
    period = 10.0
    st = [".fl{animation:fl 1.2s linear infinite}@keyframes fl{to{stroke-dashoffset:-20}}"]
    body = [f'<defs>{grad("ng")}</defs>',
            f'<rect width="{W}" height="{H}" rx="24" fill="{CANVAS}" stroke="{LINE}" stroke-width="1.5"/>',
            t(44, 42, "HOW IT WORKS", 14, BLUE, weight="700", extra=' letter-spacing="1.8"')]
    bw, gap, x0, y0, bh = 208, 38, 44, 64, 150
    for i, (n, a, b) in enumerate(steps):
        x = x0 + i * (bw + gap)
        name = f"g{i}"
        a0, a1 = i * period / 5, (i + 1) * period / 5
        p0, p1, p2 = round(a0 / period * 100, 2), round((a0 + 0.2) / period * 100, 2), round(a1 / period * 100, 2)
        st.append(f".{name}{{opacity:0;animation:{name} {period}s linear infinite}}"
                  f"@keyframes {name}{{0%,{p0}%{{opacity:0}}{p1}%,{p2}%{{opacity:1}}{min(p2 + 4, 100)}%,100%{{opacity:0}}}}")
        body += [f'<rect x="{x + 2}" y="{y0 + 6}" width="{bw}" height="{bh}" rx="16" fill="{NAVY}" fill-opacity=".06"/>',
                 f'<rect x="{x}" y="{y0}" width="{bw}" height="{bh}" rx="16" fill="{CARD}" stroke="{LINE}" stroke-width="1.5"/>',
                 f'<rect class="{name}" x="{x}" y="{y0}" width="{bw}" height="{bh}" rx="16" fill="none" stroke="{BLUE2}" stroke-width="3"/>',
                 f'<circle cx="{x + 32}" cy="{y0 + 34}" r="17" fill="url(#ng)"/>',
                 t(x + 32, y0 + 40, n, 16, CARD, weight="800", anchor="middle"),
                 t(x + 20, y0 + 88, a, 18, NAVY, weight="700"),
                 t(x + 20, y0 + 114, b, 18, MUTED, weight="600")]
        if i < 4:
            body.append(f'<path class="fl" d="M{x + bw + 4} {y0 + bh / 2}H{x + bw + gap - 4}" stroke="{BLUE2}" stroke-width="3" stroke-dasharray="6 4"/>')
    outs = [("RECOVERY VERIFIED", GREEN), ("RECOVERY INCOMPLETE (gaps named)", AMBER), ("RECOVERY CONFLICT (stop)", RED)]
    x = 44
    for s, c in outs:
        w = 28 + len(s) * 8.6
        body.append(f'<rect x="{x}" y="{y0 + bh + 26}" width="{w}" height="32" rx="16" fill="{c}"/>')
        body.append(t(x + w / 2, y0 + bh + 47, s, 13, CARD, MONO, weight="700", anchor="middle"))
        x += w + 16
    body.append(t(44, y0 + bh + 82, "A new chat ends step 5 with one of three results. It never reports a recovery it could not check.", 14, MUTED))
    desc = ("Five steps from left to right: the owner decides in chat; in the same turn the decision is written to the "
            "records folder with the owner's words; before asking the owner anything, a check searches every store; "
            "before a chat ends it leaves a checkpoint; a new chat verifies the checkpoint against the records, then "
            "works. Step 5 ends in one of three results: recovery verified, recovery incomplete with the gaps named, "
            "or recovery conflict, which means stop.")
    return svg(W, H, "How the Record-Keeping Memory System works", desc, "".join(st), body)


# ---------------------------------------------------------------- demo

def demo():
    L = demo_lines()
    rows = [
        ("# a new chat in example-store wants to ask the owner: which payment provider?", TDIM),
        ("$ bash records/tools/ask_once_check.sh --workstream example-store 'payment provider'", TTEXT),
        ("COVERAGE  records VERIFIED · pf VERIFIED · uploads VERIFIED · owner MISSING", TDIM),
        (quote(L, "HIT ST-Q1 v1", 110), TDIM),
        (quote(L, "ST-Q1 | 1 | Which payment", 110), TTEXT),
        (quote(L, "FOUND: records 1", 110), TGREEN),
        (quote(L, "COVERAGE: INCOMPLETE", 110), TAMBER),
        ("", TTEXT),
        ("# which owner questions are still open, and which answers have a receipt?", TDIM),
        ("$ python3 -I records/tools/route_answer.py status example-store", TTEXT),
        (quote(L, "example-store: outstanding 2"), TAMBER),
        (quote(L, "RECEIPT example-store/ST-Q1"), TGREEN),
        ("", TTEXT),
        ("# the chat drafts a reply asking the owner to redo ST-01, which STATE.md lists as DONE", TDIM),
        ("$ echo '{… post_message: \"please finish ST-01 …\" …}' | python3 plugins/rk-guard/hooks/rk_guard.py", TTEXT),
        (quote(L, "RK_GUARD[DONE_ITEM_REASK]", 110), TRED),
        (quote(L, "(exit 2)"), TDIM),
    ]
    # the COVERAGE summary row is a condensed form of four recorded lines; check each part is there
    for part in ("records  VERIFIED", "pf       VERIFIED", "uploads  VERIFIED", "owner    MISSING"):
        quote(L, part)
    W = 1280
    tb, ts = terminal(28, 28, W - 62, rows, 24, start=0.6, step=1.05, size=15, lh=26, prefix="d")
    H = 28 + 60 + 26 * len(rows) + 30
    desc = ("Replay of a recorded session with invented data. A new chat in the example-store workstream wants to ask "
            "the owner which payment provider to use. The pre-ask check finds question ST-Q1, already answered and "
            "reconciled, so the chat applies that answer instead of asking; it says its coverage was incomplete "
            "because no owner-message index exists. The routing status shows two questions still outstanding and "
            "the receipt for ST-Q1. rk-guard then refuses a drafted reply that asks the owner to redo ST-01, which "
            "is marked DONE, with exit code 2.")
    return svg(W, H, "Record-Keeping Memory System demo session", desc, "".join(ts),
               [f'<defs>{grad("dg", BLUE, BLUE2)}</defs>', f'<rect width="{W}" height="{H}" rx="24" fill="url(#dg)"/>'] + tb)


# ---------------------------------------------------------------- results

def results():
    with open(RESULTS, encoding="utf-8") as f:
        data = json.load(f)
    suites = data["suites"]
    total = sum(len(su["tests"]) for su in suites)
    passed = sum(1 for su in suites for _n, r in su["tests"] if r == "pass")
    W, x0, dx, r0, per = 1280, 370, 16, 6, 54  # dots start clear of a count as long as "1000 of 1000"
    lines = sum((len(su["tests"]) + per - 1) // per for su in suites)
    H = 92 + lines * 20 + len(suites) * 26 + 40
    body = [None, t(44, 46, f"RK-GUARD {data['version']}: {passed} OF {total} TESTS PASS · ONE DOT PER TEST", 14, BLUE,
                    weight="700", extra=' letter-spacing="1.8"')]
    st = []
    y = 92
    k = 0
    together = total // 135 + 1   # this many dots appear at a time, so all of them are there after three seconds
    for su in suites:
        n = len(su["tests"])
        ok = sum(1 for _n, r in su["tests"] if r == "pass")
        body.append(t(44, y + 5, su["suite"], 20, NAVY, weight="800"))
        body.append(t(220, y + 5, f"{ok} of {n}", 20, GREEN if ok == n else AMBER, weight="700"))
        for i, (_name, res) in enumerate(su["tests"]):
            cx, cy = x0 + (i % per) * dx, y + (i // per) * 20
            name = f"p{k // together}"
            if k % together == 0:
                st.append(appear(name, 10, 0.3 + k // together * 0.02, 9.3))
            k += 1
            if res == "pass":
                body.append(f'<circle class="{name}" cx="{cx}" cy="{cy}" r="{r0}" fill="{GREEN}"/>')
            else:
                body.append(f'<circle class="{name}" cx="{cx}" cy="{cy}" r="{r0 - 1}" fill="none" stroke="{RED}" stroke-width="2.5"/>')
        y += ((n + per - 1) // per) * 20 + 26
    body[0] = f'<rect width="{W}" height="{H}" rx="24" fill="{CANVAS}" stroke="{LINE}" stroke-width="1.5"/>'
    body.append(f'<circle cx="50" cy="{H - 24}" r="6" fill="{GREEN}"/>')
    body.append(t(64, H - 19, "passes", 14, MUTED))
    body.append(f'<circle cx="150" cy="{H - 24}" r="5" fill="none" stroke="{RED}" stroke-width="2.5"/>')
    body.append(t(164, H - 19, "fails or did not run", 14, MUTED))
    body.append(t(W - 44, H - 19, f"Source: {SOURCE}", 14, MUTED, anchor="end"))
    desc = (f"One dot per automated test in rk-guard {data['version']}: " + "; ".join(
        f"{su['suite']} {sum(1 for _n, r in su['tests'] if r == 'pass')} of {len(su['tests'])} pass" for su in suites)
        + f". Source: {SOURCE}, the results published with release {data['version']}.")
    return svg(W, H, f"Test results: rk-guard {data['version']}", desc, "".join(st), body)


FILES = {"mark.svg": mark, "hero.svg": hero, "how-it-works.svg": how, "demo.svg": demo, "results.svg": results}


def main():
    check = "--check" in sys.argv[1:]
    os.makedirs(OUT, exist_ok=True)
    bad = []
    for name, fn in FILES.items():
        text = fn()
        path = os.path.join(OUT, name)
        if check:
            try:
                with open(path, encoding="utf-8") as f:
                    if f.read() != text:
                        bad.append(name)
            except FileNotFoundError:
                bad.append(name)
        else:
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
    if check:
        if bad:
            print("readme_art: out of date: " + ", ".join(bad) + " (run python3 -I tools/readme_art.py)")
            sys.exit(1)
        print("readme_art: all graphics match")
    else:
        print("wrote " + ", ".join(sorted(FILES)))


if __name__ == "__main__":
    main()
