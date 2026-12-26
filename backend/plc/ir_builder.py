"""Build the semantic IR from enriched instructions."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, replace
from itertools import product

from .binding import COUNTED, RUNS_ON, Command, Delay, Fact, FactTrigger, bind, counting_problem
from .counting import UP_AND_DOWN, Count, cannot_begin, mentions_counting, plural, same_noun, singular
from .dictionary import ABORT_INPUTS, INPUTS, MOMENTARY_PATTERNS, OUTPUTS
from .durations import asks_for_pause, is_wait
from .expressions import all_of, as_states, negate, paths, satisfying_values, to_text
from .expressions import Device as DeviceOn
from .ir import CounterType, TimerType
from .names import kind_of
from .memory_grammar import Reading, is_retentive, read_rule
from .parser import ParsedInstruction, named_outputs
from .program_ir import (
    ActionType, Condition, ConditionKind, ControlKind, Counter, Device, DeviceRole, GivenAmount, MemoryRule, MemoryRuleKind, MemoryScope,
    Operation, OperationRole, ProgramIR, Question, QuestionKind, Relationship, Resolution, RestartInhibit, Sequence, SequenceControl,
    SignalState, State, StateValue, Statement, Timer, Trace, Trigger, Unresolved, trigger_expression,
)
from .relationship_graph import RelationshipEdge, RelationshipGraph, RelType
from .unread import POWER_WORDS, unread_words

# LEVEL_SENSOR is split into these two by the context engine.
_INPUT_TYPES = set(INPUTS) | {"LEVEL_LOW", "LEVEL_HIGH"}
_OUTPUT_TYPES = set(OUTPUTS)
_ENDS_ON = (ActionType.TURN_OFF, ActionType.RESET)

# Targets that stand for something only known once every instruction has been read.
_PLACEHOLDERS = ("TIMER", "TIMERS", "COUNTER", "COUNTERS", "SEQUENCE", "LATCH")

_ONCE = re.compile(
    r"\b(?:only|just)\s+once\b|\bonce\s+only\b|\b(?:one|single)\s+cycle\b|\bnot\s+(?:be\s+)?repeat(?:ed)?\b")
_REPEAT = re.compile(
    r"\brepeat(?:s|ed|ing)?\b(?!\s+(?:\w+\s+){0,3}(?:\d+|two|three|four|five|six|seven|eight|nine|ten)\s+times)"
    r"|\bkeep\s+(?:alternating|repeating|cycling)\b"
    r"|\bwait\s+for\s+the\s+next\b|\bcontinuous\s+cycle\b|\bcycle\s+continuously\b")
# Not in a sentence that counts: "decrease the count for every product" only says what is counted.
_EACH_PRODUCT = re.compile(r"\bfor\s+(?:each|every|the\s+next)\s+(?:product|part|object|item|piece|cycle)\b")
# An instruction that continues the one before it: "then ...", "after 5 seconds, ...".
_NEXT_STEP = re.compile(r"\s*(?:and\s+)?(?:then|next|after\s+(?:that|this)|afterwards?|finally|lastly"
                        r"|(?:after|for|wait)\s+(?:another\s+)?[\d.]+\s*(?:s|m|h|seconds?|minutes?|hours?|ms|milliseconds?))\b", re.I)
_THEN = re.compile(r"\b(?:then|next|finally|subsequently)\b|\bafter\s+that\b|\bfollowing\s+this\b")
_ACTIVITY = re.compile(r"\b([a-z]+ing)\s+$")
# "press Start once": one press is enough, so what it starts has to be remembered.
_ONE_PRESS = re.compile(
    r"\b(?:press|push|hit|click)(?:es|ed|ing)?\b(?:\s+(?!and\b|or\b|when\b|if\b)[\w-]+){0,4}?\s+(?:only\s+|just\s+)?once\b"
    r"(?!\s+(?:the|it|motor|sensor)\b)"
    r"|\b(?:one|single|short|brief|momentary)\s+(?:press|push|click)\b|\b(?:press|push)(?:ed)?\s+(?:and\s+releas|briefly|momentarily)")
_NO_LATCH = re.compile(r"\s*(?:do\s+not|never)\s+(?:latch|seal)\b")
# "while Start is pressed", "jog": the output follows the signal, whatever else is said.
_ONLY_AS_LONG = re.compile(
    "|".join(MOMENTARY_PATTERNS) + r"|\b(?:while|as\s+long\s+as)\b|\bpress(?:ing|ed)?\s+and\s+hold|\bhold(?:ing)?\s+(?:down\s+)?(?:the\s+)?"
    r"(?:start|push|jog|run)\b|\bjog")
# "stop both motors", "stop everything", but not "when both sensors are active, stop Motor 1"
_GENERAL = re.compile(r"\b(?:all|every\w*|both)\b(?!\s+(?:of\s+)?(?:the\s+)?(?:\w+\s+)?(?:sensors?|switch(?:es)?|buttons?|inputs?|signals?)\b)")
_INDEPENDENT = re.compile(r"\bindependent(?:ly)?\b|\bat\s+any\s+(?:time|moment)\b|\bon\s+its\s+own\b|\bseparately\b|\bregardless\b")
_SIGNALLING = ("INDICATOR_LAMP", "ALARM")  # they show what is going on, so they usually follow their sensor alone


def split_device_id(device_id: str) -> tuple[str, int | None]:
    base, _, suffix = device_id.rpartition("_")
    return (base, int(suffix)) if base and suffix.isdigit() else (device_id, None)


def device_role(device_id: str) -> DeviceRole | None:
    kind = kind_of(device_id)
    if kind in _OUTPUT_TYPES:
        return DeviceRole.OUTPUT
    return DeviceRole.INPUT if kind in _INPUT_TYPES else None


def _no_sensor(noun: str) -> str:
    """'Count each filled bottle': what is counted is known, but not what detects it."""
    noun = noun or "product"
    if noun in ("press", "activation", "signal", "pulse", "detection", "cycle"):
        return f"Nothing says what counts each {noun}. Say for example 'After Start has been pressed 3 times'."
    return f"The sensor that detects each {noun} is missing. Name it, e.g. 'Count every {noun} detected by the {noun} sensor'."


def uses_stop_device(ir: ProgramIR, op: Operation) -> bool:
    """A stop caused by a stop button or a protective device. What it means for the process is decided by `_Builder._role_of_stop`."""
    trigger = ir.device_trigger(op)
    return op.action in _ENDS_ON and bool(trigger) and all(
        any(kind_of(ir.condition(c).source) in ABORT_INPUTS for c in alternative)
        for alternative in trigger)


def build_ir(instructions: list[ParsedInstruction]) -> ProgramIR:
    return _Builder().build(instructions)


@dataclass(eq=False)
class _Counted:
    """'Count every product detected by Sensor 1': what a counter counts, and in which direction."""
    facts: FactTrigger
    down: bool
    noun: str
    number: int | None  # the number to count to, or to count down from
    statements: list[str]
    order: int
    problem: str = ""   # why it cannot be counted

    @property
    def signal(self) -> str:
        return " or ".join(" and ".join(f"{f.device} {f.edge or f.state.value}" for f in a) for a in self.facts)


@dataclass(eq=False)
class _KeptCount:
    """'Stop keeps the count': what the sentence names, until every instruction has been read."""
    said: Reading
    statement: str
    signals: list[str]
    outputs: list[str]
    several: bool  # "the counts"


class _Builder:
    def __init__(self) -> None:
        self.counted: list[_Counted] = []
        self.counters: dict[str, _Counted] = {}  # counter id -> what it counts
        self.being_built: list[_Counted] = []    # counts whose counter is not complete yet
        self.reset_values: dict[str, list[int | None]] = {}  # operation id -> 10 in "set the counter to 10 when S"
        self.count_problems: list[str] = []
        self.reset_nouns: dict[str, str] = {}  # operation id -> "bottle" in "reset the bottle counter"
        self.ir = ProgramIR()
        self.held: dict[str, Trigger] = {}
        self.held_by: dict[str, list[str]] = {}  # device -> statements that ask for the hold
        self.holds: list[tuple] = []
        self.concurrent: list[tuple[str, str]] = []
        self.delays: dict[tuple, str] = {}
        self.activities: dict[str, str] = {}  # "drilling" -> the device described that way
        self.permissives: dict[str, str] = {}  # operation id -> "run" or "start", see Command.permissive
        self.maintained: set[str] = set()  # operations said with "while", see Command.maintained
        self.readings: dict[str, str] = {}  # device -> how an unstated hold was read, see State.reading
        self.not_held: dict[str, list[str]] = {}  # device -> statements that forbid a hold
        self.rules: list[MemoryRule] = []
        self.pauses: list[tuple[str, str]] = []  # statement and words that ask a timer to pause
        self.new_starts: list[tuple[MemoryRule, bool]] = []  # with whether it was said to be about the time after a stop
        self.kept_counts: list[_KeptCount] = []

    def build(self, instructions: list[ParsedInstruction]) -> ProgramIR:
        explicit_holds: set[str] = set()
        inferred_holds: list[ParsedInstruction] = []
        unread = ""  # the previous step, if it could not be read at all
        self._learn_counting(instructions)
        for inst in instructions:
            ids = self._statements(inst)
            self.statement = ids[0]
            if self._memory_rule(inst, ids):
                continue
            if _NO_LATCH.match(inst.original) and inst.outputs and not inst.inputs:
                for d in named_outputs(inst):
                    self.not_held.setdefault(d.canonical, []).extend(ids)
                continue
            if words := asks_for_pause(inst.original.lower()):
                self.pauses.append((ids[0], words))
            self._learn_activities(inst)
            binding = bind(inst, self._implicit(inst), self.activities, self._results(inst.earlier_output))
            controlled = self._controls(inst, binding.commands, ids)
            counting = [c for c in binding.commands if c.counting]
            gives_number = binding.first_value or any(c.first_value and not c.trigger for c in binding.commands)
            binding.commands = [c for c in binding.commands if not c.counting and (c.first_value is None or c.trigger)]
            usable = [part for c in binding.commands if c.targets or c.noun for part in _pulse_parts(c)]
            if (counting or gives_number) and not usable and not binding.holds and not binding.problems:
                continue  # it only says what is counted
            if controlled and not usable and not binding.holds:
                if binding.unread:
                    self.ir.unresolved.append(Unresolved(statement=ids[0], reason=binding.unread, affects_stop=True))
                continue
            if inst.is_ambiguous and not usable:
                reasons = binding.problems if counting else []
                self._unresolved(inst, ids, reasons[0] if reasons else inst.ambiguity_reason, [])
                unread = inst.original
                continue

            reported = len(self.ir.unresolved)
            self.count_problems = []
            created = [op for c in usable for op in self._operations(c, inst, ids)]
            problems = list(dict.fromkeys(binding.problems + self.count_problems))
            waited = is_wait(unread) and any(op.action == ActionType.TURN_ON for op in created)
            if unread and created and (waited or _NEXT_STEP.match(inst.original)):
                problems.append(f"it comes after '{unread.strip()}', which could not be read.")
            unread = "" if created or binding.holds else inst.original
            for text, answers in binding.questions:
                self.ir.questions.append(Question(kind=QuestionKind.MISSING_TRIGGER, statement=ids[0], text=text, answers=answers,
                                                  devices=list(dict.fromkeys(o.target for o in created)), blocking=True))
            for problem in problems:
                devices = list(dict.fromkeys(
                    [o.target for o in created if self.ir.device(o.target)]
                    + [d for d in [*(d for h in binding.holds for d in h.targets), *binding.unclaimed]
                       if self._device(d)]))
                self._unresolved(inst, ids, problem, devices)
                for op in created:
                    op.resolution = Resolution.UNRESOLVED
                    op.notes.append(problem)
            if not created and not binding.holds and len(self.ir.unresolved) == reported:
                self._unresolved(inst, ids, "No command for a known device was recognised.", [])
            for hold in binding.holds:
                self.holds.append((hold, created, ids))
                explicit_holds |= set(hold.targets)
            runs_on = any(c.run_on for c in binding.commands)
            if inst.latching_requested and not binding.holds and not binding.hold_is_condition and not runs_on:
                inferred_holds.append(inst)

        self._add_unused_counters()
        self._refuse_pauses()
        self._apply_holds()
        for inst in inferred_holds:
            targets = [e.canonical for e in named_outputs(inst)]
            if not explicit_holds & set(targets):
                for t in targets:
                    if inst.latching_assumed and not self._assume_hold(t):
                        continue
                    self.held.setdefault(t, [])
                    self.held_by.setdefault(t, []).extend(f"S{order}" for order, _ in inst.sources)
        self._resolve_placeholders()
        self._read_resets_by_events()
        self._apply_permissives()
        self._read_run_ons()
        self._read_pulses()
        self._read_switching_off()
        self._hold_after_edges()
        self._read_lasting_stops()
        self._read_unstated_holds()
        self._resolve_memory_rules()
        self._build_states()
        self._build_relationships()
        self._build_sequences()
        self._assign_roles()
        self._resolve_kept_counts()
        self._resolve_new_starts()
        self._inhibit_restarts()
        self._ask_what_begins_the_delay()
        self._ask_what_starts()
        return self.ir

    def _refuse_pauses(self) -> None:
        """No timer of the standard can be paused, so whatever waits for one would not behave as asked."""
        timed = list(dict.fromkeys(o.target for o in self.ir.operations if self.ir.timer_of(o) and self.ir.device(o.target)))
        for statement, words in self.pauses:
            self.ir.unresolved.append(Unresolved(
                statement=statement, devices=timed,
                reason=f"'{words}': the timers of the standard (TON, TOF, TP) cannot pause and go on later. That needs a retentive "
                       "timer, which is a block of a certain PLC, and no PLC has been chosen."))

    # -- counting ------------------------------------------------------

    def _learn_counting(self, instructions: list[ParsedInstruction]) -> None:
        """What is counted has to be known before 'after 10 products' can be read, wherever it is said."""
        # number -> the statements that give it: "start with a count of 10", "the preset value is 10", "set it to 10 when S"
        begins, ends, loads = defaultdict(list), defaultdict(list), defaultdict(list)
        for inst in [i for i in instructions if mentions_counting(i.original.lower())]:
            binding = bind(inst)
            statements = [f"S{order}" for order, _ in inst.sources]
            for c in [c for c in binding.commands if c.first_value]:
                (loads if c.trigger else ends)[c.first_value] += statements
            if first := binding.first_value:
                (ends if first.is_target else begins)[first.number] += statements
            for c in [c for c in binding.commands if c.counting]:
                new = _Counted(c.trigger, c.counting.down, c.counting.noun, c.counting.number, statements, inst.execution_order,
                               c.counting.problem or counting_problem(c))
                twin = next((k for k in self.counted if (k.signal, k.down) == (new.signal, new.down)
                             and same_noun(k.noun, new.noun) and None in (k.number, new.number)), None)
                if twin:  # "The counter counts up each time Sensor 1 turns on. Count to 10 ..."
                    twin.number, twin.noun = twin.number or new.number, twin.noun or new.noun
                    twin.statements += statements
                else:
                    self.counted.append(new)
        any_down = any(k.down for k in self.counted)
        for k in self.counted:
            given = {**begins, **ends} if k.down else ends
            numbers = given or loads if k.down else given
            if k.number is None and len(numbers) == 1:
                k.number = next(iter(numbers))
            k.statements += given.get(k.number, [])
            if not k.down and not any_down:  # otherwise it is the count-down that begins there
                for number, statements in begins.items():
                    k.problem = k.problem or (cannot_begin(number) if number else "")
                    k.statements += statements

    def _count_condition(self, fact: Fact) -> str | None:
        """The condition 'this counter is done' for '10 products', or None with the reason in `count_problems`."""
        problem = lambda text: self.count_problems.append(text)  # noqa: E731
        count = fact.count
        things = plural(count.noun or "product")
        if fact.device != COUNTED:
            known = [k for k in self.counted if any(f.device == fact.device and f.state == fact.state for a in k.facts for f in a)
                     and same_noun(k.noun, count.noun)]
            counted = known[0] if known else _Counted([[Fact(fact.device, fact.state, text=fact.text)]], False, count.noun, None, [], 0)
            if not known:
                self.counted.append(counted)
        else:
            known = [k for k in self.counted if same_noun(k.noun, count.noun)]
            exact = [k for k in known if k.noun == count.noun and k.noun]
            known = exact or known
            if len(known) != 1:
                if not known and self.counted:
                    problem(f"Nothing counts the {things}: {self.counted[0].signal} counts {plural(self.counted[0].noun)}.")
                elif not known:
                    problem(f"Nothing says what counts the {things}. Add for example 'Count every {count.noun or 'product'} detected by Sensor 1'.")
                elif {k.down for k in known} == {True, False}:
                    problem(UP_AND_DOWN)
                else:
                    problem(f"There are {len(known)} things that are counted. Say which count is meant, e.g. 'when Sensor 1 has counted 10 products'.")
                return None
            counted = known[0]
        if counted.problem:
            problem(counted.problem)
            return None
        if not counted.facts:
            problem(_no_sensor(count.noun or counted.noun))
            return None
        if counted in self.being_built:
            problem(f"What counts the {things} would be the count itself. Say which sensor or button counts them.")
            return None
        number = count.number
        if counted.down:
            if counted.number is None:
                problem("A count-down needs a number to begin with. Say for example 'Start with a count of 10'.")
                return None
            if not count.zero and number not in (None, counted.number):
                problem(f"A down counter only reports that it has reached zero, not a count of {number}. Count up instead, or say "
                        "'when the count reaches zero'.")
                return None
            number = counted.number
        elif count.zero:
            problem("A count that goes up begins at zero, so 'reaches zero' never happens. Say 'count down from' a number, or name the count.")
            return None
        elif number is None:
            number = counted.number
            if number is None:
                problem("The counter has no target count. Specify the count, e.g. '10 products'.")
                return None
        self.being_built.append(counted)
        counter = self._counter(counted, number, count.more)
        self.being_built.pop()
        return self._condition(ConditionKind.COUNTER_DONE, counter, text=fact.text)

    def _counter(self, counted: _Counted, number: int, more: bool = False) -> str:
        """The same count of the same thing is one counter. 'Another 5 products' always begins a new one."""
        kind = CounterType.CTD if counted.down else CounterType.CTU
        for c in self.ir.counters if not more else []:
            if self.counters[c.id] is counted and (c.type, c.preset, c.from_step) == (kind, number, False):
                return c.id
        cid = f"CTR{len(self.ir.counters) + 1}"
        self.ir.counters.append(Counter(id=cid, type=kind, preset=number, counts=self._trigger(counted.facts), noun=counted.noun,
                                        from_step=more, statements=list(dict.fromkeys(counted.statements))))
        self.counters[cid] = counted
        return cid

    def _add_unused_counters(self) -> None:
        """A count that nothing waits for is still counted if it has an end. Without one there is nothing to generate."""
        used = {id(k) for k in self.counters.values()}
        for k in [k for k in self.counted if id(k) not in used and k.statements]:
            if any(u.statement in k.statements for u in self.ir.unresolved):
                continue
            if k.problem:
                reason = k.problem
            elif not k.facts:
                reason = _no_sensor(k.noun)
            elif k.number is None:
                reason = ("A count-down needs a number to begin with. Say for example 'Start with a count of 10'." if k.down else
                          "The counter has no target count. Say what should happen after how many, e.g. 'After 10 products, stop the conveyor'.")
            else:
                self._counter(k, k.number)
                continue
            self.ir.unresolved.append(Unresolved(statement=k.statements[0], reason=reason))

    # -- the process as a whole ----------------------------------------

    def _learn_activities(self, inst: ParsedInstruction) -> None:
        """Remember 'drilling' from 'the drilling motor', and 'pumping' from a pump."""
        text = inst.original.lower()
        for e in inst.outputs:
            word = _ACTIVITY.search(f"{e.called} " if e.called or not e.span[1] else text[:e.span[0]])
            if word:
                self.activities.setdefault(word.group(1), e.canonical)
            stem = split_device_id(e.canonical)[0].lower()
            self.activities.setdefault(f"{stem}ing", e.canonical)

    def _controls(self, inst: ParsedInstruction, commands: list[Command], ids: list[str]) -> bool:
        """Record commands about the sequence itself. Returns whether the sentence contained one."""
        found = []
        for c in [c for c in commands if c.noun == "sequence"]:
            restart = c.phrase.startswith("restart")
            kind = ControlKind.RESTART if restart else (
                ControlKind.RESET if c.phrase.startswith(("reset", "clear")) else ControlKind.CANCEL)
            found.append((kind, self._trigger(c.trigger)))
            if restart:
                commands.remove(c)
        text = inst.original.lower()
        if _ONCE.search(text):
            found.append((ControlKind.ONCE, []))
        elif _REPEAT.search(text) or _EACH_PRODUCT.search(text) and not any(c.counting for c in commands):
            found.append((ControlKind.REPEAT, []))
            stops = [e.canonical for e in inst.inputs if split_device_id(e.canonical)[0] in ABORT_INPUTS]
            if stops and re.search(r"\b(?:until|till|unless)\b", text) and not any(c.targets or c.noun for c in commands):
                commands.append(Command(ActionType.TURN_OFF, "until", 0, 0, noun="sequence",
                                        trigger=[[Fact(s)] for s in stops]))
        for kind, trigger in found:
            self.ir.controls.append(SequenceControl(kind=kind, trigger=trigger, statement=ids[0]))
        return bool(found)

    # -- registries ----------------------------------------------------

    def _statements(self, inst: ParsedInstruction) -> list[str]:
        ids = []
        for order, text in inst.sources or [(inst.execution_order, inst.original)]:
            sid = f"S{order}"
            if not any(s.id == sid for s in self.ir.statements):
                self.ir.statements.append(Statement(id=sid, order=order, text=text))
            ids.append(sid)
        return ids

    def _device(self, device_id: str) -> bool:
        """Register a device already identified upstream; refuse names of unknown type."""
        if self.ir.device(device_id):
            return True
        role = device_role(device_id)
        if role is None:
            return False
        base, instance = split_device_id(device_id)
        self.ir.devices.append(Device(id=device_id, type=base, instance=instance, role=role))
        return True

    def _condition(self, kind: ConditionKind, source: str, state=SignalState.ON,
                   transition: bool = False, text: str = "", edge: str | None = None, happens: bool = False) -> str:
        for c in self.ir.conditions:
            if (c.kind, c.source, c.state, c.transition, c.edge, c.happens) == (kind, source, state, transition, edge, happens):
                return c.id
        cid = f"C{len(self.ir.conditions) + 1}"
        self.ir.conditions.append(Condition(
            id=cid, kind=kind, source=source, state=state, transition=transition, edge=edge, happens=happens, text=text))
        return cid

    def _trigger(self, facts: FactTrigger) -> Trigger:
        trigger: Trigger = []
        for alternative in facts:
            ids = []
            alternative = [replace(f, lasts=None) if f.count else f for f in alternative]  # a count that lasts was refused in the binding
            for lasts in dict.fromkeys(f.lasts for f in alternative if f.lasts):
                # "Sensor 1 and Sensor 2 have been active for 5 seconds": one timer for both together
                states = self._trigger([[replace(f, lasts=None, transition=False) for f in alternative if f.lasts == lasts]])
                timer = self._timer(Delay(lasts.seconds, "TON", lasts.text, lasts.given), states, self.statement)
                ids.append(self._condition(ConditionKind.LASTED, timer, text=lasts.text))
            for f in [f for f in alternative if not f.lasts]:
                if f.count:
                    ids += [cid] if (cid := self._count_condition(f)) else []
                elif self._device(f.device):
                    ids.append(self._condition(ConditionKind.DEVICE_STATE, f.device, f.state,
                                               f.transition, f.text, f.edge, f.happens))
            if ids and ids not in trigger:
                trigger.append(ids)
        return trigger

    def _unresolved(self, inst: ParsedInstruction, ids: list[str], reason: str, devices: list[str]) -> None:
        stops = any(a.action_type == "STOP" for a in inst.actions) or "reset" in inst.original.lower() \
            or any("STOP" in e.canonical for e in inst.inputs)
        item = Unresolved(statement=ids[0], reason=reason, devices=devices, affects_stop=stops)
        if item not in self.ir.unresolved:
            self.ir.unresolved.append(item)

    # -- operations ----------------------------------------------------

    def _implicit(self, inst: ParsedInstruction) -> list[Fact]:
        """'then ...' / 'after 5 seconds ...' follow on from what the earlier operation left behind."""
        before = next((k for k in self.counted if k.number and k.order == inst.execution_order - 1), None)
        if before and _NEXT_STEP.match(inst.original):  # "Count 5 parts with Sensor 1, then ..."
            return [Fact(COUNTED, transition=True, text=f"{before.number} {before.noun}",
                         count=Count(None if before.down else before.number, before.noun, zero=before.down))]
        name = inst.depends_on_output
        if not name:
            return []
        if inst.depends_on_contact == "NC":
            return [Fact(name, SignalState.OFF, True, f"{name} stops")]
        return self._results(self._last_to_change(name) if _THEN.search(inst.original.lower()) else name, timed=bool(inst.timer))

    def _last_to_change(self, name: str) -> str:
        """'Stop A and run B for 5 seconds. Then ...': the next step waits until B has run, although A is named first."""
        step = max((o.order for o in self.ir.operations if o.target == name), default=0)
        after: dict[str, float] = {name: 0.0}  # seconds from the beginning of the step
        for op in [o for o in self.ir.operations if o.order == step and (t := self.ir.timer_of(o)) and t.preset]:
            timer = self.ir.timer_of(op)
            begins = max((after.get(self.ir.condition(c).source, 0.0) for a in timer.enabled_by for c in a), default=0.0)
            after[op.target] = begins + timer.preset
        return max(after, key=after.get)

    def _results(self, name: str, timed: bool = True) -> list[Fact]:
        """The states that the last operation on the device, and what happened together with it, left behind."""
        if not name:
            return []
        earlier = [o for o in self.ir.operations if o.target == name and o.id not in self.permissives
                   and not (o.trace.phrase == "until" and uses_stop_device(self.ir, o))]
        if earlier and earlier[-1].trace.phrase == "until" and not timed and len(earlier[-1].trigger) == 1:
            # "Run A until S. Then ...": the next step happens at S, together with A stopping.
            event = [self.ir.condition(c) for c in earlier[-1].trigger[0]]
            return [Fact(c.source, c.state, True, c.text) for c in event]
        off = bool(earlier) and earlier[-1].action in _ENDS_ON
        names = [name]
        if earlier:
            # "Start A and B. Then C": C follows both.
            last = earlier[-1]
            names = [o.target for o in self.ir.operations if self.ir.device(o.target)
                     and (o.order, o.action, o.trigger) == (last.order, last.action, last.trigger)
                     and o.trace.phrase == last.trace.phrase]
        return [Fact(n, SignalState.OFF if off else SignalState.ON, True, f"{n} is {'off' if off else 'on'}")
                for n in names]

    def _operations(self, command: Command, inst: ParsedInstruction, ids: list[str]) -> list[Operation]:
        created: list[Operation] = []
        targets = [command.noun.upper()] if command.noun else command.targets
        for target in targets:
            already_named = self.ir.device(target) is not None
            if not command.noun and not self._device(target):
                self._unresolved(inst, ids, "It refers to devices that have not been named.", [])
                continue
            unknown = [f.device for alt in command.trigger + command.awaited for f in alt if not f.count and not self._device(f.device)]
            if unknown:
                self._unresolved(inst, ids, f"The condition refers to {', '.join(unknown)}, which is not a known "
                                            "device.", [target] if self.ir.device(target) else [])
            for f in [f for alt in command.trigger for f in alt if f.completed]:
                if self._device(f.device) and not self._end_of_run(f.device):
                    self._unresolved(
                        inst, ids, f"Nothing says when '{f.text}': give {f.device} a run time or a sensor.",
                        [target] if self.ir.device(target) else [])
            earlier = [o for o in self.ir.operations if o.target == target]
            if command.action == ActionType.TURN_OFF and not command.delay and earlier and earlier[-1].trace.phrase == RUNS_ON \
                    and all(f.device == target and f.state == SignalState.OFF for a in command.trigger for f in a):
                earlier[-1].trace.statements += [i for i in ids if i not in earlier[-1].trace.statements]
                created.append(earlier[-1])  # "keep it running for 5 more seconds, then stop it": that is its stop
                continue
            facts = self._without_redundant_self(command, target)
            trigger = self._gated_trigger(command, facts)
            assumed = self._assumption(inst, target, already_named)
            notes = command.notes + ([assumed] if assumed else [])
            twin = next((o for o in self.ir.operations
                         if (o.action, o.target) == (command.action, target)
                         and _signature(self.ir, o) == trigger_signature(self.ir, trigger)), None)
            if twin:
                twin.trace.statements += [i for i in ids if i not in twin.trace.statements]
                created.append(twin)
                self.reset_values.setdefault(twin.id, []).append(command.first_value)
                continue
            op = Operation(
                id=f"OP{len(self.ir.operations) + 1}", order=inst.execution_order,
                action=command.action, target=target, trigger=trigger,
                resolution=Resolution.ASSUMED if notes else Resolution.RESOLVED, notes=notes,
                trace=Trace(statements=list(ids), phrase=command.phrase, normalized="", devices=[]))
            self._describe(op)
            self.ir.operations.append(op)
            created.append(op)
            self.reset_values[op.id] = [command.first_value]
            if command.counted_noun:
                self.reset_nouns[op.id] = command.counted_noun
            if command.permissive:
                self.permissives[op.id] = command.permissive
            if command.maintained:
                self.maintained.add(op.id)
        for a, b in zip(created, created[1:]):
            if a.id != b.id:
                self.concurrent.append((a.id, b.id))
        return created

    def _without_redundant_self(self, command: Command, target: str) -> FactTrigger:
        """'... then stop Motor 1 when S': Motor 1 being on adds nothing to its own stop."""
        if command.delay:
            # "turn it off after 5 seconds" with nothing else to count from: from when it came on.
            if command.action == ActionType.TURN_OFF:
                return command.trigger or [[Fact(target, text=f"{target} is on")]]
        reduced = [[f for f in alt if f.device != target or f.completed] for alt in command.trigger]
        return reduced if all(reduced) else command.trigger

    def _end_of_run(self, device: str) -> Trigger | None:
        """The trigger that ends the device's run: 'keep it running for 5 seconds', 'until Sensor 1 ...'."""
        ends = [o for o in self.ir.operations_on(device, *_ENDS_ON) if not uses_stop_device(self.ir, o)]
        return ends[-1].trigger if ends else None

    def _gated_trigger(self, command: Command, facts: FactTrigger) -> Trigger:
        if len(facts) == 1 and len(facts[0]) == 1 and facts[0][0].completed and not command.delay:
            return self._end_of_run(facts[0][0].device) or self._trigger(facts)
        trigger = self._trigger(facts)
        if command.delay:
            done = self._condition(ConditionKind.TIMER_DONE, self._timer(command.delay, trigger), text=command.delay.text)
            return [[done, *gate] for gate in self._trigger(command.awaited) or [[]]]
        return trigger

    def _timer(self, delay: Delay, trigger: Trigger, measured_in: str = "") -> str:
        """`measured_in` is the statement of a condition that must last. It never shares its timer with a delay or another statement."""
        key = (delay.seconds, delay.timer_type, repr(trigger), measured_in)
        if key not in self.delays:
            self.delays[key] = f"TMR{len(self.ir.timers) + 1}"
            self.ir.timers.append(Timer(id=self.delays[key], type=TimerType(delay.timer_type),
                                        preset=delay.seconds, enabled_by=trigger, text=delay.text,
                                        given=[GivenAmount(value=q.value, unit=q.unit) for q in delay.given]))
        return self.delays[key]

    def _assumption(self, inst: ParsedInstruction, target: str, already_named: bool) -> str:
        entity = next((e for e in inst.outputs if e.canonical == target), None)
        if not entity:
            return ""
        base = split_device_id(target)[0].lower().replace("_", " ")
        if "(resolved: both)" in entity.original and not already_named:
            return f"'both' was read as {base} 1 and {base} 2 because no {base} had been named yet."
        group = [e.canonical for e in inst.outputs if "(resolved: both)" in e.original]
        if target in group and len(group) > 2:
            return f"'both' was read as {', '.join(group)} because more than two had been named."
        words = inst.original.lower()
        if f"all {base}" in words and "(resolved: all)" not in entity.original:
            return f"'all {base}s' could not be expanded because no individual {base} has been named."
        return ""

    def _describe(self, op: Operation) -> None:
        sources: list[str] = [op.target] if self.ir.device(op.target) else []
        for alternative in self.ir.device_trigger(op):
            for cid in alternative:
                source = self.ir.condition(cid).source
                if source not in sources:
                    sources.append(source)
        op.trace.devices = sources
        op.trace.normalized = describe_operation(self.ir, op)

    def _apply_permissives(self) -> None:
        """'Motor 1 must only run if S' next to another start command: S is required all the time, but does not start it."""
        def required(o: Operation) -> str:
            return self.permissives.get(o.id, "") if o.trigger else ""

        for op in [o for o in self.ir.operations if required(o)]:
            starts = [o for o in self.ir.operations_on(op.target, ActionType.TURN_ON) if not required(o)]
            if not starts:
                op.required = op.trigger  # nothing else starts it, so it runs whenever this is so
                continue
            conditions = [self.ir.condition(c) for alternative in op.trigger for c in alternative]
            if any(c.kind != ConditionKind.DEVICE_STATE or c.edge for c in conditions):
                self.ir.unresolved.append(Unresolved(
                    statement=op.trace.statements[0], devices=[op.target],
                    reason="A requirement for running must be a state, not an event, a delay or a count."))
                continue
            if required(op) == "start" and any("BUTTON" in c.source and c.state == SignalState.ON for c in conditions) \
                    and not any(map(self.ir.timer_of, starts)):  # nobody keeps a button pressed: it only matters for the start
                for o in starts:
                    o.trigger = [list(dict.fromkeys(a + b)) for a in o.trigger or [[]] for b in op.trigger]
                    o.trace.statements += [s for s in op.trace.statements if s not in o.trace.statements]
                    self._describe(o)
                self.ir.operations.remove(op)
                self.concurrent = [pair for pair in self.concurrent if op.id not in pair]
                continue
            op.action, op.required = ActionType.INHIBIT, op.trigger
            unmet = paths(trigger_expression(self.ir, op.trigger), False)
            op.trigger = [[self._condition(ConditionKind.DEVICE_STATE, s.id, SignalState.ON if on else SignalState.OFF)
                           for s, on in path] for path in unmet]
            self._describe(op)

    def _read_switching_off(self) -> None:
        """'When Sensor 1 turns off, start the fan after 5 seconds': the sensor is off already when the PLC starts, but it has not turned off.
        So the delay begins with the change. If nothing stops the fan, it then runs as long as the sensor stays off, like an output that
        begins when a sensor turns on."""
        for timer in self.ir.timers:
            starts = [o for o in self.ir.operations if o.action == ActionType.TURN_ON and self.ir.timer_of(o) is timer]
            conditions = [self.ir.condition(c) for a in timer.enabled_by for c in a]
            if not starts or timer.type != TimerType.TON or len(timer.enabled_by) != len(conditions) or not conditions or not all(
                    c.kind == ConditionKind.DEVICE_STATE and c.happens and not c.edge and c.state == SignalState.OFF
                    and self.ir.device(c.source).role == DeviceRole.INPUT for c in conditions):
                continue
            lasting = [[self._condition(ConditionKind.DEVICE_STATE, c.source, SignalState.OFF, text=c.text)] for c in conditions]
            timer.enabled_by = [[self._condition(ConditionKind.DEVICE_STATE, c.source, SignalState.OFF, text=c.text, edge="FALLING",
                                                 happens=True)] for c in conditions]
            for op in starts:
                self._describe(op)
                if op.target not in self.held and not self._has_an_end_in_order(op.target):
                    self.held[op.target] = lasting

    def _hold_after_edges(self) -> None:
        """An edge lasts one scan. If something is said to stop the device, it must stay on until then."""
        for device in [d.id for d in self.ir.devices if d.role == DeviceRole.OUTPUT and d.id not in self.held]:
            starts = [o for o in self.ir.operations_on(device, ActionType.TURN_ON) if any(
                self.ir.condition(c).edge for alternative in self.ir.signal_trigger(o) for c in alternative)]
            if not starts or any(map(self.ir.timer_of, starts)):
                continue
            if self.ir.operations_on(device, *_ENDS_ON):
                self.held[device] = []
                note = f"{device} keeps running after the {starts[0].trace.normalized.split(' WHEN ')[1]} edge until it is stopped."
                starts[0].notes.append(note)
                starts[0].resolution = Resolution.ASSUMED
            else:
                self.ir.unresolved.append(Unresolved(
                    statement=starts[0].trace.statements[0], devices=[device],
                    reason=f"An edge lasts a single PLC scan, and nothing says how long {device} should then stay on. "
                           "Say what stops it or how long it runs."))

    def _read_lasting_stops(self) -> None:
        """'Run the fan while Sensor 1 is on. Stop it when Sensor 1 has been off for 5 seconds': it runs on after Sensor 1, which is an
        off-delay of the fan and no separate stop."""
        for op in [o for o in self.ir.operations if o.action in _ENDS_ON and not self.ir.timer_of(o)]:
            lasting = self.ir.lasting_of(op)
            starts = self.ir.operations_on(op.target, ActionType.TURN_ON)
            if len(lasting) == 1 and len(op.trigger) == 1 == len(op.trigger[0]) and starts and all(
                    o.trigger and trigger_expression(self.ir, o.trigger) == negate(trigger_expression(self.ir, lasting[0].enabled_by))
                    for o in starts):
                op.trigger = [[self._condition(ConditionKind.TIMER_DONE, lasting[0].id, text=lasting[0].text)]]
                self._describe(op)

    def _read_unstated_holds(self) -> None:
        """Whether an output stores its state although nobody said "keep it running".

        "Set", "reset", "press once" and a separate stop for something a button starts only make sense for a
        stored state. Every other output follows its start condition; if a separate stop makes that doubtful,
        the reading is reported.
        """
        whole_process = {c.statement for c in self.ir.controls}  # "reset the sequence" says nothing about one device
        for device in [d.id for d in self.ir.devices if d.role == DeviceRole.OUTPUT and d.id not in self.held]:
            starts = self.ir.operations_on(device, ActionType.TURN_ON)
            ends = [o for o in self.ir.operations_on(device, *_ENDS_ON) if o.trigger]
            if not starts or any(self.ir.timer_of(o) or self.ir.counters_of(o) or not o.trigger for o in starts) \
                    or any(self.ir.timer_of(o) for o in ends):
                continue
            words = " ".join(s.text.lower() for s in self.ir.statements
                             if any(s.id in o.trace.statements for o in starts))
            started = to_text(trigger_expression(self.ir, [a for o in starts for a in o.trigger]))
            if device in self.not_held or _ONLY_AS_LONG.search(words) or any("JOG" in self.ir.condition(c).source
                                                  for o in starts for a in o.trigger for c in a):
                continue
            pressed = [self._is_pressed(a) for o in starts for a in (self.ir.device_trigger(o) if self.ir.lasting_of(o) else o.trigger)]
            separate = [o for o in ends if not self._is_release(o, starts)]
            if any(re.search(r"\bset", o.trace.phrase) for o in starts) or all(pressed) and _ONE_PRESS.search(words):
                self.held[device] = []
            elif any(o.action == ActionType.RESET and not set(o.trace.statements) & whole_process for o in ends):
                self.held[device] = []
                self.readings[device] = (f"{device} stays on after {started} until it is reset, because only a stored state "
                                         "can be reset.")
            elif any(o.trace.phrase == "until" for o in ends):
                self.held[device] = []
                if not all(pressed):
                    self.readings[device] = (f"{device} keeps running after {started} is no longer true, because it is meant to "
                                             "run until something else stops it.")
            elif any(self.ir.lasting_of(o) for o in starts) and not all(map(self._interrupts, separate)):
                self.held[device] = []
                lasted = " or ".join(dict.fromkeys(
                    f"{to_text(trigger_expression(self.ir, t.enabled_by))} has lasted {t.text}" for o in starts for t in self.ir.lasting_of(o)))
                self.readings[device] = f"{device} stays on after {lasted}, because a separate command switches it off."
            elif separate and all(pressed):
                self.held[device] = []
                buttons = " or ".join(dict.fromkeys(
                    c.source for o in starts for a in self.ir.device_trigger(o) for c in map(self.ir.condition, a) if "BUTTON" in c.source))
                self.readings[device] = (
                    f"{device} keeps running after {buttons} is released, because a separate command stops it. Say "
                    f"'only while {buttons} is pressed' if it must stop with the button.")
            elif separate and (any(pressed) or not all(uses_stop_device(self.ir, o) for o in separate)):
                stopped = to_text(trigger_expression(self.ir, [a for o in separate for a in o.trigger]))
                self.readings[device] = (
                    f"{device} runs only while {started} is true, and stops at once when {stopped} is true. Say 'keep it "
                    "running' if it must stay on after its start condition has gone.")

    def _is_pressed(self, alternative: list[str]) -> bool:
        return any("BUTTON" in c.source and c.state == SignalState.ON for c in map(self.ir.condition, alternative))

    def _is_release(self, stop: Operation, starts: list[Operation]) -> bool:
        """'Stop it when Start is released' is how a start without memory ends anyway."""
        started_by = set()
        for alternative in [a for o in starts for a in (self.ir.device_trigger(o) if self.ir.lasting_of(o) else o.trigger)]:
            conditions = [self.ir.condition(c) for c in alternative]
            buttons = [c for c in conditions if "BUTTON" in c.source and c.state == SignalState.ON]
            started_by |= {(c.source, c.state) for c in buttons or conditions}
        opposite = {SignalState.ON: SignalState.OFF, SignalState.OFF: SignalState.ON}
        return all(any((c.source, opposite[c.state]) in started_by for c in map(self.ir.condition, a))
                   for a in stop.trigger)

    # -- pulses --------------------------------------------------------

    def _read_run_ons(self) -> None:
        """'When Sensor 1 turns off, keep the fan running for 5 more seconds', and nothing says what starts the fan.

        It must have been running until then, so it runs while Sensor 1 is on. That is what an off-delay timer (TOF) does.
        """
        for op in [o for o in self.ir.operations if o.trace.phrase == RUNS_ON]:
            timer = self.ir.timer_of(op)
            if self.ir.operations_on(op.target, ActionType.TURN_ON) or op.target in self.held or len(timer.enabled_by) != 1:
                continue
            ends = [self.ir.condition(c) for c in timer.enabled_by[0]]
            if not all(c.kind == ConditionKind.DEVICE_STATE and c.state == SignalState.OFF
                       and self.ir.device(c.source).role == DeviceRole.INPUT and "STOP" not in c.source for c in ends):
                continue
            runs = [[self._condition(ConditionKind.DEVICE_STATE, c.source)] for c in ends]
            note = (f"Nothing says what starts {op.target}, so it is read as running while {' or '.join(c.source for c in ends)} "
                    f"is on, and {re.sub(r'\bmore\s+', '', timer.text)} longer.")
            stops = [o for o in self.ir.operations if o is not op and o.target in (op.target, timer.id)]
            shared = any(self.ir.timer_of(o) is timer for o in self.ir.operations if o is not op)
            if stops or shared:
                start = op.model_copy(deep=True, update={
                    "id": f"OP{len(self.ir.operations) + 1}", "action": ActionType.TURN_ON, "trigger": runs})
                self.ir.operations.append(start)
            else:  # the timer does both: on at once, off after its time
                start, timer.type, timer.enabled_by = op, TimerType.TOF, runs
                op.action = ActionType.TURN_ON
            start.notes.append(note)
            if start.resolution == Resolution.RESOLVED:
                start.resolution = Resolution.ASSUMED
            self._describe(start)

    def _read_pulses(self) -> None:
        """'Activate the alarm for 2 seconds when Sensor 1 ...' is what a pulse timer (TP) does.

        A TP cannot be cut short and starts by itself, so it only fits if nothing else stops or starts the device
        and no other step waits for it. Everything else stays a timed step, which a stop can end at any moment.
        """
        controls = {c.kind for c in self.ir.controls}
        for device in [d.id for d in self.ir.devices if d.role == DeviceRole.OUTPUT and d.id not in self.held]:
            operations = self.ir.operations_on(device)
            if [o.action for o in operations] != [ActionType.TURN_ON, ActionType.TURN_OFF] or controls:
                continue
            on, off = operations
            timer = self.ir.timer_of(off) if off.trace.phrase.startswith("for ") else None  # not "After 10 seconds, stop it"
            runs = [self.ir.condition(c) for a in timer.enabled_by for c in a] if timer else []
            if self.ir.timer_of(on) or not on.trigger or not timer or timer.type != TimerType.TON or timer.preset is None \
                    or [(c.source, c.state) for c in runs] != [(device, SignalState.ON)]:
                continue
            signals = [self.ir.condition(c) for a in on.trigger for c in a]
            if not all(c.kind in (ConditionKind.COUNTER_DONE, ConditionKind.LASTED) or self.ir.device(c.source).role == DeviceRole.INPUT
                       and (c.state == SignalState.ON or c.edge) for c in signals):
                continue  # it follows another step, or starts when something is off, which is also so at power-up
            others = [o for o in self.ir.operations if o not in operations]
            awaited = any(c.source == device and (c.transition or self.ir.timer_of(o))
                          for o in others for a in self.ir.device_trigger(o) for c in map(self.ir.condition, a))
            if awaited or any(o.target == timer.id or self.ir.timer_of(o) is timer for o in others):
                continue
            timer.type, timer.enabled_by = TimerType.TP, on.trigger
            on.trigger = [[self._condition(ConditionKind.TIMER_DONE, timer.id, text=timer.text)]]
            on.trace.statements += [s for s in off.trace.statements if s not in on.trace.statements]
            self._describe(on)
            self.ir.operations.remove(off)
            self.concurrent = [pair for pair in self.concurrent if off.id not in pair]

    # -- rules about memory itself -------------------------------------

    def _memory_rule(self, inst: ParsedInstruction, ids: list[str]) -> bool:
        """Record "must not restart after a power failure" and the like. They command nothing by themselves."""
        named = [e.canonical for e in inst.outputs]
        signals = [e.canonical for e in inst.inputs]
        rule = read_rule(inst.original, signals)
        if rule is None:
            if named and is_retentive(inst.original):
                self.rules.append(MemoryRule(kind=MemoryRuleKind.RETAIN, devices=named, statement=ids[0]))
            return False
        if rule.kind == MemoryRuleKind.NEW_START:
            # "the motors" and "it" are whatever is started; only a device that is named by itself limits the rule.
            one = [e.canonical for e in inst.outputs if e.span[1] and not e.original.endswith("s")]
            self.new_starts.append((MemoryRule(kind=rule.kind, devices=one, statement=ids[0], button=rule.button), rule.after_stop))
        elif rule.kind == MemoryRuleKind.KEEP_COUNT:
            several = bool(re.search(r"\bcount(?:er)?s\b", inst.original.lower()))
            if rule.button:  # "keep the count until Reset is pressed": Reset is not the stop that keeps it
                signals = [rule.button] if rule.only_reset else [s for s in signals if s != rule.button]
            self.kept_counts.append(_KeptCount(rule, ids[0], signals, named, several))
        elif rule.kind:
            self.rules.append(MemoryRule(kind=rule.kind, scope=rule.scope, devices=named, statement=ids[0]))
            text = inst.original.lower()
            if rule.kind != MemoryRuleKind.RESET_PRIORITY and (
                    unread := unread_words(text, [e.span for e in inst.inputs + inst.outputs], [(0, len(text), POWER_WORDS)])):
                self.ir.unresolved.append(Unresolved(statement=ids[0], reason=unread, devices=[d for d in named if self._device(d)], affects_stop=True))
        else:
            self.ir.unresolved.append(Unresolved(
                statement=ids[0], reason=rule.problem, devices=[d for d in named if self._device(d)],
                affects_stop=rule.overrides_stop or any("STOP" in s for s in signals)))
        return True

    def _resolve_memory_rules(self) -> None:
        for rule in self.rules:
            unknown = [d for d in rule.devices if not self.ir.device(d)]
            if unknown:
                self.ir.unresolved.append(Unresolved(
                    statement=rule.statement, reason=f"No other instruction says what {' and '.join(unknown)} should do."))
            else:
                self.ir.memory_rules.append(rule)

    def _resolve_placeholders(self) -> None:
        """Point 'the timer', 'all timers', 'the counter' and 'the sequence' at what they mean."""
        replaced: dict[str, str] = {}
        resolved: list[Operation] = []
        number = len(self.ir.operations)
        for op in self.ir.operations:
            if op.target not in _PLACEHOLDERS:
                resolved.append(op)
                continue
            targets = self._placeholder_targets(op)
            if problem := next(filter(None, (self._wrong_reset_value(op, t) for t in targets)), None):
                self.ir.unresolved.append(problem)
                continue
            if not targets:
                noun = op.target.lower()
                known = {"TIMER": self.ir.timers, "COUNTER": self.ir.counters, "LATCH": self.ir.operations}.get(op.target)
                reason = f"It is unclear which {noun} to reset." if known else f"There is no {noun} to stop or reset."
                self.ir.unresolved.append(Unresolved(
                    statement=op.trace.statements[0], reason=reason, affects_stop=True))
            for i, target in enumerate(targets):
                copy = op.model_copy(deep=True, update={"target": target})
                if i:
                    number += 1
                    copy.id = f"OP{number}"
                self._describe(copy)
                resolved.append(copy)
                replaced.setdefault(op.id, copy.id)
        for op in [o for o in self.ir.operations if o.target == "SEQUENCE" and o.trace.phrase.startswith(("reset", "clear"))]:
            # "Reset everything" also means the counts, except those that are said to stay.
            for c in [c.id for c in self.ir.counters if not self._leaves_the_count(op, c.id)]:
                if twin := next((o for o in resolved if o.target == c and _signature(self.ir, o) == _signature(self.ir, op)), None):
                    twin.trace.statements += [s for s in op.trace.statements if s not in twin.trace.statements]
                    continue
                number += 1
                resolved.append(op.model_copy(deep=True, update={"id": f"OP{number}", "target": c}))
                self._describe(resolved[-1])
        kept = {o.id for o in resolved}
        self.concurrent = [(replaced.get(a, a), replaced.get(b, b)) for a, b in self.concurrent]
        self.concurrent = [(a, b) for a, b in self.concurrent if {a, b} <= kept]
        self.ir.operations = resolved

    def _wrong_reset_value(self, op: Operation, target: str) -> Unresolved | None:
        """A reset can only bring a counter back to where it begins: a CTU to zero, a CTD to its preset."""
        counter = self.ir.counter(target) if target in self.counters else None
        value = next((v for v in self.reset_values.get(op.id, []) if v is not None), None)
        if not counter or value is None or value == (counter.preset if counter.type == CounterType.CTD else 0):
            return None
        back = (f"to {counter.preset}, the number it begins with" if counter.type == CounterType.CTD else "to zero")
        return Unresolved(
            statement=op.trace.statements[0], affects_stop=True,
            devices=[o.target for o in self.ir.operations if counter in self.ir.counters_of(o)],
            reason=f"The count cannot be set to {value}: a reset of this counter ({counter.type.value}) can only bring it back {back}.")

    def _placeholder_targets(self, op: Operation) -> list[str]:
        if op.target == "SEQUENCE":
            started = dict.fromkeys(o.target for o in self.ir.operations if o.action == ActionType.TURN_ON)
            stopped = {o.target for o in self.ir.operations
                       if o.action in _ENDS_ON and _signature(self.ir, o) == _signature(self.ir, op)}
            return [d for d in started if d not in stopped] or [d for d in started][:1]
        if op.target == "TIMERS":
            return [t.id for t in self.ir.timers]
        if op.target == "LATCH":
            started = list(dict.fromkeys(o.target for o in self.ir.operations if o.action == ActionType.TURN_ON))
            return started if len(started) == 1 else []
        if op.target == "TIMER":
            return [self.ir.timers[0].id] if len(self.ir.timers) == 1 else []
        return self._counters_called(singular(self.reset_nouns.get(op.id, "")), op.target == "COUNTERS")

    def _counters_called(self, noun: str, several: bool) -> list[str]:
        """'The bottle count', 'the counters'. Nothing if it is not clear which one is meant."""
        counted = list({id(k): k for k in self.counters.values()}.values())
        if not several and len(counted) > 1:
            counted = [k for k in counted if noun and k.noun == noun]
        # Two numbers of the same count are two counters, and both start again.
        return [c.id for c in self.ir.counters if self.counters[c.id] in counted] if len(counted) == 1 or several else []

    # -- what a stop leaves as it is, and when a count is set back -----

    def _pressed_for(self, op: Operation) -> set[str]:
        """The inputs that are on when the operation happens."""
        return {c.source for a in self.ir.device_trigger(op) for c in map(self.ir.condition, a) if c.state == SignalState.ON}

    def _stops_meant(self, rule: _KeptCount) -> list[Operation]:
        """The stops that leave the count as it is: those of the button that is named, those of the sentence before, or else every stop."""
        named = {s for s in rule.signals if split_device_id(s)[0] != "START_BUTTON"}  # "after the next start" does not name the stop before it
        ends = [o for o in self.ir.operations if o.action in (*_ENDS_ON, ActionType.INHIBIT) and o.trigger and (
            self.ir.device(o.target) or o.target == "SEQUENCE")]
        by_stop = [o for o in ends if self._pressed_for(o) & {d.id for d in self.ir.devices if split_device_id(d.id)[0] in ABORT_INPUTS}]
        if rule.said.only_reset:
            return by_stop
        if named:
            return [o for o in ends if self._pressed_for(o) & named]
        before = f"S{int(rule.statement[1:]) - 1}"
        return [o for o in ends if before in o.trace.statements] or by_stop

    def _leaves_the_count(self, op: Operation, counter: str) -> bool:
        """'Reset resets everything except the count', 'Only Reset 2 clears the count'."""
        for rule in [r for r in self.kept_counts if counter in self._counters_called(r.said.noun, r.several)]:
            if rule.said.only_reset:
                stays = not self._pressed_for(op) & set(rule.signals)
            else:
                stays = any(_signature(self.ir, o) == _signature(self.ir, op) for o in self._stops_meant(rule))
            if stays:
                return True
        return False

    def _resolve_kept_counts(self) -> None:
        """Say which counters a rule about keeping the count is about, and refuse it where another instruction contradicts it."""
        ir = self.ir
        for rule in self.kept_counts:
            counters, stops = self._counters_called(rule.said.noun, rule.several), self._stops_meant(rule)
            resets = [o for o in ir.operations if o.target in counters and o.action == ActionType.RESET and o.trigger]
            unused = [d for d in rule.signals if not any(d == c.source for c in ir.conditions)]
            if not counters:
                reason = ("There is more than one count. Say which one is kept, for example 'the bottle count'." if self.counters else
                          "Nothing says what is counted, or up to which number.")
            elif unused:
                reason = f"No other instruction says what {' and '.join(unused)} does."
            elif not stops and not rule.signals:
                reason = "The instruction that it belongs to could not be read." if any(u.affects_stop for u in ir.unresolved) else (
                    "Nothing is stopped, so it is not clear when the count is kept. Say for example 'The Stop button stops everything but keeps the count'.")
            elif against := next((o for o in resets if self._sets_back(o, rule, stops)), None):
                kept = "only the reset that is named may do that" if rule.said.only_reset else "it is said to be kept then"
                reason = f"'{against.trace.normalized}' sets the count back, although {kept}. Leave out one of the two instructions."
            else:
                ir.memory_rules.append(MemoryRule(
                    kind=MemoryRuleKind.KEEP_COUNT, scope=MemoryScope.COUNTER, statement=rule.statement, counters=counters,
                    operations=[o.id for o in stops], only_reset=rule.said.only_reset))
                continue
            waiting = [o.target for o in ir.operations if ir.device(o.target) and any(c.id in self.counters for c in ir.counters_of(o))]
            ir.unresolved.append(Unresolved(statement=rule.statement, reason=reason, devices=list(dict.fromkeys(waiting)), affects_stop=True))

    def _sets_back(self, reset: Operation, rule: _KeptCount, stops: list[Operation]) -> bool:
        """Whether the count goes back to zero by the very stop that has to keep it: directly, or because of what the stop switches off."""
        ir = self.ir
        if rule.said.only_reset:
            return not self._pressed_for(reset) & set(rule.signals)
        off = [negate(DeviceOn(id=d)) for d in dict.fromkeys([*rule.outputs, *(o.target for o in stops if ir.device(o.target))])]
        moments = [as_states(trigger_expression(ir, ir.signal_trigger(o))) for o in stops] + [DeviceOn(id=d) for d in rule.signals]
        when = as_states(trigger_expression(ir, reset.trigger))
        return any(satisfying_values(all_of([m, *off])) is not None and satisfying_values(all_of([m, *off, negate(when)])) is None for m in moments)

    def _read_resets_by_events(self) -> None:
        """'When Sensor 2 detects a pallet, reset the count': at that moment, and not for as long as the pallet stays there. What is counted in
        the meantime would be lost. A button is only pressed for a moment, so nothing changes there."""
        for op in [o for o in self.ir.operations if o.target in self.counters and o.action == ActionType.RESET]:
            trigger: Trigger = []
            for alternative in op.trigger:
                events = [c for c in map(self.ir.condition, alternative) if c.kind == ConditionKind.DEVICE_STATE and c.happens and not c.edge
                          and self.ir.device(c.source).role == DeviceRole.INPUT and ("BUTTON" not in c.source or c.state == SignalState.OFF)]
                edges = {c.id: self._condition(ConditionKind.DEVICE_STATE, c.source, c.state, text=c.text, happens=True,
                                               edge="RISING" if c.state == SignalState.ON else "FALLING") for c in events}
                # Two sensors together: the moment in which the second one follows.
                trigger += [[edges[i] if i == e.id else i for i in alternative] for e in events] or [alternative]
            if trigger != op.trigger:
                op.trigger = trigger
                self._describe(op)

    # -- states --------------------------------------------------------

    def _apply_holds(self) -> None:
        """A hold with a level condition and no other start is itself the command to run."""
        for hold, created, ids in self.holds:
            level = self._trigger(hold.while_trigger)
            # "keep it running after releasing Start", with no other start command: Start is what starts it.
            pressed = [] if level else self._trigger([[Fact(d)] for d in hold.released if "BUTTON" in d])
            for target in hold.targets:
                if not self._device(target):
                    continue
                starts = self.ir.operations_on(target, ActionType.TURN_ON)
                if (level or pressed) and not starts:
                    op = Operation(
                        id=f"OP{len(self.ir.operations) + 1}", action=ActionType.TURN_ON, target=target,
                        order=int(ids[0][1:]), trigger=level or pressed,
                        trace=Trace(statements=list(ids), phrase="keep running while" if level else "keep running",
                                    normalized="", devices=[]))
                    self._describe(op)
                    self.ir.operations.append(op)
                    if level:
                        continue
                self.held[target] = self.held.get(target) or level
                self.held_by.setdefault(target, []).extend(ids)
                for op in created:
                    if starts and op.target != target and op.action == ActionType.TURN_ON:
                        self.concurrent.append((starts[-1].id, op.id))

    def _assume_hold(self, device: str) -> bool:
        """'Stop both motors when Stop is pressed' suggests that a press started them and they kept running.

        A sensor that starts the device already says how long it runs, so nothing is assumed then.
        """
        starts = self.ir.operations_on(device, ActionType.TURN_ON)
        sources = {c.source for o in starts for a in self.ir.device_trigger(o) for c in map(self.ir.condition, a)}
        if starts and sources and not any(
                "BUTTON" in s or self.ir.device(s).role == DeviceRole.OUTPUT for s in sources) or starts and all(
                map(self._follows_signals, starts)):
            return False
        for o in starts if any("BUTTON" in s for s in sources) else []:
            o.notes.append(f"{device} keeps running after {' and '.join(sorted(sources))} until it is stopped.")
            if o.resolution == Resolution.RESOLVED:
                o.resolution = Resolution.ASSUMED
        return True

    def _build_states(self) -> None:
        for device in [d for d in self.ir.devices if d.role == DeviceRole.OUTPUT]:
            on = [o.id for o in self.ir.operations_on(device.id, ActionType.TURN_ON)]
            gates = {gate.id for o in self.ir.operations_on(device.id, ActionType.TURN_ON)
                     for gate in self.ir.blocks_of(o)}
            off = [o.id for o in self.ir.operations if o.action in _ENDS_ON and o.target in {device.id} | gates]
            if on or device.id in self.held:
                self._state(device.id, StateValue.ON, on, off, device.id in self.held,
                            self.held.get(device.id, []))
            if off:
                self._state(device.id, StateValue.OFF, off, on)

    def _state(self, subject, value, entered, exited, held=False, while_conditions=None) -> None:
        asked_in = [s for o in self.ir.operations if o.id in entered for s in o.trace.statements]
        asked_in += self.held_by.get(subject, []) if held else self.not_held.get(subject, [])
        self.ir.states.append(State(
            id=f"ST{len(self.ir.states) + 1}", subject=subject, value=value, held=held,
            entered_by=entered, exited_by=exited, while_conditions=while_conditions or [],
            reading=self.readings.get(subject, "") if value == StateValue.ON else "",
            statements=list(dict.fromkeys(asked_in))))

    # -- what every trigger means --------------------------------------

    def _assign_roles(self) -> None:
        """The last word about how each trigger acts, see `OperationRole`. No later stage looks at names or wording again."""
        for op in [o for o in self.ir.operations if o.action != ActionType.TURN_ON]:
            op.role = self._role_of_stop(op)
        for op in self.ir.operations_of(ActionType.TURN_ON):
            follows = self._follows_signals(op)
            if self._comes_after_a_start(op):
                op.role = OperationRole.STEP
            else:
                op.role = OperationRole.LEVEL if follows else OperationRole.EVENT
                self._report_stored(op)
                self._report_delayed(op)
        for op in self.ir.operations_of(ActionType.INHIBIT):
            if self.permissives.get(op.id) == "start" and any(
                    o.role != OperationRole.LEVEL or self.ir.timer_of(o) for o in self.ir.operations_on(op.target, ActionType.TURN_ON)):
                self._report_required(op)

    def _report_required(self, op: Operation) -> None:
        """'Start the motor only if S' also says something about the time after the start. What follows a sensor has no such difference."""
        op.notes.append(
            f"{op.target} is off whenever {to_text(trigger_expression(self.ir, op.trigger))} is true, also after it has started. Once that has "
            "ended, it runs again only if what started it is still active. Say 'if' instead of 'only if' when it only matters at the start.")
        if op.resolution == Resolution.RESOLVED:
            op.resolution = Resolution.ASSUMED

    def _role_of_stop(self, op: Operation) -> OperationRole:
        if op.action == ActionType.INHIBIT:  # "if Stop is pressed, Motor 1 must not start" is a stop: it also ends the time before the start
            pressed = [any(c.source.startswith(("STOP_BUTTON", "EMERGENCY_STOP")) and c.state == SignalState.ON
                           for c in map(self.ir.condition, a)) for a in op.trigger]
            return OperationRole.GLOBAL_STOP if pressed and all(pressed) and not op.required else OperationRole.REQUIREMENT
        by_stop_device = uses_stop_device(self.ir, op)
        if op.action == ActionType.RESET and (op.trace.phrase.startswith("reset") or self.ir.device(op.target) is None
                                              or op.trace.phrase.startswith("clear") and not by_stop_device):
            return OperationRole.RESET  # "clear all steps when Stop is pressed" is a stop
        stops_all = not self._is_a_step(op) if by_stop_device else self._stops_the_process(op)
        return OperationRole.GLOBAL_STOP if stops_all else OperationRole.STOP

    def _together(self, op: Operation) -> list[Operation]:
        """The operation and everything else that its signal does."""
        return [o for o in self.ir.operations if self.ir.device(o.target) and _signature(self.ir, o) == _signature(self.ir, op)]

    def _is_a_step(self, op: Operation) -> bool:
        """'Press Stop to stop the pump. When the pump stops, start the fan': here Stop is a step.

        A stop for several devices, or for everything, always interrupts: it must never start anything.
        """
        shared = any(o.target != op.target and set(o.trace.statements) & set(op.trace.statements) for o in self._together(op))
        if self._is_general(op) or shared or any(c.statement in op.trace.statements for c in self.ir.controls):
            return False
        ends = [o for o in self.ir.operations_on(op.target, *_ENDS_ON) if not uses_stop_device(self.ir, o)]
        return not ends and self._is_awaited({op.target})

    def _is_general(self, op: Operation) -> bool:
        return any(_GENERAL.search(s.text.lower()) for s in self.ir.statements if s.id in op.trace.statements)

    def _is_awaited(self, stopped: set[str]) -> bool:
        """Whether something starts when one of these devices has stopped."""
        return any(c.source in stopped and c.state == SignalState.OFF
                   for o in self.ir.operations_of(ActionType.TURN_ON)
                   for a in self.ir.signal_trigger(o) + self.ir.gate_of(o) for c in map(self.ir.condition, a))

    def _stops_the_process(self, op: Operation) -> bool:
        """'When Sensor 3 detects an object, stop both motors': a stop for everything that runs, though its signal is an ordinary sensor.

        It is a step in the order instead if it is said to come next, or if something else begins with it, waits for it or goes on
        without it.
        """
        ir = self.ir
        conditions = [ir.condition(c) for a in ir.signal_trigger(op) for c in a]
        if not conditions or ir.timer_of(op) or ir.counters_of(op) or any(
                c.kind == ConditionKind.DEVICE_STATE and ir.device(c.source).role == DeviceRole.OUTPUT for c in conditions):
            return False
        together = self._together(op)
        stopped = {o.target for o in together}
        started = {o.target for o in ir.operations_of(ActionType.TURN_ON)}
        kinds = {split_device_id(d)[0] for d in stopped}
        alike = {d for d in started if split_device_id(d)[0] in kinds}
        general = self._is_general(op)
        if any(o.action not in _ENDS_ON for o in together) or not (general or len(stopped) > 1) \
                or not (started <= stopped or general and alike <= stopped) or self._is_awaited(stopped):
            return False
        for target in stopped:
            starts = [o.order for o in ir.operations_on(target, ActionType.TURN_ON)]
            if starts and min(starts) < op.order < max(starts):
                return False  # it is started again afterwards
        ends_cycle = any(all(_signature(ir, o) == _signature(ir, op) or uses_stop_device(ir, o) for o in ir.operations_on(d, *_ENDS_ON))
                         for d in stopped)
        return not (ends_cycle and any(c.kind == ControlKind.REPEAT for c in ir.controls))

    def _comes_after_a_start(self, op: Operation) -> bool:
        """Whether the start has its place in a process that a button begins: it follows on from it, or shares its order."""
        conditions = [self.ir.condition(c) for a in self.ir.signal_trigger(op) for c in a]
        after_output = any(c.kind == ConditionKind.DEVICE_STATE and self.ir.device(c.source).role == DeviceRole.OUTPUT for c in conditions)
        if after_output and not self._follows_signals(op):
            return True
        order = next((s for s in self.ir.sequences if any(op.id in step for step in s.steps)), None)
        members = {o for step in order.steps for o in step} if order else set()
        return any(o.id in members and o.order < op.order and self._by_button(o) for o in self.ir.operations_of(ActionType.TURN_ON)) \
            or not after_output and self._goes_on_a_process(op)

    def _goes_on_a_process(self, op: Operation) -> bool:
        """Whether instructions that two outputs have in common put this start behind another one: 'When Sensor 1 is active, stop Motor 1 and
        start Motor 2', or 'When Sensor 1 is active, start the motor. After 8 seconds, stop the motor and retract the cylinder'."""
        ir = self.ir
        process = [o for o in ir.operations_of(ActionType.TURN_ON, *_ENDS_ON)
                   if ir.device(o.target) and (o.action == ActionType.TURN_ON or o.role == OperationRole.STOP)]
        outputs, joined = {o.target for o in process}, {op.target}

        def also(o: Operation) -> set[str]:
            """What the instruction of this operation has to do with, besides its own target."""
            timer, gate = ir.timer_of(o), {c for a in ir.gate_of(o) for c in a}
            signals = [_signature(ir, o), *([trigger_signature(ir, timer.enabled_by)] if timer else [])]
            awaited = {c.source for a in ir.signal_trigger(o) for c in map(ir.condition, a) if c.transition or timer and c.id not in gate}
            return awaited & outputs | {
                p.target for p in process if set(p.trace.statements) & set(o.trace.statements) and _signature(ir, p) in signals}

        while more := {d for o in process for d in also(o) | {o.target} if (also(o) | {o.target}) & joined} - joined:
            joined |= more

        def place(o: Operation) -> tuple[bool, int, int]:
            pressed = any(split_device_id(c.source)[0] == "START_BUTTON" for a in ir.device_trigger(o) for c in map(ir.condition, a))
            return not pressed, o.order, ir.operations.index(o)  # a process begins with its start button, wherever that is said
        return any(o.target in joined - {op.target} and place(o) < place(op) and _signature(ir, o) != _signature(ir, op)
                   for o in process if o.action == ActionType.TURN_ON)

    def _by_button(self, op: Operation) -> bool:
        return any("BUTTON" in c.source and c.state == SignalState.ON for a in self.ir.device_trigger(op) for c in map(self.ir.condition, a))

    def _follows_signals(self, op: Operation, seen: tuple[str, ...] = ()) -> bool:
        """Whether the output is on as long as sensors say so, as in "When Sensor 1 is active, run Motor 1", and stores nothing. That
        also goes for what follows such an output, with or without a delay: when Motor 1 stops, the time after it ends as well.

        A button is only pressed for a moment, and a change is over at once. What is held, or gets an end in the order of a process, is
        stored. A stop command stores nothing: it says when the output must be off, and not that it goes on without its signal.
        """
        ir, device = self.ir, op.target
        timer = ir.timer_of(op)
        conditions = [ir.condition(c) for a in self._behind(ir.signal_trigger(op)) for c in a]
        if device in self.held or device in seen or not conditions or timer and timer.type != TimerType.TON or any(
                c.kind != ConditionKind.DEVICE_STATE or c.edge or "BUTTON" in c.source or c.transition and c.state == SignalState.OFF
                for c in conditions):
            return False
        followed = list(dict.fromkeys(c.source for c in conditions if ir.device(c.source).role == DeviceRole.OUTPUT))
        for d in followed:
            starts = ir.operations_on(d, ActionType.TURN_ON)
            if not starts or not all(self._follows_signals(o, (*seen, device)) for o in starts):
                return False
        return op.id in self.maintained or not self._has_an_end_in_order(device)

    def _has_an_end_in_order(self, device: str) -> bool:
        """Whether an instruction ends the output at its place in a process, as opposed to a stop that interrupts whatever runs."""
        return any(self._ends_in_order(o) for o in self.ir.operations_on(device, *_ENDS_ON) if not self._interrupts(o))

    def _interrupts(self, end: Operation) -> bool:
        return uses_stop_device(self.ir, end) or self._stops_the_process(end)

    def _ends_in_order(self, end: Operation) -> bool:
        """Whether an end is timed, counted, or has its place in an order: then the output runs until it, whatever its sensor does."""
        ir = self.ir
        return bool(ir.timer_of(end) or ir.counters_of(end)) or any(
            c.kind == ConditionKind.DEVICE_STATE and ir.device(c.source).role == DeviceRole.OUTPUT
            for a in ir.signal_trigger(end) for c in map(ir.condition, a)) \
            or any(o.action == ActionType.TURN_ON for o in self._together(end)) or self._is_awaited({end.target})

    def _report_stored(self, op: Operation) -> None:
        """A sensor that is said to be on, and not to come on, starts something that then goes on without it: that is a reading."""
        ir = self.ir
        conditions = [ir.condition(c) for a in ir.signal_trigger(op) for c in a]
        ends = [o for o in ir.operations_on(op.target, *_ENDS_ON) if o.role != OperationRole.RESET]
        if op.role != OperationRole.EVENT or op.target in self.held or not ends or not conditions or any(
                c.kind != ConditionKind.DEVICE_STATE or c.edge or "BUTTON" in c.source or ir.device(c.source).role == DeviceRole.OUTPUT
                for c in conditions) or _signature(ir, op) in [_signature(ir, o) for o in ends]:
            return
        if any(c.happens for c in conditions) and not ir.timer_of(op):
            return  # "When Sensor 1 detects a box, start the conveyor. After 5 seconds, stop it": a signal of a moment
        if (timer := ir.timer_of(op)) and timer.type != TimerType.TON:
            return
        names = " and ".join(dict.fromkeys(c.source for c in conditions))
        state = "on" if conditions[0].state == SignalState.ON else "off"
        op.notes.append(f"{op.target} keeps running after {names} is no longer {state}, until something else stops it. Say 'while' if it must "
                        "also stop with the sensor.")
        if op.resolution == Resolution.RESOLVED:
            op.resolution = Resolution.ASSUMED

    def _report_delayed(self, op: Operation) -> None:
        """'When Sensor 1 detects a box, extend the cylinder after 2 seconds. Retract it when Sensor 2 is active': the counterpart of the
        reading that `_read_unstated_holds` reports for a start without a delay."""
        ir = self.ir
        ends = [o for o in ir.operations_on(op.target, *_ENDS_ON) if o.role == OperationRole.STOP
                and not all(self._ends_with(a, o) for a in ir.signal_trigger(op))]
        if op.role != OperationRole.LEVEL or not ir.timer_of(op) or op.id in self.maintained or not ends:
            return
        started, stopped = (to_text(trigger_expression(ir, t)) for t in (
            ir.signal_trigger(op), [a for o in ends for a in ir.signal_trigger(o)]))
        op.notes.append(f"{op.target} runs only while {started} is true, also during the delay, and stops at once when {stopped} is true. Say "
                        "'keep it running' if it must stay on after its start condition has gone.")
        if op.resolution == Resolution.RESOLVED:
            op.resolution = Resolution.ASSUMED

    def _resolve_new_starts(self) -> None:
        """Say which outputs a rule about a new start is about, and refuse it where other instructions contradict it.

        'The sequence' is everything that begins with that button, however many steps later. A fan that only follows its own sensor is not
        part of it."""
        ir = self.ir
        started = [d.id for d in ir.devices if d.role == DeviceRole.OUTPUT and ir.operations_on(d.id, ActionType.TURN_ON)]
        in_order = {o for s in ir.sequences for step in s.steps for o in step}  # a sequence without a start signal runs once
        for rule, after_stop in self.new_starts:
            begins = {d: self._begun_by(d) for d in rule.devices or started}
            unknown = [d for d in rule.devices if d not in started]
            by_button = [d for d in begins if any(self._is_button(s, rule.button) for s in begins[d])]
            concerned = rule.devices or by_button if rule.button else list(begins)
            others = {d: [s for s in begins[d] if not self._is_button(s, rule.button)] for d in concerned} if rule.button else {}
            wrong = {d: found for d, found in others.items() if found}
            faulty = concerned
            if unknown:
                reason, faulty = f"No other instruction starts {' or '.join(unknown)}.", unknown
            elif not concerned:
                reason, faulty = f"No other instruction starts anything with {rule.button or 'a signal'}.", started
            elif wrong:
                device, found = next(iter(wrong.items()))
                as_well = " as well" if device in by_button else ""
                reason = (f"{' and '.join(found)} starts {device}{as_well}, so it runs again without a new press of {rule.button}. Leave out one "
                          "of the two instructions.")
            elif idle := [d for d in concerned if not begins[d] and not any(o.id in in_order for o in ir.operations_on(d, ActionType.TURN_ON))]:
                reason, faulty = (f"Nothing says what starts {' and '.join(idle)}, so it runs again by itself when the stop ends. Say for example "
                                  "'Press Start to start it'."), idle
            elif loose := [d for d in concerned if self._runs_only_while_pressed(d)]:
                start = to_text(trigger_expression(ir, [a for o in ir.operations_on(loose[0], ActionType.TURN_ON) for a in ir.device_trigger(o)]))
                reason, faulty = (f"No instruction stops {loose[0]}. It runs while {start} is true, and again as soon as that is true again, also if "
                                  "the button was not released in between. Say what stops it."), loose
            elif not after_stop and any(c.kind == ControlKind.REPEAT for c in ir.controls):
                reason = ("Another instruction repeats by itself what this one wants to begin only with a new start. If it is about the time after "
                          "a stop, say 'After Stop is pressed, a new Start press is required to run the sequence again'.")
            else:
                ir.memory_rules.append(rule.model_copy(update={"devices": concerned}))
                continue
            ir.unresolved.append(Unresolved(statement=rule.statement, reason=reason, devices=[d for d in faulty if ir.device(d)]))

    def _runs_only_while_pressed(self, device: str) -> bool:
        """'Start the motor when Start is pressed and the door is closed', and no stop: the door alone can switch it off and on again."""
        ir = self.ir
        if device in self.held or ir.operations_on(device, *_ENDS_ON):
            return False
        return any(self._pressed(a) and len(self._pressed(a)) < len(a)
                   for o in ir.operations_on(device, ActionType.TURN_ON) for a in ir.device_trigger(o))

    def _pressed(self, alternative: list[str]) -> list[str]:
        """The conditions that are a pressed button, as a level."""
        return [c.id for c in map(self.ir.condition, alternative)
                if c.kind == ConditionKind.DEVICE_STATE and "BUTTON" in c.source and c.state == SignalState.ON and not c.edge]

    @staticmethod
    def _is_button(source: str, button: str) -> bool:
        """'Start' without a number is every start button."""
        return source == button or split_device_id(source)[0] == button

    def _begun_by(self, device: str, seen: tuple[str, ...] = ()) -> list[str]:
        """The inputs that begin what ends up starting this output: looks back through the steps before it. A button is needed for a press,
        so together with a sensor it is the button that counts."""
        ir = self.ir
        found: list[str] = []
        is_output = {d.id for d in ir.devices if d.role == DeviceRole.OUTPUT}
        for op in ir.operations_on(device, ActionType.TURN_ON):
            order = next((s for s in ir.sequences if any(op.id in step for step in s.steps)), None)
            members = [o for step in order.steps for o in map(self._operation, step)] if order else []
            for alternative in ir.device_trigger(op):
                conditions = [ir.condition(c) for c in alternative]
                before = [c for c in conditions if c.source in is_output]
                outputs = [c.source for c in before if c.state == SignalState.ON or c.transition]  # not "the lamp is on while the motor is off"
                pressed = [c.source for c in conditions if "BUTTON" in c.source and c.state == SignalState.ON]
                if not before and not pressed and op.role == OperationRole.STEP:  # "then, when Sensor 1 is active, start Motor 2"
                    outputs = [o.target for o in members or ir.operations_of(ActionType.TURN_ON) if o.action == ActionType.TURN_ON and o.order < op.order]
                if pressed or not outputs:
                    found += pressed or [c.source if c.state == SignalState.ON else f"NOT {c.source}" for c in conditions]
                else:
                    found += [s for d in dict.fromkeys(outputs) if d not in (*seen, device) for s in self._begun_by(d, (*seen, device))]
        return list(dict.fromkeys(found))

    def _operation(self, op_id: str) -> Operation:
        return next(o for o in self.ir.operations if o.id == op_id)

    def _inhibit_restarts(self) -> None:
        """After a stop for everything that runs, it takes a new start to begin again. A button has to be pressed for that, and a change has to
        happen. But a sensor, a reached count or another output can still be there when the stop ends, and that is no new start.

        A button that is held down while Stop is pressed and released is the usual exception: the motor runs again. Not if a new press was
        asked for: then the button has to be released first, after any end. An output that only follows another one waits with that one, unless
        the rule names it."""
        ir = self.ir
        anew = {d for r in ir.memory_rules if r.kind == MemoryRuleKind.NEW_START for d in r.devices}
        named = {d for r, _ in self.new_starts for d in r.devices}
        outputs = [d.id for d in ir.devices if d.role == DeviceRole.OUTPUT]
        for device in outputs:
            stops = [o for o in ir.ends_of(device) if ir.signal_trigger(o) and (o.role == OperationRole.GLOBAL_STOP or device in anew)]
            signal: Trigger = []
            fresh: Trigger = []
            buttons: list[str] = []
            stopped_by: list[str] = []
            for alternative in [a for o in ir.operations_on(device, ActionType.TURN_ON) for a in self._behind(ir.signal_trigger(o))]:
                pressed = self._pressed(alternative)
                follows = device not in named and all(ir.condition(c).source in outputs for c in alternative)
                if any(ir.condition(c).edge for c in alternative) or pressed and device not in anew:
                    fresh.append(alternative)
                elif outlasted := [o.id for o in stops if not self._ends_with(pressed or alternative, o)
                                   and (o.role == OperationRole.GLOBAL_STOP or not follows)]:
                    signal.append(pressed or alternative)
                    buttons += [ir.condition(c).source for c in pressed]
                    stopped_by += outlasted
            if len(signal) > 1:  # one of them may still be there while the button is pressed anew
                fresh += [[self._condition(ConditionKind.DEVICE_STATE, b, transition=True, edge="RISING", text=f"{b} is pressed again")]
                          for b in dict.fromkeys(buttons)]
            if signal:
                ir.restart_inhibits.append(RestartInhibit(
                    device=device, signal=signal, stopped_by=list(dict.fromkeys(stopped_by)), released_by=fresh))

    def _behind(self, trigger: Trigger) -> Trigger:
        """The trigger with the condition itself in place of 'it has lasted 5 seconds': the time alone is no new signal."""
        found: Trigger = []
        for alternative in trigger:
            parts = [self.ir.timer(c.source).enabled_by if c.kind == ConditionKind.LASTED else [[c.id]]
                     for c in map(self.ir.condition, alternative)]
            for choice in product(*parts):
                ids = list(dict.fromkeys(c for part in choice for c in part))
                if ids not in found:
                    found.append(ids)
        return found

    def _ends_with(self, alternative: list[str], stop: Operation) -> bool:
        """Whether the signal cannot outlast the stop: they exclude each other, or the stop also ends the output or the count that is the signal."""
        ir = self.ir
        ends = trigger_expression(ir, self._behind(ir.signal_trigger(stop)))
        counted = [c.source for c in map(ir.condition, alternative) if c.kind == ConditionKind.COUNTER_DONE]
        cleared = [trigger_expression(ir, o.trigger) for d in counted for o in ir.operations_on(d, ActionType.RESET) if o.trigger]
        if cleared and satisfying_values(all_of([ends, *map(negate, cleared)])) is None:
            return True
        followed = [c.source for c in map(ir.condition, alternative) if c.kind == ConditionKind.DEVICE_STATE and c.state == SignalState.ON
                    and ir.device(c.source).role == DeviceRole.OUTPUT]
        both = all_of([trigger_expression(ir, [alternative]), ends])
        return any(_signature(ir, o) == _signature(ir, stop) for d in followed for o in ir.operations_on(d) if o.role == stop.role) \
            or satisfying_values(both) is None

    def _ask_what_begins_the_delay(self) -> None:
        """'Start Motor 2 after 5 seconds': after what? The time must not simply begin when the PLC does. The same goes for a delay after
        something that is off from the beginning, because nothing ever switches it on."""
        ir = self.ir

        def never_ran(alternative: list[str]) -> bool:
            return all(c.kind == ConditionKind.DEVICE_STATE and c.state == SignalState.OFF and not c.edge
                       and ir.device(c.source).role == DeviceRole.OUTPUT and c.source not in self.held
                       and not ir.operations_on(c.source, ActionType.TURN_ON) for c in map(ir.condition, alternative))

        asked = {q.statement for q in ir.questions}
        text = {s.id: s.text for s in ir.statements}
        for timer in ir.timers:
            waiting = [o for o in ir.operations_of(ActionType.TURN_ON) if ir.timer_of(o) is timer]
            if not waiting or not all(map(never_ran, timer.enabled_by)) or set(waiting[0].trace.statements) & asked:
                continue
            statements = waiting[0].trace.statements
            devices = list(dict.fromkeys(o.target for o in waiting))
            said = text[statements[0]] if len(statements) == 1 else f"start {' and '.join(map(_spoken, devices))} after {timer.text}"
            question = f"What starts the {timer.text} before {' and '.join(devices)} start{'s' if len(devices) == 1 else ''}?"
            said = _continued(said)
            apart = re.match(r"independently,?\s+", said)
            answers = [f"Independently, when {event}, {said[apart.end():]}." if apart else f"When {event}, {said}."
                       for event in ("Start is pressed", "Sensor 1 becomes active")]
            if never := list(dict.fromkeys(ir.condition(c).source for a in timer.enabled_by for c in a)):
                question += (f" It would count from {' and '.join(never)} being off, but no instruction ever switches {' or '.join(never)} on, so "
                             "that is already so when the PLC starts.")
                answers = [f"When {event}, start {' and '.join(map(_spoken, devices))} after {timer.text}."
                           for event in ("Start is pressed", "Sensor 1 becomes active")]
            ir.questions.append(Question(
                kind=QuestionKind.MISSING_TRIGGER, statement=statements[0], devices=devices, blocking=True, text=question, answers=answers))
            for op in waiting:
                op.resolution = Resolution.UNRESOLVED

    def _ask_what_starts(self) -> None:
        """'Press Start to run Motor 1. When Sensor 1 is active, start Motor 2': the next step, or a start of its own? Nothing says it, so
        the user is asked, and there is no ladder until it is said. 'While Sensor 1 is active, run Motor 2' does say what the output
        follows. Then the ladder does that, and the question only points out the other reading."""
        ir = self.ir
        text = {s.id: s.text for s in ir.statements}
        for op in ir.operations_of(ActionType.TURN_ON):
            conditions = [ir.condition(c) for a in ir.device_trigger(op) for c in a]
            words = " ".join(text[s] for s in op.trace.statements)
            if op.role not in (OperationRole.LEVEL, OperationRole.EVENT) or not conditions or _INDEPENDENT.search(words.lower()) \
                    or split_device_id(op.target)[0] in _SIGNALLING or len(op.trace.statements) != 1 \
                    or any(ir.device(c.source).role == DeviceRole.OUTPUT or "BUTTON" in c.source for c in conditions) \
                    or any(o.action != ActionType.TURN_ON for o in self._together(op)) \
                    or len(ir.operations_on(op.target, ActionType.TURN_ON)) > 1:
                continue
            earlier = [o for o in ir.operations_of(ActionType.TURN_ON) if o.order < op.order and self._by_button(o) and o.target != op.target
                       and split_device_id(o.target)[0] not in _SIGNALLING]
            if not earlier:
                continue
            button = next(c.source for a in ir.device_trigger(earlier[0]) for c in map(ir.condition, a) if "BUTTON" in c.source)
            sensors = list(dict.fromkeys(c.source for c in conditions))
            open_ = op.id not in self.maintained
            ir.questions.append(Question(
                kind=QuestionKind.UNCLEAR_DEPENDENCY, statement=op.trace.statements[0], devices=[op.target], between=[button, *sensors],
                answers=[f"Then {_continued(words)}.", f"Independently, {_continued(words)}."], blocking=open_,
                text=f"Does {op.target} belong to the sequence that {button} begins, or does {' and '.join(sensors)} start it at any time?"))
            if open_:
                op.resolution = Resolution.UNRESOLVED

    # -- relationships -------------------------------------------------

    def _build_relationships(self) -> None:
        kinds = {ActionType.TURN_ON: RelType.CONDITIONAL, ActionType.TURN_OFF: RelType.TERMINATION,
                 ActionType.RESET: RelType.RESET, ActionType.INHIBIT: RelType.NEGATION}
        for op in self.ir.operations:
            gate = {c for alt in self.ir.gate_of(op) for c in alt}
            for cid in dict.fromkeys(c for alt in self.ir.device_trigger(op) for c in alt):
                timer = self.ir.timer_of(op) if cid not in gate else None
                delay = timer.preset if timer else None
                cond = self.ir.condition(cid)
                producer = self._producer(cond, op)
                if producer:
                    kind = RelType.TEMPORAL if timer else (
                        RelType.DEPENDENCY if op.action in _ENDS_ON else RelType.SEQUENTIAL)
                    self._relate(kind, producer.id, op.id, delay)
                elif self.ir.device(cond.source).role == DeviceRole.OUTPUT:
                    level = op.trace.phrase.startswith("keep")
                    self._relate(RelType.CONCURRENT if level else RelType.DEPENDENCY, cid, op.id, delay)
                else:
                    self._relate(kinds[op.action], cid, op.id, delay)
        for state in self.ir.states:
            for cid in dict.fromkeys(c for alt in state.while_conditions for c in alt):
                for op_id in state.entered_by:
                    self._relate(RelType.CONCURRENT, cid, op_id)
        for a, b in self.concurrent:
            self._relate(RelType.CONCURRENT, a, b)

    def _producer(self, cond: Condition, op: Operation) -> Operation | None:
        """The operation that puts the condition's device into the required state."""
        candidates = [o for o in self.ir.operations if o.target == cond.source and o is not op
                      and o.action in (ActionType.TURN_ON, *_ENDS_ON)]
        wanted = [o for o in candidates if (o.action in _ENDS_ON) == (cond.state == SignalState.OFF)]
        pool = wanted or candidates
        position = self.ir.operations.index(op)
        earlier = [o for o in pool if self.ir.operations.index(o) < position]
        return (earlier or pool)[-1] if pool else None

    def _relate(self, kind: RelType, source: str, target: str, delay: float | None = None) -> None:
        if any((r.type, r.source, r.target) == (kind, source, target) for r in self.ir.relationships):
            return
        self.ir.relationships.append(Relationship(
            id=f"R{len(self.ir.relationships) + 1}", type=kind, source=source, target=target, delay=delay))

    def _build_sequences(self) -> None:
        order = {o.id: i for i, o in enumerate(self.ir.operations)}
        links = [(r.source, r.target) for r in self.ir.relationships
                 if r.type in (RelType.SEQUENTIAL, RelType.TEMPORAL, RelType.DEPENDENCY)
                 and r.source in order and order[r.source] < order[r.target]]
        group: dict[str, str] = {}
        level: dict[str, int] = {}
        for source, target in sorted(links, key=lambda x: order[x[1]]):
            group.setdefault(source, source)
            level.setdefault(source, 0)
            merged, kept = group.get(target, target), group[source]
            group[target] = kept
            for k, v in group.items():
                if v == merged:
                    group[k] = kept
            level[target] = max(level.get(target, 0), level[source] + 1)
        for a, b in self.concurrent:
            if a in group and b not in group:
                group[b], level[b] = group[a], level[a]
            elif b in group and a not in group:
                group[a], level[a] = group[b], level[b]
        for root in dict.fromkeys(group[o.id] for o in self.ir.operations if o.id in group):
            members = [o.id for o in self.ir.operations if group.get(o.id) == root]
            steps = [[m for m in members if level[m] == n] for n in sorted({level[m] for m in members})]
            sid = f"SEQ{len(self.ir.sequences) + 1}"
            self.ir.sequences.append(Sequence(id=sid, steps=steps))
            self._state(sid, StateValue.RUNNING, steps[0], steps[-1])
            self._state(sid, StateValue.COMPLETED, steps[-1], [])


def _spoken(device: str) -> str:
    return device.replace("_", " ").title()


def _continued(statement: str) -> str:
    """The sentence as it reads after 'Then' or 'When Start is pressed,'."""
    said = statement.strip().rstrip(".")
    return said[:1].lower() + said[1:]


def _pulse_parts(command: Command) -> list[Command]:
    """'with a 2 second pulse' means the same as 'for 2 seconds'."""
    if not command.delay or command.delay.timer_type != "TP" or command.action != ActionType.TURN_ON:
        return [command]
    delay = replace(command.delay, timer_type="TON")
    end = Command(ActionType.TURN_OFF, f"for {delay.text}", 0, 0, list(command.targets), delay=delay, run_time=True)
    command.delay = None
    return [command, end]


def trigger_signature(ir: ProgramIR, trigger: Trigger):
    def leaf(cid: str):
        c = ir.condition(cid)
        if c.kind == ConditionKind.TIMER_DONE:
            t = ir.timer(c.source)
            return ("T", t.type.value, t.preset, trigger_signature(ir, t.enabled_by))
        if c.kind == ConditionKind.LASTED:
            t = ir.timer(c.source)
            return ("L", t.preset, trigger_signature(ir, t.enabled_by))
        if c.kind == ConditionKind.COUNTER_DONE:
            k = ir.counter(c.source)
            return ("K", k.type.value, k.preset, k.id if k.from_step else "", c.state.value, trigger_signature(ir, k.counts))
        return ("D", c.source, c.edge or c.state.value)
    return frozenset(frozenset(leaf(c) for c in alt) for alt in trigger)


def _signature(ir: ProgramIR, op: Operation):
    return trigger_signature(ir, op.trigger)


def same_trigger(ir: ProgramIR, a: Operation, b: Operation) -> bool:
    return _signature(ir, a) == _signature(ir, b)


def describe_trigger(ir: ProgramIR, trigger: Trigger) -> str:
    def leaf(cid: str) -> str:
        c = ir.condition(cid)
        if c.kind == ConditionKind.TIMER_DONE:
            t = ir.timer(c.source)
            enabled = describe_trigger(ir, t.enabled_by)
            return f"{c.source} done ({t.type.value} {t.preset}s" + (f" from {enabled})" if enabled else ")")
        if c.kind == ConditionKind.LASTED:
            t = ir.timer(c.source)
            return f"{describe_trigger(ir, t.enabled_by)} for {t.preset}s"
        if c.kind == ConditionKind.COUNTER_DONE:
            k = ir.counter(c.source)
            down = "down from " if k.type == CounterType.CTD else ""
            return f"{c.source} done ({down}{k.preset} x {describe_trigger(ir, k.counts)})"
        return f"{c.source} {c.edge or c.state.value}"
    return " OR ".join(" AND ".join(leaf(c) for c in alt) for alt in trigger)


def describe_operation(ir: ProgramIR, op: Operation) -> str:
    when = describe_trigger(ir, op.trigger)
    return f"{op.action.value} {op.target}" + (f" WHEN {when}" if when else "")


def relationship_graph(ir: ProgramIR) -> RelationshipGraph:
    """Device-level view of the IR relationships, in the format the API already exposes."""
    graph = RelationshipGraph()
    for d in ir.devices:
        graph.add_node(d.id)
    ops = {o.id: o for o in ir.operations}
    for r in ir.relationships:
        op = ops[r.target]
        target = op.target
        if ir.device(target) is None:
            gated = next((o for o in ir.operations if target in {
                gate.id for gate in ir.blocks_of(o)}), None)
            if not gated:
                continue  # the reset of a counter that nothing waits for
            target = gated.target
        if r.source in ops:
            source = ops[r.source].target
            state = next((c.state for alt in ir.device_trigger(op) for c in map(ir.condition, alt)
                          if c.source == source), SignalState.ON)
        else:
            cond = ir.condition(r.source)
            source, state = cond.source, cond.state
        blocks = op.action in (*_ENDS_ON, ActionType.INHIBIT)
        graph.add_edge(RelationshipEdge(
            source=source, target=target, rel_type=r.type, timing=r.delay,
            contact_type="NC" if blocks == (state == SignalState.ON) and r.type != RelType.CONCURRENT else "NO",
            description=op.trace.normalized))
    for s in ir.states:
        if s.held and ir.device(s.subject):
            graph.add_edge(RelationshipEdge(
                source=s.subject, target=s.subject, rel_type=RelType.CONCURRENT,
                description=f"Seal-in for {s.subject}"))
    graph.validate()
    return graph
