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


class MemoryScope(str, Enum):
    DEVICES = "DEVICES"
    COUNTER = "COUNTER"
    TIMER = "TIMER"
    SEQUENCE = "SEQUENCE"


class MemoryRule(_Strict):
    """What was said about stored states themselves, e.g. "must not restart after a power failure"."""
    kind: MemoryRuleKind
    scope: MemoryScope = MemoryScope.DEVICES
    devices: list[str] = Field(default_factory=list)  # empty: every device
    statement: str


class Unresolved(_Strict):
    statement: str
    reason: str
    devices: list[str] = Field(default_factory=list)
    affects_stop: bool = False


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

    def on_state(self, device_id: str) -> Optional[State]:
        return next((s for s in self.states
                     if s.subject == device_id and s.value == StateValue.ON), None)

    def timer_of(self, op: Operation) -> Optional[Timer]:
        for cond in (self.condition(c) for alternative in op.trigger for c in alternative):
            if cond and cond.kind == ConditionKind.TIMER_DONE:
                return self.timer(cond.source)
        return None

    def gate_of(self, op: Operation) -> Trigger:
        """What must also be true when the delay of the operation is over: 'after 5 seconds, start A if S is active'."""
        found = [[c for c in a if self.condition(c).kind != ConditionKind.TIMER_DONE] for a in op.trigger]
        return found if self.timer_of(op) and all(found) else []

    def lasts_by_itself(self, trigger: Trigger, held: set[str], seen: tuple[str, ...] = ()) -> bool:
        """Whether a trigger consists of sensors, and of outputs that only repeat sensors ("Motor 1 runs while Sensor 1 is active").
        A button is only pressed for a moment, and an output that is held or stopped by something else stores its state."""
        for c in [self.condition(c) for alternative in trigger for c in alternative]:
            if c.kind != ConditionKind.DEVICE_STATE or c.edge or "BUTTON" in c.source or c.source in seen:
                return False
            if self.device(c.source).role == DeviceRole.INPUT:
                continue
            operations = self.operations_on(c.source)
            if c.source in held or any(o.action != ActionType.TURN_ON or self.timer_of(o) for o in operations) \
                    or not self.lasts_by_itself([a for o in operations for a in o.trigger], held, (*seen, c.source)):
                return False
        return True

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
