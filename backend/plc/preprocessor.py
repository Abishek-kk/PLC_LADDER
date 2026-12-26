"""Text preprocessing: normalize, clean, and split instructions."""

from __future__ import annotations

import re

from .counting import plain_counting
from .durations import FOLLOWS_AFTER, join_split_units, say_commands_fully, split_alternatives, split_schedule, split_waits
from .memory_grammar import split_rules


_CONTRACTIONS = {
    "don't": "do not", "doesn't": "does not", "won't": "will not",
    "can't": "cannot", "shouldn't": "should not", "wouldn't": "would not",
    "isn't": "is not", "aren't": "are not", "wasn't": "was not",
    "weren't": "were not", "it's": "it is", "that's": "that is",
    "i'm": "i am", "we're": "we are", "they're": "they are",
    "i'd": "i would", "we'd": "we would", "i'll": "i will",
}

_TECH_NORMALIZATIONS = {
    r"\be[\s-]?stop\b": "emergency stop",
    r"\bpb\b": "push button",
    r"\bls\b": "limit switch",
    r"\bno\s+contact\b": "normally open contact",
    r"\bnc\s+contact\b": "normally closed contact",
    r"\bn\.o\.": "normally open",
    r"\bn\.c\.": "normally closed",
    r"\bvfd\b": "variable frequency drive",
    r"\bplc\b": "plc",
}


# "one of the sensors sensor 1 or sensor 2", "one of the two sensors sensor 1 or sensor 2" → "one of sensor 1 or sensor 2"
_NOUN_BEFORE_LIST = re.compile(r"\b(?:the (?:(?:two|three|four|five|six|\d+) )?)?([a-z]+(?: [a-z]+)?)s ?:? ?(?=\1 \d)")
# "sensors 1, 2 and 3" → "sensor 1, sensor 2 and sensor 3"
_NUMBER_LIST = re.compile(
    r"\b(?P<noun>sensor|(?:limit |float )?switch|button)(?:e?s)?"
    r" (?P<numbers>\d+(?: ?, ?\d+)*,? (?:and|or) \d+)\b(?![.:]\d)"
    r"(?! ?-?(?:%|m?s\b|sec|min|hour|times|counts?|pieces?|cycles?|parts?|items?|products?|of\b|more\b|degrees?))")
# "whichever of sensor 1 or sensor 2 comes on first starts the fan" → "when sensor 1 or sensor 2 is active, start the fan"
_WHICHEVER = re.compile(r"\bwhichever of ([^,.;]+?) (?:comes on|turns on|goes on|is on|is active|is activated) first,? "
                        r"(start|stop|turn|switch|open|close|extend|retract|activate|deactivate)s\b")
# "the overload of motor 1" → "the motor 1 overload"
_OVERLOAD_OF = re.compile(r"\b(?:the |an )?overload(?: relay)? (?:of|on|for) (?:the )?((?:(?!when\b|if\b|and\b|or\b)[a-z]+ )?(?:motor|pump|fan|conveyor)(?: \d+)?)\b")
# "seal in the motor", "seal the motor in" → "latch the motor". Only as an order: "the seal-in contact" is a thing.
_SEAL_IN = re.compile(r"(^|[.,;] ?|\b(?:then|and|must|should|to) )seal (?:in (?=the [a-z]|[a-z]+ \d)|((?:the )?(?!it\b|them\b)[a-z]+(?: \d+)?) in\b)")
# "none of the following is active: A, B" → "none of A, B is active"
_FOLLOWING_LIST = re.compile(
    r"\b((?:none|any|all|both|either|neither|(?:at least |at most |exactly |only )?(?:one|two|three|\d+)) of) the following"
    r"(?: \w+)? (is|are) ((?:not )?\w+) ?: ?([^.;]+)")
# "until I press stop", "when the operator presses start" → "until press stop", "when press start"
_WHO_PRESSES = re.compile(
    r"\b(when(?:ever)?|if|once|until|till|while|after|unless|as (?:long|soon) as)"
    r" (?:i|you|we|they|he|she|someone|somebody|anyone|(?:the|an?) (?:operator|user|worker|technician|person))"
    r" (?:(?:has|have) )?(press|push|hit|hold|release|let go of)(?:e?[sd])?\b")


def preprocess(text: str) -> list[str]:
    """Return a list of normalized instruction sentences."""
    text = text.lower().strip()

    for contraction, expansion in _CONTRACTIONS.items():
        text = text.replace(contraction, expansion)

    for pattern, replacement in _TECH_NORMALIZATIONS.items():
        text = re.sub(pattern, replacement, text)

    text = re.sub(r"[""\"']", "", text)
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"\bif and only if\b|\biff\b", "if", text)
    text = re.sub(r" or both\b(?= (?:is|are)\b|[,.;]|$)", "", text)  # "or" already includes both
    text = _WHO_PRESSES.sub(r"\1 \2", text)
    text = _WHICHEVER.sub(r"when \1 is active, \2", text)
    text = _OVERLOAD_OF.sub(r"the \1 overload", text)
    text = _SEAL_IN.sub(lambda m: f"{m.group(1)}latch {m.group(2) or ''}", text)
    text = _NOUN_BEFORE_LIST.sub("", text)
    text = _NUMBER_LIST.sub(lambda m: re.sub(r"\d+", rf"{m.group('noun')} \g<0>", m.group("numbers")), text)
    text = _FOLLOWING_LIST.sub(r"\1 \4 \2 \3", text)

    text = FOLLOWS_AFTER.sub("starts", text)

    sentences = _split_sentences(say_commands_fully(join_split_units(plain_counting(text))))
    sentences = [s.strip().rstrip(".").strip() for s in sentences if s.strip()]
    sentences = [s for s in sentences if len(s) > 2]

    return sentences


def _split_sentences(text: str) -> list[str]:
    """Split text into sentences on period, semicolon, or newline."""
    protected = re.sub(r"(\d)\.(\d)", r"\1DECIMALDOT\2", text)
    parts = re.split(r"[.;!\n]+", protected)
    result = []
    for part in parts:
        part = part.replace("DECIMALDOT", ".")
        sub = re.split(r",\s*(?:and\s+)?(?=(?:then|also(?! (?:when|if)\b)|next|after that|finally|first|second|third)\b)", part)
        steps = [step for s in sub if s.strip() for step in split_waits(s.strip())]
        result.extend(rule for step in steps for one in split_schedule(step) for s in split_alternatives(one) for rule in split_rules(s))
    return result
