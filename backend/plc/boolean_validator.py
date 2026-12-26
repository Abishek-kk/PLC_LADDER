"""Checks every equation before a rung may be drawn from it.

The equations are treated as one PLC scan: solved top to bottom, a bit read before its own
equation still has the value of the previous scan. What each output must do is derived again
from the IR and the sequence plan, and the checks search for signal values that break it. The
search is exact, so a check that passes holds for every combination of signals.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Mapping

from .boolean_engine import (
    FIRST_SCAN_DONE, OFF_ACTIONS, BlockKind, Equation, Role, edge_memory, expand_edges, lock_bit, momentary, output_targets,
    timer_instances, waits_behind_the_delay,
)
from .expressions import (
    FALSE, TRUE, CounterDone, Device, Edge, Equal, Expression, Memory, NotEqual, TimerDone, all_of, any_of,
    satisfying_values, evaluate_partly, literal, negate, paths, signals, substitute, to_text,
)
from .filling import guards, stop_signal
from .ir import CounterType, TimerType
from .program_ir import (
    ActionType, ConditionKind, Counter, DeviceRole, OperationRole, ProgramIR, SignalState, Timer, condition_expression, trigger_expression,
)
from .sequence_engine import Implementation, SequencePlan


@dataclass
class LogicReport:
    failures: dict[str, tuple[str, str]] = field(default_factory=dict)  # output -> (reason, suggestion)
    warnings: list[tuple[str, str]] = field(default_factory=list)       # (message, suggestion)

    def fail(self, outputs: Iterable[str], reason: str, suggestion: str = "") -> None:
        for output in outputs:
            self.failures.setdefault(output, (reason, suggestion))


def check_equations(ir: ProgramIR, equations: list[Equation], sequences: Iterable[SequencePlan] = ()) -> LogicReport:
    report = LogicReport()
    _check_references(ir, equations, report)
    if report.failures:
        return report
    scan = Scan(equations)
    driven = {e.target for e in equations}
    plans = [p for p in sequences if p.implementation == Implementation.STEP_BITS and set(p.outputs) & driven]
    managed = {d for p in plans for d in p.outputs}
    _check_counters(ir, scan, plans, report)
    _check_lasting(ir, scan, report)
    for plan in plans:
        _check_sequence(ir, scan, plan, report)
    for device in [d for d in output_targets(ir) if d in driven and d not in managed]:
        _check_device(ir, scan, device, report)
        _check_meaning(ir, device, report)
        _check_reachable(scan, device, managed, report)
    _check_activation(ir, scan, report)
    return report


# ── References ──

def _check_references(ir: ProgramIR, equations: list[Equation], report: LogicReport) -> None:
    """Every signal must be a device of the IR or a bit, timer or counter that one of the equations drives."""
    devices = {d.id for d in ir.devices}
    bits = {e.target for e in equations if e.role == Role.MEMORY}
    done = done_bits(equations)

    seen: set[str] = set()
    for e in equations:
        block = e.timer or e.counter
        for name in [e.target, *([block.id] if block else [])]:
            if name in seen:
                report.fail(outputs_using(e.target, equations), f"{name} would be driven by two rungs.")
            seen.add(name)
        if e.role == Role.OUTPUT and e.target not in devices:
            report.fail([e.target], f"{e.target} is not a device of these instructions.")
        for s in signals(all_of([e.condition, e.counter.reset]) if e.counter and e.counter.reset else e.condition):
            known = done if isinstance(s, (TimerDone, CounterDone)) else devices if s.op in ("DEVICE", "EDGE") else bits
            if s.id not in known or isinstance(s, Edge) and edge_memory(s)[0].id not in bits:
                report.fail(outputs_using(e.target, equations), f"its logic refers to {to_text(s)}, which does not exist.")


def done_bits(equations: Iterable[Equation]) -> dict[str, str]:
    """Timer or counter -> the memory bit that carries its output to other rungs."""
    return {block.id: e.target for e in equations if e.role == Role.MEMORY and (block := e.timer or e.counter)}


def outputs_using(target: str, equations: list[Equation]) -> list[str]:
    """The outputs whose behaviour depends on the given bit or output, directly or through other bits."""
    read = {e.target: {s.id for x in (e.condition, e.counter and e.counter.reset) if x for s in signals(expand_edges(x))}
            for e in equations}
    found, size = {target}, 0
    while size < len(found):
        size = len(found)
        found |= {block.id for e in equations if e.target in found and (block := e.timer or e.counter)}
        found |= {t for t, names in read.items() if names & found}
    return [e.target for e in equations if e.target in found and e.role == Role.OUTPUT]


# ── One scan ──

class Scan:
    """What the equations do in one scan. `X` is a bit after the scan, `X'` the same bit before it."""

    def __init__(self, equations: list[Equation]):
        self.equations = {e.target: e for e in equations}
        self._position = {e.target: i for i, e in enumerate(equations)}
        self._done_bit = done_bits(equations)
        read = [x for e in equations for x in (e.condition, e.counter and e.counter.reset) if x]
        edges = {edge_memory(s)[0].id for x in read for s in signals(x) if isinstance(s, Edge)}
        self._logic_end = min((self._position[b] for b in edges), default=len(equations))
        self._nodes: dict[str, Expression] = {}
        for i, e in enumerate(equations):
            condition = self.read(e.condition, i)
            if e.timer or e.counter:
                self._nodes[enabled(e.target)] = condition
                condition = self._block_output(e, i)
            self._nodes[e.target] = condition

    def _block_output(self, e: Equation, position: int) -> Expression:
        """When the output of a timer or counter can be on. `elapsed` stands for time and counts, which are unknown."""
        on, elapsed = Memory(id=enabled(e.target)), Memory(id=f"{e.target} elapsed")
        if e.counter:  # a count that has been reached stays reached until the reset, whatever the input does
            return all_of([elapsed, negate(self.read(e.counter.reset, position))]) if e.counter.reset else elapsed
        if e.timer.type == TimerType.TP:  # a pulse runs on after its input
            return elapsed
        return (any_of if e.timer.type == TimerType.TOF else all_of)([on, elapsed])

    def read(self, e: Expression, position: int) -> Expression:
        """The expression as the equation at `position` sees it."""
        e = expand_edges(e)
        seen = {}
        for s in signals(e):
            bit = self.bit(s)
            if bit in self._position:
                seen[s.key] = Memory(id=before(bit) if self._position[bit] >= position else bit)
        return substitute(e, seen) if seen else e

    def bit(self, s) -> str:
        """The bit behind a signal; for the output of a timer or counter the one that carries it."""
        return self._done_bit.get(s.id, s.id) if isinstance(s, (TimerDone, CounterDone)) else s.id

    def read_by(self, e: Expression, target: str) -> Expression:
        return self.read(e, self._position[target])

    def always(self, e: Expression) -> Expression:
        """True only if `e` is true for every equation, wherever it stands in the program."""
        return all_of([self.read(e, 0), self.read(e, self._logic_end)])

    def ever(self, e: Expression) -> Expression:
        return any_of([self.read(e, 0), self.read(e, self._logic_end)])

    def find(self, goal: Expression, given: Mapping[str, bool] | None = None) -> dict[str, bool] | None:
        """Signal values before the scan for which `goal` is true after it, or None if there are none."""
        values = dict(given or {})
        state = dict(values)
        for name, node in self._nodes.items():
            value = evaluate_partly(node, state)
            if value is not None:
                state[name] = value
        result = evaluate_partly(goal, state)
        if result is not None:
            return values if result else None
        undecided = self._undecided(goal, state)
        for value in (False, True):
            found = self.find(goal, {**values, undecided: value})
            if found is not None:
                return found
        return None

    def _undecided(self, e: Expression, state: Mapping[str, bool]) -> str:
        """A free signal on which the value of `e` still depends."""
        name = next(s.key for s in signals(e) if s.key not in state)
        while name in self._nodes:
            name = next(s.key for s in signals(self._nodes[name]) if s.key not in state)
        return name


def before(bit: str) -> str:
    return f"{bit}'"


def enabled(target: str) -> str:
    return f"{target} enabled"


def example(values: Mapping[str, bool]) -> str:
    """'when START_BUTTON is on, SENSOR_1 is off', in terms of what was true before the scan."""
    shown = [f"{name.rstrip(chr(39))} {'was' if name.endswith(chr(39)) else 'is'} {'on' if on else 'off'}"
             for name, on in values.items() if not name.endswith(" elapsed")]
    return "e.g. when " + ", ".join(shown) if shown else "in every case"


# ── Counters ──

def _check_counters(ir: ProgramIR, scan: Scan, plans: list[SequencePlan], report: LogicReport) -> None:
    """Each counter counts what was asked for, up to its own preset, and is set back by what was asked for and nothing else."""
    step_of = {c: (p, s) for p in plans for s in p.steps for c in s.counters}
    for e in [e for e in scan.equations.values() if e.counter]:
        affected = [e.target] if e.role == Role.OUTPUT else outputs_using(e.target, list(scan.equations.values())) or [e.counter.id]
        reason = _counter_fault(ir, scan, e, ir.counter(e.counter.id), *step_of.get(e.counter.id, (None, None)))
        if reason:
            report.fail(affected, reason)
        elif affected == [e.counter.id]:
            report.warnings.append((f"Nothing happens when the count of {e.counter.preset} is reached.",
                                    f"Say what it switches, for example 'After {e.counter.preset} products, stop the conveyor'."))


def _counter_fault(ir: ProgramIR, scan: Scan, e: Equation, counter: Counter | None, plan: SequencePlan | None, step) -> str | None:
    if not counter or (counter.type, counter.preset) != (e.counter.type, e.counter.preset):
        return "its logic does not wait for the count that was asked for."
    resets = [o for o in ir.operations if o.action == ActionType.RESET and o.target == counter.id and o.trigger]
    asked = any_of(scan.read_by(trigger_expression(ir, o.trigger), e.target) for o in resets)
    names = " and ".join(f"'{o.trace.normalized}'" for o in resets)
    if step and counter.id in ir.kept_counters:
        kept = plan.kept(counter.id)
        if fault := _kept_count_fault(scan, plan, step, e, asked) if kept else "a stop would set its count back, although it has to be kept.":
            return fault
        asked = any_of([asked, *(scan.read_by(Memory(id=b), e.target) for b in kept.begins_again)])
        names = " and ".join(filter(None, [names, "the end of the cycle" if kept.begins_again else ""]))
        step = None
    elif step:
        asked = any_of([asked, negate(Memory(id=step.id))])
        names = " and ".join(filter(None, [names, "the end of its step"]))
    drawn = scan.read_by(e.counter.reset, e.target) if e.counter.reset else FALSE
    output, reached = Memory(id=e.target), Memory(id=f"{e.target} elapsed")
    first, later = ({before(FIRST_SCAN_DONE): done} for done in (False, True))
    for wrong, given, reason in (
            (NotEqual(left=Memory(id=enabled(e.target)), right=scan.read_by(trigger_expression(ir, counter.counts), e.target)),
             {}, "its counter does not count what was asked for"),
            (all_of([asked, output]), {}, f"{names} does not set its counter back"),
            (all_of([drawn, negate(asked)]), later, "its counter is set back although no instruction asks for it"),
            (output if counter.type == CounterType.CTD and not step else FALSE, first,
             "its counter would count as finished before it is loaded"),
            (all_of([reached, negate(drawn), negate(output)]), {}, "it would stay off after the count")):
        if broken := scan.find(wrong, given):
            return f"{reason} ({example(broken)})."
    return None


def _kept_count_fault(scan: Scan, plan: SequencePlan, step, e: Equation, asked: Expression) -> str | None:
    """While the sequence is stopped, and from its first step until the count is reached, only what is said to reset the count may set it back. But
    the next cycle must not begin with a count that is reached already."""
    drawn = scan.read_by(e.counter.reset, e.target) if e.counter.reset else FALSE
    known = {before(FIRST_SCAN_DONE): True, f"{e.target} elapsed": False, before(e.target): False}
    for current in [None, *plan.steps[:step.number]]:
        given = {before(plan.bit("RUN")): current is not None, **{before(s.id): s is current for s in plan.steps}}
        if broken := scan.find(all_of([drawn, negate(asked)]), {**given, **known}):
            where = f"in step {current.number}" if current else "while the sequence is stopped"
            return f"its count would go back {where}, although it has to be kept ({example(broken)})."
    loop = next((first.number for s in plan.steps for t in s.transitions if (first := plan.step(t.to)).number <= s.number), None)
    if loop and step.number >= loop and scan.find(all_of([Memory(id=plan.bit("REPEAT")), Memory(id=e.target)])):
        return "its count would still be reached when the cycle begins again."
    return None


# ── Conditions that must last ──

def _check_lasting(ir: ProgramIR, scan: Scan, report: LogicReport) -> None:
    """The timer of 'Sensor 1 has been active for 5 seconds' runs exactly while that is so. A stored start would hide a break."""
    for e in [e for e in scan.equations.values() if e.lasting]:
        affected = [e.target] if e.role == Role.OUTPUT else outputs_using(e.target, list(scan.equations.values()))
        timer = ir.timer(e.timer.id)
        if not timer or (e.timer.type, e.timer.preset) != (TimerType.TON, timer.preset):
            report.fail(affected, "its logic does not wait for the time that was asked for.")
            continue
        resets = [scan.read_by(trigger_expression(ir, o.trigger), e.target) for o in ir.operations
                  if o.action == ActionType.RESET and o.target == timer.id and o.trigger]
        asked = all_of([scan.read_by(trigger_expression(ir, timer.enabled_by), e.target), *map(negate, resets)])
        if broken := scan.find(NotEqual(left=Memory(id=enabled(e.target)), right=asked)):
            report.fail(affected, f"its timer does not measure how long {to_text(trigger_expression(ir, timer.enabled_by))} lasts "
                                  f"({example(broken)}).")


# ── Outputs with logic of their own ──

@dataclass
class _Asked:
    """What the IR asks of one output, read without looking at its equation."""
    start: Expression | None
    held: bool
    blocks: list[tuple[str, Expression]]  # what the user calls it, when it applies
    late: list[tuple[str, Expression]]    # the same for a stop that only applies after a delay
    delay: Timer | None                   # between the start and the output
    run_on: Timer | None                  # between the late stop and the output
    needed: list[tuple[str, Expression]]  # requirements that act behind the delay: they hold the output off, but not the time
    stored: bool                          # the output goes on after its start signal, and only then may that be stored
    lock: tuple[Expression, Expression, Expression] | None  # after a stop: the stop, the signal that has to end, a new start

    @classmethod
    def of(cls, ir: ProgramIR, device: str) -> _Asked:
        def when(op) -> Expression:
            return trigger_expression(ir, ir.signal_trigger(op))
        starts = ir.operations_on(device, ActionType.TURN_ON)
        state = ir.on_state(device)
        delay = next((t for o in starts if (t := ir.timer_of(o))), None)
        stops = [o for o in ir.operations if o.trigger and (
            o.target == device and o.action in (*OFF_ACTIONS, ActionType.INHIBIT)
            or delay and o.target == delay.id and o.action == ActionType.RESET)]
        run_on = next((t for o in stops if (t := ir.timer_of(o))), None)
        needed = [o for o in stops if waits_behind_the_delay(o, [delay] if delay else [], run_on)]
        blocks = [(o.trace.normalized, stop_signal(ir, o)) for o in stops if not ir.timer_of(o) and o not in needed]
        late = [(o.trace.normalized, stop_signal(ir, o)) for o in stops if ir.timer_of(o)]
        if state and state.while_conditions:
            level = trigger_expression(ir, state.while_conditions)
            blocks.append((f"run only while {to_text(level)}", negate(level)))
        start = any_of(when(o) for o in starts) if starts else None
        held = bool(state and state.held)
        # "Run it while S, and 5 seconds longer" ends with S. Any other output that has an end in the order of things runs until then, and so
        # do a step of a process and what a button starts, if there is a time to wait for.
        longer = bool(start and late) and not delay and not blocks and all(end == negate(start) for _, end in late)
        roles, ends = {o.role for o in starts}, {o.role for o in stops if o.action in OFF_ACTIONS}
        goes_on = roles != {OperationRole.LEVEL} and (OperationRole.STOP in ends or OperationRole.STEP in roles and bool(ends))
        waits = bool(delay and delay.type == TimerType.TON or late)
        stored = start not in (None, TRUE) and not longer and (held or bool(delay or late) and (goes_on or momentary(start) and waits))
        if late and not longer and not stored and start not in (None, TRUE):
            blocks.append((f"the end of {to_text(start)}", negate(start)))
        return cls(start, held, blocks, late, delay, run_on, [(o.trace.normalized, when(o)) for o in needed], stored,
                   (any_of(when(o) for o in ir.operations if o.id in inhibit.stopped_by), trigger_expression(ir, inhibit.signal),
                    trigger_expression(ir, inhibit.released_by) if inhibit.released_by else FALSE)
                   if starts and (inhibit := ir.restart_inhibit(device)) else None)

    def timers(self) -> list[tuple[Timer, TimerType]]:
        """What the output waits for, in this order. A stop after a delay is an off-delay."""
        return [*([(self.delay, self.delay.type)] if self.delay else []), *([(self.run_on, TimerType.TOF)] if self.run_on else [])]


def control_of(scan: Scan, device: str) -> list[str]:
    """The bits from the one where starts and stops come together to the device: stored start, delays, device."""
    chain = [device]
    while isinstance(start := scan.equations[chain[0]].start, (Memory, TimerDone)) and scan.bit(start) in scan.equations:
        if scan.bit(start) in chain or scan.equations[scan.bit(start)].lasting:
            break
        chain.insert(0, scan.bit(start))
    return chain


def run_on_bit(scan: Scan, device: str) -> str | None:
    """The bit that is on until the time after a late stop is over, if the output has other stops besides."""
    over = next((b.when for b in scan.equations[device].blocks if b.kind == BlockKind.TIME), None)
    return next((scan.bit(s) for s in signals(over)), None) if over else None


def _check_device(ir: ProgramIR, scan: Scan, device: str, report: LogicReport) -> None:
    asked = _Asked.of(ir, device)
    e = scan.equations[device]
    if e.counter:
        if asked.start != CounterDone(id=e.counter.id) or asked.blocks or asked.late or asked.held or asked.delay:
            report.fail([device], "its logic does not wait for the count that was asked for.")
        return  # `_check_counters` looks at the rest
    if e.lasting:
        if asked.start != TimerDone(id=e.timer.id) or asked.blocks or asked.late or asked.held or asked.delay:
            report.fail([device], "its logic does not wait for the time that was asked for.")
        return  # `_check_lasting` looks at the rest

    awaited = {s.id for x in (asked.start, *(when for _, when in asked.blocks + asked.late)) if x
               for s in signals(x) if isinstance(s, CounterDone)}
    if awaited - {x.counter.id for x in scan.equations.values() if x.counter}:
        report.fail([device], "its logic does not wait for the count that was asked for.")
        return

    control, *followers = control_of(scan, device)
    late = run_on_bit(scan, device)
    stages = [scan.equations[t] for t in dict.fromkeys([control, *followers[:-1], *([late] if late else []), device])]
    timers = [stage.timer for stage in stages if stage.timer]
    wanted = asked.timers()
    if len(timers) != len(wanted) or any(
            t.id not in timer_instances(w.id, device) or (t.type, t.preset) != (kind, w.preset)
            for t, (w, kind) in zip(timers, wanted)):
        report.fail([device], "its logic does not wait for the delay that was asked for.")
        return

    for name, when in asked.needed:
        broken = scan.find(all_of([scan.read_by(when, device), Memory(id=device)]))
        if broken:
            report.fail([device], f"'{name}' does not switch it off ({example(broken)}).")
            return

    # The output, or its delay, follows its own condition or a bit that stores the start signal.
    for bit in [t for t in dict.fromkeys([*followers, *([late] if late else [])]) if t != device or not late]:
        stage = scan.equations[bit]
        source = scan.read_by(stage.start, bit)
        if bit == device:
            source = all_of([source, *(negate(scan.read_by(when, device)) for _, when in asked.needed)])
        broken = scan.find(NotEqual(left=Memory(id=enabled(bit) if stage.timer else bit), right=source))
        if broken:
            report.fail([device], f"{'its delay' if stage.timer else bit} does not follow {to_text(stage.start)} ({example(broken)}).")
            return
    value = Memory(id=enabled(control) if scan.equations[control].timer else control)
    if control != device and scan.equations[control].held and not asked.stored:
        report.fail([device], f"{control} would store its start signal, which no instruction asks for.")
        return

    blocks = asked.blocks + asked.late
    if asked.lock:
        if fault := _lock_fault(scan, lock_bit(device), *asked.lock):
            report.fail([device], fault)
            return
        blocks = [*blocks, ("a stop, until its start signal has ended and come again,", Memory(id=lock_bit(device)))]
    for name, when in blocks:
        broken = scan.find(all_of([scan.read_by(when, control), value]))
        if broken:
            report.fail([device], f"'{name}' does not switch it off in every branch ({example(broken)}).")
            return
    may_run = all_of(negate(scan.read_by(when, control)) for _, when in blocks)
    # Without any start command the rung only shows when the output must be off; the IR validator says so.
    shows_stop_only = not asked.held or scan.equations[control].timer
    started = scan.read_by(asked.start, control) if asked.start else TRUE if shows_stop_only else FALSE
    was_on = Memory(id=before(control)) if asked.held or asked.stored else FALSE
    broken = scan.find(all_of([value, negate(any_of([started, was_on]))]))
    if broken:
        report.fail([device], f"it could switch on without its start condition ({example(broken)}).")
        return
    broken = scan.find(all_of([negate(value), any_of([started, was_on]), may_run]))
    if broken:
        report.fail([device], f"it would stay off although it should be on ({example(broken)}).")
        return
    if late or asked.blocks and any(kind != TimerType.TON for _, kind in wanted):
        _check_run_on(scan, device, asked, late, report)


def _lock_fault(scan: Scan, bit: str, stop: Expression, signal: Expression, anew: Expression) -> str | None:
    """The bit must be on exactly from a stop until the signal has ended, or a new start is given. Without it, a sensor that stayed on
    during the stop would start the output again; with a longer one, the output would miss a signal that did come again."""
    if bit not in scan.equations:
        return "it would start again by itself when the stop ends, because its start signal can still be there."
    stop, signal, anew = (scan.read_by(e, bit) for e in (stop, signal, anew))
    wanted = all_of([any_of([stop, Memory(id=before(bit))]), signal, negate(anew)])
    if broken := scan.find(NotEqual(left=Memory(id=bit), right=wanted)):
        return f"{bit} does not wait for a new start signal after a stop ({example(broken)})."
    return None


def _check_run_on(scan: Scan, device: str, asked: _Asked, late: str | None, report: LogicReport) -> None:
    """After a late stop the output runs on for its time, but an immediate stop still ends it at once, and for good."""
    if not late:
        report.fail([device], "a stop would not switch it off at once, because its timer keeps it on.")
        return
    output, was_on = Memory(id=device), Memory(id=before(device))
    source = scan.read_by(scan.equations[device].start, device)
    in_time = scan.read_by(Memory(id=late), device)
    stopped = any_of(scan.read_by(when, device) for _, when in asked.blocks)
    for wrong, reason in (
            (all_of([stopped, output]), "a stop does not switch it off at once"),
            (all_of([output, negate(in_time)]), "it would go on after its time"),
            (all_of([output, negate(any_of([source, was_on]))]), "it could switch on again without its start condition"),
            (all_of([negate(output), any_of([source, was_on]), in_time, negate(stopped)]), "it would stop before its time is over")):
        if broken := scan.find(wrong):
            report.fail([device], f"{reason} ({example(broken)}).")
            return


# ── Outputs that follow on from an earlier step ──

def _steps_before(ir: ProgramIR, alternative: list[str]) -> list[str]:
    """The outputs that must run, or must have run, for this alternative of a trigger."""
    return list(dict.fromkeys(
        c.source for c in map(ir.condition, alternative) if c.kind == ConditionKind.DEVICE_STATE
        and ir.device(c.source).role == DeviceRole.OUTPUT and (c.transition or c.state == SignalState.ON)))


def _signal_behind(ir: ProgramIR, alternative: list[str]) -> Expression:
    """The devices that have to do something for this. A count stays reached, so then only what is counted is looked at."""
    conditions = [ir.condition(c) for c in alternative]
    counter = next((ir.counter(c.source) for c in conditions if c.kind == ConditionKind.COUNTER_DONE and c.state == SignalState.ON), None)
    if counter:
        return trigger_expression(ir, counter.counts)
    return all_of(trigger_expression(ir, ir.timer(c.source).enabled_by) if c.kind == ConditionKind.LASTED else condition_expression(c)
                  for c in conditions)


def _begins_with(ir: ProgramIR, device: str, seen: tuple[str, ...] = ()) -> list[Expression] | None:
    """The signals that start the first step before the device. None if the instructions do not say what they are."""
    found: list[Expression] = []
    for alternative in [a for o in ir.operations_on(device, ActionType.TURN_ON) for a in ir.signal_trigger(o) or [[]]]:
        steps = _steps_before(ir, alternative)
        if not steps:
            found.append(_signal_behind(ir, alternative))
        for step in [s for s in steps if s not in (device, *seen)]:
            earlier = _begins_with(ir, step, (*seen, device))
            if earlier is None:
                return None
            found += earlier
    return found or None


def _check_activation(ir: ProgramIR, scan: Scan, report: LogicReport) -> None:
    """A timer or a sensor cannot replace the start of the first step.

    Beginning with everything off, this collects what could ever come on although no start signal is given, whatever the other
    signals do and however much time passes. An output that follows on from an earlier step must not be among it.
    """
    for device in [d for d in output_targets(ir) if d in scan.equations and d not in report.failures]:
        triggers = [a for o in ir.operations_on(device, ActionType.TURN_ON) for a in ir.signal_trigger(o)]
        begins = _begins_with(ir, device) if any(_steps_before(ir, a) for a in triggers) else None
        if not begins or TRUE in begins:
            continue  # it has no earlier step, or the first step begins by itself
        not_started = negate(scan.ever(any_of(begins)))
        possible: set[str] = set()
        while device not in possible:
            never = [e for t, e in scan.equations.items() if t not in possible]
            # What a timer or a counter puts out needs that its input has been on at least once.
            given = {before(e.target): False for e in never} | {f"{e.target} elapsed": False for e in never if e.timer or e.counter}
            new = {e.target for e in never if scan.find(all_of(
                [Memory(id=enabled(e.target) if e.timer or e.counter else e.target), not_started]), given) is not None}
            if not new:
                break
            possible |= new
        if device in possible:
            report.fail([device], f"it could switch on although {to_text(any_of(begins))} has never been true.",
                        f"Say which step {device} comes after and what ends that step.")


def _check_reachable(scan: Scan, device: str, managed: set[str], report: LogicReport) -> None:
    """An output whose condition also rules it out through other outputs would never switch on."""
    involved, new = set(), {device}
    while new:
        involved |= new
        new = {s.id for t in new for s in signals(scan.equations[t].condition)
               if s.id in scan.equations and s.id not in managed} - involved
    steady = [Equal(left=Memory(id=t), right=Memory(id=before(t))) for t in involved]
    if len(involved) > 1 and scan.find(all_of([Memory(id=device), *steady])) is None:
        others = ", ".join(sorted(involved - {device}))
        endless = [t for t in sorted(involved) if scan.equations[t].condition == TRUE]
        if endless:
            report.warnings.append((
                f"{device} waits for {' and '.join(endless)} to be off, but no instruction ever stops "
                f"{' or '.join(endless)}.", f"Say what stops {endless[0]}."))
            return
        report.fail([device], f"it can never stay on: its condition ({to_text(scan.equations[device].condition)}) "
                              f"contradicts the conditions of {others}.", "Check which of the conditions is meant.")


def _check_endless_count(ir: ProgramIR, device: str, report: LogicReport) -> None:
    """A count that nothing sets back stays reached for ever."""
    for o in ir.operations_on(device):
        for c in ir.counters_of(o):
            if not any(r.target == c.id for r in ir.operations):
                starts = o.action == ActionType.TURN_ON
                after_a_stop = " and cannot start again after a stop" if ir.restart_inhibit(device) else ""
                report.warnings.append((
                    f"The counter of {device} is never reset, so {device} "
                    + (f"stays on after {c.preset} counts{after_a_stop}." if starts else f"cannot start again after {c.preset} counts."),
                    "Say what resets it, for example 'Reset the counter when Reset is pressed'."))


def _check_meaning(ir: ProgramIR, device: str, report: LogicReport) -> None:
    """Conditions that were generated as asked, but cannot be what was meant."""
    asked = _Asked.of(ir, device)
    _check_endless_count(ir, device, report)
    if not asked.start or asked.start == TRUE:
        return
    start = expand_edges(asked.start)
    blocks = [(name, expand_edges(when)) for name, when in asked.blocks + asked.late + asked.needed]
    may_run = all_of(negate(when) for _, when in blocks)
    if satisfying_values(all_of([start, may_run])) is None:
        in_the_way = " and ".join(f"'{name}'" for name, when in blocks if satisfying_values(all_of([start, when])))
        report.fail([device], f"it can never start: whenever {to_text(asked.start)} is true, {in_the_way} applies too.",
                    "Correct one of the two conditions.")
        return
    if satisfying_values(negate(start)) is None:
        report.warnings.append((
            f"The start condition of {device} ({to_text(asked.start)}) is always true, so {device} runs all the time.",
            "Check the condition."))
        return
    alternatives = paths(asked.start)
    pressed = [{s.id for s, on in p if on and s.op == "DEVICE" and "BUTTON" in s.id} for p in alternatives]
    if asked.held and not asked.blocks + asked.late and any("STOP_BUTTON" in p and len(p) > 1 for p in pressed):
        report.fail([device], "STOP_BUTTON is part of its start condition, and nothing switches it off again.",
                    f"Say what stops {device}, for example 'until Stop is pressed'.")
        return
    buttons = [[on for s, on in p if s.op == "DEVICE" and "BUTTON" in s.id] for p in alternatives]
    released = next((p for p, b in zip(alternatives, buttons) if len(b) == len(p) and True not in b), None)
    if released:
        names = " and ".join(s.id for s, _ in released)
        report.warnings.append((
            f"{device} is started whenever {names} is not pressed, also right after power-up.",
            f"If the release itself should start it, say 'on the falling edge of' {names}."))
    if any(sum(isinstance(s, Edge) for s, _ in p) > 1 for p in alternatives):
        report.warnings.append((
            f"{device} needs several signals to change in the same PLC scan, which almost never happens.",
            "Use an edge for one of them and states for the others."))
    for wide in alternatives:
        for narrow in alternatives:
            if set(wide) < set(narrow):
                extra = to_text(all_of(literal(*i) for i in narrow if i not in wide))
                report.warnings.append((
                    f"{device} does not need {extra}: it also starts on {to_text(all_of(literal(*i) for i in wide))} "
                    "alone.", f"If {extra} is always required, say 'Start {device} only when ... and ...' once."))


# ── Outputs driven by the steps of a sequence ──

def _check_sequence(ir: ProgramIR, scan: Scan, plan: SequencePlan, report: LogicReport) -> None:
    """From idle and from every step: only the planned changes can happen, and Stop ends all of them."""
    def fail(reason: str, values: Mapping[str, bool] | None = None) -> None:
        report.fail(plan.outputs, f"in its sequence, {reason}" + (f" ({example(values)})." if values else "."))

    def bit(name: str) -> Memory:
        return Memory(id=name)

    run = plan.bit("RUN")
    missing = {run, *(s.id for s in plan.steps), *plan.outputs} - set(scan.equations)
    if missing:
        fail(f"{', '.join(sorted(missing))} is missing")
        return
    for step in plan.steps:
        for t in [t for t in step.transitions if t.timer]:
            timer = next((e.timer for e in scan.equations.values() if e.timer and e.timer.id == t.timer), None)
            if not timer or timer.preset != ir.timer(t.timer).preset:
                fail(f"step {step.number} does not wait for its delay")
                return
        if set(step.counters) != {c.id for t in step.transitions for c in ir.counters_in(t.trigger)}:
            fail(f"step {step.number} does not wait for its count")
            return

    halts = [(name, trigger_expression(ir, trigger)) for name, trigger in (("Stop", plan.stop), ("Reset", plan.reset))
             if trigger]
    if plan.runs_while:
        halts.append(("The end of its signal", negate(trigger_expression(ir, plan.runs_while))))
    inhibits = {d: [trigger_expression(ir, o.trigger) for o in ir.requirements_on(d)] for d in plan.outputs}
    start = trigger_expression(ir, plan.start)
    undisturbed = all_of(negate(scan.ever(when)) for when in [w for _, w in halts] + sum(inhibits.values(), []))
    everything = any_of([bit(run), *(bit(s.id) for s in plan.steps), *map(bit, plan.outputs)])

    guarded = guards(ir, plan)

    def over(step, device: str) -> list[Expression]:
        """The signals that switch the device off at the end of the step, as far as they can be there before the step begins. For what fills
        they do so for as long as they last, unless it was on before and gets some more time."""
        old = bit(f"{step.id}_USED") if f"{step.id}_USED" in scan.equations else None
        used = [negate(old)] if old else []
        guard = guarded.get((step.id, device))
        found = [guard.holds(before(device), old)] if guard else []
        for t in [t for t in step.transitions if not t.timer]:
            ending = set(step.active_outputs) - set(plan.step(t.to).active_outputs)
            rest = [a for a in t.trigger if not guard or a not in guard.trigger]
            for when in [trigger_expression(ir, [alternative]) for alternative in rest] if device in ending else []:
                named = {s.id for s in signals(when)}
                begins = [s for s in signals(when) if isinstance(s, Edge) or isinstance(s, CounterDone) and s.id not in ir.kept_counters]
                if not begins and not named & ending and named - set(plan.outputs):
                    found.append(all_of([when, *used]))
        return found

    for current in [None, *plan.steps]:
        where = f"step {current.number}" if current else "idle"
        given = {before(run): current is not None, **{before(s.id): s is current for s in plan.steps}}
        for name, when in halts:
            broken = scan.find(all_of([scan.always(when), everything]), given)
            if broken:
                return fail(f"{name} in {where} does not switch everything off", broken)
        for device in plan.outputs:
            active = any_of(bit(s.id) for s in plan.steps if device in s.active_outputs)
            broken = scan.find(all_of([bit(device), negate(active)]), given)
            if broken:
                return fail(f"{device} could be on outside its own steps", broken)
            broken = scan.find(all_of([bit(device), any_of(map(scan.always, inhibits[device]))]), given)
            if broken:
                return fail(f"{device} could be on while it must not run", broken)

        for step, device in [(s, d) for s in plan.steps for d in s.active_outputs]:
            for when in over(step, device):
                broken = scan.find(all_of([bit(step.id), bit(device), scan.always(when)]), given)
                if broken:
                    return fail(f"{device} could be on in step {step.number} although its stop signal is already there", broken)

        # What may follow, and what must be true for it.
        following: list[tuple[str, Expression]] = []
        if not current or current is plan.steps[-1] and plan.restart_when_completed and not current.transitions:
            following.append((plan.steps[0].id, start))
        for t in current.transitions if current else []:
            following.append((t.to, TimerDone(id=t.timer) if t.timer else trigger_expression(ir, t.trigger)))
        for step in [s for s in plan.steps if s is not current]:
            allowed = any_of(scan.ever(when) for to, when in following if to == step.id)
            broken = scan.find(all_of([bit(step.id), negate(allowed)]), given)
            if broken:
                return fail(f"step {step.number} could begin from {where} without its condition", broken)

        def reaches(step_id: str) -> Expression:
            others = [negate(bit(s.id)) for s in plan.steps if s.id != step_id]
            step = plan.step(step_id)
            return all_of([bit(step_id), *others, *(any_of([bit(d), *map(scan.ever, over(step, d))]) for d in step.active_outputs)])

        fresh = {before(plan.bit("START_SEEN")): False, **({before(f"{current.id}_USED"): False} if current else {})}
        for to, when in following:
            # The bits of timers and counters count as the first equation that needs them sees them: a step reads the bit of its
            # own block before that is updated, the start signal reads a counter after it.
            block = any(isinstance(s, (TimerDone, CounterDone)) for s in signals(when))
            begins = when == start and plan.bit("START") in scan.equations
            now = scan.read_by(when, plan.bit("START") if begins else to) if block else scan.always(when)
            broken = scan.find(all_of([now, undisturbed, negate(reaches(to))]), {**given, **fresh})
            if broken:
                return fail(f"the change from {where} to step {plan.step(to).number} does not happen as planned", broken)
        if plan.runs_while and plan.runs_while == plan.start:
            # What was there during a stop, or has already begun the sequence, is no new start signal.
            used = scan.find(all_of([scan.always(start), any_of(scan.always(when) for name, when in halts[:-1]),
                                     negate(bit(plan.bit("START_SEEN")))]), given)
            again = scan.find(all_of([bit(plan.bit("START")), bit(before(plan.bit("START_SEEN")))]), given)
            if used or again:
                return fail(f"a start signal from {where} would count twice", used or again)
        if current:
            waiting = all_of(negate(scan.ever(when)) for _, when in following)
            broken = scan.find(all_of([waiting, undisturbed, negate(reaches(current.id))]), given)
            if broken:
                return fail(f"{where} would not hold until its end condition", broken)
            for t in [t for t in current.transitions if t.timer]:
                timing = any_of(bit(s) for s in t.timed_from)
                broken = scan.find(all_of([scan.read(TimerDone(id=t.timer), len(scan.equations)), negate(timing)]), given)
                if broken:
                    return fail(f"the delay of {where} could finish outside its steps", broken)


def impossible(ir: ProgramIR, trigger) -> bool:
    """Whether every alternative of the trigger needs some device to be on and off at once."""
    def item(cid: str):
        c = ir.condition(cid)
        return (c.kind, c.source), c.state
    return bool(trigger) and all(
        any((source, state) != (s, v) and source == s for source, state in map(item, alternative)
            for s, v in map(item, alternative)) for alternative in trigger)


# ── Flashing lights ──

def check_flashing(ir: ProgramIR, equations: list[Equation]) -> dict[str, str]:
    """Light -> what is wrong with the rungs that let it flash. It is worked out from the IR alone."""
    by_target = {e.target: e for e in equations}
    faults: dict[str, str] = {}
    for f in ir.flashes:
        light = by_target.get(f.device)
        if light is None:
            continue
        read = list(signals(light.condition))
        timer = next((e for e in equations if e.timer and any(s.id == e.timer.id for s in read)), None)
        other = next((e for e in equations if timer and e.timer and e is not timer and any(s.id == e.timer.id for s in signals(timer.condition))), None)
        switch = [s for s in read if isinstance(s, Memory)]
        if not timer or not other or len(switch) != 1 or switch[0].id not in by_target:
            faults[f.device] = "its rung does not flash."
        elif (timer.timer.type, timer.timer.preset, other.timer.type, other.timer.preset) != (TimerType.TON, f.on.preset, TimerType.TON, f.off.preset):
            faults[f.device] = "its on and off times are not the ones that were asked for."
        elif light.condition != all_of([switch[0], negate(TimerDone(id=timer.timer.id))]) or other.condition != TimerDone(id=timer.timer.id) \
                or timer.condition != all_of([switch[0], negate(TimerDone(id=other.timer.id))]):
            faults[f.device] = "its two timers do not take turns."
        elif any(isinstance(s, Device) and s.id == f.device for e in equations for s in signals(e.condition)):
            faults[f.device] = "something waits for a single flash of it."
    return faults
