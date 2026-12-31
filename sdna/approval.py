"""How a judge's word is read — the one reading every loop with an OVP uses (sdna.py, duo_chain.py, duo.py, duo_v2.py).

A judge approves in one of two ways: it writes its verdict under the approval key of the context, or, where its runtime
gives back text alone, it says so in that text. Only what the judge gives in the round being judged counts.

The form to ask a judge for is a last line of its own, `OVP_APPROVED: TRUE` or `OVP_APPROVED: FALSE`, its reasons above it.
Text is read for where a judge gives a verdict, never for what a sentence means. A no under the key counts wherever it
stands. A yes counts only as the judge's last word: the key's line, tag or JSON object at the end of the reply, with nothing
after it but the feedback asked for beside it, no line above it that introduces it, no other verdict under the key, and no
line above that begins with a word like `Verdict:` and a no; or, where the key is named nowhere else, a last line that says
`Approved` and nothing else, with no such line above it either. Whatever is neither does not approve, so a yes with words after
it costs a round.

A run of one mark is cut to three before anything is read, and no line is read again for each key, tag or brace on it, so a
reply made of nothing but marks takes no longer than one of words.
"""
import json
import re
from typing import Any, Dict, Optional, Tuple

DEFAULT_KEY = "ovp_approved"
YES, NO = ("true", "yes"), ("false", "no")
WHOLE = r"(?<![^\W_])(?<![^\W_]_)(?<![^\W_]__)(?<![^\W_]___)"     # no letter before it, nor before the marks it stands in
END = "\x03"                                                       # where a feedback written in a tag ends
# One class each, so a long run of marks is read once: what may stand before a word on its line, what may close a yes, and
# what may stand between a yes and the feedback beside it.
BEFORE = r"[\s>#*_`\"'+\-\u2022\u2705{(\[|\d.)]*"
CLOSE = r"[\s*_`\"'.!,;\u2705)\]}]*"
BETWEEN = r"[\s>#*_`\"'+\-\u2022\u2705{(\[|.!,;)\]}]*"
FEEDBACK = r"(?=[^\W_])[\w-]*feedback"                             # begun at a letter, never inside the marks before it
# a line of the feedback that takes the yes back; praise may open with "No issues", "After checking" or "Rejects bad input"
TAKES_BACK = re.compile(r"^[^\w\n]*(?:(?:only|just) (?:if|once|when|after)\b|(?:if|once|until|unless|but|however|wait|actually|pending)\b|not (?:yet|before|until|approved|ready)\b"
                        r"|needs?[ _]+(?:more[ _]+)?(?:work|changes?|revision)|(?:failed|failing|reject|rejected|revise)\b|(?:final |overall |my )?verdict\W*(?:false|no|reject\w*)\b)"
                        r"|\b(?:not|un|dis)[ -]?approved\b", re.I | re.M)
# a line that says approved and nothing else, but for a tail that asks for nothing
APPROVED = re.compile(
    r"(?:(?:final |overall |my )?(?:verdict|status|decision|result)\s*[:=\-\u2013\u2014]\s*[*_`]*)?(?:(?:this|it|the work|the change) is )?"
    r"approved(?:\s*[.,;:\-\u2013\u2014]*\s*(?:as is|(?:with )?no (?:further |other )?(?:changes?|comments?|blockers?|issues?)"
    r"(?: (?:needed|required|found|remain(?:ing)?))?))?", re.I)
LABEL = re.compile(r"[\s>#*_`]*(?:(?:here is|this is|my|the|final|overall)\s+)*(?:verdict|status|decision|result|answer|judge?ment|conclusion|assessment|outcome|recommendation)"
                   r"(?:[\s*_`]*:[\s*_`]*|[\s*_`]*\b(?:is|below)\b[\s*_`:]*)", re.I)
# a verdict given under such a label that refuses
LABEL_NO = re.compile(r"^[ >#*_`\"'+\-\u2022\u2705{(\[|\d.)]*(?:(?:my|the|final|overall) )*(?:verdict|status|decision|result|judge?ment)"
                      r"[ *_`]*[:=\u2013\u2014\n-][\s*_`\"'(\[]*"
                      r"(?:\u274c|false\b|no\b(?! \w)|not[ _]approved\b|reject(?:ed)?\b|revise\b|needs?[ _](?:work|changes?|revision)\b|fail(?:s|ed)?\b(?! \w))", re.I | re.M)
# a line above that leads into what follows: what follows is quoted, or part of its sentence
LEADS_IN = re.compile(r"(?:[:\u2013\u2014-]|\b(?:with|is|are|say|write|be|as|answer|reply|respond|record|give|return|like|form|means?|option|not|to|a|the|and|or))[\s*_`\"']*$", re.I)
LEADS_FAR = re.compile(r"(?:[:\u2013\u2014-]|\b(?:with|is|are|say|write|be|as|reply|respond|to|a|the|and|or))[\s*_`\"']*$", re.I)     # over a blank line
ENDED = re.compile(r"[.!?\u2705*_`\"')\]]\s*$")                 # a line after which another thing is said
TAG = re.compile(r"<(/?)([\w-]+)>")
# a tag so named holds words of the judge's: opened and not closed, what stands in it is no verdict
HOLDS = ("feedback", "reason", "think", "analysis", "example", "quote", "note", "comment")
# one only spoken of, in a sentence or as code: "The <note> element renders."
SPOKEN_OF = re.compile(r"(?:`|\w )\Z"), re.compile(r"`| \w|[.,;)]")
OBJECTS = 200                                                      # how many of a reply's last lines may be tried as the JSON object that ends it
# words anywhere that take it back, and the ones that do where "approved" follows them in the sentence
AGAINST = re.compile(r"\b(?:un|dis|non-?)approved\b|\breject|\brevise\b|\bneeds?[ _]+(?:more )?(?:work|changes?|revision)\b|\bfail(?:s|ed|ing)?\b|\bbroken\b|\u274c|\[ \]", re.I)
DENIES = re.compile(r"\b(?:not|never|cannot)\b|n['\u2019]t\b", re.I)


def _key(name: str) -> str:
    """A key as a judge may write it: `ovp_approved`, `OVP-APPROVED`, `ovp approved`."""
    return r"[_ \-]?".join(re.escape(part) for part in re.split(r"[_ \-]+", name) if part)


def _word(value: Any) -> Optional[bool]:
    """A value read as a verdict: true or false, or the words for them; None for anything else."""
    if isinstance(value, bool):
        return value
    said = str(value).strip().lower()
    return True if said in YES else False if said in NO else None


def _holds(name: str) -> bool:
    return any(word in name.lower() for word in HOLDS)


def _tags(said: str):
    """Every tag of the reply but the ones it only speaks of."""
    before, after = SPOKEN_OF
    for tag in TAG.finditer(said):
        named_only = _holds(tag[2]) and not tag[2].lower().endswith("feedback")
        if not (named_only and before.search(said[max(0, tag.start() - 2):tag.start()]) and after.match(said, tag.end())):
            yield tag


def _one_form(said: str, key: str) -> Optional[str]:
    """The reply with each tag of the key, and each feedback tag that is closed, written as the lines they stand for, so one
    reading serves both; None where a tag of the key stands inside words of the judge's."""
    out, at, fresh, held = [], 0, 0, {}                            # held: an open tag's name, where it stands in `out`, whether a line begins there
    for tag in _tags(said):
        if tag.start() < at:
            continue
        closes, name = tag[1], tag[2].lower()
        if re.fullmatch(key, name, re.I):
            whole = None if closes else re.compile(rf"<(?:{key})>([^<]{{0,200}})</(?:{key})>", re.I).match(said, tag.start())
            if held:
                return None
            if whole:
                out += [said[at:tag.start()], f"{DEFAULT_KEY}: {whole[1].strip()}"]
                at = fresh = whole.end()
        elif _holds(name) and not closes:
            if name not in held:
                line = said.rfind("\n", fresh, tag.start()) + 1 or fresh
                held[name] = (len(out) + 1, bool(re.fullmatch(BETWEEN, said[line:tag.start()])))
            out += [said[at:tag.start()], tag[0]]
            at = tag.end()
        elif name in held:
            place, begins = held.pop(name)
            spoken = name.endswith("feedback")
            if spoken:
                out[place] = "feedback: "
            out += [said[at:tag.start()], END if spoken else tag[0], "\n" if begins else ""]
            at = fresh = tag.end()
    return "".join(out) + said[at:]


def _led_in(above: str) -> bool:
    """Whether what stands above leads into what follows it: its last line ends in a colon and is no label, or stops in the
    middle of its sentence; or a tag that holds the judge's words is still open there."""
    held = set()
    for tag in _tags(above):
        if _holds(tag[2]):
            (held.discard if tag[1] else held.add)(tag[2].lower())
    lines = [line for line in above.splitlines() if line.strip() and not re.fullmatch(r"\s*(`{3,}|~{3,}|-{3,})\s*\w*\s*", line)]
    leads = LEADS_FAR if above.endswith("\n\n") else LEADS_IN
    return bool(held) or bool(lines) and not LABEL.fullmatch(lines[-1]) and bool(leads.search(lines[-1][-80:]))


def _line_yes(said: str, key: str) -> Optional[int]:
    """Where the line of the key begins, when it gives the key a yes and is the reply's last: its value beside it or on the
    next line, and after it only the feedback, which runs to the reply's end, or to the end of its tag."""
    read = 0                                                       # up to where the lines are read: one line, one look
    for named in re.finditer(rf"(?:{key})[*_`\"']*[ \t]*[:=]", said, re.I):
        if named.start() < read:
            continue
        line, ends = said.rfind("\n", read, named.start()) + 1 or read, said.find("\n", named.end())
        before, read = said[line:named.start()], ends + 1 or len(said)
        if re.fullmatch(BEFORE, before) or LABEL.fullmatch(before):
            break                                                  # the first such line: one below it is another verdict
    else:
        return None
    yes = re.compile(rf"{BEFORE}(?:true|yes)\b", re.I).match(said, named.end())
    if not yes:
        return None
    rest = said[yes.end():]
    if re.fullmatch(CLOSE, rest):
        return line
    beside = re.match(rf"{BETWEEN}(?:and\s+)?{FEEDBACK}[\"'`*_]*[ \t]*[:=\n]", rest, re.I)
    words = rest[beside.end():] if beside else ""
    if not beside or TAKES_BACK.search(words):
        return None
    # after a feedback that its tag ended stands another one, or nothing
    more = [after.strip(" \n*_`.,-") for after in words.split(END)[1:]]
    return line if not any(more[-1:]) and all(after.startswith("feedback: ") for after in more[:-1]) else None


def _json_yes(said: str, key: str) -> Optional[int]:
    """Where the line of a JSON object begins, when the object ends the reply, gives the key a yes and has nothing before it
    on its line but a label."""
    if not said.rstrip(" \t\n*_`.").endswith("}"):
        return None
    done, decoder = 0, json.JSONDecoder()
    begins = [m.start() for m in re.finditer(r"^[^{\n]*\{", said, re.M)][-OBJECTS:]
    for line in begins:
        at = said.find("{", line)
        before = said[line:at].strip(" \t*_`") if at >= done else "no object begins here"
        if not before or LABEL.fullmatch(before):
            try:
                held, done = decoder.raw_decode(said, at)
            except (ValueError, RecursionError):
                held = None
            if held is not None and not said[done:].strip(" \t\n*_`."):
                yes = [_word(v) for k, v in held.items() if re.fullmatch(key, str(k), re.I)] == [True]
                words = [str(v) for k, v in held.items() if re.fullmatch(FEEDBACK, str(k), re.I)]
                return line if yes and not any(TAKES_BACK.search(w) for w in words) else None
    return None


def _against(said: str) -> bool:
    """Whether the reply says anywhere that it does not approve."""
    if AGAINST.search(said):
        return True
    for sentence in re.split(r"[.\n]", said):
        denied = DENIES.search(sentence)
        if denied and re.search(r"\bapprov", sentence[denied.end():], re.I):
            return True
    return False


def approval_in(text: Any, approval_key: str = DEFAULT_KEY) -> bool:
    """Whether a judge's text approves: its last word is a yes under the key, or, where the key is named nowhere above, a
    last line that says approved and nothing else, and no line takes it back."""
    said = str(text or "").replace(END, "").replace("\r\n", "\n").strip()
    # a long run of spaces or of blank lines says no more than a short one, and takes the patterns below long to read
    said = re.sub(r"\n[ \n]*\n", "\n\n", re.sub(r"[^\S\n]+", " ", said))
    said = re.sub(r"([^\w\s]|_)\1{3,}", r"\1\1\1", said)
    key = "|".join(dict.fromkeys(k for k in (_key(approval_key or ""), _key(DEFAULT_KEY)) if k))
    named = rf"{WHOLE}(?:{key})(?![^\W_])"                          # the key, `__so_marked__` too, and never part of a longer name
    said = _one_form(said, key)
    if said is None or re.search(rf"{named}(?:[*_`\"']*\s*[:=>|]{BEFORE}(?:false|no)|[\W_]*(?:is[\W_]+)?false)\b", said, re.I):
        return False                                               # a no, wherever it stands
    ends = said.rstrip()
    while re.fullmatch(r" *(?:`{3,}|~{3,}|-{3,}) *", ends[ends.rfind("\n") + 1:]) and "\n" in ends:      # a fence or a rule under it
        ends = ends[:ends.rfind("\n")].rstrip()
    for read in (_line_yes, _json_yes):
        at = read(ends, key)
        if at is not None:
            above = ends[:at]
            another = re.search(rf"{named}[*_`\"']*\s*[:=>|]{BEFORE}(?:true|yes)\b", above, re.I) or LABEL_NO.search(above)
            return not another and not _led_in(above)
    lines = said.splitlines()
    above = "\n".join(lines[:-1])
    if not lines or re.search(rf"(?<![\w-])_*(?:{key})_*(?![\w-])", above, re.I) or _against(said) or LABEL_NO.search(said) \
            or not APPROVED.fullmatch(lines[-1].strip(" \t>#*_`\"'\u2705+-\u2022.!")):
        return False
    if not above.strip():
        return True
    # its last word: no heading with nothing under it, and neither the end of a sentence broken over two lines nor what
    # the line above it introduces
    label = bool(LABEL.fullmatch([line for line in lines[:-1] if line.strip()][-1]))
    return label or not (lines[-1].lstrip().startswith("#") or _led_in(above) or lines[-2].strip() and not ENDED.search(lines[-2]))


def for_the_judge(context: Dict[str, Any], approval_key: str) -> Dict[str, Any]:
    """The context a judge is given: whatever stood under the approval key is taken out, so no word but this round's
    counts."""
    return {k: v for k, v in context.items() if k != approval_key}


def judged(context: Dict[str, Any], approval_key: str, feedback_key: str, feedback_before: Any = None,
           text_before: Any = None) -> Tuple[bool, str]:
    """The judge's word of this round, read from the context it left and written back into it: whether it approved, and
    its feedback. `feedback_before` and `text_before` are what stood there when it was asked: a text found again is the
    worker's, and the judge said nothing of its own; a feedback found again gives way to what the judge said this round."""
    approved, feedback, text = context.get(approval_key), context.get(feedback_key), context.get("text")
    said = "" if text == text_before else str(text or "")
    approved = approval_in(said, approval_key) if approved is None else approved if isinstance(approved, bool) else \
        _word(approved) is True if isinstance(approved, str) else bool(approved)
    if feedback is None or (said and feedback == feedback_before):     # its own words of this round, where it said any
        feedback = said
    context[approval_key], context[feedback_key] = approved, feedback
    return approved, feedback
