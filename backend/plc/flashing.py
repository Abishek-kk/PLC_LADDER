"""Lights that flash: 'flash the red light, 1 second on and 1 second off, while Motor 1 is running'.

When a light flashes is an ordinary command, so the rest of the engine reads 'turn on the red light while Motor 1 is running'. Here the
word is taken out of the sentence, and it is remembered how long the light is on and off each time. If that is not said, it is asked for:
a light that is on steadily means something else to the people at the machine.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

from .boolean_engine import flash_timers
from .dictionary import OUTPUT_LOOKUP
from .durations import find_durations
from .ir import TimerType
from .names import LAMP
from .parser import find_entities
from .program_ir import Flash, GivenAmount, ProgramIR, Timer

_FLASH = r"(?:flash(?:es|ed)?|blink(?:s|ed)?)"
_FLASHING = r"(?:flashing|blinking)"
_WORD = re.compile(rf"\b(?:{_FLASH}|{_FLASHING})\b")
_LIGHT = r"(?:light|lamp|led|indicator|beacon)"
# "Flash the lamp 5 seconds after ..." speaks of the lamp, not of Lamp 5.
_NUMBER = r"(?:\s+\d+(?![\d.]|\s*(?:ms|milliseconds?|s|secs?|seconds?|m|mins?|minutes?|h|hours?|times|x|hz|hertz)\b))?"
_MODAL = r"(?:(?:should|must|will|shall|has\s+to|have\s+to|needs?\s+to)\s+)"
_CONDITION = r"\b(?:when(?:ever)?|if|once|while|until|till|unless|after|as\s+(?:long|soon)\s+as)\s+(?:the\s+)?$"
# "a flashing red light" → "a red light flashing", but not "stop flashing the red light"
_ADJECTIVE = re.compile(rf"\b(?P<the>the|a|an|both|all)\s+(?:{_FLASHING}|flash|blink)\s+(?P<light>(?:(?!(?:the|a|an|and|or)\b)[a-z]+\s+){{0,3}}?{_LIGHT}s?\b{_NUMBER})")
_PER = r"\s+(?:per|a|an|each|every|in\s+(?:a|one|1))\s+(?P<unit>second|sec|minute|min)\b"
_TIMES = {"once": 1, "twice": 2, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "ten": 10}
_FREQUENCY = re.compile(rf"\b(?P<count>once|twice|(?:\d+(?:\.\d+)?|{'|'.join(_TIMES)})\s+times?){_PER}|\b(?P<every>once|twice)\s+every\s+"
                        rf"|\b(?P<hz>\d+(?:\.\d+)?|{'|'.join(_TIMES)})\s*(?:hz|hertz)\b")
_LEAD = r"(?:\s*[,(:]?\s*(?:\b(?:with|at|for|by|and|is|it|a|an|the|rate|frequency|speed|of|cycle|pattern|being|staying|each\s+time)\b\s*)*)"
_AND = r"\s*(?:,|/|\band\b|\bthen\b|\s)*\s*"
_ASK = "Say how long it is on and how long it is off each time, for example 'flash the {0}, 1 second on and 1 second off, when ...'."


@dataclass
class Flashes:
    """The sentences with 'turn on' instead of 'flash', and how each light flashes."""
    sentences: list[str]
    found: list[tuple[int, str, float, float, str, str]] = field(default_factory=list)  # (sentence, light, on, off, as it is said, assumption)
    problems: list[tuple[int, str]] = field(default_factory=list)


def move_adjectives(sentences: list[str]) -> list[str]:
    """'Turn on a flashing red light' → 'turn on a red light flashing': the word is no part of the light's name."""
    return [_ADJECTIVE.sub(r"\g<the> \g<light> flashing", s) for s in sentences]


def read_flashing(sentences: list[str]) -> Flashes:
    result = Flashes(list(sentences))
    asked: list[tuple[int, str, tuple[float, float, str, str] | None]] = []
    for i, sentence in enumerate(sentences):
        if not _WORD.search(sentence):
            continue
        rate, text = _rate(sentence)
        text, lights, problem = _plain(text)
        problem = problem or _unclear(sentence, text, lights)
        if problem:
            result.problems.append((i, problem))
            continue
        result.sentences[i] = text
        asked += [(i, light, rate) for light in lights]

    rates = {light: rate for _, light, rate in reversed(asked) if rate}
    for i, light, rate in asked:
        rate = rate or rates.get(light)
        word = "light" if light == LAMP else light.lower().replace("indicator_", "").replace("_", " ")
        if not rate:
            result.problems.append((i, f"It is not said how the {word} flashes. {_ASK.format(word)}"))
        elif rate[0] <= 0 or rate[1] <= 0:
            result.problems.append((i, f"The {word} cannot flash with a time of zero. {_ASK.format(word)}"))
        elif rates[light][:2] != rate[:2]:
            result.problems.append((i, f"The {word} is told to flash in two different ways ({rates[light][2]}; {rate[2]}). Say one of them."))
        else:
            result.found.append((i, light, *rate))
    return result


# ── Reading ──

def _rate(text: str) -> tuple[tuple[float, float, str, str] | None, str]:
    """(on, off, as it is said, assumption), and the sentence without it."""
    times = [replace(d, seconds=d.seconds or 0.0) for d in find_durations(text) if d.seconds is not None or d.given and not any(g.value for g in d.given)]
    for a, b in zip(times, times[1:]):
        between = text[a.end:b.start]
        for first, last in (("on", "off"), ("off", "on")):
            after = re.fullmatch(rf"\s+(?:long\s+)?{first}\b{_AND}(?:for\s+)?", between) and re.match(rf"\s+(?:long\s+)?{last}\b", text[b.end:])
            before = re.fullmatch(rf"{_AND}{last}\s+(?:for\s+)?", between) and re.search(rf"\b{first}\s+(?:for\s+)?$", text[:a.start])
            if after or before:
                start = before.start() if before else a.start
                end = b.end + (after.end() if after else 0)
                on, off = (a.seconds, b.seconds) if first == "on" else (b.seconds, a.seconds)
                return (on, off, _said(text, start, end), ""), _without(text, start, end)
    for d in times:
        same = re.match(r"\s+(?:each\s+)?on\s+and\s+off\b(?!\s+(?:for\s+)?\d)", text[d.end:])
        if same:
            end = d.end + same.end()
            return (d.seconds, d.seconds, _said(text, d.start, end), ""), _without(text, d.start, end)
    m = _FREQUENCY.search(text)
    if not m:
        return None, text
    count = (m.group("count") or m.group("every") or m.group("hz")).split()[0]
    number, unit, end = _TIMES.get(count) or float(count), 60 if (m.group("unit") or "").startswith("min") else 1, m.end()
    if m.group("every"):  # "once every 2 seconds"
        span = next((d for d in find_durations(text[m.end():]) if d.start == 0 and d.seconds), None)
        if not span:
            return None, text
        unit, end = span.seconds, m.end() + span.end
    period = unit / number if number else 0
    said = _said(text, m.start(), end)
    note = f"'{said}' was read as {period / 2:g} s on and {period / 2:g} s off." if period else ""
    return (period / 2, period / 2, said, note), _without(text, m.start(), end)


def _said(text: str, start: int, end: int) -> str:
    return text[start:end].strip(" ,()")


def _without(text: str, start: int, end: int) -> str:
    """The sentence without the times, and without the words and the brackets that only lead to them."""
    before = re.sub(rf"{_LEAD}$", "", text[:start])
    after = re.sub(r"^\s*\)", "", text[end:])
    joint = "" if not after.strip() or after.lstrip().startswith((",", ".")) else " "
    return re.sub(r"\s+", " ", f"{before}{joint}{after.lstrip() if joint else after}").strip(" ,")


def _plain(text: str) -> tuple[str, list[str], str]:
    """The sentence with 'turn on' and 'turn off' in place of the flashing, the lights that flash, and what could not be read."""
    lights: list[str] = []
    light = (rf"(?:(?:the|a|an|both|all)\s+)?(?:indicator\s+)?{_LIGHT}s?{_NUMBER}"
             rf"(?:(?:\s*,\s*(?:and\s+)?|\s+and\s+)(?:the\s+)?(?:indicator\s+)?{_LIGHT}s?{_NUMBER})*")

    def flashes(words: str) -> None:
        lights.extend(e.canonical for e in find_entities(words, OUTPUT_LOOKUP) if e.canonical.startswith(LAMP))

    def apply(pattern: str, replacement: str, stops: bool = False) -> None:
        nonlocal text

        def each(m: re.Match) -> str:
            if not stops and "subject" in m.re.groupindex and re.search(_CONDITION, m.string[:m.start()]):
                return f"{m.group('light')} is on"  # "when the red light flashes": it says when, not what the light does
            if not stops:
                flashes(m.group("light"))
            return m.expand(replacement)
        text = re.sub(pattern, each, text)

    said = text

    # "stop flashing the light", "the light stops flashing"
    apply(rf"\bstop(?P<s>s|ping)?\s+(?:the\s+)?{_FLASHING}\s+(?:of\s+)?(?P<light>{light})", r"turn off \g<light>", True)
    apply(rf"\bstop(?:s|ping)?\s+(?P<light>{light})\s+(?:from\s+)?{_FLASHING}\b", r"turn off \g<light>", True)
    apply(rf"\b(?P<light>{light})\s+(?P<modal>{_MODAL})?stops?\s+{_FLASHING}\b", r"\g<light> turns off", True)
    # "flash the light", "start flashing the light", "make the light flash", "keep the light flashing"
    apply(rf"\b(?:(?:start|begin)(?:s|ning|ing)?\s+(?:to\s+)?)?(?:flash|blink|{_FLASHING})\s+(?P<light>{light})(?:\s+on\s+and\s+off\b)?", r"turn on \g<light>")
    apply(rf"\b(?:make|let|have|cause)s?\s+(?P<light>{light})\s+(?:to\s+)?(?:flash|blink)\b", r"turn on \g<light>")
    apply(rf"\b(?P<keep>keep|leave)\s+(?P<light>{light})\s+{_FLASHING}\b", r"keep \g<light> on")
    apply(rf"\b(?P<verb>(?:turn|switch)\s+on|activate|start|energize)\s+(?P<light>{light})\s+(?:and\s+(?:let\s+it\s+)?)?(?:{_FLASHING}|flash|blink)\b(?!\s+it\b)", r"turn on \g<light>")
    apply(rf"\b(?P<verb>turn|switch)\s+(?P<light>{light})\s+on\s+{_FLASHING}\b", r"turn on \g<light>")
    # "the light flashes", "the light must start flashing"
    apply(rf"\b(?P<subject>(?P<light>{light})\s+(?P<modal>{_MODAL})(?:be\s+|(?:start|begin)\s+)?(?:to\s+)?(?:flash|blink|{_FLASHING}))\b", r"\g<light> \g<modal>turn on")
    apply(rf"\b(?P<subject>(?P<light>{light})\s+(?:(?:is|are|starts?|begins?|keeps?)\s+)?(?:to\s+)?(?:{_FLASH}|{_FLASHING}))\b", r"\g<light> turns on")
    if left := _WORD.search(text):
        what = re.search(rf"[^,.]*\b{left.group()}\b[^,.]*", text).group().strip()
        return said, [], (f"It is not clear what flashes in '{what}'. Only a light can flash. Say it like this: 'flash the red light, 1 second on and "
                          "1 second off, when ...'.")
    return text, list(dict.fromkeys(lights)), ""


def _unclear(sentence: str, text: str, lights: list[str]) -> str:
    times = re.search(r"\b(?:\d+|once|twice|two|three|four|five|six|ten)\s+times\b|\btwice\b", text)
    if lights and times:
        return f"'{times.group()}': a light can flash as long as a condition lasts or for some time, but the flashes are not counted. Say for how long it flashes."
    word = re.search(r"\b(?:slowly|quickly|fast|rapidly|slow)\b", text)
    if lights and word:
        return f"'{word.group()}' does not say how fast. {_ASK.format('light')}"
    turns = re.search(r"\b(?:alternat\w+|in\s+turns?|by\s+turns|one\s+after\s+the\s+other|out\s+of\s+phase|in\s+sequence)\b", sentence)
    if lights and turns:
        return (f"'{turns.group()}' cannot be built: every light flashes on its own, beginning with a whole flash. Lights that take turns can be given as "
                "steps instead: 'turn on the red light for 1 second, then turn it off and turn on the green light for 1 second. Repeat the cycle.'")
    every = re.search(rf"\b(?:every|each)\s+(?:\w+\s+)?(?:seconds?|minutes?)\b|\bintervals?\b|\bperiod\b", text)
    if lights and every:
        return f"'{every.group()}' does not say how long the light is on and how long it is off. {_ASK.format('light')}"
    if lights and re.search(r"\b(?:steady|steadily|continuously\s+on|solid)\b", sentence):
        return "One light cannot be told to flash and to be on steadily in the same sentence. Use one light for each."
    return ""


def flashes_of(ir: ProgramIR, found: list[tuple[str, str, float, float, str, str]]) -> list[Flash]:
    """How the lights of the program flash, from (statement, light, on, off, as it is said, assumption)."""
    lights = dict.fromkeys(light for _, light, *_ in found if ir.device(light))
    result = []
    for light in lights:
        same = [x for x in found if x[1] == light]
        _, _, on, off, said, note = next((x for x in same if x[4]), same[0])
        on_id, off_id = flash_timers(light)
        result.append(Flash(device=light, statements=list(dict.fromkeys(x[0] for x in same)), note=note, **{
            which: Timer(id=name, type=TimerType.TON, preset=seconds, given=[GivenAmount(value=seconds, unit="s")], text=said)
            for which, name, seconds in (("on", on_id, on), ("off", off_id, off))}))
    return result
