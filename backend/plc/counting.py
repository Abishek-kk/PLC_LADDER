"""Reads what an instruction says about counting.

Two things have to be told apart: what is counted ('Count every product detected by Sensor 1', 'decrease
the count each time ...') and what happens at a certain count ('after 10 products', 'when the count reaches
zero'). Numbers that are missing, vague or impossible are reported, never replaced by a guess.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Iterable

from .durations import NUMBER, number_value

MAX_COUNT = 32767  # PV and CV of the standard counters are INT

INPUT = "\x01+"  # every input device of the sentence, see `mask`
_THE = r"(?:(?:the|a|an)\s+)?"
_NUMBER = rf"(?:(?P<minus>-|minus\s+|negative\s+)\s*)?(?P<number>{NUMBER}|a\s+dozen|none)"
_VAGUE = (r"(?P<vague>(?:(?:a\s+)?(?:few|couple(?:\s+of)?|certain\s+number\s+of|handful\s+of|lot\s+of)|a\s+number\s+of|several|some|many|enough|"
          r"the\s+required\s+(?:number|amount)\s+of|x|n)\b)")
_AMOUNT = (r"(?<![a-z0-9])(?:(?P<limit>at\s+least|not\s+less\s+than|more\s+than|over|exactly|fewer\s+than|less\s+than|at\s+most|no\s+more\s+than|up\s+to|"
           rf"about|every|each)\s+)?(?:a\s+total\s+of\s+)?(?:(?P<another>another|the\s+next)\s+)?(?:{_NUMBER}|{_VAGUE})\s*(?:(?P<more>more|additional|further)\s+)?")
# Not something that can be counted: units of time and measurement, and words of the grammar.
_NOT_COUNTED = (
    r"(?!(?:milli[\s-]?seconds?|seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?|months?|years?|times|degrees?|percent|bars?|volts?|"
    r"amps?|met(?:er|re)s?|lit(?:er|re)s?|rpm|psi|kelvin|celsius|is|has|was|does|this|its|starts?|stops?|motors?|pumps?|fans?|sensors?|switches|buttons?|"
    r"conveyors?|cylinders?|valves?|lamps?|lights?|alarms?|heaters?|devices?|outputs?|inputs?|steps?|cycles?|others?|of|or|and|to|after|before|when|"
    r"whenever|each|every|for|with|using|by|at|from|per|while|during|once|until|unless|if|then|down|up|any|again|back|"
    r"[a-z]*ness)\b)")
# What has been done to the counted thing: in "each filled bottle" the bottle is counted.
_DONE = r"filled|packed|packaged|sealed|capped|closed|labell?ed|printed|completed|processed|produced|welded|drilled|painted|inspected|checked"
_DONE = rf"(?:{_DONE})(?:\s+and\s+(?:{_DONE}))?"
_NOUN = rf"(?:(?:detected|counted|good|full|finished|new|complete|whole|single|{_DONE})\s+)?{_NOT_COUNTED}(?P<noun>[a-z]{{2,}}(?:e?s|people)|(?:product|part|piece|item|object|box|bottle|unit|detection|activation|signal|pulse))"
_ANY_NOUN = rf"(?:(?:detected|counted|passing|good|full|finished|new|{_DONE})\s+)?{_NOT_COUNTED}(?P<noun>[a-z]{{3,}})"
_SEEN = (r"(?:detected|counted|seen|sensed|registered|recorded|passed|processed|produced|made|filled|packed|gone|arrived|been|pass(?:es)?|"
         r"go|arrive)")
_AUX = r"(?:(?:have|has|had|are|were|is|was|been)\s+)*"
_VIA = rf"(?:(?:by|with|at|using|through|past|via|from|of|on|in\s+front\s+of)\s+)?(?:the\s+)?(?P<input>{INPUT})"
_COUNT_NOUN = r"(?:(?P<owner>[a-z]+)\s+)?(?:count(?:er)?|counting|countdown)(?:\s+(?:value|reading))?"

_CONDITIONS = tuple(re.compile(p) for p in (
    # Sensor 1 has detected 10 products
    rf"(?P<input>{INPUT})\s+(?:(?:has|have|had)\s+)?(?:detected|detects?|counted|counts?|seen|sees|sensed|senses|registered|registers|recorded|records)"
    rf"\s+{_AMOUNT}{_NOUN}\b(?:\s+(?:in\s+total|altogether))?",
    # Start is pressed three times, Sensor 1 has been activated 5 times, Sensor 1 detects a part 3 times
    rf"(?P<input>{INPUT})(?P<event>(?:\s+(?!(?:when|if|and|or|then|after|once|until|start|stop|turn|for)\b)[a-z]+){{0,5}}?)\s+"
    rf"(?:{_AMOUNT}times|(?P<twice>twice|thrice))\b",
    # the count reaches 10, the product counter is at zero, the number of boxes is 5
    rf"{_THE}(?:{_COUNT_NOUN}|number\s+of\s+(?:{_THE}(?P<owner2>[a-z]+)))(?:\s+(?:of|from|for|at)\s+{_THE}(?:(?P<input>{INPUT})|(?P<owner3>[a-z]+)))?\s+"
    r"(?:has\s+)?(?:reach(?:es|ed)?|is\s+equal\s+to|is\s+at|is|equals|hits|gets?\s+to|gets|goes\s+(?:down\s+|up\s+)?to|becomes|drops\s+to|falls\s+to|"
    rf"shows|reads|has\s+counted(?:\s+(?:up\s+)?to)?|=)\s+(?:(?P<limit>at\s+least|more\s+than|over|exactly|fewer\s+than|less\s+than|below|above|at\s+most)\s+)?{_NUMBER}(?:\s+{_NOUN})?\b",
    # 10 products have been counted by Sensor 1, 3 detections of Sensor 1, 10 products
    rf"{_AMOUNT}{_NOUN}\b(?:\s+{_AUX}{_SEEN}\b)*(?:\s+{_VIA})?",
    # a count of 10 is reached, at a count of 10
    rf"{_THE}count\s+(?:of\s+)?{_NUMBER}(?:\s+{_NOUN})?\b(?:\s+(?:is|has\s+been|was)\s+reached)?",
    # the counter is finished, the target count is reached
    rf"{_THE}(?:{_COUNT_NOUN}|(?:target|preset|set|required|desired)\s+(?:count|value|number|quantity)(?:\s+of\s+[a-z]+)?)\s+(?:is|has)\s+(?:been\s+)?"
    r"(?P<done>reached|complete|completed|finished|done|over|full|elapsed|expired|counted\s+down)\b",
    # none are left, there are no products left
    r"(?:there\s+(?:is|are)\s+)?(?P<empty>(?:none|nothing|no\s+(?:more\s+)?[a-z]+)\s+(?:(?:is|are)\s+)?(?:left|remaining|remain|remains))\b",
))

_VERB_START = r"(?:^|(?<=[,.;:(])\s*|(?<=\band)\s+|(?<=\bthen)\s+|(?<=\bto)\s+|(?<=\balso)\s+|(?<=\bmust)\s+|(?<=\bshould)\s+|(?<=\bshall)\s+|(?<=\bwill)\s+)"
_ITS_COUNT = rf"(?:(?:{_THE}(?:[a-z]+\s+)?count(?:er)?(?:\s+value)?|it)\b(?:\s+by\s+(?:one|1)\b)?|(?:by\s+)?(?:one|1)\b(?:\s+(?:from|to)\s+(?:{_THE}(?:[a-z]+\s+)?(?:count(?:er)?|total)|it)\b)?)"
_COUNTING = re.compile(
    rf"(?P<down>{_VERB_START}count\s+(?:it\s+)?down\b|\bcount(?:s|ing)\s+down\b|\bdecrement(?:s|ing)?\b(?:\s+{_ITS_COUNT})?"
    rf"|\b(?:decreas(?:e|es|ing)|subtract(?:s|ing)?|reduc(?:e|es|ing)|lower(?:s|ing)?)\s+{_ITS_COUNT}"
    r"|\b(?:is|are|gets?)\s+(?:decremented|decreased|reduced|lowered)\b(?:\s+by\s+(?:one|1)\b)?"
    r"|\bcount(?:er)?\s+(?:goes\s+down|decreases|falls|drops)\b(?:\s+by\s+(?:one|1)\b)?)"
    rf"|(?P<up>{_VERB_START}(?:keep|take|maintain)\s+(?:a\s+|the\s+)?(?:count|tally)\s+of\b|{_VERB_START}count\s+up\b(?!\s+timer)|\bcount(?:s|ing)\s+up\b|{_VERB_START}(?:count|tally)\b(?!\s+(?:is|has|was|of|reaches|reached|value)\b)"
    rf"|(?:(?<=\x01\s)|(?<=\bcounter\s)|(?<=\bthat\s)|(?<=\bwhich\s)|(?<=\bis\sused\sto\s))counts?\b|(?<=\bfor\s)counting\b"
    rf"|\bincrement(?:s|ing)?\b(?:\s+{_ITS_COUNT})?|\b(?:increas(?:e|es|ing)|rais(?:e|es|ing)|add(?:s|ing)?)\s+{_ITS_COUNT}"
    r"|\b(?:is|are|gets?)\s+(?:counted|incremented|increased|raised)\b(?:\s+by\s+(?:one|1)\b)?"
    r"|\bcount(?:er)?\s+(?:goes\s+up|increases|rises)\b(?:\s+by\s+(?:one|1)\b)?)")
_AFTER_VERB = re.compile(
    rf"\s+(?:from\s+(?P<first>\d+|zero|one)\s+(?=(?:up\s+)?to\s+(?!zero\b|0\b)))?(?:(?P<way>from|up\s+to|to)\s+)?(?:(?P<limit>at\s+least|exactly|about|up\s+to)\s+)?(?:{_NUMBER}|{_VAGUE})(?P<to_zero>\s+(?:down\s+)?(?:to|until)\s+(?:zero|0))?(?:\s+{_ANY_NOUN})?\b")
_WHAT = re.compile(rf"\s+(?:(?:for|every|each|all|any|the|a|an|one|single|number\s+of|total|how\s+many|detected|passing|counted)\s+)*{_ANY_NOUN}\b")
_SUBJECT = re.compile(rf"(?:^|\s)(?:(?:the|all|every|each|detected|passing)\s+)*{_ANY_NOUN}\s*$")
_BEGIN = re.compile(rf"\b(?:start|begin|continue)(?:s|ning|ing)?\s+(?:to\s+count|counting)\b|\b(?:stop|pause|suspend|hold)(?:s|ping|ing)?\s+(?:the\s+)?(?:count(?:ing|er)?)\b")

# The value a counter begins with: 'start with a count of 10', 'set the counter to 10'.
_FIRST_VALUE = re.compile(
    rf"\b(?:(?P<set>(?:pre)?sets?|(?:pre)?setting|loads?|loading|initiali[sz]es?|initiali[sz]ing|reloads?|resets?)\s+{_THE}{_COUNT_NOUN}\s+(?:back\s+)?(?:to|with|at)"
    rf"|(?:start|begin)(?:s|ning|ing)?\s+(?:{_THE}(?:count(?:er|ing)?|countdown)\s+)?(?:with|at|from)"
    rf"|(?:initial|starting|start|preset)\s+(?:count|value)\s*(?:is|of|=|:)|(?:is\s+|gets\s+)?(?P<is_set>(?:pre)?set|loaded|initiali[sz]ed|reset)\s+(?:back\s+)?(?:to|with|at))"
    rf"\s+(?:{_THE}(?:count|value|total|stock|preset)\s+of\s+)?(?:{_NUMBER})(?:\s+{_ANY_NOUN})?\b(?!\s*(?:\.\d|{'milli|sec|min|hour|ms|s'})\b)")
_ABOUT_COUNT = re.compile(r"\bcount|\bdecreas|\bsubtract|\bdecrement|\bincrement|\bincreas|\breduc")

_GENERIC = {"product", "part", "piece", "item", "object", "unit", "count", "good", "thing", "time", "detection", "activation", "pulse", "signal", "event",
            "workpiece", "component", ""}


_ORDINAL_WORDS = {
    **{w: i for i, w in enumerate("second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth fourteenth fifteenth "
                                  "sixteenth seventeenth eighteenth nineteenth twentieth".split(), 2)},
    "thirtieth": 30, "fortieth": 40, "fiftieth": 50, "hundredth": 100}
_ORDINAL = r"(?P<ordinal>\d+(?:st|nd|rd|th)|" + "|".join(sorted(_ORDINAL_WORDS, key=len, reverse=True)) + ")"
_COUNTED_ONE = r"(?P<one>product|part|piece|item|object|box|bottle|unit|detection|activation|signal|pulse|press|workpiece|component|{0})"
_REACHES = r"(?:is\s+at|is|equals|hits|gets\s+to|gets|comes\s+to|reach(?:es|ed)?|has\s+reached)"


def plain_counting(text: str) -> str:
    """Says counting in the words that the patterns above read, before the text is cut into sentences.

    'With the 5th part' is 'after 5 parts', 'for the third time' is '3 times', 'at zero' is 'when the count reaches zero'.
    """
    def number(m: re.Match) -> int:
        words = m.group("ordinal")
        return int(words[:-2]) if words[0].isdigit() else _ORDINAL_WORDS[words]

    def parts(m: re.Match) -> str:
        noun = m.group("one")
        many = noun + ("es" if re.search(r"(?:x|ch|sh|ss)$", noun) else "s")
        intro = m.group("intro") or ""
        return ("after " if re.match(r"(?:on|with|at|upon)\b", intro) else intro) + f"{m.group('every') or ''}{number(m)} {many}"

    text = re.sub(rf"\b(?:for\s+)?the\s+{_ORDINAL}\s+time\b(?!\s+(?:that\s+)?(?!when\b|if\b|then\b)[a-z])", lambda m: f"{number(m)} times", text)
    text = re.sub(rf"(?:\bwhen\s+)?\bthe\s+{_ORDINAL}\s+time\s+(?:that\s+)?(?P<event>[^,.;]+)", lambda m: f"when {m.group('event')} {number(m)} times", text)
    counted = {singular(c.group("noun")) for c in re.finditer(rf"\bcount\w*\s+(?:(?:the|every|each|all)\s+)*{_ANY_NOUN}\b", text)} - {""}
    one = _COUNTED_ONE.format("|".join(map(re.escape, sorted(counted))) or "product")
    text = re.sub(rf"(?P<intro>\b(?:on|with|at|upon|after|when|once|until|if|as\s+soon\s+as)\s+)?(?:\bthe\s+|(?P<every>\bevery\s+)){_ORDINAL}\s+{one}\b", parts, text)
    # "the counter starts at 3 and goes down by one whenever ..." is one command to count
    text = re.sub(rf"\b(?:the\s+)?count(?:er)?\s+(?:starts|begins)\s+(?:at|with|from)\s+(?P<n>{NUMBER})\s+and\s+(?:is\s+)?"
                  r"(?:goes\s+down|counts\s+down|decreas(?:es|ed)|decrement(?:s|ed)|reduced)(?:\s+by\s+(?:one|1))?\b", r"count down from \g<n>", text)
    text = re.sub(r"\bloads(?=\s+(?:the|its)\s+count(?:er)?\b(?!\s+(?:with|to|at)\b))", "reloads", text)
    if mentions_counting(text):
        end = r"(?=\s*(?:[,.;]|$|(?:then|stop|start|turn|switch|activate|sound|open|close)\b))"
        bare = rf"(?P<n>{NUMBER}){end}"
        text = re.sub(rf"(^|[.;,]\s*)at\s+{bare}", r"\1when the count reaches \g<n>", text)
        text = re.sub(r"(?<!\bcount )(?<!\bcounter )(?<!\bcounting )\b(on|off|starts?|stops?|opens?|closes?|sounds?)\s+at\s+(zero|0)(?=\s*(?:[.;,]|$))", r"\1 when the count reaches \2", text)
        text = re.sub(rf"\b(when|once|if|after|until|as\s+soon\s+as)\s+(?:it|this|that)\s+{_REACHES}\s+{bare}", r"\1 the count reaches \g<n>", text)
        # "count parts at Sensor 1 downwards from 10"
        text = re.sub(rf"\bcount\b(?P<what>(?:(?!\b(?:up|down)(?:wards?)?\b)[^.,;])*?)\s+(?P<way>up|down)wards?\b(?P<from>\s+from\s+{NUMBER}\b)?"
                      r"(?![^.,;]*\b(?:up|down)(?:wards?)?\b)", lambda m: f"count {m.group('way')}{m.group('from') or ''}{m.group('what')}", text)
    return text


@dataclass(frozen=True)
class Count:
    """'10 products': the state of a counter that a condition waits for."""
    number: int | None      # None: the number the counter was given elsewhere
    noun: str = ""
    zero: bool = False      # "reaches zero": the end of a count-down
    more: bool = False      # "another 5 products": counted from the previous step
    own: bool = False       # "Start is pressed 3 times": says by itself what is counted


@dataclass(frozen=True)
class CountPhrase:
    start: int
    end: int
    count: Count
    input: tuple[int, int] | None = None  # where the counted input stands
    off: bool = False                     # "turns off 3 times"
    problem: str = ""


@dataclass(frozen=True)
class Counting:
    """'Count every product', up or down. What is counted follows from the conditions of the sentence."""
    start: int
    end: int
    down: bool
    number: int | None = None
    noun: str = ""
    problem: str = ""


@dataclass(frozen=True)
class FirstValue:
    start: int
    end: int
    number: int
    is_command: bool    # "set the counter to 10 when Reset is pressed", not "start with a count of 10"
    is_target: bool = False  # "the preset value is 10": for counting up this is where it ends
    noun: str = ""


Spans = Iterable[tuple[int, int]]


def mask(text: str, inputs: Spans, outputs: Spans = ()) -> str:
    """The text with every device replaced by a run of one character, so that all positions stay the same.

    "Motor 1 runs" is then no longer a number with something to count behind it.
    """
    for sign, spans in (("\x01", inputs), ("\x02", outputs)):
        for start, end in spans:
            text = text[:start] + sign * (end - start) + text[end:]
    return text


def singular(noun: str) -> str:
    noun = noun or ""
    if noun.endswith("ies"):
        return noun[:-3] + "y"
    if re.search(r"(?:x|ch|sh|ss)es$", noun):
        return noun[:-2]
    return "person" if noun == "people" else noun[:-1] if noun.endswith("s") and not noun.endswith("ss") else noun


def plural(noun: str) -> str:
    return noun + ("es" if noun.endswith(("x", "ch", "sh", "s")) else "s")


def same_noun(a: str, b: str) -> bool:
    """'part' and 'piece' can be the same thing; 'bottle' and 'box' cannot."""
    return a == b or a in _GENERIC or b in _GENERIC


def _read_number(m: re.Match) -> tuple[int | None, str]:
    """The number of a match and what is wrong with it."""
    words = m.group("number")
    if words is None:
        return None, ""
    if words == "none":
        return 0, ""
    value = number_value(re.sub(r"^a\s+dozen$", "twelve", words))
    shown = f"{m.group('minus') or ''}{words}".strip()
    if m.group("minus") and value:
        return None, f"A count of '{shown}' is negative. A counter can only count to a number greater than zero."
    if value.denominator != 1:
        return None, f"'{shown}' is no whole number, so it cannot be counted."
    if value > MAX_COUNT:
        return None, f"A count of {shown} is too large: a PLC counter holds at most {MAX_COUNT}."
    return int(value), ""


def _limited(number: int | None, limit: str | None, phrase: str) -> tuple[int | None, str]:
    limit = re.sub(r"\s+", " ", limit or "")
    if limit in ("", "at least", "not less than", "about") or number is None and limit not in ("every", "each"):
        return number, ""
    if limit in ("more than", "over", "above"):
        return number + 1, ""
    if limit in ("every", "each"):
        return None, (f"'{phrase}' would need a counter that starts again by itself each time. Describe one round, and say what "
                      "resets the counter.")
    return None, f"'{phrase}' is not a count to wait for: a counter only reports that a number has been reached."


def _group(m: re.Match, *names: str) -> str:
    return next((m.group(n) for n in names if n in m.re.groupindex and m.group(n)), "") or ""


def find_counts(text: str, inputs: Spans, outputs: Spans = ()) -> list[CountPhrase]:
    """Every condition that waits for a count. `inputs` and `outputs` are the places of the devices."""
    masked = mask(text, inputs, outputs)
    taken = [(d.start, d.end) for d in [*find_counting(text, inputs, outputs), *find_first_values(text, inputs, outputs)]]
    found: list[CountPhrase] = []
    for i, pattern in enumerate(_CONDITIONS):
        for m in pattern.finditer(masked):
            if any(s < m.end() and m.start() < e for s, e in taken):
                continue
            phrase = _phrase(text, m, i)
            if phrase:
                if not phrase.problem and phrase.count.number not in (None, 1) and re.search(r"\b(?:each|every)\s+time\s+(?:that\s+)?(?:the\s+)?$", text[:phrase.start]):
                    phrase = replace(phrase, problem=_limited(None, "every", f"each time {text[phrase.start:phrase.end]}")[1])
                found.append(phrase)
                taken.append((phrase.start, phrase.end))
    return sorted(found, key=lambda p: p.start)


def _phrase(text: str, m: re.Match, kind: int) -> CountPhrase | None:
    words = text[m.start():m.end()]
    noun = singular(_group(m, "noun", "owner", "owner2", "owner3"))
    noun = "" if noun in ("the", "a", "an", "product count", "up", "down", "target") else noun
    if _group(m, "vague"):
        return CountPhrase(m.start(), m.end(), Count(None, noun), problem=f"'{words}' gives no number. Say exactly how many, e.g. '10 products'.")
    number, problem = 0 if _group(m, "empty") else None, ""
    if "number" in m.re.groupindex and m.group("number"):
        number, problem = _read_number(m)
        if not problem:
            number, problem = _limited(number, _group(m, "limit"), words)
    elif _group(m, "twice"):
        number = 2 if m.group("twice") == "twice" else 3
    elif kind == 1:
        return None
    if number == 0 and kind in (0, 1, 3) and not problem:
        problem = f"'{words}' is nothing to wait for. A counter needs a number greater than zero."
    where = m.span("input") if "input" in m.re.groupindex and m.group("input") else None
    event = _group(m, "event")
    return CountPhrase(
        m.start(), m.end(),
        Count(number or None, noun, zero=number == 0 and not problem, more=bool(_group(m, "another", "more")), own=bool(where)),
        where, bool(re.search(r"\b(?:off|inactive|released|deactivated|clears?|cleared)\b", event)), problem)


UP_AND_DOWN = "Counting up and down with the same counter needs an up/down counter (CTUD), which is not generated yet."
_OTHER_WAY = re.compile(r"\b(up|down)(?:wards?\b|\s+(?=(?:with|by|at|using|when(?:ever)?|on|if|each|every|for)\b))")


def cannot_begin(at: int) -> str:
    return (f"Counting up always begins at zero: the CTU of the standard cannot begin at {at}. Give the number that is still to be "
            "counted, or count down to zero.")


def find_counting(text: str, inputs: Spans, outputs: Spans = ()) -> list[Counting]:
    """Every place that says that something is counted."""
    masked = mask(text, inputs, outputs)
    found = []
    for m in _COUNTING.finditer(masked):
        start = m.start() + len(m.group()) - len(m.group().lstrip())
        if re.search(rf"{INPUT}\s+(?:(?:has|have)\s+)?$", masked[:start]) and re.match(rf"\s*{_AMOUNT}{_NOUN}", masked[m.end():]) \
                and re.search(r"\b(?:when(?:ever)?|if|once|after|until|as\s+soon\s+as)\s+(?:the\s+)?$", masked[:masked.rfind("\x01", 0, start) + 1].rstrip("\x01")):
            continue  # "when Sensor 1 counts 10 products": a condition
        if re.search(rf"\b{_AMOUNT}{_NOUN}\s+$", masked[:start]):
            continue  # "after 10 products are counted": a condition too
        end, number, problem, noun, down = m.end(), None, "", "", bool(m.group("down"))
        rest = _AFTER_VERB.match(masked, m.end())
        if rest:
            words = text[start:rest.end()]
            noun = _group(rest, "noun")
            end = rest.end()
            if rest.group("vague"):
                problem = f"'{words}' gives no number. Say exactly how many, e.g. 'Count 10 products'."
            else:
                number, problem = _read_number(rest)
                down = down or rest.group("way") == "from" and bool(rest.group("to_zero"))  # "count from 10 to 0"
                first = int(number_value(rest.group("first"))) if rest.group("first") else None
                if problem:
                    pass
                elif down and first is not None:
                    number, problem = None, f"'{words}' is not possible: a down counter only reports that it has reached zero."
                elif not down and first is not None and first > 1:  # "from 1 to 10" are ten
                    number, problem = None, cannot_begin(first)
                elif not down and rest.group("way") == "from":
                    number, problem = None, cannot_begin(number) if number else ""
                elif number == 0:
                    number, problem = None, f"'{words}' counts nothing. A counter needs a number greater than zero."
        elif what := _WHAT.match(masked, m.end()):
            noun, end = what.group("noun"), what.end()
        elif subject := _SUBJECT.search(masked[:start]):
            noun = subject.group("noun")
        noun = singular(noun)
        next_one = _COUNTING.search(masked, end)
        ways = set(_OTHER_WAY.findall(masked[start:next_one.start() if next_one else len(masked)])) | ({"down"} if down else set())
        if ways == {"up", "down"}:  # "count up with Sensor 1 and down with Sensor 2"
            problem = problem or UP_AND_DOWN
        found.append(Counting(start, end, down, number, "" if noun in ("time", "counter", "count", "one", "the") else noun, problem))
    return found


def find_first_values(text: str, inputs: Spans, outputs: Spans = ()) -> list[FirstValue]:
    if not _ABOUT_COUNT.search(text):
        return []
    found = []
    for m in _FIRST_VALUE.finditer(mask(text, inputs, outputs)):
        number, problem = _read_number(m)
        if not problem:
            found.append(FirstValue(m.start(), m.end(), number, bool(m.group("set") or m.group("is_set")),
                                    m.group().startswith("preset"), singular(_group(m, "noun", "owner"))))
    return found


def starts_or_stops_counting(text: str) -> str:
    """'start counting when ...': whether counting goes on or not would be a state of its own."""
    m = _BEGIN.search(text)
    return m.group() if m else ""


def mentions_counting(text: str) -> bool:
    return bool(_ABOUT_COUNT.search(text))
