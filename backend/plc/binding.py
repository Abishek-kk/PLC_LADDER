"""Bind each command in an instruction to its own targets, conditions and delay.

ParsedInstruction holds flat lists of devices and actions; this recovers which
condition governs which action on which device, using positions in the sentence.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from itertools import product, takewhile

from . import condition_grammar as grammar
from .counting import (
    Count, Counting, CountPhrase, FirstValue, find_counting, find_counts, find_first_values, mentions_counting, starts_or_stops_counting,
)
from .dictionary import (
    ACTIONS_START, ACTIONS_STOP, DEVICE_VERBS, FAULT_INPUTS, INPUT_LOOKUP, LATCHING_PATTERNS, OUTPUT_LOOKUP,
)
from .detection import unnamed, what_is_missing
from .durations import Duration, Quantity, find_durations
from .expressions import Device, FALSE, paths, substitute, to_text
from .parser import ParsedInstruction, button_words, find_entities, find_timer
from .program_ir import ActionType, SignalState
from .names import NO_NAME
from .unread import COUNTING_WORDS, MUST_BE_USED, unread_words


@dataclass(frozen=True)
class Lasting:
    """'has been active for 5 seconds': the state must hold without a break for this long before it counts."""
    seconds: float | None  # None: not usable, for the reason that is among the problems
    text: str
    given: tuple[Quantity, ...] = ()


@dataclass(frozen=True)
class Fact:
    """A device being in a state, as stated in the text."""
    device: str
    state: SignalState = SignalState.ON
    transition: bool = False
    text: str = ""
    completed: bool = False  # "once drilling is completed": the end of the device's own run
    edge: str | None = None  # "on the rising edge of ...": RISING or FALLING
    count: Count | None = None  # "after 10 products": waits for a count; `device` is what is counted, if it is said
    lasts: Lasting | None = None
    happens: bool = False  # what an input does ("turns off"), as opposed to how it is ("is off")


RUNS_ON = "keep running for"  # the phrase of a stop that comes later than its event
COUNTED = "COUNTER"  # stands for the counted device until every instruction has been read
FactTrigger = list[list[Fact]]


@dataclass(eq=False)
class Delay:
    seconds: float | None  # None: missing, or not usable for the reason that is among the problems
    timer_type: str
    text: str
    given: tuple[Quantity, ...] = ()  # the numbers and units it was given in
    at: int = 0  # where it is said


@dataclass(eq=False)
class Command:
    action: ActionType | None  # None: it counts, see `counting`
    phrase: str
    start: int
    end: int
    targets: list[str] = field(default_factory=list)
    noun: str = ""  # "timer", "counter" or "sequence" when a RESET names one instead of a device
    trigger: FactTrigger = field(default_factory=list)
    delay: Delay | None = None
    counting: Counting | None = None
    first_value: int | None = None  # "set the counter to 10 when Reset is pressed"
    counted_noun: str = ""  # "reset the bottle counter"
    notes: list[str] = field(default_factory=list)
    root: Command | None = None  # "start A, then B": B's command points at A's, which owns the verb
    run_time: bool = False  # "run it for 5 seconds": the stop at the end of the device's own run
    run_on: bool = False  # "keep it running for 3 more seconds": it runs already and goes on after its trigger
    sibling: bool = False  # "start A after 2 seconds and B after 4 seconds": both wait for the same signal
    permissive: str = ""  # "must only run if ...": "run" (needed all the time) or "start" (needed to start)
    awaited: FactTrigger = field(default_factory=list)   # "after 5 seconds, start A if ...": what the step then still waits for
    required: FactTrigger = field(default_factory=list)  # "start A only if ...": without it A must not run
    required_said: str = "run"  # 'start' if it is said with 'only if', so that its effect on the running device is pointed out
    maintained: bool = False  # "run A while ...": said to last, so nothing may store it


@dataclass(eq=False)
class Hold:
    start: int
    end: int
    targets: list[str] = field(default_factory=list)
    while_trigger: FactTrigger = field(default_factory=list)
    latched: bool = True
    released: list[str] = field(default_factory=list)  # "after releasing Start", "even after S1 turns off": what the hold outlasts


@dataclass
class Binding:
    commands: list[Command] = field(default_factory=list)
    holds: list[Hold] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    unclaimed: list[str] = field(default_factory=list)  # devices named without a usable command
    first_value: FirstValue | None = None  # "start with a count of 10"
    hold_is_condition: bool = False  # "if the sensor remains active": the sensor stays on, not the output
    questions: list[tuple[str, list[str]]] = field(default_factory=list)  # what only the user can decide, and possible answers
    unread: str = ""  # words that have no part in what was read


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
    count: CountPhrase | None = None


@dataclass(eq=False)
class _Phrase:
    """One condition phrase, with the command that it belongs to (None: it is said before every command)."""
    owner: Command | Hold | None
    kind: str
    facts: list[_Mention]
    trigger: FactTrigger


_ON_WORDS = (
    r"on|active|activated|activates|pressed|pushed|hit|clicked|triggered|triggers|tripped|trips|detected|detects|"
    r"detecting|running|runs|operating|operates|working|works|started|starts|energi[sz]ed|enabled|"
    r"blocked|held|reached|reaches|made|present|true"
)
_OFF_WORDS = (
    r"off|inactive|released|releases|deactivated|deactivates|stopped|stops|de-?energi[sz]ed|disabled|"
    r"clear|cleared|clears|free|uncovered|unblocked|lost|loses|finished|finishes|completed|completes|idle|absent|missing|false"
)
_CONTEXT_WORDS = (  # their meaning depends on the device, see _context_word_is_off
    r"open(?:ed|s)?|close[ds]?|shut|high|full|filled|above|low|empty|drained|below|healthy|normal|ok|okay"
)
_BARE_ON, _BARE_OFF = r"start|run|operate|activate", r"stop|finish|complete|deactivate"
# The words that a condition can consist of, besides its device. Any other word in it is reported: "when Sensor 1 slowly turns on".
_STATE_WORDS = frozenset(re.findall(r"[a-z]+", "|".join((_ON_WORDS, _OFF_WORDS, _BARE_ON, _BARE_OFF)))) | frozenset("""energized energised
    de-energized de-energised open opened opens closed closes close shut extended retracted lit engaged clamped continuous continuously steady high low
    full filled empty drained above below healthy normal okay become becomes stay stays remain remains read reads show shows return returns edge rising
    falling positive negative leading trailing going transition transitions changed toggles currently fully completely yet anymore longer latched
    unlatched dropped drops rises falls""".split())
_STATE_IS_OFF = frozenset(re.findall(r"[a-z]+", "|".join((_OFF_WORDS, _BARE_OFF))))
_DETECTS = re.compile(r"\b(?:detect(?:s|ed|ing)?|sees?|senses?|finds?|notices?)\b")
_COMPLETED_WORDS = {"finished", "finishes", "finish", "completed", "completes", "complete"}
_EVENT_WORDS = {"stopped", "stops", "stop", "started", "starts", "start"} | _COMPLETED_WORDS
_HAPPENS = re.compile(r"\b(?:turns?|turned|switche[sd]|goes|gone|gets?|becomes?|release[sd]|cleare?[sd]|deactivate[sd]|loses|lost|stops|stopped|"
                      r"opens|closes|no\s+longer)\b")  # whole words: a "limit switch" does not happen
_IS_STOPPED = re.compile(r"\b(?:is|are)\s+stopped\s*$")
_BECOMES = re.compile(r"\b(?:turns?|switches|goes|becomes?|gets?)\b")
_IS = re.compile(r"\b(?:is|are|was|were|been|being|remains?|stays?|does|do|did)\b")
_IS_DONE = re.compile(r"\b(?:triggered|tripped|activated|detected|pressed|pushed|hit|clicked|reached)\b")  # "is triggered": it happens
_ABSENT = re.compile(r"\b(?:not|no|nothing|inactive|off|idle|absent|missing|false|clear)\b")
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


_PREDICATE = _predicate(rf"{_ON_WORDS}|comes?\s+on", _OFF_WORDS)
_OUTPUT_PREDICATE = _predicate(f"{_ON_WORDS}|{_BARE_ON}|set|latched", f"{_OFF_WORDS}|{_BARE_OFF}|reset|unlatched")

_UNKNOWN_STATE = re.compile(
    r"\s+(?:is|are|was|were|becomes?|gets?|goes|remains?|stays?)\s+(?P<neg>not\s+|no\s+longer\s+)?(?P<word>[a-z]+)\b"
    r"|\s+(?P<verb>(?!is\b|as\b|has\b|this\b|its\b)[a-z]{3,}s)\b")

_GIVES_A_SIGNAL = {"sees", "signals", "fires", "responds", "reacts", "gives", "reports", "shows", "indicates", "reads"}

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
    r"\b(?:only\s+)?(when(?:ever)?|as\s+soon\s+as|(?<!\bat\s)once(?!\s+(?:to|and|then)\b|\s*[,.])|provided\s+that|given\s+that|in\s+case|upon|if|"
    r"while|during|as\s+long\s+as|until|till|unless|except\s+when|except\s+if|after)\b"
)
_UNTIL = {"until", "till"}
_UNLESS = {"unless", "except when", "except if"}
_WHILE = {"while", "during", "as long as"}
_IF = {"when", "whenever", "if", "provided that", "given that"}
_EVENT_MARKERS = {"when", "whenever", "once", "as soon as", "upon", ""}
_REQUIREMENTS = {*_UNLESS, "provided that", "given that"}
_MOMENTS = {"after", "once", "as soon as", "upon", *_UNTIL}  # what is said with them happens, though it is said as a state

_TRIGGER_VERB = r"(?:(?:press|push)(?:ing)?\s+and\s+hold(?:ing)?(?:\s+down)?|(?:press|push|hit|click|activate)(?:e?s|ed|ing)?)"
_TRIGGER_WORDS = re.compile(rf"\b(?:{_TRIGGER_VERB}|releas(?:e|es|ed|ing)|wait)\b")
_LEAD_IN = re.compile(rf"(?:\b{_TRIGGER_VERB}\s+(?:of\s+)?)?(?:\b(?:the|a|an)\s+|(?<![a-z]){grammar.LEADING})*$")
_RELEASE = re.compile(r"\breleas(?:e|es|ed|ing)\s+(?:the\s+)?$")
_AFTER_RELEASE = re.compile(r"\bafter\s+releasing\s+(?:the\s+)?$")
# "it stays on after Start is released": says that the output is held, not when something happens.
_STAYS_AFTER = re.compile(r"\b(?:stay|remain|keep|continue|hold|latch|runn?)(?:s|ing|ed)?\b[^.]*"
                          r"\b(?:(?:even\s+)?(?:after|when|once|if)|although|though)\s+(?:the\s+)?$")
# "keep it running even after | Sensor 1 turns off": the output outlasts the sensor. "For 5 seconds after ..." is a run-on instead.
_HOLDS = re.compile(r"\b(?:stay|remain|keep|continue|hold|latch|runn?)(?:s|ing|ed)?\b")
_OUTLASTS = re.compile(_HOLDS.pattern + r"[^.]*\b(?:(?:even\s+)?after|even\s+(?:when|once|if|though|while)|although|though)\s+(?:the\s+)?$")
_OWN_CLAUSE = re.compile(r"\s+(?:then\s+|also\s+)?(?!is\b|has\b|was\b)[a-z]+s\b(?:\s+(?:on|off))?\s+(?:when|if|once|after|as\s+soon\s+as)\b")
# "it stays on once started"
_ONCE_ON = re.compile(r"\s+(?:(?:i|you|we|the\s+operator)\s+)?(?:lets?|letting)\s+go\b|\s+(?:it\s+(?:is|has(?:\s+been)?)\s+)?(?:started|running|on|activated|energi[sz]ed)\b\s*(?:$|[,.])")
_LET_GO = re.compile(r"\s+(?:(?:is|has\s+been|gets)\s+)(?:released|let\s+go|no\s+longer\s+(?:pressed|held))\b")
# "a product is detected by | Sensor 1", "there is no object at | Sensor 1"
_DETECTED_BY = re.compile(
    r"\b(?:(?:there\s+(?:is|are)\s+)?(?:(?P<amount>no|a|an|any)\s+(?!(?:and|or|rising|falling|positive|negative)\b)[a-z-]+|(?P<nothing>nothing))\s+"
    r"(?:(?:is|are|has\s+been|have\s+been)\s+)?(?:(?P<not>not\s+)?(?:present|detected|seen|sensed)\s+)?"
    # without "a" only if "detected" is said: "bottles are not detected by | Sensor 1"
    r"|(?!(?:when|whenever|if|once|until|unless|while|after|and|or|it|they|sensor|that|which)\b)[a-z-]+\s+(?:is|are|has\s+been|have\s+been)\s+"
    r"(?P<not_either>not\s+)?(?:detected|seen|sensed)\s+)(?:at|by|in\s+front\s+of)\s+(?:the\s+)?(?:(?!the\b)[a-z]+\s+)?$")
# "detects | a box", "detects | no product"
_DETECTED = re.compile(r"\s+(?:(?P<none>no|nothing)|a|an|any|the)\b(?:\s+(?!(?:and|or|but|when|if|then|for)\b)[a-z-]+"
                       r"(?:\s+[a-z-]+(?=\s*(?:[,.)]|$|\b(?:and|or|but)\b)))?)?")
# "no bottle is detected for 20 seconds": something can only be missing for that long, so the time belongs to the condition.
_NOTHING_SEEN = re.compile(r"\b(?:no|nothing|not)\b.*\b(?:detect|seen?|sensed?|present)|\bthere\s+is\s+no\b|\b(?:detects?|sees?|senses?)\s+(?:no|nothing)\b")
# "Sensor 1 has been active (continuously) for 5 seconds", "Sensor 1 sees (a bottle) for more than 5 seconds"
_FOR_HOW_LONG = re.compile(
    r"(?:\s+(?!(?:and|or|but|then|so|to|after|before|when|if|while|until|till|once|unless|with|it|them|which|that|now|for|longer|more)\b)[a-z-]+){0,6}"
    r"\s*(?:for(?:\s+(?:at\s+least|longer\s+than|more\s+than|over))?|(?:longer|more)\s+than)\s*")
_INTERLOCKS = re.compile(r"(?:^|[,.]\s*|\b(?:and|then|please|must|should|to)\s+)(?P<order>interlock)\s+(?:(?:the|both)\s+)?$")
_WITHOUT_A_BREAK = re.compile(r"\b(?:at\s+least|(?:longer|more)\s+than|over|continuously|constantly|uninterrupted(?:ly)?|without)\b")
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
    r"\b(?:keep|keeps|keeping|maintain|maintaining|hold|holding|leave|leaving)\b(?P<subject>.{0,40}?)"
    r"\b(?:running|on|active|energi[sz]ed|operating|open|extended|clamped)\b")
_HOLD_AFTER = re.compile(
    r"\b(?:continues?|stays?|remains?)\b.{0,20}?\b(?:to\s+run|running|on|active|energi[sz]ed|operating)\b")
_HOLD_WORDS = re.compile("|".join(LATCHING_PATTERNS[:9] + [r"\bretentive\b"]))
_NOT_HELD = re.compile(r"\b(?:not|never|without)\s+(?:\w+ly\s+)?$")  # "must not keep running"
_LATCH_NOUN = re.compile(r"\b(?:a|an|the|with|using|by|in|self)[\s-]+$")
_PASSIVE_GAP = re.compile(r"\s+(?:(?:both|also|then|\w+ly)\s+)?")


_RUNS_ON = r"\s*(?:(?:to\s+)?(?:run|running|operate|on)\s+)?(?:for\s+)?(?:(?:another|about|an?\s+(?:additional|further|extra)|a\s+total\s+of)\s+)?"
_RUNS = re.compile(r"(?:run|operat|continu)")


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
    rf"|(?P<reset>reset(?:s|ting)?|reload(?:s|ed|ing)?(?=\s+(?:the\s+)?(?:[a-z]+\s+)?count))"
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
    rf"|(?P<pulse>(?:pulse|flash)(?:e?s|ing)?(?={_SOME_OUTPUT}\b)|(?:give|send|issue|generate)(?:s|ing)?(?=\s+[^.,]{{0,40}}?\bpulse\b))"
    rf"|(?P<stop>{_verb_pattern(ACTIONS_STOP)})"
    rf"|(?P<start>{_verb_pattern(ACTIONS_START)}))\b"
)
_VERB_ACTIONS = {
    "block": ActionType.INHIBIT, "reset": ActionType.RESET, "cancel": ActionType.TURN_OFF,
    "phrasal_on": ActionType.TURN_ON, "start": ActionType.TURN_ON, "latch": ActionType.TURN_ON,
    "passive_on": ActionType.TURN_ON, "passive_off": ActionType.TURN_OFF,
    "set": ActionType.TURN_ON, "clear": ActionType.RESET, "latched": ActionType.TURN_ON, "not_held": ActionType.TURN_OFF,
    "phrasal_off": ActionType.TURN_OFF, "pulse": ActionType.TURN_ON, "stop": ActionType.TURN_OFF, "unlatch": ActionType.TURN_OFF,
}


_DELAY_NOUN = r"(?:the|this|that|its|all|any)\s+(?:the\s+)?(?:timers?|delays?|countdown|sequence|cycle)\b"
# A delay mentioned only to cancel it, or to say "during the delay", is not a new timer.
_DELAY_REFERENCE = re.compile(
    rf"\b(?:reset\w*|cancel\w*|abort\w*|during|while\s+in)\s+{_DELAY_NOUN}")
_RESET_NOUN = re.compile(
    r"\s+(?:(?:the|its|this|that|all|any|every|entire|whole|complete|full|current|sequence|internal|stored|memory|step|active)\s+)*"
    r"(timers?|delays?|countdown|(?:(?!(?:when|if|and|or|with|by|to)\b)[a-z]+\s+)?(?:counters?|counts?)|sequence|cycle|process|everything|states?|steps|"
    r"memory|flags|bits|latch(?:es)?)\b")
_PRONOUN_OBJECT = re.compile(r"\s+(?:all\s+of\s+)?(?:it|them|both|all|these|those)\b(?!\s+(?:is|are)\b)")
# "The counter is reset when ...", "the count must be cleared by ..."
_COUNTER_SUBJECT = re.compile(r"\b(?P<noun>(?:(?!(?:the|a|and|when|if)\b)[a-z]+\s+)?(?:counters?|counts?))\s+(?:(?:is|are|gets?|must|should|will|be|then|also)\s+)+$")
_RESET_NOUNS = {"timer": "timer", "delay": "timer", "countdown": "timer", "timers": "timers", "delays": "timers",
                "counter": "counter", "count": "counter", "counters": "counters", "counts": "counters", "latch": "latch", "state": "latch"}
_CLEARS = ("reset", "reload", "clear", "cancel", "abort")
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
# "At night, turn on the lamp", "turn on the alarm without pressure": a circumstance that decides when something happens.
_CIRCUMSTANCE = re.compile(
    r"^\s*(?:and\s+|but\s+)?(?P<first>(?:at|on|in|with|without|under|above|below|over|near|upon|by|from|due\s+to|depending\s+on)\s+[^,]+?)\s*,"
    # "the lamp above the door" and "the motor at the exit" only say where the device is
    r"|(?P<last>\b(?:at\s+(?!the\b|a\b|an\b|station\b|line\b|\w+\s+\d)|at\s+the\s+(?:start|beginning|end|moment)\s+of\s+|(?:without|upon|due\s+to|depending\s+on|in\s+case\s+of)\s+|"
    r"(?:under|above|below|over)\s+(?=(?:the\s+|a\s+)?(?:\w+\s+)?(?:limit|minimum|maximum|threshold|set\s?point|value|pressure|temperature)\b))[^,.]+?)\s*(?=$|[,.])")
_CALENDAR = re.compile(
    r"\b(?:every|each|in\s+the|during\s+the|on|this|at\s+the\s+end\s+of\s+the)\s+(?:(?:single|other|early|late)\s+)?(?:mornings?|afternoons?|evenings?|nights?|"
    r"weekdays?|weekends?|shift|(?:mon|tues|wednes|thurs|fri|satur|sun)days?)\b|\b(?:hourly|daily|nightly|weekly|monthly|tomorrow|tonight|"
    r"o\W?clock|periodically|regularly)\b")
# The ones that say nothing about when: "at the same time", "in this order", "at full speed", "without delay".
_NO_CONDITION = re.compile(
    r"\bfrom\s+(?:then|now)\s+on\b|\b(?:at|in|on|with|without|by|from|under)\s+(?:(?:the|a|an|this|that|any|all|its|their)\s+)*(?:(?:same|very|first|next|second|third|last|final|full|normal|"
    r"high|low|slow|maximum|minimum|constant|following|further|step|automatic|manual|plc|ladder|given|correct|right|reverse|forward)\s+)*"
    r"(?:(?:time|once|first|last|least|most|beginning|end|start|order|sequence|turn|addition|general|total|speed|direction|step|stage|phase|case|way|"
    r"delay|interruption|program|system|process|plant|project|machine|line|logic|moment|now|rest|all|here|parallel|series|succession)\b"
    r"(?!\s+(?:of|when|if)\b)|step\s+\d+\b)")
# The same in front of the first verb: "paint the cylinder and start the pump".
_UNKNOWN_VERB_BEFORE = re.compile(
    r"(?:^|,|\band\b|\bthen\b)\s*(?!(?:and|then|also|both|all|only|with|of|in|on|off|for|to|by|or|from|not|finally|next|"
    r"after|before|when|while|if|once|until|unless|keep|let|allow|make|have|cause|press|push|\w+ly)\b)"
    r"(?P<verb>[a-z]+)\s+(?:the|a|an)\s+(?:[\w-]+\s+){0,2}$")
_FOLLOWS_ON = re.compile(r"^\s*(?:and\s+)?(?:then|next|finally|lastly|subsequently|afterwards?)\b|\bafter\s+(?:that|this)\b")
_UNKNOWN_UNIT = re.compile(r"\b(?P<time>\d+\s+(?P<unit>(?!(?:is|was|has|does|this|its|as|always|sometimes)\b)[a-z]+s))\s+(?:after|later)\b")
_FILLER = re.compile(
    r"\b(?:the|a|an|and|also|then|next|finally|afterwards|after|that|immediately|automatically|only|both|all|"
    r"delay|delayed|by|for|of|with|simultaneously|together|please|turned|switched|is|are|should|must|will|be|first)\b")


_GOES = re.compile(rf"(?:{_MODAL.pattern}|\s+)(?P<verb>(?:comes?|goes|go)\s+(?:back\s+)?(?:(?P<on>on)|off|out))\b")


def _device_verbs(text: str, mention: _Mention) -> list[tuple[int, int, ActionType]]:
    """Verbs such as 'close the valve' whose action depends on the device they apply to."""
    kind = re.sub(r"_\d+$", "", mention.devices[0])
    on, off = DEVICE_VERBS.get(kind, ([], []))
    found = []
    goes = _GOES.match(text, mention.end)
    if goes and kind != "ALARM":  # an alarm that "goes off" sounds
        found.append((goes.start("verb"), goes.end("verb"), ActionType.TURN_ON if goes.group("on") else ActionType.TURN_OFF))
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
         activities: dict[str, str] | None = None, earlier: list[Fact] | None = None) -> Binding:
    """`implicit` holds the device states this instruction follows on from ("then ...").

    `activities` maps words such as "drilling" to the device that does it. `earlier` is the step before a delay, in case the
    instruction itself does not say what the delay counts from.
    """
    return _Binder(inst, implicit or [], activities or {}, earlier or []).run()


def looks_like_command(text: str) -> bool:
    """Whether a sentence asks for something, as opposed to being filler."""
    return bool(_VERBS.search(text) or find_durations(text) or mentions_counting(text))


class _Binder:
    def __init__(self, inst: ParsedInstruction, implicit: list[Fact], activities: dict[str, str], earlier: list[Fact]):
        self.inst = inst
        self.implicit = implicit
        self.earlier = earlier
        self.activities = activities
        self.run_times: list[tuple[list[str], Delay, int]] = []  # the last: where the time is said
        self.text = inst.original.lower()
        self.problems: list[str] = []
        self.trailing_delays: set[int] = set()  # ids of delays stated after their command
        self.phrases: list[_Phrase] = []
        self.gates: list[_Mention] = []  # conditions that a delay does not begin with, see `_divide`
        self.held_fact: Fact | None = None
        self.assumed_states: dict[str, str] = {}
        self.assumed_words: list[tuple[int, int]] = []
        self.dropped: list[Command] = []  # verbs with nothing to act on
        self.reading_notes: list[str] = list(inst.notes)
        self.unclaimed: list[str] = []
        self.unread = ""
        self.questions: list[tuple[str, list[str]]] = []

    def run(self) -> Binding:
        self.durations = find_durations(self.text)
        mentions = self._find_mentions()
        self.facts = [m for m in mentions if m.fact]
        self.objects = [m for m in mentions if not m.fact]
        self.holds = self._find_holds()
        self.verbs = self._find_verbs()
        self._assign_targets()
        self._drop_empty_verbs()
        run_ons = self._find_run_ons()

        self._find_lasting_facts()
        owned = self._assign_facts()
        delays = self._assign_delays(run_ons)
        commands = self._resolve_triggers(owned, delays)
        commands = self._fallback_commands(commands, owned, delays)
        self._attach_implicit(commands)
        commands = self._apply_gates(commands)
        self._read_shown_states(commands)
        self._check_unread(commands)
        self._check_lasting(commands)
        self._check_counts(commands)
        self._note_assumed_states(commands)
        words = [m for p in LATCHING_PATTERNS for m in re.finditer(p, self.text)]
        about_condition = bool(words) and all(
            any(f.start < w.end() and w.start() < f.end for f in self.facts) for w in words)
        return Binding(commands, [h for h in self.holds if h.latched and h.targets],
                       self.problems, self.unclaimed, self.first_value, about_condition, self.questions, self.unread)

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
        mentions = self._read_counts(mentions)
        mentions.sort(key=lambda m: m.start)
        self.let_go = [m for m in mentions if _AFTER_RELEASE.search(self.text[:m.start])
                       or m.is_input and _LET_GO.match(self.text, m.end) and self._stays_on_until(m.start) or self._is_outlasted(m)]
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

    def _read_counts(self, mentions: list[_Mention]) -> list[_Mention]:
        """'10 products have been counted by Sensor 1' is one condition, not the state of Sensor 1."""
        inputs = [(m.start, m.end) for m in mentions if m.is_input and m.end > m.start]
        outputs = [(m.start, m.end) for m in mentions if not m.is_input and m.end > m.start]
        self.countings = find_counting(self.text, inputs, outputs)
        values = find_first_values(self.text, inputs, outputs)
        self.count_commands = [v for v in values if v.is_command]
        self.first_value = next((v for v in values if not v.is_command), None)
        self.count_phrases = phrases = find_counts(self.text, inputs, outputs)
        self.counting_spans = [(c.start, c.end) for c in [*self.countings, *values, *phrases]]
        self.problems += [x.problem for x in [*self.countings, *phrases] if x.problem]
        if words := starts_or_stops_counting(self.text):
            self.problems.append(f"'{words}': when counting itself begins or ends cannot be set. Say 'count ... while ...' instead.")
        for p in [p for p in phrases if p.input]:
            joined = r"\s*,?\s*(?:or|and|nor)\s+(?:the\s+)?"
            button = {self._is_button(m) for m in mentions if (m.start, m.end) == p.input}
            other = next((m for m in mentions if m.is_input and not any(q.start <= m.start < q.end for q in phrases) and (
                re.fullmatch(joined, self.text[m.end:p.start])  # "Sensor 1 or Sensor 2 has counted 10 parts"
                or p.input[1] == p.end and re.fullmatch(joined, self.text[p.end:m.start])  # "10 parts counted by Sensor 1 and Sensor 2"
                and self._is_button(m) in button and not _PREDICATE.match(self.text, m.end))), None)
            if other:
                self.problems.append(f"'{self.text[min(other.start, p.start):max(other.end, p.end)]}': a counter counts one signal. "
                                     "Say how many each of them has to count, and what should happen then.")
        for p in phrases:
            device = next((m.devices[0] for m in mentions if (m.start, m.end) == p.input), COUNTED)
            mentions = [m for m in mentions if not (m.is_input and self._within((m.start, m.end), (p.start, p.end)))]
            mentions.append(_Mention(p.start, p.end, [device], True, count=p))
        return mentions

    @staticmethod
    def _is_button(m: _Mention) -> bool:
        return m.devices[0].rstrip("_0123456789").endswith("BUTTON")

    def _stays_on_until(self, at: int) -> bool:
        hold = _STAYS_AFTER.search(self.text[:at])
        return bool(hold) and not _NOT_HELD.search(self.text[:hold.start()])

    def _is_outlasted(self, m: _Mention) -> bool:
        """'keep Motor 1 running even after Sensor 2 becomes inactive': says that the motor is stored, not when something happens."""
        before = self.text[:m.start]
        # "run it after 5 seconds and keep it running even after ...": the first verb has a time of its own and is not the one that holds.
        verbs = [v.start() for v in _HOLDS.finditer(before) if not any(v.start() <= d.start < m.start for d in self.durations)]
        hold = next(filter(None, (_OUTLASTS.match(before, v) for v in verbs)), None) if m.is_input and not m.count else None
        state = _PREDICATE.match(self.text, m.end) if hold and not _NOT_HELD.search(self.text[:hold.start()]) else None
        if not state or self.durations and "even" not in hold.group():
            return False
        off = _context_word_is_off(state.group("context"), m.devices[0], True) if state.group("context") else bool(state.group("off"))
        if off == bool(state.group("neg")):
            return False
        m.end = state.end()
        return True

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
            if not m.count:
                self._find_edge(m)
            detected = None if m.edge or m.count or not m.is_input else _DETECTED_BY.search(self.text[:m.start])
            if detected:
                m.start = detected.start()
            before = self.text[:m.start]
            lead = _LEAD_IN.search(before)
            m.clause_start = lead.start()
            marker = None
            for candidate in _MARKER.finditer(before):
                marker = candidate
            pattern = _PREDICATE if m.is_input else _OUTPUT_PREDICATE
            predicate = None if m.edge or m.count or detected else pattern.match(self.text, m.end)
            gerund = _GERUND_FACT.search(before)
            governed = bool(marker) and not self.text[marker.end():(gerund or lead).start()].strip()
            linked = bool(previous and previous.fact
                          and grammar.LINK.fullmatch(self.text[previous.end:m.start]))
            if linked and not m.is_input and (previous.has_predicate or not previous.marker) \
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
                    denied = bool(detected.group("not") or detected.group("not_either"))
                    if denied != bool(detected.group("nothing") or detected.group("amount") == "no"):
                        m.fact = replace(m.fact, state=SignalState.OFF)
                previous = m

        for i in range(len(mentions) - 2, -1, -1):
            a, b = mentions[i], mentions[i + 1]
            if a.fact and b.fact and not a.has_predicate \
                    and grammar.LINK.fullmatch(self.text[a.end:b.start]):
                a.fact = replace(a.fact, state=b.fact.state, transition=b.fact.transition, happens=b.fact.happens)
                a.base_off = b.base_off

        for m in [m for m in mentions if m.fact and len(m.devices) > 1]:
            others = [replace(m, devices=[d], fact=replace(m.fact, device=d)) for d in m.devices[1:]]
            m.devices = m.devices[:1]
            at = mentions.index(m) + 1
            mentions[at:at] = others

    def _commands_something(self, mentions: list[_Mention], m: _Mention, predicate: re.Match) -> bool:
        """In 'the emergency stop stops the pump', 'stops' is a command, not the button's state."""
        if not m.marker and not predicate.group("neg"):  # "pressing Start opens the valve": the valve opens, not the button's contact
            if _PRONOUN_OBJECT.match(self.text, predicate.end()):
                return True  # "pressing Stop closes it": which device "it" is does not matter here
            for o in [o for o in mentions if not o.is_input and re.fullmatch(r"\s+(?:(?:the|a|an|both|all)\s+)*", self.text[predicate.end():o.start])]:
                if any(predicate.start() <= start < predicate.end() for start, _, _ in _device_verbs(self.text, o)):
                    return True
        verb = next((v for v in _VERBS.finditer(self.text, predicate.start())
                     if v.start() < predicate.end() <= v.end()), None)
        if not verb or predicate.group("neg"):
            return False
        if verb.lastgroup == "clear" and (m.marker or not verb.group().endswith("s")):
            return False  # "when Sensor 1 clears the conveyor starts": what the sensor sees, not a command
        if _RESET_NOUN.match(self.text, verb.end()):
            return True  # "the stop button stops everything"
        if not m.marker and _PRONOUN_OBJECT.match(self.text, verb.end()):
            return True  # "Stop turns off both"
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
        if m.count:
            m.has_predicate = True
            state = SignalState.OFF if m.count.off else SignalState.ON
            m.fact = Fact(m.devices[0], state, True, self.text[m.start:m.end], count=m.count.count)
            return
        off = bool(_RELEASE.search(self.text[:m.start]))
        completed = False
        event = not m.is_input and m.marker == "after"
        text = self.text[m.start:m.end]
        said = predicate.group() if predicate else ""  # "Sensor 1 off" says how it is; without any word a signal comes ("on Sensor 1")
        happens = m.is_input and (off or m.marker in _MOMENTS or not re.search(r"\w", said) or bool(_HAPPENS.search(said)) or not _IS.search(
            said) and not re.fullmatch(r"\s*(?:not\s+)?(?:on|off|active|inactive)", said) or bool(_IS_DONE.search(said)))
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
            if word.startswith("trip") and not m.is_input:  # a motor that trips has stopped, and the overload reports it
                self.problems.append(f"'{self.text[m.start:predicate.end()]}' does not say which signal reports it. Say for example "
                                     f"'when the {self.text[m.start:m.end]} overload trips'.")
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
            happens = bool(previous.fact and previous.fact.happens)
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
                      m.edge if m.is_input else None, happens=happens)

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
        if self._is_button(m):
            self.problems.append(f"The state in '{self.text[m.start:unknown.end()]}' was not understood. Say 'is pressed' or 'is released'.")
            return False
        if unknown.group("verb") and unknown.group("verb") not in _GIVES_A_SIGNAL:  # "Sensor 1 fails", "Sensor 1 misses the box"
            self.problems.append(f"The state in '{self.text[m.start:unknown.end()]}' was not understood. Say 'is active' or 'is not active'.")
            return False
        off = bool(unknown.group("neg"))
        m.end = unknown.end()
        self.assumed_words.append(unknown.span(unknown.lastgroup))
        m.has_predicate = True
        self.assumed_states[m.devices[0]] = (
            f"'{self.text[m.start:m.end]}' was read as {m.devices[0]} being {'OFF' if off else 'ON'}.")
        return off

    def _read_shown_states(self, commands: list[Command]) -> None:
        """'Turn on the lamp when the motor is stopped': a light shows a state. For a motor it would be the moment of the stop."""
        held = {d for h in self.holds for d in h.targets}  # "... and keep it on": it remembers that the motor has stopped
        for c in [c for c in commands if c.action == ActionType.TURN_ON and _is_lamp(c.targets) and not c.delay and not self.durations
                  and not held & set(c.targets)]:
            c.trigger = [[replace(f, transition=False) if f.transition and _IS_STOPPED.search(f.text) else f for f in a] for a in c.trigger]

    def _note_assumed_states(self, commands: list[Command]) -> None:
        shown: set[str] = set()
        for c in commands:
            used = {f.device for alternative in c.trigger + c.awaited for f in alternative}
            c.notes += [note for device, note in self.assumed_states.items() if device in used]
            shown |= used if c.targets else set()
        for device in self.assumed_states.keys() - shown:  # of a hold or a count, which carry no notes
            said = self.assumed_states[device].partition(" was read as")[0]
            self.problems.append(f"The state in {said} was not understood. Say 'is active' or 'is not active'.")

    def _add_pronouns(self, mentions: list[_Mention]) -> None:
        resolved_it = [e.canonical for e in self.inst.outputs if "(resolved: it)" in e.original]
        collective = [e.canonical for e in self.inst.outputs if "(resolved: both)" in e.original]
        for m in re.finditer(r"\bit\b|\bboth\b|\bthem\b", self.text):
            if any(x.start <= m.start() < x.end for x in mentions) or self._about_count(m.start()):
                continue
            if m.group() == "it" and re.match(r"\s+(?:\w+\s+)?by\s+\w+ing\b", self.text[m.end():]):
                continue  # "ends it early by stopping the pump": the run, not a device
            if m.group() == "it" and (shown := self._shown_again(mentions, m)):
                mentions.append(shown)
                continue
            earlier = [x for x in mentions if x.end <= m.start() and not x.fact and not x.is_input]
            if m.group() == "both":
                named = {d for x in mentions for d in x.devices}
                devices = [d for d in collective if d not in named]
            elif m.group() == "it":
                # "10 minutes after the fan has started, stop it": the fan, whatever an earlier sentence was about
                spoken_of = [x for x in mentions if x.fact and not x.is_input and x.end > x.start and not x.count]
                before = [x for x in spoken_of if x.end <= m.start()]
                devices = earlier[-1].devices[-1:] if earlier else before[-1].devices[-1:] if before else resolved_it or [
                    d for x in spoken_of[:1] for d in x.devices[-1:]]
            else:
                devices = [d for x in earlier for d in x.devices]
            if devices:
                mentions.append(_Mention(m.start(), m.end(), list(dict.fromkeys(devices)), False))
        mentions.sort(key=lambda x: x.start)

    def _shown_again(self, mentions: list[_Mention], it: re.Match) -> _Mention | None:
        """'Lamp 1 when the motor is running and Lamp 2 when it is stopped': "it" is the motor, whose states the two lights show.

        Only for lights: each of them does nothing but show a state, so "it" cannot be about anything else.
        """
        before = sorted([x for x in mentions if x.end <= it.start()], key=lambda x: x.start)
        if len(before) < 3 or not (before[-2].fact and before[-2].has_predicate) or before[-2].count or not all(
                x.fact is None and _is_lamp(x.devices) for x in (before[-3], before[-1])):
            return None
        subject, light = before[-2], before[-1]
        marker = re.fullmatch(r"\s+(when(?:ever)?|if|while)\s+", self.text[light.end:it.start()])
        predicate = (_PREDICATE if subject.is_input else _OUTPUT_PREDICATE).match(self.text, it.end())
        if not marker or not predicate or not re.search(r"\b(?:and|but|while)\b", self.text[subject.end:light.start]):
            return None
        again = _Mention(it.start(), it.end(), list(subject.devices), subject.is_input, marker=marker.group(1),
                         clause_start=light.end + marker.start(1))
        self._set_fact(again, predicate, None)
        return again

    # -- commands and holds --------------------------------------------

    def _about_count(self, position: int) -> bool:
        return any(s <= position < e for s, e in self.counting_spans)

    def _masked(self, start: int, end: int) -> bool:
        spans = [(m.start, m.end) for m in self.facts + self.let_go] + [(h.start, h.end) for h in self.holds] + self.counting_spans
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
            if phrase == "run" and re.search(r"\b(?:the|a|an|its|this|that|each|every|one)\s+$", self.text[:start]):
                continue  # "... ends the run"
            if _NEGATED.search(self.text[:start]):
                if action != ActionType.TURN_ON:
                    self.problems.append(f"'not {phrase}' cannot be expressed as a single command.")
                    continue
                action = ActionType.INHIBIT
            driven_by_input = any(self._drives(f, start) for f in self.facts)
            # "Motor 1 starts when S1 is on and stops when S2 is on": the second verb has the same subject.
            continues = bool(commands) and re.search(r"\b(?:and|then|but|which)\s+(?:(?:then|also|it)\s+)*$", self.text[:start])
            if phrase.split()[0].endswith("s") and not (driven_by_input or continues or self._subject_of(start)):
                if re.match(r"\s+(?:when|if|once|after|until)\b", self.text[end:]):
                    self.problems.append(f"It is not clear what '{phrase}' refers to.")
                continue
            commands.append(Command(action, phrase, start, end))
        commands += [Command(None, self.text[c.start:c.end], c.start, c.end, counting=c) for c in self.countings]
        commands += [Command(ActionType.RESET, self.text[v.start:v.end], v.start, v.end, noun="counter", first_value=v.number,
                             counted_noun=v.noun) for v in self.count_commands]
        commands.sort(key=lambda c: c.start)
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
            if isinstance(owner, Command) and owner.targets and re.search(r"(?:\band|,)\s+(?:the\s+)?$", between) \
                    and (re.match(r"\s+(?:when|if|once|while)\b", self.text[o.end:]) or any(
                        re.fullmatch(r"\s+(?:after|at|with)\s+", self.text[o.end:p.start]) for p in self.count_phrases)) \
                    and any(last[id(owner)].end <= f.start < o.start for f in self.facts):
                # "start A when S1 is active and B when S2 is active": the verb is only said once.
                owner = Command(owner.action, owner.phrase, o.start, o.start)
                self.verbs.append(owner)
                self.verbs.sort(key=lambda v: v.start)
            elif isinstance(owner, Command) and owner.targets and re.search(r"(?:,|\band)\s+(?:the\s+)?$", between) \
                    and self._delay_after(o) and any(last[id(owner)].end <= d.start < o.start for d in self.durations):
                following = next(d for d in self.durations if d.start >= o.end)
                owner = Command(owner.action, owner.phrase, o.start, o.start, sibling=not following.more)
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
        for v in [v for v in self.verbs if not v.noun and not v.counting]:
            noun = _RESET_NOUN.match(self.text, v.end) or re.search(r"\s(everything)\s", v.phrase)  # "shut everything down"
            if not noun and v.phrase.startswith(_CLEARS):
                noun = _COUNTER_SUBJECT.search(self.text[:v.start])
            if noun and (v.phrase.startswith(_WHOLE_PROCESS_VERBS) or noun.group(1) == "everything" and v.action == ActionType.TURN_OFF):
                words = noun.group(1).split()
                kind = _RESET_NOUNS.get(words[-1], "sequence")
                v.counted_noun = words[0] if len(words) > 1 else ""
                if kind != "sequence" and not v.phrase.startswith(_CLEARS):
                    continue
                if v.phrase.startswith(_CLEARS):
                    v.action = ActionType.RESET
                v.noun, v.targets = kind, []

    def _delay_after(self, o: _Mention) -> bool:
        """Whether the words right after the device give it a delay of its own."""
        return any(o.end <= d.start and re.fullmatch(r"\s*(?:after\s+(?:another\s+)?)?", self.text[o.end:d.start])
                   for d in self.durations)

    def _leads_to_device(self, start: int, end: int) -> bool:
        """Whether a phrase contains a device or its adjectives lead up to one: 'the main drilling | motor'."""
        return any(m.start < end and start < m.end or m.start >= end and re.fullmatch(
            r"(?:\s+(?!(?:and|or|then|when|if)\b)[\w-]+){0,2}\s+", self.text[end:m.start])
            for m in self.facts + self.objects)

    def _in_duration(self, m: re.Match) -> bool:
        return any(self._within(m.span(), (d.start, d.end)) for d in self.durations)

    def _drop_empty_verbs(self) -> None:
        kept: list[Command] = []
        actors = sorted(self.verbs + self.holds, key=lambda a: a.start)
        for v in self.verbs:
            if v.targets or v.noun or v.counting:
                kept.append(v)
                continue
            earlier = [a for a in actors if a.start < v.start and a.targets]
            following = min((a.start for a in actors if a.start > v.start), default=len(self.text))
            has_own = any(v.end <= f.start < following for f in self.facts) or any(
                v.end <= d.start < following for d in self.durations)
            if self.unplaced:
                v.targets = list(self.unplaced)
                kept.append(v)
            elif (unknown := _UNKNOWN_OBJECT.match(self.text, v.end)) and not self._in_duration(unknown):
                if not self._leads_to_device(v.start, unknown.end()):
                    self.problems.append(f"'{self.text[v.start:unknown.end()]}' does not name a known device.")
            elif earlier and has_own:
                v.targets = list(earlier[-1].targets)
                kept.append(v)
        self.dropped = [v for v in self.verbs if v not in kept]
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
            condition = self._read_condition(facts)
            self.phrases.append(_Phrase(owner, kind, facts, condition))
            triggers[kind] = _conjoin(triggers.get(kind, []), condition)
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
        unread = _NEGATION.search(self.text, before, start) or _ONLY_THIS.search(self.text[before:facts[0].start]) \
            or grammar.quantity(self.text[max((m.end() for m in _MARKER.finditer(self.text, before, start)), default=start):start])
        if any(re.search(r"\bthen\b", self.text[a.end:b.start]) for a, b in zip(facts, facts[1:])):
            self.problems.append(f"'{phrase}' is an order of signals, one after the other. Say it step by step, for example 'When Sensor 1 is active, ... "
                                 "Then, when Sensor 2 is active, ...'.")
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
        if fact.edge or fact.completed or fact.lasts:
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

    def _find_run_ons(self) -> dict[Command, Duration]:
        """'When Sensor 1 turns off, keep the fan running for 5 more seconds': a stop that comes 5 seconds late.

        It needs an event at which the device would stop otherwise. "Keep it running for 5 seconds" on a start signal is
        a run of 5 seconds instead, see `_run_time`.
        """
        found: dict[Command, Duration] = {}
        for d in self.durations:
            holds = [h for h in self.holds if h.targets and h.end <= d.start and re.fullmatch(_RUNS_ON, self.text[h.end:d.start])]
            runs = [v for v in self.verbs if d.more and v.action == ActionType.TURN_ON and v.targets and _RUNS.match(v.phrase)
                    and v.end <= d.start and re.fullmatch(rf"(?:\s+(?:the|it|[\w-]+(?:\s+\d+)?)){{0,3}}?{_RUNS_ON}", self.text[v.end:d.start])]
            actor = holds[-1] if holds else runs[-1] if runs else None
            if not actor or self.text[d.end:].lstrip().startswith("before"):
                continue
            others = [v for v in self.verbs if v is not actor]
            following = min((v.start for v in others if v.start > d.end), default=len(self.text))
            earlier = max((v.end for v in others if v.end <= actor.start), default=0)
            events = [f for f in self.facts if f.marker not in _WHILE | _UNTIL and (
                d.end <= f.start < following or earlier <= f.start < actor.start)]
            if not events:
                if d.more and actor in self.holds and set(actor.targets) & {t for v in others for t in v.targets}:
                    self.problems.append(f"'{self.text[d.start:d.end]}' does not say from when. Say 'for 5 more seconds after "
                                         "Sensor 1 turns off', for example.")
                continue
            ends_run = any(f.fact.state == SignalState.OFF or "STOP" in f.fact.device for f in events)
            if d.more and not ends_run and any(v.action == ActionType.TURN_ON and set(v.targets) & set(actor.targets) for v in others):
                self.problems.append(f"'{self.text[d.start:d.end]}' longer than what? Say for example 'keep it on for 5 seconds after Sensor 1 turns off'.")
                continue
            if not d.more and not ends_run:
                continue
            command = Command(ActionType.TURN_OFF, RUNS_ON, actor.start, actor.end, list(actor.targets), run_on=True)
            (self.holds if actor in self.holds else self.verbs).remove(actor)
            self.verbs = sorted([*self.verbs, command], key=lambda v: v.start)
            found[command] = d
        return found

    def _find_lasting_facts(self) -> None:
        """'When Sensor 1 has been active for 5 seconds': the time belongs to the condition. It is not a delay after its beginning:
        a shorter signal must do nothing at all."""
        self.lasting: set[Duration] = set()
        for d in self.durations:
            m = self._measured(d)
            if not m or not m.is_input or m.marker in _WHILE or not self._is_measured(m, d.start):
                continue
            lasts = Lasting(d.seconds, self.text[d.start:d.end], d.given)
            m.fact = replace(m.fact, lasts=lasts)
            i = self.facts.index(m)
            while i and not self.facts[i - 1].has_predicate and self.facts[i - 1].is_input \
                    and grammar.LINK.fullmatch(self.text[self.facts[i - 1].end:self.facts[i].start]):
                i -= 1  # "when Sensor 1 and Sensor 2 have been active for 5 seconds"
                self.facts[i].fact = replace(self.facts[i].fact, lasts=lasts)
            self.lasting.add(d)

    def _measured(self, d: Duration) -> _Mention | None:
        """The condition whose own duration this is: 'Sensor 1 has been active for 5 seconds'."""
        said = [*self.verbs, *self.holds, *self.objects, *self.facts]
        return next((f for f in self.facts if f.marker not in _WHILE and _FOR_HOW_LONG.fullmatch(self.text, f.end, d.start)
                     and not any(f.end <= x.start < d.start for x in said)), None)

    def _is_measured(self, m: _Mention, start: int) -> bool:
        words = self.text[m.start:m.end]
        return bool(re.search(r"\b(?:been|stays?|remains?|held)\b", words) or _WITHOUT_A_BREAK.search(self.text, m.end, start)
                    or _NOTHING_SEEN.search(words))

    def _assign_delays(self, run_ons: dict[Command, Duration]) -> dict:
        delays: dict = {v: Delay(d.seconds, "TON", self.text[d.start:d.end], d.given, d.start) for v, d in run_ons.items()}
        timer = self.inst.timer
        for d in self.durations:
            if d in run_ons.values():
                self.problems += [d.problem] if d.problem else []
                continue
            start, end = d.start, d.end
            words = self.text[start:end]
            if d.problem:
                self.problems.append(d.problem)
            intro = self.text[:start].rstrip()
            waits = re.search(r"\b(?:wait|waits|waiting|delay)(?:\s+(?:for|of|by))?(?:\s+(?:an?|another))?$", intro)
            if re.match(r"\s+before\b", self.text[end:]) and not waits and not re.search(r"\b(?:for|another|wait\w*|after|pause\w*)(?:\s+\w+){0,2}$", intro):
                self.problems.append(f"'{words} before': a PLC cannot know in advance when that will be. Say what happens first and how long after it "
                                     "the other one follows.")
                continue
            if d in self.lasting:
                continue
            # "after motor 1 has been running for 10 seconds": a delay counted from the device's start.
            measured = self._measured(d)
            measured = None if measured and measured.marker in _UNTIL else measured
            from_fact = bool(measured) and (not measured.is_input or self._is_measured(measured, start))
            if measured and not from_fact:
                self.problems.append(f"'for {words}' can mean how long '{self.text[measured.start:measured.end]}' must "
                                     "last, or how long the output runs. Say 'has been active for' or 'run it for'.")
                continue
            waits = waits or from_fact
            pulsed = next((o for o in self.objects if re.fullmatch(r"(?:[\s-]+long)?\s+", self.text[end:o.start])), None)
            if pulsed and re.search(r"\ban?$", intro) and not waits:  # "sound a 2 second alarm"
                self.run_times.append((list(pulsed.devices), Delay(d.seconds, "TON", words, d.given), start))
                continue
            runs_for = re.search(r"\bfor(?:\s+(?:another|about))?$", intro) and not waits
            if runs_for and self._run_time(start, Delay(d.seconds, "TON", words, d.given)):
                continue
            if not (timer or from_fact) or (runs_for and timer.timer_type == "TON"):
                if not d.problem:
                    self.problems.append(f"The duration '{words}' is stated but its role is unclear.")
                continue
            before = [v for v in self.verbs if v.start < start]
            after = [v for v in self.verbs if v.start >= end]
            owner = before[-1] if before else (after[0] if after else None)
            if before and after and not after[0].sibling:
                gap = self.text[end:after[0].start]
                lead = re.sub(r"\b(?:after|wait|waits|for|a|delay|of)\b", "", intro[before[-1].end:]).rstrip()
                adjacent = re.fullmatch(r"[\s,.]*(?:(?:and|then|and then)\s+)?(?:\w+ly\s+|also\s+)?", gap)
                new_clause = lead.endswith((",", ".")) or re.search(r"\b(?:and|then)$", lead)
                if new_clause or (adjacent and (waits or "and" not in gap)):
                    owner = after[0]
            if owner in delays:
                self.problems.append(f"'{words}' is a second delay for the same command.")
                continue
            delays[owner] = Delay(d.seconds, "TON" if self.run_times or from_fact else timer.timer_type, words, d.given, start)
            if owner and owner.start < start:
                self.trailing_delays.add(id(delays[owner]))
        if self.run_times:
            for delay in delays.values():
                delay.timer_type = "TON"
        if timer and not self.durations and find_timer(_DELAY_REFERENCE.sub(" ", self.text)):
            owner = self.verbs[0] if self.verbs else None
            delays[owner] = Delay(timer.preset, timer.timer_type, "unspecified duration")
        return delays

    def _run_time(self, at: int, delay: Delay) -> bool:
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
        self.run_times.append((targets, delay, at))
        return True

    # -- triggers ------------------------------------------------------

    def _resolve_triggers(self, owned: dict, delays: dict) -> list[Command]:
        leading = owned.get(None, {})
        lead = _conjoin(leading.get("while", []), leading.get("when", []))
        previous: Command | None = None
        result: list[Command] = []
        ends = [(Command(ActionType.TURN_OFF, f"for {delay.text}", 0, 0, targets, delay=delay, run_time=True), at)
                for targets, delay, at in self.run_times]
        for i, v in enumerate(self.verbs):
            own = owned.get(v, {})
            conditions = _conjoin(own.get("while", []), own.get("when", []))
            if v.counting and own.get("while") and own.get("when"):
                # "Count with Sensor 1 while the conveyor runs": starting the conveyor in front of a product is no product.
                conditions = _conjoin(own["while"], [[_as_edge(f) for f in a] for a in own["when"]])
            v.delay = delays.get(v)
            v.maintained = bool(own.get("while") or previous is None and leading.get("while"))
            begins = self._divide(v, previous)
            if previous and previous.run_on and v.action == ActionType.TURN_OFF and not (v.delay or conditions) \
                    and set(v.targets) <= set(previous.targets):
                continue  # "keep it running for 5 more seconds and then stop it"
            over = next((end for end, at in ends if previous and previous.end <= at < v.start and set(end.targets) == set(previous.targets)
                         and _THEN.search(self.text[at:v.start])), None)
            if over and v.action == ActionType.TURN_OFF and not (v.delay or conditions) and set(v.targets) <= set(previous.targets):
                continue  # "run it for 5 seconds and then stop it"
            if v.awaited or v.required:
                v.trigger = begins
                if previous and not v.delay and not _THEN.search(self.text[previous.end:v.start]):
                    v.trigger = previous.trigger  # "After 5 seconds, stop A and start B only if S": the delay counts for B as well
                    v.maintained = previous.maintained
                    v.delay = None if id(previous.delay) in self.trailing_delays else previous.delay
                elif previous and not begins:
                    v.trigger = [_results_of(previous)]
            elif previous is None:
                v.trigger = _conjoin(lead, conditions) if conditions else [list(a) for a in lead]
                if not v.trigger and (not v.delay or i + 1 < len(self.verbs) and self.verbs[i + 1].sibling):
                    v.trigger = self._shared_trailing_trigger(i, owned)
            elif previous.counting and not v.counting and not any(f.count for a in conditions for f in a):
                # "Count 10 parts with Sensor 1, then ..."
                if previous.counting.number is None:
                    self.problems.append(f"It is not clear at which count '{v.phrase}' should happen. Say 'after 10 products', for example.")
                v.trigger = _conjoin([_results_of(previous)], conditions)
            elif conditions:
                v.trigger = conditions
            elif v.sibling:
                v.trigger = [list(a) for a in previous.trigger]
            elif v.action == previous.action == ActionType.TURN_ON and not v.delay and set(v.targets) <= set(previous.targets):
                v.trigger, v.delay = previous.trigger, previous.delay  # "starts after 5 seconds and runs until ..."
            elif re.search(r"\b(?:otherwise|else)\b", self.text[previous.end:v.start]):
                v.trigger = self._otherwise(previous)
            else:
                gap = self.text[previous.end:v.start]
                if over:  # "run A for 5 seconds and then start B": B follows the end of A's time, not its beginning
                    v.trigger = [[replace(f, state=SignalState.OFF) for f in _results_of(previous)]]
                    if over not in result:
                        result.append(over)
                elif v.delay and not previous.delay and previous.trigger and v.action == previous.action == ActionType.TURN_OFF:
                    v.trigger = previous.trigger  # "stop A at once and B after 4 seconds": also if A was not running
                elif v.delay or _THEN.search(gap):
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
        result += [end for end, _ in ends if end not in result]
        for h in self.holds:
            h.while_trigger = owned.get(h, {}).get("while", [])
            h.released = [d for m in self.let_go for d in m.devices]
        return result

    def _divide(self, v: Command, previous: Command | None) -> FactTrigger:
        """Tell what starts the command, or its delay (returned), from what it still waits for when the delay is over (`awaited`) and
        from what must be so all the time that the device runs (`required`).

        "When S1 is active, start A after 5 seconds if S2 is active": S1 begins the delay. If S2 began it too, or alone, A would
        start on S2 without the step that it belongs to, and S2 would not be looked at when A really starts. A later command of
        the same sentence is linked to the one before it in the same way: "start A and then start B only if S2 is active".
        "Only if" means the same with and without a delay: beside another start it is a requirement. Nothing is returned, and nothing
        divided, if the conditions of the command are one start condition.
        """
        phrases = [p for p in self.phrases if p.owner is v or p.owner is None and previous is None]
        phrases = [p for p in phrases if p.kind in ("when", "while")]
        if not phrases or v.counting or v.run_on or v.noun or v.action not in (ActionType.TURN_ON, ActionType.TURN_OFF):
            return []
        if v.delay and v.delay.timer_type != "TON":
            return []
        phrases = [part for p in phrases for part in self._clauses(p, v)]
        if v.delay:
            step = bool(previous or self.implicit or self.earlier)
            named = any(p.facts[0].marker == "after" for p in phrases)  # "5 seconds after Start is pressed"
            begins = [p for p in phrases if self._begins_delay(p, v, step or named)]
            if not begins and not step:
                resting = [a for p in phrases for a in p.trigger if _at_rest(a)]
                if resting:
                    said = self.text[phrases[0].facts[0].start:phrases[-1].facts[-1].end]
                    self.problems.append(
                        f"Nothing says what '{v.delay.text}' counts from: '{said}' is only a condition, and it can already be true when "
                        "the PLC starts. Say for example '5 seconds after Start is pressed', or give the step before it first.")
                    sensor = resting[0][0].device.replace("_", " ").title()
                    self.questions.append((f"What starts the {v.delay.text} before {' and '.join(v.targets)} starts?", [
                        f"{v.delay.text} after Start is pressed", f"{v.delay.text} after {sensor} turns off"]))
                return []
            leading = [p for p in phrases if p.facts[-1].end <= min(v.start, v.delay.at) and any(map(_at_rest, p.trigger))]
            if leading and not begins:
                v.notes.append(_from_the_step(v.delay, self.text[leading[0].facts[0].start:leading[-1].facts[-1].end]))
        elif not previous:
            required = [p for p in phrases if v.action == ActionType.TURN_ON and self._is_requirement(p, v) and _are_states(p.trigger)]
            begins = [p for p in phrases if p not in required]
            named = {f.device for p in required for a in p.trigger for f in a}
            if not required or not begins and all(step.device in named for step in self.implicit):
                v.permissive = v.permissive or ("start" if required and required[0].kind != "while" else "")
                return []  # nothing else starts it, unless another instruction does: see `_apply_permissives`
            v.permissive = ""
        elif v.permissive:
            return []
        else:
            begins = []
            gap = self.text[previous.end:v.start]
            shares_delay = previous.delay and previous.delay.timer_type == "TON" and not previous.run_on \
                and id(previous.delay) not in self.trailing_delays
            if not shares_delay and not _THEN.search(gap) and not all(self._is_requirement(p, v) for p in phrases):
                return []  # "start A when S1 is active and start B when S2 is active"
            if set(v.targets) & set(previous.targets):
                return []  # "start A after 5 seconds and stop it when S": S ends what the delay has begun
        for p in [p for p in phrases if p not in begins]:
            if _are_states(p.trigger) and v.action == ActionType.TURN_ON and self._is_requirement(p, v):
                v.required = _conjoin(v.required, p.trigger)
                v.required_said = v.required_said if p.kind == "while" else "start"
            else:
                v.awaited = _conjoin(v.awaited, p.trigger)
            self.gates += p.facts
        if (v.awaited or v.required) and v.delay:
            v.permissive = ""
        found: FactTrigger = []
        for p in begins:
            found = _conjoin(found, p.trigger)
        return found

    def _clauses(self, p: _Phrase, v: Command) -> list[_Phrase]:
        """"5 seconds after Start is pressed, only if S is off" is said in one breath, but it is two conditions: Start begins the
        delay, S counts when it is over. The parts must say together what the whole phrase says; otherwise it stays whole."""
        parts = [[p.facts[0]]]
        for a, b in zip(p.facts, p.facts[1:]):
            joined = grammar.tokens(self.text[a.end:b.clause_start])
            begins_clause = b.clause_start >= a.end and b.marker in _IF | _UNLESS and "OR" not in joined
            if b.marker == "after" and v.delay and a.end <= v.delay.at < b.start:
                parts.append([b])  # "only if S is off, 5 seconds after Start is pressed"
            elif begins_clause and ("AND" not in joined or self._is_requirement(_Phrase(p.owner, p.kind, [b], []), v)):
                parts.append([b])
            else:
                parts[-1].append(b)
        if len(parts) == 1:
            return [p]
        said = len(self.problems), len(self.reading_notes)
        clauses = [_Phrase(p.owner, p.kind, facts, self._read_condition(facts)) for facts in parts]
        unclear = len(self.problems) > said[0]
        del self.problems[said[0]:], self.reading_notes[said[1]:]
        together: FactTrigger = []
        for clause in clauses:
            together = _conjoin(together, clause.trigger)
        same = {frozenset(map(repr, a)) for a in together} == {frozenset(map(repr, a)) for a in p.trigger}
        return clauses if same and not unclear else [p]

    def _begins_delay(self, p: _Phrase, v: Command, follows: bool) -> bool:
        """Whether the delay of `v` counts from this condition. `follows`: there is a step before it that it can count from."""
        first, last = p.facts[0], p.facts[-1]
        if first.marker == "after":
            return True  # "5 seconds after S is active, start A"
        if last.end <= min(v.start, v.delay.at):
            # "When S is active, start A after 5 seconds": S begins it. "If S is off, start A after 5 seconds" does not say what
            # begins it if there is a step before it: S is off already when the PLC starts, so A would start on its own.
            only_if = p.kind != "while" and self._is_requirement(p, v) and all(f.is_input for f in p.facts)
            absent = any(_is_so_at_rest(a) and any(_ABSENT.search(f.text) for f in a) for a in p.trigger)
            return not (v.action == ActionType.TURN_ON and (absent or follows and (only_if or any(map(_is_so_at_rest, p.trigger)))))
        if v.delay.at < v.start or p.kind == "while" or first.marker not in _EVENT_MARKERS or self._is_requirement(p, v):
            return False  # "After 5 seconds, start A when S is active", "Start A after 5 seconds if S is active"
        return not (follows and any(map(_at_rest, p.trigger)))  # "Start A after 5 seconds when S is active"

    def _is_requirement(self, p: _Phrase, v: Command) -> bool:
        """'only if', 'unless' and 'as long as' say what must be so for the device to run, not what starts it."""
        first = p.facts[0]
        about_verb = p.owner is not None and (bool(v.permissive) or bool(re.search(r"\bonly\s+$", self.text[:v.start])))
        return p.kind == "while" or first.marker in _REQUIREMENTS or about_verb \
            or bool(re.match(r"only\b", self.text[first.clause_start:]))

    def _apply_gates(self, commands: list[Command]) -> list[Command]:
        """What is needed all the time becomes a requirement of its own, unless nothing else starts the device. Without a delay the other
        conditions count at once."""
        result: list[Command] = []
        for c in commands:
            result.append(c)
            if not c.delay:
                c.trigger, c.awaited = _conjoin(c.trigger, c.awaited), []
            if c.required and not c.delay and not c.trigger:
                c.trigger, c.required, c.permissive = c.required, [], c.required_said
            elif c.required:
                result.append(Command(c.action, c.phrase, c.start, c.end, list(c.targets), trigger=c.required,
                                      permissive=c.required_said))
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
        siblings = list(takewhile(lambda v: v.sibling, self.verbs[i + 1:]))
        if siblings:
            return next(([list(a) for a in when] for v in siblings if (when := owned.get(v, {}).get("when"))), [])
        later = next((d.start for d in self.durations if this.end <= d.start and re.fullmatch(
            r"\s+(?:later|after\s+that)\s*,?\s*", self.text[d.end:following.start])), following.start)  # "and 5 seconds later start B"
        joined = re.search(r"\band\s+(?:also\s+|then\s+)?(?:after\s+)?$" if later != following.start else r"\band\s+(?:also\s+)?$",
                           self.text[:later])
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
                commands.append(Command(ActionType.TURN_OFF, RUNS_ON, h.start, h.end,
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
        if self.unplaced and not words and set(orphans) <= set(self.unplaced):
            words = ["it"]  # nothing says what to do with the device that "it" or "both" stands for
        action = {"": ActionType.TURN_ON, "on": ActionType.TURN_ON, "off": ActionType.TURN_OFF}.get(
            next((w for w in words if w in ("on", "off")), " ".join(words)))
        if {"on", "off"} <= set(words) or any(_RELEASE.search(self.text[:o.start]) for o in self.objects):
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
        for start, end in spans + [(d.start, d.end) for d in self.durations]:
            text[start:end] = " " * (end - start)
        rest = _FILLER.sub(" ", _TRIGGER_WORDS.sub(" ", _MARKER.sub(" ", "".join(text))))
        return re.findall(r"[a-z]+", rest)

    def _attach_implicit(self, commands: list[Command]) -> None:
        ordered = [c for c in commands if c.phrase != "until" and not c.run_time and not c.counting]
        if not ordered:
            return
        first = ordered[0]
        starts_late = first.delay and first.delay.timer_type == "TON" and first.action == ActionType.TURN_ON
        if self.earlier and starts_late and any(map(_at_rest, first.trigger)) and not any(
                f.transition or f.device in {e.device for e in self.earlier} for a in first.trigger for f in a):
            # "When S turns off, start A after 5 seconds": S is off already when the PLC starts, so it only counts after the step.
            first.notes.append(_from_the_step(first.delay, " or ".join(a[0].text for a in first.trigger if _at_rest(a))))
            first.trigger = _conjoin([self.earlier], first.trigger)
            return
        if self._says_from_when(first):
            return  # "10 seconds after Motor 2 starts": the time does not count from the previous step
        links = self.implicit
        if first.delay and first.delay.timer_type == "TON" and not first.trigger:
            links = links or self.earlier  # an input of the sentence is only about a condition, or about another command
        if self.held_fact and not first.trigger and first.action == ActionType.TURN_ON:
            links = [self.held_fact]
        stated = {f.fact.device for f in self.facts if f.fact not in links and f not in self.gates}
        links = [link for link in links if link.device not in stated]
        if not links:
            return
        original = first.trigger
        first.trigger = _conjoin([links], original) if original else [links]
        for c in ordered[1:]:
            if c.trigger is original:
                c.trigger = first.trigger

    def _says_from_when(self, command: Command) -> bool:
        """Whether the event that a delay counts from is stated. "Then, 10 seconds after ..." follows on all the same."""
        if not command.trigger or _FOLLOWS_ON.search(self.text):
            return False
        if _THEN.search(self.text):
            return True  # "When Start is pressed, run A for 5 seconds and then start B": this "then" joins the parts of one sentence
        if not command.delay:
            return False
        # "When Start is pressed, wait 10 seconds, then start the fan": this "then" joins the parts of one sentence.
        stated_before = any(m.fact and m.end <= self.text.find(command.delay.text) for m in self.facts)
        return stated_before or any(f.transition for a in command.trigger for f in a)

    def _check_counts(self, commands: list[Command]) -> None:
        self.problems += [problem for c in commands if (problem := counting_problem(c))]
        for c in [c for c in commands if c.counting and not c.counting.problem]:
            # "by Sensor 1 and Sensor 2", but not "when Sensor 1 and Sensor 2 are active"
            named = list(dict.fromkeys(f.fact.device for f in self.facts if f.is_input and not f.marker and not f.has_predicate and any(
                f.fact.device == x.device for a in c.trigger for x in a)))
            if len(named) > 1 and len(c.trigger) == 1:
                c.counting = replace(c.counting, problem=f"'{c.phrase}' names {' and '.join(named)}: it is not clear whether each of them "
                                                         "counts or only both together. Use a counter for each, or say 'when both are active'.")
                self.problems.append(c.counting.problem)
        for d in self.durations:
            for p in self.count_phrases:
                between = self.text[min(d.end, p.end):max(d.start, p.start)]
                if re.fullmatch(r"\s*,?\s*(?:and|or|plus)\s+(?:(?:after|also|then)\s+)*", between):
                    first, last = sorted([(d.start, d.end), (p.start, p.end)])
                    self.problems.append(f"'{self.text[first[0]:last[1]]}': it is not clear whether the time begins together with the "
                                         "counting or after it. Say which comes first, e.g. 'after 10 products, wait 5 seconds, then ...'.")

    # -- completeness --------------------------------------------------

    def _check_lasting(self, commands: list[Command]) -> None:
        """'If Sensor 1 stays off for 20 seconds while the conveyor is running': the time may only count while it runs. No timer does
        that yet. Without it the time also passes before the conveyor starts, and then the conveyor can never start."""
        for f in [f for c in commands for a in c.trigger + c.awaited for f in a if f.count and f.lasts]:
            problem = f"'{f.text}' with '{f.lasts.text}': it is not clear whether each signal has to last that long or the time follows the last one. " \
                      "Say for example 'after Sensor 1 has been active 3 times, wait 5 seconds, then ...'."
            if problem not in self.problems:
                self.problems.append(problem)
        stopped = {t for c in commands if c.action == ActionType.TURN_OFF for t in c.targets}
        for d in self.durations:
            for m in self.facts if d in self.lasting else []:
                if not m.is_input and not m.fact.lasts and (m.marker in _WHILE or stopped & set(m.devices)):
                    self.problems.append(f"The time of {self.text[d.start:d.end]} may only count while "
                                         f"'{self.text[m.start:m.end]}'. The ladder cannot do that yet.")

    def _condition_begins(self, f: _Mention) -> int:
        """Where the words begin that say how this condition counts: 'when at least one of', 'and neither'."""
        before = max([x.end for x in [*self.facts, *self.objects, *self.verbs, *self.holds] if x.end <= f.start], default=0)
        marker = max((m.start() for m in _MARKER.finditer(self.text, before, f.start)), default=min(f.clause_start, f.start))
        return max(before, marker)

    def _state_words(self, start: int, end: int) -> list[tuple[int, int, frozenset[str]]]:
        """Which words of a condition are read as its state. What a sensor detects is no state: 'Sensor 1 detects a missing part'."""
        seen = _DETECTS.search(self.text, start, end)
        if not seen:
            return [(start, end, _STATE_WORDS)]
        return [(start, seen.end(), _STATE_WORDS), (seen.end(), end, _STATE_WORDS - _STATE_IS_OFF)]

    def _check_unread(self, commands: list[Command]) -> None:
        """Report numbers and condition clauses that no part of the result accounts for."""
        read = [(m.start, m.end) for m in self.facts + self.objects + self.let_go] + [(d.start, d.end) for d in self.durations]
        read += self.counting_spans
        for m in _NUMBER.finditer(self.text):
            inside = any(s <= m.start() < e for s, e in read)
            if not inside:
                self.problems.append(f"The number '{m.group()}' was not matched to a device, duration or count.")

        for m in _UNKNOWN_PURPOSE.finditer(self.text):
            if not self._leads_to_device(m.start(), m.end()) and not self._in_duration(m):
                self.problems.append(f"'{m.group()[3:].strip()}' does not name a known device.")

        for m in self.facts + self.objects:
            words = re.search(r"\b(?:(no|any|every|each)|(only))\s+(?:the\s+)?$", self.text[:m.start])
            unnumbered = not re.search(r"\d", self.text[m.start:m.end]) and re.search(r"_\d+$|^SENSOR$", m.devices[0])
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

        for c in [c for c in commands if c.delay and len(c.targets) > 1]:  # "start Motor 1 and, 5 seconds later, Motor 2"
            places = [o.start for o in self.objects if o.start >= c.start and set(o.devices) & set(c.targets)] or [0]
            late = next((d for d in self.durations if d.start == c.delay.at), None)
            if late and (places[0] < late.start < places[-1] or late.start > places[-1] > places[0] and (
                    re.match(r"\s+later\b", self.text[late.end:]) or any(places[0] < f.start < places[-1] for f in self.facts))):
                self.problems.append(f"It is not clear for which of {' and '.join(c.targets)} the '{c.delay.text}' are meant. Use one instruction for "
                                     "each, for example 'Start Motor 1 when Start is pressed. After 5 seconds, start Motor 2.'")
        for f in self.facts:
            if f.marker == "after" and f.is_input and not f.has_predicate and re.sub(r"_\d+$", "", f.devices[0]) in FAULT_INPUTS and any(
                    c.action == ActionType.TURN_ON and any(x is f.fact for a in c.trigger for x in a) for c in commands):
                # "After the emergency stop, start again only when Reset is pressed": read as a condition, it would have to be active
                self.problems.append(f"'after {self.text[f.start:f.end]}' does not say whether it is over. Say for example 'After an emergency stop, the "
                                     "motor must not restart until Reset is pressed.'")
            if f.marker == "after" and not (f.is_input or f.has_predicate or f.count or f.edge) and any(
                    c.action == ActionType.TURN_OFF and [f.fact] in [[x for x in a if x is f.fact] for a in c.trigger] for c in commands):
                said = self.text[f.start:f.end]
                self.problems.append(f"'after {said}' can mean after it has started or after it has stopped. Say 'after {said} has stopped', for example.")
        if m := re.search(r"\bboth\s+(when|if|after)\b[^.]*?\band\s+(?:also\s+)?\1\b", self.text):
            self.problems.append(f"'{m.group()}': it is not clear whether each of the two is enough or both are needed together. Say 'when A or when B', "
                                 "or 'when A and B at the same time'.")
        for o in self.objects:  # an order, and not the safety interlock
            if m := _INTERLOCKS.search(self.text[:o.start]):
                self.problems.append(f"'{self.text[m.start('order'):o.end]}' does not say which one must wait for the other. Say for example 'Motor 1 must "
                                     "not run while Motor 2 is running. Motor 2 must not run while Motor 1 is running.'")

        for m in _UNKNOWN_UNIT.finditer(self.text):
            if not self._in_duration(m) and not self._about_count(m.start()) and not _VERBS.match(self.text, m.start("unit")) \
                    and not any(_device_verbs(self.text, o) for o in self.objects if o.start < m.start("unit") <= o.end + 1):
                self.problems.append(f"'{m.group('time')}' is no time: '{m.group('unit')}' is not a known unit.")

        if re.match(r"\s*(?:otherwise|else)\b", self.text):
            self.problems.append("It is not clear which condition 'otherwise' refers to. Repeat the condition.")

        for m in _BUTTON_PRESS.finditer(self.text):
            if not any(f.clause_start < m.end() and m.start() <= f.end + 1 for f in self.facts) \
                    and not any(o.start <= m.start() < o.end for o in self.objects):
                self.problems.append(f"'{m.group()}' does not name a known button.")

        for a, b in zip(self.facts, self.facts[1:]):
            if a.end > a.start and b.end > b.start and re.fullmatch(r"\s+(?:(?:the|a|an)\s+)?", self.text[a.end:b.start]):
                self.problems.append(f"'{self.text[a.start:b.end]}': say 'and' or 'or' between the two.")

        spans = read + [(a.start, a.end) for a in self.verbs + self.holds]
        for m in _UNKNOWN_CLAUSE.finditer(self.text):
            clause = m.group("clause")
            if not any(s < m.end() and m.start("clause") < e for s, e in spans) and not _ACTIVITY_END.search(m.group()):
                self.problems.append(f"The condition '{clause}' does not refer to a known device.")

        for m in _CALENDAR.finditer(self.text):
            self.problems.append(f"'{m.group()}' is a time of the calendar. A timer only measures how long something takes: say which signal "
                                 "starts it.")

        for m in _CIRCUMSTANCE.finditer(self.text):
            at, end = m.span(m.lastgroup)
            if not any(s < end and at < e for s, e in spans) and not _NO_CONDITION.match(self.text, at):
                self.problems.append(f"The condition '{self.text[at:end]}' does not refer to a known device.")

        for m in re.finditer(r"\bbefore\b", self.text):
            # "after a 5 second delay before", "wait 5 seconds after Start is pressed before starting ..."
            timed = any(d.end <= m.start() and not any(d.end <= v.start < m.start() for v in self.verbs)
                        for d in self.durations)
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
            known = known or any(m.end() <= d.start < stop or d.start <= m.start() < d.end for d in self.durations)
            known = known or any(m.end() <= h.start < stop + 1 for h in self.holds)
            known = known or (self.holds and _ONCE_ON.match(rest))
            known = known or any(m.end() <= x.start < stop + 1 for x in self.let_go)
            known = known or (self.implicit and self.inst.depends_on_contact == "NC")
            if not known and word == "during" and commands and re.match(rf"\s+{_DELAY_NOUN}", rest) and all(
                    c.action in (ActionType.TURN_OFF, ActionType.RESET, ActionType.INHIBIT) for c in commands):
                for c in commands:
                    c.notes.append("'During the delay' was not kept separate: the stop also applies afterwards.")
                known = True
            if not known:
                clause = self.text[m.start():stop].strip(" ,")
                problem = f"The condition '{clause}' does not refer to a known device."
                if not any(re.search(r"does not refer to a known", p) and p.split("'")[1] in clause for p in self.problems):
                    self.problems.append(problem)
        nobody = unnamed(self.text)
        if nobody and not any(f.start < nobody.end() and nobody.start() < f.end for f in self.facts):
            after = next((self.text[d.start:d.end] for d in self.durations if self.text[nobody.end():d.start].strip() == "for"), None)
            follows = (f"The duration '{after}' is stated but its role is unclear.", f"The condition '{nobody.group()}' does not refer to a known device.")
            self.problems = [what_is_missing(self.text), *[p for p in self.problems if p not in follows]]
        # A command, a hold and a count can go on over words that nobody reads: "keep motor 1 slowly running". So their words are looked at one by one.
        words = [m.span() for v in self.verbs for m in (re.compile(r"\S+").match(self.text, v.start),
                                                        re.compile(r"\b(?:up|out|over|back)$").search(self.text, v.start, v.end)) if m]
        words += [m.span() for h in self.holds for m in [re.compile(r"\S+").match(self.text, h.start)] if m]
        if self.implicit and all(f.state == SignalState.OFF for f in self.implicit):  # "turn it on for 1 second, then turn it off and ...": it is off then
            words += [(v.start, v.end) for v in self.dropped if v.action == ActionType.TURN_OFF]
        used = [(a.start, a.end) for a in self.verbs + self.holds + self.count_phrases]
        words += [m.span() for a, b in used for m in MUST_BE_USED.finditer(self.text, a, b)]
        words += [m.span() for f in self.facts for m in grammar.words(self.text, self._condition_begins(f), f.end + len("but not both together"))]
        words += [m.span() for p in self.count_phrases for m in [re.compile(r"\b(?:twice|thrice)$").search(self.text, p.start, p.end)] if m]
        counted = {(m.start, m.end) for m in self.facts if m.count} | set(self.counting_spans)
        things = {n for c in self.countings for n in c.noun.split()} | {n for a, b in counted for n in re.findall(r"\d\s+([a-z]+)", self.text[a:b])}
        conditions = {(m.start, m.end) for m in self.facts} - counted
        self.unread = unread_words(
            self.text, [span for span in read if span not in counted | conditions] + self.raw + words + self.assumed_words
            + [m.span() for marks in (_MARKER, _ACTIVITY_END) for m in marks.finditer(self.text)],
            [(*span, COUNTING_WORDS | {n for n in things if not NO_NAME.fullmatch(n)}) for span in counted]
            + [part for span in conditions for part in self._state_words(*span)] + [(h.start, h.end, _STATE_WORDS) for h in self.holds])
        if self.unread and not self.problems and (commands or self.holds):
            self.problems.append(self.unread)
        for c in commands:
            c.notes += [n for n in self.reading_notes if n not in c.notes]


def _is_lamp(devices: list[str]) -> bool:
    return bool(devices) and all(re.fullmatch(r"INDICATOR_LAMP(?:_\d+)?", d) for d in devices)


def _conjoin(a: FactTrigger, b: FactTrigger) -> FactTrigger:
    if not a or not b:
        return a or b
    return [x + [f for f in y if f not in x] for x in a for y in b]


def _at_rest(alternative: list[Fact]) -> bool:
    """Whether this is already so while every device is off, as right after power-up."""
    return all(f.state == SignalState.OFF and not f.edge and not f.count for f in alternative)


def _are_states(trigger: FactTrigger) -> bool:
    """Whether these conditions can be so all the time that something runs. A button is pressed for a moment, and an event is over at once."""
    return all(not (f.edge or f.count or f.lasts) and not ("BUTTON" in f.device and f.state == SignalState.ON) for a in trigger for f in a)


def _from_the_step(delay: Delay, said: str) -> str:
    return f"'{delay.text}' does not begin before the step that comes before it, because '{said}' is already so when the PLC starts."


def _is_so_at_rest(alternative: list[Fact]) -> bool:
    """The same for a state ("is not active"), not for something that happens ("turns off", "is released")."""
    return _at_rest(alternative) and not any(f.transition or f.happens for f in alternative)


def counting_problem(command: Command) -> str:
    """Why this cannot be counted by one counter, or nothing."""
    if not command.counting or len(command.trigger) <= 1:
        return ""
    return (f"'{command.phrase}' has more than one signal to count. If two of them come at the same time, one would be missed: "
            "use a counter for each.")


def _as_edge(fact: Fact) -> Fact:
    return fact if fact.edge or fact.count else replace(fact, edge="RISING" if fact.state == SignalState.ON else "FALLING")


def _results_of(command: Command) -> list[Fact]:
    if command.counting:
        c = command.counting
        return [Fact(COUNTED, text=command.phrase, transition=True, count=Count(None if c.down else c.number, c.noun, zero=c.down))]
    off = command.action in (ActionType.TURN_OFF, ActionType.RESET)
    return [Fact(t, SignalState.OFF if off else SignalState.ON, True) for t in command.targets]
