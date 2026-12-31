#!/usr/bin/env python3
"""
rk-guard: which words of the owner let a merge through (REG-084).

In a project every prompt says who wrote each message in it. rk_guard.py loads this file to read such a prompt, and
before a merge. It keeps nothing itself.

  heard()  what the owner says in a prompt about merging: the pull requests to merge, or what they take back
  noted()  the list of a session's asks after that
  opens()  the ask in that list that lets the merge of one pull request through, or None. still_open() has them all

An ask must be clear: "merge PR 12" in a short message of the owner, or their choice on a card. Beside it may stand only
what this file knows: a yes, thanks, what is fine, what the owner has read, what comes next. Anything else opens nothing,
and Claude asks with a card. Taking an ask back is read the other way: what may be a "stop" is one. English only.
Python 3.8+, standard library only.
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
    text = text.translate(dict.fromkeys(map(ord, "\u2018\u2019\u201b\u02bc\u00b4\u2032"), "'"))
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

_LEAD = re.compile(  # a yes, a greeting, thanks. It may stand anywhere beside the order
    r"(?:(?:yes|yeah|yep|yup|ok(?:ay)?(?: then)?|alright|all right|sure|(?:great|good|nice) (?:work|job)|great|good"
    r"(?: (?:morning|afternoon|evening|day))?|perfect|fine|nice|cool|excellent|awesome|well done|thx"
    r"|(?:many )?thank(?:s| you)(?: (?:so|very) much| a lot| again)?(?: for (?:the|your|this|that|all)(?: [\w-]+){0,3})?"
    r"|please|pls|kindly|now|so|and|also|just|go ahead(?! with)|go(?= merge)|do it|@?claude|hey|hi|hello|you can|you may"
    r"|you|i want you to|i'd like you to|let's|lets|let us|approved?|agreed|confirmed|all good|looks good to me|looks good"
    r"|lgtm)\b[\s,\u2013\u2014-]*)*", re.I)
_CHEERS = re.compile("[\u2705\u2714\u2611\u2764\U0001f389\U0001f44c-\U0001f44d\U0001f44f\U0001f60a\U0001f642\U0001f64f"
                     "\U0001f680\ufe0f\U0001f3fb-\U0001f3ff]|(?<!\\S)\\+1(?!\\S)")
_ORDER = (r"(?:(?:squash|rebase)(?:\s+and\s+|\s*&\s*|-|\s+))?merge\s+(?:(?:the|this|these|both|now)\s+)*"
          rf"(?P<pulls>{_PULLS})")
_ORDER_RE = re.compile(_ORDER, re.I)
_THEN = r"\b(?:then|after th(?:at|is)|afterwards?|finally)\b"
_JOINT = rf"(?:[,&+\u2013\u2014]|\b(?:and|so)\b|{_THEN}|(?<!\S)-(?!\S))"  # between two parts of a sentence
_MERGE = re.compile(
    rf"{_ORDER}(?P<more>(?:[\s,]+(?:now|please|pls|too|also|first|today|asap|right away|right now|immediately|for me"
    r"|yourself|as well|as (?:it )?is|thx|thanks(?: a lot)?|thank you(?: very much| so much)?|on github|\(recommended\)"
    rf"|(?:in)?to (?:the )?(?:main|master)(?: branch)?|(?:in|of|on)\s+{_NAME})(?![\w/]))*)(?=\s*(?:{_JOINT}|\Z))", re.I)
_PART = re.compile(rf"(.*?)\s*({_JOINT}|\Z)\s*", re.I | re.S)

_NOT = (r"(?:(?:do|does|did|is|are|was|were|has|have|had|ca|wo|could|should|would|must|need|ai) ?n'?t|do'nt|donot|not"
        r"|cannot|no|nope|nah|never|none|nor|neither|nobody|nothing|nowhere|without|negative|nogo|hard pass)")
_STOP = (r"(?:stop+|wait|hold|halt|hang on|cancel|pause|abort|cease|forget|never ?mind|nvm|changed? my mind"
         r"|second thoughts?|ignore|disregard|(?:leave|scratch|scrap|park|shelve|defer|retract|dismiss) (?:it|that|them)"
         r"|(?:takes?|took) (?:(?:it|that|this) )?back|undo|hands off|back off|stand down|slow down|correction(?=:)"
         r"|let(?:'s| us) (?:talk|discuss|sit))")
_CONDITION = (r"(?:if|when|whenever|once|after(?! th(?:at|is)\b(?!'s| is| has| was))|before|until|till?|unless"
              r"|(?<!take a )while|as soon as|as long as|so long as|provided|providing|assuming|given|depending|except"
              r"|in case|pending|subject to|upon|condition\w*|contingent|make sure|making sure|make certain|ensure"
              r"|prior to|beforehand|(?<!thanks )(?<!you )in advance|ahead of time|up ?front|on my (?:word|signal|go|mark)"
              r"|for my ok(?:ay)?|chance to|sign[\s-]?offs?)")
_MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?"
          r"|nov(?:ember)?|dec(?:ember)?)")
_DOUBT = re.compile(  # also the beginning of a tag, a quotation mark that is left alone, and signs such as a red cross
    rf"\?|<[a-z/!?]|[\"`\u201c\u201d\u201e\u00ab\u00bb\u274c\u26d4\U0001f6ab\U0001f6d1\U0001f44e]"
    rf"|(?<![\w'])'(?=\S)|\b(?:{_NOT}|{_STOP}|{_CONDITION}"
    r"|approval|permission|opinion|(?<!\bi )agree|must|ha(?:s|ve|d) to|needs?|require[sd]?|(?<!\d )first|y/n|cards?"
    r"|start by|bad|against|fail\w*|red|conflicts?"
    r"|or|but|maybe|perhaps|might|could|should|would|whether|either|unsure|later|tomorrow|tonight|soon|noon|midnight"
    r"|(?:mon|tues|wednes|thurs|fri|satur|sun)days?|(?:next|this) (?:week(?:end)?|month|year|time|evening|afternoon)"
    r"|at [0-9]|in (?:an?|[0-9]+|\w+|a few|half an) (?:minute|hour|day|week|month)s?|end of|eventually"
    rf"|(?:in|on|by|to|until|till|next) {_MONTH}"
    r"|actually|instead|rather|mistake|oops|wrong|kidding|joking|joke|jk|(?:just|only|is) a test|dry run|let me"
    r"|for (?:example|instance)|e\.g|i\.e)\b", re.I)
# These hold such a word and leave no doubt.
_NONE = (r"no (?:\w+ ){0,2}(?:issues?|problems?|errors?|failures?|findings?|bugs?|conflicts?|objections?|concerns?|rush"
         r"|hurry|worries)"
         r"(?: at all| found| left| open)*")
_DONE = (r"(?:when|once|after|as soon as) (?:(?:it|this|that|they|these|those|both|all|you"
         rf"|{_FIRST})(?:'s|'re| is| are| has been| have been) )?(?:done|merged|there|over|finished|through|complete)")
_GO_ON = r"(?:do not|don'?t|no need to) wait"
_HARMLESS = re.compile(rf"\b(?:(?:tell me|let me know)(?: {_DONE})?|{_NONE}|{_GO_ON})\b", re.I)

# What else may stand beside an order: what is fine, what the owner has read, and behind it what comes next.
_WORD = r"(?!(?:is|are|was|were|be|do|does|did|has|have|had|can|will|to|let|wh\w+|how)\b)[\w-]+"
_THING = (rf"(?:it|this|that|they|these|those|everything|all|both|ci|(?:(?:prs?|pull requests?) ?)?#?[0-9]{{1,7}}"
          rf"|(?:(?:all|both|the|its|my|your|these|those) )+{_WORD}(?: {_WORD}){{0,2}}?|tests?|checks?|reviews?)")
_FINE = (r"(?:(?:all|now|already|both|really|very) )*(?:fine|good|great|perfect|nice|ok(?:ay)?|green|ready|done"
         r"|complete|finished|clean|clear|safe(?: to merge)?|approved|reviewed|correct|there)"
         r"(?: (?:to me|now|already|enough|again|too))*")
_KNOWN = re.compile(
    rf"(?:(?:(?:{_WORD}|{_THING}) (?:says?|said|confirms|confirmed) (?:that )?)?{_THING}"
    rf"(?:(?:'s|'re| (?:is|are|was|were|looks?|ha(?:s|ve) been)) {_FINE}"
    r"| (?:(?:all|both|now|have|has) )*(?:pass(?:es|ed)?|works|worked)(?: (?:now|again|too))*)"
    r"|i(?:'ve| have)? (?:(?:just|now|already|also) )*(?:read|reviewed|checked|tested|tried|approved?|like|went through"
    rf"|looked (?:at|through)) {_THING}(?: (?:twice|again|now|too|carefully|myself))*|i (?:approve|agree)"
    rf"|(?:{_WORD} (?:says?|said) )?(?:all )?(?:green|ready|reviewed|approved|safe to merge)"
    rf"|(?:tell me|let me know) {_DONE}|{_GO_ON}|(?:(?:there (?:is|are)|i (?:have|see)) )?{_NONE})?", re.I)
_NEXT = re.compile(  # only behind an order and an "and" or a "then"
    r"(?:(?:(?:i|we)(?:'ll| will)|you (?:can|may)|please|now) )*"
    r"(?:go (?:on|ahead|back)|continue|carry on|move on|proceed|start|begin|write|tell me|let me know|report|give me|send"
    r"|share|publish|release|tag|ship|close|delete|remove|clean up|update|install|deploy|push"
    r"|(?:do|make|build|create|prepare|finish) (?:the|a|an|my|your))\b.*", re.I | re.S)


def _asks(text):
    """[(number, repository or "")] of the pull requests that TEXT, without its quotations, asks to merge. [] when
    something in it leaves a doubt, or when something stands beside the order that this file does not know."""
    text = _CHEERS.sub(" ", text)
    if len(text) > LONGEST or _DOUBT.search(_HARMLESS.sub(" ", text.replace("\n", " "))):
        return []
    found = []
    for rest in _sentences(text):
        if re.match(r"[^\w@#]", rest):  # the sign of a list, for example
            return []
        link, behind = "", False  # what stands before this part, and whether it comes after a merge
        while rest:
            if not found and re.match(_THEN, link, re.I):  # "the tests pass, then merge it" is a condition
                return []
            lead = _LEAD.match(rest).group()
            rest = rest[len(lead):]
            behind = behind or bool(found) and bool(re.search(rf"\band\b|{_THEN}", link + lead, re.I))
            merge = _MERGE.match(rest)
            names = {name.lower() for name in _IN.findall(merge.group("more"))} if merge else ()
            if merge and len(names) < 2:
                found += _numbers(merge.group("pulls"), "".join(names))
                rest = rest[merge.end():]
            part = _PART.match(rest)
            if not (_KNOWN.fullmatch(part[1]) or behind and _NEXT.fullmatch(part[1])):
                return []
            link, rest = part[2], rest[part.end():]
        if re.match(_THEN, link, re.I):  # "merge it after that"
            return []
    return found


# ---- what a text takes back

_AGAINST = re.compile(rf"\b(?:{_NOT}|{_STOP}|later|tomorrow|postpone|delay|only|myself|i(?:'ll| will| want to)? merge)\b",
                      re.I)
_FACT = re.compile(  # it tells what is, and asks for nothing
    r"\b(?:is|are|was|were|has|have|had|did|does)(?:n'?t| not)(?: (?:yet|been|be|being|you|it|they|we|i|really|fully))*"
    r" merged?\b|\bnot (?:yet )?merged\b", re.I)
_WHY = re.compile(r"\W*(?:why|how come|how long)\b", re.I)  # "Why didn't you merge it?"
_STOPS = re.compile(  # anywhere in a few words
    rf"[\u274c\u26d4\u270b\u23f8\U0001f91a\U0001f6ab\U0001f6d1\U0001f44e\U0001f590\U0001f645]"
    rf"|\b(?:{_STOP}|quit|freeze|kill|revert"
    r"|refrain|avoid|withdr[ae]w\w*|revoked?|veto|reject(?:ed)?|declined?|den(?:y|ied)|refused?|disagree|against"
    r"|postpone|delay|on hold|later|tomorrow|tonight|before|instead|myself|let me (?!know\b)"
    r"|maybe|perhaps|unsure|are you sure|reconsider|think (?:about|again|twice|it over)|i meant"
    r"|oops|mistake|wrong|broken|bugs?|problems?|issues?|typos?|fail(?:s|ed|ing)?"
    rf"|(?:it|this|that|{_FIRST}) (?:\w+ )?needs?|(?:i|we) (?:\w+ )?need to"
    r"|(?:a|an|one|another|few|two|[0-9]+) (?:minutes?|mins?|moments?|seconds?|secs?)"
    r"|(?:keep|leave|put) (?:\S+ ){1,3}(?:open|alone)|stays? open"
    rf"|(?:leave|drop|skip|reject|close|scrap) (?:it|that|this|them|{_FIRST}))\b|\bfirst\W*\Z", re.I)
_OBJECTS = re.compile(  # in a few words that ask nothing: something is wrong or left to do, or somebody else does it
    r"\b(?:hm+|whoa|(?<!good )(?<!fair )(?<!than )enough|doubts?|errors?|crash\w*|broke|(?:a|in|is|still) draft(?! of)"
    r"|unfinished|incomplete|wip|i object|objects|everything stops|done for (?:today|now)|more to do|another commit"
    r"|pushed an?|roll (?:\w+ )?back|still (?!waiting\b)\w+ing|(?:look|check|review|read|test)\b.* again"
    r"|let (?!me know\b)[\w-]+ (?:look|check|review|see|read|decide|test|try|think)"
    r"|wants? to (?:look|check|review|see|read|test|try)|give me (?:\w+ )?(?:time|minutes?|hours?|days?)"
    rf"|(?:'ll|(?<!you) will) (?:(?:do|merge|handle) (?:it|that|this|{_FIRST})|take (?:care|over|it|that|this))"
    rf"|(?:park|shelve|defer|exclude) {_FIRST}|push (?:it|that|this|{_FIRST}) back|i (?:mean|said) (?:prs? ?|#)?[0-9]+)\b",
    re.I)
_NO = re.compile(rf"\b{_NOT}\b", re.I)
_IT = re.compile(r"\b(?:it|this|that|them|these|those|ones?|prs? ?[0-9]*|pull|github|go|proceed|continue|approved?"
                 r"|merg\w*)\b|#", re.I)
_AFTER = re.compile(rf"\b(?:{_DONE}|after th(?:at|is)(?!'s| is| has| was)|after (?:the merge|merging)"
                    r"|(?:when|once|after) you(?:'ve| have)? merged?)\b", re.I)


def _rest(text):
    """TEXT without what holds such a word and still stops nothing: what is, and what comes after the merge."""
    return _AFTER.sub(" ", _HARMLESS.sub(" ", _FACT.sub(" ", text)))


def _against(part):
    """Whether these few words are, or may be, a no: a word for stop, a "not" about it or in three words at most, or in
    eight at most any "not", condition, other time or other doubt, or an objection of another kind. A question with
    such a doubt is just a question."""
    part = _rest(part)
    words = len(part.split())
    return not _WHY.match(part) and bool(
        _STOPS.search(part) or _NO.search(part) and (words < 4 or _IT.search(part))
        or words < 9 and "?" not in part and (_DOUBT.search(part) or _OBJECTS.search(part)))


def _unclear(sentence):
    """Whether this sentence is about a merge, and not a clear yes to it."""
    rest = _rest(sentence)
    return bool(_ORDER_RE.match(sentence, _LEAD.match(sentence).end()) or re.search("merg", rest, re.I)
                and not _WHY.match(rest) and (_AGAINST.search(rest) or "?" not in rest and _DOUBT.search(rest)))


def _backs(text, stops=True):
    """The numbers of the pull requests that TEXT, without its quotations, takes back, "" for all of them. It asks for
    nothing, so a "merge PR 12" in it is not clear, and that counts more than what was clear before. STOPS: whether a
    mere "stop" or "no" counts too, anywhere in a short text, or in the first and the last sentence of a long one."""
    text = re.sub(r"([a-z])\1{2,}", r"\1", text, flags=re.I)  # "waaait"
    sentences = re.split(r"(?<=[.!?;])\s|\n", text.replace(":\n", ": "))
    parts = list(filter(_unclear, sentences))
    if stops:
        few = text if len(text) <= LONGEST else "\n".join(end[:LONGEST] for end in sentences[:1] + sentences[-1:])
        parts += filter(_against, re.split(r"(?<=[.!?;,])\s|\n", few))
    found = []
    for part in parts:
        only = re.search(r"\b(?:only|instead|first|i (?:mean|meant|said)|correction)\b", part, re.I)  # that one, no other
        found += [""] if only else [number for number, _ in _named(part)] or [""]
    return [""] if "" in found or len(found) > MOST else found


# ---- a choice on a card

_ASKING, _BESIDE = '" on the decision card asking "', '" Beside it, the card said: '
_SHOULD = re.compile(r"(?:(?:should|shall|may|can|could) (?:i|we)|do you want me to|would you like me to)\s+", re.I)
_WHEN = re.compile(rf"\b{_CONDITION}\b", re.I)
_YES = re.compile(r"(?:(?:yes|yeah|yep|ok|okay|sure|please|go ahead|do it|approved?|agreed|confirm(?:ed)?"
                  r"|merge(?: (?:it|this))?|now|and|thanks|thank you)\b[\s,.!-]*)+", re.I)


def _choice(text):
    """(the option, the question) of a choice on a card, or None when TEXT is something else."""
    option, _, rest = " ".join(text.split()).partition(_ASKING)
    question, beside, _ = rest.partition(_BESIDE)
    if not option.startswith('Chose "') or _ASKING in rest or not (beside or question.endswith('"')):
        return None
    return option[len('Chose "'):], question if beside else question[:-1]


def _card(option, question):
    """(what the choice asks for, as _asks says it, the numbers that it takes back, "" for all). The option counts, when
    the question has no condition and speaks of no other pull request. With a mere yes the question counts, as if the
    owner had written it, and it must ask for one merge. Any other choice is a no to a question about a merge."""
    option, question = _own(option), _own(question)
    numbers = {number for number, _ in _named(question)}
    names = {repo for _, repo in _named(question) if repo} | {name.lower() for name in _IN.findall(question)}
    found = _asks(option)
    if found and len(names) < 2 and not _WHEN.search(question) and (
            not numbers or numbers >= {number for number, _ in found}):
        return [(number, repo or "".join(names)) for number, repo in found], []
    if _YES.fullmatch(option):
        asked = _asks(_SHOULD.sub("", re.sub(r"\s*\?\s*\Z", "", question), count=1))
        return (asked if len(asked) == 1 else []), ([] if asked else _backs(question))
    about = re.search("merg", question, re.I)
    backs = (sorted(numbers) or [""] * bool(about)) if about or _against(option) else []
    return [], backs + ([] if found else _backs(option, stops=False))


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
