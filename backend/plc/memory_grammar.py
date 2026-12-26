"""Reads sentences that are about stored states themselves instead of about a device.

"Motor 1 must not restart after a power failure", "Keep the count when power is lost" and "Stop has
priority over Start" command nothing. They say how long a state is remembered and which command
wins, so they must not be taken for conditions or for start and stop commands.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

from .program_ir import MemoryRuleKind, MemoryScope
from .restart_grammar import read_kept_count, read_new_start, split_kept_count, split_new_start

_POWER = (
    r"(?:\bpower(?:[\s-]+(?:failures?|loss(?:es)?|outages?|cuts?|cycles?|cycling|interruptions?)"
    r"|\s+(?:(?:has|is|was|gets|comes|goes)\s+)*(?:been\s+)?"
    r"(?:lost|restored|back|interrupted|cut|returns?|returned|resumes|fails|failed|recovers|recovered|out))\b"
    r"|\b(?:after|at|on|during|following|through|over)\s+(?:(?:a|the|every|each|any)\s+)?power[\s-]?(?:up|down|on)\b"
    r"|\b(?:loss|return|restoration|interruption|failure|recovery)\s+of\s+(?:the\s+)?(?:power|supply)\b"
    r"|\bblackouts?\b|\b(?:plc|controller)\s+(?:restarts?|reboots?|is\s+(?:restarted|rebooted))\b)")
_ABOUT_POWER = re.compile(_POWER)

_NOT = r"\b(?:not|cannot|never|without|nothing|no)\b[^,.]*?"
_NOT_LOST = re.compile(rf"{_NOT}\b(?:lose|losing|lost|forget|forgotten|reset|clear(?:ed)?|affected)\b|\bsurvives?\b")
_NOT_RESUMED = re.compile(
    rf"{_NOT}\b(?:(?:re)?start(?:s|ed|ing)?|resume[sd]?|continue[sd]?|come|run|turn|switch|keep|retain(?:ed)?|remember(?:ed)?"
    r"|activated?|move)\b|\b(?:(?:must|may|should|can|will)\s+not|cannot)\s*$")
_CLEARED = re.compile(
    r"\b(?:keep|keeps|stay|stays|remain|remains|leave|be|is|are|turn|turns|switch|goes)\b[^,.]*?\boff\b"
    r"|\bfrom\s+(?:the\s+)?(?:beginning|start|first\s+step|step\s+(?:1|one))\b|\bnew\s+start\b"
    r"|\b(?:resets?|clears?|cleared|loses?|forgets?|stops?|stopped|idle|non[\s-]?retentive)\b")
_KEPT = re.compile(
    r"\b(?:resumes?|continues?|carr(?:y|ies)\s+on|remembers?|remembered|retain(?:s|ed)?|restores?|keeps?|kept|holds?|maintains?"
    r"|saves?|saved|restarts?(?:\s+(?:by\s+itself|automatically|on\s+its\s+own))?|starts?\s+again|retentive"
    r"|(?:stays?|remains?)\s+(?:on|running|active))\b|\b(?:same|previous|last)\s+(?:state|position|step|value|count)\b")
_CLAUSES = re.compile(r",|\b(?:but|and|while|whereas|although)\b")
# "continue where it stopped": how the state is described, not what should happen to it.
_WHERE = re.compile(r"\b(?:where|(?:in|at|with)\s+which|(?:that|which|it|they)\s+(?:was|were))\b[^,.]*")
# "... must stay off until Start is pressed again": the start button is only named as what has to come first.
_NEW_START = re.compile(r"\b(?:until|unless|without|before|only|again)\b")
_RETENTIVE = re.compile(r"\b(?P<non>non[\s-]?)?retentive\b|\bretain(?:s|ed|ing)?\b")

_SCOPES = (
    (MemoryScope.COUNTER, r"\b(?:count|counts|counter|counters|counted)\b"),
    (MemoryScope.TIMER, r"\b(?:timers?|delays?|elapsed)\b"),
    (MemoryScope.SEQUENCE, r"\b(?:sequence|cycle|process|position|steps?)\b"),
)

_BUTTON = r"(?:\s+(?:push\s*)?(?:button|command|signal|input|condition))?"
_WINNER = rf"(?:the\s+)?(?P<winner>stop|reset|start|set){_BUTTON}"
_BOTH = (r"(?:(?:if|when(?:ever)?)\s+(?:both\b[\w\s]*?|(?:the\s+)?(?:start|stop|set|reset)\b[\w\s]*?\band\b[\w\s]*?)"
         r"\s(?:are|is|come|occur|act|arrive)\b[\w\s]*?)")
_PRIORITY = re.compile(
    rf"(?:for\s+[\w\s]+?,\s*)?(?:{_BOTH},?\s*(?:then\s+)?)?"
    rf"(?:{_WINNER}\s+(?:(?:must|should|shall|will|always|has\s+to)\s+)*"
    r"(?:(?:have|has|take|takes|gets?|be|is)\s+(?:the\s+|a\s+)?(?:higher\s+|highest\s+)?(?:priority|precedence|dominant)|wins?|overrides?|dominates?)"
    rf"|(?:(?:give|gives|with|use)\s+)?(?:the\s+)?(?:priority|precedence)\s+to\s+(?:the\s+)?(?P<winner2>stop|reset|start|set){_BUTTON}"
    r"|(?:(?:use|make)\s+(?:it\s+|a\s+|the\s+latch\s+)?)?(?P<winner3>reset|stop|set|start)[\s-]+(?:priority|dominant|precedence)(?:\s+(?:latch|logic|circuit))?)"
    rf"(?:\s+(?:over\s+)?(?:the\s+)?(?:start|set|stop|reset){_BUTTON})?(?:\s+for\s+[\w\s]+?)?(?:,?\s*{_BOTH})?")

# "... until Stop is pressed, and it must not restart after a power failure": a rule of its own.
_OWN_SENTENCE = re.compile(
    rf",?\s+(?:and|but|with)\s+(?=(?:(?:it|they|{_WINNER})\s(?:(?!\b(?:and|but)\b)[^,.])*?(?:{_POWER}|\b(?:priority|precedence)\b)"
    r"|(?:priority|precedence)\s+to\b)(?:(?!\b(?:and|but)\b)[^,.])*$)")


@dataclass(frozen=True)
class Reading:
    kind: MemoryRuleKind | None = None  # None: about stored states, but not clear enough to act on
    scope: MemoryScope = MemoryScope.DEVICES
    problem: str = ""
    overrides_stop: bool = False
    button: str = ""  # see `NewStart`, like the next one
    after_stop: bool = False
    noun: str = ""  # see `KeptCount`, like the next one
    only_reset: bool = False


def split_rules(sentence: str) -> list[str]:
    """Separate a rule about memory from the command it was added to."""
    joint = _OWN_SENTENCE.search(sentence)
    parts = [sentence[:joint.start()], sentence[joint.end():]] if joint else split_new_start(sentence)
    return [rule for part in parts for rule in (not _ABOUT_POWER.search(part) and split_kept_count(part) or [part])]


def _keeps(text: str) -> bool | None:
    """Whether a state is kept (True) or lost (False) without power; None if the words do not say."""
    if _NOT_LOST.search(text):
        return True
    if _NOT_RESUMED.search(text) or _CLEARED.search(text):
        return False
    return True if _KEPT.search(text) else None


def is_retentive(text: str) -> bool:
    """Whether a command asks for a latch that keeps its state without power: "with a retentive latch"."""
    found = _RETENTIVE.search(text.lower())
    return bool(found) and not found.group("non")


def read_rule(text: str, signals: Iterable[str] = ()) -> Reading | None:
    """What a sentence says about stored states, or None if it is about something else.

    `signals` are the inputs it names. With them "retentive" only describes a latch, and a sentence about
    power is a mixture of a rule and a command, of which nothing may be lost.
    """
    signals = list(signals)
    text = text.lower().strip(" .")
    priority = _PRIORITY.fullmatch(text)
    if priority:
        winner = priority.group("winner") or priority.group("winner2") or priority.group("winner3")
        if winner in ("stop", "reset"):
            return Reading(MemoryRuleKind.RESET_PRIORITY)
        return Reading(overrides_stop=True, problem=(
            "Start cannot have priority over Stop: in the generated logic a stop or reset always wins, so that it works "
            "at any moment."))
    if not _ABOUT_POWER.search(text) and (new := read_new_start(text)):
        return Reading(MemoryRuleKind.NEW_START, button=new.button, after_stop=new.after_stop)
    if not _ABOUT_POWER.search(text) and (kept := read_kept_count(text)):
        return Reading(MemoryRuleKind.KEEP_COUNT, MemoryScope.COUNTER, button=kept.button, noun=kept.noun, only_reset=kept.only_reset)
    if not _ABOUT_POWER.search(text) and (signals or not _RETENTIVE.search(text)):
        return None
    if any(not s.startswith("START_BUTTON") for s in signals):
        return Reading(problem="It mixes a command with what should happen after a power failure. Use two sentences.")
    rest = _WHERE.sub(" ", _ABOUT_POWER.sub(" ", text))
    scope = next((scope for scope, words in _SCOPES if re.search(words, rest)), MemoryScope.DEVICES)
    if signals:
        # "may only restart when Start is pressed" keeps nothing; "resume when Start is pressed" says two things.
        clear = _NEW_START.search(rest)
        verdicts = {False} if clear else set()
    else:
        verdicts = {v for v in map(_keeps, _CLAUSES.split(rest)) if v is not None}
        if True in verdicts and re.search(r"\b(?:only|except)\b", rest):
            verdicts = set()  # "only Motor 1 may resume": what about the others?
    if len(verdicts) == 1:
        return Reading(MemoryRuleKind.RETAIN if verdicts == {True} else MemoryRuleKind.NON_RETAIN, scope)
    return Reading(scope=scope, problem="It is not clear what should happen after a power failure. Use one sentence per device: "
                                        "'Motor 1 must not restart after a power failure' or 'Motor 1 must resume after a "
                                        "power failure'.")
