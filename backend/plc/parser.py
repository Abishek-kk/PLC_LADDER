"""Rule-based instruction parser: extracts PLC entities and relationships from text."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .dictionary import (
    INPUT_LOOKUP, OUTPUT_LOOKUP,
    ACTION_START_SORTED, ACTION_STOP_SORTED,
    TIMER_LOOKUP, COUNTER_LOOKUP,
    CONDITION_KEYWORDS, LOGIC_KEYWORDS,
    LATCHING_PATTERNS, MOMENTARY_PATTERNS,
)


@dataclass
class ParsedEntity:
    canonical: str
    original: str
    span: tuple[int, int]
    contact_hint: str = ""


@dataclass
class ParsedAction:
    action_type: str  # "START" | "STOP"
    original: str


@dataclass
class ParsedCondition:
    condition_type: str  # WHEN, IF, AFTER, UNTIL, WHILE, BUT
    text: str


@dataclass
class ParsedTimer:
    timer_type: str  # TON, TOF, TP
    preset: float | None = None


@dataclass
class ParsedCounter:
    counter_type: str  # CTU, CTD
    preset: int | None = None


@dataclass
class ParsedInstruction:
    original: str
    inputs: list[ParsedEntity] = field(default_factory=list)
    outputs: list[ParsedEntity] = field(default_factory=list)
    actions: list[ParsedAction] = field(default_factory=list)
    conditions: list[ParsedCondition] = field(default_factory=list)
    logic_operators: list[str] = field(default_factory=list)
    timer: ParsedTimer | None = None
    counter: ParsedCounter | None = None
    latching_requested: bool = False
    latching_assumed: bool = False  # not said, only concluded from one Stop for several devices
    is_ambiguous: bool = False
    ambiguity_reason: str = ""
    execution_order: int = 0
    depends_on_output: str = ""
    depends_on_contact: str = "NO"
    is_sequence_step: bool = False
    sources: list[tuple[int, str]] = field(default_factory=list)  # (order, text) of merged sentences


_TIME_UNIT_RE = re.compile(
    r"\s*(?:seconds?|secs?|s\b|minutes?|mins?|milliseconds?|ms\b|hours?|hrs?)\b"
)

_WORD_NUMBERS: dict[str, str] = {
    "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
    "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10",
}
_ORDINAL_TO_NUM: dict[str, str] = {
    "first": "1", "second": "2", "third": "3", "fourth": "4", "fifth": "5",
    "sixth": "6", "seventh": "7", "eighth": "8", "ninth": "9", "tenth": "10",
    "1st": "1", "2nd": "2", "3rd": "3", "4th": "4", "5th": "5",
}
_ORDINAL_RE = re.compile(
    r"\b(" + "|".join(re.escape(k) for k in _ORDINAL_TO_NUM) + r")\s+",
)
_WORD_NUM_RE = re.compile(
    r"\s+(" + "|".join(re.escape(k) for k in _WORD_NUMBERS) + r")\b",
)


def find_entities(text: str, lookup: list[tuple[str, str]]) -> list[ParsedEntity]:
    """Find all matching entities in text using longest-match-first."""
    found: list[ParsedEntity] = []
    used_spans: list[tuple[int, int]] = []

    for synonym, canonical in lookup:
        pattern = r"\b" + re.escape(synonym) + r"s?\b"
        for m in re.finditer(pattern, text):
            span = (m.start(), m.end())
            if any(s[0] <= span[0] < s[1] or s[0] < span[1] <= s[1] for s in used_spans):
                continue

            device_num = None
            new_start, new_end = m.start(), m.end()
            after = text[m.end():]

            num_match = re.match(r"\s+(\d+)\b", after)
            if num_match and not _TIME_UNIT_RE.match(after[num_match.end():]):
                device_num = num_match.group(1)
                new_end = m.end() + num_match.end()

            if not device_num:
                wn = _WORD_NUM_RE.match(after)
                if wn and not _TIME_UNIT_RE.match(after[wn.end():]):
                    device_num = _WORD_NUMBERS[wn.group(1)]
                    new_end = m.end() + wn.end()

            if not device_num:
                before = text[:m.start()]
                ord_matches = list(_ORDINAL_RE.finditer(before))
                if ord_matches:
                    last = ord_matches[-1]
                    if last.end() == m.start():
                        device_num = _ORDINAL_TO_NUM[last.group(1)]
                        new_start = last.start()

            span = (new_start, new_end)
            if any(s[0] <= span[0] < s[1] or s[0] < span[1] <= s[1] for s in used_spans):
                continue

            if device_num:
                found.append(ParsedEntity(
                    canonical=f"{canonical}_{device_num}",
                    original=text[new_start:new_end].strip(),
                    span=span,
                ))
            else:
                found.append(ParsedEntity(canonical=canonical, original=m.group(), span=span))
            used_spans.append(span)

    return found


def find_actions(text: str) -> list[ParsedAction]:
    """Detect start/stop actions in text."""
    actions: list[ParsedAction] = []

    for phrase in ACTION_START_SORTED:
        if re.search(r"\b" + re.escape(phrase) + r"\b", text):
            actions.append(ParsedAction(action_type="START", original=phrase))
            break

    for phrase in ACTION_STOP_SORTED:
        if re.search(r"\b" + re.escape(phrase) + r"\b", text):
            actions.append(ParsedAction(action_type="STOP", original=phrase))
            break

    return actions


def find_conditions(text: str) -> list[ParsedCondition]:
    """Detect condition keywords."""
    conditions: list[ParsedCondition] = []
    for cond_type, keywords in CONDITION_KEYWORDS.items():
        for kw in keywords:
            if re.search(r"\b" + re.escape(kw) + r"\b", text):
                conditions.append(ParsedCondition(condition_type=cond_type, text=kw))
                break
    return conditions


def find_logic_operators(text: str) -> list[str]:
    """Detect AND/OR/NOT logic operators."""
    ops: list[str] = []
    for op_type, keywords in LOGIC_KEYWORDS.items():
        for kw in keywords:
            if re.search(r"\b" + re.escape(kw) + r"\b", text):
                ops.append(op_type)
                break
    return ops


def find_timer(text: str) -> ParsedTimer | None:
    """Detect timer references and extract preset if given."""
    normalized = _normalize_number_words_for_time(text)

    for synonym, canonical in TIMER_LOOKUP:
        if re.search(r"\b" + re.escape(synonym).replace(r"\ ", r"[\s-]") + r"\b", normalized):  # also "off-delay"
            preset = _extract_time_value(normalized)
            return ParsedTimer(timer_type=canonical, preset=preset)

    preset = _extract_time_value(normalized)
    if preset is not None:
        timer_context = re.search(
            r"\b(?:after|wait|delay|following|before|then|in|within|later|automatically)\b",
            normalized,
        )
        if timer_context:
            timer_type = _infer_timer_type(normalized)
            return ParsedTimer(timer_type=timer_type, preset=preset)

    if re.search(r"\b(?:after|wait|delay)\s+(?:for\s+)?(?:some|a\s+while|a\s+moment|a\s+bit)\b", text):
        return ParsedTimer(timer_type="TON", preset=None)

    return None


def find_counter(text: str) -> ParsedCounter | None:
    """Detect counter references and extract preset if given."""
    for synonym, canonical in COUNTER_LOOKUP:
        if re.search(r"\b" + re.escape(synonym) + r"\b", text):
            preset = _extract_count_value(text)
            return ParsedCounter(counter_type=canonical, preset=preset)
    return None


_UNIT_SECONDS: list[tuple[str, float]] = [
    (r"milliseconds?|ms", 0.001),
    (r"seconds?|secs?|s", 1.0),
    (r"minutes?|mins?|m", 60.0),
    (r"hours?|hrs?|h", 3600.0),
]
_QUANTITY = (r"\d+(?:\.\d+)?[\s-]*(?:" + "|".join(u for u, _ in _UNIT_SECONDS) + r")\b")
_DURATION_RE = re.compile(r"\b" + _QUANTITY + r"(?:\s*(?:,|and)?\s*" + _QUANTITY + r")*")


def find_durations(text: str) -> list[tuple[int, int, float]]:
    """Return (start, end, seconds) for each duration; '1 minute 30 seconds' is one duration."""
    found = []
    for m in _DURATION_RE.finditer(text):
        total = 0.0
        for value, unit in re.findall(r"(\d+(?:\.\d+)?)[\s-]*([a-z]+)", m.group()):
            total += float(value) * next(k for u, k in _UNIT_SECONDS if re.fullmatch(u, unit))
        found.append((m.start(), m.end(), round(total, 6)))
    return found


def _extract_time_value(text: str) -> float | None:
    durations = find_durations(_normalize_number_words_for_time(text))
    return durations[0][2] if durations else None


def _extract_count_value(text: str) -> int | None:
    m = re.search(r"(\d+)\s*(?:times?|counts?|cycles?|pieces?|items?)", text)
    if m:
        return int(m.group(1))
    m = re.search(r"(?:to|reach|reaches|preset)\s+(\d+)", text)
    if m:
        return int(m.group(1))
    return None


_NUMBER_WORDS: dict[str, int] = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4,
    "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17,
    "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30,
    "forty": 40, "fifty": 50, "sixty": 60,
}

_TIME_UNITS = r"(?:seconds?|secs?|minutes?|mins?|milliseconds?|ms|hours?|hrs?)"


def _normalize_number_words_for_time(text: str) -> str:
    """Convert number words to digits when adjacent to time units."""
    text = re.sub(r"\b(?:another|an?)\s+(?=(?:minute|hour)\b)", "1 ", text)
    text = re.sub(r"\b(?:more|additional|further)[\s-]+(?=" + _TIME_UNITS + r")", "", text)
    for ten_word, ten_val in [("twenty", 20), ("thirty", 30), ("forty", 40), ("fifty", 50)]:
        for unit_word, unit_val in _NUMBER_WORDS.items():
            if unit_val < 1 or unit_val >= 10:
                continue
            pattern = r"\b" + ten_word + r"[\s-]" + unit_word + r"\b"
            text = re.sub(pattern, str(ten_val + unit_val), text)

    for word, val in sorted(_NUMBER_WORDS.items(), key=lambda x: len(x[0]), reverse=True):
        text = re.sub(r"\b" + word + r"(?=[\s-]+" + _TIME_UNITS + r")", str(val), text)
        text = re.sub(r"\b" + word + r"(?=-second\b)", str(val), text)

    return text


def _infer_timer_type(text: str) -> str:
    """Infer timer type from context clues. Default TON."""
    tof_patterns = [
        r"\bkeep\b.{0,30}\brunning\b.{0,20}\bfor\b.{0,10}\d+",
        r"\bcontinue\b.{0,30}\brunning\b.{0,20}\bfor\b.{0,10}\d+",
        r"\bstay\b.{0,20}\bon\b.{0,20}\bfor\b.{0,10}\d+",
        r"\bremain\b.{0,20}\bon\b.{0,20}\bfor\b.{0,10}\d+",
        r"\bfor\b.{0,10}\d+.{0,30}\bbefore\b.{0,20}\b(?:switch|turn|shut)\w*\s+off\b",
        r"\bfor\b.{0,10}\d+.{0,30}\bbefore\b.{0,20}\b(?:stop|deactivat)\b",
        r"\bfor\s+(?:another|more)\s+\d+",
    ]
    for pat in tof_patterns:
        if re.search(pat, text):
            return "TOF"
    tp_patterns = [
        r"\bpulse\b.{0,20}\bfor\b.{0,10}\d+",
        r"\bpulse\s+timer\b",
    ]
    for pat in tp_patterns:
        if re.search(pat, text):
            return "TP"
    return "TON"


_TRIGGER_VERB = r"(?:(?:press|push)(?:ing)?\s+and\s+hold(?:ing)?(?:\s+down)?|press|push|hit|activate|click|pressing|pushing|hitting|activating|clicking|pressed|pushed|activated|triggered|clicked)"


# "Stop turns the pump off": what a button does to a device.
_SWITCHES = (r"(?:turns|switches|shuts|starts|stops|runs|sets|resets|clears|latches|unlatches|activates|deactivates|"
             r"energi[sz]es|de-?energi[sz]es|enables|disables)")


def button_words(text: str, word: str) -> list[tuple[int, int]]:
    """Where 'start' or 'stop' stands for the button: 'press start', 'stop is not pressed', 'if stop or ...'."""
    button = rf"(?<!emergency )(?P<at>{word})"
    clause = r"\b(?:when|if|once|until|unless|while)\b"
    patterns = (
        rf"\b(?P<at>{_TRIGGER_VERB}\s+(?:of\s+)?(?:the\s+)?{word})\b",
        rf"\b{button}\s+(?:(?:is|are|has|have|not|being|been)\s+)*{_TRIGGER_VERB}\b",
        rf"\b{button}\s+(?:is|are)\s+(?:(?:not|being|both)\s+)*(?:held|released|active)\b",
        rf"(?:{clause}|\b(?:either|both|neither|of))\s+(?:the\s+)?{button}(?=\s*(?:,|\b(?:or|and|nor)\b))",
        rf"{clause}[^.,]*?\b(?:or|nor)\s+(?:the\s+)?{button}(?=\s*(?:$|[,.)]))",
        rf"\b(?:or|nor|and)\s+(?:the\s+)?{button}(?=\s+(?:is|are)\b)",
        rf"\b(?:with|by)\s+(?:the\s+)?{button}(?=\s*(?:$|[,.)]|\b(?:and|or)\b))",
        rf"(?:^|[,;]\s*|\b(?:and|but)\s+)(?:the\s+)?{button}(?=\s+{_SWITCHES}\b)",
    )
    return sorted({m.span("at") for p in patterns for m in re.finditer(p, text)})


def _infer_implicit_inputs(text: str, result: ParsedInstruction) -> None:
    """When action + trigger verb present but no matching input, infer the button."""
    for word in ("start", "stop", "reset"):
        canonical = f"{word.upper()}_BUTTON"
        if (word == "reset" or any(a.action_type == word.upper() for a in result.actions)) \
                and not any(e.canonical.startswith(canonical) for e in result.inputs) and button_words(text, word):
            result.inputs.append(ParsedEntity(canonical=canonical, original=f"{word} (inferred)", span=(0, 0)))


def named_outputs(inst: ParsedInstruction) -> list[ParsedEntity]:
    """The outputs of an instruction, without an earlier device that "it" was taken for although one is named here."""
    return [e for e in inst.outputs if "(resolved: it)" not in e.original] or inst.outputs


def _detect_latching(text: str) -> bool:
    """Check if the user explicitly requested a latching/seal-in circuit."""
    if _detect_momentary(text):
        return False
    for pat in LATCHING_PATTERNS:
        if re.search(pat, text):
            return True
    return False


def _detect_momentary(text: str) -> bool:
    """Check if 'only while pressed' or similar momentary language is used."""
    for pat in MOMENTARY_PATTERNS:
        if re.search(pat, text):
            return True
    return False


def parse_instruction(sentence: str) -> ParsedInstruction:
    """Parse a single preprocessed sentence into structured PLC entities."""
    text = sentence.lower().strip()
    result = ParsedInstruction(original=sentence)

    result.inputs = find_entities(text, INPUT_LOOKUP)
    result.outputs = find_entities(text, OUTPUT_LOOKUP)
    result.actions = find_actions(text)
    result.conditions = find_conditions(text)
    result.logic_operators = find_logic_operators(text)
    result.timer = find_timer(text)
    result.counter = find_counter(text)
    result.latching_requested = _detect_latching(text)

    _infer_implicit_inputs(text, result)

    if not result.outputs and not result.inputs:
        result.is_ambiguous = True
        result.ambiguity_reason = "No PLC components recognized in this instruction"
    elif not result.outputs:
        result.is_ambiguous = True
        result.ambiguity_reason = "No output device identified — which device should be controlled?"
    elif not result.inputs and not result.actions and not result.timer and not result.latching_requested:
        result.is_ambiguous = True
        result.ambiguity_reason = "No input device or action identified — what triggers this output?"

    return result


def parse_compound_instruction(sentence: str) -> list[ParsedInstruction]:
    """Split a sentence at 'but'; commands joined by 'and' or commas are separated in `binding`.

    'when S1 is active but S2 is not' continues the condition, so both halves need a command of their own.
    """
    parts = re.split(r"\b(?:but|however)\b", sentence, maxsplit=1)
    if len(parts) == 2 and all(find_actions(p) or _detect_latching(p) for p in parts):
        results = [parse_instruction(p.strip()) for p in parts if p.strip()]
        if not any(r.is_ambiguous for r in results):
            return results

    return [parse_instruction(sentence)]
