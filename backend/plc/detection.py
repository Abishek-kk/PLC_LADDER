"""Finds out which sensor is meant by 'no bottle is detected' when the sentence does not name one.

Another sentence usually says it: 'when the bottle sensor detects a bottle', 'count the bottles with Sensor 1'. If exactly one
sensor is said to detect the thing, it is filled in and the user is told. Otherwise it is asked for, never guessed.
"""

from __future__ import annotations

import re

from .counting import singular
from .dictionary import INPUT_LOOKUP
from .parser import ParsedInstruction, find_entities, parse_instruction

_SEEN = r"(?:detected|seen|sensed)"
_THING = (r"(?!(?:sensors?|switch|button|signal|edge|fault|change|nothing|none|it|they|this|that|which|there|when|whenever|if|once|until|unless|while|"
          r"after|and|or|not)\b)[a-z]+")
# "no bottle is detected", but not "no bottle is detected by Sensor 1"
_NOBODY_SAID = re.compile(
    rf"\b(?P<what>(?:(?:no|a|an|any|the|another|the\s+next)\s+)?(?P<thing>{_THING})|nothing)\s+(?:is|are|was|were|has\s+been|have\s+been|gets)\s+"
    rf"(?:being\s+)?(?P<seen>(?:not\s+)?{_SEEN})\b(?!\s+(?:by|at|with|in\s+front\s+of)\b)")
_SEES = r"\s+(?:(?:has|does|is|did)\s+)?(?:not\s+)?(?:detect|see|sense|count)(?:s|ed|n|ing)?\s+(?:(?:a|an|the|no|any|each|every|all|another|passing)\s+)*"
# "count the bottles with | Sensor 1", "a bottle is detected by the bottle | sensor"
_BY = (r"\b(?P<thing>[a-z]+)(?:\s+(?!(?:and|or|when|if|then)\b)[a-z]+){0,4}?\s+(?:by|at|with|using|in\s+front\s+of|past|pass(?:es|ing)?)\s+"
       r"(?:the\s+)?(?:[a-z]+\s+)?$")
_ABOUT = re.compile(rf"\b(?:{_SEEN}|counted|count(?:s|ing)?)\b[^.,;]*$")


def unnamed(text: str) -> re.Match | None:
    """'no bottle is detected' without a sensor, unless a sensor is named right before it."""
    m = _NOBODY_SAID.search(text)
    return m if m and not re.search(r"\bsensor(?:\s+\d+)?\s+$", text[:m.start()]) else None


def what_is_missing(text: str) -> str:
    """What the user is asked for if the sensor could not be found, or an empty string."""
    m = unnamed(text)
    if not m:
        return ""
    thing = singular(m.group("thing") or "part")
    return (f"'{m.group()}' does not say which sensor detects the {thing}, and it is not clear from the other sentences. "
            f"Name the sensor, for example '{m.group()} by Sensor 1'.")


def name_the_sensors(instructions: list[ParsedInstruction], names: dict[str, str]) -> None:
    """Fills in the sensor where exactly one is said to detect the thing."""
    texts = [i.original for i in instructions]
    for at, inst in enumerate(instructions):
        m = unnamed(inst.original)
        found = _detectors(texts, singular(m.group("thing")), names) if m and m.group("thing") else {}
        if len(found) != 1:
            continue
        sensor, = found.values()
        said = parse_instruction(f"{inst.original[:m.end()]} by {sensor}{inst.original[m.end():]}")
        said.notes.append(f"'{m.group()}' is about {sensor}, the only sensor that is said to detect a {singular(m.group('thing'))}.")
        instructions[at] = said


def _detectors(texts: list[str], thing: str, names: dict[str, str]) -> dict[str, str]:
    """The sensors that are said to detect the thing, by their name in the program, with the words for them."""
    found: dict[str, str] = {}
    for text in texts:
        for e in find_entities(text, INPUT_LOOKUP):
            if "BUTTON" in e.canonical:
                continue
            before, after = text[:e.span[0]], text[e.span[1]:]
            label = re.search(r"\b(?:the|a)\s+([a-z]+)\s+$", before) or re.fullmatch(r"([a-z]+)", names.get(e.canonical, ""))
            sees = re.match(rf"{_SEES}(?P<thing>[a-z]+)", after)
            seen_by = _ABOUT.search(before) and any(
                singular(w.group()) == thing and re.match(_BY, before[w.start():]) for w in re.finditer(r"[a-z]+", before))
            if seen_by or sees and singular(sees.group("thing")) == thing or label and label.group(1) == thing:
                words = e.original if re.search(r"\d", e.original) else f"the {label.group(1) + ' ' if label else ''}{e.original}"
                found.setdefault(e.canonical, words)
    return found
