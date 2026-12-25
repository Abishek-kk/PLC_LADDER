"""Bind each command in an instruction to its own targets, conditions and delay.

ParsedInstruction holds flat lists of devices and actions; this recovers which
condition governs which action on which device, using positions in the sentence.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from itertools import product

from . import condition_grammar as grammar
from .dictionary import (
    ACTIONS_START, ACTIONS_STOP, DEVICE_VERBS, FAULT_INPUTS, INPUT_LOOKUP, LATCHING_PATTERNS, OUTPUT_LOOKUP,
)
from .expressions import Device, FALSE, paths, substitute, to_text
from .parser import (
    ParsedInstruction, _normalize_number_words_for_time, button_words, find_durations, find_entities, find_timer,
)
from .program_ir import ActionType, SignalState


@dataclass(frozen=True)
class Fact:
    """A device being in a state, as stated in the text."""
    device: str
    state: SignalState = SignalState.ON
    transition: bool = False
    text: str = ""
    completed: bool = False  # "once drilling is completed": the end of the device's own run
    edge: str | None = None  # "on the rising edge of ...": RISING or FALLING


FactTrigger = list[list[Fact]]


@dataclass(eq=False)
class Delay:
    seconds: float | None
    timer_type: str
    text: str


@dataclass(eq=False)
class Command:
    action: ActionType
    phrase: str
    start: int
    end: int
    targets: list[str] = field(default_factory=list)
    noun: str = ""  # "timer", "counter" or "sequence" when a RESET names one instead of a device
    trigger: FactTrigger = field(default_factory=list)
    delay: Delay | None = None
    counted: bool = False
    notes: list[str] = field(default_factory=list)
    root: Command | None = None  # "start A, then B": B's command points at A's, which owns the verb
    run_time: bool = False  # "run it for 5 seconds": the stop at the end of the device's own run
    permissive: str = ""  # "must only run if ...": "run" (needed all the time) or "start" (needed to start)


@dataclass(eq=False)
class Hold:
    start: int
    end: int
    targets: list[str] = field(default_factory=list)
    while_trigger: FactTrigger = field(default_factory=list)
    latched: bool = True
    released: list[str] = field(default_factory=list)  # "after releasing Start": buttons the hold outlasts


@dataclass
class Binding:
    commands: list[Command] = field(default_factory=list)
    holds: list[Hold] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    unclaimed: list[str] = field(default_factory=list)  # devices named without a usable command
    hold_is_condition: bool = False  # "if the sensor remains active": the sensor stays on, not the output


@dataclass
class _Mention:
    start: int
    end: int
    devices: list[str]
    is_input: bool
    fact: Fact | None = None
    clause_start: int = 0
    marker: str = ""
    has_predicate: bool = False
    base_off: bool = False      # the state word without any 'not' in front of it
    not_together: bool = False  # "A and B are not both active"
    edge: str | None = None


_ON_WORDS = (
    r"on|active|activated|activates|pressed|pushed|hit|clicked|triggered|triggers|tripped|trips|detected|detects|"
    r"detecting|running|runs|operating|operates|working|works|started|starts|energi[sz]ed|enabled|"
    r"blocked|held|reached|reaches|made|present|true"
)
_OFF_WORDS = (
    r"off|inactive|released|releases|deactivated|deactivates|stopped|stops|de-?energi[sz]ed|disabled|"
    r"clear|cleared|clears|lost|loses|finished|finishes|completed|completes|idle|absent|missing|false"
)
_CONTEXT_WORDS = (  # their meaning depends on the device, see _context_word_is_off
    r"open(?:ed|s)?|close[ds]?|shut|high|full|filled|above|low|empty|drained|below|healthy|normal|ok|okay"
)
_BARE_ON, _BARE_OFF = r"start|run|operate|activate", r"stop|finish|complete|deactivate"
_COMPLETED_WORDS = {"finished", "finishes", "finish", "completed", "completes", "complete"}
_EVENT_WORDS = {"stopped", "stops", "stop", "started", "starts", "start"} | _COMPLETED_WORDS
_BECOMES = re.compile(r"\b(?:turns?|switches|goes|becomes?|gets?)\b")
_AUX = (
    r"(?:(?:is|are|was|were|be|has|have|been|being|gets?|becomes?|goes|remains?|stays?|turns?|"
    r"switches|shuts|does|do|did|also|currently|now|still|both|again|fully|completely)\s+)*"
)


def _predicate(on: str, off: str) -> re.Pattern:
    return re.compile(
        rf"\s+{_AUX}(?P<neg>not\s+|no\s+longer\s+)?(?P<jointly>(?:both|all)\s+)?(?:(?:being|be|been|yet)\s+)?"
        rf"(?:(?P<context>{_CONTEXT_WORDS})|(?P<off>{off})|(?P<on>{on}|detect|activate|turn\s+on))\b"
    )


def _context_word_is_off(word: str, device: str, is_input: bool) -> bool:
    """A door switch is made when closed, a valve is energised when open, a tripped overload is ON."""
    if word.startswith("open"):
        return is_input
    if word.startswith(("close", "shut")):
        return not is_input
    if word in ("low", "empty", "drained", "below"):
        return not device.startswith("LEVEL_LOW")
    if word in ("healthy", "normal", "ok", "okay"):
        return re.sub(r"_\d+$", "", device) in FAULT_INPUTS
    return False


_PREDICATE = _predicate(_ON_WORDS, _OFF_WORDS)
_OUTPUT_PREDICATE = _predicate(f"{_ON_WORDS}|{_BARE_ON}|set|latched", f"{_OFF_WORDS}|{_BARE_OFF}|reset|unlatched")

_UNKNOWN_STATE = re.compile(
    r"\s+(?:is|are|was|were|becomes?|gets?|goes|remains?|stays?)\s+(?P<neg>not\s+|no\s+longer\s+)?(?P<word>[a-z]+)\b"
    r"|\s+(?P<verb>(?!is\b|as\b|has\b|this\b|its\b)[a-z]{3,}s)\b")

# "Sensor 1 is active but Sensor 2 is not": the state word of the condition before it still applies.
_ELLIPSIS = re.compile(r"\s+(?:is|are|does|has)(?P<neg>\s+not)?(?=\s*(?:$|[,.)]|\b(?:and|or|but|when|if|then)\b))")

# "all sensors are active" without saying which sensors there are.
_SEVERAL = re.compile(r"(?:limit\s+)?(?:sensors|switches)\b(?!\s*\d)")

_PLURAL = re.compile(r"[a-z]+\s+(?:sensors|switches|buttons)\b(?!\s*\d)")
_LISTED = re.compile(r"\b([a-z]+)\s*(?:,|,?\s+(?:and|or|nor))\s+(?:the\s+)?$")

_UNREAD_STATE = re.compile(r"\s+(?:has|have|had|does|do|did|will|would|cannot|can|may|might)\b")

_EDGE = r"(?P<dir>rising|positive|leading|falling|negative|trailing)(?:[\s-](?:going\s+)?(?:edge|transition))"
_EDGE_BEFORE = re.compile(
    rf"\b(?:there\s+is\s+)?(?:(?:the|a|an|each|every)\s+)?{_EDGE}\s+(?:of|on|from|at)\s+(?:the\s+)?(?:signal\s+(?:of|from)\s+)?$")
_EDGE_AFTER = re.compile(rf"\s+(?:(?:has|gives|sees|shows)\s+)?(?:(?:a|the)\s+)?(?:signal\s+)?{_EDGE}\b")
_CHANGES = r"\s+(?:signal\s+)?(?:has\s+)?(?:changes?d?|goes|switche[sd]|transitions?(?:ed)?|turns|turned|moves|moved)\s+"
_LEVEL = r"(?:(?P<{0}on>on|active|high|1|true)|off|inactive|low|0|false)\b"
_CHANGE = re.compile(rf"{_CHANGES}(?:state\s+)?from\s+{_LEVEL.format('from_')}\s+to\s+{_LEVEL.format('to_')}")
_VAGUE_CHANGE = re.compile(r"\s+(?:signal\s+)?(?:changes|toggles)\b(?:\s+(?:its\s+)?state)?")

_MARKER = re.compile(
    r"\b(?:only\s+)?(when(?:ever)?|as\s+soon\s+as|once(?!\s+(?:to|and|then)\b|\s*[,.])|provided\s+that|given\s+that|in\s+case|upon|if|"
    r"while|during|as\s+long\s+as|until|till|unless|except\s+when|except\s+if|after)\b"
)
_UNTIL = {"until", "till"}
_UNLESS = {"unless", "except when", "except if"}
_WHILE = {"while", "during", "as long as"}
_IF = {"when", "whenever", "if", "provided that", "given that"}

_TRIGGER_VERB = r"(?:(?:press|push)(?:ing)?\s+and\s+hold(?:ing)?(?:\s+down)?|(?:press|push|hit|click|activate)(?:e?s|ed|ing)?)"
_TRIGGER_WORDS = re.compile(rf"\b(?:{_TRIGGER_VERB}|releas(?:e|es|ed|ing)|wait)\b")
_LEAD_IN = re.compile(rf"(?:\b{_TRIGGER_VERB}\s+(?:of\s+)?)?(?:\b(?:the|a|an)\s+|(?<![a-z]){grammar.LEADING})*$")
_RELEASE = re.compile(r"\breleas(?:e|es|ed|ing)\s+(?:the\s+)?$")
_AFTER_RELEASE = re.compile(r"\bafter\s+releasing\s+(?:the\s+)?$")
# "it stays on after Start is released": says that the output is held, not when something happens.
_STAYS_AFTER = re.compile(r"\b(?:stay|remain|keep|continue|hold|latch|runn?)(?:s|ing|ed)?\b[^.]*"
                          r"\b(?:(?:even\s+)?(?:after|when|once|if)|although|though)\s+(?:the\s+)?$")
_OWN_CLAUSE = re.compile(r"\s+(?:then\s+|also\s+)?(?!is\b|has\b|was\b)[a-z]+s\b(?:\s+(?:on|off))?\s+(?:when|if|once|after|as\s+soon\s+as)\b")
# "it stays on once started"
_ONCE_ON = re.compile(r"\s+(?:(?:i|you|we|the\s+operator)\s+)?(?:lets?|letting)\s+go\b|\s+(?:it\s+(?:is|has(?:\s+been)?)\s+)?(?:started|running|on|activated|energi[sz]ed)\b\s*(?:$|[,.])")
_LET_GO = re.compile(r"\s+(?:(?:is|has\s+been|gets)\s+)(?:released|let\s+go|no\s+longer\s+(?:pressed|held))\b")
# "a product is detected by | Sensor 1", "there is no object at | Sensor 1"
_DETECTED_BY = re.compile(
    r"\b(?:there\s+is\s+)?(?P<amount>no|a|an|any)\s+(?!(?:and|or|rising|falling|positive|negative)\b)[a-z-]+\s+"
    r"(?:is\s+)?(?:(?:present|detected|seen|sensed)\s+)?(?:at|by|in\s+front\s+of)\s+(?:the\s+)?$")
# "detects | a box", "detects | no product"
_DETECTED = re.compile(r"\s+(?:(?P<none>no|nothing)|a|an|any|the)\b(?:\s+(?!(?:and|or|but|when|if|then)\b)[a-z-]+"
                       r"(?:\s+[a-z-]+(?=\s*(?:[,.)]|$|\b(?:and|or|but)\b)))?)?")
_UNKNOWN_QUANTITY = re.compile(r"\b(?:number|most|some|several|majority|half|many|few)\s+of\b")
_ONLY_THIS = re.compile(r"\bonly\s+(?:the\s+)?$")  # "when only Sensor 1 is active": which others must be off?
_NEGATION = re.compile(r"\b(?:not|no|none|neither|nor|never|nothing|without|except|unless)\b")
_GERUND_FACT = re.compile(
    r"\b(starting|activating|running|turning\s+on|stopping|deactivating|turning\s+off)\s+(?:the\s+)?$")
_NEGATED = re.compile(
    r"(?:\bnot|\bcannot|\bnever|n't)\s+(?:be\s+)?(?:\w+ly\s+)?"
    r"(?:(?:allow|let|permit)(?:ted|ed)?\s+(?:(?!and\b|but\b|then\b)[\w-]+\s+){0,5}?)?$")
_MODAL = re.compile(r"\s+(?:should|must|will|shall|can|has\s+to|have\s+to|needs?\s+to)\s+(?:to\s+)?(?:then\s+|also\s+|\w+ly\s+)?")
# "Motor 1 must only run if S", "Motor 1 can start only when S": a requirement, not a command to start.
_ONLY_IF = re.compile(
    r"\bonly\s+(?:be\s+)?(?:allowed\s+to\s+)?(?:\w+\s+on|start(?:ed)?|run|operate|work)\b(?=.*?\b(?:if|when|while)\b)"
    r"|\b(?:start(?:ed)?|run|runs|operate|operates|work|works|turn(?:ed)?\s+on)\s+only\s+(?:if|when|while)\b")
_THEN = re.compile(r"\b(?:then|next|after\s+that|afterwards|before)\b")
_ACTIVITY_END = re.compile(
    r"\b(?:once|when|after|as\s+soon\s+as)\s+(?:the\s+)?(?P<activity>[a-z]+ing)\s+"
    r"(?:(?:process|operation|cycle|time)\s+)?(?:is\s+|has\s+(?:been\s+)?|gets\s+)?"
    r"(?:completed?|completes|finish(?:ed|es)|done|over|ends?|ended|stops|stopped)\b")
_BUTTON_PRESS = re.compile(r"\b(?:press|push|hit|click)(?:es|ed|ing)?\b(?:\s+[\w-]+){0,3}")
_NUMBER = re.compile(r"\b\d+(?:\.\d+)?\b")

_HOLD_BEFORE = re.compile(
    r"\b(?:keep|keeps|keeping|maintain|maintaining|hold|holding|leave|leaves|leaving)\b(?P<subject>.{0,40}?)"
    r"\b(?:running|on|active|energi[sz]ed|operating|open|extended|clamped)\b")
_HOLD_AFTER = re.compile(
    r"\b(?:continues?|stays?|remains?)\b.{0,20}?\b(?:to\s+run|running|on|active|energi[sz]ed|operating)\b")
_HOLD_WORDS = re.compile("|".join(LATCHING_PATTERNS[:9] + [r"\bretentive\b"]))
_NOT_HELD = re.compile(r"\b(?:not|never|without)\s+(?:\w+ly\s+)?$")  # "must not keep running"
_LATCH_NOUN = re.compile(r"\b(?:a|an|the|with|using|by|in|self)[\s-]+$")
_PASSIVE_GAP = re.compile(r"\s+(?:(?:both|also|then|\w+ly)\s+)?")


def _gerund(word: str) -> str:
    if word in ("stop", "begin", "run"):
        return word + word[-1] + "ing"
    return (word[:-1] if word.endswith("e") else word) + "ing"


def _verb_pattern(phrases: list[str]) -> str:
    forms = set()
    for phrase in phrases:
        first, _, rest = phrase.partition(" ")
        tail = r"\s+" + r"\s+".join(rest.split()) if rest else ""
        variants = {first, first + "s", _gerund(first)}
        forms |= {re.escape(v) + tail for v in variants}
    return "|".join(sorted(forms, key=len, reverse=True))


_OBJECT = r"\s+(?!on\b|off\b|down\b)(?:(?!on\b|off\b|down\b|and\b|when\b|if\b)[\w-]+\s+){1,5}?"
# "set Motor 1", "clear it": words that are also nouns and states, so as commands they need a device right after them.
_SOME_OUTPUT = r"\s+(?:(?:the|both|all)\s+)*(?:(?:[\w-]+\s+){0,2}?(?:" + "|".join(
    re.escape(word) for word, _ in OUTPUT_LOOKUP) + r")s?(?:\s+\d+)?|it|them|both)"
_STATE = r"(?:latch|memory|state|flag|bit|seal[\s-]?in)"
_CLAUSE_END = rf"(?:\s+{_STATE})?" r"(?=\s*(?:$|[,.]|\b(?:and|or|then|when|whenever|if|once|after|as|while|until|unless|upon|by|with|only)\b))"
_STATE_NOUN = (r"(?:\s+(?:the|its|this|that|all|any|every|entire|whole|complete|full|current|sequence|internal|stored|memory|step|"
               r"running|run|active))*\s+(?:timers?|delays?|countdown|counter|count|sequence|cycle|process|everything|states?|steps|"
               r"memory|flags|bits|latch(?:es)?)\b")
_SWITCHED_ON = r"(?:(?:turned|switched|powered)\s+on|started|activated|energi[sz]ed|enabled)"
_SWITCHED_OFF = r"(?:(?:turned|switched|powered|shut)\s+(?:off|down)|stopped|deactivated|de-?energi[sz]ed|disabled)"
_BY_OR_WHEN = r"\s*(?:,\s*)?\b(?:by|with|using|when|whenever|if|once|as\s+soon\s+as|after|while|only|unless|\d+)\b"
_VERBS = re.compile(
    rf"\b(?:(?P<block>(?:prevent|inhibit|block)(?:s|ing)?\b(?:.{{1,40}}?\bfrom\s+(?:starting|running|turning\s+on))?)"
    rf"|(?P<reset>reset(?:s|ting)?)"
    rf"|(?P<cancel>(?:cancel|abort)(?:s|l?ing)?)"
    rf"|(?P<latch>latch(?:es)?(?!\s+(?:circuit|logic|relay|contact|rung|function)\b))"
    rf"|(?P<unlatch>unlatch(?:es|ing)?|(?:(?:is|are|be|gets?)\s+)?unlatched{_CLAUSE_END})"
    rf"|(?P<latched>(?:is|are|be|gets?)\s+latched(?:\s+(?:on|in))?{_CLAUSE_END})"
    rf"|(?P<not_held>(?:not|never)\s+(?:keep|stay|remain|continue)(?:\s+to|\s+(?:it|(?:the\s+)?[\w-]+(?:\s+\d+)?))??\s+(?:run|running|on|active|energi[sz]ed))"
    # "Motor 1 is started by S1 and stopped by S2": the second one is only read after a first one, see _find_verbs.
    rf"|(?P<passive_on>(?:(?:is|are|be|gets?)\s+|(?<=\band\s)|(?<=\bthen\s)|(?<=\bbut\s)){_SWITCHED_ON}(?={_BY_OR_WHEN}))"
    rf"|(?P<passive_off>(?:(?:is|are|be|gets?)\s+|(?<=\band\s)|(?<=\bthen\s)|(?<=\bbut\s)){_SWITCHED_OFF}(?={_BY_OR_WHEN}))"
    rf"|(?P<phrasal_on>(?:turn|switch|power|set)(?:s|es|t?ing)?{_OBJECT}on)"
    rf"|(?P<phrasal_off>(?:turn|switch|power|shut|set)(?:s|es|t?ing)?{_OBJECT}(?:off|down))"
    rf"|(?P<set>set(?:s|ting)?(?={_SOME_OUTPUT}{_CLAUSE_END})|(?:is|are|be|gets?)\s+set{_CLAUSE_END})"
    rf"|(?P<clear>clear(?:s|ing)?(?={_SOME_OUTPUT}{_CLAUSE_END}|{_STATE_NOUN}))"
    rf"|(?P<stop>{_verb_pattern(ACTIONS_STOP)})"
    rf"|(?P<start>{_verb_pattern(ACTIONS_START)}))\b"
)
_VERB_ACTIONS = {
    "block": ActionType.INHIBIT, "reset": ActionType.RESET, "cancel": ActionType.TURN_OFF,
    "phrasal_on": ActionType.TURN_ON, "start": ActionType.TURN_ON, "latch": ActionType.TURN_ON,
    "passive_on": ActionType.TURN_ON, "passive_off": ActionType.TURN_OFF,
    "set": ActionType.TURN_ON, "clear": ActionType.RESET, "latched": ActionType.TURN_ON, "not_held": ActionType.TURN_OFF,
    "phrasal_off": ActionType.TURN_OFF, "stop": ActionType.TURN_OFF, "unlatch": ActionType.TURN_OFF,
}


_DELAY_NOUN = r"(?:the|this|that|its|all|any)\s+(?:the\s+)?(?:timers?|delays?|countdown|sequence|cycle)\b"
# A delay mentioned only to cancel it, or to say "during the delay", is not a new timer.
_DELAY_REFERENCE = re.compile(
    rf"\b(?:reset\w*|cancel\w*|abort\w*|during|while\s+in)\s+{_DELAY_NOUN}")
_RESET_NOUN = re.compile(
    r"\s+(?:(?:the|its|this|that|all|any|every|entire|whole|complete|full|current|sequence|internal|stored|memory|step|active)\s+)*"
    r"(timers?|delays?|countdown|counter|count|sequence|cycle|process|everything|states?|steps|memory|flags|bits|latch(?:es)?)\b")
_RESET_NOUNS = {"timer": "timer", "delay": "timer", "countdown": "timer", "timers": "timers", "delays": "timers",
                "counter": "counter", "count": "counter", "latch": "latch", "state": "latch"}
_CLEARS = ("reset", "clear", "cancel", "abort")
_WHOLE_PROCESS_VERBS = (*_CLEARS, "stop", "restart", "halt", "shut", "turn off", "switch off")
# "clear the latch of Motor 1": the stored state of a device is what holds the device.
_STATE_OF = re.compile(r"\s+(?:(?:the|stored|memory|internal|latched|run|running)\s+)*"
                       r"(?:latch|memory|states?|flag|bit|seal[\s-]?in)\s+(?:of|for|on)\b")
# "reset the alarm latch": here "latch" is the stored state of the alarm, not a command.
_STORED_STATE = re.compile(rf"\b(?:reset|clear)(?:s|t?ing)?\s+(?:the\s+)?(?:[\w-]+\s+){{1,3}}?{_STATE}\b")
# "restart the entire process": a sentence about the sequence, not a trigger for the next device.
WHOLE_PROCESS = re.compile(
    r"\b(?:reset|clear|cancel|abort|stop|restart|repeat)(?:s|ting|ling|ing)?\s+"
    r"(?:(?:the|its|this|that|all|entire|whole|complete|full|current|internal|stored|memory)\s+)*"
    r"(?:sequence|cycle|process|states|steps|memory|flags|bits|latches)\b"
    r"|\brepeat(?:s|ing)?\b|\bkeep\s+(?:alternating|cycling)\b")
# "start the gizmo": an object that is neither a known device nor a word for the machine as a whole.
_UNKNOWN_OBJECT = re.compile(
    r"\s+(?:the|a|an)\s+(?!(?:whole|entire|full|automatic|production|next|same|timers?|delay|countdown|count|counter|"
    r"counting|process|sequence|cycle|machine|system|operation|line|program|plant|unit|equipment|job|work|step|"
    r"button|switch|outputs?|devices?|other|others|rest|two|three|above|following|\d+)\b)[a-z]+")
# "to lower the gate": a purpose whose verb and object are both unknown.
_UNKNOWN_PURPOSE = re.compile(rf"\bto\s+[a-z]+{_UNKNOWN_OBJECT.pattern}")
# "stop the conveyor and paint the cylinder": a verb outside the vocabulary between two devices.
_UNKNOWN_VERB = re.compile(
    r"(?:\band|\bthen|,)\s+(?!(?:and|then|also|both|all|only|with|of|in|on|off|for|to|by|or|from|not|finally|next|"
    r"after|before|when|while|if|once|until|\w+ly)\b)(?P<verb>[a-z]+)\s+(?:the|a|an|it)\b")
# "... and the door is closed": a condition about something that is not a known device.
_UNKNOWN_CLAUSE = re.compile(
    rf"(?:{_MARKER.pattern}|\b(?:and|or|but|nor))\s+(?:(?:if|when|also|only|both|either)\s+)*"
    r"(?P<clause>there\s+(?:is|are)\s+(?:not\s+)?(?:(?:no|a|an|any|enough)\s+)?[a-z]+|(?:(?:the|a|an)\s+)?(?!(?:it|they|this|that|these|those|which|there|everything|all|both|then|not|"
    r"nothing|process|sequence|cycle|system|machine|program)\b)[a-z][\w-]*(?:\s+(?!(?:is|are|and|or|when|if|then)\b)[\w-]+){0,2}"
    r"\s+(?:is|are|was|has\s+been|becomes|gets)\s+(?:not\s+|no\s+longer\s+)?[a-z]+)\b")
# The same in front of the first verb: "paint the cylinder and start the pump".
_UNKNOWN_VERB_BEFORE = re.compile(
    r"(?:^|,|\band\b|\bthen\b)\s*(?!(?:and|then|also|both|all|only|with|of|in|on|off|for|to|by|or|from|not|finally|next|"
    r"after|before|when|while|if|once|until|unless|keep|let|allow|make|have|cause|press|push|\w+ly)\b)"
    r"(?P<verb>[a-z]+)\s+(?:the|a|an)\s+(?:[\w-]+\s+){0,2}$")
_FILLER = re.compile(
    r"\b(?:the|a|an|and|also|then|next|finally|afterwards|after|that|immediately|automatically|only|both|all|"
    r"delay|delayed|by|for|of|with|simultaneously|together|please|turned|switched|is|are|should|must|will|be|first)\b")


def _device_verbs(text: str, mention: _Mention) -> list[tuple[int, int, ActionType]]:
    """Verbs such as 'close the valve' whose action depends on the device they apply to."""
    on, off = DEVICE_VERBS.get(re.sub(r"_\d+$", "", mention.devices[0]), ([], []))
    found = []
    for words, action in ((on, ActionType.TURN_ON), (off, ActionType.TURN_OFF)):
        if not words:
            continue
        verbs = _verb_pattern(words)
        found += [(m.start(1), m.end(1), action) for m in re.finditer(
            rf"\b({verbs})\s+(?:(?:the|a|an)\s+\w+\s+(?:with|using)\s+)?(?:(?:the|a|an|both|all)\s+)*(?=\S)", text)
            if re.fullmatch(r"(?:(?!(?:and|or|then|when|if)\b)[\w-]+\s+){0,2}", text[m.end():mention.start])
            and m.end() <= mention.start
            and not (m.group(1).endswith("ing") and re.search(r"\b(?:the|a|an)\s+$", text[:m.start()]))]
        subject = re.compile(rf"(?:{_MODAL.pattern}|\s+)({verbs})\b").match(text, mention.end)
        if subject:
            found.append((subject.start(1), subject.end(1), action))
            rest = re.compile(rf".*?\band\s+(?:then\s+)?({_verb_pattern(on + off)})\b(?=\s+(?:when|if|once|after)\b)")
            second = rest.match(text, subject.end())
            if second:
                word = second.group(1)
                other = ActionType.TURN_ON if re.fullmatch(_verb_pattern(on), word) else ActionType.TURN_OFF
                found.append((second.start(1), second.end(1), other))
    return found


def bind(inst: ParsedInstruction, implicit: list[Fact] | None = None,
         activities: dict[str, str] | None = None) -> Binding:
    """`implicit` holds the device states this instruction follows on from ("then ...").

    `activities` maps words such as "drilling" to the device that does it.
    """
    return _Binder(inst, implicit or [], activities or {}).run()


def looks_like_command(text: str) -> bool:
    """Whether a sentence asks for something, as opposed to being filler."""
    return bool(_VERBS.search(text) or find_durations(_normalize_number_words_for_time(text)))


class _Binder:
    def __init__(self, inst: ParsedInstruction, implicit: list[Fact], activities: dict[str, str]):
        self.inst = inst
        self.implicit = implicit
        self.activities = activities
        self.run_times: list[tuple[list[str], Delay]] = []
        self.text = _normalize_number_words_for_time(inst.original.lower())
        self.problems: list[str] = []
        self.trailing_delays: set[int] = set()  # ids of delays stated after their command
        self.held_fact: Fact | None = None
        self.assumed_states: dict[str, str] = {}
        self.reading_notes: list[str] = []
        self.unclaimed: list[str] = []

    def run(self) -> Binding:
        self.durations = find_durations(self.text)
        mentions = self._find_mentions()
        self.facts = [m for m in mentions if m.fact]
        self.objects = [m for m in mentions if not m.fact]
        self.holds = self._find_holds()
        self.verbs = self._find_verbs()
        self._assign_targets()
        self._drop_empty_verbs()

        owned = self._assign_facts()
        delays = self._assign_delays()
        commands = self._resolve_triggers(owned, delays)
        commands = self._fallback_commands(commands, owned, delays)
        self._attach_implicit(commands)
        self._check_unread(commands)
        self._attach_counter(commands)
        self._note_assumed_states(commands)
        words = [m for p in LATCHING_PATTERNS for m in re.finditer(p, self.text)]
        about_condition = bool(words) and all(
            any(f.start < w.end() and w.start() < f.end for f in self.facts) for w in words)
        return Binding(commands, [h for h in self.holds if h.latched and h.targets],
                       self.problems, self.unclaimed, about_condition)

    # -- mentions ------------------------------------------------------

    def _find_mentions(self) -> list[_Mention]:
        inputs = {e.canonical for e in self.inst.inputs}
        outputs = {e.canonical for e in self.inst.outputs}
        raw_inputs = find_entities(self.text, INPUT_LOOKUP)
        raw_outputs = [
            o for o in find_entities(self.text, OUTPUT_LOOKUP)
            if not any(i.span[0] <= o.span[0] and o.span[1] <= i.span[1] for i in raw_inputs)
        ]
        self.raw = [e.span for e in raw_inputs + raw_outputs]
        mentions = [_Mention(*e.span, self._enriched(e, raw_inputs), True) for e in raw_inputs]
        mentions += [_Mention(*e.span, self._enriched(e, raw_outputs), False) for e in raw_outputs]
        mentions += self._inferred_mentions()
        mentions.sort(key=lambda m: m.start)
        self.let_go = [m for m in mentions if _AFTER_RELEASE.search(self.text[:m.start])
                       or m.is_input and _LET_GO.match(self.text, m.end) and self._stays_on_until(m.start)]
        mentions = [m for m in mentions if m not in self.let_go]

        self._classify_facts(mentions, inputs - outputs)
        self._add_activity_ends(mentions)
        self._add_pronouns(mentions)
        placed = {d for m in mentions + self.let_go for d in m.devices}
        for name in [e.canonical for e in self.inst.inputs if e.canonical not in placed]:
            mentions.insert(0, _Mention(0, 0, [name], True, Fact(name, text=name.lower())))
        self.unplaced = [e.canonical for e in self.inst.outputs
                         if e.canonical not in placed and "(resolved: it)" not in e.original]
        return mentions

    def _stays_on_until(self, at: int) -> bool:
        hold = _STAYS_AFTER.search(self.text[:at])
        return bool(hold) and not _NOT_HELD.search(self.text[:hold.start()])

    def _enriched(self, entity, siblings) -> list[str]:
        """Map a raw mention to the device identities the enrichment stage settled on."""
        known = self.inst.inputs + self.inst.outputs
        names = [e.canonical for e in known]
        dependency = self.inst.depends_on_output
        same_text = [e.canonical for e in known if e.original.split("(")[0].strip().lower() == entity.original]
        if len(set(same_text)) > 1:
            index = [s.span for s in siblings if s.original == entity.original].index(entity.span)
            return [same_text[min(index, len(same_text) - 1)]]
        if same_text:
            return same_text[:1]
        if entity.canonical in names or entity.canonical == dependency:
            return [entity.canonical]
        if re.search(r"\b(?:both|all)\s+(?:the\s+)?$", self.text[:entity.span[0]]):
            group = [e.canonical for e in known
                     if re.search(r"\(resolved: (?:both|all)\)", e.original) and entity.canonical in e.canonical]
            if group:
                return list(dict.fromkeys(group))
        first = f"{entity.canonical}_1"
        return [first] if first in names or first == dependency else [entity.canonical]

    def _inferred_mentions(self) -> list[_Mention]:
        found = []
        for e in self.inst.inputs:
            if "(inferred" not in e.original:
                continue
            word = {"START_BUTTON": "start", "STOP_BUTTON": "stop", "RESET_BUTTON": "reset"}.get(e.canonical)
            spans = button_words(self.text, word) if word else [
                m.span() for m in re.finditer(r"\bdetect\w*", self.text)]
            found += [_Mention(start, end, [e.canonical], True) for start, end in spans]
        return found

    def _classify_facts(self, mentions: list[_Mention], input_only: set[str]) -> None:
        """Decide which mentions describe a condition rather than the object of a command."""
        previous: _Mention | None = None
        for m in mentions:
            self._find_edge(m)
            detected = None if m.edge or not m.is_input else _DETECTED_BY.search(self.text[:m.start])
            if detected:
                m.start = detected.start()
            before = self.text[:m.start]
            lead = _LEAD_IN.search(before)
            m.clause_start = lead.start()
            marker = None
            for candidate in _MARKER.finditer(before):
                marker = candidate
            pattern = _PREDICATE if m.is_input else _OUTPUT_PREDICATE
            predicate = None if m.edge or detected else pattern.match(self.text, m.end)
            gerund = _GERUND_FACT.search(before)
            governed = bool(marker) and not self.text[marker.end():(gerund or lead).start()].strip()
            linked = bool(previous and previous.fact
                          and grammar.LINK.fullmatch(self.text[previous.end:m.start]))
            if linked and not m.is_input and previous.has_predicate \
                    and not re.search(r"\b(?:and|or|nor|but|unless)\b", self.text[previous.end:m.start]):
                linked = False  # "when Sensor 1 activates, the pump starts": a new clause
            if linked and not m.is_input and predicate and _OWN_CLAUSE.match(self.text, m.end):
                linked = False  # "..., and Motor 2 starts when Motor 1 stops": a command with its own condition
            if governed:
                m.clause_start = marker.start()
                m.marker = re.sub(r"\s+", " ", marker.group(1))
            elif linked:
                m.marker = previous.marker
                m.clause_start = previous.clause_start

            ellipsis = _ELLIPSIS.match(self.text, m.end) if linked and previous.has_predicate and not predicate else None
            is_fact = m.is_input or m.edge or m.devices[0] in input_only or (
                governed and (predicate or gerund or m.marker == "after")) or (linked and (predicate or ellipsis))
            if m.is_input and predicate and self._commands_something(mentions, m, predicate):
                predicate = None
            if not is_fact and (governed or linked):
                is_fact = self._shares_later_predicate(mentions, m)
            if is_fact:
                self._set_fact(m, predicate, gerund if governed else None, previous if linked else None, ellipsis)
                if detected:
                    m.has_predicate = True
                    if detected.group("amount") == "no":
                        m.fact = replace(m.fact, state=SignalState.OFF)
                previous = m

        for i in range(len(mentions) - 2, -1, -1):
            a, b = mentions[i], mentions[i + 1]
            if a.fact and b.fact and not a.has_predicate \
                    and grammar.LINK.fullmatch(self.text[a.end:b.start]):
                a.fact = replace(a.fact, state=b.fact.state, transition=b.fact.transition)
                a.base_off = b.base_off

        for m in [m for m in mentions if m.fact and len(m.devices) > 1]:
            others = [replace(m, devices=[d], fact=replace(m.fact, device=d)) for d in m.devices[1:]]
            m.devices = m.devices[:1]
            at = mentions.index(m) + 1
            mentions[at:at] = others

    def _commands_something(self, mentions: list[_Mention], m: _Mention, predicate: re.Match) -> bool:
        """In 'the emergency stop stops the pump', 'stops' is a command, not the button's state."""
        verb = next((v for v in _VERBS.finditer(self.text, predicate.start())
                     if v.start() < predicate.end() <= v.end()), None)
        if not verb or predicate.group("neg"):
            return False
        if verb.lastgroup == "clear" and (m.marker or not verb.group().endswith("s")):
            return False  # "when Sensor 1 clears the conveyor starts": what the sensor sees, not a command
        if _RESET_NOUN.match(self.text, verb.end()):
            return True  # "the stop button stops everything"
        return any(not o.is_input and re.fullmatch(
            r"\s+(?:(?:the|a|an|both|all)\s+)*", self.text[verb.end():o.start]) for o in mentions
            if o.start >= verb.end())

    def _shares_later_predicate(self, mentions: list[_Mention], m: _Mention) -> bool:
        end = m.end
        for other in mentions[mentions.index(m) + 1:]:
            if not grammar.LINK.fullmatch(self.text[end:other.start]):
                return False
            if _OUTPUT_PREDICATE.match(self.text, other.end):
                return True
            end = other.end
        return False

    @staticmethod
    def _within(span: tuple[int, int], other: tuple[int, int]) -> bool:
        return span[0] < other[1] and other[0] < span[1]

    def _find_edge(self, m: _Mention) -> None:
        """'on the rising edge of Sensor 1', 'Sensor 1 changes from off to on'."""
        found = _EDGE_BEFORE.search(self.text[:m.start])
        after = None if found else _EDGE_AFTER.match(self.text, m.end) or _CHANGE.match(self.text, m.end)
        if found:
            m.start = found.start()
        elif after:
            m.end = after.end()
        elif vague := _VAGUE_CHANGE.match(self.text, m.end):
            m.end = vague.end()
            m.has_predicate = True
            self.problems.append(f"'{self.text[m.start:m.end]}' does not say whether it switches on or off.")
            return
        else:
            return
        words = (found or after).groupdict()
        if "dir" in words:
            rising = words["dir"] in ("rising", "positive", "leading")
        else:
            rising = bool(words["to_on"])
            if rising == bool(words["from_on"]):
                self.problems.append(f"'{self.text[m.start:m.end]}' names no change.")
        m.edge = "RISING" if rising else "FALLING"
        m.has_predicate = True

    def _set_fact(self, m: _Mention, predicate, gerund, previous: _Mention | None = None, ellipsis=None) -> None:
        off = bool(_RELEASE.search(self.text[:m.start]))
        completed = False
        event = not m.is_input and m.marker == "after"
        text = self.text[m.start:m.end]
        if not (m.has_predicate or predicate or gerund or ellipsis) and previous and previous.edge:
            m.edge = previous.edge  # "on the rising edge of Sensor 1 or Sensor 2"
        if m.edge:
            # An output's change is already an event in the IR; for an input the edge itself has to be kept.
            off, event = m.edge == "FALLING", not m.is_input
        elif predicate:
            word = predicate.group("context") or predicate.group("off") or predicate.group("on")
            off = _context_word_is_off(word, m.devices[0], m.is_input) if predicate.group("context") \
                else bool(predicate.group("off"))
            if re.search(r"\b(?:goes|gone|go|going)\s+off\b", predicate.group()) \
                    and re.sub(r"_\d+$", "", m.devices[0]) in FAULT_INPUTS:
                self.problems.append(f"'{self.text[m.start:predicate.end()]}' can mean that it reports a fault or that it is "
                                     "off. Say 'is active' or 'is not active'.")
            m.base_off = off
            m.not_together = bool(predicate.group("neg") and predicate.group("jointly"))
            off = off != (bool(predicate.group("neg")) and not m.not_together)
            event = not m.is_input and (word in _EVENT_WORDS or bool(_BECOMES.search(predicate.group())))
            completed = not m.is_input and word in _COMPLETED_WORDS and not predicate.group("neg")
            m.has_predicate = True
            m.end = predicate.end()
            detected = _DETECTED.match(self.text, m.end) if word.startswith("detect") else None
            if detected and not any(self._within(o, detected.span()) for o in self.raw):
                m.end = detected.end()
                off = off != bool(detected.group("none"))
            text = self.text[m.start:m.end]
        elif ellipsis:
            m.base_off = previous.base_off
            off = m.base_off != bool(ellipsis.group("neg"))
            m.has_predicate = True
            m.end = ellipsis.end()
            text = self.text[m.start:m.end]
        elif gerund:
            off = gerund.group(1).startswith(("stop", "deactiv")) or gerund.group(1).endswith("off")
            event = off or gerund.group(1).startswith(("start", "activ", "turning"))
            m.start = gerund.start()
        elif m.marker and not off:
            off = self._read_unknown_state(m)
        m.fact = Fact(m.devices[0], SignalState.OFF if off else SignalState.ON, event, text, completed,
                      m.edge if m.is_input else None)

    def _add_activity_ends(self, mentions: list[_Mention]) -> None:
        for m in _ACTIVITY_END.finditer(self.text):
            device = self.activities.get(m.group("activity"))
            if device and not any(x.start < m.end() and m.start() < x.end for x in mentions):
                fact = Fact(device, SignalState.OFF, True, self.text[m.start("activity"):m.end()], True)
                mentions.append(_Mention(m.start(), m.end(), [device], False, fact, m.start(), "once", True))
        mentions.sort(key=lambda x: x.start)

    def _read_unknown_state(self, m: _Mention) -> bool:
        """A state word outside the vocabulary: read as ON (OFF if negated), and say so."""
        unknown = _UNKNOWN_STATE.match(self.text, m.end)
        if grammar.COMPARISON.match(self.text, m.end) or grammar.compares(self.text, m.end):
            return False
        if not unknown and _UNREAD_STATE.match(self.text, m.end):
            clause = re.match(r"[^,.]*", self.text[m.start:]).group()
            self.problems.append(f"The state in '{clause}' was not understood. Say 'is active' or 'is not active'.")
            return False
        if not unknown or _VERBS.match(self.text, unknown.start(unknown.lastgroup)):
            return False
        off = bool(unknown.group("neg"))
        m.end = unknown.end()
        m.has_predicate = True
        self.assumed_states[m.devices[0]] = (
            f"'{self.text[m.start:m.end]}' was read as {m.devices[0]} being {'OFF' if off else 'ON'}.")
        return off

    def _note_assumed_states(self, commands: list[Command]) -> None:
        for c in commands:
            used = {f.device for alternative in c.trigger for f in alternative}
            c.notes += [note for device, note in self.assumed_states.items() if device in used]

    def _add_pronouns(self, mentions: list[_Mention]) -> None:
        resolved_it = [e.canonical for e in self.inst.outputs if "(resolved: it)" in e.original]
        collective = [e.canonical for e in self.inst.outputs if "(resolved: both)" in e.original]
        for m in re.finditer(r"\bit\b|\bboth\b|\bthem\b", self.text):
            if any(x.start <= m.start() < x.end for x in mentions):
                continue
            earlier = [x for x in mentions if x.end <= m.start() and not x.fact and not x.is_input]
            if m.group() == "both":
                named = {d for x in mentions for d in x.devices}
                devices = [d for d in collective if d not in named]
            elif m.group() == "it":
                devices = earlier[-1].devices[-1:] if earlier else resolved_it
            else:
                devices = [d for x in earlier for d in x.devices]
            if devices:
                mentions.append(_Mention(m.start(), m.end(), list(dict.fromkeys(devices)), False))
        mentions.sort(key=lambda x: x.start)

    # -- commands and holds --------------------------------------------

    def _masked(self, start: int, end: int) -> bool:
        spans = [(m.start, m.end) for m in self.facts] + [(h.start, h.end) for h in self.holds]
        return any(s < end and start < e for s, e in spans)

    def _find_holds(self) -> list[Hold]:
        self.holds = []
        latched = self.inst.latching_requested
        found = []
        for m in _HOLD_BEFORE.finditer(self.text):
            if _NOT_HELD.search(self.text[:m.start()]):
                continue
            inside = [o for o in self.objects + self.facts if m.start() <= o.start < m.end()]
            if inside or not m.group("subject").strip():
                keeping = m.group().startswith("keeping")
                found.append(Hold(m.start(), m.end(), [d for o in inside for d in o.devices],
                                  latched=latched or keeping))
        for m in _HOLD_AFTER.finditer(self.text):
            if any(f.start <= m.start() < f.end for f in self.facts) or _NOT_HELD.search(self.text[:m.start()]):
                continue
            subject = [o for o in self.objects if o.end <= m.start()]
            found.append(Hold(m.start(), m.end(), subject[-1].devices if subject else [], latched=latched))
        cleared = [v.span() for v in _VERBS.finditer(self.text) if v.lastgroup in ("reset", "clear")]
        cleared = [(start, noun.end()) for start, end in cleared
                   if (noun := _STATE_OF.match(self.text, end) or _RESET_NOUN.match(self.text, end))]
        cleared += [m.span() for m in _STORED_STATE.finditer(self.text)]
        cleared += [(f.start, f.end) for f in self.facts]  # "when Motor 1 is latched" holds nothing
        m = next((m for m in _HOLD_WORDS.finditer(self.text)
                  if not any(start <= m.start() < end for start, end in cleared)), None)  # not "clear the latch"
        if latched and not found and m:
            # "latch Motor 1 on" also starts it, so the word stays available as a verb.
            verb = next((v for v in _VERBS.finditer(self.text) if v.lastgroup == "latched" and v.start() <= m.start() < v.end()), m)
            is_verb = verb is not m or self._is_latch_verb(m)
            found.append(Hold(verb.start(), verb.start() if is_verb else m.end()))
        return sorted(found, key=lambda h: h.start)

    def _is_latch_verb(self, m: re.Match) -> bool:
        return m.group() in ("latch", "latches") and not _LATCH_NOUN.search(self.text[:m.start()]) \
            and not any(s.end() == m.end() for s in _STORED_STATE.finditer(self.text))

    def _find_verbs(self) -> list[Command]:
        found = [(m.start(), self._verb_end(m), _VERB_ACTIONS[m.lastgroup]) for m in _VERBS.finditer(self.text)
                 if m.lastgroup != "latch" or self._is_latch_verb(m)]
        for o in self.objects:
            found += [v for v in _device_verbs(self.text, o) if v not in found]
        commands = []
        bare = {m.start() for m in _VERBS.finditer(self.text) if (m.lastgroup or "").startswith("passive")
                and not re.match(r"(?:is|are|be|gets?)\b", m.group())}
        for start, end, action in sorted(found, key=lambda v: v[0]):
            phrase = self.text[start:end]
            if start in bare and not commands:
                continue  # "and stopped by ..." needs an earlier command: "is started by ... and stopped by ..."
            if self._masked(start, end) or any(o.start <= start < o.end for o in self.objects):
                continue
            if _NEGATED.search(self.text[:start]):
                if action != ActionType.TURN_ON:
                    self.problems.append(f"'not {phrase}' cannot be expressed as a single command.")
                    continue
                action = ActionType.INHIBIT
            driven_by_input = any(self._drives(f, start) for f in self.facts)
            # "Motor 1 starts when S1 is on and stops when S2 is on": the second verb has the same subject.
            continues = bool(commands) and re.search(r"\b(?:and|then|but)\s+(?:(?:then|also|it)\s+)*$", self.text[:start])
            if phrase.split()[0].endswith("s") and not (driven_by_input or continues or self._subject_of(start)):
                if re.match(r"\s+(?:when|if|once|after|until)\b", self.text[end:]):
                    self.problems.append(f"It is not clear what '{phrase}' refers to.")
                continue
            commands.append(Command(action, phrase, start, end))
        for m in _ONLY_IF.finditer(self.text):
            for c in commands:
                if c.action == ActionType.TURN_ON and c.start < m.end() and m.start() < c.end:
                    c.permissive = "run" if re.search(r"\b(?:run|operate|work)", m.group()) else "start"
        return commands

    def _verb_end(self, m: re.Match) -> int:
        """'clear the latch of Motor 1' is a command for Motor 1."""
        owner = _STATE_OF.match(self.text, m.end()) if m.lastgroup in ("reset", "clear") else None
        return owner.end() if owner else m.end()

    def _subject_of(self, verb_start: int) -> _Mention | None:
        """The device directly in front of a verb: 'the motor should start', 'motor 1 starts'."""
        for o in self.objects:
            if o.end > verb_start:
                continue
            gap = self.text[o.end:verb_start]
            if _MODAL.fullmatch(gap) or _MODAL.fullmatch(re.sub(r"\bnot\s+", "", gap)):
                return o
            if _PASSIVE_GAP.fullmatch(gap) and re.match(r"\w+s\b", self.text[verb_start:]):
                return o
        return None

    def _assign_targets(self) -> None:
        subjects = {id(s): v for v in self.verbs if (s := self._subject_of(v.start))}
        held = {id(o) for h in self.holds for o in self.objects if h.start <= o.start < h.end}
        last: dict[int, _Mention] = {}
        for o in self.objects:
            if id(o) in held:
                continue
            owner = subjects.get(id(o)) or next(
                (v for v in self.verbs if v.start <= o.start < v.end), None)
            if not owner:
                actors = self.verbs + self.holds
                before = [a for a in actors if a.end <= o.start]
                after = [a for a in actors if a.start >= o.end]
                owner = max(before, key=lambda a: a.start) if before else (
                    min(after, key=lambda a: a.start) if after else None)
            if not owner:
                continue
            unknown = _UNKNOWN_VERB.search(self.text, owner.end, o.start) if owner.end <= o.start else None
            if unknown and not any(m.start < unknown.end("verb") and unknown.start("verb") < m.end
                                   for m in self.facts + self.objects):
                self.problems.append(f"'{unknown.group('verb')}' is not a known command for {', '.join(o.devices)}.")
                self.unclaimed += o.devices
                continue
            leading = _UNKNOWN_VERB_BEFORE.search(self.text[:o.start]) if owner.start >= o.end else None
            if leading and not any(m.start < leading.end("verb") and leading.start("verb") < m.end
                                   for m in self.facts + self.objects):
                self.problems.append(f"'{leading.group('verb')}' is not a known command for {', '.join(o.devices)}.")
                self.unclaimed += o.devices
                continue
            between = self.text[last[id(owner)].end:o.start] if last.get(id(owner)) else ""
            if isinstance(owner, Command) and owner.targets and re.search(r"\band\s+(?:the\s+)?$", between) \
                    and re.match(r"\s+(?:when|if|once|while)\b", self.text[o.end:]) \
                    and any(last[id(owner)].end <= f.start < o.start for f in self.facts):
                # "start A when S1 is active and B when S2 is active": the verb is only said once.
                owner = Command(owner.action, owner.phrase, o.start, o.start)
                self.verbs.append(owner)
                self.verbs.sort(key=lambda v: v.start)
            elif isinstance(owner, Command) and owner.targets and last.get(id(owner)) is not None \
                    and _THEN.search(self.text[last[id(owner)].end:o.start]):
                # "start A and then B": B is a later step of the same verb.
                root = owner.root or owner
                step = Command(root.action, root.phrase, o.start, o.start, root=root)
                self.verbs.append(step)
                self.verbs.sort(key=lambda v: v.start)
                owner = step
            owner.targets += [d for d in o.devices if d not in owner.targets]
            last[id(owner)] = o
        for v in self.verbs:
            noun = _RESET_NOUN.match(self.text, v.end)
            if noun and v.phrase.startswith(_WHOLE_PROCESS_VERBS):
                kind = _RESET_NOUNS.get(noun.group(1), "sequence")
                if kind != "sequence" and not v.phrase.startswith(_CLEARS):
                    continue
                if v.phrase.startswith(_CLEARS):
                    v.action = ActionType.RESET
                v.noun, v.targets = kind, []

    def _leads_to_device(self, start: int, end: int) -> bool:
        """Whether a phrase contains a device or its adjectives lead up to one: 'the main drilling | motor'."""
        return any(m.start < end and start < m.end or m.start >= end and re.fullmatch(
            r"(?:\s+(?!(?:and|or|then|when|if)\b)[\w-]+){0,2}\s+", self.text[end:m.start])
            for m in self.facts + self.objects)

    def _drop_empty_verbs(self) -> None:
        kept: list[Command] = []
        actors = sorted(self.verbs + self.holds, key=lambda a: a.start)
        for v in self.verbs:
            if v.targets or v.noun:
                kept.append(v)
                continue
            earlier = [a for a in actors if a.start < v.start and a.targets]
            following = min((a.start for a in actors if a.start > v.start), default=len(self.text))
            has_own = any(v.end <= f.start < following for f in self.facts) or any(
                v.end <= d[0] < following for d in self.durations)
            if self.unplaced:
                v.targets = list(self.unplaced)
                kept.append(v)
            elif unknown := _UNKNOWN_OBJECT.match(self.text, v.end):
                if not self._leads_to_device(v.start, unknown.end()):
                    self.problems.append(f"'{self.text[v.start:unknown.end()]}' does not name a known device.")
            elif earlier and has_own:
                v.targets = list(earlier[-1].targets)
                kept.append(v)
        self.verbs = kept
        for first, second in zip(kept, kept[1:]):
            if re.search(r"\bbefore\s+$", self.text[:second.start]) and not second.root:
                second.root = first.root or first  # "start A before starting B when S": S starts A
        for h in self.holds:
            if not h.targets:
                earlier = [v for v in kept if v.start <= h.start and v.targets]
                h.targets = list(earlier[-1].targets) if earlier else [e.canonical for e in self.inst.outputs]

    # -- conditions ----------------------------------------------------

    def _assign_facts(self) -> dict:
        """Return {owner: {"when"|"until"|"while": trigger}}; owner None holds leading conditions."""
        owned: dict = {}
        phrases: list[tuple] = []  # (owner, kind, conditions that follow one another)
        for f in self.facts:
            actors = sorted(self.verbs + [h for h in self.holds if h.targets], key=lambda a: a.start)
            before = [a for a in actors if a.start < f.start]
            after = [a for a in actors if a.start > f.start]
            kind = "until" if f.marker in _UNTIL else "while" if f.marker in _WHILE else "when"
            in_hold = next((h for h in self.holds if h.start <= f.start < h.end), None)
            if in_hold:
                # "start Motor 2 while keeping Motor 1 running": Motor 1 gates Motor 2 if nothing else does.
                if in_hold.targets == [f.fact.device]:
                    self.held_fact = f.fact
                continue

            verbs_before = [a for a in before if isinstance(a, Command)]
            if before and isinstance(before[-1], Hold) and verbs_before and verbs_before[-1].action == ActionType.TURN_ON:
                if f.marker in _UNLESS:
                    kind = "unless"  # "keep it running unless S1 is active": S1 ends the run, not only the start
                elif f.marker in _IF and any(p[0] in (verbs_before[-1], None) for p in phrases):
                    kind = "while"  # "start it when A and keep it running if B": A starts it, B is about the run
            driven = next((a for a in after if isinstance(a, Command) and self._drives(f, a.start)), None)
            if driven:
                owner = driven
            elif kind == "until":
                owner = before[-1] if before else (after[0] if after else None)
            elif kind in ("while", "unless") and before and isinstance(before[-1], Hold):
                owner = before[-1]
            elif verbs_before and not (self._opens_clause(f) and any(isinstance(a, Command) for a in after)):
                owner = verbs_before[-1]
            elif verbs_before:
                owner = next(a for a in after if isinstance(a, Command))
            else:
                owner = None
            if isinstance(owner, Command) and owner.root and kind != "until":
                # "start A and then B when S": S starts the whole chain.
                owner = owner.root
            last = phrases[-1] if phrases else None
            if last and last[:2] == (owner, kind) and last[2][-1].end and "." not in self.text[last[2][-1].end:f.start]:
                last[2].append(f)
            else:
                phrases.append((owner, kind, [f]))
        for owner, kind, facts in phrases:
            triggers = owned.setdefault(owner, {})
            if kind == "unless":
                triggers["until"] = triggers.get("until", []) + self._opposite(self._read_condition(facts))
                continue
            triggers[kind] = _conjoin(triggers.get(kind, []), self._read_condition(facts))
        return owned

    def _read_condition(self, facts: list[_Mention]) -> FactTrigger:
        """The AND/OR structure of one condition phrase, as an OR of ANDs."""
        start = min(facts[0].clause_start, facts[0].start)
        following = [x.start for x in [*self.facts, *self.objects, *self.verbs] if x.start >= facts[-1].end]
        end = min([*following, len(self.text)])
        items = [grammar.Item(str(i), f.start, f.end, f.has_predicate, f.not_together) for i, f in enumerate(facts)]
        reading = grammar.read(self.text, start, items, end)
        phrase = self.text[facts[0].start:facts[-1].end]
        # A negation that no rule has read would silently turn the condition into its opposite.
        before = max([x.end for x in [*self.facts, *self.objects, *self.verbs, *self.holds] if x.end <= start], default=0)
        unread = _NEGATION.search(self.text, before, start) or _ONLY_THIS.search(self.text[before:facts[0].start])
        for a, b in zip([None, *facts], facts):
            rest = grammar.leftover(self.text[a.end if a else before:b.start])
            unread = unread or _UNKNOWN_QUANTITY.search(rest) or a and (
                _NEGATION.search(rest) or _ONLY_THIS.search(self.text[a.end:b.start]))
        if unread and facts[0].end:
            self.problems.append(f"It is not clear what '{unread.group().strip()}' means in "
                                 f"'{self.text[before:facts[-1].end].strip(' ,')}'.")
        if reading.others:
            names = {str(i): Device(id=f"{f.fact.device} {f.fact.edge or f.fact.state.value}")
                     for i, f in enumerate(facts)}
            meanings = " or as ".join(f"'{to_text(substitute(e, names))}'" for e in [reading.expression, *reading.others])
            self.problems.append(f"'{phrase}' can be read as {meanings}. Say 'either ... or ...', or use brackets.")
        self.reading_notes += reading.notes
        if "OR" in grammar.tokens(self.text[facts[-1].end:end]):
            self.problems.append(f"After '{phrase}', an alternative follows that could not be read.")
        alternatives = paths(reading.expression)
        if reading.expression == FALSE or not alternatives:
            self.problems.append(f"The condition '{phrase}' can never be true.")
        trigger = []
        for path in alternatives:
            conditions = [self._negated(facts[int(s.id)].fact) if not on else facts[int(s.id)].fact for s, on in path]
            trigger.append(list({(f.device, f.state, f.edge): f for f in reversed(conditions)}.values())[::-1])
        return trigger

    def _negated(self, fact: Fact) -> Fact:
        if fact.edge or fact.completed:
            self.problems.append(f"'{fact.text}' is an event, so it cannot be used as something that must not be so.")
        return replace(fact, transition=False,
                       state=SignalState.ON if fact.state == SignalState.OFF else SignalState.OFF)

    def _drives(self, f: _Mention, verb_start: int) -> bool:
        """'the stop button stops ...': the input is the subject of the verb."""
        gap = self.text[f.end:verb_start]
        return f.is_input and not f.marker and not f.has_predicate and f.end <= verb_start and bool(
            _MODAL.fullmatch(gap) or (_PASSIVE_GAP.fullmatch(gap) and re.match(r"\w+s\b", self.text[verb_start:])))

    def _opens_clause(self, f: _Mention) -> bool:
        before = self.text[:f.clause_start].rstrip()
        starts_new = before.endswith((",", ".", ";")) or re.search(r"\b(?:and|then|but)$", before)
        return bool(starts_new) and (bool(f.marker) or before.endswith((",", ".", ";"))
                                     or f.clause_start < f.start - 4)

    # -- delays --------------------------------------------------------

    def _assign_delays(self) -> dict:
        delays: dict = {}
        timer = self.inst.timer
        for start, end, seconds in self.durations:
            words = self.text[start:end]
            intro = self.text[:start].rstrip()
            waits = re.search(r"\b(?:wait|waits|waiting|delay)(?:\s+(?:for|of|by))?(?:\s+an?)?$", intro)
            # "after motor 1 has been running for 10 seconds": a delay counted from the device's start.
            measured = next((f for f in self.facts if f.marker not in _WHILE | _UNTIL and re.fullmatch(
                r"\s*for(?:\s+(?:at\s+least|longer\s+than|more\s+than|over))?\s*", self.text[f.end:start])), None)
            from_fact = bool(measured) and (not measured.is_input or bool(
                re.search(r"\b(?:been|stays?|remains?|held)\b", self.text[measured.start:measured.end])
                or self.text[measured.end:start].strip() != "for"))
            if measured and not from_fact:
                self.problems.append(f"'for {words}' can mean how long '{self.text[measured.start:measured.end]}' must "
                                     "last, or how long the output runs. Say 'has been active for' or 'run it for'.")
                continue
            waits = waits or from_fact
            runs_for = re.search(r"\bfor(?:\s+(?:another|about))?$", intro) and not waits
            if runs_for and self._run_time(start, seconds, words):
                continue
            if not (timer or from_fact) or (runs_for and timer.timer_type == "TON"):
                self.problems.append(f"The duration '{words}' is stated but its role is unclear.")
                continue
            before = [v for v in self.verbs if v.start < start]
            after = [v for v in self.verbs if v.start >= end]
            owner = before[-1] if before else (after[0] if after else None)
            if before and after:
                gap = self.text[end:after[0].start]
                lead = re.sub(r"\b(?:after|wait|waits|for|a|delay|of)\b", "", intro[before[-1].end:]).rstrip()
                adjacent = re.fullmatch(r"[\s,.]*(?:(?:and|then|and then)\s+)?(?:\w+ly\s+|also\s+)?", gap)
                new_clause = lead.endswith((",", ".")) or re.search(r"\b(?:and|then)$", lead)
                if new_clause or (adjacent and (waits or "and" not in gap)):
                    owner = after[0]
            if owner in delays:
                self.problems.append(f"'{words}' is a second delay for the same command.")
                continue
            delays[owner] = Delay(seconds, "TON" if self.run_times or from_fact else timer.timer_type, words)
            if owner and owner.start < start:
                self.trailing_delays.add(id(delays[owner]))
        if self.run_times:
            for delay in delays.values():
                delay.timer_type = "TON"
        if timer and not self.durations and find_timer(_DELAY_REFERENCE.sub(" ", self.text)):
            owner = self.verbs[0] if self.verbs else None
            delays[owner] = Delay(timer.preset, timer.timer_type, "unspecified duration")
        return delays

    def _run_time(self, at: int, seconds: float, words: str) -> bool:
        """'start X and keep it running for 5 seconds': X stops at the end of its own run."""
        started = {d for v in self.verbs if v.action == ActionType.TURN_ON for d in v.targets}
        holds = [h for h in self.holds if h.end <= at and h.targets]
        verbs = [v for v in self.verbs if v.end <= at and v.targets]
        hold = holds[-1] if holds and (not verbs or holds[-1].start > verbs[-1].start) else None
        if hold and (set(hold.targets) <= started or not self.facts):
            targets = list(hold.targets)
            self.holds.remove(hold)
        elif not hold and verbs and verbs[-1].action == ActionType.TURN_ON:
            targets = list(verbs[-1].targets)
        else:
            return False
        self.run_times.append((targets, Delay(seconds, "TON", words)))
        return True

    # -- triggers ------------------------------------------------------

    def _resolve_triggers(self, owned: dict, delays: dict) -> list[Command]:
        leading = owned.get(None, {})
        lead = _conjoin(leading.get("while", []), leading.get("when", []))
        previous: Command | None = None
        result: list[Command] = []
        for i, v in enumerate(self.verbs):
            own = owned.get(v, {})
            conditions = _conjoin(own.get("while", []), own.get("when", []))
            v.delay = delays.get(v)
            if previous is None:
                v.trigger = _conjoin(lead, conditions) if conditions else [list(a) for a in lead]
                if not v.trigger and not v.delay:
                    v.trigger = self._shared_trailing_trigger(i, owned)
            elif conditions:
                v.trigger = conditions
            elif v.action == previous.action == ActionType.TURN_ON and not v.delay and set(v.targets) <= set(previous.targets):
                v.trigger, v.delay = previous.trigger, previous.delay  # "starts after 5 seconds and runs until ..."
            elif re.search(r"\b(?:otherwise|else)\b", self.text[previous.end:v.start]):
                v.trigger = self._otherwise(previous)
            else:
                gap = self.text[previous.end:v.start]
                if v.delay or _THEN.search(gap):
                    v.trigger = [_results_of(previous)]
                elif set(v.targets) & set(previous.targets) and v.action != previous.action:
                    v.trigger = []
                elif previous.delay and id(previous.delay) in self.trailing_delays:
                    # "start A after 3 seconds and stop B": the delay belongs to A alone.
                    v.trigger = previous.trigger
                    v.notes.append(f"'{previous.delay.text}' was applied only to '{previous.phrase} "
                                   f"{', '.join(previous.targets)}', not to '{v.phrase} {', '.join(v.targets)}'.")
                else:
                    v.trigger, v.delay = previous.trigger, previous.delay
            result.append(v)
            previous = v
        for owner in list(self.verbs) + self.holds + [None]:
            stop_on = owned.get(owner, {}).get("until")
            if not stop_on:
                continue
            targets = owner.targets if owner else [d for a in self.holds or self.verbs for d in a.targets]
            if isinstance(owner, Command) and owner.root:
                targets = [d for v in self.verbs if (v.root or v) is owner.root
                           and v.action == ActionType.TURN_ON for d in v.targets]
            if isinstance(owner, Command) and owner.action != ActionType.TURN_ON:
                self.problems.append(f"'{owner.phrase} ... until' has no direct ladder equivalent.")
                continue
            result.append(Command(ActionType.TURN_OFF, "until", 0, 0, list(targets), trigger=stop_on))
        for targets, delay in self.run_times:
            result.append(Command(ActionType.TURN_OFF, f"for {delay.text}", 0, 0, targets, delay=delay, run_time=True))
        for h in self.holds:
            h.while_trigger = owned.get(h, {}).get("while", [])
            h.released = [d for m in self.let_go for d in m.devices]
        return result

    def _otherwise(self, previous: Command) -> FactTrigger:
        """'If S, run A, otherwise run B': B runs whenever the condition of A does not hold."""
        if previous.delay or not previous.trigger:
            self.problems.append("It is not clear which condition 'otherwise' refers to.")
            return []
        return self._opposite(previous.trigger)

    def _opposite(self, trigger: FactTrigger) -> FactTrigger:
        return [list(dict.fromkeys(map(self._negated, choice))) for choice in product(*trigger)]

    def _shared_trailing_trigger(self, i: int, owned: dict) -> FactTrigger:
        """'Stop A and start B when S': S governs both, unless that contradicts itself."""
        if i + 1 >= len(self.verbs):
            return []
        this, following = self.verbs[i], self.verbs[i + 1]
        joined = re.search(r"\band\s+(?:also\s+)?$", self.text[:following.start])
        contradictory = set(this.targets) & set(following.targets) and this.action != following.action
        if not joined or contradictory:
            return []
        return [list(a) for a in owned.get(following, {}).get("when", [])]

    def _fallback_commands(self, commands: list[Command], owned: dict, delays: dict) -> list[Command]:
        """Commands for sentences with no governing verb ('keep X on when ...', 'motor on ...')."""
        leading = owned.get(None, {})
        for h in self.holds:
            hold_conditions = owned.get(h, {})
            when = leading.get("when", []) or hold_conditions.get("when", [])
            level = hold_conditions.get("while", []) or leading.get("while", [])
            if any(c.phrase != "until" for c in commands):
                continue
            delay = delays.get(None)
            if h.latched and self.facts and all(f.marker in _UNLESS for f in self.facts):
                h.while_trigger = when  # "keep it running unless S1 is active": on exactly while S1 is not
                continue
            if delay and delay.timer_type == "TOF":
                commands.append(Command(ActionType.TURN_OFF, "keep running for", h.start, h.end,
                                        list(h.targets), trigger=when, delay=delay))
            elif not h.latched and not (when or level or delay):
                h.latched = True  # "it continues to run": what keeps running must have been started by something else
            elif not h.latched:
                commands.insert(0, Command(ActionType.TURN_ON, "keep on", h.start, h.end,
                                           list(h.targets), trigger=when or level, delay=delay))
            elif when or delay:
                commands.insert(0, Command(ActionType.TURN_ON, "keep running", h.start, h.end,
                                           list(h.targets), trigger=when, delay=delay))
            h.while_trigger = h.while_trigger or level

        claimed = {d for c in commands for d in c.targets} | {d for h in self.holds for d in h.targets}
        facts_only = {f.fact.device for f in self.facts}
        objects = [d for o in self.objects for d in o.devices] + self.unplaced
        if any(c.noun for c in commands):
            objects = [d for d in objects if d not in self.unplaced]
        orphans = [d for d in dict.fromkeys(objects) if d not in claimed and d not in facts_only]
        words = self._words_outside_mentions()
        action = {"": ActionType.TURN_ON, "on": ActionType.TURN_ON, "off": ActionType.TURN_OFF}.get(
            next((w for w in words if w in ("on", "off")), " ".join(words)))
        if any(_RELEASE.search(self.text[:o.start]) for o in self.objects):
            action = None  # "release it": not a known command for this device, and surely not a start
        if orphans and not self.verbs and action:
            trigger = leading.get("when", []) or leading.get("while", [])
            commands.append(Command(action, "(no verb)", 0, 0, orphans, trigger=trigger, delay=delays.get(None),
                                    notes=[f"No action verb was recognised; read as {action.value}."]))
        elif orphans:
            self.unclaimed = orphans
            self.problems.append(f"It is not clear what {', '.join(orphans)} should do"
                                 + (f" ('{' '.join(words)}')." if words and not self.verbs else "."))
        return commands

    def _words_outside_mentions(self) -> list[str]:
        """What is left of the sentence once devices, conditions and durations are removed."""
        text = list(self.text)
        spans = [(m.start, m.end) for m in self.objects] + [(m.clause_start, m.end) for m in self.facts]
        for start, end in spans + [(s, e) for s, e, _ in self.durations]:
            text[start:end] = " " * (end - start)
        rest = _FILLER.sub(" ", _TRIGGER_WORDS.sub(" ", _MARKER.sub(" ", "".join(text))))
        return re.findall(r"[a-z]+", rest)

    def _attach_implicit(self, commands: list[Command]) -> None:
        ordered = [c for c in commands if c.phrase != "until" and not c.run_time]
        if not ordered:
            return
        first = ordered[0]
        links = self.implicit
        if self.held_fact and not first.trigger and first.action == ActionType.TURN_ON:
            links = [self.held_fact]
        stated = {f.fact.device for f in self.facts if f.fact not in links}
        links = [link for link in links if link.device not in stated]
        if not links:
            return
        original = first.trigger
        first.trigger = _conjoin([links], original) if original else [links]
        for c in ordered[1:]:
            if c.trigger is original:
                c.trigger = first.trigger

    def _attach_counter(self, commands: list[Command]) -> None:
        if not self.inst.counter:
            return
        starts = [c for c in commands if c.action == ActionType.TURN_ON]
        if starts:
            starts[0].counted = True
        follows = [t for c in commands if c.action != ActionType.RESET for t in c.targets]
        if self.inst.counter.preset is not None and not (starts and len(follows) == 1):
            # Anything else would act on the first piece instead of the last one.
            self.problems.append(f"The count of {self.inst.counter.preset} can only be used to switch on one device.")

    # -- completeness --------------------------------------------------

    def _check_unread(self, commands: list[Command]) -> None:
        """Report numbers and condition clauses that no part of the result accounts for."""
        read = [(m.start, m.end) for m in self.facts + self.objects + self.let_go] + [(s, e) for s, e, _ in self.durations]
        count = self.inst.counter.preset if self.inst.counter else None
        for m in _NUMBER.finditer(self.text):
            inside = any(s <= m.start() < e for s, e in read)
            if not inside and not (count is not None and m.group() == str(count)):
                self.problems.append(f"The number '{m.group()}' was not matched to a device, duration or count.")

        for m in _UNKNOWN_PURPOSE.finditer(self.text):
            if not self._leads_to_device(m.start(), m.end()):
                self.problems.append(f"'{m.group()[3:].strip()}' does not name a known device.")

        for m in self.facts + self.objects:
            words = re.search(r"\b(?:(no|any|every|each)|(only))\s+(?:the\s+)?$", self.text[:m.start])
            unnumbered = not re.search(r"\d", self.text[m.start:m.end]) and re.search(r"_\d+$", m.devices[0])
            if words and (words.group(1) and unnumbered or words.group(2) and not m.fact):
                self.problems.append(f"'{words.group().strip()} {self.text[m.start:m.end]}' does not name the devices. "
                                     "Name each of them.")
            elif m.is_input and len(m.devices) == 1 and _SEVERAL.match(self.text, m.start) \
                    and not re.search(r"(?:\b(?:and|or|nor|both)|,)\s+(?:the\s+)?$", self.text[:m.start]):
                self.problems.append(f"It is not clear which devices '{_SEVERAL.match(self.text, m.start).group()}' "
                                     "refers to. Name each of them.")
            # "the pressure and temperature sensors": the first word names a device of its own.
            listed = _LISTED.search(self.text[:m.start]) if m.is_input and len(m.devices) == 1 \
                and _PLURAL.match(self.text, m.start) else None
            if listed and not any(s <= listed.start(1) < e for s, e in read):
                self.problems.append(f"'{listed.group(1)}' was not matched to a device. Give each device its full name, "
                                     f"such as '{listed.group(1)} sensor'.")

        if re.match(r"\s*(?:otherwise|else)\b", self.text):
            self.problems.append("It is not clear which condition 'otherwise' refers to. Repeat the condition.")

        for m in _BUTTON_PRESS.finditer(self.text):
            if not any(f.clause_start < m.end() and m.start() <= f.end + 1 for f in self.facts) \
                    and not any(o.start <= m.start() < o.end for o in self.objects):
                self.problems.append(f"'{m.group()}' does not name a known button.")

        spans = read + [(a.start, a.end) for a in self.verbs + self.holds]
        for m in _UNKNOWN_CLAUSE.finditer(self.text):
            clause = m.group("clause")
            if not any(s < m.end() and m.start("clause") < e for s, e in spans) and not _ACTIVITY_END.search(m.group()):
                self.problems.append(f"The condition '{clause}' does not refer to a known device.")

        for m in re.finditer(r"\bbefore\b", self.text):
            timed = any(end <= m.start() and re.fullmatch(r"\s*(?:delay\s*)?", self.text[end:m.start()])
                        for _, end, _ in self.durations)
            ordered = any(c.end <= m.start() for c in self.verbs) and any(c.start >= m.end() for c in self.verbs)
            if not timed and not ordered:
                self.problems.append("The order given by 'before' could not be determined.")

        for m in _MARKER.finditer(self.text):
            word = re.sub(r"\s+", " ", m.group(1))
            rest = self.text[m.end():]
            if word == "after" and (self.inst.timer or re.match(r"\s+(?:that|this|which|releasing)\b", rest)):
                continue
            stop = min([v.start for v in self.verbs if v.start >= m.end()]
                       + [n.start() for n in _MARKER.finditer(self.text, m.end())]
                       + [m.end() + p for p in [rest.find(".")] if p >= 0] + [len(self.text)])
            known = any(m.end() <= f.start < stop or f.clause_start == m.start() for f in self.facts)
            known = known or any(m.end() <= s < stop for s, _, _ in self.durations)
            known = known or any(m.end() <= h.start < stop + 1 for h in self.holds)
            known = known or (self.holds and _ONCE_ON.match(rest))
            known = known or any(m.end() <= x.start < stop + 1 for x in self.let_go)
            known = known or (self.implicit and self.inst.depends_on_contact == "NC")
            if not known and word == "during" and commands and re.match(rf"\s+{_DELAY_NOUN}", rest) and all(
                    c.action in (ActionType.TURN_OFF, ActionType.RESET) for c in commands):
                for c in commands:
                    c.notes.append("'During the delay' was not kept separate: the stop also applies afterwards.")
                known = True
            if not known:
                clause = self.text[m.start():stop].strip(" ,")
                problem = f"The condition '{clause}' does not refer to a known device."
                if not any(re.search(r"does not refer to a known", p) and p.split("'")[1] in clause for p in self.problems):
                    self.problems.append(problem)
        for c in commands:
            c.notes += [n for n in self.reading_notes if n not in c.notes]


def _conjoin(a: FactTrigger, b: FactTrigger) -> FactTrigger:
    if not a or not b:
        return a or b
    return [x + [f for f in y if f not in x] for x in a for y in b]


def _results_of(command: Command) -> list[Fact]:
    off = command.action in (ActionType.TURN_OFF, ActionType.RESET)
    return [Fact(t, SignalState.OFF if off else SignalState.ON, True) for t in command.targets]
