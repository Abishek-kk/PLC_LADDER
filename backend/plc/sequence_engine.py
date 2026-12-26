"""Sequence Management Engine: orders the operations of the validated IR into explicit steps.

Each group of devices linked by order, time or a shared event becomes one `SequencePlan`:
which outputs are on in every step, what ends the step, and what Start, Stop and Reset do.
`boolean_engine` turns the plan into equations. Instructions that do not form a single ordered
chain are left to the per-device logic, or refused when they can never run.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Iterable, Optional

from pydantic import Field

from .binding import looks_like_command
from .counting import plural
from .expressions import CounterDone, Edge, signals
from .ir import ClarificationIssue, CounterType, TimerType
from .ir_builder import describe_trigger, trigger_signature, uses_stop_device
from .names import kind_of
from .program_ir import (
    ActionType, Condition, ConditionKind, ControlKind, Counter, DeviceRole, MemoryRuleKind, Operation, OperationRole, ProgramIR, SignalState, Timer,
    Trigger, _Strict, trigger_expression,
)

_ENDS_ON = (ActionType.TURN_OFF, ActionType.RESET)


class SequenceState(str, Enum):
    IDLE = "IDLE"
    READY = "READY"          # idle, and every interlock for starting is satisfied
    RUNNING = "RUNNING"      # the active step is a timed run or waits only for its own device
    WAITING = "WAITING"      # the active step waits for a delay or a sensor
    COMPLETED = "COMPLETED"  # the last step is reached; its outputs stay as that step left them
    ABORTED = "ABORTED"      # stopped before the last step; nothing continues until a new Start


_ACTIVE = {SequenceState.RUNNING, SequenceState.WAITING}
VALID_TRANSITIONS: dict[SequenceState, set[SequenceState]] = {
    SequenceState.IDLE: {SequenceState.READY, *_ACTIVE},
    SequenceState.READY: {SequenceState.IDLE, *_ACTIVE},
    SequenceState.RUNNING: {*_ACTIVE, SequenceState.COMPLETED, SequenceState.ABORTED, SequenceState.IDLE},
    SequenceState.WAITING: {*_ACTIVE, SequenceState.COMPLETED, SequenceState.ABORTED, SequenceState.IDLE},
    SequenceState.COMPLETED: {*_ACTIVE, SequenceState.IDLE, SequenceState.READY},
    SequenceState.ABORTED: {*_ACTIVE, SequenceState.IDLE, SequenceState.READY},
}


class Implementation(str, Enum):
    STEP_BITS = "STEP_BITS"        # one memory bit per step
    # The outputs themselves already hold the position. Steps with nothing to wait for pass within one scan.
    DEVICE_LOGIC = "DEVICE_LOGIC"


class Repeat(str, Enum):
    ONCE_PER_START = "ONCE_PER_START"
    CONTINUOUS = "CONTINUOUS"
    UNSPECIFIED = "UNSPECIFIED"


class Transition(_Strict):
    to: str
    condition: str
    trigger: Trigger = Field(default_factory=list)  # IR condition ids that must hold
    timer: Optional[str] = None
    timed_from: list[str] = Field(default_factory=list)  # steps during which the timer runs
    needs_new_signal: bool = False  # in a repeating cycle, last cycle's detection must have cleared first
    # The part of `trigger` that can already be true when the step begins. Outputs that end with the step stay off then.
    standing: Trigger = Field(default_factory=list)
    operations: list[str] = Field(default_factory=list)


class Step(_Strict):
    id: str
    number: int
    state: SequenceState
    operations: list[str]
    active_outputs: list[str]
    held_outputs: list[str]
    devices: list[str]
    entry_condition: str
    completion_condition: str
    depends_on: list[str]
    timers: list[str]
    counters: list[str] = Field(default_factory=list)  # they count only while this step is active, except `SequencePlan.kept_counts`
    sensors: list[str]
    transitions: list[Transition] = Field(default_factory=list)
    on_stop: str


class StateRule(_Strict):
    """When the sequence is in a state. Contacts are names, '/' meaning 'is off'; first match wins."""
    state: SequenceState
    step: Optional[str] = None
    when: list[list[str]]


class KeptCount(_Strict):
    """A count that a stop leaves as it is. It does not begin with its step, so it also counts while the sequence is stopped."""
    counter: str
    begins_again: list[str] = Field(default_factory=list)  # the bits that set it back without a command: the end of the cycle, or of the whole run


class SequencePlan(_Strict):
    id: str
    implementation: Implementation
    outputs: list[str]
    start: Trigger
    runs_while: Trigger = Field(default_factory=list)  # a sensor runs the sequence: when this ends, everything ends
    permissives: Trigger = Field(default_factory=list)
    stop: Trigger
    reset: Trigger
    safe_state: dict[str, str]
    restart_when_completed: bool
    repeat: Repeat
    steps: list[Step]
    states: list[StateRule] = Field(default_factory=list)
    stop_operations: list[str]
    kept_counts: list[KeptCount] = Field(default_factory=list)

    def bit(self, name: str) -> str:
        return f"{self.id}_{name}"

    def step(self, step_id: str) -> Step:
        return next(s for s in self.steps if s.id == step_id)

    def kept(self, counter_id: str) -> KeptCount | None:
        return next((k for k in self.kept_counts if k.counter == counter_id), None)


@dataclass
class SequenceReport:
    plans: list[SequencePlan] = field(default_factory=list)
    issues: list[ClarificationIssue] = field(default_factory=list)
    blocked: dict[str, tuple[str, str]] = field(default_factory=dict)  # device -> (reason, suggestion)

    def warn(self, message: str, suggestion: str = "", severity: str = "warning") -> None:
        if not any(i.message == message for i in self.issues):
            self.issues.append(ClarificationIssue(message=message, severity=severity, suggestion=suggestion))

    @property
    def managed(self) -> set[str]:
        """Outputs driven by step bits instead of their own logic."""
        return {d for p in self.plans if p.implementation == Implementation.STEP_BITS for d in p.outputs}


class _NotOneChain(Exception):
    """The operations are valid but do not follow one another in a single order."""


class _Impossible(Exception):
    """The sequence can never run as described."""

    def __init__(self, reason: str, suggestion: str = "", only_step: bool = False):
        super().__init__(reason)
        self.suggestion = suggestion
        self.only_step = only_step  # the steps before the impossible one still work


@dataclass(eq=False)
class _Event:
    """Operations that happen together, and what makes them happen."""
    operations: list[Operation]
    trigger: Trigger
    timer: Timer | None
    refs: list[Condition] = field(default_factory=list)    # states of devices in this sequence
    inputs: list[Condition] = field(default_factory=list)  # everything else
    after: _Event | None = None  # the event its timer counts from, when both share one signal
    before: _Event | None = None  # "after 5 seconds, start A if S": the end of the delay, S only counts after it

    @property
    def timed(self) -> _Event:
        """The event that has the delay, if there is one."""
        return self.before or self

    @property
    def starts(self) -> list[str]:
        return [o.target for o in self.operations if o.action == ActionType.TURN_ON]

    @property
    def stops(self) -> list[str]:
        return [o.target for o in self.operations if o.action in _ENDS_ON]


@dataclass(eq=False)
class _Draft:
    """A step while the chain is being built."""
    operations: list[Operation]
    on: list[str]
    entry: _Event | None
    exit: _Event | None = None
    timed_from: int = 0
    exit_trigger: Trigger = field(default_factory=list)
    loops_to: int | None = None
    entered: tuple[int, float] = (0, 0.0)  # (external events so far, seconds since the last one)


def plan_sequences(ir: ProgramIR, withheld: Iterable[str] = ()) -> SequenceReport:
    """Plan every sequence in a structurally valid IR. `withheld` devices already failed validation."""
    report = SequenceReport()
    planner = _Planner(ir, set(withheld), report)
    groups = planner.groups()
    for devices in groups:
        planner.plan(devices)
    rules = {r.statement for r in ir.memory_rules}  # "... before the sequence can run again" says nothing about an order
    named = any(re.search(r"\b(?:sequence|cycle)\b", s.text.lower()) for s in ir.statements if s.id not in rules)
    if named and len(groups) > 1 and not report.plans and not report.blocked:
        report.warn(f"The instructions mention a sequence, but nothing says in which order {_names(sum(groups, []))} "
                    "work: each follows only its own signal.",
                    "Link the steps, e.g. 'After Motor 1 starts, start Motor 2 when Sensor 1 is active'.")
    return report


class _Planner:
    def __init__(self, ir: ProgramIR, withheld: set[str], report: SequenceReport):
        self.ir = ir
        self.withheld = withheld
        self.report = report
        self.kept = ir.kept_counters
        outputs = {d.id for d in ir.devices if d.role == DeviceRole.OUTPUT}
        self.outputs = outputs
        self.aborts = [o for o in ir.operations_of(*_ENDS_ON, ActionType.INHIBIT) if o.role == OperationRole.GLOBAL_STOP]
        self.resets = [o for o in ir.operations_of(*_ENDS_ON) if o.role == OperationRole.RESET]
        self.process = [o for o in ir.operations_of(ActionType.TURN_ON, *_ENDS_ON) if o not in self.aborts + self.resets]

    # -- which operations belong together ------------------------------

    def _conditions(self, op: Operation) -> list[Condition]:
        ids = dict.fromkeys(c for alternative in self.ir.signal_trigger(op) + self.ir.gate_of(op) for c in alternative)
        return [self.ir.condition(c) for c in ids]

    def _links(self, op: Operation) -> list[str]:
        """Outputs this operation follows on from, as opposed to merely running alongside."""
        if (timer := self.ir.timer_of(op)) and timer.type != TimerType.TON:
            return []  # an off-delay or a pulse needs nothing but its own signal
        gate = {c for alternative in self.ir.gate_of(op) for c in alternative}
        found = [c.source for c in self._conditions(op)
                 if c.source in self.outputs and (c.transition or self.ir.timer_of(op) and c.id not in gate)]
        # What a sensor runs also stops with the sensor. That is the end of the signal, not a step that anything in the sequence brings about.
        ended = {c.source for c in self._conditions(op) if c.state == SignalState.OFF}
        found = [d for d in found if not (d in ended and self._is_level(d))]
        # "Run the fan while S2 is active. When the fan starts, start the pump and stop it with Stop": Stop ends the pump, and the fan goes
        # on following S2. In one sequence Stop would end both.
        own = [self._signature(o) for o in self.aborts if o.target == op.target]
        if op.action != ActionType.TURN_ON or not own:
            return found
        return [d for d in found if not (self._is_level(d) and set(own) - {self._signature(o) for o in self.aborts if o.target == d})]

    def _is_level(self, device: str) -> bool:
        starts = self.ir.operations_on(device, ActionType.TURN_ON)
        return bool(starts) and all(o.role == OperationRole.LEVEL for o in starts)

    def _own_requirements(self, op: Operation) -> bool:
        """Whether the statement that starts the output also says what must be so while it runs."""
        return op.action == ActionType.TURN_ON and any(
            set(o.trace.statements) & set(op.trace.statements) for o in self.ir.requirements_on(op.target))

    def groups(self) -> list[list[str]]:
        parent = {o.target: o.target for o in self.process}

        def find(d: str) -> str:
            while parent[d] != d:
                d = parent[d]
            return d

        def join(a: str, b: str) -> None:
            if a in parent and b in parent:
                parent[find(b)] = find(a)

        for op in self.process:
            for source in self._links(op):
                join(source, op.target)
            for other in self.process:
                if set(op.trace.statements) & set(other.trace.statements) and self._signature(other) in (
                        self._signature(op), self._counted_from(op)):
                    join(other.target, op.target)
        roots = dict.fromkeys(find(d) for d in parent)
        return [[d for d in parent if find(d) == root] for root in roots]

    def _signature(self, op: Operation):
        return trigger_signature(self.ir, op.trigger)

    def _counted_from(self, op: Operation):
        """The signature of the signal that starts this operation's timer."""
        timer = self.ir.timer_of(op)
        return trigger_signature(self.ir, timer.enabled_by) if timer else None

    def _events(self, devices: list[str]) -> list[_Event]:
        def event_of(trigger: Trigger, timer: Timer | None) -> _Event:
            conditions = [self.ir.condition(c) for c in dict.fromkeys(c for a in trigger for c in a)]
            return _Event([], trigger, timer, [c for c in conditions if c.source in devices],
                          [c for c in conditions if c.source not in devices])

        events: dict[object, _Event] = {}
        for op in [o for o in self.process if o.target in devices]:
            event = events.get(self._signature(op)) or event_of(self.ir.signal_trigger(op), self.ir.timer_of(op))
            if (gate := self.ir.gate_of(op)) and not event.before:
                delay, event = event, event_of(gate, None)
                event.before = delay
            events[self._signature(op)] = event
            event.operations.append(op)
        for event in events.values():
            # "stop A and start B after 3 seconds" on one signal: B is timed from the step that stops A.
            timed = event.timed
            timed.after = events.get(self._counted_from(event.operations[0])) if timed.inputs else None
            if timed.after:
                timed.trigger, timed.refs, timed.inputs = [], [], []
        return list(events.values())

    # -- planning ------------------------------------------------------

    def plan(self, devices: list[str]) -> None:
        events = self._events(devices)
        comes_back = self._comes_back(devices, events)
        linked = comes_back or any(self._links(o) for e in events for o in e.operations) or any(
            e.after or e.starts and e.stops for e in events)
        if (len(events) < 2 or not linked) and not any(e.before or self._has_requirement(e) for e in events):
            return
        stops = [o for o in self.aborts if o.target in devices]
        # Without memory, what a sensor starts would begin again as soon as the stop has ended, although the sensor did not come again.
        needs_memory = self._needs_memory(events) or bool(stops) and linked and any(map(self._begins_by_sensor, events))
        try:
            self._check_understood(devices, events)
            self._check_new_press(events, stops)
            drafts = self._chain(devices, events)
            plan = self._describe(devices, drafts, stops, needs_memory, comes_back)
        except _NotOneChain as problem:
            if self._drops_out(events):
                for d in devices:
                    self.report.blocked.setdefault(d, (
                        f"the order of its sequence is not clear: {problem}",
                        "Say which happens first, e.g. 'After Motor 2 starts, stop Motor 1 when Sensor 1 is active'."))
            elif needs_memory:
                self.report.warn(f"{_names(devices)} could not be ordered into one sequence: {problem}",
                                 "Each device follows its own conditions instead. Check that this is intended.")
            return
        except _Impossible as problem:
            if problem.only_step and not needs_memory:
                # Nothing has to be remembered, so each output's own rung is still correct.
                self.report.warn(f"{_names(devices)}: {problem}", problem.suggestion, severity="error")
                return
            for d in devices:
                self.report.blocked.setdefault(d, (str(problem), problem.suggestion))
            return
        self.report.plans.append(plan)

    def _comes_back(self, devices: list[str], events: list[_Event]) -> bool:
        """'Press Start to run the conveyor. When S1 is on, stop it. When S1 is off, start it': S1 is off already when the PLC starts, but the
        conveyor has to wait for the start button. Only then do the two rules about S1 hold, again and again until it is stopped."""
        if len(devices) > 1 or len(events) != 3 or any(e.timed.timer or e.refs or len(e.trigger) != 1 or len(e.trigger[0]) != 1 for e in events):
            return False
        by = {(bool(e.starts), c.source, c.state) for e in events for c in e.inputs if not self._has_requirement(e)}
        return any((False, source, SignalState.ON) in by and (True, source, SignalState.OFF) in by and "BUTTON" not in source for _, source, _ in by) \
            and any(starts and kind_of(source) == "START_BUTTON" and state == SignalState.ON for starts, source, state in by)

    def _begins_by_sensor(self, event: _Event) -> bool:
        """Whether a sensor alone can begin the sequence with this event. Unlike a push button, it can stay on for as long as it likes."""
        starts = [o for o in event.operations if o.role in (OperationRole.EVENT, OperationRole.LEVEL)]
        return not event.timed.refs and any(
            all("BUTTON" not in self.ir.condition(c).source for c in alternative) for o in starts for alternative in self.ir.signal_trigger(o))

    def _needs_memory(self, events: list[_Event]) -> bool:
        """Whether the outputs alone cannot tell how far the sequence has got."""
        if any(e.stops or e.before or self._has_requirement(e) for e in events):
            return True
        started = [d for e in events for d in e.starts]
        return len(started) != len(set(started)) or self._drops_out(events)

    def _has_requirement(self, event: _Event) -> bool:
        """'After 5 seconds, start A only if S': S keeps A off, but the 5 seconds go on without it. With A off, only a step can tell
        whether they are over. An output that merely follows a sensor remembers nothing, so there S also ends the delay."""
        stored = event.refs or any("BUTTON" in d for c in event.inputs for d in self._devices_of(c)) or any(
            self.ir.operations_on(d, *_ENDS_ON) for d in event.starts)
        return bool(event.timer and stored) and any(map(self._own_requirements, event.operations))

    def _drops_out(self, events: list[_Event]) -> bool:
        """Whether a button starts a device that later steps need, but nothing keeps it on after the press."""
        for e in events:
            momentary = any("BUTTON" in d for c in e.timed.inputs for d in self._devices_of(c))
            unheld = {d for d in e.starts if not ((s := self.ir.on_state(d)) and s.held and not s.reading)}
            followed = any(later.timed.after is e or any(r.source in unheld for r in later.timed.refs) for later in events)
            if momentary and followed:
                return True
        return False

    def _check_understood(self, devices: list[str], events: list[_Event]) -> None:
        """A sequence with a missing step, or an unreadable stop, must not be generated in part."""
        lost = [d for d in devices if d in self.withheld]
        if lost:
            raise _Impossible(f"it belongs to a sequence whose step for {_names(lost)} was not accepted.")
        order = {s.id: s.order for s in self.ir.statements}
        text = {s.id: s.text for s in self.ir.statements}
        first = min(order[s] for e in events for o in e.operations for s in o.trace.statements)
        for u in self.ir.unresolved:
            missing_step = order[u.statement] > first and looks_like_command(text[u.statement])
            if missing_step or u.affects_stop:
                raise _Impossible(f"it belongs to a sequence with an instruction that was not understood: "
                                  f"\"{text[u.statement]}\".", "Rephrase that instruction and generate again.")

    def _check_new_press(self, events: list[_Event], stops: list[Operation]) -> None:
        """'Hold Start for 3 seconds' is a start when the time is over, also if the button has been held since before the stop."""
        ir = self.ir
        anew = {d for r in ir.memory_rules if r.kind == MemoryRuleKind.NEW_START for d in r.devices}
        held = [c.source for e in events for o in e.operations if o.action == ActionType.TURN_ON and o.target in anew
                for t in ir.lasting_of(o) for a in t.enabled_by for c in map(ir.condition, a) if "BUTTON" in c.source]
        if held and stops:
            raise _Impossible(f"it takes a new press of {held[0]} after a stop, but the sequence begins when the button has been held for some "
                              "time, and that can be the press from before the stop.", "Let the sequence begin with the press itself.")

    # -- ordering ------------------------------------------------------

    def _chain(self, devices: list[str], events: list[_Event]) -> list[_Draft]:
        first = self._first(events)
        for d in [d for d in devices if d not in first.starts]:
            state = self.ir.on_state(d)
            if state and state.while_conditions:
                raise _NotOneChain(f"{d} runs only while another condition is true.")
        for e in events:
            if e.timed.timer and e.timed.timer.type != TimerType.TON:
                raise _NotOneChain(f"it contains a {e.timed.timer.type.value} timer.")
            refs = [{c for c in alternative if self.ir.condition(c).source in devices} for alternative in e.timed.trigger]
            if any(r != refs[0] for r in refs):
                raise _NotOneChain("one step can follow several different steps.")

        for e in events:
            if e is not first and not (e.timed.trigger or e.timed.after):
                raise _Impossible(f"nothing says when the step for {_names(e.starts + e.stops)} should happen "
                                  f"({'; '.join(o.trace.normalized for o in e.operations)}).",
                                  "Give the command a condition or a time.")
        remaining = [e for e in events if e is not first]
        drafts: list[_Draft] = []
        since: dict[object, int] = {}  # device or event -> the step in which it last changed
        self._enter(drafts, since, first)
        while remaining:
            event = self._next(drafts, since, remaining)
            if event is None:
                break
            remaining.remove(event)
            self._enter(drafts, since, event)
        self._check_leftovers(drafts, remaining)
        return drafts

    def _first(self, events: list[_Event]) -> _Event:
        roots = [e for e in events if not e.timed.refs and not e.stops and not e.timed.after]
        stop_only = [d for e in events if not e.timed.refs and not e.timed.after for d in e.stops]
        if not roots and stop_only:
            raise _NotOneChain(f"nothing starts {_names(stop_only)}.")
        if not roots:
            waits = "; ".join(f"{_names(e.starts or e.stops)} waits for {describe_trigger(self.ir, e.timed.trigger)}"
                              for e in events)
            raise _Impossible(f"the sequence can never start ({waits}).",
                              "Say which button or sensor starts the first step.")
        with_start = [e for e in roots if any(kind_of(d) == "START_BUTTON" for c in e.timed.inputs for d in self._devices_of(c))]
        return (with_start or roots)[0]

    @staticmethod
    def _anchor(since: dict[object, int], event: _Event) -> int | None:
        """The step from which the event's timer counts."""
        return since[event.after] if event.after else max((since[c.source] for c in event.refs), default=None)

    def _enter(self, drafts: list[_Draft], since: dict[object, int], event: _Event) -> None:
        if event.before and event.before.timer.id not in since:
            self._enter(drafts, since, event.before)  # the delay ends in a step of its own, which waits for the rest
        on = list(drafts[-1].on) if drafts else []
        count, seconds = drafts[-1].entered if drafts else (0, 0.0)
        if event.timer and (event.inputs or not drafts):
            # "3 seconds after Sensor 1 detects": remember the detection, then wait in a step of its own.
            detected = _Event([], event.trigger, None, event.refs, event.inputs)
            if drafts:
                drafts[-1].exit, drafts[-1].exit_trigger = detected, event.trigger
            drafts.append(_Draft([], on, detected, exit=event, timed_from=len(drafts), entered=(count + 1, 0.0)))
            entered = (count + 1, event.timer.preset)
        elif drafts:
            anchor = self._anchor(since, event)
            anchor = len(drafts) - 1 if anchor is None else anchor
            drafts[-1].exit, drafts[-1].exit_trigger, drafts[-1].timed_from = event, event.trigger, anchor
            if event.inputs:
                entered = (count + 1, 0.0)
            elif event.timer:
                entered = (count, drafts[anchor].entered[1] + event.timer.preset)
            else:
                entered = (count, seconds)
        else:
            entered = (0, 0.0)
        on = list(on)
        for op in event.operations:
            if op.action == ActionType.TURN_ON and op.target not in on:
                on.append(op.target)
            elif op.action in _ENDS_ON and op.target in on:
                on.remove(op.target)
            since[op.target] = len(drafts)
        since[event] = len(drafts)
        if event.timer:
            since[event.timer.id] = len(drafts)
        drafts.append(_Draft(list(event.operations), on, event, entered=entered))

    def _next(self, drafts: list[_Draft], since: dict[object, int], remaining: list[_Event]) -> _Event | None:
        on = drafts[-1].on

        def holds(c: Condition) -> bool:
            return c.source in since and (c.source in on) == (c.state == SignalState.ON)

        def has_effect(e: _Event) -> bool:
            return any(d not in on for d in e.starts) or any(d in on for d in e.stops)

        def still_waits(e: _Event) -> bool:
            return bool(e.timer or e.before and e.before.timer.id not in since)

        ready = [e for e in remaining if has_effect(e) and all(holds(c) for c in e.refs + e.timed.refs)
                 and (not e.timed.after or e.timed.after in since)]
        external = [e for e in ready if e.inputs or e.timed.inputs or not e.timed.refs and not e.timed.after]
        timed = [e for e in ready if e not in external and still_waits(e)]
        immediate = [e for e in ready if e not in external and e not in timed]
        if immediate:
            if any(self.ir.requirements_on(d) for d in immediate[0].starts):  # "only if S": the step waits for S, so other signals can come first
                self._report_order(immediate[0], external)
            return immediate[0]
        if timed and external:
            soonest = min(self._due(drafts, since, e) for e in timed)
            external = [e for e in external if e.timed.inputs or not still_waits(e) or self._due(drafts, since, e) < soonest]
        # "After 5 seconds, start A if S": S counts later, so until then another signal can come before or after it as well.
        delayed = [e for e in external if e.before and still_waits(e) and not e.timed.inputs]
        if delayed and len(delayed) < len(external):
            timed, external = delayed, [e for e in external if e not in delayed]
        if timed and external:
            raise _NotOneChain(f"the timed step for {_names(timed[0].starts + timed[0].stops)} and the signal from "
                               f"{_names(d for c in external[0].inputs for d in self._devices_of(c))} can come in either order.")
        if timed:
            return min(timed, key=lambda e: self._due(drafts, since, e))
        if len(external) > 1 and not any(e.starts for e in external):
            raise _NotOneChain(f"{_names(d for e in external for d in e.stops)} stop independently of each other.")
        if external:
            self._report_order(external[0], external[1:])
        return external[0] if external else None

    def _report_order(self, first: _Event, later: list[_Event]) -> None:
        for e in later:
            names = _names(dict.fromkeys(d for c in e.inputs for d in self._devices_of(c)))
            self.report.warn(
                f"{names} is only checked after the step for {_names(first.starts + first.stops)}, "
                "in the order of the instructions.", f"If {names} can come earlier, say what should happen then.")

    def _due(self, drafts: list[_Draft], since: dict[object, int], event: _Event) -> float:
        """Seconds from now until the timer of `event` is done."""
        count, now = drafts[-1].entered
        anchor_count, begun = drafts[self._anchor(since, event.timed)].entered
        if anchor_count != count:
            raise _NotOneChain("a timer runs across a step of unknown length.")
        left = begun + event.timed.timer.preset - now
        if left < 0:
            raise _NotOneChain("a timer would already be done before the step it belongs to.")
        return left

    def _check_leftovers(self, drafts: list[_Draft], remaining: list[_Event]) -> None:
        def reached(c: Condition) -> bool:
            """Whether some step switches the device to the state this condition waits for."""
            was_on = [False] + [c.source in d.on for d in drafts]
            changes = {b for a, b in zip(was_on, was_on[1:]) if a != b}
            return (c.state == SignalState.ON) in changes

        for e in remaining:
            who = _names(e.starts + e.stops)
            never = next((c for c in e.refs + e.timed.refs if not reached(c)), None)
            if never:
                word = "start" if never.state == SignalState.ON else "stop"
                by_stop = [o for o in self.aborts if o.target == never.source and word == "stop"]
                if by_stop and e.refs == [never] and not (e.starts or e.timer or e.before or e.inputs):
                    continue  # "stop Motor 2 when Motor 1 stops": what stops Motor 1 cancels the whole sequence, so Motor 2 stops with it
                if by_stop:
                    raise _Impossible(
                        f"the step for {who} can never be reached: it waits for {never.source} to stop, but only "
                        f"'{describe_trigger(self.ir, self.ir.device_trigger(by_stop[0]))}' stops it, and that "
                        "cancels the whole sequence.", f"Say which step stops {never.source}.", only_step=True)
                raise _Impossible(f"the step for {who} can never be reached: it waits for {never.source} to {word}, "
                                  f"but no earlier step makes it {word}.",
                                  f"Say what makes {never.source} {word}.", only_step=True)
            if any((c.source in drafts[-1].on) != (c.state == SignalState.ON) for c in e.refs + e.timed.refs):
                raise _NotOneChain(f"the step for {who} depends on a device that has already changed by then.")
            raise _Impossible(f"the step for {who} would change nothing at its place in the sequence "
                              f"({'; '.join(o.trace.normalized for o in e.operations)}).",
                              "Remove the instruction or say when it should happen.", only_step=True)

    # -- result --------------------------------------------------------

    def _describe(self, devices: list[str], drafts: list[_Draft], stops: list[Operation], needs_memory: bool,
                  comes_back: bool) -> SequencePlan:
        if any(self.ir.timer_of(o) for o in stops):
            raise _NotOneChain("it has a delayed stop.")
        plan_id = f"SEQ{len(self.report.plans) + 1}"
        repeat = self._close_cycle(drafts, needs_memory, comes_back)
        kinds = {c.kind for c in self.ir.controls}
        resets = [o for o in self.resets if o.target in devices]
        stop, reset = self._merged(stops), self._merged(resets)
        start = drafts[0].entry.trigger

        steps = [self._step(plan_id, i, drafts, bool(stop), devices) for i in range(len(drafts))]
        if repeat == Repeat.CONTINUOUS and drafts[-1].loops_to is not None:
            for step in steps[drafts[-1].loops_to:]:
                step.transitions[0].needs_new_signal = bool(step.sensors) and not step.counters and not comes_back
        plan = SequencePlan(
            id=plan_id, outputs=devices, start=start, permissives=self._permissives(drafts), stop=stop, reset=reset,
            runs_while=self._runs_while(drafts),
            implementation=Implementation.STEP_BITS if needs_memory else Implementation.DEVICE_LOGIC,
            safe_state={d: "OFF" for d in devices}, repeat=repeat, steps=steps,
            # After the last step a new start begins again. Not if it would switch off what is meant to run until Stop.
            restart_when_completed=not stop or set(drafts[-1].on) <= set(drafts[0].on) or ControlKind.RESTART in kinds,
            stop_operations=[o.id for o in stops + resets])
        plan.states = self._state_rules(plan)
        self._check_restart(plan)
        if needs_memory:  # without step bits a count does not belong to a step
            self._check_counts(plan)
            self._check_late_start(plan)
            self._report_start_and_stop(plan, stops, drafts)
        return plan

    def _check_counts(self, plan: SequencePlan) -> None:
        """A step counts from zero, unless a stop has to leave the count as it is. Whether that is meant has to be clear, and nobody else may
        depend on the same count."""
        counters = [self.ir.counter(c) for step in plan.steps for c in step.counters]
        inside = {o.id for o in self.ir.operations if o.target in plan.outputs}
        for c in counters:
            if c.from_step and c.id in self.kept:
                things = plural(c.noun or "product")
                raise _Impossible(f"'another {c.preset} {things}' begins a new count with its step, so it is not clear what a stop has to keep.",
                                  f"Say after how many {things} in total it should happen, or leave out that the count is kept.")
        for i, c in enumerate(counters):
            earlier = [k for k in counters[:i] if k.counts == c.counts]
            if earlier and not c.from_step:
                raise _Impossible(f"it is not clear whether the count of {c.preset} goes on from the count of {earlier[-1].preset} or "
                                  "begins again.", f"Say 'after another {c.preset} {plural(c.noun or 'product')}', or give the total differently.")
            if any(c in self.ir.counters_of(o) for o in self.ir.operations if o.id not in inside) or c in counters[:i] \
                    or c in self.ir.counters_in(plan.start + plan.stop + plan.reset):
                raise _Impossible(f"the count of {c.preset} is used by a step and by something outside of it.",
                                  "Use a counter for each of them.")
            resets = [o for o in self.ir.operations if o.target == c.id]
            step = next(s for s in plan.steps if c.id in s.counters)
            if c.id in self.kept:
                self._keep_count(plan, step, c, resets)
            elif not c.from_step:
                self.report.warn(
                    f"Assumption: the count of {c.preset} begins {'at zero' if c.type == CounterType.CTU else 'again'} each time "
                    f"step {step.number} ({_names(step.active_outputs) or 'all outputs off'}) begins"
                    + (", not only when it is reset." if resets else ", because nothing says what resets it."),
                    "Only what is counted during this step brings the sequence to the next one.")

    def _keep_count(self, plan: SequencePlan, step: Step, counter: Counter, resets: list[Operation]) -> None:
        """'Stop stops everything but keeps the count': the next run goes on from there. What the count leads to is done again if the stop came
        before the end of the cycle, so the count goes back only then. Without a cycle that is what the reset is for, if there is one."""
        loop = next((plan.steps.index(plan.step(t.to)) for s in plan.steps for t in s.transitions if plan.step(t.to).number != s.number + 1), None)
        last = plan.steps[-1]
        if loop is not None and step.number <= loop and not resets:
            raise _Impossible(f"the count of {counter.preset} comes before the part that repeats, and nothing says what sets it back.",
                              "Say for example 'Reset the count when Reset is pressed'.")
        in_cycle = loop is not None and step.number > loop
        by_itself = [plan.bit("REPEAT")] if in_cycle else [last.id] if loop is None and (not resets or plan.repeat == Repeat.CONTINUOUS) else []
        if by_itself and any(r.only_reset and counter.id in r.counters for r in self.ir.memory_rules):
            raise _Impossible(f"only a reset may set the count of {counter.preset} back, but then the next cycle would go on at once, because the count "
                              "is still reached.", "Leave out that nothing else resets the count, or do not repeat the cycle.")
        plan.kept_counts.append(KeptCount(counter=counter.id, begins_again=by_itself))
        after = plan.step(step.transitions[0].to)
        zero = "to zero" if counter.type == CounterType.CTU else f"to {counter.preset}"
        said = " or ".join(dict.fromkeys(f"'{describe_trigger(self.ir, o.trigger)}'" for o in resets))
        whenever = "each time the cycle begins again" if by_itself and plan.repeat == Repeat.CONTINUOUS else \
            f"when step {last.number} ({_names(last.active_outputs) or 'all outputs off'}) begins, and stays there during that step, because nothing says what resets it"
        self.report.warn(
            f"Assumption: the count of {counter.preset} stays as it is after a stop and goes on from there, while the sequence begins again at step 1. "
            f"The count goes back {zero} " + " and ".join([*([f"at {said}"] if resets else []), *([whenever] if by_itself else [])]) + ".",
            "What comes during other steps, or while the sequence is stopped, is counted as well. If the count is reached already, the sequence goes "
            f"on at once with step {after.number} ({_names(after.active_outputs) or 'all outputs off'}).")

    def _check_late_start(self, plan: SequencePlan) -> None:
        """'Start stops the lamp and starts the motor. Sensor 1 turns on the lamp': as a sequence, Start would do nothing before Sensor 1."""
        begins = {self.ir.condition(c).source for a in plan.start for c in a}
        for step in plan.steps[1:]:
            for op in [o for o in self.ir.operations if o.id in step.operations and o.action == ActionType.TURN_ON]:
                only = [self.ir.condition(a[0]).source for a in self.ir.device_trigger(op) if len(a) == 1]
                if "START_BUTTON" in only and "START_BUTTON" not in begins:
                    raise _Impossible(f"it is not clear whether START_BUTTON may also start {op.target} before {_names(sorted(begins))} has begun "
                                      "the sequence.", f"Say 'Independently, ...' in the instruction of {op.target}, or say what has to come first.")

    def _check_restart(self, plan: SequencePlan) -> None:
        """A sequence begins again on its own start signal. A restart by anything else would have to stop and start it at once."""
        starts = {self.ir.condition(c).source for a in plan.start for c in a}
        for control in [c for c in self.ir.controls if c.kind == ControlKind.RESTART]:
            other = sorted({self.ir.condition(c).source for a in control.trigger for c in a} - starts)
            if other:
                text = next(s.text for s in self.ir.statements if s.id == control.statement)
                self.report.warn(
                    f"{_names(other)} does not restart the sequence: the ladder begins again at the first step only on "
                    f"{_names(sorted(starts))}.", f"From: \"{text}\". Say for example 'Reset stops the sequence', and start it again with "
                    "its start signal.", severity="error")

    def _runs_while(self, drafts: list[_Draft]) -> Trigger:
        """What has to last for the sequence to go on. Usually nothing: a button or an event only begins it. But an output that follows a
        sensor is not stored just because other outputs come after it, and what comes after it has nothing to follow without it."""
        first = next(d for d in drafts if d.operations)
        if any(o.role == OperationRole.LEVEL for o in first.operations):
            return drafts[0].entry.trigger
        states = [s for o in first.operations if (s := self.ir.on_state(o.target)) and s.while_conditions]
        return states[0].while_conditions if states else []

    def _merged(self, operations: list[Operation]) -> Trigger:
        merged: Trigger = []
        for op in operations:
            merged += [a for a in self.ir.signal_trigger(op) if a not in merged]
        return merged

    def _close_cycle(self, drafts: list[_Draft], needs_memory: bool, comes_back: bool) -> Repeat:
        kinds = {c.kind for c in self.ir.controls}
        last = drafts[-1]
        if comes_back:
            drafts.pop()
            drafts[-1].loops_to = 0
            return Repeat.CONTINUOUS
        started_before = {d for draft in drafts[:-2] for d in draft.on} - set(drafts[-2].on)
        runs_again = sorted(started_before & set(last.entry.starts))
        start_inputs = drafts[0].entry.inputs
        by_sensor = bool(start_inputs) and not any("BUTTON" in d for c in start_inputs for d in self._devices_of(c))

        if ControlKind.REPEAT in kinds and needs_memory and not (by_sensor and not last.on):
            # With everything off at its end, the cycle begins again at its first step, not at a pause in the middle of it.
            target = next((i for i, d in enumerate(drafts[:-2]) if set(d.on) == set(last.on)), None) if last.on else 0
            if target is None:
                raise _Impossible(f"the cycle should repeat, but nothing ends its last step "
                                  f"({_names(last.on)} stays on).", "Say how long the last step lasts or what ends it.")
            if target == len(drafts) - 2:
                raise _Impossible(f"the cycle should repeat, but {_names(drafts[target].on)} would never switch off.",
                                  "Say how long to wait before the next cycle.")
            drafts.pop()
            drafts[-1].loops_to = target
            return Repeat.CONTINUOUS
        if ControlKind.REPEAT in kinds:
            return Repeat.CONTINUOUS
        if runs_again and ControlKind.ONCE not in kinds:
            waits_for = next((d.exit.inputs for d in drafts if set(d.on) == set(last.on) and d.exit), [])
            again = f"the next {_names([c.source for c in waits_for])} signal" if waits_for else "the process"
            self.report.warn(
                f"It is not clear whether the cycle repeats: {_names(runs_again)} runs again after the last step, but "
                f"the instructions do not say whether {again} starts another cycle. The ladder runs one cycle and "
                f"then leaves {_names(last.on)} on.",
                "Add 'Repeat the cycle until Stop is pressed' or 'Run the cycle only once'.", severity="error")
            return Repeat.UNSPECIFIED
        return Repeat.ONCE_PER_START

    def _permissives(self, drafts: list[_Draft]) -> Trigger:
        """Start conditions other than the button itself."""
        result: Trigger = []
        for alternative in drafts[0].entry.trigger:
            buttons = [c for c in alternative if "BUTTON" in self.ir.condition(c).source]
            others = [c for c in alternative if c not in buttons]
            for needed in self._required(drafts[0].on):
                both = list(dict.fromkeys(others + needed))
                if buttons and both and both not in result:
                    result.append(both)
        return result

    def _required(self, devices: list[str]) -> Trigger:
        """What the devices need all the time, as alternatives."""
        result: Trigger = [[]]
        for op in [o for d in devices for o in self.ir.requirements_on(d)]:
            result = [a + b for a in result for b in op.required or [[]]]
        return result

    def _step(self, plan_id: str, index: int, drafts: list[_Draft], has_stop: bool, devices: list[str]) -> Step:
        def step_id(i: int) -> str:
            return f"{plan_id}_STEP{i + 1}"

        draft = drafts[index]
        transitions = []
        if draft.exit:
            target = index + 1 if draft.loops_to is None else draft.loops_to
            timer = draft.exit.timer
            transitions.append(Transition(
                to=step_id(target), trigger=draft.exit_trigger, timer=timer.id if timer else None,
                timed_from=[step_id(i) for i in range(draft.timed_from, index + 1)] if timer else [],
                condition=self._condition_text(draft), operations=[o.id for o in draft.exit.operations],
                standing=[] if timer else self._standing(draft.exit_trigger, set(draft.on) - set(drafts[target].on), devices)))
        entry = "the sequence starts" if index == 0 else self._condition_text(drafts[index - 1])
        start = describe_trigger(self.ir, drafts[0].entry.trigger)
        if index == 0:
            entry = start or "the PLC starts running"
        before = drafts[index - 1].on if index else []
        counters = self.ir.counters_in(draft.exit_trigger) if draft.exit else []
        sensors = [d for c in draft.exit.inputs for d in self._devices_of(c)] if draft.exit and draft.exit_trigger else []
        used = [d for o in draft.operations for d in o.trace.devices] + draft.on + sensors
        cleared = "timers and counters cleared" if any(c.id not in self.kept for c in counters) else \
            "timers cleared, the count is kept" if counters else "timers cleared"
        return Step(
            id=step_id(index), number=index + 1, state=self._activity(draft), entry_condition=entry,
            operations=[o.id for o in draft.operations], active_outputs=list(draft.on),
            held_outputs=[d for d in draft.on if d in before], devices=list(dict.fromkeys(used)),
            completion_condition=self._condition_text(draft) if draft.exit else "none: this is the last step",
            depends_on=[step_id(index - 1)] if index else [],
            timers=[draft.exit.timer.id] if draft.exit and draft.exit.timer else [],
            counters=[c.id for c in counters], sensors=sensors,
            transitions=transitions,
            on_stop=f"{_names(devices)} OFF, {cleared}, {'ABORTED' if draft.exit else 'IDLE'}" if has_stop else "no Stop command was given")

    def _standing(self, trigger: Trigger, ending: set[str], devices: list[str]) -> Trigger:
        """A sensor can be on before the step begins, and a count that is kept can be reached. A change cannot, any other count begins with its
        step, and what the sequence itself switches is no signal from outside."""
        def stands(alternative: list[str]) -> bool:
            found = list(signals(trigger_expression(self.ir, [alternative])))
            return not any(isinstance(s, Edge) or isinstance(s, CounterDone) and s.id not in self.kept or s.id in ending for s in found) \
                and any(s.id not in devices for s in found)
        return [a for a in trigger if ending and stands(a)]

    def _devices_of(self, c: Condition) -> list[str]:
        """The device a condition is about; for a finished counter the devices it counts."""
        behind = self.ir.counter(c.source).counts if c.kind == ConditionKind.COUNTER_DONE else \
            self.ir.timer(c.source).enabled_by if c.kind == ConditionKind.LASTED else []
        return [self.ir.condition(i).source for a in behind for i in a] or [c.source]

    def _condition_text(self, draft: _Draft) -> str:
        event = draft.exit
        parts = [describe_trigger(self.ir, draft.exit_trigger)] if draft.exit_trigger else []
        if event.timer:
            return f"{event.timer.preset:g} s" + (f" after {parts[0]}" if parts else " in this step")
        return parts[0]

    @staticmethod
    def _activity(draft: _Draft) -> SequenceState:
        if not draft.exit:
            return SequenceState.COMPLETED
        event = draft.exit
        timed_run = event.timer and any(c.source in event.stops for c in event.refs)
        sensor = bool(event.inputs and draft.exit_trigger)
        return SequenceState.WAITING if sensor or (event.timer and not timed_run) else SequenceState.RUNNING

    def _state_rules(self, plan: SequencePlan) -> list[StateRule]:
        def rule(state: SequenceState, *when: list[str], step: str | None = None) -> StateRule:
            return StateRule(state=state, step=step, when=list(when))

        ready = [[("" if self.ir.condition(c).state == SignalState.ON else "/") + self.ir.condition(c).source
                  for c in alternative] for alternative in plan.permissives]
        if plan.implementation == Implementation.STEP_BITS:
            run, abort = plan.bit("RUN"), plan.bit("ABORT")
            rules = [rule(SequenceState.ABORTED, [abort])] if plan.stop else []
            rules += [rule(s.state, [s.id], step=s.id) for s in plan.steps]
            rules += [rule(SequenceState.READY, *[[f"/{run}", *r] for r in ready])] if ready else []
            return rules + [rule(SequenceState.IDLE, [f"/{run}"])]
        rules = []
        for s, following in zip(plan.steps, [*plan.steps[1:], None]):
            new = [d for d in following.active_outputs if d not in s.active_outputs] if following else []
            if s.active_outputs:
                rules.append(rule(s.state, [*s.active_outputs, *(f"/{d}" for d in new)], step=s.id))
        rules += [rule(SequenceState.READY, *ready)] if ready else []
        return rules + [rule(SequenceState.IDLE, [])]

    def _report_start_and_stop(self, plan: SequencePlan, stops: list[Operation], drafts: list[_Draft]) -> None:
        if not plan.start:
            runs = "begins as soon as the PLC starts, and then repeats" if plan.repeat == Repeat.CONTINUOUS else "runs once as soon as the PLC starts"
            self.report.warn(f"No start command was given for the sequence of {_names(plan.outputs)}: it {runs}.",
                             "Say what starts it, e.g. 'when Start is pressed'.")
        if plan.runs_while:
            follower = next(d for d in drafts if d.operations).operations[0].target
            self.report.warn(
                f"The sequence of {_names(plan.outputs)} runs only while {describe_trigger(self.ir, plan.runs_while)}: {follower} follows that "
                "signal, and what comes after it ends with it.",
                f"Say 'keep {follower.replace('_', ' ').title()} running until ...' if the sequence must go on without the signal.")
        elif not stops:
            self.report.warn(f"No command stops the sequence of {_names(plan.outputs)} once it has started.",
                             "Add e.g. 'If Stop is pressed, cancel the sequence.'")
        by_trigger: dict[object, list[Operation]] = {}
        for op in stops:
            by_trigger.setdefault(self._signature(op), []).append(op)
        for operations in by_trigger.values():
            named = [o.target for o in operations]
            unnamed = [d for d in plan.outputs if d not in named]
            if unnamed:
                self.report.warn(
                    f"'{describe_trigger(self.ir, self.ir.device_trigger(operations[0]))}' is only said to stop "
                    f"{_names(named)}. Because it interrupts the sequence, {_names(unnamed)} is switched off too.",
                    "Say so explicitly if another device must keep running.")
        starting = next(i for i, d in enumerate(drafts) if d.operations)
        for op in [o for d in drafts[starting + 1:] for o in d.operations if o.role == OperationRole.LEVEL and not plan.runs_while]:
            self.report.warn(f"{op.target} is a step of the sequence of {_names(plan.outputs)}. It keeps running after "
                             f"'{describe_trigger(self.ir, self.ir.device_trigger(op))}' is no longer true.",
                             f"Say 'run {op.target.replace('_', ' ').title()} while ...' in a sentence of its own if it must follow the signal.")
        for i, draft in enumerate(drafts):
            pressed = [o for o in draft.operations if o.role == OperationRole.STOP and uses_stop_device(self.ir, o)]
            started = [d for later in drafts[i:] for d in later.on if d not in drafts[i - 1].on] if i and pressed else []
            if started:
                self.report.warn(
                    f"{_names(started)} starts after {describe_trigger(self.ir, pressed[0].trigger)}, because the instructions name it "
                    f"after the step in which that stops {_names(o.target for o in pressed)}.",
                    "If it must stop everything instead, say 'Stop everything when Stop is pressed' as the last instruction.")
        if any(kind_of(self.ir.condition(c).source) == "EMERGENCY_STOP" for a in plan.stop for c in a):
            self.report.warn(
                "The emergency stop in this ladder only cancels the sequence. It does not replace a safety-rated "
                "emergency-stop circuit.", "Wire the emergency stop through dedicated safety hardware.")


def _names(devices: Iterable[str]) -> str:
    unique = list(dict.fromkeys(devices))
    return " and ".join([", ".join(unique[:-1]), unique[-1]] if len(unique) > 1 else unique)
