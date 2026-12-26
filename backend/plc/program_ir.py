"""Semantic IR: what the technician asked for, independent of how rungs realise it.

Operations (commands), conditions (facts that trigger them) and states (what stays
true afterwards) are separate types. `ir.py` holds the rung-level models built from this.
"""

from __future__ import annotations

from enum import Enum
from itertools import product
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from . import expressions
from .expressions import TRUE, CounterDone, Edge, Expression, Not, TimerDone, from_paths, literal
from .ir import CounterType, TimerType
from .relationship_graph import RelType

IR_VERSION = "1.0"

# OR of ANDs: [["C1", "C2"], ["C3"]] means (C1 and C2) or C3. Empty means no trigger was given.
Trigger = list[list[str]]


class DeviceRole(str, Enum):
    INPUT = "INPUT"
    OUTPUT = "OUTPUT"


class ActionType(str, Enum):
    TURN_ON = "TURN_ON"
    TURN_OFF = "TURN_OFF"
    RESET = "RESET"
    INHIBIT = "INHIBIT"


class OperationRole(str, Enum):
    """How the trigger of an operation acts. The IR builder decides it once, from the words. Every later stage reads it here, so that no
    two of them can take the same instruction differently."""
    EVENT = "EVENT"              # a start at a moment: the output, or its sequence, goes on without the signal
    LEVEL = "LEVEL"              # a start that lasts: the output is on as long as its trigger is true, and nothing is stored
    STEP = "STEP"                # a start that has its place after an earlier operation
    STOP = "STOP"                # ends its own output; in a sequence, at its place in the order
    GLOBAL_STOP = "GLOBAL_STOP"  # ends whatever runs, at any moment; it takes a new start to begin again
    RESET = "RESET"              # brings a sequence, a timer or a counter back to its beginning
    REQUIREMENT = "REQUIREMENT"  # "only if ...": without it the output is off, also after it has started


class ConditionKind(str, Enum):
    DEVICE_STATE = "DEVICE_STATE"
    TIMER_DONE = "TIMER_DONE"
    COUNTER_DONE = "COUNTER_DONE"
    LASTED = "LASTED"  # what enables the timer has been so, without a break, for its preset


class SignalState(str, Enum):
    ON = "ON"
    OFF = "OFF"


class StateValue(str, Enum):
    ON = "ON"
    OFF = "OFF"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"


class Resolution(str, Enum):
    RESOLVED = "RESOLVED"
    ASSUMED = "ASSUMED"
    UNRESOLVED = "UNRESOLVED"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Statement(_Strict):
    id: str
    order: int
    text: str


class Device(_Strict):
    id: str
    type: str
    instance: Optional[int] = None
    role: DeviceRole


class Condition(_Strict):
    id: str
    kind: ConditionKind
    source: str
    state: SignalState = SignalState.ON
    # True for events ("once Motor 1 stops", "then ..."), False for levels ("while Motor 1 is off").
    transition: bool = False
    # Set when only the change itself counts ("on the rising edge of ..."); `state` is then the state after it.
    edge: Optional[Literal["RISING", "FALLING"]] = None
    # What an input does ("Sensor 1 turns off"), as opposed to how it is ("Sensor 1 is off").
    happens: bool = False
    text: str = ""


class GivenAmount(_Strict):
    """A number and its unit as they were said: '1 minute 30 seconds' is two of them."""
    value: float
    unit: str


class Timer(_Strict):
    id: str
    type: TimerType
    preset: Optional[float]  # always in seconds; None: not given, or not usable
    unit: Literal["s"] = "s"
    given: list[GivenAmount] = Field(default_factory=list)
    enabled_by: Trigger = Field(default_factory=list)
    text: str = ""


class Flash(_Strict):
    """A light that is on and off by turns for as long as something switches it on."""
    device: str
    on: Timer
    off: Timer
    statements: list[str]
    note: str = ""  # what was concluded because it is not said


class Counter(_Strict):
    id: str
    type: CounterType
    preset: Optional[int]  # the count that is waited for; a down counter begins there and is done at zero
    counts: Trigger = Field(default_factory=list)  # one count each time this becomes true
    noun: str = ""         # what is counted, e.g. "product"
    from_step: bool = False  # "another 5 products": counts from the step before, not from the beginning
    statements: list[str] = Field(default_factory=list)  # where the counting was asked for


class Trace(_Strict):
    statements: list[str]
    phrase: str
    normalized: str
    devices: list[str]


class Operation(_Strict):
    id: str
    order: int
    action: ActionType
    target: str
    trigger: Trigger = Field(default_factory=list)
    role: Optional[OperationRole] = None
    required: Trigger = Field(default_factory=list)  # of a REQUIREMENT: what must be true; its trigger is the opposite
    resolution: Resolution = Resolution.RESOLVED
    notes: list[str] = Field(default_factory=list)
    trace: Trace


class State(_Strict):
    id: str
    subject: str
    value: StateValue
    held: bool = False
    entered_by: list[str] = Field(default_factory=list)
    exited_by: list[str] = Field(default_factory=list)
    while_conditions: Trigger = Field(default_factory=list)
    statements: list[str] = Field(default_factory=list)  # where the state was asked for
    reading: str = ""  # how the instructions were read when they do not say whether the state is stored


class Relationship(_Strict):
    id: str
    type: RelType
    source: str  # operation id, or condition id when no operation produces the condition
    target: str
    delay: Optional[float] = None


class Sequence(_Strict):
    id: str
    steps: list[list[str]]


class ControlKind(str, Enum):
    CANCEL = "CANCEL"
    RESET = "RESET"
    RESTART = "RESTART"
    REPEAT = "REPEAT"
    ONCE = "ONCE"


class SequenceControl(_Strict):
    """A command about the process as a whole, e.g. "cancel the sequence" or "repeat the cycle"."""
    kind: ControlKind
    trigger: Trigger = Field(default_factory=list)
    statement: str


class MemoryRuleKind(str, Enum):
    RETAIN = "RETAIN"                  # the state survives a power failure
    NON_RETAIN = "NON_RETAIN"          # everything starts from off again
    RESET_PRIORITY = "RESET_PRIORITY"  # a stop or reset wins over a start at the same moment
    NEW_START = "NEW_START"            # after a stop, and after the end, it takes a new start signal to run again
    KEEP_COUNT = "KEEP_COUNT"          # a stop leaves the count as it is, also in a sequence, and the next run goes on from there


class MemoryScope(str, Enum):
    DEVICES = "DEVICES"
    COUNTER = "COUNTER"
    TIMER = "TIMER"
    SEQUENCE = "SEQUENCE"


class MemoryRule(_Strict):
    """What was said about stored states themselves, e.g. "must not restart after a power failure"."""
    kind: MemoryRuleKind
    scope: MemoryScope = MemoryScope.DEVICES
    devices: list[str] = Field(default_factory=list)  # empty: every device. NEW_START always names the ones it is about
    statement: str
    button: str = ""  # NEW_START: the button that has to be pressed anew. Empty: whatever starts them has to come again
    counters: list[str] = Field(default_factory=list)    # KEEP_COUNT: the counters it is about
    operations: list[str] = Field(default_factory=list)  # KEEP_COUNT: the stops that must not set them back
    only_reset: bool = False                             # KEEP_COUNT: nothing else than a reset that is said may set them back


class Unresolved(_Strict):
    statement: str
    reason: str
    devices: list[str] = Field(default_factory=list)
    affects_stop: bool = False


class QuestionKind(str, Enum):
    MISSING_TRIGGER = "MISSING_TRIGGER"          # "Start Motor 2 after 5 seconds": nothing says what the delay counts from
    UNCLEAR_DEPENDENCY = "UNCLEAR_DEPENDENCY"    # the next step of a sequence, or something with a start of its own


class Question(_Strict):
    """Something that the instructions leave open and that nobody but the user can decide."""
    kind: QuestionKind
    statement: str
    devices: list[str]
    text: str
    answers: list[str]
    between: list[str] = Field(default_factory=list)  # the signals that could be the start; empty if none was named
    blocking: bool = False  # without an answer there is no ladder at all; otherwise it does what was said literally


class RestartInhibit(_Strict):
    """A stop only lasts while its button is pressed, but a sensor can stay on for as long as it likes. When the stop ends, the output
    must not start again by that: the signal has to end first and come again."""
    device: str
    signal: Trigger                                     # what started the output and can still be there when the stop ends
    stopped_by: list[str]                               # the operations after which it stays off: GLOBAL_STOP, and with NEW_START any end
    released_by: Trigger = Field(default_factory=list)  # a button that starts the output as well: pressing it is a new start


class ProgramIR(_Strict):
    version: str = IR_VERSION
    statements: list[Statement] = Field(default_factory=list)
    devices: list[Device] = Field(default_factory=list)
    conditions: list[Condition] = Field(default_factory=list)
    timers: list[Timer] = Field(default_factory=list)
    counters: list[Counter] = Field(default_factory=list)
    operations: list[Operation] = Field(default_factory=list)
    states: list[State] = Field(default_factory=list)
    relationships: list[Relationship] = Field(default_factory=list)
    sequences: list[Sequence] = Field(default_factory=list)
    controls: list[SequenceControl] = Field(default_factory=list)
    memory_rules: list[MemoryRule] = Field(default_factory=list)
    unresolved: list[Unresolved] = Field(default_factory=list)
    questions: list[Question] = Field(default_factory=list)
    restart_inhibits: list[RestartInhibit] = Field(default_factory=list)  # one per output at most
    flashes: list[Flash] = Field(default_factory=list)  # one per light at most

    def device(self, device_id: str) -> Optional[Device]:
        return next((d for d in self.devices if d.id == device_id), None)

    def condition(self, condition_id: str) -> Optional[Condition]:
        return next((c for c in self.conditions if c.id == condition_id), None)

    def timer(self, timer_id: str) -> Optional[Timer]:
        return next((t for t in self.timers if t.id == timer_id), None)

    def counter(self, counter_id: str) -> Optional[Counter]:
        return next((c for c in self.counters if c.id == counter_id), None)

    def operations_on(self, target: str, *actions: ActionType) -> list[Operation]:
        return [o for o in self.operations
                if o.target == target and (not actions or o.action in actions)]

    def operations_of(self, *actions: ActionType) -> list[Operation]:
        return [o for o in self.operations if o.action in actions and self.device(o.target)]

    def ends_of(self, target: str) -> list[Operation]:
        """Everything that can end the output or keep it from starting, also what brings the delay of its start back to zero."""
        delays = {t.id for o in self.operations_on(target, ActionType.TURN_ON) if (t := self.timer_of(o))}
        return [o for o in self.operations if o.action in (ActionType.TURN_OFF, ActionType.RESET, ActionType.INHIBIT)
                and (o.target == target or o.target in delays)]

    @property
    def kept_counters(self) -> set[str]:
        """The counters that a stop has to leave as they are, see `MemoryRuleKind.KEEP_COUNT`."""
        return {c for r in self.memory_rules if r.kind == MemoryRuleKind.KEEP_COUNT for c in r.counters}

    def requirements_on(self, target: str) -> list[Operation]:
        """What must not be so while the output runs. A stop button that is said the same way ends the run instead."""
        return [o for o in self.operations_on(target, ActionType.INHIBIT) if o.trigger and o.role != OperationRole.GLOBAL_STOP]

    def on_state(self, device_id: str) -> Optional[State]:
        return next((s for s in self.states
                     if s.subject == device_id and s.value == StateValue.ON), None)

    def restart_inhibit(self, device_id: str) -> Optional[RestartInhibit]:
        return next((r for r in self.restart_inhibits if r.device == device_id), None)

    def timer_of(self, op: Operation) -> Optional[Timer]:
        for cond in (self.condition(c) for alternative in op.trigger for c in alternative):
            if cond and cond.kind == ConditionKind.TIMER_DONE:
                return self.timer(cond.source)
        return None

    def gate_of(self, op: Operation) -> Trigger:
        """What must also be true when the delay of the operation is over: 'after 5 seconds, start A if S is active'."""
        found = [[c for c in a if self.condition(c).kind != ConditionKind.TIMER_DONE] for a in op.trigger]
        return found if self.timer_of(op) and all(found) else []

    def lasting_in(self, trigger: Trigger) -> list[Timer]:
        """The timers that measure how long a condition of the trigger has lasted. They belong to the condition, not to an output."""
        conditions = [self.condition(c) for alternative in trigger for c in alternative]
        return [self.timer(i) for i in dict.fromkeys(c.source for c in conditions if c and c.kind == ConditionKind.LASTED)]

    def lasting_of(self, op: Operation) -> list[Timer]:
        return self.lasting_in(self.signal_trigger(op) + self.gate_of(op))

    def blocks_of(self, op: Operation) -> list[Timer | Counter]:
        """Every timer and counter that the operation waits for."""
        return [b for b in (self.timer_of(op), *self.lasting_of(op), *self.counters_of(op)) if b]

    def counters_in(self, trigger: Trigger) -> list[Counter]:
        conditions = [self.condition(c) for alternative in trigger for c in alternative]
        return [self.counter(i) for i in dict.fromkeys(
            c.source for c in conditions if c and c.kind == ConditionKind.COUNTER_DONE)]

    def counters_of(self, op: Operation) -> list[Counter]:
        """The counters the operation waits for, also those that a delay is counted from."""
        return self.counters_in(self.signal_trigger(op) + self.gate_of(op))

    def signal_trigger(self, op: Operation) -> Trigger:
        """What makes the operation happen, or starts its delay: states of devices and finished counters. See also `gate_of`."""
        timer = self.timer_of(op)
        return timer.enabled_by if timer else op.trigger

    def device_trigger(self, op: Operation) -> Trigger:
        """The devices behind the trigger, looking through any timer and counter. For descriptions, not for logic."""
        def behind(cid: str) -> Trigger:
            c = self.condition(cid)
            if c.kind == ConditionKind.LASTED:
                return self.timer(c.source).enabled_by or [[]]
            return self.counter(c.source).counts or [[]] if c.kind == ConditionKind.COUNTER_DONE else [[cid]]
        found: Trigger = []
        for alternative in [a + g for a in self.signal_trigger(op) or [[]] for g in self.gate_of(op) or [[]]]:
            for choice in product(*map(behind, alternative)):
                ids = list(dict.fromkeys(c for part in choice for c in part))
                if ids and ids not in found:
                    found.append(ids)
        return found


def condition_expression(c: Condition) -> Expression:
    if c.kind in (ConditionKind.TIMER_DONE, ConditionKind.LASTED):
        return TimerDone(id=c.source)
    if c.kind == ConditionKind.COUNTER_DONE:
        return literal(CounterDone(id=c.source), c.state == SignalState.ON)
    if c.edge:
        return Edge(id=c.source, direction=c.edge)
    return literal(expressions.Device(id=c.source), c.state == SignalState.ON)


def trigger_expression(ir: ProgramIR, trigger: Trigger) -> Expression:
    """The trigger as an expression. No trigger at all means nothing has to be waited for."""
    def item(cid: str):
        e = condition_expression(ir.condition(cid))
        return (e.arg, False) if isinstance(e, Not) else (e, True)
    return from_paths([[item(c) for c in alternative] for alternative in trigger]) if trigger else TRUE
