"""Tells lights apart by their number ('Lamp 1'), their colour ('the red light') and their name ('the batch complete light').

All of them are one kind of device for the grammar. So a program with several lights is read with a number for each of them, and
the numbers are replaced by the names as soon as the intermediate representation is built. A program that speaks of a single
light needs nothing of this: its light is INDICATOR_LAMP, whatever it is called.

Lights that cannot be told apart ('a light ... another light') are reported. Taking them for one lamp would draw a wrong ladder.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from .dictionary import ACTIONS_START, ACTIONS_STOP, OUTPUT_LOOKUP
from .parser import find_entities
from .program_ir import ProgramIR, Unresolved

LAMP = "INDICATOR_LAMP"
_SUFFIX = "_LIGHT"
_COLOURS = ("red", "green", "yellow", "amber", "orange", "blue", "white")
_LIKE_YELLOW = {"yellow", "amber", "orange"}
_KIND = r"(?:light|lamp|led|indicator)"
_KIND_WORDS = {"light", "lamp", "led", "indicator", "signal", "pilot"}  # "the pilot light" is only another word for a lamp
_COUNTS = ("two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")
_ORDINALS = {w: i for i, w in enumerate("first second third fourth fifth sixth seventh eighth ninth tenth".split(), 1)}
_OTHERS = {"another", "other", "different"}
_ONE_OF_THEM = {"a", "an", "one"}
_DETERMINERS = {"the", "this", "that", "these", "those", "its", "their", "both", "all", "each", "every", "any", "no", "either", "neither",
                *_ONE_OF_THEM, *_OTHERS, *_COUNTS, *_ORDINALS}
_FILLERS = {"same", "corresponding", "respective", "button"}  # "the start button light" is "the start light"
_VERBS = {p.split()[0] for p in ACTIONS_START + ACTIONS_STOP} | {"open", "close", "press", "push", "release", "keep", "set", "clear", "put", "make",
                                                                 "show", "flash", "pulse", "sound", "detect", "hold", "leave", "wait", "count"}
# No name goes on over one of these words. The words of `_STATES` can be part of a name, but only after "the": "the motor running light".
_ENDS_NAME = {"and", "or", "nor", "but", "then", "also", "when", "whenever", "if", "once", "until", "till", "unless", "while", "after", "before", "as",
              "is", "are", "was", "be", "been", "being", "has", "have", "not", "to", "for", "of", "from", "with", "by", "in", "at", "into", "so", "it",
              "them", "they", "which", "who", "must", "should", "will", "would", "can", "cannot", "may", "shall", "do", "does", "only", "goes", "comes",
              "gets", "becomes", "stays", "remains", "sees", "reaches", "again", "immediately", "now", "up", "down", "out",
              *(v + "s" for v in _VERBS), *(v + "es" for v in _VERBS), "energizes", "energises", "closes", "releases", "pulses",
              *(_VERBS - {"start", "stop", "run", "reset", "open", "close", "power", "push"})}
_STATES = {"on", "off", "start", "stop", "run", "reset", "open", "close", "power", "push", "active", "inactive", "running", "stopped", "started",
           "pressed", "released", "detected", "closed", "opened", "activated", "deactivated", "true", "false"}
_BEFORE_NAME = {"on", "off", "with", "by", "of", "start", "stop", "flash", "activate", "deactivate", "enable", "disable", "energize", "clear", "reset", "set",
                "pulse", "keep"}
# "fault light turns on ..., if fault light is on". Without such a word behind it, the first word may be a command that is not known: "kill lamp 1".
_ABOUT_LIGHT = re.compile(r"(?:\s+\d+)?\s+(?:is|are|turns?|comes?|goes|stays?|remains?|must|should|shall|will|has)\b")
_COLOUR = rf"(?:{'|'.join(_COLOURS)})"
# "the red, yellow and green lights" → "the red light, the yellow light and the green light"
_COLOUR_LIST = re.compile(
    rf"\b(?P<the>(?:the|a|an)\s+)?(?P<first>{_COLOUR}(?:(?:\s*,\s*(?:and\s+|or\s+)?|\s+(?:and|or)\s+)(?:(?:the|a|an)\s+)?{_COLOUR})+)\s+"
    rf"(?P<kind>(?:(?:indicator|signal|pilot|warning)\s+)?{_KIND})s?\b")
_NO_LIGHT = re.compile(r"\blight\s+(?:sensor|curtain|barrier|switch|beam|gate|grid)s?\b")
_ALL_LIGHTS = re.compile(rf"\b(?P<all>all|both)(?:\s+of)?(?:\s+(?:the|these|those))?(?:\s+(?P<count>{'|'.join(_COUNTS)}|\d+))?\s+(?P<kind>{_KIND})s\b")


@dataclass(frozen=True)
class Light:
    """What a mention says about its light. Whatever it does not say is empty."""
    colour: str = ""
    name: str = ""
    number: int | None = None

    @property
    def id(self) -> str:
        words = "_".join(re.sub(r"\W+", "_", w).upper() for w in (self.colour, self.name) if w)
        return (words + _SUFFIX if words else LAMP) + (f"_{self.number}" if self.number is not None else "")

    def leaves_open(self, other: Light) -> bool:
        """Whether this could be the other light, described with fewer words."""
        return self != other and all(a in (b, "", None) for a, b in ((self.colour, other.colour), (self.name, other.name), (self.number, other.number)))


@dataclass
class _Mention:
    sentence: int
    start: int
    end: int
    light: Light
    words: str        # as it is said
    determiner: str
    many: bool
    listed: bool      # "the run and fault lights": more lights are named than read
    unread: str       # "run" in "... and run light": the name of a light, or a command?


@dataclass
class Lights:
    """The sentences with a number for every light, and the way back."""
    sentences: list[str]
    names: dict[int, tuple[str, str]] = field(default_factory=dict)  # number -> (device, as it is said)
    problems: list[tuple[int, str]] = field(default_factory=list)    # (sentence, what is unclear)

    def restore(self, ir: ProgramIR, problems: list[Unresolved]) -> ProgramIR:
        """The program with the names of the lights, and with everything withheld that depends on lights which are not clear."""
        lamps = [d.id for d in ir.devices if d.type == LAMP]
        ir.unresolved += [u.model_copy(update={"devices": lamps}) for u in problems]
        if not self.names:
            return ir
        ir = ProgramIR.model_validate_json(self.say(ir.model_dump_json()))
        for d in ir.devices:
            if is_light(d.id):
                base, _, number = d.id.rpartition("_")
                d.type, d.instance = (base, int(number)) if number.isdigit() else (d.id, None)
        return ir

    def say(self, text: str) -> str:
        """The text with the names instead of the numbers."""
        for number, (device, words) in self.names.items():
            text = re.sub(rf"\b{LAMP}_{number}\b", device, text)
            text = re.sub(rf"\b{LAMP.lower()}_{number}\b", device.lower(), text)
            text = re.sub(rf"\b(?:indicator )?lamp {number}\b", words, text)
        return text


def is_light(device_id: str) -> bool:
    """Whether the device is a light with a colour or a name of its own."""
    return bool(re.fullmatch(rf"[A-Z]\w*{_SUFFIX}(?:_\d+)?", device_id))


def tell_lights_apart(sentences: list[str]) -> Lights:
    """Gives every light of the program a number, or says which ones cannot be told apart."""
    lights = Lights([_COLOUR_LIST.sub(_each_colour, s) for s in sentences])
    mentions = [m for i, s in enumerate(lights.sentences) for m in _mentions(i, s)]
    groups = {i: list(_ALL_LIGHTS.finditer(s)) for i, s in enumerate(lights.sentences)}
    known = list(dict.fromkeys(m.light for m in mentions))
    same = {a: more[0] for a in known if len(more := [b for b in known if a.leaves_open(b)]) == 1 and (a == Light() or a.name == more[0].name)}
    several = list(dict.fromkeys(same.get(light, light) for light in known))
    lights.problems = _unclear(mentions, known, same, several)
    if len(several) > 1:
        lights.problems += [(i, problem) for i, found in groups.items() for g in found if (problem := _wrong_number(g, len(several)))]
    lights.problems += [(i, f"The {m.group()} is no light that can be switched, and it is not known as an input. Give it another name, for example "
                            "'Sensor 1'.") for i, s in enumerate(lights.sentences) for m in _NO_LIGHT.finditer(s)]
    if not several or not lights.problems and _is_clear_already(lights.sentences, mentions, same, several):
        return lights

    first = 901
    while any(re.search(rf"\b{n}\b", s) for n in range(first, first + len(several)) for s in lights.sentences):
        first += 100
    numbers = {light: n for n, light in enumerate(several, first)}
    said = Counter()
    for m in mentions:
        said.setdefault(same.get(m.light, m.light), m.words)
    single = len(several) == 1  # it keeps its name
    lights.names = {n: (Light(number=light.number).id if single else light.id, said[light]) for light, n in numbers.items()}
    for i, sentence in enumerate(lights.sentences):
        changes = [(m.start, m.end, f"lamp {numbers[same.get(m.light, m.light)]}") for m in mentions if m.sentence == i]
        everyone = [f"lamp {n}" for n in numbers.values()]
        changes += [(*g.span(), f"{', '.join(everyone[:-1])} and {everyone[-1]}") for g in groups[i] if not single]
        for start, end, words in sorted(changes, reverse=True):
            sentence = sentence[:start] + words + sentence[end:]
        lights.sentences[i] = _plain_verbs(sentence)
    return lights


def _is_clear_already(sentences: list[str], mentions: list[_Mention], same: dict[Light, Light], several: list[Light]) -> bool:
    """A single light, or lights that have a number already."""
    if any(m.light.name for m in mentions):
        return False  # "the motor light" is no motor, and "the run light" no command
    if len(several) == 1:
        return not same or several[0].number in (None, 1)
    return not same and not any(x.colour or x.name for x in several) and not any(_needs_reading(s) for s in sentences)


def _each_colour(m: re.Match) -> str:
    the = m.group("the") or ""
    return re.sub(rf"(?:(?:the|a|an)\s+)?\b({_COLOUR})\b", rf"{the}\1 {m.group('kind')}", m.group("first"))


def _mentions(sentence: int, text: str) -> list[_Mention]:
    found: list[_Mention] = []
    entities = sorted((e for e in find_entities(text, OUTPUT_LOOKUP) if e.canonical.startswith(LAMP)), key=lambda e: e.span)
    for i, e in enumerate(entities):
        start, end = e.span
        before = text[:start]
        if _is_verb(text, start, end) or any(g.start() < end and start < g.end() for g in _ALL_LIGHTS.finditer(text)) \
                or _NO_LIGHT.match(text, start) \
                or i + 1 < len(entities) and re.fullmatch(r"leds?", e.original) and not text[end:entities[i + 1].span[0]].strip():  # "led lamp"
            continue
        number = re.search(r"_(\d+)$", e.canonical)
        words, determiner, beginning, listed, unread = _description(before, bool(_ABOUT_LIGHT.match(text, end)))
        if e.original.startswith("warning"):
            words.append("warning")
        if determiner in _ORDINALS and not number:
            number = re.match(r"(\d+)", str(_ORDINALS[determiner]))
            beginning = before.rindex(determiner)
        colours = [w for w in words if w in _COLOURS]
        name = " ".join(w for w in words if w not in colours and w not in _FILLERS)
        many = bool(re.match(rf"(?:\w+\s+)*?{_KIND}s\b", text[start:end])) and not number
        at = beginning if words or determiner in _ORDINALS else start
        found.append(_Mention(sentence, at, end, Light(" ".join(colours), name, int(number.group(1)) if number else None), text[at:end],
                              determiner, many, many and listed, "" if number else unread))
    return found


def _is_verb(text: str, start: int, end: int) -> bool:
    """'light the lamp', 'the lamp lights up'."""
    return bool(re.fullmatch(r"lights?", text[start:end]) and (
        re.match(rf"\s+(?:(?:the|a|an|both|all)\s+(?:[a-z]+\s+){{0,4}}?)?{_KIND}s?\b|\s+up\b", text[end:])
        or re.search(rf"\b{_KIND}(?:\s+\d+)?\s+(?:(?:also|then|would|will|should|must|does|do|not)\s+)*$", text[:start])))


def _plain_verbs(text: str) -> str:
    text = re.sub(r"\b(lamp \d+)\s+lights(?:\s+up)?\b", r"\1 comes on", text)
    text = re.sub(r"\b(lamp \d+\s+(?:also\s+|then\s+)?(?:should|must|will|does\s+not|do\s+not))\s+light(?:\s+up)?\b", r"\1 turn on", text)
    return re.sub(r"\blight(?:\s+up)?(?=\s+(?:the\s+|both\s+)?lamp \d)", "turn on", text)


def _needs_reading(text: str) -> bool:
    """'all lights', or 'lights' as a verb. "All lamps" is read by the context engine."""
    return any(g.group("kind") != "lamp" or g.group("count") for g in _ALL_LIGHTS.finditer(text)) or any(
        _is_verb(text, *m.span()) for m in re.finditer(r"\blights?\b", text))


def _description(before: str, is_subject: bool) -> tuple[list[str], str, int, bool, str]:
    """The words that describe the light behind this text, its determiner, where they begin, whether a list goes on before them, and what
    may be a name or a command."""
    clause = re.search(r"[^,.;:()]*$", before)
    tokens = [(m.group(), clause.start() + m.start()) for m in re.finditer(r"[a-z0-9]+(?:-[a-z0-9]+)*", clause.group())]
    words: list[tuple[str, int]] = []
    for word, at in reversed(tokens):
        if word in _DETERMINERS:
            while words and words[0][0].isdigit():
                words.pop(0)
            return *_result(words, word, at), False, ""
        if word in _ENDS_NAME or len(words) == 5:
            break
        words.insert(0, (word, at))
    # Without "the" the name ends at the command: "turn on batch complete light".
    words, boundary, unread = [], "", ""
    for word, at in reversed(tokens):
        if word in _ENDS_NAME | _STATES or word.isdigit():
            boundary = word
            break
        words.insert(0, (word, at))
    if not words and boundary in _STATES and re.search(rf"\b(?:turn|switch)(?:s|es|ing)?\s+(?:on|off)\s+{boundary}\s+$", before):
        words, boundary = [tokens[-1]], "on"  # "turn on run light"
    # "turn on the red light and fault light"
    after_light = boundary in ("and", "or") and re.search(rf"\b{_KIND}s?\s+(?:and|or)\s+$", before[:words[0][1]] if words else before)
    if boundary not in _BEFORE_NAME and not is_subject and not after_light or len(words) > 4:
        unread = " ".join(w for w, _ in words if w not in _KIND_WORDS) or (boundary if boundary in _STATES - _BEFORE_NAME else "")
        words = [w for w in words[-1:] if w[0] in _COLOURS]
        unread = "" if words else unread
    return *_result(words, "", 0), boundary in ("and", "or") or not boundary and before[:clause.start()].endswith(","), unread


def _result(words: list[tuple[str, int]], determiner: str, at: int) -> tuple[list[str], str, int]:
    if words and any(re.fullmatch(rf"{_KIND}s?", w) for w, _ in words[:-1]):
        words = []
    said = [w for w, _ in words if w not in _KIND_WORDS]
    return said, determiner, words[0][1] if words else at


def _unclear(mentions: list[_Mention], known: list[Light], same: dict[Light, Light], several: list[Light]) -> list[tuple[int, str]]:
    problems: list[tuple[int, str]] = []
    seen: set[Light] = set()
    colours = {light.colour for light in several}
    how = "Give each light a colour, a name or a number of its own, for example 'the red light' and 'the green light'."
    for m in mentions:
        light, others = same.get(m.light, m.light), [b for b in known if m.light.leaves_open(b)]
        phrase = f"{m.determiner} {m.words}".strip() if m.determiner not in _ORDINALS else m.words
        named = " and ".join(f"'{_said(mentions, b)}'" for b in others)
        problem = ""
        if m.determiner in _OTHERS and len(mentions) > 1:
            problem = f"'{phrase}' does not say which light is meant. {how}"
        elif m.determiner in _COUNTS and m.many or m.listed:
            problem = f"'{phrase}' does not name each light. {how}"
        elif m.unread and len(known) > 1:
            problem = f"It is not clear whether '{m.unread} {phrase}' names a light or a command. Say 'the {m.unread} {phrase}' if it is a light."
        elif others and m.light not in same:
            problem = f"'{phrase}' can mean {named}. {how}" if len(others) > 1 else f"It is not clear whether '{phrase}' and {named} are the same light. {how}"
        elif m.determiner in _ONE_OF_THEM and light in seen:
            problem = f"It is not clear whether '{phrase}' is the light that was named before or another one. {how}"
        elif m.many and not (light.colour or light.name) and len(several) > 1:
            problem = f"'{phrase}' does not name each light. Say 'all lights', or name them."
        else:
            alike = next((b for b in several if b != light and light.name and b.name and b.colour == light.colour
                          and (set(light.name.split()) <= set(b.name.split()) or set(b.name.split()) <= set(light.name.split()))
                          and b.name != light.name), None)
            if alike:
                problem = f"It is not clear whether '{phrase}' and '{_said(mentions, alike)}' are the same light. {how}"
            elif light.colour == "amber" and colours & (_LIKE_YELLOW - {"amber"}):
                other = next(b for b in several if b.colour in _LIKE_YELLOW - {"amber"})
                problem = f"It is not clear whether '{phrase}' and '{_said(mentions, other)}' are the same light. Use one colour name for each light."
        seen.add(light)
        if problem and problem not in [p for _, p in problems]:
            problems.append((m.sentence, problem))
    return problems


def _said(mentions: list[_Mention], light: Light) -> str:
    return next(m.words for m in mentions if m.light == light)


def _wrong_number(group: re.Match, lights: int) -> str:
    count = group.group("count")
    asked = 2 if group.group("all") == "both" else int(count) if (count or "").isdigit() else _COUNTS.index(count) + 2 if count else lights
    return "" if asked == lights else f"'{group.group()}': {lights} lights are named, so it is not clear which are meant. Name each of them."
