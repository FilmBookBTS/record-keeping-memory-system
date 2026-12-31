#!/usr/bin/env python3
"""
rk-guard: which words of the owner let a merge through (REG-084).

In a project every prompt says who wrote each message in it. rk_guard.py loads this file to read such a prompt, and
before a merge. It keeps nothing itself.

  heard()  what the owner says in a prompt about merging: the pull requests to merge, or what they take back
  noted()  the list of a session's asks after that
  opens()  the ask in that list that lets the merge of one pull request through, or None. still_open() has them all

An ask must be clear: "merge PR 12" in a short message of the owner, or their choice on a card. A question, a "not", a
condition, a choice, another time, a quotation, a list or any other doubt in the message opens nothing, and Claude asks
with a card. Taking an ask back is read the other way: what may be a "stop" is one. English only. Python 3.8+, standard
library only.
"""
from __future__ import annotations

import datetime
import re

LASTS = datetime.timedelta(hours=24)  # from when the owner wrote it
LONGEST = 500  # signs of a message that can ask: a longer one is a report or something pasted
MOST = 50  # entries of the list


# ---- the owner's messages in a prompt

# What can stand in front of the event: files, the block of instructions that starts a thread (its end has the same
# number as its beginning, so nothing inside can end it), and the event that a thread was started.
_FRONT = re.compile(r'\s*(?:@"[^"\n]*"\s+)*'
                    r'(?:<session-context nonce="([^"\n]+)">.*?</session-context nonce="\1">\s*)?'
                    r'(?:<wake reason="spawn"[^>]*>.*?</wake>\s*)?', re.S)
_EVENT = re.compile(r"<(wake|relay)[\s>].*?</\1>", re.S)
_PLACES = ("message", "project/message", "thread/message", "project/thread/message")


def _time(text):
    try:
        return datetime.datetime.strptime(text or "", "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
    except ValueError:
        return None


def _messages(event, now):
    """(text, when, whether it is a choice on a card) of each message that the owner wrote in this EVENT. The words of
    anybody else are left out, and so are the owner's when the coordinator did not pass them on whole."""
    if event.tag == "wake" and event.get("reason") in ("mention", "decision-chosen"):
        for message in (message for place in _PLACES for message in event.findall(place)):
            who = message.get("trigger"), message.get("from"), message.get("trust")
            if who == ("true", "human", "principal") and not len(message):
                yield message.text or "", _time(message.get("sent-at")) or now, event.get("reason") != "mention"
    elif event.tag == "relay" and event.get("from") == "coordinator":
        for cited in event.findall("cited"):
            when = _time(cited.get("at"))
            if cited.get("author") == "user" and when and cited.get("truncated") is None and not len(cited):
                yield cited.text or "", when, _choice(cited.text or "") is not None


# ---- a text in sentences, without what it quotes

_QUOTED = re.compile(  # a quotation or a piece of code. In its place stays one sign that no message can hold
    r"```.*?```|`[^`]*`|\"[^\"]*\"|\u201c[^\u201c\u201d]*\u201d|\u00ab[^\u00ab\u00bb]*\u00bb|^[ \t]*>[^\n]*"
    r"|(?<![\w'])'(?=\S)(?:[^'\n]|'(?=\w)){0,200}'(?!\w)", re.S | re.M)


def _own(text):
    """TEXT without what it quotes. Its words have one space between them, and there are no empty lines."""
    text = text.translate({0x2018: "'", 0x2019: "'", 0x201b: "'", 0x2bc: "'"})
    return _QUOTED.sub("\x01", "\n".join(filter(None, (" ".join(line.split()) for line in text.splitlines()))))


def _sentences(text):
    """TEXT in sentences and lines. A line that ends with a colon belongs to the next one."""
    return [part.strip() for part in re.split(r"[.!?;]+(?=\s|\Z)|\n", text.replace(":\n", ": "))]


# ---- the pull requests that a text names

_NAME = r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9._-]{1,100}"
_PULL = r"(?:prs?|pull[\s-]?requests?)(?:\s+numbers?)?\s*[#-]?\s*"
_END = r"(?![\w/-]|[.,]\d)"


def _pull(name, number, front):
    """The pattern for one pull request: a link, OWNER/NAME#12, or 12 behind FRONT."""
    return (rf"(?:https?://(?:www\.)?github\.com/{name}/pull/{number}(?![\w-])(?:[/?#][^\s,;]*)?"
            rf"|{name}#{number}{_END}|{front}{number}{_END})")


_FIRST = _pull(_NAME, "[0-9]{1,7}", rf"(?:{_PULL}|#)")
_PULLS = rf"{_FIRST}(?:\s*(?:,\s*and\b|,|\band\b|&|\+)\s*{_pull(_NAME, '[0-9]{1,7}', rf'(?:{_PULL}|#)?')})*"
_PULLS_RE = re.compile(_PULLS, re.I)
_EACH = re.compile(_pull(f"({_NAME})", "([0-9]{1,7})", rf"(?:{_PULL}|#)?"), re.I)
_IN = re.compile(rf"\b(?:in|of|on)\s+({_NAME})", re.I)


def _numbers(pulls, name=""):
    """[(number, repository)] of a list of pull requests such as "PR 3, 4 and 5". NAME: the repository that is named
    behind them. [] when that is not the one in front of a number."""
    found = [[part for part in match.groups() if part] for match in _EACH.finditer(pulls)]
    found = [(str(int(parts[-1])), parts[0].lower() if len(parts) > 1 else name.lower()) for parts in found]
    return found if not name or all(repo == name.lower() for _, repo in found) else []


def _named(text):
    """The same for every pull request in TEXT."""
    return [pull for pulls in _PULLS_RE.findall(text) for pull in _numbers(pulls)]


# ---- what a text asks for

_LEAD = re.compile(  # what may stand in front of "merge"
    r"(?:(?:yes|yeah|yep|yup|ok(?:ay)?(?: then)?|alright|all right|sure|(?:great|good|nice) (?:work|job)|great|good"
    r"|perfect|fine|nice|excellent|well done|thanks|thank you|please|pls|kindly|now|so|and|also|just|go ahead|@?claude"
    r"|hey|hi|hello|you can|you may|you|i want you to|i'd like you to|let's|lets|let us|approved|agreed|confirmed"
    r"|all good|looks good to me|looks good|lgtm)\b[\s,\u2013\u2014-]*)*", re.I)
_ORDER = (r"(?:(?:squash|rebase)(?:\s+and\s+|\s*&\s*|-))?merge\s+(?:(?:the|this|these|both|only|just|now)\s+)*"
          rf"(?P<pulls>{_PULLS})")
_ORDER_RE = re.compile(_ORDER, re.I)
_MERGE = re.compile(
    rf"{_ORDER}(?!.*\b(?:says|said|they say|writes|wrote|quote|according to)\b)"
    r"(?P<more>(?:[\s,]+(?:now|please|pls|too|also|first|today|asap|right away|right now|immediately|for me|yourself"
    r"|as well|thanks(?: a lot)?|thank you(?: very much| so much)?|on github|\x01|\([^()]*\)"
    rf"|(?:in)?to (?:the )?(?:main|master)(?: branch)?|(?:in|of|on)\s+{_NAME})(?![\w/]))*)"
    rf"\s*(?:\Z|(?:,|&|\band\b|\bthen\b)(?!\s*(?:the\s+)?(?:{_FIRST}|[0-9]))(?P<rest>.*))", re.I | re.S)

_NOT = (r"(?:(?:do|does|did|is|are|was|were|has|have|had|ca|wo|could|should|would|must|need|ai)n'?t|not|cannot|no|nope"
        r"|nah|never|none|nor|neither|nobody|nothing|nowhere|without)")
_STOP = (r"(?:stop|wait|hold|halt|hang on|cancel|pause|abort|forget|never ?mind|changed? my mind|second thoughts?"
         r"|ignore|disregard|(?:leave|scratch|scrap) (?:it|that|them)|take (?:it|that) back|undo)")
_DOUBT = re.compile(  # also the beginning of a tag, a quotation mark that is left alone, and signs such as a red cross
    rf"\?|<[a-z/!?]|[\"`\u201c\u201d\u201e\u00ab\u00bb\u274c\u26d4\U0001f6ab\U0001f6d1\U0001f44e]"
    rf"|(?<![\w'])'(?=\S)|\b(?:{_NOT}|{_STOP}"
    r"|if|when|whenever|once|after(?! th(?:at|is)\b)|before|until|till?|unless|while|as soon as|as long as|so long as"
    r"|provided|providing|assuming|given|depending|except|in case|pending|subject to|upon|conditional\w*|on condition"
    r"|or|but|maybe|perhaps|might|could|should|would|whether|either|unsure|later|tomorrow|tonight|soon|noon|midnight"
    r"|(?:mon|tues|wednes|thurs|fri|satur|sun)days?|next (?:week|month|year|time)|at [0-9]"
    r"|in (?:an?|[0-9]+|\w+|a few|half an) (?:minute|hour|day|week|month)s?"
    r"|actually|instead|rather|mistake|oops|wrong|kidding|joking|joke|jk|(?:just|only|is) a test|let me"
    r"|for (?:example|instance)|e\.g|i\.e)\b", re.I)
# These hold such a word and leave no doubt.
_HARMLESS = re.compile(
    r"\b(?:tell me|let me know)(?: (?:if|when|once|after|as soon as|whether)\b)?"
    r"|\bno (?:\w+ ){0,2}(?:issues?|problems?|errors?|findings?|bugs?|objections?|concerns?)\b", re.I)
_LIST = re.compile(  # a list, or the heading of a report
    r"(?:^|[\n.:;!])\s?[0-9]{1,2}[.)]\s|(?:^|\n)(?:[-*+\u2022]|#{1,6})\s|(?:^|\n)(?:verdict|recommendations?"
    r"|conclusion|results?|summary|(?:next )?steps?|plan|to-?do|tasks?|title|subject)(?=\n|\Z)", re.I)


def _asks(text):
    """[(number, repository or "")] of the pull requests that TEXT, without its quotations, asks to merge. [] when
    something in it leaves a doubt."""
    if len(text) > LONGEST or _DOUBT.search(_HARMLESS.sub(" ", text.replace("\n", " "))) or _LIST.search(text):
        return []
    found = []
    for sentence in _sentences(text):
        while sentence:
            merge = _MERGE.match(sentence, _LEAD.match(sentence).end())
            names = {name.lower() for name in _IN.findall(merge.group("more"))} if merge else ()
            if merge and len(names) < 2:
                found += _numbers(merge.group("pulls"), "".join(names))
            sentence = (merge.group("rest") or "").strip() if merge else ""
    return found


# ---- what a text takes back

_AGAINST = re.compile(rf"\b(?:{_NOT}|{_STOP}|later|tomorrow|postpone|delay|myself|i(?:'ll| will| want to)? merge)\b", re.I)
_FACT = re.compile(  # it tells what is, and asks for nothing
    r"\b(?:is|are|was|were|has|have|had|did|does)(?:n'?t| not)(?: (?:yet|been|be|being|you|it|they|we|i|really|fully))*"
    r" merged?\b|\bnot (?:yet )?merged\b", re.I)
_WHY = re.compile(r"\W*(?:why|how|what|who|which|when|where)\b", re.I)
_BEFORE_STOP = re.compile(
    r"(?:(?:ok|okay|please|actually|oh|sorry|claude|hey|and|but|just|so|yes|well|let's|lets|let us|better|i'd rather"
    r"|no|i said|on second thoughts?|(?:can|could|would|will) you|(?:we|you) (?:should|must|have to|need to))\b[\s,]*"
    r"(?=\w))*", re.I)
_STOPS = re.compile(  # at the beginning of a sentence
    r"(?:stop|wait|hold|halt|hang on|cancel|pause|abort|never ?mind|disregard|oops|forget (?:it|that|about)"
    r"|let me (?:look|see|check|read|think)|ignore (?:it|that|this|my)|not (?:yet|now|today|so fast|this|that)"
    r"|(?:leave|scratch|scrap|drop|skip|reject|close|undo) (?:it|that|this|them)|(?:i |i have |i've )?changed my mind"
    r"|(?:i )?take (?:it|that) back|(?:do not|don'?t) (?:do|proceed|continue|go|start|touch|press|click))\b"
    rf"|(?:drop|skip|reject|close) {_FIRST}"
    r"|(?:do not|don'?t|(?:no|nope|nah)(?: (?:no|nope|nah))*|later|tomorrow)"
    r"(?=\s*(?:,|\Z|please\b|yet\b|now\b|thanks?\b))", re.I)
_UNSURE = re.compile(  # anywhere in a sentence
    r"\b(?:on hold|mistake|wrong|i meant|(?:keep|leave) (?:\S+ ){1,3}open)\b|\bnot\Z", re.I)


def _backs(text, stops=True):
    """The numbers of the pull requests that TEXT, without its quotations, takes back, "" for all of them. It asks for
    nothing, so a "merge PR 12" in it is not clear, and that counts more than what was clear before. STOPS: whether a
    mere "stop" or "no" counts too."""
    found = []
    for sentence in _sentences(text):
        why = _WHY.match(sentence)
        if _ORDER_RE.match(sentence, _LEAD.match(sentence).end()) or (
                not why and re.search("merg", sentence, re.I) and _AGAINST.search(_FACT.sub(" ", sentence))) or (
                stops and len(text) <= LONGEST and (
                    _STOPS.match(sentence) or _STOPS.match(sentence, _BEFORE_STOP.match(sentence).end())
                    or not why and _UNSURE.search(sentence))):
            found += [number for number, _ in _named(sentence)] or [""]
    return [""] if "" in found or len(found) > MOST else found


# ---- a choice on a card

_ASKING, _BESIDE = '" on the decision card asking "', '" Beside it, the card said: '
_SHOULD = re.compile(r"(?:(?:should|shall|may|can|could) (?:i|we)|do you want me to|would you like me to)\s+", re.I)
_WHEN = re.compile(r"\b(?:if|when|once|after|as soon as|unless|until)\b", re.I)
_YES = re.compile(r"(?:(?:yes|yeah|yep|ok|okay|sure|please|go ahead|do it|approved?|agreed|confirm(?:ed)?"
                  r"|merge(?: (?:it|this))?|now|and|thanks|thank you)\b[\s,.!-]*)+", re.I)


def _choice(text):
    """(the option, the question) of a choice on a card, or None when TEXT is something else."""
    option, asking, question = " ".join(text.split()).partition(_ASKING)
    question, beside, _ = question.partition(_BESIDE)
    if not option.startswith('Chose "') or not asking or _ASKING in text.partition(_ASKING)[2] or not (
            beside or question.endswith('"')):
        return None
    return option[len('Chose "'):], question if beside else question[:-1]


def _card(option, question):
    """(what the choice asks for, as _asks says it, the numbers that it takes back). The option counts, when the question
    has no condition and speaks of no other pull request. When the option is a mere yes, the question says to what, and
    that must be one pull request. Any other choice is a no to the question."""
    option, question = _own(option), _own(question)
    asked = _asks(_SHOULD.sub("", re.sub(r"\s*\?\s*\Z", "", question), count=1))
    numbers = {number for number, _ in _named(question)}
    names = {repo for _, repo in _named(question) if repo} | {name.lower() for name in _IN.findall(question)}
    found = _asks(option)
    clear = len(names) < 2 and not _WHEN.search(question)
    if found and clear and (not numbers or numbers >= {number for number, _ in found}):
        return [(number, repo or "".join(names)) for number, repo in found], []
    if _YES.fullmatch(option):
        return (asked, []) if len(asked) == 1 else ([], [])
    return [], [number for number, _ in asked] + ([] if found else _backs(option, stops=False))


# ---- the asks of a session

def heard(prompt, now):
    """What the owner says about merging in PROMPT: entries for the list of asks, with "left" 1 for a pull request to
    merge and 0 for one that is taken back ("" for all). None when the prompt cannot be read. NOW: the time."""
    event = _EVENT.match(prompt, _FRONT.match(prompt).end())
    if not event:
        return []
    from xml.etree import ElementTree  # an entity cannot be defined behind the first tag
    try:
        root = ElementTree.fromstring(event.group())
    except ElementTree.ParseError:
        return None
    found = []
    for text, when, card in _messages(root, now):
        if card:
            asks, backs = _card(*(_choice(text) or ("", "")))
        else:
            text = _own(text)
            asks = _asks(re.sub(r"\Ano[,.]\s", "", text, flags=re.I))  # "No, merge it" answers a question
            backs = [] if asks else _backs(text)
        if abs(now - when) <= LASTS:
            about = {"at": when.strftime("%Y-%m-%dT%H:%M:%SZ"), "call": ""}
            found += [{"number": number, "repo": repo, "left": 1, **about} for number, repo in asks]
            found += [{"number": number, "repo": "", "left": 0, **about} for number in backs]
    return found


def _same(a, b):
    """Whether two entries can speak of the same pull request."""
    return (a["number"] == b["number"] or "" in (a["number"], b["number"])) and (
        a["repo"] == b["repo"] or "" in (a["repo"], b["repo"]))


def noted(entries, news, now):
    """(the list with the NEWS in it, the asks that are new, those that are taken back). An ask that is older than what
    is already there about the same pull request changes nothing: the words arrived twice, or late."""
    entries = [entry for entry in entries if abs(now - _time(entry["at"])) <= LASTS]
    asked, back = [], []
    for new in news:
        about = [entry for entry in entries if _same(entry, new)]
        if new["left"] and any(entry["at"] >= new["at"] for entry in about):
            continue
        for entry in about:
            if entry["left"] and entry["at"] <= new["at"]:
                entry["left"] = 0
                back += [entry] * (not new["left"])
        entries.append(new)
        asked += [new] * new["left"]
    return entries[-MOST:], [ask for ask in asked if ask["left"]], back


def still_open(entries, now):
    """The asks in the list that let a merge through."""
    return [entry for entry in entries if entry["left"] and abs(now - _time(entry["at"])) <= LASTS]


def opens(entries, number, repo, now):
    """The entry that lets the merge of pull request NUMBER in REPO through, or None."""
    return next((entry for entry in reversed(still_open(entries, now)) if entry["number"] == number
                 and entry["repo"] in ("", repo)), None)
