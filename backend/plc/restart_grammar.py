"""Reads sentences that say what it takes to run again after a stop.

"A new Start press is required before the sequence can run again", "The motors must not restart until Start is pressed again" and "No
automatic restart is allowed" command nothing. They are a rule that the ladder has to follow, see `MemoryRuleKind.NEW_START`.

Every pattern covers the complete sentence. If a single word does not fit, it is not read here: "... before the sequence can run again at half
speed" says more than the rule, and nothing of that may be lost silently.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .dictionary import OUTPUTS

_NUMBER = r"(?:\s*\d+)?"
_BUTTON = r"(?:\s+(?:push\s*button|button|switch|pb))?"
_START = rf"(?:the\s+)?(?:start{_BUTTON}|(?:run|go|on)\s+button){_NUMBER}"
_STOP = rf"(?:the\s+)?(?:emergency\s+stop|e[\s-]?stop|stop){_BUTTON}{_NUMBER}"
_AGAIN = r"(?:\s+(?:again|once\s+more|anew|another\s+time|a\s+second\s+time|manually))*"
_NEW = r"(?:(?:a|an|the|one)\s+)?(?:(?:new|fresh|another|second|further|additional|separate|manual|deliberate)\s+)+"
_IS = r"(?:(?:must|should|shall|has\s+to|needs\s+to)\s+be|is|are|be|has\s+been|was|gets|being|to\s+be)"
_WHO = r"(?:(?:the|an?)\s+)?(?:operator|user|worker|technician|person|someone|somebody|you|we|i)\s+"
_PRESSED = r"(?:re-?)?(?:pressed|pushed|activated|operated|actuated|given|hit)"
# The new press as a thing: "a new Start press", "a new press of the Start button", "pressing Start again".
_PRESS = (rf"(?:{_NEW}(?:start{_BUTTON}{_NUMBER}\s+(?:press|push|command|signal|pulse|input|operation|activation)"
          rf"|(?:press|push|activation|operation|pulse|signal)\s+(?:of|on|from)\s+{_START}|start)"
          rf"|(?:pressing|pushing)\s+{_START}{_AGAIN})")
# ... and as an event: "Start is pressed again", "the operator presses Start again".
_PRESSES = rf"(?:{_START}\s+{_IS}\s+{_PRESSED}{_AGAIN}|(?:{_WHO})?(?:press|push)(?:es)?\s+{_START}{_AGAIN}|{_PRESS}(?:\s+{_IS}\s+(?:given|made|received|detected))?)"

_DEVICE = "(?:" + "|".join(sorted((re.escape(n).replace(r"\ ", r"\s+") for names in OUTPUTS.values() for n in names), key=len, reverse=True)) + ")"
_NAMED = rf"{_DEVICE}(?:s\b(?!\s*\d)|\s*\d+)?"  # "motor", "motors", "motor 1"
_THING = (rf"(?:(?:the|any|both|all|these|those|of|whole|entire|complete|full|same|running)\s+)*(?:{_NAMED}(?:(?:\s*,\s*and\s+|\s*,\s*|\s+and\s+|\s+or\s+)"
          rf"(?:the\s+)?(?:{_NAMED}|\d+))*|sequence|cycle|process|operation|system|machine|program|line|plant|equipment|outputs?|devices?|it|they|them"
          r"|everything|anything|nothing)")
_MAY = r"(?:can|could|may|might|must|should|shall|will|would|does|do|is|are|has|have|needs?)"
_MODAL = rf"(?:(?:{_MAY}|be|to|able|allowed|permitted|ever|always|then)\s+)*"
_OVER = r"(?:\s+(?:again|once\s+more|anew|from\s+the\s+(?:beginning|start|first\s+step)))*"
_ACT = r"(?:re-?start|start|run|begin|repeat|operate|activate|turn\s+on|switch\s+on)"
_RUNS = (r"(?:re-?start(?:s|ed)?|(?:start|begin|run|operate|repeat|turn\s+on|switch\s+on|come\s+on)s?|started|begun|activated|repeated"
         rf"|turned\s+on|switched\s+on){_OVER}")
_RUNNING = r"(?:re-?starting|starting|running|beginning|repeating|operating)"
_TO_RUN = rf"{_ACT}(?:\s+{_THING})?{_OVER}"
_PURPOSE = (rf"(?:(?:before|until|so\s+that)\s+{_THING}\s+{_MODAL}{_RUNS}|(?:in\s+order\s+)?to\s+{_TO_RUN}|for\s+{_THING}\s+to\s+{_RUNS}"
            rf"|(?:before|for|when)\s+{_RUNNING}(?:\s+{_THING})?{_OVER}|(?:for|before)\s+(?:every|each|the\s+next|another|a\s+new)\s+(?:run|cycle|start|sequence))")
_EVERY = r"(?:(?:a|an|every|each|any)\s+)?"
_RELEASED = rf"(?:after|when|once|if|whenever|as\s+soon\s+as)\s+{_EVERY}{_STOP}\s+{_IS}\s+(?:released|let\s+go|reset)"
_AFTER = (rf"(?:{_RELEASED}|(?:after|when|once|if|whenever|following|on)\s+(?:{_EVERY}{_STOP}(?:\s+{_IS}\s+(?:pressed|pushed|activated|operated))?"
          rf"|{_THING}\s+{_MODAL}(?:been\s+)?(?:stopped|finished|ended|completed?|stops?|finish(?:es)?|ends?|off)|stopping|(?:releasing|pressing)\s+{_STOP}))")

_OFF = r"(?:off|stopped|idle|inactive|switched\s+off|turned\s+off|at\s+rest)"
_BY_ITSELF = r"(?:automatically|by\s+(?:itself|themselves)|on\s+(?:its|their)\s+own|unexpectedly|without\s+(?:a\s+)?(?:new\s+)?command)"
_NOT = (rf"(?:{_THING}\s+(?:(?:{_MAY}\s+(?:not|never)|cannot|can\s*t|never)\s+){_MODAL}{_RUNS}|nothing\s+{_MODAL}{_RUNS}"
        rf"|(?:do\s+not|don\s*t|must\s+not|never)\s+(?:let\s+{_THING}\s+{_RUNS}|allow\s+{_THING}\s+to\s+{_RUNS}|{_TO_RUN}))")
_IF = r"(?:when|if|after|once|by|with|upon|on)"
_SELF_START = r"(?:automatic|automatical|unintended|unexpected|self-?)\s*re-?start(?:s|ing)?"

# With a press that is named.
_NEEDS = [
    rf"{_PRESS}\s+{_MODAL}(?:required|needed|necessary|mandatory|essential|given|made)(?:\s+{_PURPOSE})?",
    rf"(?:always\s+)?(?:{_THING}\s+{_MODAL})?(?:requires?|needs?|demands?|waits?\s+for|expects?)\s+(?:{_PRESS}|{_START}\s+to\s+be\s+{_PRESSED}{_AGAIN})(?:\s+{_PURPOSE})?",
    rf"{_START}\s+(?:must|should|shall|has\s+to|needs\s+to)\s+be\s+{_PRESSED}{_AGAIN}(?:\s+{_PURPOSE})?",
    rf"{_WHO}(?:must|should|shall|has\s+to|have\s+to|needs?\s+to)\s+(?:press|push)\s+{_START}{_AGAIN}(?:\s+{_PURPOSE})?",
    rf"{_NOT}\s+(?:until|unless|without|before)\s+(?:after\s+)?{_PRESSES}",
    rf"{_THING}\s+{_MODAL}only\s+{_MODAL}{_RUNS}\s+{_IF}\s+{_PRESSES}",
    rf"{_THING}\s+{_MODAL}{_RUNS}\s+only\s+{_IF}\s+{_PRESSES}",
    rf"only\s+{_TO_RUN}\s+{_IF}\s+{_PRESSES}|{_TO_RUN}\s+only\s+{_IF}\s+{_PRESSES}",
    rf"{_THING}\s+{_MODAL}(?:stays?|remains?|kept|held)\s+{_OFF}\s+until\s+{_PRESSES}",
    rf"(?:keep|leave|hold)\s+{_THING}\s+{_OFF}\s+until\s+{_PRESSES}",
]
# Without one: whatever starts it has to come again.
_NOT_BY_ITSELF = [
    rf"{_NOT}\s+{_BY_ITSELF}(?:\s+{_AFTER})?",
    rf"{_NOT}\s+{_RELEASED}",
    rf"(?:(?:there\s+)?(?:must|should|may)\s+be\s+)?no\s+{_SELF_START}(?:\s+{_MODAL}(?:allowed|permitted|possible))?(?:\s+{_AFTER})?",
    rf"(?:(?:an?|the|any)\s+)?{_SELF_START}(?:\s+of\s+{_THING})?\s+(?:{_MAY}\s+not\s+{_MODAL}(?:allowed|permitted|possible|happen|occur)"
    rf"|{_MODAL}(?:prevented|avoided|prohibited|forbidden|blocked|disabled))",
    rf"(?:prevent|avoid|block|inhibit|disable|do\s+not\s+allow)\s+(?:(?:an?|the|any)\s+)?{_SELF_START}(?:\s+of\s+{_THING})?(?:\s+{_AFTER})?",
]


def _whole(patterns: list[str]) -> re.Pattern:
    return re.compile(rf"(?:(?P<first>{_AFTER})\s*,?\s+(?:then\s+)?)?(?:{'|'.join(patterns)})(?:\s*,?\s+(?P<last>{_AFTER}))?")


_WITH_PRESS, _WITHOUT_PRESS = _whole(_NEEDS), _whole(_NOT_BY_ITSELF)
_ANY_PRESS = re.compile(_PRESSES)
_NAMED_PRESS = re.compile(r"\b(?:press\w*|push\w*|command|signal|pulse|input|button|activat\w+|operat\w+|hit|given)\b")
_RUNS_AGAIN = re.compile(r"\b(?:again|once\s+more|anew|re-?start\w*|from\s+the\s+(?:beginning|start|first\s+step)|(?:next|every|each|another|a\s+new)\s+"
                         r"(?:run|cycle|start|sequence))\b")
_ONE_DEVICE = re.compile(rf"\b{_DEVICE}(?:\s*\d+|\b(?!s\b))")
_SEVERAL = re.compile(rf"\b{_NAMED}(?:\s*,\s*(?:and\s+)?|\s+and\s+)(?:the\s+)?{_NAMED}")  # as good as "the motors"
# What a sentence about a new start always has. Most sentences do not, and need not be looked at any closer.
_HINT = re.compile(r"\b(?:again|new|anew|another|fresh|second|once\s+more|manual|re-?start\w*|itself|themselves|own|automatic\w*|released|every)\b")


@dataclass(frozen=True)
class NewStart:
    button: str = ""         # the start button that has to be pressed anew; empty if only an automatic restart is ruled out
    after_stop: bool = False  # it is said to be about the time after a stop


def read_new_start(sentence: str) -> NewStart | None:
    """What the sentence says about running again, or None if it is about something else, or about something more."""
    text = re.sub(r"\s+", " ", sentence.lower()).strip(" .,")
    if not _HINT.search(text):
        return None
    if found := _WITHOUT_PRESS.fullmatch(text):
        return NewStart(after_stop=bool(found["first"] or found["last"] or re.search(_RELEASED, text)))
    if not (found := _WITH_PRESS.fullmatch(text)):
        return None
    after_stop = bool(found["first"] or found["last"])
    press = _ANY_PRESS.search(text)
    rest = text[:press.start()] + " " + text[press.end():] if press else text
    stays_off = re.search(rf"\b{_OFF}\s+until\b", text) and re.search(r"\b(?:again|new|another|once\s+more)\b", text)
    if not (after_stop or stays_off or _RUNS_AGAIN.search(rest)) and (
            _ONE_DEVICE.search(rest) and not _SEVERAL.search(rest) or not re.search(rf"\b{_ACT}\b", rest)):
        return None  # "A new Start press is required before Motor 2 can start", "wait for a new Start press": steps, and no way back
    number = re.search(r"\bstart(?:\s+(?:push\s*button|button|switch|pb))?\s*(\d+)\b", press.group() if press else "")
    named = press and (_NAMED_PRESS.search(press.group()) or not re.fullmatch(rf"{_NEW}start", press.group()))
    return NewStart(("START_BUTTON" + (f"_{number[1]}" if number else "")) if named else "", after_stop)


def split_new_start(sentence: str) -> list[str]:
    """'Stop both motors when Stop is pressed, and they must not restart until Start is pressed again': the rule is a sentence of its own."""
    if not _HINT.search(sentence.lower()) or read_new_start(sentence):
        return [sentence]
    for joint in re.finditer(r"\s*,?\s+(?:and|but|then|so)\s+|\s*,\s+", sentence):
        if joint.start() and read_new_start(sentence[joint.end():]):
            return [sentence[:joint.start()], sentence[joint.end():]]
    return [sentence]
