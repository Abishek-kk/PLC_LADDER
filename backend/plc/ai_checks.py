"""Checks without AI: what the AI wrote must say the same as the user's text, nothing less and nothing more.

The numbers and times, the devices, and the place that each sentence comes from are compared with the user's own words, and the
engine tries to build the sentences. Whatever does not agree is told to the AI for its next try, and to the user. What only the
user can know becomes a question.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from fractions import Fraction
from typing import Iterable, Sequence

from .ai_prompt import Answer, Choice, Device, Question, Reply
from .dictionary import INPUT_LOOKUP, OUTPUT_LOOKUP
from .durations import NUMBER, UNIT_SECONDS, find_durations, number_value
from .names import THING
from .parser import button_words, find_actions, find_conditions, find_entities
from .pipeline import process_text

_NOUN = (r"(?:motor|pump|conveyor|belt|fan|blower|light|lamp|led|indicator|valve|solenoid|heater|cylinder|actuator|alarm|buzzer|horn|siren|"
         r"button|switch|sensor|detector|door|machine|station|tank|line)")
_KIND = (r"(?:red|green|yellow|amber|orange|blue|white|big|small|main|fill|drain|inlet|outlet|water|cooling|exhaust|conveyor|limit|level|photo|"
         r"proximity|start|stop|push|safety|different|other)")
_FIRST = {w: i for i, w in enumerate("first second third fourth fifth sixth seventh eighth ninth tenth".split(), 1)}
_MISHEARD = {"won": 1, "to": 2, "too": 2, "tree": 3, "free": 3, "for": 4, "fore": 4, "ate": 8}  # "motor won", "sensor to"

_DOZEN = re.compile(rf"\b(?:(?P<half>half\s+a)\s+|(?P<number>{NUMBER}|a)\s+)?dozen\b")
_SEVERAL = re.compile(rf"\b(?P<number>{NUMBER}|both)\s+(?:of\s+)?(?:the\s+)?(?:{_KIND}\s+){{0,2}}{_NOUN}e?s\b")  # "two pumps"
_HINTS = re.compile(rf"\b(?:(?P<first>{'|'.join(_FIRST)})|(?P<both>both|other|another|pair)|(?P<once>once|single)|(?P<zero>zero|0)|"
                    rf"(?<=\b)(?P<device>{_NOUN})\s+(?P<misheard>{'|'.join(_MISHEARD)}))\b")
_TWICE = re.compile(r"\b(?:twice|thrice)\b")
_NUMBER = re.compile(rf"(?<![\d.])(?:(?<=[a-z])\d+|(?<![\w.]){NUMBER})(?![\d]|\.\d)")
_AFTER_DEVICE = re.compile(rf"\b{_NOUN}\s+$")

# Words for a button that is only called 'start', 'stop' or 'reset': "with stop", "stop kills it". Not "stop it", which is an order.
_BUTTON = (r"\b(?:with|by|via|from|on|when|if|once|until|till|hit\w*|hits|press\w*|push\w*|clicks?|somebody|someone|operator)\s+(?:the\s+|a\s+|to\s+|too\s+)?{0}\b"
           r"(?!\s+(?:it|the|them|everything|all|both|{1})\b)|\bafter\s+(?:the\s+)?{0}\b(?!\s+(?:it|them)\b)"
           r"|\b{0}\s*(?:[:=]|(?:buttons?|switch|key|knob|is|gets|was)\b|(?!(?:its|this|{1}s)\b)[a-z]+s\b)")
_START_STOP = re.compile(r"\bstart(?:\s*[/\-]\s*|\s+)stop\b|\bstart(?:\s*,\s*|\s+(?:and|&|or)\s+)(?:the\s+)?stop\b(?=(?:\s*,)?(?:\s*(?:and|&|or))?(?:\s*reset)?"
                         r"\s+(?:push\s*)?(?:buttons?|switch(?:es)?|keys?|pbs?)\b)")  # "start/stop", "start and stop buttons"
_SENSORS = {"SENSOR", "PROXIMITY_SENSOR", "TEMPERATURE_SENSOR", "PRESSURE_SENSOR", "LEVEL_SENSOR", "FLOW_SENSOR", "SMOKE_SENSOR", "PRODUCT_SENSOR",
            "LIMIT_SWITCH"}
_SAME = [{"SAFETY_DOOR", "SAFETY_INTERLOCK"}, {"MOTOR", "CONVEYOR"}]
_ALSO_ELSE = {"tank", "tanks", "drive", "heat", "led", "indicator", "interlock", "tp", "ls", "selector"}  # these words need not mean a device

# "Count each filled bottle" is not "count each bottle detected": a word that says which parts are meant must not get lost.
_WHICH_PARTS = re.compile(rf"\b(?P<which>(?!(?:detected|counted|passed|needed|required|used|speed|red)\b)[a-z]+ed|same|good|bad|empty|full|broken|heavy|big|small|"
                          rf"large|tall|short|metal|plastic|glass|wooden|missing|wrong|faulty|defective)\s+{THING}\b")

# Conditions that a sentence can lose without any number or device getting lost: what the text says, what a sentence has to say then.
_CONDITIONS = [
    (re.compile(r"(?<!\ba )(?<!\bshort )(?<!\blittle )\b(?:while|as long as)\s+(?!(?:later|after)\b)[^,.;]+"), re.compile(r"\b(?:while|as long as)\b"), "while"),
    (re.compile(r"\b(?:keep|hold|retain|remember|save)s?\s+(?:the\s+|its\s+)?(?:[a-z]+\s+)?count(?:er)?\b(?!\s+(?:of|up|down)\b)"
                r"|\bcount(?:er)?\s+(?:(?:is|must be|should be)\s+kept|stays|remains|must stay)\b|\bwithout\s+(?:resetting|clearing|losing)\s+(?:the\s+)?count\b"),
     re.compile(r"\bkeeps?\s+the\s+(?:[a-z]+\s+)?count\b"), "keep the count"),
]
_REPEATS = re.compile(r"\brepeat\w*\s+the\s+(?:cycle|steps|sequence)\b")
_SAYS_REPEAT = re.compile(r"\b(?:repeat\w*|again|loop\w*|cycl\w*|forever|continu\w*|constantly|over and over|on and on|non-?stop|every|each time|always|restart\w*|"
                          r"start\w* over|back to|alternat\w*|(?:take|takes|taking|in|by) turns|until|till)\b")

# Words that say nothing about the machine on their own. "not", "only", "until" and the like are never among them.
_CONNECTING = set("""and n then so also but or the a an to of it its is are be i we you my our want need like please ok okay hey hi hello yo um uh er well just
    now next first finally after that this there should will would shall lets let us thanks thank here at in on with for as by do does goes go
    have has get gets make makes""".split())
_MATTERS = re.compile(r"\b(?:not|never|no|only|must|until|till|unless|while|always|again|repeat\w*|same)\b")
_NUMBERED = re.compile(rf"\b(?P<noun>{_NOUN})\s+(?:number\s+)?(?P<number>{NUMBER})\b(?!\s*(?:s|secs?|seconds?|mins?|minutes?|hours?|h|ms)\b)")
_OUTPUTS = {name for _, name in OUTPUT_LOOKUP}
_NEXT_STEP = re.compile(rf"(?i)then\b|after\s+{NUMBER}\s*(?:s|secs?|seconds?|minutes?|hours?|ms|milliseconds?)\s*,")  # it follows the sentence before it
_STARTS = re.compile(r"\b(?:start(?:s|ed)?|runs?|(?:turn|switch|go|come)(?:e?s)?\s+(?:[\w-]+\s+){0,3}?on)\b")
_STOPS = re.compile(r"\b(?:stop(?:s|ped)?|halts?|ends?|kills?|(?:turn|switch|go|shut)(?:e?s)?\s+(?:[\w-]+\s+){0,3}?(?:off|down))\b")
_TURNS_ROUND = re.compile(r"\b(?:must|not|never|no|only|unless|until|till|while|for|without|instead|except|(?:do|does|ca|wo|is|are|should|may)nt)\b"
                          r"|n['’]t\b|\bas long as\b")  # "run it for 5 seconds" stops it, too
_DETECTS = re.compile(r"\b(?:detect\w*|pass(?:es|ed|ing)?|see[sn]?|arrive[sd]?|past)\b")  # a sensor does that, also where the text does not name it
_WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)*")

_NOT_UNDERSTOOD = re.compile(r'(?:Could not interpret|was not understood): "(?P<part>[^"]*)"')
# Right for somebody who wrote it like that, but in a sentence of the AI it is a mistake: the device would run at once or too short.
_NEVER_MEANT = re.compile(r"is switched on without saying when|No start command was given|no start condition|runs only while .* stops at once when")

# What only the user can know. If the AI does not ask for it, normal code does.
_NOT_SAID = re.compile(r"'(?P<words>[^']+)' is in the sentences, but not in the text")
_NO_START = re.compile(r"No start command was given for the sequence of (?P<what>.+?):|(?P<device>\w+) is switched on without saying when")
_NO_SENSOR = re.compile(r"The sensor that detects each (?P<thing>.+?) is missing|Nothing says what counts the (?P<things>.+?)\.")
_NO_TIME = re.compile(r"'(?P<words>[^']+)' gives no duration")
_FOLLOWS = re.compile(r"has no start condition|There is no counter to stop or reset")  # never wrong on its own, only because of the ones above
_TIMES = ["5 seconds", "10 seconds", "30 seconds"]

# Whether a sensor is the next step or works at any time. The engine asks for it, and the AI must not decide it with a word that the user did not say.
_DECIDES = re.compile(r"(?i)(then|independently)\b,?\s*")
_SAID = {
    "then": re.compile(r"\b(?:then|next|after\s+(?:that|this|it)|afterwards?|later|finally|lastly|followed\s+by|steps?|sequence|in\s+(?:this\s+)?order)\b"),
    "independently": re.compile(r"\b(?:independent(?:ly)?|any\s?(?:time|moment)|on\s+its\s+own|separately|regardless)\b"),
}
_ANSWER_FIRST = re.compile(r"has to be answered first")

# Other words for what the engine refuses most often. They go to the AI together with the reason.
_SAY_IT_LIKE_THIS = [
    (re.compile(r"it waits for \w+ to stop, but only"), "Name what it really waits for: 'Stop the fan 10 seconds after Stop is pressed.' with the real names and time."),
    (re.compile(r"can mean how long .* must last"), "Write 'stays active for' or 'stays inactive for'."),
    (re.compile(r"is a limit, not a delay"), "Write 'If ... stays inactive for 10 seconds' with the real time, if that is what is meant."),
]

Number = tuple[str, Fraction]  # ("time", seconds) or ("number", value)


@dataclass
class Numbers:
    said: dict[Number, str] = field(default_factory=dict)  # every number and time with the words for it
    hinted: set[Number] = field(default_factory=set)       # 'the first motor', 'both pumps', 'once': may become a number


@dataclass
class Checked:
    """What was found in one answer of the AI."""
    quotes: list[str] = field(default_factory=list)               # where each sentence comes from, as it really stands in the user's text
    problems: list[str] = field(default_factory=list)             # what does not agree with the user's text
    unused: list[str] = field(default_factory=list)               # parts of the user's text that no sentence comes from
    refused: dict[str, list[str]] = field(default_factory=dict)   # what the engine cannot build, with its reasons
    questions: list[Question] = field(default_factory=list)       # what the user has to answer first
    doubts: list[str] = field(default_factory=list)               # questions of the AI that no answer is needed for
    choices: dict[str, tuple[Choice, bool]] = field(default_factory=dict)  # what the engine asks, by the problem, and whether the user has not said it
    is_complete: bool = False                                     # the sentences hold every number, device and part of the text

    @property
    def cannot_build(self) -> list[dict]:
        return [{"part": part, "reason": " ".join(dict.fromkeys(reasons))} for part, reasons in self.refused.items()]

    @property
    def faults(self) -> list[str]:
        return [*self.problems, *(reason for reasons in self.refused.values() for reason in reasons)]


def check(text: str, answers: Sequence[Answer], reply: Reply) -> Checked:
    """Compares the answer of the AI with the text of the user. The engine tries the sentences only if no question is open."""
    checked = Checked(questions=reply.questions)
    _check_quotes(text, answers, reply, checked)
    source = ". ".join([text, *(a.answer for a in answers)])
    result = " ".join(s.text for s in reply.sentences)
    invented = _new_numbers(source, result) + _new_devices(source, result, reply.devices)
    checked.problems += invented + _mixed_up(text, reply, checked.quotes, [m.group("words") for p in invented if (m := _NOT_SAID.search(p))])
    if reply.questions:  # what is asked for is not in the sentences yet
        checked.problems += _new_words(source, result)
        checked.unused = []
        return checked
    checked.problems += _missing_numbers(source, result) + _missing_devices(source, result, reply.devices)
    checked.problems += [f"This part of the text was not used: '{part}'." for part in checked.unused if _is_about_machine(part)]
    checked.is_complete = not checked.problems
    checked.problems += _new_words(source, result) + _missing_words(source, result)
    if reply.sentences:
        _try_engine(text, answers, [s.text for s in reply.sentences], checked)
    return checked


def check_correction(text: str, answers: Sequence[Answer], reply: Reply) -> Checked:
    """A corrected answer may ask although nothing is missing, only because the engine refuses a part. No answer of the user would change
    that. So the part is named at once, and the question becomes a point to check."""
    if reply.questions:
        whole = check(text, answers, reply.model_copy(update={"questions": []}))
        if whole.is_complete and whole.refused and not questions_for_the_user(text, answers, reply, whole):
            whole.doubts = [f"The AI was not sure: {q.question}" for q in reply.questions]
            return whole
    return check(text, answers, reply)


def questions_for_the_user(text: str, answers: Sequence[Answer], reply: Reply, checked: Checked, sure: bool = False) -> list[Question]:
    """If only facts are missing that nobody but the user knows, and the AI did not ask for them: the questions. With `sure` only if the
    text certainly does not say them, so that there is nothing to correct."""
    found: dict[tuple[str, str], Question] = {}
    for fault in checked.faults:
        question, certain = _open_fact(fault, text, answers, reply, checked)
        if question and (certain or not sure):
            found.setdefault((question.question, question.about if isinstance(question, Choice) else ""), question)
        elif question or not _FOLLOWS.search(fault):
            return []
    answered = {(a.question, about) for a in answers if not a.replaces for about in (a.about, "")}
    return [] if found.keys() & answered else list(found.values())  # never the same question twice


def _open_fact(fault: str, text: str, answers: Sequence[Answer], reply: Reply, checked: Checked) -> tuple[Question | None, bool]:
    """The question for a fault that only the user can solve, and whether the text certainly does not say it."""
    source = ". ".join([text, *(a.answer for a in answers)]).lower()
    if fault in checked.choices:
        return checked.choices[fault]
    if m := _NOT_SAID.search(fault):
        said = m.group("words")
        sentence = next((s.text.lower() for s in reply.sentences if said in s.text.lower()), "")
        if button := re.search(r"\b(?:start|stop|reset)\b", said):
            word = button.group()
            devices = [e.original for e in sorted(find_entities(sentence, OUTPUT_LOOKUP), key=lambda e: e.span)]
            what = _spoken_names(devices) or {"start": "the machine", "stop": "everything", "reset": "the count"}[word]
            return _question(f"What {word}s {what}?", sentence, [f"The {word.capitalize()} button", "Button 1"], reply, checked), True
        if find_durations(said):
            return _question(f"Your text does not say '{said}'. How long should it be?", sentence, _TIMES, reply, checked), False
        return None, False
    if m := _NO_START.search(fault):
        names = re.findall(r"[A-Z][A-Z0-9_]+", m.group("what") or m.group("device"))
        return _question(f"What starts {_spoken_names(names)}?", " ".join(names), ["The Start button", "Button 1"], reply, checked), not _says_when(source)
    if m := _NO_SENSOR.search(fault):
        thing, things = m.group("thing"), m.group("things")
        sensors = [word.capitalize() for kind, word in read_devices(source).items() if kind in _SENSORS]
        return _question(f"Which sensor detects each {thing}?" if thing else f"Which sensor counts the {things}?", thing or things,
                         sensors or ["Sensor 1", "Sensor 2"], reply, checked), not sensors
    if m := _NO_TIME.search(fault):
        return _question(f"How long is '{m.group('words')}'?", m.group("words"), _TIMES, reply, checked), True
    return None, False


def _says_when(source: str) -> bool:
    """Whether the text names anything that could start a machine. 'After 10 seconds' alone cannot."""
    for d in reversed(find_durations(source)):
        source = re.sub(r"\bafter\s*$", "", source[:d.start]) + source[d.end:]
    return bool(find_conditions(source) or find_entities(source, INPUT_LOOKUP) or re.search(r"\bbuttons?\b", source))


def _question(question: str, about: str, options: list[str], reply: Reply, checked: Checked) -> Question:
    """With the user's words for the sentence that it is about."""
    said = {w.group() for w in _words(about.replace("_", " "))}
    sentences = [s.text for s in reply.sentences]
    closest = _closest(" ".join(w.group() for w in _words(about.replace("_", " "))), sentences)
    known = said & {w.group() for w in _words(closest)}
    return Question(question=question, about=checked.quotes[sentences.index(closest)] if known else "", options=options)


def _in_words(message: str, words: dict[str, str]) -> str:
    """A message of the engine with the user's names of the devices."""
    return re.sub(r"\b[A-Z][A-Z0-9_]{2,}\b", lambda m: _spoken_names([words.get(m.group(), m.group())]), message)


def _spoken_names(devices: Iterable[str]) -> str:
    """MOTOR_1 → Motor 1, FILL_VALVE → the fill valve."""
    names = [d.replace("_", " ").capitalize() if d[-1].isdigit() else f"the {d.replace('_', ' ').lower()}" for d in dict.fromkeys(devices)]
    return " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names)


# ── Numbers and times ──

def read_numbers(text: str) -> Numbers:
    """'5 sec' and 'five seconds' are the same time, 'motor one' and 'Motor 1' the same number."""
    text = text.lower()
    found = Numbers()

    def take(m_start: int, m_end: int) -> str:
        nonlocal text
        words = text[m_start:m_end]
        text = text[:m_start] + " " * (m_end - m_start) + text[m_end:]
        return words

    for d in find_durations(text):
        words = take(d.start, d.end)
        if d.given:
            found.said[("time", sum((Fraction(str(q.value)) * UNIT_SECONDS[q.unit] for q in d.given), Fraction(0)))] = words
        if "is a range" in d.problem:  # "4 to 6 seconds": both ends count
            for m in re.finditer(rf"(?<![\w.]){NUMBER}(?![\w.])", words):
                found.said.setdefault(("time", number_value(m.group()) * UNIT_SECONDS[d.given[0].unit]), words)
    for m in _DOZEN.finditer(text):
        many = Fraction(1, 2) if m.group("half") else number_value(m.group("number")) if m.group("number") not in (None, "a") else Fraction(1)
        found.said[("number", many * 12)] = take(*m.span())
    for m in _SEVERAL.finditer(text):
        if not _AFTER_DEVICE.search(text[:m.start()]):
            many = 2 if m.group("number") == "both" else int(number_value(m.group("number")))
            found.hinted |= {("number", Fraction(i)) for i in range(1, min(many, 50) + 1)}
            take(m.start("number"), m.end("number"))
    for m in _TWICE.finditer(text):
        found.said[("number", Fraction(2 if m.group() == "twice" else 3))] = m.group()
    for m in _HINTS.finditer(text):
        values = ([_FIRST[m.group("first")]] if m.group("first") else [1, 2] if m.group("both") else [1] if m.group("once") else
                  [0] if m.group("zero") else [_MISHEARD[m.group("misheard")]])
        found.hinted |= {("number", Fraction(v)) for v in values}
        if m.group("zero"):
            take(*m.span())
    for m in _NUMBER.finditer(text):
        number = ("number", number_value(m.group()))
        if m.group() == "one" and not _AFTER_DEVICE.search(text[:m.start()]):
            found.hinted.add(number)  # "one bottle", "the last one"
        else:
            found.said.setdefault(number, m.group())
    return found


def _missing_numbers(source: str, result: str) -> list[str]:
    after = read_numbers(result)
    return [f"'{words}' is in the text, but not in the sentences." for number, words in read_numbers(source).said.items()
            if number not in after.said and number not in after.hinted]


def _new_numbers(source: str, result: str) -> list[str]:
    before = read_numbers(source)
    return [f"'{words}' is in the sentences, but not in the text." for number, words in read_numbers(result).said.items()
            if number not in before.said and number not in before.hinted]


# ── Devices ──

def read_devices(text: str) -> dict[str, str]:
    """The kinds of devices that the text speaks of, each with the word for it. The numbers are compared on their own."""
    text = text.lower()
    both = _START_STOP.search(text)
    found: dict[str, str] = {}
    for e in (*find_entities(text, INPUT_LOOKUP), *find_entities(text, OUTPUT_LOOKUP)):
        found.setdefault(re.sub(r"_\d+$", "", e.canonical), e.original)
        text = text[:e.span[0]] + " " * (e.span[1] - e.span[0]) + text[e.span[1]:]
    for word in ("start", "stop", "reset"):
        if button_words(text, word) or re.search(_BUTTON.format(word, _NOUN), text) or both and word != "reset":
            found.setdefault(f"{word.upper()}_BUTTON", word)
    if re.search(r"\bbuttons?\b", text):
        found.setdefault("PUSH_BUTTON", "button")
    return found


def _named(device: str) -> set[str]:
    """The kinds that a name of the AI stands for. 'Start' alone is the Start button."""
    word = device.lower().split()[0] if device.split() else ""
    return set(read_devices(device)) | ({f"{word.upper()}_BUTTON"} if word in ("start", "stop", "reset") else set())


def _is_in(kind: str, kinds: set[str]) -> bool:
    """A sensor without a kind may be any sensor: 'when the sensor says the tank is full'."""
    if kind in kinds or any(kind in same and same & kinds for same in _SAME):
        return True
    return kind == "SENSOR" and bool(_SENSORS & kinds) or kind in _SENSORS and "SENSOR" in kinds


def _said(device: Device, source: str) -> bool:
    return bool(_places(device.said, _words(source), set()))


def _missing_devices(source: str, result: str, devices: Sequence[Device]) -> list[str]:
    after = set(read_devices(result))
    renamed = {kind for d in devices if _said(d, source) and _named(d.name) & after for kind in _named(d.said)}
    return [f"'{word}' is in the text, but not in the sentences." for kind, word in read_devices(source).items()
            if not _is_in(kind, after | renamed) and word not in _ALSO_ELSE]


def _new_devices(source: str, result: str, devices: Sequence[Device]) -> list[str]:
    """A device that the text does not name is only accepted if the AI says which words of the user it stands for."""
    before = set(read_devices(source))
    explained = {kind for d in devices if _said(d, source) and d.said.lower() not in ("start", "stop", "reset") for kind in _named(d.name)}
    return [f"'{word}' is in the sentences, but not in the text." for kind, word in read_devices(result).items()
            if not _is_in(kind, before | explained)]


def _missing_words(source: str, result: str) -> list[str]:
    source, result = source.lower(), result.lower()
    after = {w.group() for w in _words(result)}
    lost = [f"'{m.group()}' is in the text, but no sentence says '{m.group('which')}'." for m in _WHICH_PARTS.finditer(source) if m.group("which") not in after]
    for said, needed, word in _CONDITIONS:
        if (m := said.search(source)) and not needed.search(result):
            lost.append(f"'{m.group().strip()}' is in the text, but no sentence says '{word}'.")
    return lost


def _new_words(source: str, result: str) -> list[str]:
    if _REPEATS.search(result.lower()) and not _SAYS_REPEAT.search(source.lower()):
        return ["A sentence repeats the cycle, but the text does not say so."]
    return []


# ── Each sentence against its own words ──

def _mixed_up(text: str, reply: Reply, quotes: Sequence[str], invented: Sequence[str]) -> list[str]:
    """Every number and device can be there although two of them have changed places. So each sentence is compared with the words that it
    comes from. Only what is another one is wrong: 'after it' for 'after Motor 1' is not."""
    found = []
    last, last_at = "", 0
    for sentence, quote in zip((s.text for s in reply.sentences), quotes):
        if not quote or any(word in sentence.lower() for word in invented):
            continue  # that is said already
        written, said = _facts(sentence, reply.devices), _facts(quote, reply.devices)
        for what in written.keys() & said.keys():
            new, old = [w for f, w in written[what].items() if f not in said[what]], [w for f, w in said[what].items() if f not in written[what]]
            if new and old:
                found.append(f"'{sentence}' says '{new[0]}', but it comes from '{quote}', which says '{old[0]}'.")
        both = f"{sentence} {quote}".lower()
        if any(on.search(sentence.lower()) and off.search(quote.lower()) and not off.search(sentence.lower()) and not on.search(quote.lower())
               for on, off in ((_STARTS, _STOPS), (_STOPS, _STARTS))) and not _TURNS_ROUND.search(both):
            found.append(f"'{sentence}' comes from '{quote}'. One of them starts and the other one stops something.")
        at = max(text.find(quote.split(" … ")[0]), 0)
        if last and at < last_at and _NEXT_STEP.match(sentence):
            found.append(f"'{sentence}' comes after '{last}' here, but before it in the text. Name what it follows, like 'Start Motor 2 5 seconds after Motor 1 starts'.")
        last, last_at = sentence, at
    return found


def _facts(words: str, devices: Sequence[Device]) -> dict[str, dict]:
    """The inputs, the outputs, the times, the plain numbers and the numbers of each kind of device, all with the word for it."""
    words = words.lower()
    facts: dict[str, dict] = {"input": {}, "output": {}}
    kinds = list(read_devices(words).items())
    kinds += [(kind, name) for d in devices for name in (d.said, d.name) if re.search(rf"\b{re.escape(name.lower())}\b", words)
              for kind in _named(d.name) | _named(d.said)]  # what the AI calls by another name is the same device
    for kind, word in kinds:
        facts["output" if kind in _OUTPUTS else "input"].setdefault("SAFETY_DOOR" if kind == "SAFETY_INTERLOCK" else kind, word)
    if facts["input"].keys() & _SENSORS or _DETECTS.search(words):  # a sensor without a kind may be any sensor
        facts["input"].setdefault("SENSOR", "sensor")
    for m in _NUMBERED.finditer(words):
        kind = next(iter(read_devices(m.group("noun"))), m.group("noun"))
        facts.setdefault(kind, {})[number_value(m.group("number"))] = m.group()
    for number, word in read_numbers(_NUMBERED.sub(" ", words)).said.items():
        facts.setdefault(number[0], {})[number] = word
    return facts


# ── Where a sentence comes from ──

def _words(text: str) -> list[re.Match]:
    return list(_WORD.finditer(text.lower().replace("’", "'")))


def _places(quote: str, words: list[re.Match], used: set[int]) -> list[range]:
    """Where the quoted words stand in the text, or nothing if they do not. A quote may join several places with '...'."""
    said_in_text = [w.group() for w in words]
    places: list[range] = []
    for part in re.split(r"\.{3,}|…", quote):
        said = [w.group() for w in _words(part)]
        if not said:
            continue
        exact = [range(i, i + len(said)) for i in range(len(words) - len(said) + 1) if said_in_text[i:i + len(said)] == said]
        if exact:
            places.append(next((r for r in exact if not used.issuperset(r)), exact[0]))
            continue
        blocks = [b for b in SequenceMatcher(None, said_in_text, said, autojunk=False).get_matching_blocks() if b.size > 1]
        if sum(b.size for b in blocks) < 0.7 * len(said):  # one corrected spelling mistake is no other text
            return []
        whole = range(blocks[0].a, blocks[-1].a + blocks[-1].size)
        places += [whole] if len(whole) <= 1.3 * len(said) + 1 else [range(b.a, b.a + b.size) for b in blocks]
    return places


def _check_quotes(text: str, answers: Sequence[Answer], reply: Reply, checked: Checked) -> None:
    words = _words(text)
    used = {i for a in answers for place in _places(a.about, words, set()) for i in place}  # what was asked about is not forgotten
    for sentence in reply.sentences:
        places = _places(sentence.source_quote, words, used)
        used |= {i for place in places for i in place}
        if places:
            checked.quotes.append(" … ".join(text[words[p.start].start():words[p.stop - 1].end()] for p in places))
        elif any(_places(sentence.source_quote, _words(a.answer), set()) or _places(sentence.source_quote, _words(a.question), set()) for a in answers):
            checked.quotes.append(sentence.source_quote)
        else:
            checked.quotes.append("")
            checked.problems.append(f"'{sentence.text}' does not come from the text: '{sentence.source_quote}' is not in it.")
    run: list[re.Match] = []
    for i, word in enumerate([*words, None]):
        if word is not None and i not in used:
            run.append(word)
            continue
        if any(w.group() not in _CONNECTING for w in run):
            checked.unused.append(text[run[0].start():run[-1].end()])
        run = []


def _is_about_machine(part: str) -> bool:
    part = part.lower()
    return bool(read_numbers(part).said or read_devices(part) or find_actions(part) or find_conditions(part) or _MATTERS.search(part))


# ── The engine ──

def as_program(sentences: Sequence[str]) -> str:
    """The sentences as one text for the engine."""
    return " ".join(s.strip().rstrip(".") + "." for s in sentences if s.strip())


def settled(reply: Reply, answers: Sequence[Answer]) -> Reply:
    """The sentence that the user has chosen takes the place of the one that the engine asked about."""
    chosen = {a.replaces: a.answer for a in answers if a.replaces}
    return reply.model_copy(update={"sentences": [s.model_copy(update={"text": chosen.get(s.text, s.text)}) for s in reply.sentences]})


def _try_engine(text: str, answers: Sequence[Answer], sentences: list[str], checked: Checked) -> None:
    result = process_text(as_program(sentences))
    issues = result["program"]["issues"]
    refused = checked.refused
    for issue in issues:
        m = _NOT_UNDERSTOOD.search(issue["message"])
        if m and issue["message"].startswith("Could not interpret"):
            refused.setdefault(_closest(m.group("part"), sentences), []).append(issue["suggestion"])
        elif _NEVER_MEANT.search(issue["message"]):
            checked.problems.append(f"{issue['message'].removeprefix('Assumption: ')} {'' if 'Assumption' in issue['message'] else issue['suggestion']}".strip())
    validation = result.get("ir_validation", {"status": "invalid", "withheld": {}})
    _ask_for_the_engine(text, answers, sentences, result, checked)
    for device, reason in validation["withheld"].items():
        if checked.choices and _ANSWER_FIRST.search(reason):
            continue  # it is asked
        if any(reason in reasons for reasons in refused.values()) or refused and reason.startswith("it belongs to a sequence"):
            continue  # already named, or only left out because of another part
        about = [p["original"] for p in result["parsed_sentences"] if any(o["name"] == device for o in p["outputs"])]
        refused.setdefault(_closest(about[-1], sentences) if about else device.replace("_", " ").capitalize(), []).append(reason)
    if validation["status"] != "valid" and not refused and not checked.choices:
        refused["The whole text"] = [i["message"] for i in issues if i["severity"] == "error"][:3]


def _ask_for_the_engine(text: str, answers: Sequence[Answer], sentences: list[str], result: dict, checked: Checked) -> None:
    """What the engine asks about the sentences, and what it would ask if the AI had not decided it with a 'then' of its own."""
    def ask(at: int, question: dict, result: dict, said: bool) -> None:
        unclear = question["kind"] == "UNCLEAR_DEPENDENCY"
        words = {o["name"]: o["original"] for p in result["parsed_sentences"] for o in p["outputs"] if "(inferred)" not in o["original"]}
        asked = "Is this the next step, or may it happen at any time?" if unclear else _in_words(question["text"], words)
        if not any(a.question == asked and a.about == checked.quotes[at] for a in answers if not a.replaces):
            whole = {w.group() for w in _words(sentences[at])} - set(_SAID)
            has_all = all(whole <= {w.group() for w in _words(a)} for a in question["answers"])  # else a part of the sentence would get lost
            choice = Choice(question=asked, about=checked.quotes[at], options=question["answers"], replaces=sentences[at] if has_all else "")
            problem = f"The engine asks about '{sentences[at]}': {asked} Say " + " or ".join(f"'{a}'" for a in question["answers"])
            checked.problems.append(problem)
            checked.choices[problem] = choice, not said

    for at, question in _engine_questions(result, sentences):
        ask(at, question, result, any(_says(word, text, checked.quotes[at]) for word in _SAID))
    chosen = {a.answer for a in answers if a.replaces}
    for i, sentence in enumerate(sentences):
        word = _DECIDES.match(sentence)
        if word and sentence not in chosen and not _says(word.group(1).lower(), text, checked.quotes[i]):
            open_ = process_text(as_program(without := [*sentences[:i], sentence[word.end():], *sentences[i + 1:]]))
            for at, question in _engine_questions(open_, without):
                if at == i:
                    ask(at, question, open_, said=False)


def _engine_questions(result: dict, sentences: list[str]) -> list[tuple[int, dict]]:
    """The questions that have to be answered first, each with the number of its sentence."""
    ir = result.get("ir") or {"questions": [], "statements": []}
    said = {s["id"]: s["text"] for s in ir["statements"]}
    return [(sentences.index(_closest(said[q["statement"]], sentences)), q) for q in ir["questions"] if q["blocking"]]


def _says(word: str, text: str, quote: str) -> bool:
    """Whether the user says it. An order is said where the words begin: 'if Sensor 1 is on, then open the valve' tells none."""
    for place in quote.split(" … "):
        before = re.split(r"[.;!?\n]", text[:max(text.find(place), 0)])[-1].split()[-3:]
        if _SAID[word].search(" ".join([*before, *(place.split()[:3] if word == "then" else [place])]).lower()):
            return True
    return False


def for_the_ai(text: str, answers: Sequence[Answer], reply: Reply, checked: Checked) -> list[str]:
    """Everything that is wrong, with a hint where one is known."""
    said = [f"The engine refuses '{c['part']}': {c['reason']}" for c in checked.cannot_build]
    hints = [hint for reason, hint in _SAY_IT_LIKE_THIS if any(reason.search(c["reason"]) for c in checked.cannot_build)]
    for fault in checked.faults:
        question, certain = _open_fact(fault, text, answers, reply, checked)
        if question and (certain or _NOT_SAID.search(fault)):
            hints.append(f"The person does not say it. Never invent it, but ask: '{question.question}'")
    return checked.problems + said + list(dict.fromkeys(hints))


def _closest(part: str, sentences: list[str]) -> str:
    """The sentence that the engine speaks of. It has changed the words a little and may name only a piece of it."""
    said = [w.group() for w in _words(part)]
    return max(sentences, key=lambda s: sum(
        b.size for b in SequenceMatcher(None, [w.group() for w in _words(s)], said, autojunk=False).get_matching_blocks()) / (len(_words(s)) + len(said) or 1))
