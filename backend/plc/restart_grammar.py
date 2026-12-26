"""Reads sentences that say what it takes to run again after a stop, and what a stop leaves as it is.

"A new Start press is required before the sequence can run again", "The motors must not restart until Start is pressed again" and "No
automatic restart is allowed" command nothing. They are a rule that the ladder has to follow, see `MemoryRuleKind.NEW_START`. So are "Stop keeps the
count" and "The count goes on after the next start where it was", see `MemoryRuleKind.KEEP_COUNT`.

Every pattern covers the complete sentence. If a single word does not fit, it is not read here: "... before the sequence can run again at half
speed" says more than the rule, and nothing of that may be lost silently.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .counting import singular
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


# ── What a stop leaves as it is ──

_NOT_A_NOUN = (r"(?!(?:the|a|an|its|this|that|your|all|both|any|and|or|but|not|no|never|only|to|when|if|while|after|until|without|current|present|old|last|"
               r"previous|same|whole|total|stop\w*|start\w*|reset\w*|keep\w*|clear\w*)\b)")
_COUNT = (rf"(?:(?:the|its|this|that|your|all|both|any|current|present|old|last|previous|same|whole|total)\s+)*(?:{_NOT_A_NOUN}[a-z]+\s+)?"
          r"(?:counting|count(?:er)?s?|tally)(?:\s+(?:value|reading|number|total|result|state)s?)?")
_THE_COUNT = rf"(?=(?:the|its|this|that|your|all|both|any)\s){_COUNT}"  # not "keep count of the boxes", which tells to count them
_THINGS = r"(?:the\s+)?(?:[a-z]+ed\s+)?[a-z]+"
_COUNTED = rf"(?:{_COUNT}(?:\s+of\s+{_THINGS})?|the\s+(?:number|amount|total|quantity)\s+of\s+{_THINGS}|the\s+(?:already\s+)?counted\s+[a-z]+)"
_NOUN = re.compile(rf"\b{_NOT_A_NOUN}(?P<before>[a-z]+)\s+(?:count(?:er)?s?|tally)\b|\b(?:counts?|counters?|tally|number|amount|total|quantity)\s+of\s+(?:the\s+)?"
                   r"(?:[a-z]+ed\s+)?(?P<of>[a-z]+)|\bcounted\s+(?!value\b|number\b)(?P<counted>[a-z]+)")
_KEEP = r"(?:keep|hold|retain|remember|save|store|preserve|maintain|memori[sz]e|conserve)"
_KEEPING = r"(?:keeping|holding|retaining|remembering|saving|storing|preserving|maintaining|memori[sz]ing|conserving)"
_KEPT = r"(?:kept|held|retained|remembered|saved|stored|preserved|maintained|memori[sz]ed|conserved)"
_LOSE = r"(?:reset|clear|lose|delete|erase|forget|change|affect|touch|influence|cancel|alter|modify|set)"
_LOSING = r"(?:resetting|clearing|losing|deleting|erasing|forgetting|changing|affecting|touching|influencing|cancell?ing|altering|modifying|setting)"
_LOST = r"(?:reset|cleared|lost|deleted|erased|forgotten|changed|affected|touched|influenced|cancell?ed|altered|modified|set)"
_BACK = r"(?:(?:\s+back)?(?:\s+to\s+(?:zero|0))?)"
_SAME = (r"(?:unchanged|untouched|unaffected|intact|alone|the\s+same|(?:as|where|what)\s+(?:it|they)\s+(?:is|are|was|were)|at\s+(?:its|the)\s+(?:[a-z]+\s+)?value|"
         r"in\s+memory)")
_AUX = r"(?:(?:must|should|shall|will|may|can|could|has\s+to|have\s+to|needs?\s+to|is\s+to|always|still|also|then|just|simply|please)\s+)*"
_NEVER = r"(?:(?:(?:do|does|did|is|are|must|should|shall|will|may|can|could)\s+)?(?:not|never)|cannot)(?:\s+(?:be|get|ever|also))*"
_STOPPER = rf"(?:(?:pressing|pushing|using)\s+{_STOP}|{_STOP}|(?:the|a|an|any|every|each)\s+stop(?:\s+(?:command|signal))?|stopping(?:\s+{_THING})?|it|this|that|which)"
_NOT_RUNNING = rf"{_THING}\s+(?:(?:is|are|was|has\s+been|have\s+been|gets)\s+)?(?:stopped|stops?|off|halted|idle|not\s+running|at\s+rest|stands?\s+still|standing\s+still|interrupted)"
_RUNNING_AGAIN = rf"{_THING}\s+(?:(?:is|are|was|has\s+been|gets)\s+)?(?:re-?start(?:s|ed)?|start(?:s|ed)?(?:\s+again)?|runs?\s+again|running\s+again|switched\s+on\s+again)"
_AROUND_A_STOP = (
    rf"(?:(?:even|also|still)\s+)*(?:when(?:ever)?|if|while|after|during|on|upon|with|by|at|once|as\s+soon\s+as|between|for)\s+(?:{_STOP}(?:\s+{_IS}\s+{_PRESSED}{_AGAIN})?"
    rf"|(?:pressing|pushing)\s+{_STOP}|(?:(?:the|a|an|any|every|each|two)\s+)?(?:stops?|standstill|halt|interruption|pause)|stopping(?:\s+{_THING})?"
    rf"|{_NOT_RUNNING}|{_RUNNING_AGAIN}|{_PRESSES}|(?:(?:the|a|an|any|every|each)\s+)?(?:(?:next|new|fresh|another|following|second)\s+)*(?:re-?start|start|run)"
    r"(?:\s+(?:press|command|signal))?)")
_WHERE = (r"(?:(?:from\s+)?where\s+(?:it|they|we)\s+(?:(?:was|were|had|has)\b)?\s*(?:stopped|left(?:\s+off)?|ended|been|interrupted|(?<=was)|(?<=were))|(?:from|at|with)\s+(?:the|its|that)\s+"
          r"(?:(?:old|last|same|previous|earlier|saved|stored|kept|current|reached)\s+)?(?:value|number|count|position|state)|from\s+there)")
_GOES_ON = r"(?:continues?|goes\s+on|go\s+on|carr(?:y|ies)\s+on|resumes?)"
_RESET = r"(?:the\s+)?(?P<reset>reset(?:\s+(?:push\s*button|button|switch|pb))?(?:\s*\d+)?|(?:push\s*)?button\s*\d+)"
_UNTIL_RESET = rf"(?:until|till)\s+(?:(?:pressing\s+)?{_RESET}(?:\s+{_IS}\s+{_PRESSED})?|(?:it|this|the\s+count(?:er)?)\s+is\s+(?:reset|cleared))"
_LEAVES_THE_COUNT = [
    rf"(?P<who>{_STOPPER})\s+{_AUX}{_KEEP}s?\s+{_COUNTED}(?:\s+{_SAME})?",
    rf"{_AUX}{_KEEP}\s+{_THE_COUNT}(?:\s+{_SAME})?|(?:still\s+)?{_KEEP}s\s+{_COUNTED}(?:\s+{_SAME})?|(?:still\s+)?{_KEEPING}\s+{_THE_COUNT}(?:\s+{_SAME})?",
    rf"(?:must|should|shall|will)\s+{_AUX}{_KEEP}\s+{_COUNTED}(?:\s+{_SAME})?|{_COUNTED}\s+{_AUX}survives?\s+(?:{_STOP}|(?:(?:the|a|an|any|every|each)\s+)?stops?)",
    rf"(?:(?P<who2>{_STOPPER})\s+)?{_NEVER}\s+{_LOSE}\s+{_COUNTED}{_BACK}|without\s+{_LOSING}\s+{_COUNTED}{_BACK}",
    rf"{_COUNTED}\s+{_AUX}(?:(?:is|are|be|being|gets?|stays?|remains?)\s+)(?:still\s+)?(?:{_KEPT}|{_SAME})|{_COUNTED}\s+{_AUX}(?:stays?|remains?)",
    rf"{_COUNTED}\s+{_NEVER}\s+{_LOST}{_BACK}|{_COUNTED}\s+{_NEVER}\s+(?:change|(?:go|return)\s+(?:back\s+)?to\s+(?:zero|0)|(?:begin|start)\s+(?:again|at\s+zero|from\s+zero))",
    rf"{_COUNTED}\s+{_AUX}{_KEEP}s?\s+(?:its|the)\s+(?:(?:current|old|last|present|same)\s+)?(?:value|number|count|state|reading)",
    rf"(?P<who3>{_STOPPER})\s+(?:(?:has|have)\s+no\s+(?:effect|influence|impact)\s+on\s+{_COUNTED}|{_AUX}leaves?\s+{_COUNTED}(?:\s+{_SAME})?)",
    rf"leaving\s+{_COUNTED}(?:\s+{_SAME})?|(?:not|except(?:\s+for)?|apart\s+from)\s+{_COUNT}",
]
_LEAVES = re.compile(rf"(?:(?P<at>{_AROUND_A_STOP})\s*,?\s+(?:then\s+)?)?(?:{'|'.join(_LEAVES_THE_COUNT)})(?:\s*,?\s+(?:(?P<at2>{_AROUND_A_STOP})|{_UNTIL_RESET}))?")
_GOES_ON_AFTER = re.compile(
    rf"(?:(?P<at>{_AROUND_A_STOP})\s*,?\s+(?:then\s+)?)?(?:{_COUNTED}\s+{_AUX}{_GOES_ON}|(?:{_THING}\s+)?{_AUX}{_GOES_ON}\s+(?:counting|with\s+{_COUNT}|{_COUNT}))"
    rf"(?:\s+(?P<where>{_WHERE}))?(?:\s*,?\s+(?P<at2>{_AROUND_A_STOP}))?")
_ZERO = r"(?:reset|clear|erase|delete|set)"
_ONLY_RESET = re.compile(
    rf"(?:only|just)\s+(?:pressing\s+)?{_RESET}\s+{_AUX}(?:is\s+allowed\s+to\s+)?{_ZERO}s?\s+{_COUNTED}{_BACK}"
    rf"|{_COUNTED}\s+{_AUX}(?:is\s+|be\s+)?only\s+(?:be\s+)?(?:reset|cleared|erased|deleted|set){_BACK}\s+(?:by|with|via|when|if|on|after)\s+(?:pressing\s+)?"
    + _RESET.replace("<reset>", "<reset2>") + rf"(?:\s+{_IS}\s+{_PRESSED})?")
_ABOUT_A_COUNT = re.compile(r"\b(?:count\w*|tally|number\s+of|amount\s+of|quantity\s+of)\b")
# What leaves the count as it is, is a stop or a reset. "Sensor 1 sees the bottles and keeps the count" tells to count them.
_ENDS = re.compile(r"\b(?:stop\w*|halt\w*|paus\w+|abort\w*|cancel\w*|reset\w*|clear\w*|off|shut\w*|end\w*|interrupt\w*)\b")
_BETWEEN = re.compile(r"\s*,?\s+(?:and|but|yet|though|although|while|whereas|then|so)\s+(?:(?:it|which|that)\s+(?=[a-z]+s\b|must\b|should\b|will\b))?|\s*,\s+"
                      r"|\s+(?=(?:without|except|apart|leaving)\b)")
_TO = re.compile(r"\bto\s+")


@dataclass(frozen=True)
class KeptCount:
    noun: str = ""            # "bottle" in "the bottle count"
    only_reset: bool = False  # nothing but a reset that is said may set it back
    who: str = ""             # what is said to do the stop: "the stop button"
    at: str = ""              # when: "when stop is pressed"
    reset: str = ""           # "until Reset is pressed", "only Reset clears it": this sets it back, which is a command of its own

    @property
    def button(self) -> str:
        """What sets the count back. "Reset" alone is a verb elsewhere, so nothing else finds the button in "only Reset clears the count"."""
        number = re.search(r"\d+", self.reset)
        return ("RESET_BUTTON" if self.reset.startswith("reset") else "PUSH_BUTTON") + (f"_{number.group()}" if number else "") if self.reset else ""


def read_kept_count(sentence: str) -> KeptCount | None:
    """Whether the whole sentence says that a stop does not set a count back."""
    text = re.sub(r"\s+", " ", sentence.lower()).strip(" .,")
    if not _ABOUT_A_COUNT.search(text):
        return None
    noun = _NOUN.search(text)
    noun = singular(next(filter(None, noun.groups()), "")) if noun else ""
    if only := _ONLY_RESET.fullmatch(text):
        return KeptCount(noun, True, reset=only["reset"] or only["reset2"])
    if on := _GOES_ON_AFTER.fullmatch(text):
        return KeptCount(noun, at=on["at"] or on["at2"] or "") if on["where"] or on["at"] or on["at2"] else None
    if not (found := _LEAVES.fullmatch(text)):
        return None
    return KeptCount(noun, who=found["who"] or found["who2"] or found["who3"] or "", at=found["at"] or found["at2"] or "", reset=found["reset"] or "")


def split_kept_count(sentence: str) -> list[str] | None:
    """'The Stop button stops everything but keeps the count': the rule is a sentence of its own. None: nothing is said about keeping a count."""
    if not _ABOUT_A_COUNT.search(sentence.lower()):
        return None
    if rule := read_kept_count(sentence):
        return _in_sentences(sentence, rule)
    joints = [(m.start(), m.end()) for m in _BETWEEN.finditer(sentence)]
    ends = [*joints, (len(sentence), len(sentence))]
    for start, begin in [(0, 0), *joints, *((m.end(), m.end()) for m in _TO.finditer(sentence))]:
        for stop, after in reversed([e for e in ends if e[0] > begin]):
            rule = read_kept_count(clause := sentence[begin:stop])
            if not rule or rule.only_reset or not _ENDS.search(sentence[:begin] + rule.who + rule.at + sentence[after:]):
                continue
            if after == len(sentence):
                before = [sentence[:start]] if start else []
            elif begin:  # "when Stop is pressed, keep the count and stop everything"
                before = [sentence[:begin] + sentence[after:]]
            elif rule.who or rule.at:  # "Stop keeps the count but stops the conveyor"
                before = [f"{rule.who} {sentence[after:]}" if rule.who else f"{rule.at}, {sentence[after:]}"]
            else:
                continue
            return [*before, *_in_sentences(clause, rule)]
    return None


def _in_sentences(clause: str, rule: KeptCount) -> list[str]:
    """The rule, and as a command of its own what sets the count back."""
    # "retain" by itself is about the time without power, see `memory_grammar`.
    said = re.sub(r"\bretain(?=s?\b|ed\b|ing\b)", "keep", clause).replace("keeped", "kept")
    return [said, *([f"when {rule.reset} is pressed, reset the count"] if rule.reset else [])]
