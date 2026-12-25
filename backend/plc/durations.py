"""Reads durations: '1.5 seconds', 'half a minute', 'five hundred milliseconds', '1 minute 30 seconds'.

Every duration becomes seconds, and keeps the numbers and units it was given in. Words that speak of
time without saying how long it is ('a few seconds', '-5 seconds', '4 to 6 seconds') are found too, with
the reason why they cannot be used: a duration that is silently lost starts an output without its delay.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from fractions import Fraction

MIN_SECONDS = 0.001  # the smallest step of the standard's TIME literals, such as T#1ms
# The largest value of a 32-bit TIME, which most PLCs use: T#24d20h31m23s647ms.
MAX_SECONDS = 2_147_483.647

UNIT_SECONDS = {"ms": Fraction(1, 1000), "s": Fraction(1), "min": Fraction(60), "h": Fraction(3600), "d": Fraction(86400)}
_UNITS = {
    "ms": r"milli[\s-]?seconds?|msecs?|ms",
    "s": r"seconds?|secs?|s",
    "min": r"minutes?|mins?|m",
    "h": r"hours?|hrs?|h",
    "d": r"days?",
}
_UNIT = r"(?:" + "|".join(_UNITS.values()) + r")\b(?!-)"
# Real units of time that no timer preset can hold, and too vague ones.
_OTHER_UNIT = r"(?:micro[\s-]?seconds?|nano[\s-]?seconds?|usecs?|µs|us|ns|weeks?|fortnights?|months?|years?|decades?)\b"
_LONG_UNIT = r"(?:milli[\s-]?seconds?|seconds?|secs?|minutes?|mins?|hours?|hrs?|days?)\b"

_ONES = {w: i for i, w in enumerate((
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
    "eighteen nineteen").split())}
_TENS = {w: 10 * i for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_WORD = "|".join(sorted([*_ONES, *_TENS], key=len, reverse=True))
_SPOKEN = (rf"(?:(?:(?:{_WORD}|an?)\s+)?(?:hundred|thousand)|{_WORD})\b"
           rf"(?:[\s-]+(?:and\s+)?(?:(?:{_WORD})\s+hundred|hundred|thousand|{_WORD})\b)*")
_DIGITS = r"\d+(?:\.\d+)?"
NUMBER = rf"(?:{_DIGITS}|{_SPOKEN})"

_PART = {"half": Fraction(1, 2), "quarter": Fraction(1, 4), "three quarters": Fraction(3, 4), "third": Fraction(1, 3)}
_AND_PART = r"(?:\s+and\s+(?:a\s+)?(?P<{0}>half|three\s+quarters|quarter))"
_MORE = r"(?:(?:more|additional|further|extra|full|whole)[\s-]+)?"
_SIGN = r"(?:(?<![\w)])(?P<minus>-(?=[\da-z])|minus\s+|negative\s+)\s*)?"
_ONE_SECOND = r"(?=\s*(?:$|[,.;)]|\b(?:later|after|before|delay|long|has|have|passes|and|then|when|if|once|until|while|pulse|on|off|every|each)\b))"

# One amount with its unit. The names of the groups say how the number was given.
_AMOUNT = re.compile("|".join((
    rf"(?P<fraction>\d+/\d+)[\s-]*(?:(?:of\s+)?an?\s+)?(?P<unit1>{_UNIT})",
    rf"{_SIGN}(?P<number>{NUMBER})(?:\s+point\s+(?P<decimals>(?:(?:{_WORD}|oh)\b\s*)+|\d+))?{_AND_PART.format('part')}?[\s-]*"
    rf"{_MORE}(?P<unit2>{_UNIT}){_AND_PART.format('after')}?",
    rf"(?:zero\s+|nought\s+)?point\s+(?P<only_decimals>(?:(?:{_WORD}|oh)\b\s*)+|\d+)[\s-]*(?P<unit3>{_UNIT})",
    rf"(?:(?:a|one)\s+)?(?P<share>half|quarter|three\s+quarters|third)(?:\s+of)?[\s-]+(?:(?:an?|one)\s+)?(?P<unit4>{_UNIT})",
    rf"(?P<one>another|an?)\s+{_MORE}(?P<unit5>minute|hour|day|second{_ONE_SECOND}|millisecond)\b{_AND_PART.format('after_one')}?",
))).pattern
_AMOUNT = re.compile(rf"(?<![\w.])(?:{_AMOUNT})")
_NEXT_AMOUNT = re.compile(r"\s*(?:,|and\b)?\s*")

_VAGUE = re.compile(
    rf"\b(?:(?:just\s+)?an?\s+(?:few|couple(?:\s+of)?|number\s+of|handful\s+of)|(?:the\s+next\s+)?few|several|some|many|multiple|various|"
    rf"certain|x|n)\s+(?:more\s+|extra\s+)?{_LONG_UNIT}"
    r"|\bsome\s+(?:more\s+)?(?:time|delay)\b|\ba\s+(?:(?:little|short|long|small|brief|certain|given|set|specified|fixed)\s+)*(?:while|moment|instant|bit)\b"
    r"|\b(?:an?|the)\s+(?:(?:little|short|long|small|brief|certain|given|set|specified|fixed|preset|required|suitable)\s+)+(?:(?:period|amount)(?:\s+of\s+time)?|"
    r"time|delay|pause|interval|wait)\b|\ba\s+(?:period|amount)\s+of\s+time\b|\ba\s+split\s+second\b")
_OTHER = re.compile(rf"(?<![\w.])(?:{_SIGN}(?:{NUMBER}|an?|half\s+an?|(?:a\s+)?(?:few|couple\s+of)|several|some)[\s-]*{_MORE}{_OTHER_UNIT})")
# "4 to 6 seconds". An "and" only joins the two after "between": "Motor 1 and 5 seconds later" is no range.
_RANGE = re.compile(
    rf"(?<![\w.])(?:between\s+{NUMBER}(?:[\s-]*{_LONG_UNIT})?\s+and\s+|(?:from\s+)?{NUMBER}(?:[\s-]*{_LONG_UNIT})?(?:-|–|\s+(?:-|–|to|or)\s+))$")
_REPEATED = re.compile(rf"\b(?:every|each|per|once\s+(?:an?|per|every))(?:\s+(?:single|other))?\s+$")
_REPEATED_UNIT = re.compile(rf"\b(?:every|each|per)\s+(?:minute|hour|day|week|month|second{_ONE_SECOND})\b")
_LIMIT = re.compile(
    r"\b(?:within|in\s+(?:less|under)(?:\s+than)?|(?:no|not)\s+(?:more|later|longer)\s+than|less\s+than|at\s+most|up\s+to|under|a\s+maximum\s+of|"
    r"maximum|max)\s+(?:the\s+(?:next|first)\s+)?$")
_CLOCK = ("'{}' asks for something that repeats by itself. Describe one cycle instead, e.g. 'After 10 minutes start the pump. "
          "After 30 seconds stop the pump. Repeat the cycle until Stop is pressed.'")
# Time words that nothing above accounts for. "second" alone is mostly an ordinal: "the second motor".
_UNREAD = re.compile(r"\b(?:milli[\s-]?seconds?|seconds|secs|minutes?|mins|hours?|hrs|days)\b")


@dataclass(frozen=True)
class Quantity:
    """A number with its unit, as it was said."""
    value: float
    unit: str  # a key of UNIT_SECONDS


@dataclass(frozen=True)
class Duration:
    start: int
    end: int
    seconds: float | None      # None: it does not say how long
    given: tuple[Quantity, ...] = ()
    problem: str = ""          # why it cannot be the preset of a timer
    more: bool = False         # "another 3 seconds"


def number_value(text: str) -> Fraction:
    """'2.5', 'forty-five', 'two hundred and fifty', 'a hundred'."""
    text = text.strip()
    if re.fullmatch(_DIGITS, text):
        return Fraction(text)
    total = current = 0
    for word in re.findall(r"[a-z]+", text):
        if word == "hundred":
            current = (current or 1) * 100
        elif word == "thousand":
            total, current = total + (current or 1) * 1000, 0
        else:
            current += _ONES.get(word, _TENS.get(word, 0))
    return Fraction(total + current)


def _decimals(text: str) -> Fraction:
    digits = text.strip() if text.strip().isdigit() else "".join(
        str(number_value(w)) if w != "oh" else "0" for w in text.split())
    return Fraction(int(digits), 10 ** len(digits))


def _unit(text: str) -> str:
    return next(name for name, pattern in _UNITS.items() if re.fullmatch(pattern, text))


def _amount(m: re.Match) -> tuple[Fraction, str]:
    unit = _unit(next(m.group(f"unit{i}") for i in range(1, 6) if m.group(f"unit{i}")))
    if m.group("fraction"):
        above, below = map(int, m.group("fraction").split("/"))
        return Fraction(above, below) if below else Fraction(0), unit
    if m.group("only_decimals"):
        return _decimals(m.group("only_decimals")), unit
    if m.group("share"):
        return _PART[re.sub(r"\s+", " ", m.group("share"))], unit
    value = number_value(m.group("number")) if m.group("number") else Fraction(1)
    value += _decimals(m.group("decimals")) if m.group("decimals") else 0
    for name in ("part", "after", "after_one"):
        if m.group(name):
            value += _PART[re.sub(r"\s+", " ", m.group(name))]
    return -value if m.group("minus") else value, unit


def find_durations(text: str) -> list[Duration]:
    """Every duration in the text from left to right, usable or not. '1 minute 30 seconds' is one duration."""
    found: list[Duration] = []
    position = 0
    while m := _AMOUNT.search(text, position):
        amounts, end = [_amount(m)], m.end()
        while True:
            # Only a smaller unit continues the same duration: "5 seconds and 3 seconds" are two.
            gap = _NEXT_AMOUNT.match(text, end)
            following = _AMOUNT.match(text, gap.end())
            if not following or following.group("one") or UNIT_SECONDS[_amount(following)[1]] >= UNIT_SECONDS[amounts[-1][1]]:
                break
            amounts.append(_amount(following))
            end = following.end()
        duration = _duration(text, m, end, amounts)
        found = [d for d in found if d.end <= duration.start] + [duration]  # "5 seconds to 10 seconds" is one range
        position = end
    for pattern, problem in (
            (_REPEATED_UNIT, _CLOCK),
            (_OTHER, "'{}' cannot be set on a timer: the units of a PLC timer are milliseconds, seconds, minutes, hours and days."),
            (_VAGUE, "'{}' gives no duration. Say exactly how long, e.g. '5 seconds'.")):
        for m in pattern.finditer(text):
            if not any(d.start < m.end() and m.start() < d.end for d in found):
                found.append(Duration(m.start(), m.end(), None, problem=problem.format(m.group().strip())))
    for m in _UNREAD.finditer(text):
        if not any(d.start < m.end() and m.start() < d.end for d in found):
            words = re.search(r"(?:\S+\s+){0,2}$", text[:m.start()]).group() + m.group()
            found.append(Duration(m.start(), m.end(), None, problem=f"The duration in '{words}' could not be read. "
                                                                    "Write it with a number and a unit, e.g. '5 seconds'."))
    return sorted(found, key=lambda d: d.start)


def _duration(text: str, m: re.Match, end: int, amounts: list[tuple[Fraction, str]]) -> Duration:
    total = sum((value * UNIT_SECONDS[unit] for value, unit in amounts), Fraction(0))
    words = text[m.start():end]
    start = m.start()
    problem = ""
    before = _RANGE.search(text[:m.start()])
    if not before and m.group("minus") == "-":  # "4-6 seconds" and "4 - 6 seconds", but not "Motor 1 -5 seconds"
        before = _RANGE.search(text[:m.start("number")])
    limit = _LIMIT.search(text[:start])
    repeated = _REPEATED.search(text[:start])
    if before:
        start = before.start()
        problem = f"'{text[start:end]}' is a range. A timer needs one exact duration."
    elif total < 0:
        problem = f"'{words}' is negative. A timer can only wait for a duration greater than zero."
    elif total == 0:
        problem = f"'{words}' is no delay at all. A timer needs a duration greater than zero."
    elif (total * 1000).denominator != 1 and not any(v.denominator == 3 for v, _ in amounts):
        problem = f"'{words}' is finer than a millisecond, which is the smallest step of a PLC timer."
    elif total > Fraction(str(MAX_SECONDS)):
        problem = f"'{words}' is longer than the 24.8 days that the TIME of most PLCs can hold."
    elif repeated:
        start = repeated.start()
        problem = _CLOCK.format(text[start:end])
    elif limit:
        start = limit.start()
        problem = f"'{text[start:end]}' is a limit, not a delay. Say after how long it should happen, e.g. 'after {words}'."
    return Duration(
        start, end, None if problem else round(float(total), 3),
        tuple(Quantity(round(float(value), 6), unit) for value, unit in amounts), problem,
        more=bool(m.group("one") == "another" or re.search(r"\b(?:another|additional|further|extra)\s+$", text[:m.start()])
                  or re.search(r"\b(?:more|additional|further|extra)\b", words) or re.match(r"\s+(?:more|longer)\b", text[end:])))


_PAUSE = re.compile(
    r"\b(?![a-z]+\s+all\s+the\s+time)(?:paus|suspend|freez|resum|interrupt|continu|hold|retain)(?:e|es|ed|s|ing)?\s+(?:(?:the|its|this|that|all|both)\s+)*"
    r"(?:(?:elapsed|remaining|running)\s+)?(?:timers?|delays?|countdown|time|timing)\b"
    r"|\b(?:timers?|delays?|countdown)\s+(?:(?:must|should|will|shall|can|is|are|be|gets?|then|also)\s+)*(?:paus|suspend|fr[eo]ez|resum)[a-z]*\b"
    r"|\b(?:timers?|delays?|countdown)\s+(?:(?:must|should|will|shall)\s+)?(?:continues?|goes\s+on|go\s+on)\s+(?:from\s+)?where\b")


def asks_for_pause(text: str) -> str:
    """'pause the timer while ...': the words that ask a timer to stop and go on later, if there are any."""
    m = _PAUSE.search(text)
    return m.group() if m else ""


def join_split_units(text: str) -> str:
    """Before the text is cut into sentences: '5 sec. after' is one sentence and '1,5 seconds' one number."""
    text = re.sub(rf"(\d\s*(?:secs?|mins?|hrs?|msecs?|ms|s|m|h))\.(?=\s*(?:[a-z,]|$))(?!\s*$)", _without_dot, text)
    text = re.sub(rf"(?<![\d,])(\d{{1,3}}),(\d{{3}})(?=\s*{_UNIT})", r"\1\2", text)       # 1,500 milliseconds
    return re.sub(rf"(?<![\d,])(\d+),(\d{{1,2}})(?=\s*{_UNIT})", r"\1.\2", text)           # 1,5 seconds


def _without_dot(m: re.Match) -> str:
    """The dot of an abbreviation, unless a new sentence begins after it."""
    rest = m.string[m.end():].lstrip()
    continues = re.match(r"(?:,|after|before|later|when|if|once|until|while|and|then|delay|pulse|long|from|have|has|passed|or|for)\b|,", rest)
    return m.group(1) + ("" if continues else ".")
