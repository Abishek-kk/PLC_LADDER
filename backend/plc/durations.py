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
    r"time|delay|pause|interval|wait)\b|\ba\s+(?:period|amount)\s+of\s+time\b|\ba\s+split\s+second\b"
    # but "briefly pressing Start" and "when Start is briefly pressed" say how the button is pressed, not for how long something runs
    r"|\bsoon(?=\s+(?:after|before)\b)|\bshortly\b|(?<!\bpressed )(?<!\bpushed )\bbriefly\b(?!\s+(?:press|push|touch|hit|activat|actuat|trigger))")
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
    r"|\b(?:timers?|delays?|countdown|time|timing)\s+(?:(?:must|should|will|shall)\s+)?(?:stands?\s+still|(?:is|be)\s+(?:frozen|(?:put\s+)?on\s+hold))\b"
    r"|\b(?:timers?|delays?|countdown)\s+(?:(?:must|should|will|shall)\s+)?(?:continues?|goes\s+on|go\s+on)\s+(?:from\s+)?where\b"
    r"|\b(?:keep|remember|retain|hold|store|save|accumulat|add\s+up|total)(?:s|es|e|ed|ing)?\s+(?:(?:the|its|all)\s+)*(?:elapsed|measured|accumulated|remaining|running|operating|total)\s+times?\b")


def asks_for_pause(text: str) -> str:
    """'pause the timer while ...': the words that ask a timer to stop and go on later, if there are any."""
    m = _PAUSE.search(text)
    return m.group() if m else ""


# "Motor 2 follows 2 seconds after Motor 1": it starts then.
FOLLOWS_AFTER = re.compile(rf"\bfollows(?=\s+(?:after\s+)?(?:another\s+)?(?:{NUMBER}|half\s+an?|an?)[\s-]*{_UNIT})")

# A command at the beginning of a clause. "Start is pressed" is none, and "when Start is pressed" does not begin with one.
_COMMAND = re.compile(
    r"(?:^|,\s*|\b(?:and|then|but)\s+)(?:(?:also|then|immediately)\s+)*(?=(?:start|stop|run|turn|switch|shut|power|activate|deactivate|enable|"
    r"disable|energi[sz]e|de-?energi[sz]e|open|close|extend|retract|advance|clamp|unclamp|release|sound|ring|silence|mute|halt|set|reset|clear|latch|"
    r"unlatch|keep|begin|operate|pulse|flash)\b(?!\s+(?:is|are|has|was|gets|button|or|and|when)\b|\s*(?:,|$)))")
_WAIT = re.compile(r"(?:,\s*|\s+)(?:and\s+)?(?:then\s+)?(?=wait\b)")
_CONDITION = r"(?:when(?:ever)?|if|once|as\s+soon\s+as|upon)\b"


_WAIT_UNTIL = re.compile(
    r"(?:(?:^|(?P<before>[.;,]|\band\b))\s*)(?:and\s+)?(?:then\s+)?wait\s+(?:until|for)\s+(?P<condition>(?!(?:the\s+)?(?:timer|delay)\b)[^.,;]+?)"
    r"(?:\s*[.,;]\s*(?:and\s+)?(?:then\s+)?|\s+and\s+then\s+|\s+then\s+)(?!(?:when|if|once|after|as|while|until|press|and|then)\b)(?=\S)")
_OTHER_STATE = re.compile(
    r"\b(?P<verb>turn|switch)(?P<s>e?s)?\s+(?:(?P<first>on|off)\b|(?:(?!on\b|off\b|and\b|when\b|if\b)[\w-]+\s+){1,4}?(?P<last>on|off)\b)(?P<rest>[^.;]*?)\s+and\s+"
    r"(?P<then>then\s+)?(?:back\s+)?(?P<other>on|off)(?=\s+(?:again|after|when(?:ever)?|if|once|with|by|as\s+soon\s+as|\d)\b)")


_TIME = rf"(?:(?:{NUMBER}|half\s+an?|an?)[\s-]*{_UNIT})"
# "Hold Start for 2 seconds to start the pump": the button has to be held before anything happens.
_HOLD_TO = re.compile(
    rf"(?:(?<=^)|(?<=[.;,]\s))(?:press\s+and\s+)?(?:hold|keep)\s+(?P<what>(?:(?!\b(?:for|to|and|or|when|if|running|on)\b)[^.,;])+?)\s+(?:(?:down|pressed)\s+)?"
    rf"for\s+(?P<time>(?:at\s+least\s+)?{_TIME})\s+(?:in\s+order\s+)?to\s+(?=[a-z])")
# "Stop Motor 1 immediately and Motor 2 after 4 seconds": only Motor 2 has the delay.
_ONE_AT_ONCE = re.compile(
    rf"\b(?P<verb>(?:start|stop|open|close|activate|deactivate|extend|retract|(?:turn|switch)\s+(?:on|off)))\s+(?P<first>(?:(?!\b(?:and|when|if|after)\b)[^.,;])+?)\s+"
    rf"(?P<now>immediately|at\s+once|right\s+away|directly|instantly),?\s+and\s+(?P<other>(?!(?:start|stop|open|close|turn|switch|then|it)\b)"
    rf"(?:(?!\b(?:and|when|if|after)\b)[^.,;])+?\s+(?:after\s+(?:another\s+)?{_TIME}|{_TIME}\s+later)\b)")


# "Start Motor 1 and 5 seconds later Motor 2": the same command for Motor 2, and only that one has the delay.
_ONE_LATER = re.compile(
    rf"\b(?P<verb>(?:start|stop|open|close|activate|deactivate|extend|retract|(?:turn|switch)\s+(?:on|off)))\s+(?P<first>(?:(?!\b(?:and|when|if|after)\b)[^.,;])+?)"
    rf"(?P<joint>,?\s+and\s+(?:then\s+)?|,\s+then\s+)(?P<time>(?:after\s+(?:another\s+)?{_TIME}|{_TIME}\s+later)),?\s+"
    r"(?P<other>(?!(?:when|if|once|while|then|it|they|both)\b)(?:(?!(?:start|stop|run|open|close|turn|switch|activate|deactivate|extend|retract)(?:s|e?d)?\b"
    r"|(?:and|must|should|will|is|are|on|off|when|if|after)\b)[\w-]+\s*){1,4})(?=$|[.,;]|(?:and|when|if)\b)")


def say_commands_fully(text: str) -> str:
    """Before the text is cut into sentences: 'wait until C, then ...' is 'once C, ...', and 'switch the pump on and off again
    after 20 seconds' has two commands."""
    def until(m: re.Match) -> str:
        if find_durations(m.group("condition")) or not re.search(r"\b(?:is|are|has|have|gets|turns|goes|becomes)\b", m.group("condition")):
            return m.group()
        return ("" if m.group("before") is None else ". then ") + f"once {m.group('condition')}, "

    def other(m: re.Match) -> str:
        if m.group("other") == (m.group("first") or m.group("last")) or re.search(r"\b(?:turn|switch)(?:e?s)?\b", m.group("rest")):
            return m.group()
        return m.group()[:m.start("other") - m.start()].rsplit(" and ", 1)[0] + \
            f" and {m.group('then') or ''}{m.group('verb')}{m.group('s') or ''} it {m.group('other')}"

    def held(m: re.Match) -> str:
        return f"when {m.group('what')} is held for {m.group('time')}, "

    def each(m: re.Match) -> str:
        return f"{m.group('verb')} {m.group('first')} {m.group('now')} and {m.group('verb')} {m.group('other')}"

    text = re.sub(r"\bwithout\s+(?:(?:any|a|further|more|additional)\s+)*delays?\b", "immediately", text)
    text = _HOLD_TO.sub(held, text)
    text = _ONE_AT_ONCE.sub(each, text)
    text = _ONE_LATER.sub(r"\g<verb> \g<first>\g<joint>\g<time> \g<verb> \g<other>", text)
    return _OTHER_STATE.sub(other, _WAIT_UNTIL.sub(until, text))


def split_waits(sentence: str) -> list[str]:
    """'stop A and wait 2 seconds, then start B': the wait is a step of its own and does not delay the stop of A."""
    for d in find_durations(sentence):  # "stop A for 3 seconds and then start it again"
        stop = re.match(r"(?P<stop>(?:.*,\s*)?(?:stop|halt|(?:turn|switch|shut)\s+(?:off\s+[^,]+|[^,]+\s+off))\b[^,]*?)\s+for\s+$", sentence[:d.start])
        again = re.match(r"\s*,?\s*(?:and\s+)?(?P<again>then\s+(?=(?:[^.]*\s(?:again|back\s+on)|restart\b.*)\s*$).+)", sentence[d.end:])
        if stop and again:
            return [stop["stop"], f"wait {sentence[d.start:d.end]}", again["again"]]
    sentence = re.sub(rf"\bpauses?(?=\s+(?:for\s+)?{NUMBER}[\s-]*{_UNIT})", "wait", sentence)
    for m in _WAIT.finditer(sentence):
        d = next((d for d in find_durations(sentence) if re.fullmatch(r"wait(?:\s+for)?(?:\s+another)?\s+", sentence[m.end():d.start])), None)
        rest = sentence[d.end:] if d else ""
        if d and _COMMAND.search(sentence[:m.start()]) and re.match(r"\s*(?:$|(?:,\s*)?(?:and\s+)?then\b|before\b)", rest):
            if re.match(r"\s*before\b", rest):
                return [sentence[:m.start()], sentence[m.end():]]
            after = re.sub(r"^\s*,?\s*(?:and\s+)?", "", rest)
            return [sentence[:m.start()], sentence[m.end():d.end], *([after] if after else [])]
    return [sentence]


_TIMED_START = (r"(?:the\s+)?(?!(?:when|if|once|after|as|while|until)\b)[\w-]+(?:\s+[\w-]+){0,2}?\s+(?:starts|stops|runs|(?:turns|switches|comes|goes)\s+(?:on|off)|"
                r"opens|closes|extends|retracts|sounds)\s+(?:another\s+)?")


def split_schedule(sentence: str) -> list[str]:
    """'Motor 2 starts 2 seconds after Motor 1, and Motor 3 starts 2 seconds after Motor 2': one statement for each."""
    parts = re.split(rf"\s*(?:,\s*(?:and\s+)?|\band\s+)(?={_TIMED_START}{NUMBER})", sentence)
    timed = [re.match(rf"{_TIMED_START}(?=(?:{NUMBER}|half|an?)\b)", p) for p in parts]
    follows = [any(re.match(r"\s+after\b", p[d.end:]) for d in find_durations(p)) for p in parts]
    return parts if len(parts) > 1 and all(timed) and all(follows) else [sentence]


def begins_with_delay(sentence: str) -> bool:
    """'After 5 seconds, start A if S', '5 seconds later, start A': it does not say itself what the time counts from."""
    first = min(find_durations(sentence.lower()), key=lambda d: d.start, default=None)
    return bool(first) and bool(re.fullmatch(r"(?:(?:and|then|after|wait(?:\s+for)?|an?|another|further|delay\s+of)\s+)*", sentence[:first.start].lower())) \
        and not re.match(r"\s*(?:after|from|once)\b", sentence[first.end:].lower())


def is_wait(sentence: str) -> bool:
    """'Wait 5 seconds': a pause between two steps, without a word about what happens before or after it."""
    durations = find_durations(sentence)
    return len(durations) == 1 and bool(re.fullmatch(r"(?:then\s+)?wait(?:\s+for)?(?:\s+another)?\s*", sentence[:durations[0].start].lower())) \
        and not sentence[durations[0].end:].strip(" .")


def split_alternatives(sentence: str) -> list[str]:
    """'stop it after 30 seconds or when Stop is pressed' are two stops, and only one of them has a delay.

    Alternatives that share the delay stay together: '5 seconds after S1 or S2 is active'.
    """
    for d in find_durations(sentence):
        before, after = sentence[:d.start], sentence[d.end:]
        if re.search(r"\bfor(?:\s+another)?\s+$", before):
            continue  # a run time
        intro = re.search(r"\bafter\s+(?:another\s+)?$", before)
        at = intro.start() if intro else d.start
        # the delay first: "D [later] or when C", with the command in front of it or behind the comma
        later = re.match(rf"(?P<own>(?:\s+later|\s+of\s+[a-z]+)?(?:\s+after\s+(?:(?!\bor\b)[^,])+?)?)\s*,?\s+or\s+(?:else\s+)?(?P<other>{_CONDITION}[^,]*)", after)
        # the condition first: "when C or after D"
        earlier = re.search(rf"(?P<other>\b{_CONDITION}(?:(?!\b(?:when|if|once|after)\b)[^,])+?)\s*,?\s+or\s+(?:else\s+)?$", sentence[:at])
        if later:
            timed, other, tail = sentence[at:d.end] + later["own"], later["other"], after[later.end():]
            command = sentence[:at]
        elif earlier:
            own = re.match(r"(?:\s+later|\s+of\s+[a-z]+)?(?:\s+after\s+[^,]+)?", after).group()
            timed, other, tail, command = sentence[at:d.end] + own, earlier["other"], after[len(own):], sentence[:earlier.start()]
        else:
            continue
        if not command.strip(" ,") and tail.startswith(","):  # "After D or when C, stop it"
            command = tail.strip(" ,")
            return [f"{timed}, {command}", f"{other}, {command}"]
        last = [m for m in _COMMAND.finditer(command)]
        if last and not tail.strip():
            command_only = command[last[-1].end():]
            if not re.search(rf"\b(?:{_CONDITION}|until|unless|while|after)", command_only):
                return [command + timed, command_only + other]
    return [sentence]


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
